from __future__ import annotations

import base64
import io
from collections.abc import AsyncIterator
from copy import deepcopy
from pathlib import Path

import pytest
from a13n_harness import (
    AgentSpec,
    HarnessBuilder,
    HarnessModelCharacteristics,
    HarnessState,
    ImageInputPolicy,
    RunBindings,
)
from a13n_harness.content import (
    ContentItem,
    ContentMetadata,
    annotate_prompt,
    content_items,
    input_request,
    prompt_content,
    request_input_content,
)
from a13n_harness.filters import ImageFilterCapability
from a13n_harness.filters import image as image_module
from a13n_harness.filters.image import _project_images
from a13n_harness.image_formats import ALLOWED_RASTER_FORMATS, register_heif_opener
from a13n_harness.models import SelfHealingModelCapability
from a13n_harness.toolsets.file_media import AgentMediaUnderstandingProvider, MediaUnderstandingRequest
from PIL import ExifTags, Image, PngImagePlugin
from pydantic_ai import Agent, BinaryContent, BinaryImage, ImageUrl, ToolReturn
from pydantic_ai.agent.spec import AgentSpec as NativeAgentSpec
from pydantic_ai.capabilities import Capability, ModelFallback
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextContent,
    TextPart,
    ThinkingPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.fallback import FallbackModel
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel
from pydantic_ai.profiles import ModelProfile

pytestmark = pytest.mark.anyio


async def test_noop_projection_does_not_copy_history(monkeypatch: pytest.MonkeyPatch) -> None:
    def unexpected_copy(value):
        del value
        pytest.fail("A no-op image projection must not deepcopy history")

    monkeypatch.setattr(image_module, "deepcopy", unexpected_copy)
    for content in ("text", ["text"], [ImageUrl("https://example.com/image.png")]):
        history = [ModelRequest(parts=[UserPromptPart(content)]), ModelResponse(parts=[TextPart("previous")])]
        assert _project_images(history, ImageInputPolicy()) is None


@pytest.mark.parametrize("split", [False, True])
async def test_png_compression_reuses_validated_pixels(split: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    from PIL import PngImagePlugin

    native = BinaryImage(_png((80, 2600 if split else 80)), media_type="image/png", identifier="source")
    decoded = 0
    original_load = PngImagePlugin.PngImageFile.load

    def counted_load(image, *args, **kwargs):
        nonlocal decoded
        if image.tile:
            decoded += 1
        return original_load(image, *args, **kwargs)

    monkeypatch.setattr(PngImagePlugin.PngImageFile, "load", counted_load)
    projected = _project_images(
        [ModelRequest(parts=[UserPromptPart([native])])],
        ImageInputPolicy(image_split_max_height=1000, image_split_overlap=100, max_image_dimension=40),
    )
    assert projected is not None
    assert decoded == 1
    assert len(_images(projected)) == (3 if split else 1)
    assert all(image.media_type == "image/jpeg" for image in _images(projected))


async def test_jpeg_resize_preserves_decoder_draft_pixels() -> None:
    buffer = io.BytesIO()
    with Image.effect_noise((512, 512), 50).convert("RGB") as image:
        image.save(buffer, format="JPEG")
    native = BinaryImage(buffer.getvalue(), media_type="image/jpeg")
    expected = io.BytesIO()
    with Image.open(io.BytesIO(native.data)) as image:
        image.thumbnail((32, 32), Image.Resampling.LANCZOS)
        image.save(expected, format="JPEG", quality=95, optimize=True)
    projected = _project_images(
        [ModelRequest(parts=[UserPromptPart([native])])], ImageInputPolicy(max_image_dimension=32, max_image_bytes=0)
    )
    assert projected is not None
    assert _images(projected)[0].data == expected.getvalue()


def _png(size: tuple[int, int], *, mode: str = "RGB", color: object = "red") -> bytes:
    with Image.new(mode, size, color) as image:
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
    return buffer.getvalue()


def _animated(format: str = "GIF", size: tuple[int, int] = (20, 5000)) -> bytes:
    frames = [Image.new("RGB", size, color) for color in ("red", "blue")]
    buffer = io.BytesIO()
    try:
        frames[0].save(buffer, format=format, save_all=True, append_images=frames[1:], loop=0)
    finally:
        for frame in frames:
            frame.close()
    return buffer.getvalue()


def _images(messages: list[ModelMessage] | tuple[ModelMessage, ...]) -> list[BinaryContent | ImageUrl]:
    found = []
    for message in messages:
        if not isinstance(message, ModelRequest):
            continue
        for part in message.parts:
            if not isinstance(part, (UserPromptPart, ToolReturnPart)):
                continue
            items = part.content if isinstance(part.content, (list, tuple)) else [part.content]
            found.extend(
                item
                for item in items
                if isinstance(item, ImageUrl) or (isinstance(item, BinaryContent) and item.is_image)
            )
    return found


async def _project(
    history: list[ModelMessage], policy: ImageInputPolicy
) -> tuple[list[ModelMessage], list[ModelMessage]]:
    seen: list[list[ModelMessage]] = []

    def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        del info
        seen.append(deepcopy(messages))
        return ModelResponse(parts=[TextPart("done")])

    agent = Agent(FunctionModel(respond), capabilities=[ImageFilterCapability(policy)])
    coherent: list[ModelMessage] = []
    for message in history:
        if isinstance(message, ModelRequest):
            calls = [
                ToolCallPart(part.tool_name, {}, tool_call_id=part.tool_call_id)
                for part in message.parts
                if isinstance(part, ToolReturnPart)
            ]
            if calls:
                coherent.append(ModelResponse(parts=calls))
        coherent.append(message)
    result = await agent.run("Inspect", message_history=coherent)
    assert result.output == "done"
    return seen[0], result.all_messages()


async def test_split_geometry_overlap_and_native_identity() -> None:
    with Image.new("RGB", (12, 2600)) as original:
        original.putdata([(y % 256, y // 256, 0) for y in range(2600) for _ in range(12)])
        buffer = io.BytesIO()
        original.save(buffer, format="PNG")
        data = buffer.getvalue()
        for surface in ("user", "tool-scalar", "tool-list"):
            native = BinaryImage(
                data, media_type="image/png", identifier="original", vendor_metadata={"detail": "high"}
            )
            part = (
                UserPromptPart(("before", native, "after"))
                if surface == "user"
                else ToolReturnPart(
                    "view",
                    native if surface == "tool-scalar" else ["before", native, "after"],
                    tool_call_id="view-1",
                )
            )
            history = [ModelRequest(parts=[part])]
            seen, retained = await _project(
                history,
                ImageInputPolicy(
                    image_split_max_height=1000, image_split_overlap=100, max_image_bytes=0, max_image_dimension=0
                ),
            )
            images = _images(seen)
            assert [image.identifier for image in images] == [
                "original-segment-1",
                "original-segment-2",
                "original-segment-3",
            ]
            assert len({image.identifier for image in images}) == 3
            for image, top, bottom in zip(images, (0, 900, 1800), (1000, 1900, 2600), strict=True):
                assert isinstance(image, BinaryImage)
                assert image.vendor_metadata == {"detail": "high"}
                with Image.open(io.BytesIO(image.data)) as decoded, original.crop((0, top, 12, bottom)) as expected:
                    assert decoded.size == expected.size
                    assert decoded.tobytes() == expected.tobytes()
            assert _images(retained) == [native]
            assert _images(history) == [native]
            assert native.identifier == "original"
            projected_part = next(message for message in seen if isinstance(message, ModelRequest)).parts[0]
            assert isinstance(projected_part, (UserPromptPart, ToolReturnPart))
            if surface == "user":
                assert isinstance(projected_part.content, tuple)
                assert projected_part.content[0] == "before" and projected_part.content[-1] == "after"


async def test_split_prompt_annotations_follow_segments_without_changing_history() -> None:
    native = BinaryImage(_png((12, 2600)), media_type="image/png", identifier="attachment")
    items = [
        ContentItem("before", ContentMetadata(source_id="authored-before")),
        ContentItem(native, ContentMetadata(display=False, source_id="attachment", media=True, file_id="file-one")),
        ContentItem("after", ContentMetadata(source_id="authored-after")),
    ]
    for shape, max_images in ((list, 1), (tuple, 20)):
        request = input_request(items, metadata={"application": {"reference": "retained"}})
        request.parts[0].content = shape(request.parts[0].content)
        original = deepcopy(request)
        messages = _project_images(
            [request],
            ImageInputPolicy(image_split_max_height=1000, image_split_overlap=100, max_images=max_images),
        )
        assert messages is not None
        projected = messages[0]
        assert isinstance(projected, ModelRequest)
        annotated = prompt_content(projected, 0)
        assert [item.metadata for item in annotated] == [
            items[0].metadata,
            *([items[1].metadata] * 3),
            items[2].metadata,
        ]
        assert annotated[0].value == "before" and annotated[-1].value == "after"
        assert isinstance(projected.parts[0].content, shape)
        assert projected.metadata["application"] == {"reference": "retained"}
        assert request == original
        assert prompt_content(request, 0) == items
        assert request.metadata == original.metadata


async def test_default_split_threshold() -> None:
    for height, expected_count in ((4096, 1), (5000, 2)):
        native = BinaryContent(_png((12, height)), media_type="image/png")
        seen, retained = await _project([ModelRequest(parts=[UserPromptPart([native])])], ImageInputPolicy())
        assert len(_images(seen)) == expected_count
        assert _images(retained) == [native]
        if expected_count == 1:
            assert _images(seen) == [native]


async def test_prepared_segments_are_compressed_then_counted_newest_first() -> None:
    native = BinaryContent(_png((200, 2600)), media_type="image/png", identifier="long")
    seen, retained = await _project(
        [ModelRequest(parts=[UserPromptPart([native])])],
        ImageInputPolicy(image_split_max_height=1000, image_split_overlap=100, max_image_dimension=100, max_images=2),
    )
    images = _images(seen)
    assert [image.identifier for image in images] == ["long-segment-2", "long-segment-3"]
    assert all(isinstance(image, BinaryContent) and image.media_type == "image/jpeg" for image in images)
    for image in images:
        with Image.open(io.BytesIO(image.data)) as decoded:
            assert max(decoded.size) <= 100
    assert _images(retained) == [native]


async def test_count_policy_keeps_latest_across_user_and_tool_parts_without_counting_corruption() -> None:
    old = ImageUrl("https://example.com/old.png")
    first = BinaryContent(_png((20, 20)), media_type="image/png", identifier="first")
    last = ImageUrl("data:image/png;base64," + base64.b64encode(first.data).decode(), identifier="last")
    corrupt = BinaryContent(b"invalid image", media_type="image/png")
    history = [
        ModelRequest(parts=[UserPromptPart([old])]),
        ModelResponse(parts=[TextPart("previous")]),
        ModelRequest(parts=[ToolReturnPart("view", [first], tool_call_id="view-1"), UserPromptPart([last, corrupt])]),
    ]
    seen, retained = await _project(history, ImageInputPolicy(max_images=2))
    assert _images(seen) == [first, last]
    assert "max_images=2" in str(seen[0].parts[0].content)
    assert "broken or corrupted" in str(seen)
    assert _images(retained) == [old, first, last, corrupt]
    assert history[0].parts[0].content == [old]


@pytest.mark.parametrize(
    ("corruption", "surface", "streaming"),
    [
        ("png-crc", "user", False),
        ("jpeg-truncated", "tool-list", True),
    ],
)
async def test_corrupt_images_do_not_consume_count_or_mutate_canonical_history(
    corruption: str, surface: str, streaming: bool
) -> None:
    if corruption == "png-crc":
        damaged = bytearray(_png((32, 32)))
        damaged[damaged.index(b"IDAT") + 4] ^= 1
        data = bytes(damaged)
        media_type = "image/png"
        with Image.open(io.BytesIO(data)) as source, pytest.raises(SyntaxError):
            source.verify()
    else:
        buffer = io.BytesIO()
        with Image.new("RGB", (32, 32), "red") as source:
            source.save(buffer, format="JPEG")
        data = buffer.getvalue()[:-2]
        media_type = "image/jpeg"
        with Image.open(io.BytesIO(data)) as source:
            source.verify()
        with Image.open(io.BytesIO(data)) as source, pytest.raises(OSError):
            source.load()
    native = BinaryImage(data, media_type=media_type, identifier="corrupt", vendor_metadata={"source": "retained"})
    old = ImageUrl("https://example.com/valid-old.png")
    history: list[ModelMessage] = [
        ModelRequest(parts=[UserPromptPart([old])]),
        ModelResponse(parts=[TextPart("previous")]),
    ]
    if surface == "user":
        history.append(ModelRequest(parts=[UserPromptPart([native])]))
    else:
        history.extend(
            [
                ModelResponse(parts=[ToolCallPart("view", {}, tool_call_id="view-1")]),
                ModelRequest(
                    parts=[
                        ToolReturnPart("view", native if surface == "tool-scalar" else [native], tool_call_id="view-1")
                    ]
                ),
            ]
        )
    original = deepcopy(history)
    previous = HarnessState.new(message_history=tuple(history))
    seen: list[list[ModelMessage]] = []

    async def respond(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del info
        seen.append(deepcopy(messages))
        yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(model_characteristics=HarnessModelCharacteristics(image_input=ImageInputPolicy(max_images=1))),
        output_type=str,
        model=FunctionModel(stream_function=respond),
    )
    if streaming:
        async with executable.stream("Inspect", previous_state=previous, bindings=RunBindings.embedded()) as run:
            async for _ in run:
                pass
            result = run.result
            assert result is not None
    else:
        result = await executable.run("Inspect", previous_state=previous, bindings=RunBindings.embedded())
    assert result.output_or_raise() == "done"
    assert _images(seen[0]) == [old]
    assert "broken or corrupted" in str(seen[0])
    assert "max_images=1" not in str(seen[0])
    assert result.state is not None
    assert _images(result.state.message_history) == [old, native]
    assert _images(result.all_messages()) == [old, native]
    assert previous.message_history == tuple(original)
    assert history == original
    assert native.data == data and native.vendor_metadata == {"source": "retained"}


async def test_dimension_only_compression_is_proportional_and_preserves_identity() -> None:
    for size in ((8100, 81), (81, 8100)):
        native = BinaryImage(_png(size), media_type="image/png", identifier="same", vendor_metadata={"detail": "low"})
        seen, _ = await _project(
            [ModelRequest(parts=[UserPromptPart([native])])],
            ImageInputPolicy(split_large_images=False, max_image_bytes=0),
        )
        image = _images(seen)[0]
        assert isinstance(image, BinaryImage)
        assert image.media_type == "image/jpeg"
        assert image.identifier == "same" and image.vendor_metadata == {"detail": "low"}
        with Image.open(io.BytesIO(image.data)) as decoded:
            assert decoded.size == ((8000, 80) if size[0] > size[1] else (80, 8000))


async def test_encoded_byte_budget_not_raw_byte_budget_triggers_compression() -> None:
    data = _png((500, 500))
    encoded_limit = len(data)
    native = BinaryContent(data, media_type="image/png")
    seen, retained = await _project(
        [ModelRequest(parts=[ToolReturnPart("view", native, tool_call_id="view-1")])],
        ImageInputPolicy(split_large_images=False, max_image_bytes=encoded_limit, max_image_dimension=0),
    )
    image = _images(seen)[0]
    assert isinstance(image, BinaryContent)
    assert image.data != data
    assert len(image.data) <= (encoded_limit // 4) * 3
    assert len(base64.b64encode(image.data)) <= encoded_limit
    assert _images(retained) == [native]


async def test_impossible_encoded_limits_replace_images_with_explanation() -> None:
    native = BinaryContent(_png((20, 20)), media_type="image/png")
    for encoded_limit in (3, 4):
        seen, retained = await _project(
            [ModelRequest(parts=[UserPromptPart([native])])],
            ImageInputPolicy(max_image_bytes=encoded_limit),
        )
        assert _images(seen) == []
        assert "could not be prepared" in str(seen[0].parts[0].content)
        assert len(_images(retained)) == 1


async def test_exact_dimension_and_disabled_compression_keep_bytes() -> None:
    native = BinaryContent(_png((8000, 80)), media_type="image/png")
    history = [ModelRequest(parts=[UserPromptPart([native])])]
    for policy in (
        ImageInputPolicy(split_large_images=False),
        ImageInputPolicy(split_large_images=False, max_image_bytes=0, max_image_dimension=0),
    ):
        seen, _ = await _project(history, policy)
        assert _images(seen) == [native]


async def test_transparency_is_composited_onto_white_when_jpeg_is_needed() -> None:
    native = BinaryContent(_png((200, 200), mode="RGBA", color=(255, 0, 0, 0)), media_type="image/png")
    seen, _ = await _project(
        [ModelRequest(parts=[UserPromptPart([native])])], ImageInputPolicy(max_image_dimension=100)
    )
    with Image.open(io.BytesIO(_images(seen)[0].data)) as decoded:
        assert decoded.mode == "RGB"
        assert all(channel > 250 for channel in decoded.getpixel((50, 50)))


async def test_animation_is_not_flattened_by_splitting_or_compression() -> None:
    for format, media_type in (("GIF", "image/gif"), ("WEBP", "image/webp")):
        native = BinaryContent(_animated(format), media_type=media_type)
        history = [ModelRequest(parts=[UserPromptPart([native])])]
        seen, _ = await _project(history, ImageInputPolicy())
        assert _images(seen) == [native]
        seen, _ = await _project(history, ImageInputPolicy(max_image_dimension=100))
        assert _images(seen) == []
        assert "could not be prepared" in str(seen[0].parts[0].content)


async def test_gif_policy_applies_after_counting_and_preserves_other_images() -> None:
    native = BinaryContent(_animated(size=(20, 20)), media_type="image/gif")
    url = ImageUrl("https://example.com/unchanged.gif")
    seen, retained = await _project(
        [ModelRequest(parts=[ToolReturnPart("view", [native, url], tool_call_id="view-1")])],
        ImageInputPolicy(support_gif=False),
    )
    assert _images(seen) == [url]
    assert "does not support GIF" in str(seen)
    assert _images(retained) == [native, url]


async def test_processing_pixel_limit_rejects_before_decoding_large_image(monkeypatch: pytest.MonkeyPatch) -> None:
    native = BinaryContent(_png((9000, 9000), mode="1", color=0), media_type="image/png")

    def fail_load(*args, **kwargs):
        pytest.fail("source pixels must not be decoded above the processing bound")

    monkeypatch.setattr(Image.Image, "load", fail_load)
    for policy in (
        ImageInputPolicy(),
        ImageInputPolicy(split_large_images=False, max_image_bytes=0, max_image_dimension=0),
    ):
        seen, retained = await _project([ModelRequest(parts=[UserPromptPart([native])])], policy)
        assert _images(seen) == []
        assert "could not be prepared" in str(seen[0].parts[0].content)
        assert _images(retained) == [native]


async def test_nested_tool_json_is_not_reinterpreted_as_model_image_content() -> None:
    native = BinaryContent(_png((12, 5000)), media_type="image/png")
    nested = {"items": [native], "tuple": (native,)}
    history = [ModelRequest(parts=[ToolReturnPart("view", [nested, (native,)], tool_call_id="view-1")])]
    seen, retained = await _project(history, ImageInputPolicy(max_images=0))
    assert next(message for message in seen if isinstance(message, ModelRequest)).parts[0].content == [
        nested,
        (native,),
    ]
    assert next(message for message in retained if isinstance(message, ModelRequest)).parts[0].content == [
        nested,
        (native,),
    ]
    assert history[0].parts[0].content == [nested, (native,)]


@pytest.mark.parametrize(
    ("model_source", "streaming"), [("definition", False), ("resolver", True), ("inference", False)]
)
async def test_default_builder_filter_preserves_original_files_and_history_across_continuation(
    model_source: str, streaming: bool, monkeypatch: pytest.MonkeyPatch, tmp_path: Path
) -> None:
    source = tmp_path / "original.png"
    data = _png((12, 5000))
    source.write_bytes(data)
    native = BinaryImage(data, media_type="image/png", identifier="attachment", vendor_metadata={"custom": "retained"})
    seen: list[list[ModelMessage]] = []

    async def respond(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del info
        seen.append(deepcopy(messages))
        yield "done"

    model = FunctionModel(stream_function=respond)
    if model_source == "inference":
        monkeypatch.setattr("a13n_harness.builder.infer_model", lambda *args, **kwargs: model)
    executable = HarnessBuilder().build(
        AgentSpec(model=None if model_source == "definition" else "logical:image"),
        model=model if model_source == "definition" else None,
        output_type=str,
    )
    bindings = RunBindings.embedded(
        model_resolver=(lambda ctx, model_id: _resolve(model)) if model_source == "resolver" else None
    )
    previous = HarnessState.new(
        message_history=(ModelRequest(parts=[UserPromptPart([native])]), ModelResponse(parts=[TextPart("old")]))
    )
    if streaming:
        async with executable.stream("continue", previous_state=previous, bindings=bindings) as run:
            async for _ in run:
                pass
            result = run.result
            assert result is not None
    else:
        result = await executable.run("continue", previous_state=previous, bindings=bindings)
    assert result.output_or_raise() == "done"
    assert len(_images(seen[0])) == 2
    assert result.state is not None
    assert _images(result.state.message_history) == [native]
    assert _images(result.all_messages()) == [native]
    assert _images(previous.message_history) == [native]
    await executable.run("again", previous_state=result.state, bindings=bindings)
    assert len(_images(seen[-1])) == 2
    assert source.read_bytes() == data
    assert native.data == data and native.identifier == "attachment"
    assert native.vendor_metadata == {"custom": "retained"}


async def _resolve(model: FunctionModel) -> FunctionModel:
    return model


async def test_agent_spec_policy_and_opt_out() -> None:
    native = BinaryContent(_png((12, 5000)), media_type="image/png")
    for spec, expected_count in (
        (AgentSpec(model_characteristics=HarnessModelCharacteristics(image_input=None)), 1),
        (NativeAgentSpec(), 2),
        (AgentSpec(model_characteristics=HarnessModelCharacteristics(image_input=ImageInputPolicy(max_images=0))), 0),
    ):
        observed: list[int] = []

        async def respond(messages: list[ModelMessage], info: AgentInfo, *, observed=observed) -> AsyncIterator[str]:
            del info
            observed.append(len(_images(messages)))
            yield "done"

        executable = HarnessBuilder().build(spec, output_type=str, model=FunctionModel(stream_function=respond))
        result = await executable.run([native], bindings=RunBindings.embedded())
        assert result.output_or_raise() == "done"
        assert observed == [expected_count]


async def test_authored_image_capability_replaces_builder_default() -> None:
    native = BinaryContent(_png((12, 5000)), media_type="image/png")
    for policy in (ImageInputPolicy(), ImageInputPolicy(max_images=0), None):
        observed = []

        async def respond(messages: list[ModelMessage], info: AgentInfo, *, observed=observed) -> AsyncIterator[str]:
            del info
            observed.extend(_images(messages))
            yield "done"

        executable = HarnessBuilder().build(
            AgentSpec(model_characteristics=HarnessModelCharacteristics(image_input=policy)),
            output_type=str,
            model=FunctionModel(stream_function=respond),
            capabilities=(ImageFilterCapability(ImageInputPolicy(split_large_images=False)),),
        )
        result = await executable.run([native], bindings=RunBindings.embedded())
        assert result.output_or_raise() == "done"
        assert observed == [native]


async def test_real_function_tool_attachment_uses_the_same_request_filter() -> None:
    native = BinaryImage(_png((12, 5000)), media_type="image/png", identifier="tool")
    seen = []

    def view() -> ToolReturn:
        return ToolReturn("original reference", content=[native])

    async def respond(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        del info
        seen.append(deepcopy(messages))
        if len(seen) == 1:
            yield {0: DeltaToolCall(name="view", json_args="{}", tool_call_id="view-1")}
        else:
            yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=respond),
        capabilities=(Capability(tools=[view], id="test.view"),),
    )
    result = await executable.run("View the file", bindings=RunBindings.embedded())
    assert result.output_or_raise() == "done"
    assert len(_images(seen[-1])) == 2
    assert _images(result.all_messages()) == [native]


async def test_auxiliary_image_target_selects_its_own_policy() -> None:
    native = _png((12, 5000))
    for policy, expected_count in ((ImageInputPolicy(), 2), (ImageInputPolicy(max_images=1), 1), (None, 1)):
        observed = []

        def respond(messages: list[ModelMessage], info: AgentInfo, *, observed=observed) -> ModelResponse:
            del info
            observed.append(len(_images(messages)))
            return ModelResponse(parts=[TextPart("image analysis")])

        provider = AgentMediaUnderstandingProvider(models={"image": FunctionModel(respond)}, image_input=policy)
        result = await provider.understand(
            MediaUnderstandingRequest(
                kind="image", media_type="image/png", source_name="image.png", source_bytes=native
            )
        )
        assert result.text == "image analysis"
        assert observed == [expected_count]


def test_image_policy_rejects_invalid_limits() -> None:
    for configuration in (
        {"image_split_overlap": 4096},
        {"image_split_max_height": 0},
        {"max_image_bytes": -1},
        {"max_images": -1},
        {"image_retention_ratio": 0},
        {"image_retention_ratio": -0.1},
        {"image_retention_ratio": 1.01},
        {"image_retention_ratio": float("nan")},
        {"image_retention_ratio": float("inf")},
    ):
        with pytest.raises(ValueError):
            ImageInputPolicy.model_validate(configuration)


def test_image_policy_has_validated_native_spec_round_trip_and_schema() -> None:
    import json

    policy = ImageInputPolicy(max_images=3, split_large_images=False, image_retention_ratio=0.75)
    characteristics = HarnessModelCharacteristics(image_input=policy)
    spec = AgentSpec(model_characteristics=characteristics)
    assert AgentSpec.model_validate_json(spec.model_dump_json()).model_characteristics == characteristics
    disabled = spec.with_updates(model_characteristics=characteristics.model_copy(update={"image_input": None}))
    assert disabled.model_characteristics is not None and disabled.model_characteristics.image_input is None
    assert spec.model_characteristics == characteristics
    schema = AgentSpec.model_json_schema_with_capabilities()
    assert "image_filter" not in schema["properties"] and "image_filter" not in AgentSpec.model_fields
    assert schema["$defs"]["HarnessModelCharacteristics"]["properties"]["image_input"]["anyOf"] == [
        {"$ref": "#/$defs/ImageInputPolicy"},
        {"type": "null"},
    ]
    assert schema["$defs"]["ImageInputPolicy"]["properties"]["max_image_bytes"]["default"] == 5 * 1024 * 1024
    assert schema["$defs"]["ImageInputPolicy"]["properties"]["image_retention_ratio"]["default"] == 0.6

    legacy = (
        '{"capabilities":["audio_understanding","image_understanding"],'
        '"context_window_tokens":32000,"proactive_context_management_threshold":0.65,"compact_threshold":0.9}'
    )
    for image_input in ({}, {"image_input": {}}):
        parsed = HarnessModelCharacteristics.model_validate({**json.loads(legacy), **image_input})
        assert parsed.image_input == ImageInputPolicy()
        assert parsed.model_dump_json() == legacy
        assert "image_input" not in parsed.model_dump()

    explicit_null = HarnessModelCharacteristics(image_input=None)
    assert explicit_null.model_dump(mode="json")["image_input"] is None
    assert HarnessModelCharacteristics.model_validate_json(explicit_null.model_dump_json()).image_input is None
    null_spec = AgentSpec(model_characteristics=explicit_null)
    assert AgentSpec.model_validate_json(null_spec.model_dump_json()).model_characteristics == explicit_null


async def test_encoder_failure_becomes_request_only_explanation(monkeypatch: pytest.MonkeyPatch) -> None:
    native = BinaryContent(_png((100, 100)), media_type="image/png")

    def fail_save(*args, **kwargs):
        raise OSError("encoding failed")

    monkeypatch.setattr(Image.Image, "save", fail_save)
    seen, retained = await _project(
        [ModelRequest(parts=[UserPromptPart([native])])], ImageInputPolicy(max_image_dimension=50)
    )
    assert _images(seen) == []
    assert "could not be prepared" in str(seen[0].parts[0].content)
    assert _images(retained) == [native]


async def test_cmyk_jpeg_can_be_split_without_losing_spatial_coverage() -> None:
    buffer = io.BytesIO()
    with Image.new("CMYK", (20, 5000), (0, 255, 255, 0)) as source:
        source.save(buffer, format="JPEG")
    native = BinaryContent(buffer.getvalue(), media_type="image/jpeg", identifier="cmyk")
    seen, retained = await _project([ModelRequest(parts=[UserPromptPart([native])])], ImageInputPolicy())
    images = _images(seen)
    assert len(images) == 2
    for image, height in zip(images, (4096, 954), strict=True):
        with Image.open(io.BytesIO(image.data)) as decoded:
            assert decoded.size == (20, height)
            assert decoded.mode == "RGB"
    assert _images(retained) == [native]


async def test_detected_binary_format_drives_gif_policy_without_rewriting_original_metadata() -> None:
    native = BinaryContent(_animated(size=(20, 20)), media_type="image/png", vendor_metadata={"custom": "source"})
    seen, retained = await _project(
        [ModelRequest(parts=[UserPromptPart([native])])], ImageInputPolicy(support_gif=False)
    )
    assert _images(seen) == []
    assert "does not support GIF" in str(seen[0].parts[0].content)
    assert _images(retained) == [native]
    assert native.media_type == "image/png" and native.vendor_metadata == {"custom": "source"}


async def test_default_image_filter_and_self_healing_compose_once_without_changing_history() -> None:
    native = BinaryImage(_png((12, 5000)), media_type="image/png", identifier="original")
    reasoning = ThinkingPart(content="retained reasoning", id="rs_old")
    history = (
        ModelRequest(parts=[UserPromptPart([native])]),
        ModelResponse(parts=[reasoning, TextPart("previous")]),
    )
    original = deepcopy(history)
    previous = HarnessState.new(message_history=history)
    seen: list[list[ModelMessage]] = []

    async def respond(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del info
        seen.append(deepcopy(messages))
        if len(seen) == 1:
            raise ModelHTTPError(
                status_code=404,
                model_name="image-test",
                body={"code": 5008, "message": "Item with id 'rs_old' not found."},
            )
        yield "recovered"

    executable = HarnessBuilder().build(AgentSpec(), output_type=str, model=FunctionModel(stream_function=respond))
    leaves = []
    executable._agent.root_capability.apply(leaves.append)
    assert sum(isinstance(capability, ImageFilterCapability) for capability in leaves) == 1
    assert sum(isinstance(capability, SelfHealingModelCapability) for capability in leaves) == 1
    result = await executable.run("Continue", previous_state=previous, bindings=RunBindings.embedded())
    assert result.output_or_raise() == "recovered"
    assert len(seen) == 2
    for messages in seen:
        assert [image.identifier for image in _images(messages)] == ["original-segment-1", "original-segment-2"]
    assert any(isinstance(part, ThinkingPart) for message in seen[0] for part in message.parts)
    assert not any(isinstance(part, ThinkingPart) for message in seen[1] for part in message.parts)
    assert result.usage.requests == 2
    assert result.state is not None
    assert _images(result.state.message_history) == [native]
    assert result.state.message_history[:2] == original
    assert previous.message_history == original and history == original


async def test_resumed_image_splitting_ignores_unusable_annotation_containers() -> None:
    native = BinaryImage(_png((20, 5000)), media_type="image/png", identifier="attachment")
    for content_annotations in (None, "invalid"):
        previous = HarnessState.new(
            message_history=(
                ModelRequest(parts=[UserPromptPart([native])], metadata={"a13n.content": content_annotations}),
                ModelResponse(parts=[TextPart("previous response")]),
            )
        )
        original = previous.model_dump_json()

        async def respond(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
            assert [image.identifier for image in _images(messages)] == [
                "attachment-segment-1",
                "attachment-segment-2",
            ]
            media = [
                item
                for message in messages
                if isinstance(message, ModelRequest)
                for item in request_input_content(message)
                if isinstance(item.value, BinaryContent)
            ]
            assert [item.metadata for item in media] == [ContentMetadata(), ContentMetadata()]
            yield "done"

        executable = HarnessBuilder().build(AgentSpec(), output_type=str, model=FunctionModel(stream_function=respond))
        result = await executable.run("Continue", previous_state=previous)
        assert result.output_or_raise() == "done"
        assert _images(result.state.message_history) == [native]
        assert previous.model_dump_json() == original


@pytest.mark.parametrize(("annotated_input", "streaming"), [(False, False), (True, True)])
async def test_default_builder_split_images_retry_oversized_payload_without_changing_input(
    streaming: bool, annotated_input: bool
) -> None:
    native = BinaryImage(
        _png((10, 5000)), media_type="image/png", identifier="attachment", vendor_metadata={"detail": "high"}
    )
    input = ["look", native, "after"]
    if annotated_input:
        input = [
            ContentItem("look", ContentMetadata(source_id="authored-before")),
            ContentItem(
                native,
                ContentMetadata(display=False, source_id="attachment", media=True, file_id="file-one"),
            ),
            ContentItem("after", ContentMetadata(source_id="authored-after")),
        ]
    original = deepcopy(input)
    expected = content_items(input)
    seen: list[list[ModelMessage]] = []

    async def respond(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del info
        seen.append(deepcopy(messages))
        if len(seen) == 1:
            raise ModelHTTPError(status_code=413, model_name="image-test", body="payload too large")
        yield "recovered"

    executable = HarnessBuilder().build(AgentSpec(), output_type=str, model=FunctionModel(stream_function=respond))
    if streaming:
        async with executable.stream(input, bindings=RunBindings.embedded()) as run:
            async for _ in run:
                pass
            result = run.result
            assert result is not None
    else:
        result = await executable.run(input, bindings=RunBindings.embedded())
    assert result.output_or_raise() == "recovered"
    assert len(seen) == 2 and result.usage.requests == 2
    assert [image.identifier for image in _images(seen[0])] == ["attachment-segment-1", "attachment-segment-2"]
    assert _images(seen[1]) == []
    expected = [
        ContentItem(
            item.value,
            item.metadata.model_copy(update={"a13n.input-provenance": {"kind": "task", "run_id": result.run_id}}),
        )
        for item in expected
    ]
    for attempt, messages in enumerate(seen):
        items = [
            item for message in messages if isinstance(message, ModelRequest) for item in request_input_content(message)
        ]
        assert expected[0] in items and expected[-1] in items
        media = [
            item
            for item in items
            if isinstance(item.value, BinaryContent)
            or (isinstance(item.value, TextContent) and "provider's size limit" in item.value.content)
        ]
        assert len(media) == 2
        metadata = expected[1].metadata
        if attempt == 1:
            metadata = metadata.model_copy(update={"display": False, "source_id": "a13n.model.self-healing"})
        assert [item.metadata for item in media] == [metadata, metadata]
    assert result.state is not None
    canonical = [
        item
        for message in result.state.message_history
        if isinstance(message, ModelRequest)
        for item in request_input_content(message)
        if isinstance(item.value, BinaryContent) or item.value in ("look", "after")
    ]
    assert canonical == expected
    assert _images(result.all_messages()) == [native]
    assert input == original
    assert native == (original[1].value if annotated_input else original[1])


async def test_batch_eviction_keeps_prefix_stable_across_reconstructed_runs() -> None:
    seen: list[list[ModelMessage]] = []

    async def respond(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del info
        seen.append(deepcopy(messages))
        yield "done"

    history: list[ModelMessage] = []
    sources = []
    data = _png((12, 12))
    for count in range(1, 32):
        native = (
            BinaryImage(data, media_type="image/png", identifier=f"image-{count}")
            if count % 2
            else ImageUrl(f"https://example.com/{count}.png", identifier=f"image-{count}")
        )
        sources.append(native)

        # Reconstructing the capability must reproduce the same eviction boundary across run & stream.
        def respond_sync(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
            del info
            seen.append(deepcopy(messages))
            return ModelResponse(parts=[TextPart("done")])

        agent = Agent(FunctionModel(respond_sync, stream_function=respond), capabilities=[ImageFilterCapability()])
        if count % 5 == 0:
            async with agent.run_stream([native], message_history=history) as result:
                await result.get_output()
                history = result.all_messages()
        else:
            result = await agent.run([native], message_history=history)
            history = result.all_messages()
        removed = 0 if count <= 20 else (9 if count <= 29 else 18)
        assert [item.identifier for item in _images(seen[-1])] == [
            f"image-{index}" for index in range(removed + 1, count + 1)
        ]
        assert _images(history) == sources
        if count > 1 and count not in {21, 30}:
            assert seen[-1][: len(seen[-2])] == seen[-2]


def test_configured_batch_retention() -> None:
    for maximum, ratio, count, expected in (
        (20, 0.6, 100, 19),
        (20, 1.0, 21, 20),
        (20, 1.0, 100, 20),
        (20, 0.5, 21, 10),
        (20, 0.75, 21, 15),
        (3, 0.6, 4, 2),
        (2, 0.6, 3, 2),
        (1, 0.6, 2, 1),
        (20, 0.01, 21, 1),
        (0, 0.6, 4, 0),
    ):
        images = [ImageUrl(f"https://example.com/{index}.png") for index in range(count)]
        history = [ModelRequest(parts=[UserPromptPart(images)])]
        policy = ImageInputPolicy(max_images=maximum, image_retention_ratio=ratio)
        projected = _project_images(history, policy)
        actual = _images(projected if projected is not None else history)
        assert actual == (images[-expected:] if expected else [])
        assert _images(history) == images


def test_batch_count_includes_segments_and_urls_but_not_corrupt_images() -> None:
    old = ImageUrl("https://example.com/old.png")
    tall = BinaryImage(_png((12, 2600)), media_type="image/png", identifier="tall")
    last = ImageUrl("https://example.com/last.png")
    history = [
        ModelRequest(parts=[UserPromptPart([old, BinaryContent(b"broken", media_type="image/png")])]),
        ModelRequest(parts=[ToolReturnPart("view", tall, tool_call_id="view-1"), UserPromptPart([last])]),
    ]
    policy = ImageInputPolicy(max_images=4, image_split_max_height=1000, image_split_overlap=100)
    projected = _project_images(history, policy)
    assert projected is not None
    assert [image.identifier for image in _images(projected)] == ["tall-segment-2", "tall-segment-3", last.identifier]
    assert "broken or corrupted" in str(projected)
    # Compacted/replaced history establishes a new count, not a stale cursor.
    compacted = [ModelRequest(parts=[UserPromptPart([last])])]
    assert _project_images(compacted, policy) is None


def test_image_projection_does_not_deepcopy_unrelated_tool_payloads(monkeypatch: pytest.MonkeyPatch) -> None:
    payload = {"rows": [{"values": list(range(100))} for _ in range(100)]}
    native = BinaryImage(_png((12, 12)), media_type="image/png", vendor_metadata={"custom": {"detail": "source"}})
    history = [
        ModelRequest(parts=[ToolReturnPart("query", payload, tool_call_id="query-1")]),
        ModelRequest(parts=[UserPromptPart([native])]),
    ]
    copied = []

    def copy_image_only(value):
        assert isinstance(value, (BinaryContent, ImageUrl))
        copied.append(value)
        return deepcopy(value)

    monkeypatch.setattr(image_module, "deepcopy", copy_image_only)
    projected = _project_images(history, ImageInputPolicy())
    assert projected is not None and copied == [native]
    assert projected[0] is not history[0]
    assert projected[0].parts[0] is not history[0].parts[0]
    assert projected[0].parts[0].content is payload
    image = _images(projected)[0]
    assert image is not native and image.data is native.data
    image.vendor_metadata["custom"]["detail"] = "request-only"
    assert native.vendor_metadata == {"custom": {"detail": "source"}}


def test_image_projection_detaches_all_envelopes_for_provider_repair() -> None:
    from a13n_harness.models.self_healing import _drop_inline_media, strip_provider_native_state

    native = BinaryImage(_png((12, 12)), media_type="image/png")
    history = [
        ModelRequest(parts=[UserPromptPart([native])]),
        ModelResponse(
            parts=[ThinkingPart("reason", id="rs_old"), TextPart("answer", id="msg_old", provider_name="openai")],
            provider_name="openai",
            provider_response_id="resp_old",
        ),
        ModelRequest(parts=[ToolReturnPart("view", native, tool_call_id="view-1")]),
    ]
    history.append(ModelRequest(parts=[UserPromptPart([BinaryContent(b"video", media_type="video/mp4")])]))
    original = deepcopy(history)
    projected = _project_images(history, ImageInputPolicy())
    assert projected is not None
    assert strip_provider_native_state(projected) > 0
    assert _drop_inline_media(projected) == 3
    assert _images(projected) == []
    assert history == original


async def test_preparation_cache_preserves_complete_projection(monkeypatch: pytest.MonkeyPatch) -> None:
    native = BinaryImage(_png((12, 5000)), media_type="image/png", identifier="tall")
    images = [
        native,
        BinaryContent(b"broken", media_type="image/png"),
        BinaryImage(_animated(), media_type="image/gif"),
        native,
    ]
    history = [ModelRequest(parts=[UserPromptPart(images)])]
    original = image_module._prepare_binary_image
    for policy in (ImageInputPolicy(max_images=2), ImageInputPolicy(max_images=0), ImageInputPolicy(support_gif=False)):
        monkeypatch.setattr(image_module, "_prepare_binary_image", original)
        expected = _project_images(history, policy)
        cache = image_module._ImagePreparationCache(policy)
        calls = []

        def prepare(item, configuration, types, *, calls=calls, **kwargs):
            calls.append(item.identifier)
            return original(item, configuration, types, **kwargs)

        monkeypatch.setattr(image_module, "_prepare_binary_image", prepare)
        for _ in range(2):
            assert _project_images(history, policy, cache) == expected
        assert len(calls) == 3


async def test_preparation_cache_refreshes_metadata_and_detaches_outputs(monkeypatch: pytest.MonkeyPatch) -> None:
    policy = ImageInputPolicy()
    cache = image_module._ImagePreparationCache(policy)
    native = BinaryImage(
        _png((12, 5000)), media_type="image/png", identifier="source", vendor_metadata={"nested": {"value": "original"}}
    )
    history = [ModelRequest(parts=[UserPromptPart([native])])]
    first = _project_images(history, policy, cache)
    assert first is not None
    first_image = _images(first)[0]
    assert isinstance(first_image, BinaryImage)
    first_image.data = b"provider mutation"
    first_image.vendor_metadata["nested"]["value"] = "mutated"
    native.vendor_metadata["nested"]["value"] = "updated"

    def unexpected_prepare(*args):
        pytest.fail("Metadata changes must not repeat pixel processing")

    monkeypatch.setattr(image_module, "_prepare_binary_image", unexpected_prepare)
    second = _project_images(deepcopy(history), policy, cache)
    assert second is not None
    assert all(isinstance(item, BinaryImage) for item in _images(second))
    assert _images(second)[0].identifier == "source-segment-1"
    assert _images(second)[0].data != b"provider mutation"
    assert _images(second)[0].vendor_metadata == {"nested": {"value": "updated"}}
    assert native.vendor_metadata == {"nested": {"value": "updated"}}


async def test_preparation_cache_invalidates_changed_inputs(monkeypatch: pytest.MonkeyPatch) -> None:
    original = image_module._prepare_binary_image
    for change in ("data", "media_type", "identifier", "subtype", "policy"):
        monkeypatch.setattr(image_module, "_prepare_binary_image", original)
        policy = ImageInputPolicy()
        cache = image_module._ImagePreparationCache(policy)
        native = BinaryContent(_png((12, 12)), media_type="image/png", identifier="same")
        history = [ModelRequest(parts=[UserPromptPart([native])])]
        _project_images(history, policy, cache)
        if change == "data":
            native.data = _png((20, 20))
        elif change == "media_type":
            native.media_type = "image/jpeg"
        elif change == "identifier":
            native._identifier = "different"
        elif change == "subtype":
            history[0].parts[0].content = [BinaryImage(native.data, media_type="image/png", identifier="same")]
        else:
            policy = ImageInputPolicy(max_image_dimension=5)
        calls = []

        def prepare(item, configuration, types, *, calls=calls, **kwargs):
            calls.append(item)
            return original(item, configuration, types, **kwargs)

        monkeypatch.setattr(image_module, "_prepare_binary_image", prepare)
        actual = _project_images(history, policy, cache)
        assert len(calls) == (0 if change == "identifier" else 1)
        assert actual is not None
        assert _images(actual)[0].identifier == ("different" if change == "identifier" else "same")
        assert actual == _project_images(history, policy)
        assert len(cache.entries) == 1


async def test_preparation_cache_bounds_and_prunes_without_scan_thrashing(monkeypatch: pytest.MonkeyPatch) -> None:
    policy = ImageInputPolicy()
    distinct = [_png((12, 12), color=color) for color in ("red", "blue", "green")]
    first_two_size = 2 * sum(map(len, distinct[:2]))
    original = image_module._prepare_binary_image
    for bound in ("entries", "bytes"):
        cache = image_module._ImagePreparationCache(policy)
        monkeypatch.setattr(image_module, "_MAX_CACHE_ENTRIES", 2 if bound == "entries" else 256)
        monkeypatch.setattr(image_module, "_MAX_CACHE_BYTES", first_two_size if bound == "bytes" else 64 * 1024 * 1024)
        images = [BinaryImage(pixels, media_type="image/png", identifier=str(i)) for i, pixels in enumerate(distinct)]
        repeated = BinaryImage(distinct[0], media_type="image/png", identifier="fresh")
        history = [ModelRequest(parts=[UserPromptPart([images[0], repeated, *images[1:]])])]
        calls = []

        def prepare(item, configuration, types, *, calls=calls, **kwargs):
            calls.append(item.data)
            return original(item, configuration, types, **kwargs)

        monkeypatch.setattr(image_module, "_prepare_binary_image", prepare)
        projected = _project_images(history, policy, cache)
        assert projected is not None
        assert [image.identifier for image in _images(projected)] == ["0", "fresh", "1", "2"]
        assert len(cache.entries) == 2 and cache.size == first_two_size
        _project_images(history, policy, cache)
        assert calls == [*distinct, distinct[-1]]
        _project_images([ModelRequest(parts=[UserPromptPart([images[-1]])])], policy, cache)
        assert len(cache.entries) == 1 and cache.size == 2 * len(distinct[-1])
        assert _project_images([ModelRequest(parts=[UserPromptPart("no images")])], policy, cache) is None
        assert cache.entries == {} and cache.size == 0


@pytest.mark.parametrize("streaming", [False, True])
async def test_preparation_cache_is_logical_run_local_across_tool_rounds(
    streaming: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    import asyncio

    native = BinaryImage(_png((12, 5000)), media_type="image/png")
    original = image_module._prepare_binary_image
    preparations = []

    def prepare(item, configuration, types, **kwargs):
        preparations.append(item.data)
        return original(item, configuration, types, **kwargs)

    monkeypatch.setattr(image_module, "_prepare_binary_image", prepare)

    def lookup() -> str:
        return "ok"

    async def respond(messages, info):
        del info
        latest_input = max(index for index, message in enumerate(messages) if _images([message]))
        returns = sum(isinstance(part, ToolReturnPart) for message in messages[latest_input:] for part in message.parts)
        if returns < 2:
            yield {0: DeltaToolCall(name="lookup", json_args="{}", tool_call_id=f"lookup-{latest_input}-{returns}")}
        else:
            yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        model=FunctionModel(stream_function=respond),
        output_type=str,
        capabilities=(Capability(tools=[lookup], id="test.lookup"),),
    )

    async def run(previous=None):
        if streaming:
            async with executable.stream([native], previous_state=previous, bindings=RunBindings.embedded()) as stream:
                async for _ in stream:
                    pass
                result = stream.result
        else:
            result = await executable.run([native], previous_state=previous, bindings=RunBindings.embedded())
        assert result is not None and result.output_or_raise() == "done"
        return result

    first = await run()
    assert len(preparations) == 1
    await run(first.state)
    assert len(preparations) == 2
    await asyncio.gather(run(), run())
    assert len(preparations) == 4


@pytest.mark.parametrize("reference_duplicate_images", [False, True])
async def test_preparation_cache_survives_nested_compaction(
    monkeypatch: pytest.MonkeyPatch, reference_duplicate_images: bool
) -> None:
    from a13n_harness.capabilities.context import CompactionCapability, CompactionPolicy
    from pydantic_ai.usage import RequestUsage

    native = BinaryImage(_png((12, 5000)), media_type="image/png")
    original = image_module._prepare_binary_image
    preparations = []
    requests = []

    def prepare(item, configuration, types, **kwargs):
        preparations.append(item.data)
        return original(item, configuration, types, **kwargs)

    monkeypatch.setattr(image_module, "_prepare_binary_image", prepare)

    async def respond(messages, info):
        del info
        requests.append(messages)
        yield "summary" if len(requests) == 1 else "done"

    previous = HarnessState.new(
        message_history=(
            ModelRequest(parts=[UserPromptPart("old")]),
            ModelResponse(parts=[TextPart("old answer")], usage=RequestUsage(input_tokens=2100, output_tokens=100)),
        )
    )
    executable = HarnessBuilder().build(
        AgentSpec(reference_duplicate_images=reference_duplicate_images),
        output_type=str,
        model=FunctionModel(stream_function=respond),
        capabilities=(CompactionCapability(CompactionPolicy(trigger_tokens=2000)),),
    )
    prompt = [native, BinaryImage(native.data, media_type=native.media_type, identifier="another-capture")]
    result = await executable.run(prompt, previous_state=previous, bindings=RunBindings.embedded())
    assert result.output_or_raise() == "done"
    assert len(requests) == 2
    assert all(len(_images(messages)) == (2 if reference_duplicate_images else 4) for messages in requests)
    assert all(("Duplicate image omitted" in str(messages)) == reference_duplicate_images for messages in requests)
    assert result.state is not None and _images(result.state.message_history) == prompt
    assert len(preparations) == 1


async def test_cached_preparation_keeps_batch_boundaries_across_appends() -> None:
    policy = ImageInputPolicy()
    cache = image_module._ImagePreparationCache(policy)
    history = []
    for index in range(36):
        history.append(
            ModelRequest(
                parts=[UserPromptPart([BinaryImage(_png((4, 4)), media_type="image/png", identifier=str(index))])]
            )
        )
        assert _project_images(deepcopy(history), policy, cache) == _project_images(history, policy)


async def test_native_agent_preparation_cache_is_fresh_for_each_run(monkeypatch: pytest.MonkeyPatch) -> None:
    original = image_module._prepare_binary_image
    calls = []

    def prepare(item, configuration, types, **kwargs):
        calls.append(item.data)
        return original(item, configuration, types, **kwargs)

    monkeypatch.setattr(image_module, "_prepare_binary_image", prepare)
    native = BinaryImage(_png((12, 12)), media_type="image/png")

    def lookup() -> str:
        return "ok"

    def respond(messages, info):
        del info
        if any(isinstance(part, ToolReturnPart) for message in messages for part in message.parts):
            return ModelResponse(parts=[TextPart("done")])
        return ModelResponse(parts=[ToolCallPart("lookup", {}, tool_call_id="lookup-1")])

    agent = Agent(FunctionModel(respond), tools=[lookup], capabilities=[ImageFilterCapability()])
    for count in (1, 2):
        assert (await agent.run([native])).output == "done"
        assert len(calls) == count


def _raster_bytes(format_name: str, *, frames: int = 1) -> bytes:
    register_heif_opener()
    output = io.BytesIO()
    with Image.new("RGB", (24, 30), "red") as image, Image.new("RGB", (24, 30), "blue") as frame:
        options = {"save_all": True, "append_images": [frame]} if frames > 1 else {}
        image.save(output, format=format_name, **options)
    return output.getvalue()


@pytest.mark.parametrize(("sticky", "streaming"), [(False, False), (True, True)])
async def test_fallback_image_projection_uses_each_candidate_profile(streaming: bool, sticky: bool) -> None:
    sources = [
        BinaryImage(
            _raster_bytes(format_name),
            media_type=media_type,
            identifier=f"asset-{format_name}",
            vendor_metadata={"detail": "low"},
        )
        for format_name, media_type in (
            ("AVIF", "image/avif"),
            ("HEIF", "image/heic"),
            ("BMP", "image/bmp"),
            ("TIFF", "image/tiff"),
        )
    ]
    request = annotate_prompt(
        ModelRequest(parts=[UserPromptPart(sources)]),
        0,
        [ContentItem(image, ContentMetadata(source_id=image.identifier, display=False)) for image in sources],
    )
    history = [request, ModelResponse(parts=[TextPart("previous")])]
    requests: list[tuple[str, list[ModelMessage]]] = []

    def primary(messages, info):
        requests.append(("primary", messages))
        raise ModelHTTPError(503, "primary", "temporarily unavailable")

    def secondary(messages, info):
        requests.append(("secondary", messages))
        return ModelResponse(parts=[TextPart("done")])

    async def primary_stream(messages, info):
        primary(messages, info)
        yield "unreachable"  # pragma: no cover

    async def secondary_stream(messages, info):
        secondary(messages, info)
        yield "done"

    fallback = FunctionModel(
        secondary,
        stream_function=secondary_stream,
        model_name="secondary",
        profile=ModelProfile(supported_image_media_types=frozenset({"image/png", "image/avif"})),
    )
    agent = Agent(
        FunctionModel(
            primary,
            stream_function=primary_stream,
            model_name="primary",
            profile=ModelProfile(supported_image_media_types=frozenset({"image/png", "image/jpeg"})),
        ),
        capabilities=[ImageFilterCapability(), ModelFallback(fallback, sticky=sticky)],
    )

    async def run(message, previous):
        if streaming:
            async with agent.run_stream(message, message_history=previous) as result:
                assert await result.get_output() == "done"
                return result.all_messages()
        result = await agent.run(message, message_history=previous)
        assert result.output == "done"
        return result.all_messages()

    retained = await run("inspect", history)
    retained = await run("inspect again", retained)
    assert [name for name, _ in requests] == (
        ["primary", "secondary", "secondary"] if sticky else ["primary", "secondary", "primary", "secondary"]
    )
    for name, messages in requests:
        expected = (
            ["image/jpeg", "image/jpeg", "image/png", "image/png"]
            if name == "primary"
            else ["image/avif", "image/png", "image/png", "image/png"]
        )
        assert [item.media_type for item in _images(messages)] == expected
        for source, projected, annotated in zip(
            sources, _images(messages), prompt_content(messages[0], 0), strict=True
        ):
            assert isinstance(projected, BinaryImage) and projected is not source
            assert projected.identifier == source.identifier
            assert projected.vendor_metadata == source.vendor_metadata
            assert annotated.metadata.source_id == source.identifier and annotated.metadata.display is False
            with Image.open(io.BytesIO(projected.data), formats=ALLOWED_RASTER_FORMATS) as decoded:
                assert raster_media_type_for_test(decoded.format) == projected.media_type
        if name == "secondary":
            assert _images(messages)[0].data == sources[0].data
    assert _images(retained) == sources and _images(history) == sources
    assert list(prompt_content(retained[0], 0)) == list(prompt_content(request, 0))


def raster_media_type_for_test(format_name: str | None) -> str:
    return {"AVIF": "image/avif", "JPEG": "image/jpeg", "PNG": "image/png"}[format_name]


def test_only_png_compression_downscales_and_never_uses_the_jpeg_encoder(monkeypatch: pytest.MonkeyPatch) -> None:
    with Image.effect_noise((240, 120), 55) as image:
        output = io.BytesIO()
        image.save(output, format="PNG")
    item = BinaryImage(output.getvalue(), media_type="image/png")
    original = image_module._encode_segment
    encoders = []

    def encode(image, target, quality):
        encoders.append(target)
        return original(image, target, quality)

    monkeypatch.setattr(image_module, "_encode_segment", encode)
    prepared = image_module._prepare_binary_image(
        item, ImageInputPolicy(max_image_bytes=4096), frozenset({"image/png"})
    )
    (result,) = prepared
    assert isinstance(result, BinaryImage)
    assert len(result.base64) <= 4096
    assert set(encoders) == {"image/png"}
    assert result.identifier == BinaryImage(result.data, media_type="image/png").identifier != item.identifier
    with Image.open(io.BytesIO(result.data)) as resized:
        assert resized.format == "PNG" and resized.width < 240
        assert abs(resized.width / resized.height - 2) < 0.06


def test_jpeg_stays_jpeg_when_both_formats_are_supported() -> None:
    for orient in (False, True):
        output = io.BytesIO()
        exif = Image.Exif()
        if orient:
            exif[ExifTags.Base.Orientation] = 6
        with Image.new("RGB", (240, 120), "red") as source:
            source.save(output, format="JPEG", exif=exif)
        item = BinaryImage(output.getvalue(), media_type="image/jpeg")
        policy = ImageInputPolicy(max_image_dimension=0 if orient else 120)
        (result,) = image_module._prepare_binary_image(item, policy, frozenset({"image/jpeg", "image/png"}))
        assert isinstance(result, BinaryImage) and result.media_type == "image/jpeg" and result.data != item.data
        with Image.open(io.BytesIO(result.data)) as image:
            assert image.format == "JPEG"
            assert image.size == ((120, 240) if orient else (120, 60))
            assert not image.getexif()


def test_png_byte_compression_uses_jpeg_when_available() -> None:
    for split, supports_jpeg in ((True, False), (True, True), (False, True)):
        output = io.BytesIO()
        with Image.new("L", (240, 120 if split else 60), 255) as source:
            with Image.effect_noise((240, 60), 20) as noise:
                source.paste(noise, (0, 0))
            source.save(output, format="PNG")
        item = BinaryImage(output.getvalue(), media_type="image/png", identifier="noise")
        policy = ImageInputPolicy(image_split_max_height=60, image_split_overlap=0, max_image_bytes=8000)
        media_types = frozenset({"image/jpeg", "image/png"} if supports_jpeg else {"image/png"})
        images = image_module._prepare_binary_image(item, policy, media_types)
        assert len(images) == (2 if split else 1)
        for index, image in enumerate(images):
            assert isinstance(image, BinaryImage) and len(image.base64) <= policy.max_image_bytes
            expected = "JPEG" if index == 0 and supports_jpeg else "PNG"
            assert image.media_type == f"image/{expected.lower()}"
            assert image.identifier == (f"noise-segment-{index + 1}" if split else "noise")
            with Image.open(io.BytesIO(image.data)) as decoded:
                assert decoded.format == expected
                if supports_jpeg or index > 0:
                    assert decoded.size == (240, 60)
                else:
                    assert decoded.width < 240


def test_png_conversion_falls_back_to_jpeg_if_png_encoding_does_not_fit() -> None:
    output = io.BytesIO()
    with Image.effect_noise((240, 60), 20) as image:
        image.save(output, format="WEBP", lossless=False, quality=25)
    item = BinaryImage(output.getvalue(), media_type="image/webp")
    policy = ImageInputPolicy(max_image_bytes=8000)
    assert len(item.base64) <= policy.max_image_bytes
    (result,) = image_module._prepare_binary_image(item, policy, frozenset({"image/jpeg", "image/png"}))
    assert isinstance(result, BinaryImage) and result.media_type == "image/jpeg"
    assert len(result.base64) <= policy.max_image_bytes
    with Image.open(io.BytesIO(result.data)) as prepared:
        assert prepared.size == (240, 60)


def test_only_jpeg_profile_splits_to_ordered_jpeg_segments() -> None:
    image = BinaryImage(_png((18, 100), mode="RGBA", color=(255, 0, 0, 0)), media_type="image/png", identifier="tall")
    prepared = image_module._prepare_binary_image(
        image, ImageInputPolicy(image_split_max_height=45, image_split_overlap=5), frozenset({"image/jpeg"})
    )
    dimensions = []
    for idx, item in enumerate(prepared, start=1):
        assert isinstance(item, BinaryImage) and item.media_type == "image/jpeg"
        assert item.identifier == f"tall-segment-{idx}"
        with Image.open(io.BytesIO(item.data)) as segment:
            assert segment.format == "JPEG" and segment.getpixel((0, 0)) == (255, 255, 255)
            dimensions.append(segment.size)
    assert dimensions == [(18, 45), (18, 45), (18, 20)]


def test_reencode_normalizes_exif_orientation_and_strips_source_metadata() -> None:
    for format_name, media_type in (("PNG", "image/png"), ("TIFF", "image/tiff")):
        output = io.BytesIO()
        exif = Image.Exif()
        exif[ExifTags.Base.Orientation] = 6
        exif[ExifTags.Base.Artist] = "Private camera name"
        png_info = PngImagePlugin.PngInfo()
        png_info.add_text("Description", "Private note")
        with Image.new("RGB", (32, 16), "red") as source:
            source.paste("blue", (16, 0, 32, 16))
            source.save(output, format=format_name, exif=exif, pnginfo=png_info)
        item = BinaryImage(output.getvalue(), media_type=media_type)
        (result,) = image_module._prepare_binary_image(item, ImageInputPolicy(), frozenset({"image/png", media_type}))
        assert isinstance(result, BinaryImage) and result.media_type == "image/png"
        with Image.open(io.BytesIO(result.data)) as transformed:
            assert transformed.format == "PNG" and transformed.size == (16, 32)
            assert transformed.getpixel((0, 0)) == (255, 0, 0) and transformed.getpixel((0, 31)) == (0, 0, 255)
            assert not transformed.getexif() and "Description" not in transformed.info


def test_unsupported_multiframe_raster_is_never_flattened() -> None:
    configuration = ImageInputPolicy(image_split_max_height=20, image_split_overlap=5)
    for format_name, media_type in (
        ("TIFF", "image/tiff"),
        ("HEIF", "image/heif"),
        ("GIF", "image/gif"),
        ("WEBP", "image/webp"),
        ("MPO", "image/jpeg"),
    ):
        image = BinaryImage(_raster_bytes(format_name, frames=2), media_type=media_type)
        (result,) = image_module._prepare_binary_image(image, configuration, frozenset({"image/png"}))
        assert result is image
        with Image.open(io.BytesIO(result.data), formats=ALLOWED_RASTER_FORMATS) as decoded:
            assert decoded.format == format_name and decoded.n_frames == 2
        assert image_module._prepare_binary_image(
            image, configuration.model_copy(update={"max_image_dimension": 8}), frozenset({"image/png"})
        ) == [image_module._REMOVED_LIMIT]


def test_larger_second_raster_frame_must_fit_the_image_policy(monkeypatch) -> None:
    register_heif_opener()
    for format_name, media_type in (("TIFF", "image/tiff"), ("HEIF", "image/heic"), ("MPO", "image/jpeg")):
        output = io.BytesIO()
        with Image.new("RGB", (16, 16), "red") as first, Image.new("RGB", (64, 32), "blue") as second:
            first.save(output, format=format_name, save_all=True, append_images=[second])
        item = BinaryImage(output.getvalue(), media_type=media_type)
        types = frozenset({media_type})
        configuration = ImageInputPolicy(max_image_dimension=64)
        with monkeypatch.context() as scoped:
            assert image_module._prepare_binary_image(item, configuration, types) == [item]
            assert image_module._prepare_binary_image(
                item, configuration.model_copy(update={"max_image_dimension": 32}), types
            ) == [image_module._REMOVED_LIMIT]
            scoped.setattr(image_module, "_MAX_PROCESSING_PIXELS", 1024)
            assert image_module._prepare_binary_image(item, configuration, types) == [image_module._REMOVED_LIMIT]


def test_heif_timed_track_with_one_still_item_is_not_flattened() -> None:
    # Generated with libheif 1.23.7: one 64x64 primary still item and two timed picture frames.
    data = base64.b64decode(
        "AAAAKGZ0eXBoZXZjAAAAAG1pZjFoZWljbWlhZm1zZjFpc29taGV2YwAAArltb292AAAAbG12aGQAAAAAAAAAAAAAAAAAAV+Q"
        "AAAjKAABAAABAAAAAAAAAAAAAAAAAQAAAAAAAAAAAAAAAAAAAAEAAAAAAAAAAAAAAAAAAEAAAAAAAAAAAAAAAAAAAAAAAAAA"
        "AAAAAAAAAAAAAAACAAACRXRyYWsAAABcdGtoZAAAAAcAAAAAAAAAAAAAAAEAAAAAAAAjKAAAAAAAAAAAAAAAAAEAAAAAAQAA"
        "AAAAAAAAAAAAAAAAAAEAAAAAAAAAAAAAAAAAAEAAAAAAQAAAAEAAAAAAAeFtZGlhAAAAIG1kaGQAAAAAAAAAAAAAAAAAAV+Q"
        "AAAjKFXLAAAAAAAhaGRscgAAAAAAAAAAcGljdAAAAAAAAAAAAAAAAAAAAAGYbWluZgAAACRkaW5mAAAAHGRyZWYAAAAAAAAA"
        "AQAAAAx1cmwgAAAAAQAAAVhzdGJsAAAA7HN0c2QAAAAAAAAAAQAAANxodmMxAAAAAAAAAAEAAAAAAAAAAAAAAAAAAAAAAEAA"
        "QABIAAAASAAAAAAAAAABBEhFVkMAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAAGP//AAAAdmh2Y0MBAWAAAACQAAAAAAAe"
        "8AD8/fj4AAAPA2AAAQAYQAEMAf//AWAAAAMAkAAAAwAAAwAeloCQYQABAClCAQEBYAAAAwCQAAADAAADAB6gIIEFllqSSmub"
        "gIaDAgACvyAAACMoEGIAAQAHRAHBcrQiQAAAABBjY3N0AAAAAMAAAAAAAAAYc3R0cwAAAAAAAAABAAAAAgAAEZQAAAAcc3Rz"
        "YwAAAAAAAAABAAAAAQAAAAIAAAABAAAAHHN0c3oAAAAAAAAAAAAAAAIAAAAdAAAAHwAAABRzdGNvAAAAAAAAAAEAAARPAAAA"
        "FHZtaGQAAAABAAAAAAAAAAAAAAFCbWV0YQAAAAAAAAAhaGRscgAAAAAAAAAAcGljdAAAAAAAAAAAAAAAAAAAAAAiaWxvYwAA"
        "AABEQAABAAEAAAAABCsAAQAAAAAAAAAcAAAAI2lpbmYAAAAAAAEAAAAVaW5mZQIAAAAAAQAAaHZjMQAAAAAOcGl0bQAAAAAA"
        "AQAAAMJpcHJwAAAApGlwY28AAAB4aHZjQwEDcAAAAJAAAAAAAB7wAPz9+PgAAA8DYAABABhAAQwB//8DcAAAAwCQAAADAAAD"
        "AB66AkBhAAEAK0IBAQNwAAADAJAAAAMAAAMAHqAggQWW6kkprm4CGgwIAAADAMgAAAMACEBiAAEAB0QBwXKwIkAAAAAUaXNw"
        "ZQAAAAAAAABAAAAAQAAAABBwaXhpAAAAAAMICAgAAAAWaXBtYQAAAAAAAAABAAEDgQIDAAAAJG1kYXQAAAAYKAGvE4DlM8Cf"
        "//B+o//bnzw+7sGtUPU+AAAARG1kYXQAAAAZKAGvH4DfpbW///NOD//ts7f/j7woERbKPAAAABsqAawEtx+A3ekUZ//+HnDy"
        "P59/x/0vDCRVd18="
    )
    register_heif_opener()
    with Image.open(io.BytesIO(data), formats=ALLOWED_RASTER_FORMATS) as decoded:
        assert decoded.format == "HEIF" and decoded.n_frames == 1
    item = BinaryImage(data, media_type="image/heic")
    assert image_module._prepare_binary_image(item, ImageInputPolicy(), frozenset({"image/jpeg"})) == [item]


def test_nonraster_never_reaches_its_decoder(monkeypatch: pytest.MonkeyPatch) -> None:
    from PIL import EpsImagePlugin

    data = _raster_bytes("EPS")
    monkeypatch.setattr(EpsImagePlugin.EpsImageFile, "_open", lambda _: pytest.fail("EPS decoder was called"))
    image = BinaryImage(data, media_type="image/png")
    assert image_module._prepare_binary_image(image, ImageInputPolicy()) == [image_module._REMOVED_INVALID]


async def test_unconstrained_model_keeps_original_valid_raster() -> None:
    item = BinaryImage(_raster_bytes("AVIF"), media_type="image/avif")
    history = [ModelRequest(parts=[UserPromptPart([item])])]
    for profile in (
        ModelProfile(),
        ModelProfile(supports_image_input=False, supported_image_media_types=frozenset({"image/jpeg"})),
        None,
    ):
        model = FunctionModel(lambda *_: ModelResponse(parts=[TextPart("done")]), profile=profile)
        if profile is None:
            model = FallbackModel(model)
        prepared = await ImageFilterCapability().project_for_model(history, model)
        assert _images(prepared) == [item]
    with Image.open(io.BytesIO(item.data), formats=ALLOWED_RASTER_FORMATS) as decoded:
        assert decoded.format == "AVIF" and isinstance(decoded, Image.Image)


def test_static_image_is_left_intact_when_no_conversion_target_is_supported() -> None:
    item = BinaryImage(_raster_bytes("TIFF"), media_type="image/tiff")
    assert image_module._prepare_binary_image(item, ImageInputPolicy(), frozenset({"image/webp"})) == [item]


def test_image_preparation_cache_separates_geometry_for_an_identical_native_image():
    binary = BinaryContent(_png((20, 200)), media_type="image/png", identifier="test-capture")
    policy = ImageInputPolicy(image_split_max_height=100, image_split_overlap=0, max_image_dimension=160)
    cache = image_module._ImagePreparationCache(policy)
    projected = cache.prepare(binary, policy, None)
    assert len(projected.segments) == 2
    assert cache.prepare(binary, policy, None, "pixel").segments == [image_module._RECAPTURE_PIXEL]
    (normalized,) = cache.prepare(binary, policy, None, "normalized").segments
    assert isinstance(normalized, BinaryContent)
    with Image.open(io.BytesIO(normalized.data)) as decoded:
        assert decoded.size == (16, 160)
    assert cache.prepare(binary, policy, None) == projected


def test_actionable_capture_strips_exif_rotation_without_rotating_or_splitting():
    buffer = io.BytesIO()
    with Image.new("RGB", (30, 180), "blue") as image:
        exif = image.getexif()
        exif[274] = 6
        image.save(buffer, "JPEG", exif=exif)
    binary = BinaryContent(buffer.getvalue(), media_type="image/jpeg", identifier="test-pixel")
    policy = ImageInputPolicy(image_split_max_height=100, image_split_overlap=0)
    for geometry in ("pixel", "normalized"):
        for target in ("image/png", "image/jpeg"):
            (result,) = image_module._prepare_binary_image(binary, policy, frozenset({target}), geometry=geometry)
            assert (
                isinstance(result, BinaryContent) and result.media_type == target and result.identifier == "test-pixel"
            )
            with Image.open(io.BytesIO(result.data)) as decoded:
                assert decoded.size == (30, 180)
                assert 274 not in decoded.getexif()


async def test_project_for_model_does_not_copy_run_context_to_worker_thread(monkeypatch):
    from pydantic_ai._run_context import get_current_run_context, set_current_run_context

    sentinel = object()
    observed = []
    original = image_module._project_images

    def inspect_context(*args):
        observed.append(get_current_run_context())
        return original(*args)

    monkeypatch.setattr(image_module, "_project_images", inspect_context)
    model = FunctionModel(lambda *_: ModelResponse(parts=[TextPart("done")]))
    with set_current_run_context(sentinel):  # type: ignore[arg-type]
        await ImageFilterCapability().project_for_model([ModelRequest(parts=[UserPromptPart("hello")])], model)
        assert get_current_run_context() is sentinel
    assert observed == [None]
