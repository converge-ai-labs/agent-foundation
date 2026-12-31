from __future__ import annotations

from copy import deepcopy
from types import SimpleNamespace

import httpx2
import pytest
from a13n_harness import (
    AgentSpec,
    FileUnderstandingPolicy,
    HarnessBuilder,
    HarnessModelCharacteristics,
    ModelCapability,
    RunConfiguration,
    VideoInputPolicy,
)
from a13n_harness.content import ContentItem, ContentMetadata, content_items, request_input_content
from a13n_harness.filters.video_url import project_video_urls
from a13n_harness.models.self_healing import SelfHealingModel
from a13n_harness.tools._output import _apply_result_policy, _render_tool_return
from a13n_harness.tools.metadata import ToolOutputPolicy
from a13n_harness.toolsets.media_url import MediaUrlToolset
from a13n_harness.video_input import encoded_video_bytes
from pydantic_ai import BinaryContent, ToolReturn, VideoUrl
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, ToolReturnPart, UserPromptPart
from pydantic_ai.models import ModelRequestParameters
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.profiles import ModelProfile

pytestmark = pytest.mark.anyio
VIDEO = "https://cdn.example.com/video.mp4"
YOUTUBE = "https://www.youtube.com/watch?v=9hE5-98ZeCg"


def characteristics(limit=10 * 1024 * 1024):
    return HarnessModelCharacteristics(
        capabilities={ModelCapability.VIDEO_UNDERSTANDING},
        url_input={"video": ["youtube"]},
        video_input=VideoInputPolicy(max_video_bytes=limit),
    )


def binary_videos(messages):
    return [
        item
        for message in messages
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, (UserPromptPart, ToolReturnPart))
        for item in (part.content if isinstance(part.content, (list, tuple)) else [part.content])
        if isinstance(item, BinaryContent) and item.media_type.startswith("video/")
    ]


def test_base64_size_rounding_without_encoding():
    import base64

    for length in (0, 1, 2, 3, 4, 5, 6):
        assert encoded_video_bytes(length) == len(base64.b64encode(b"x" * length))
    policy = VideoInputPolicy()
    assert policy.max_raw_bytes == 7864320
    assert encoded_video_bytes(policy.max_raw_bytes) == policy.max_video_bytes
    assert encoded_video_bytes(policy.max_raw_bytes + 1) == policy.max_video_bytes + 4


def test_projection_bounds_all_inline_surfaces_and_detaches_bytes():
    for surface in ("user", "tool-scalar", "tool-tuple"):
        for size, kept in ((6, True), (7, False)):
            native = BinaryContent(
                b"x" * size, media_type="video/mp4", identifier="original", vendor_metadata={"fps": 1.0}
            )
            part = (
                UserPromptPart([native])
                if surface == "user"
                else ToolReturnPart("video", native if surface == "tool-scalar" else (native,), tool_call_id="call")
            )
            history = [ModelRequest(parts=[part], metadata={"application": {"source": "retained"}})]
            snapshot = deepcopy(history)
            projected = project_video_urls(history, characteristics(8))
            assert projected is not None and projected is not history
            assert bool(binary_videos(projected)) is kept
            if kept:
                assert binary_videos(projected)[0].data is native.data
                assert binary_videos(projected)[0].vendor_metadata == {"fps": 1.0}
            else:
                assert "video_input_too_large" in repr(projected)
            assert history == snapshot


def test_aggregate_budget_and_direct_url_do_not_delegate_download():
    first = BinaryContent(b"123", media_type="video/mp4")
    second = BinaryContent(b"4567", media_type="video/webm")
    history = [ModelRequest(parts=[UserPromptPart([first, "between", VideoUrl(YOUTUBE), second, VideoUrl(VIDEO)])])]
    projected = project_video_urls(history, characteristics(8))
    assert binary_videos(projected) == [first]
    assert "video_input_too_large" in repr(projected)
    assert "read_media_url" in repr(projected)
    assert "between" in repr(projected) and YOUTUBE in repr(projected)
    assert binary_videos(history) == [first, second]


@pytest.mark.parametrize(
    "streaming,annotated,status,body",
    [
        (False, False, 413, "payload too large"),
        (True, True, 400, "Request payload size exceeds the limit"),
    ],
)
async def test_builder_heals_small_video_on_exact_provider_error_without_changing_history(
    streaming, annotated, status, body
):
    native = BinaryContent(b"small", media_type="video/mp4", identifier="source", vendor_metadata={"fps": 1.0})
    input = ["before", native, "after"]
    if annotated:
        input = [
            ContentItem("before", ContentMetadata(source_id="authored")),
            ContentItem(native, ContentMetadata(display=False, source_id="video", file_id="file-one")),
            ContentItem("after", ContentMetadata(source_id="authored")),
        ]
    snapshot = deepcopy(input)
    seen = []

    async def respond(messages, info):
        seen.append(deepcopy(messages))
        if len(seen) == 1:
            raise ModelHTTPError(status_code=status, model_name="test-video", body=body)
        yield "recovered"

    executable = HarnessBuilder().build(
        AgentSpec(model_characteristics=characteristics()),
        output_type=str,
        model=FunctionModel(stream_function=respond),
    )
    if streaming:
        async with executable.stream(input) as run:
            async for _ in run:
                pass
            result = run.result
    else:
        result = await executable.run(input)
    assert result.output_or_raise() == "recovered"
    assert len(seen) == 2 and result.usage.requests == 2
    assert binary_videos(seen[0]) == [native] and binary_videos(seen[1]) == []
    assert "A video was removed" in repr(seen[1])
    assert binary_videos(result.state.message_history) == [native]
    canonical = [
        item
        for message in result.state.message_history
        if isinstance(message, ModelRequest)
        for item in request_input_content(message)
        if isinstance(item.value, BinaryContent) or item.value in ("before", "after")
    ]
    expected = [
        ContentItem(
            item.value,
            item.metadata.model_copy(update={"a13n.input-provenance": {"kind": "task", "run_id": result.run_id}}),
        )
        for item in content_items(input)
    ]
    assert canonical == expected and input == snapshot


async def test_unrelated_errors_do_not_remove_video_or_retry():
    for status, body in (
        (400, "invalid MIME type"),
        (400, "unsupported model"),
        (401, "unauthorized"),
        (403, "forbidden"),
        (429, "rate limit"),
        (500, "internal error"),
    ):
        seen = []

        def respond(messages, info, *, status=status, body=body, seen=seen):
            seen.append(deepcopy(messages))
            raise ModelHTTPError(status_code=status, model_name="test", body=body)

        model = SelfHealingModel(FunctionModel(respond))
        history = [ModelRequest(parts=[UserPromptPart([BinaryContent(b"video", media_type="video/mp4")])])]
        snapshot = deepcopy(history)
        with pytest.raises(ModelHTTPError):
            await model.request(history, None, ModelRequestParameters())
        assert len(seen) == 1 and history == snapshot


async def test_payload_replay_requires_repair_and_never_loops():
    for mode in ("no-content", "opt-out", "second-failure"):
        calls = []

        def respond(messages, info, *, calls=calls):
            calls.append(deepcopy(messages))
            raise ModelHTTPError(status_code=413, model_name="test", body="payload too large")

        model = SelfHealingModel(FunctionModel(respond), rules=() if mode == "opt-out" else None)
        value = VideoUrl(YOUTUBE) if mode == "no-content" else BinaryContent(b"video", media_type="video/mp4")
        with pytest.raises(ModelHTTPError):
            await model.request([ModelRequest(parts=[UserPromptPart([value])])], None, ModelRequestParameters())
        assert len(calls) == (2 if mode == "second-failure" else 1)


def mock_download(monkeypatch, handler):
    monkeypatch.setattr(
        "a13n_harness._media_urls.GuardedHTTPTransport",
        lambda *args, **kwargs: httpx2.MockTransport(handler),
    )


async def read_url(url=VIDEO, *, limit=8, configuration=None, media_type=None):
    ctx = SimpleNamespace(
        deps=SimpleNamespace(
            model_characteristics=characteristics(limit),
            configuration=configuration or RunConfiguration(),
            media_endpoint_policy=None,
        )
    )
    return await MediaUrlToolset().read_media_url(ctx, url, media_type=media_type)


async def test_direct_download_settlement_and_google_sdk_validation(monkeypatch):
    from google.genai.types import Part
    from pydantic_ai.models.google import GoogleModel
    from pydantic_ai.providers.google import GoogleProvider

    with monkeypatch.context() as download_patch:
        mock_download(
            download_patch,
            lambda request: httpx2.Response(200, content=b"123456", headers={"content-type": "video/mp4"}),
        )
        result = await read_url()
    assert isinstance(result, ToolReturn) and result.content[0].data == b"123456"
    settled = _render_tool_return(
        await _apply_result_policy(result, ToolOutputPolicy(max_inline_bytes=256 * 1024, max_output_bytes=256 * 1024))
    )
    native = settled.return_value[1]
    assert isinstance(native, BinaryContent) and native.vendor_metadata is None
    model = GoogleModel("gemini-2.5-pro", provider=GoogleProvider(api_key="test-only-not-a-real-key"))
    part = Part.model_validate(await model._map_file_to_part(native))
    assert part.inline_data.data == b"123456" and part.inline_data.mime_type == "video/mp4"


async def test_download_errors_are_structured_not_model_payload_recovery(monkeypatch):
    for status, headers, data, code in (
        (200, {"content-type": "video/mp4"}, b"1234567", "media_input_too_large"),
        (200, {"content-type": "text/html"}, b"page", "media_mime_invalid"),
        (200, {"content-type": "video/mp4"}, b"", "media_empty"),
        (401, {}, b"", "media_download_http_error"),
        (403, {}, b"", "media_download_http_error"),
        (413, {}, b"", "media_download_http_error"),
        (429, {}, b"", "media_download_http_error"),
    ):
        mock_download(
            monkeypatch,
            lambda request, status=status, headers=headers, data=data: httpx2.Response(
                status, headers=headers, content=data
            ),
        )
        result = await read_url()
        assert code in repr(result) and not isinstance(result, ToolReturn)


async def test_redirects_are_validated_before_following(monkeypatch):
    for target in (
        "https://denied.example/video.mp4",
        "http://cdn.example.com/video.mp4",
        YOUTUBE,
        "https://cdn.example.com/video.mp4?token=secret",
    ):
        calls = []

        def handler(request, *, target=target, calls=calls):
            calls.append(str(request.url))
            return httpx2.Response(302, headers={"location": target})

        mock_download(monkeypatch, handler)
        result = await read_url(configuration=RunConfiguration(allowed_hosts=frozenset({"cdn.example.com"})))
        assert not isinstance(result, ToolReturn) and calls == [VIDEO]


async def test_allowed_relative_redirect_and_header_mime_for_extensionless_url(monkeypatch):
    calls = []

    def handler(request):
        calls.append(str(request.url))
        if len(calls) == 1:
            return httpx2.Response(302, headers={"location": "/resource"})
        return httpx2.Response(200, content=b"123456", headers={"content-type": "video/webm"})

    mock_download(monkeypatch, handler)
    result = await read_url(configuration=RunConfiguration(allowed_hosts=frozenset({"cdn.example.com"})))
    assert isinstance(result, ToolReturn) and result.content[0].media_type == "video/webm"
    assert calls == [VIDEO, "https://cdn.example.com/resource"]


async def test_youtube_unsupported_or_restricted_never_downloads(monkeypatch):
    def no_network(request):
        raise AssertionError("YouTube must not download")

    mock_download(monkeypatch, no_network)
    ctx = SimpleNamespace(
        deps=SimpleNamespace(
            model_characteristics=HarnessModelCharacteristics(capabilities={ModelCapability.VIDEO_UNDERSTANDING}),
            configuration=RunConfiguration(),
            media_endpoint_policy=None,
        )
    )
    assert "video_url_unsupported" in repr(await MediaUrlToolset().read_media_url(ctx, YOUTUBE))
    assert "video_url_unsupported" in repr(
        await read_url(YOUTUBE, configuration=RunConfiguration(allowed_hosts={"youtube.com"}))
    )


async def test_download_timeout_is_structured(monkeypatch):
    def handler(request):
        raise httpx2.ReadTimeout("timed out", request=request)

    mock_download(monkeypatch, handler)
    assert "media_download_timeout" in repr(await read_url())


@pytest.mark.parametrize("phase", ["request", "body"])
async def test_download_operation_deadline_is_structured_and_closes_resources(monkeypatch, phase):
    import asyncio
    from contextlib import asynccontextmanager

    import a13n_harness._media_urls as acquisition

    timeout = acquisition.context_free_timeout
    deadlines = []
    closed = []

    def shortened_timeout(seconds):
        deadlines.append(seconds)
        return timeout(0)

    class Stream(httpx2.AsyncByteStream):
        async def __aiter__(self):
            await asyncio.Future()
            yield b"never"

        async def aclose(self):
            closed.append("response")

    class Client:
        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            closed.append("client")

        @asynccontextmanager
        async def stream(self, method, url):
            if phase == "request":
                await asyncio.Future()
            response = httpx2.Response(
                200, headers={"content-type": "video/mp4"}, stream=Stream(), request=httpx2.Request(method, url)
            )
            try:
                yield response
            finally:
                await response.aclose()

    monkeypatch.setattr(acquisition, "context_free_timeout", shortened_timeout)
    monkeypatch.setattr(acquisition, "EnvironmentProxyClient", lambda *args, **kwargs: Client())
    assert "media_download_timeout" in repr(await read_url())
    assert deadlines == [120.0]
    assert closed == (["client"] if phase == "request" else ["response", "client"])


async def test_initial_destination_denied_before_network(monkeypatch):
    def no_network(request):
        raise AssertionError("Denied destination must not be requested")

    mock_download(monkeypatch, no_network)
    for allowed_hosts in (frozenset(), frozenset({"other.example"})):
        assert "media_download_denied" in repr(
            await read_url(configuration=RunConfiguration(allowed_hosts=allowed_hosts))
        )


async def test_oversized_download_stops_reading_and_closes_stream(monkeypatch):
    async def run_case(preflight: bool):
        consumed = []
        closed = []

        class Stream(httpx2.AsyncByteStream):
            async def __aiter__(self):
                for chunk in (b"123", b"4567", b"never-read"):
                    consumed.append(chunk)
                    yield chunk

            async def aclose(self):
                closed.append(True)

        headers = {"content-type": "video/mp4"}
        if preflight:
            headers["content-length"] = "7"
        mock_download(monkeypatch, lambda request: httpx2.Response(200, headers=headers, stream=Stream()))
        assert "media_input_too_large" in repr(await read_url())
        assert consumed == ([] if preflight else [b"123", b"4567"])
        assert closed == [True]

    for preflight in (False, True):
        await run_case(preflight)


async def test_cancelled_download_propagates_and_closes_response(monkeypatch):
    import asyncio

    entered = asyncio.Event()
    closed = []

    class Stream(httpx2.AsyncByteStream):
        async def __aiter__(self):
            entered.set()
            await asyncio.Future()
            yield b"never"

        async def aclose(self):
            closed.append(True)

    mock_download(
        monkeypatch, lambda request: httpx2.Response(200, headers={"content-type": "video/mp4"}, stream=Stream())
    )
    task = asyncio.create_task(read_url())
    await entered.wait()
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert closed == [True]


async def test_partial_stream_payload_failure_is_not_replayed():
    calls = []

    async def respond(messages, info):
        calls.append(deepcopy(messages))
        yield "partial"
        raise ModelHTTPError(status_code=413, model_name="test", body="payload too large")

    model = SelfHealingModel(FunctionModel(stream_function=respond))
    history = [ModelRequest(parts=[UserPromptPart([BinaryContent(b"video", media_type="video/mp4")])])]
    snapshot = deepcopy(history)
    with pytest.raises(ModelHTTPError):
        async with model.request_stream(history, None, ModelRequestParameters()) as stream:
            async for _ in stream:
                pass
    assert len(calls) == 1 and history == snapshot


async def test_retry_respects_request_budget_and_builder_opt_out():
    from pydantic_ai.usage import UsageLimits

    for enabled in (False, True):
        seen = []

        async def respond(messages, info, *, seen=seen):
            seen.append(deepcopy(messages))
            raise ModelHTTPError(status_code=413, model_name="test", body="payload too large")
            yield "never"

        native = BinaryContent(b"video", media_type="video/mp4")
        executable = HarnessBuilder(self_healing_enabled=enabled).build(
            AgentSpec(model_characteristics=characteristics(), usage_limits=UsageLimits(request_limit=1)),
            output_type=str,
            model=FunctionModel(stream_function=respond),
        )
        result = await executable.run([native])
        assert result.status == "failed" and len(seen) == 1 and result.usage.requests == 1
        assert binary_videos(result.state.message_history) == [native]


async def test_repair_removes_inline_image_video_and_audio_but_leaves_documents_and_native_urls():
    calls = []

    def respond(messages, info):
        calls.append(deepcopy(messages))
        if len(calls) == 1:
            raise ModelHTTPError(status_code=413, model_name="test", body="payload too large")
        return ModelResponse(parts=[TextPart("done")])

    image = BinaryContent(b"image", media_type="image/png")
    video = BinaryContent(b"video", media_type="video/mp4")
    audio = BinaryContent(b"audio", media_type="audio/wav")
    retained = [
        BinaryContent(b"pdf", media_type="application/pdf"),
        VideoUrl(YOUTUBE),
    ]
    history = [
        ModelRequest(
            parts=[
                UserPromptPart((image, video, audio, *retained)),
                ToolReturnPart("read", (video, audio), tool_call_id="call"),
            ]
        )
    ]
    await SelfHealingModel(FunctionModel(respond)).request(history, None, ModelRequestParameters())
    assert len(calls) == 2 and not binary_videos(calls[1])
    assert calls[1][0].parts[0].content[3:] == tuple(retained)
    assert isinstance(calls[1][0].parts[1].content, tuple)
    assert "An audio file was removed" in repr(calls[1])
    assert "An image was removed" in repr(calls[1]) and "A video was removed" in repr(calls[1])


def test_video_defaults_keep_characteristics_serialization_compatible():
    legacy = HarnessModelCharacteristics(capabilities={ModelCapability.VIDEO_UNDERSTANDING})
    value = legacy.model_dump(mode="json")
    assert "url_input" not in value and "video_input" not in value
    assert HarnessModelCharacteristics.model_validate(value) == legacy
    with pytest.raises(ValueError):
        HarnessModelCharacteristics(video_input=None)
    with pytest.raises(ValueError):
        VideoInputPolicy(max_video_bytes=0)


@pytest.mark.parametrize(
    "status,body,count_before",
    [(413, "payload too large", False), (400, "Request payload size exceeds the limit", True)],
)
async def test_google_wire_inline_video_payload_repair_preserves_canonical_annotations(status, body, count_before):
    import json

    from a13n_harness.models import create_model_http_client
    from pydantic_ai.models.google import GoogleModel
    from pydantic_ai.providers.google import GoogleProvider
    from pydantic_ai.usage import UsageLimits

    payloads = []
    response = {
        "candidates": [{"content": {"role": "model", "parts": [{"text": "done"}]}, "finishReason": "STOP"}],
        "usageMetadata": {"promptTokenCount": 1, "candidatesTokenCount": 1, "totalTokenCount": 2},
        "modelVersion": "gemini-3.8-flash",
    }

    async def handle(request):
        if request.url.path.endswith(":countTokens"):
            return httpx2.Response(200, json={"totalTokens": 1})
        payloads.append(json.loads(request.content))
        if len(payloads) == 1:
            return httpx2.Response(
                status, json={"error": {"code": status, "message": body, "status": "INVALID_ARGUMENT"}}
            )
        return httpx2.Response(
            200, text=f"data: {json.dumps(response)}\n\n", headers={"content-type": "text/event-stream"}
        )

    native = BinaryContent(b"raw-video", media_type="video/mp4")
    annotation = ContentMetadata(display=False, source_id="attachment", file_id="file-one")
    async with create_model_http_client(transport=httpx2.MockTransport(handle)) as client:
        model = GoogleModel("gemini-3.8-flash", provider=GoogleProvider(api_key="test-only", http_client=client))
        executable = HarnessBuilder().build(
            AgentSpec(model_characteristics=characteristics()), output_type=str, model=model
        )
        result = await executable.run(
            ["Inspect", ContentItem(native, annotation)],
            usage_limits=UsageLimits(count_tokens_before_request=count_before),
        )
    assert result.output_or_raise() == "done" and result.usage.requests == 2
    assert len(payloads) == 2
    assert any(
        part.get("inlineData", {}).get("mime_type") == "video/mp4"
        for content in payloads[0]["contents"]
        for part in content["parts"]
    ), payloads[0]["contents"]
    assert not any("inlineData" in part for content in payloads[1]["contents"] for part in content["parts"])
    assert "A video was removed" in json.dumps(payloads[1])
    saved = [
        item
        for message in result.state.message_history
        if isinstance(message, ModelRequest)
        for item in request_input_content(message)
        if isinstance(item.value, BinaryContent)
    ]
    expected_annotation = annotation.model_copy(
        update={"a13n.input-provenance": {"kind": "task", "run_id": result.run_id}}
    )
    assert saved == [ContentItem(native, expected_annotation)] and native.vendor_metadata is None


@pytest.mark.parametrize("payload", [b"small", b"oversize"])
async def test_file_understanding_keeps_inline_video_budget_without_a_capability_declaration(payload):
    video = BinaryContent(payload, media_type="video/mp4", vendor_metadata={"fps": 1})
    delivered = []

    async def respond(messages, _):
        delivered.extend(messages)
        yield "ok"

    model = FunctionModel(stream_function=respond, profile=ModelProfile(supports_video_input=True))
    spec = AgentSpec(
        file_understanding=FileUnderstandingPolicy(),
        model_characteristics=HarnessModelCharacteristics(
            capabilities=set(), video_input=VideoInputPolicy(max_video_bytes=8)
        ),
    )
    result = await HarnessBuilder().build(spec, output_type=str, model=model).run([video])
    assert result.output_or_raise() == "ok"
    if len(payload) > 6:
        assert not binary_videos(delivered)
        assert "video_input_too_large" in repr(delivered)
    else:
        [projected] = binary_videos(delivered)
        assert projected is not video
        assert projected.data is video.data
        assert projected.vendor_metadata == video.vendor_metadata


def test_video_projection_detaches_recovery_envelopes_without_copying_tool_json(monkeypatch):
    from a13n_harness.filters import video_url
    from a13n_harness.models.self_healing import _drop_inline_media, strip_provider_native_state
    from pydantic_ai.messages import ThinkingPart, ToolCallPart

    payload = {"rows": [{"values": list(range(20))} for _ in range(100)]}
    for trigger in ("inline", "rejected-url"):
        native = BinaryContent(b"video", media_type="video/mp4", vendor_metadata={"nested": {"fps": 1}})
        source = native if trigger == "inline" else VideoUrl(VIDEO)
        history = [
            ModelResponse(
                parts=[ThinkingPart("reasoning"), ToolCallPart("lookup", {"nested": [1]}, id="provider-call")],
                provider_name="provider",
                provider_response_id="provider-response",
            ),
            ModelRequest(parts=[ToolReturnPart("lookup", payload)]),
            ModelRequest(parts=[UserPromptPart([source])], metadata={"application": {"source": "original"}}),
        ]
        snapshot = deepcopy(history)
        copied = []

        def copy_native_only(value, *, copied=copied):
            assert isinstance(value, (BinaryContent, VideoUrl))
            copied.append(value)
            return deepcopy(value)

        monkeypatch.setattr(video_url, "deepcopy", copy_native_only)
        projected = project_video_urls(history, characteristics())
        assert projected is not None
        assert projected[1].parts[0].content is payload
        for original, detached in zip(history, projected, strict=True):
            assert detached is not original
            assert detached.parts is not original.parts
            assert all(a is not b for a, b in zip(original.parts, detached.parts, strict=True))
        if trigger == "inline":
            assert copied == [native]
            projected_native = binary_videos(projected)[0]
            assert projected_native is not native
            assert projected_native.data is native.data
            projected_native.vendor_metadata["nested"]["fps"] = 2
            assert native.vendor_metadata["nested"]["fps"] == 1
            assert _drop_inline_media(projected) == 1
        else:
            assert not copied
        assert strip_provider_native_state(projected) > 0
        assert history == snapshot


async def test_read_audio_url_normalizes_mime_before_native_admission_and_validates_readers(monkeypatch):
    from unittest.mock import AsyncMock

    from a13n_harness import AudioInputPolicy
    from a13n_harness.metering import ModelUsageBinding
    from a13n_harness.toolsets.file_media import AgentMediaUnderstandingProvider
    from pydantic_ai.profiles import ModelProfile

    served = b"1234567"
    mock_download(
        monkeypatch, lambda _: httpx2.Response(200, content=served, headers={"content-type": "Audio/X-WAV; rate=16000"})
    )
    traits = HarnessModelCharacteristics(
        capabilities={ModelCapability.AUDIO_UNDERSTANDING}, audio_input=AudioInputPolicy(max_audio_bytes=8)
    )
    reader_calls = []

    def read(messages, _):
        reader_calls.append(messages[-1].parts[-1].content[-1])
        return ModelResponse(parts=[TextPart("understood")])

    supported = FunctionModel(
        read, model_name="reader", profile=ModelProfile(supported_audio_media_types=frozenset({"audio/wav"}))
    )
    rejects_wav = FunctionModel(
        read, model_name="serving", profile=ModelProfile(supported_audio_media_types=frozenset({"audio/ogg"}))
    )

    class StandaloneReader(AgentMediaUnderstandingProvider):
        async def understand(self, request, *, usage=None):
            # This isolated tool test has no Run, but the real reader checks still apply.
            return await super().understand(request)

    ctx = SimpleNamespace(
        model=supported,
        tool_call_id="test",
        deps=SimpleNamespace(
            model_characteristics=traits,
            configuration=RunConfiguration(),
            media_endpoint_policy=None,
            usage_attribution=ModelUsageBinding.standalone(source="test").ledger,
            file_media_understanding=StandaloneReader(models={"audio": supported}),
            record_provider_usage=AsyncMock(),
        ),
    )
    tool = MediaUrlToolset()
    url = "https://cdn.example.com/clip.wav"
    oversized = await tool.read_media_url(ctx, url)
    assert oversized["error"]["code"] == "media_input_too_large" and "6 source bytes" in repr(oversized)
    served = b"123456"
    attached = await tool.read_media_url(ctx, url)
    assert isinstance(attached, ToolReturn) and attached.content[0].media_type == "audio/wav"
    served = b"1234567"
    ctx.model = rejects_wav
    described = await tool.read_media_url(ctx, url)
    assert isinstance(described, ToolReturn) and described.return_value == "understood"
    assert reader_calls == [BinaryContent(served, media_type="audio/wav")]
    ctx.deps.file_media_understanding = StandaloneReader(models={"audio": rejects_wav})
    same = await tool.read_media_url(ctx, url)
    assert same["error"]["code"] == "media_understanding_reader_unsupported"
    ctx.deps.file_media_understanding = StandaloneReader(
        models={"audio": FunctionModel(read, model_name="different-but-incompatible", profile=rejects_wav.profile)}
    )
    incompatible = await tool.read_media_url(ctx, url)
    assert incompatible["error"]["code"] == "media_understanding_reader_unsupported"
    assert len(reader_calls) == 1
