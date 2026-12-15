from __future__ import annotations

from copy import deepcopy
from typing import cast

import pytest
from a13n_harness import AgentSpec, AudioInputPolicy, HarnessBuilder, HarnessModelCharacteristics, ModelCapability
from a13n_harness.audio_input import encoded_audio_bytes
from a13n_harness.content import ContentItem, ContentMetadata, input_request, prompt_content
from a13n_harness.filters.video_url import project_media_input, project_video_urls
from a13n_harness.models.self_healing import SelfHealingModel
from a13n_harness.spec import VideoInputPolicy
from pydantic_ai import AudioUrl, BinaryContent, TextContent, UploadedFile
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.messages import (
    ModelRequest,
    ModelResponse,
    NativeToolReturnPart,
    TextPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models import ModelRequestParameters
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.profiles import ModelProfile

AUDIO = ModelCapability.AUDIO_UNDERSTANDING


def _audio(data: bytes, mime: str = "audio/wav") -> BinaryContent:
    return BinaryContent(data=data, media_type=mime)


def test_audio_policy_default_is_omitted_and_explicit_policy_round_trips():
    default = HarnessModelCharacteristics()
    assert default.audio_input.max_raw_bytes == 7_864_320
    assert "audio_input" not in default.model_dump(mode="json")
    custom = AudioInputPolicy(max_audio_bytes=7)
    assert custom.max_raw_bytes == 3 and encoded_audio_bytes(custom.max_raw_bytes + 1) == 8
    traits = HarnessModelCharacteristics(audio_input=custom)
    assert HarnessModelCharacteristics.model_validate_json(traits.model_dump_json()) == traits
    with pytest.raises(ValueError):
        HarnessModelCharacteristics.model_validate({"audio_input": None})
    with pytest.raises(ValueError):
        AudioInputPolicy(max_audio_bytes=0)


def test_audio_newest_message_first_is_independent_of_video_encounter_order():
    first_audio = _audio(b"old")
    first_video = BinaryContent(b"old", media_type="video/mp4")
    new_audio = _audio(b"new", "Audio/X-WAV; rate=16000")
    new_video = BinaryContent(b"new", media_type="video/mp4")
    oversized = _audio(b"longer")
    characteristics = HarnessModelCharacteristics(
        capabilities={AUDIO, ModelCapability.VIDEO_UNDERSTANDING},
        audio_input=AudioInputPolicy(max_audio_bytes=4),
        video_input=VideoInputPolicy(max_video_bytes=4),
    )
    annotation = ContentMetadata(display=False, source_id="upload", file_id="a")
    history = [
        input_request([ContentItem(first_audio, annotation), first_video]),
        ModelRequest(parts=[ToolReturnPart("read", (oversized, new_video, new_audio, _audio(b"end")), "call")]),
    ]
    before = deepcopy(history)
    projected = project_media_input(history, characteristics)
    assert projected is not None and history == before
    assert projected[0] is not history[0] and projected[1] is not history[1]
    old = prompt_content(cast(ModelRequest, projected[0]), 0)
    assert old[0].metadata == annotation and "audio_input_too_large" in old[0].value
    assert old[1].value == first_video and old[1].value is not first_video
    tool = cast(ToolReturnPart, projected[1].parts[0])
    assert tool.tool_call_id == "call" and isinstance(tool.content, tuple)
    big, video, latest, later_in_message = tool.content
    assert "4 Base64 bytes" in big and "If shell or media tools are available" in big
    assert "video_input_too_large" in video and "audio_input_too_large" in later_in_message
    assert latest == _audio(b"new") and latest.data is new_audio.data
    video_only = project_video_urls(history, characteristics)
    assert video_only is not None and prompt_content(cast(ModelRequest, video_only[0]), 0)[0].value == first_audio


def test_projection_filters_urls_without_leaking_them_and_leaves_uploaded_and_nested_content():
    signed = AudioUrl("https://user:password@example.org/clip?token=secret")
    remote = AudioUrl("gs://secret-bucket/clip")
    upload = UploadedFile(file_id="file-a", provider_name="google", media_type="audio/ogg")
    nested = {"audio": _audio(b"nested")}
    return_part = ToolReturnPart("read", signed, "call", metadata={"key": "value"})
    native = NativeToolReturnPart("native", remote, "built-in")
    history = [
        ModelRequest(parts=[UserPromptPart([remote, upload]), return_part, ToolReturnPart("nested", nested)]),
        ModelResponse(parts=[native]),
    ]
    projected = project_media_input(history, None)
    assert projected is not None
    prompt, tool, json = projected[0].parts
    assert isinstance(prompt, UserPromptPart) and "local audio file" in prompt.content[0]
    assert prompt.content[1] is upload
    assert isinstance(tool, ToolReturnPart) and isinstance(tool.content, str)
    assert tool.metadata == return_part.metadata and "read_media_url" in tool.content
    assert all(secret not in tool.content for secret in ("password", "example.org", "token", "secret"))
    assert json.content is nested and projected[1].parts[0].content is remote


def test_file_understanding_profile_handoff_and_inline_budget():
    reader_only = _audio(b"reader only", "audio/ogg")
    native = _audio(b"yes")
    characteristics = HarnessModelCharacteristics(capabilities={AUDIO}, audio_input=AudioInputPolicy(max_audio_bytes=4))
    profile = ModelProfile(supported_audio_media_types=frozenset({"audio/wav"}))
    history = [ModelRequest(parts=[ToolReturnPart("read", reader_only, "a"), ToolReturnPart("read", [native], "b")])]
    projected = project_media_input(history, characteristics, profile=profile, allow_file_understanding=True)
    assert projected is not None
    first, second = projected[0].parts
    assert first.content == reader_only and first.content is not reader_only
    assert second.content[0] == native and second.content[0] is not native and second.content[0].data is native.data
    no_reader = project_media_input(history, characteristics, profile=profile)
    assert no_reader is not None and "audio_input_unsupported" in no_reader[0].parts[0].content
    no_declaration = HarnessModelCharacteristics(audio_input=AudioInputPolicy(max_audio_bytes=4))
    opted_in = project_media_input(history, no_declaration, profile={}, allow_file_understanding=True)
    assert opted_in is not None and "audio_input_too_large" in opted_in[0].parts[0].content
    assert opted_in[0].parts[1].content[0] == native
    opted_out = project_media_input(history, no_declaration, profile={})
    assert opted_out is not None and "audio_input_unsupported" in opted_out[0].parts[1].content[0]


@pytest.mark.anyio
async def test_audio_413_repairs_annotated_prompt_and_scalar_tool_return_but_keeps_upload():
    audio = _audio(b"wav")
    upload = UploadedFile(file_id="file-a", provider_name="google", media_type="audio/wav")
    annotation = ContentMetadata(source_id="attach", file_id="a")
    request = input_request([ContentItem(audio, annotation), upload])
    request.parts.append(ToolReturnPart("read", audio, "call"))
    calls = []

    def respond(messages, _):
        calls.append(deepcopy(messages))
        if len(calls) == 1:
            raise ModelHTTPError(status_code=413, model_name="test", body="large")
        return ModelResponse(parts=[TextPart("ok")])

    await SelfHealingModel(FunctionModel(respond)).request([request], None, ModelRequestParameters())
    repaired = prompt_content(calls[1][0], 0)
    assert isinstance(repaired[0].value, TextContent) and "An audio file was removed" in repaired[0].value.content
    assert repaired[0].metadata.file_id == "a" and repaired[0].metadata.display is False
    assert repaired[1].value == upload
    assert "An audio file was removed" in calls[1][0].parts[1].content


@pytest.mark.anyio
async def test_builder_gates_responses_and_keeps_google_compatible_binary_audio():
    from a13n_harness.capabilities.video_url import VideoUrlCapability
    from google.genai.types import Part
    from pydantic_ai.models.google import GoogleModel
    from pydantic_ai.models.openai import OpenAIResponsesModel
    from pydantic_ai.providers.google import GoogleProvider
    from pydantic_ai.providers.openai import OpenAIProvider

    history = [input_request([_audio(b"wav")])]
    traits = HarnessModelCharacteristics(capabilities={AUDIO})
    responses = OpenAIResponsesModel("gpt-6.3-astra", provider=OpenAIProvider(api_key="offline-test"))
    google = GoogleModel("gemini-2.5-pro", provider=GoogleProvider(api_key="offline-test"))
    rejected = VideoUrlCapability().project_for_model(history, responses, traits)
    assert "audio_input_unsupported" in repr(rejected)
    accepted = VideoUrlCapability().project_for_model(history, google, traits)
    mapped = Part.model_validate(await google._map_file_to_part(accepted[0].parts[0].content[0]))
    assert mapped.inline_data is not None and mapped.inline_data.mime_type == "audio/wav"

    async def echo(messages, _):
        assert any(
            isinstance(item, BinaryContent)
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, UserPromptPart) and isinstance(part.content, (list, tuple))
            for item in part.content
        )
        yield "ok"

    result = (
        await HarnessBuilder()
        .build(AgentSpec(model_characteristics=traits), output_type=str, model=FunctionModel(stream_function=echo))
        .run([_audio(b"wav")])
    )
    assert result.output_or_raise() == "ok"


@pytest.mark.anyio
async def test_compaction_summary_projects_audio_without_invoking_auxiliary_reader():
    from a13n_harness import FileUnderstandingPolicy, HarnessState, RunBindings
    from a13n_harness.toolsets.file_media import AgentMediaUnderstandingProvider

    async def summarize(messages, _):
        assert "audio_input_unsupported" in repr(messages)
        assert "audio_url_requires_materialization" in repr(messages)
        assert "private-url" not in repr(messages)
        yield "Audio was attached earlier."

    def unexpected_reader(*_):
        pytest.fail("compaction must not invoke the reader")

    previous = HarnessState.new(
        message_history=(
            input_request([_audio(b"wav"), AudioUrl("https://example.org/private-url", media_type="audio/wav")]),
            ModelResponse(parts=[TextPart("Original reply")]),
        )
    )
    executable = HarnessBuilder().build(
        AgentSpec(
            model_characteristics=HarnessModelCharacteristics(capabilities={AUDIO}),
            file_understanding=FileUnderstandingPolicy(),
        ),
        output_type=str,
        model=FunctionModel(stream_function=summarize, profile=ModelProfile(supports_audio_file_input=False)),
    )
    bindings = RunBindings.embedded(
        file_media_understanding=AgentMediaUnderstandingProvider(
            models={"audio": FunctionModel(unexpected_reader, model_name="reader")}
        )
    )
    before = previous.model_dump_json()
    result = await executable.compact(previous_state=previous, bindings=bindings)
    assert result.output_or_raise() == "Audio was attached earlier."
    assert previous.model_dump_json() == before


@pytest.mark.anyio
async def test_text_primary_fallback_receives_native_audio_with_file_understanding_enabled():
    from a13n_harness import FileUnderstandingPolicy, RunBindings
    from a13n_harness.toolsets.file_media import AgentMediaUnderstandingProvider
    from pydantic_ai.capabilities import ModelFallback

    audio = _audio(b"wav")
    primary_inputs, fallback_inputs, reader_inputs = [], [], []

    def inputs(messages):
        return [
            item
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, UserPromptPart) and isinstance(part.content, (list, tuple))
            for item in part.content
        ]

    def read(messages, _):
        reader_inputs.append(inputs(messages))
        return ModelResponse(parts=[TextPart("description for the text-only primary")])

    async def primary(messages, _):
        primary_inputs.append(inputs(messages))
        if len(primary_inputs) == 1:
            raise ModelHTTPError(503, "text-primary", {"error": "retry"})
        yield "primary unexpectedly retried"

    async def fallback(messages, _):
        fallback_inputs.append(inputs(messages))
        yield "fallback heard the audio"

    executable = HarnessBuilder().build(
        AgentSpec(file_understanding=FileUnderstandingPolicy(), model_characteristics=HarnessModelCharacteristics()),
        output_type=str,
        model=FunctionModel(
            stream_function=primary, model_name="text-primary", profile=ModelProfile(supports_audio_file_input=False)
        ),
        capabilities=(
            ModelFallback(
                FunctionModel(
                    stream_function=fallback,
                    model_name="native-fallback",
                    profile=ModelProfile(supports_audio_file_input=True),
                )
            ),
        ),
    )
    bindings = RunBindings.embedded(
        file_media_understanding=AgentMediaUnderstandingProvider(
            models={"audio": FunctionModel(read, model_name="reader")}
        )
    )
    result = await executable.run(["Listen", audio], bindings=bindings)
    assert result.output_or_raise() == "fallback heard the audio"
    assert len(reader_inputs) == 1 and audio in reader_inputs[0]
    assert (
        len(primary_inputs) == 1
        and audio not in primary_inputs[0]
        and "description for the text-only primary" in repr(primary_inputs)
    )
    assert (
        len(fallback_inputs) == 1
        and audio in fallback_inputs[0]
        and "description for the text-only primary" not in repr(fallback_inputs)
    )
