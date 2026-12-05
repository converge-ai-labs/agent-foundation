from __future__ import annotations

import base64
import io
from collections.abc import AsyncIterator
from copy import deepcopy
from functools import lru_cache
from pathlib import Path

import pytest
from a13n_harness import (
    AgentSpec,
    HarnessBuilder,
    HarnessState,
    ImageInputPolicy,
    RunBindings,
)
from a13n_harness.content import (
    ContentItem,
    ContentMetadata,
    input_request,
    prompt_content,
)
from a13n_harness.filters import ImageFilterCapability
from a13n_harness.filters import image as image_module
from a13n_harness.filters.image import _project_images
from PIL import Image
from pydantic_ai import Agent, BinaryContent, BinaryImage, ImageUrl
from pydantic_ai.messages import (
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel

pytestmark = pytest.mark.anyio


@lru_cache(maxsize=64)
def _png(size: tuple[int, int], *, mode: str = "RGB", color: object = "red") -> bytes:
    with Image.new(mode, size, color) as image:
        buffer = io.BytesIO()
        image.save(buffer, format="PNG")
    return buffer.getvalue()


@lru_cache(maxsize=16)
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


@pytest.mark.parametrize("surface", ["user", "tool-scalar", "tool-list"])
async def test_split_geometry_overlap_and_native_identity(surface: str) -> None:
    with Image.new("RGB", (12, 2600)) as original:
        original.putdata([(y % 256, y // 256, 0) for y in range(2600) for _ in range(12)])
        buffer = io.BytesIO()
        original.save(buffer, format="PNG")
        native = BinaryImage(
            buffer.getvalue(), media_type="image/png", identifier="original", vendor_metadata={"detail": "high"}
        )
        part = (
            UserPromptPart(("before", native, "after"))
            if surface == "user"
            else ToolReturnPart(
                "view", native if surface == "tool-scalar" else ["before", native, "after"], tool_call_id="view-1"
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


@pytest.mark.parametrize(("shape", "max_images"), [(list, 1), (tuple, 20)])
async def test_split_prompt_annotations_follow_segments_without_changing_history(shape, max_images: int) -> None:
    native = BinaryImage(_png((12, 2600)), media_type="image/png", identifier="attachment")
    items = [
        ContentItem("before", ContentMetadata(source_id="authored-before")),
        ContentItem(native, ContentMetadata(display=False, source_id="attachment", media=True, file_id="file-one")),
        ContentItem("after", ContentMetadata(source_id="authored-after")),
    ]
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


async def test_impossible_encoded_limits_replace_images_with_explanation() -> None:
    history = [ModelRequest(parts=[UserPromptPart([BinaryContent(_png((20, 20)), media_type="image/png")])])]
    for encoded_limit in (1, 4, 10):
        seen, retained = await _project(history, ImageInputPolicy(max_image_bytes=encoded_limit))
        assert _images(seen) == []
        assert "could not be prepared" in str(seen[0].parts[0].content)
        assert len(_images(retained)) == 1


@pytest.mark.parametrize(
    "policy",
    [
        ImageInputPolicy(),
        ImageInputPolicy(split_large_images=False, max_image_bytes=0, max_image_dimension=0),
    ],
)
async def test_processing_pixel_limit_rejects_before_decoding_large_image(
    policy: ImageInputPolicy, monkeypatch: pytest.MonkeyPatch
) -> None:
    native = BinaryContent(_png((9000, 9000), mode="1", color=0), media_type="image/png")

    def fail_load(*args, **kwargs):
        pytest.fail("source pixels must not be decoded above the processing bound")

    monkeypatch.setattr(Image.Image, "load", fail_load)
    seen, retained = await _project([ModelRequest(parts=[UserPromptPart([native])])], policy)
    assert _images(seen) == []
    assert "could not be prepared" in str(seen[0].parts[0].content)
    assert _images(retained) == [native]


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


@pytest.mark.parametrize(
    "configuration",
    [{"image_split_overlap": 4096}, {"image_split_max_height": 0}, {"max_image_bytes": -1}, {"max_images": -1}],
)
async def test_image_policy_rejects_invalid_limits(configuration: dict[str, int]) -> None:
    with pytest.raises(ValueError):
        ImageInputPolicy.model_validate(configuration)


async def test_batch_eviction_keeps_prefix_stable_across_reconstructed_runs() -> None:
    seen: list[list[ModelMessage]] = []

    async def respond(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del info
        seen.append(deepcopy(messages))
        yield "done"

    history: list[ModelMessage] = []
    sources = []
    data = _png((12, 12))
    policy = ImageInputPolicy(max_images=5, image_retention_ratio=0.6)
    for count in range(1, 10):
        native = (
            BinaryImage(data, media_type="image/png", identifier=f"image-{count}")
            if count % 2
            else ImageUrl(f"https://example.com/{count}.png", identifier=f"image-{count}")
        )
        sources.append(native)

        # Reconstructing the capability must reproduce the same eviction boundary.
        agent = Agent(FunctionModel(stream_function=respond), capabilities=[ImageFilterCapability(policy)])
        async with agent.run_stream([native], message_history=history) as result:
            await result.get_output()
            history = result.all_messages()
        removed = 0 if count <= 5 else (3 if count <= 8 else 6)
        assert [item.identifier for item in _images(seen[-1])] == [
            f"image-{index}" for index in range(removed + 1, count + 1)
        ]
        assert _images(history) == sources
        if count > 1 and count not in {6, 9}:
            assert seen[-1][: len(seen[-2])] == seen[-2]


@pytest.mark.parametrize("bound", ["entries", "bytes"])
async def test_preparation_cache_bounds_and_prunes_without_scan_thrashing(
    bound, monkeypatch: pytest.MonkeyPatch
) -> None:
    policy = ImageInputPolicy()
    cache = image_module._ImagePreparationCache(policy)
    data = _png((12, 12))
    monkeypatch.setattr(image_module, "_MAX_CACHE_ENTRIES", 2 if bound == "entries" else 256)
    monkeypatch.setattr(image_module, "_MAX_CACHE_BYTES", 4 * len(data) if bound == "bytes" else 64 * 1024 * 1024)
    images = [BinaryImage(data, media_type="image/png", identifier=str(i)) for i in range(3)]
    history = [ModelRequest(parts=[UserPromptPart(images)])]
    original = image_module._prepare_binary_image
    calls = []

    def prepare(item, configuration):
        calls.append(item.identifier)
        return original(item, configuration)

    monkeypatch.setattr(image_module, "_prepare_binary_image", prepare)
    _project_images(history, policy, cache)
    assert len(cache.entries) == 2 and cache.size == 4 * len(data)
    _project_images(history, policy, cache)
    assert calls == ["0", "1", "2", "2"]
    _project_images([ModelRequest(parts=[UserPromptPart([images[-1]])])], policy, cache)
    assert len(cache.entries) == 1 and cache.size == 2 * len(data)
    assert _project_images([ModelRequest(parts=[UserPromptPart("no images")])], policy, cache) is None
    assert cache.entries == {} and cache.size == 0


async def test_cached_preparation_keeps_batch_boundaries_across_appends() -> None:
    policy = ImageInputPolicy(max_images=5, image_retention_ratio=0.6)
    cache = image_module._ImagePreparationCache(policy)
    history = []
    for index in range(10):
        history.append(
            ModelRequest(
                parts=[UserPromptPart([BinaryImage(_png((4, 4)), media_type="image/png", identifier=str(index))])]
            )
        )
        assert _project_images(deepcopy(history), policy, cache) == _project_images(history, policy)
