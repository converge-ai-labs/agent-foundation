"""Projection keeps a causal image anchor without changing canonical messages."""

import io
from copy import deepcopy
from typing import cast
from uuid import uuid4

import pytest
from a13n_harness import AgentSpec, HarnessBuilder, HarnessModelCharacteristics, ImageInputPolicy, RunBindings
from a13n_harness.content import ContentItem, ContentMetadata, input_request, prompt_content
from a13n_harness.context import AgentContext
from a13n_harness.filters import image as filters
from PIL import Image, PngImagePlugin
from pydantic_ai import BinaryImage, ImageUrl, RunContext
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.messages import ModelMessagesTypeAdapter, ModelRequest, TextContent, ToolReturnPart, UserPromptPart
from pydantic_ai.models.function import FunctionModel
from pydantic_ai.models.openai import OpenAIChatModel
from pydantic_ai.models.test import TestModel
from pydantic_ai.providers.openai import OpenAIProvider
from pydantic_ai.usage import RunUsage

from .test_image_filter import _animated, _images, _png

_DEFAULT_POLICY = ImageInputPolicy()


def _image(color="red", *, size=(12, 12), **kwargs):
    return BinaryImage(_png(size, color=color), media_type="image/png", **kwargs)


def _request(*items):
    return ModelRequest(parts=[UserPromptPart(items)])


def _reference(history, configuration=_DEFAULT_POLICY):
    projected = filters._project_images(history, configuration, reference_duplicate_images=True)
    assert projected is not None
    return projected


def _content(history):
    return [request.parts[0].content for request in history]


def _duplicate(anchor):
    return f"<system-reminder>Duplicate image omitted: identical to [image:{anchor}].</system-reminder>"


def test_default_and_explicit_off_have_identical_config_and_model_message_bytes():
    spec = AgentSpec()
    assert not spec.reference_duplicate_images
    assert "reference_duplicate_images" not in spec.model_dump()
    assert AgentSpec(reference_duplicate_images=False).model_dump_json() == spec.model_dump_json()
    assert spec.model_json_schema_with_capabilities()["properties"]["reference_duplicate_images"] == {
        "type": "boolean",
        "default": False,
    }
    enabled = spec.with_updates(reference_duplicate_images=True)
    assert enabled.model_dump()["reference_duplicate_images"] is True
    assert enabled.with_updates(reference_duplicate_images=False).model_dump_json() == spec.model_dump_json()

    image = _image()
    history = [_request(image), _request(image)]
    policy = ImageInputPolicy()
    implicit = filters._project_images(history, policy)
    explicit = filters._project_images(history, policy, reference_duplicate_images=False)
    assert implicit is not None and explicit is not None
    assert ModelMessagesTypeAdapter.dump_json(implicit) == ModelMessagesTypeAdapter.dump_json(explicit)
    assert ModelMessagesTypeAdapter.dump_json(implicit) == ModelMessagesTypeAdapter.dump_json(history)


def test_user_anchor_annotations_and_scalar_and_list_tool_duplicates():
    first = _image(identifier=str(uuid4()), vendor_metadata={"detail": "low"})
    repeated = _image(identifier=str(uuid4()), vendor_metadata={"detail": "low"})
    second = _image("blue", identifier="tool-image")
    user = input_request(["before", ContentItem(first, ContentMetadata(source_id="upload", display=False)), "after"])
    tools = ModelRequest(
        parts=[
            ToolReturnPart("one", repeated, tool_call_id="one"),
            ToolReturnPart("two", second, tool_call_id="two"),
            ToolReturnPart("three", ["other tool data", second], tool_call_id="three"),
        ]
    )
    before = ModelMessagesTypeAdapter.dump_json([user, tools])
    projected_user, projected_tools = _reference([user, tools])
    assert projected_user.parts[0].content == ["before", "[image:img-1]", first, "after"]
    assert isinstance(projected_user, ModelRequest)
    annotations = prompt_content(projected_user, 0)
    assert len(annotations) == 4
    assert annotations[1].metadata == ContentMetadata(display=False, source_id=filters.IMAGE_FILTER_CAPABILITY_ID)
    assert annotations[2].metadata == ContentMetadata(source_id="upload", display=False)
    assert annotations[2].value is not first
    assert [part.content for part in projected_tools.parts] == [
        _duplicate("img-1"),
        ["[image:img-2]", second],
        ["other tool data", _duplicate("img-2")],
    ]
    assert ModelMessagesTypeAdapter.dump_json([user, tools]) == before


@pytest.mark.anyio
@pytest.mark.parametrize("batched", [True, False])
async def test_chat_tool_image_reference_identifies_the_retained_file(batched):
    captures = [
        ToolReturnPart("capture", _image(identifier=call_id), tool_call_id=call_id)
        for call_id in ("first-capture", "second-capture")
    ]
    requests = [ModelRequest(parts=captures)] if batched else [ModelRequest(parts=[part]) for part in captures]
    model = OpenAIChatModel("gpt-4.1", provider=OpenAIProvider(api_key="test-only"))
    wire = [item for request in _reference(requests) async for item in model._map_user_message(request)]

    first, duplicate = [item for item in wire if item["role"] == "tool"]
    assert "[image:img-1]" in first["content"] and "first-capture" in first["content"]
    assert "[image:img-1]" in duplicate["content"]
    (files,) = [item for item in wire if item["role"] == "user"]
    assert sum(part["type"] == "image_url" for part in files["content"]) == 1
    assert any('file_id="first-capture"' in part.get("text", "") for part in files["content"])
    if wire.index(duplicate) < wire.index(files):
        assert "earlier" not in duplicate["content"]


def test_prepared_bytes_and_canonical_metadata_define_identity():
    def with_png_note(note, vendor_metadata):
        buffer = io.BytesIO()
        tag = PngImagePlugin.PngInfo()
        tag.add_text("note", note)
        with Image.new("RGB", (32, 32), "red") as image:
            image.save(buffer, format="PNG", pnginfo=tag)
        return BinaryImage(buffer.getvalue(), media_type="image/png", vendor_metadata=vendor_metadata)

    first = with_png_note("raw one", {"detail": "low", "nested": {"b": 2, "a": 1}})
    second = with_png_note("raw two", {"nested": {"a": 1, "b": 2}, "detail": "low"})
    high_detail = with_png_note("raw one", {"detail": "high", "nested": {"b": 2, "a": 1}})
    assert first.data != second.data
    projected = _reference(
        [_request(first), _request(second), _request(high_detail)], ImageInputPolicy(max_image_dimension=16)
    )
    anchor, duplicate, high = _content(projected)
    assert anchor[0] == "[image:img-1]" and anchor[1].data != first.data
    assert duplicate == (_duplicate("img-1"),)
    assert high[0] == "[image:img-2]" and high[1].data == anchor[1].data


@pytest.mark.parametrize("metadata", [{"bad": {1, 2}}, {"bad": float("nan")}])
def test_noncanonical_vendor_metadata_keeps_images_in_place(metadata):
    image = _image(vendor_metadata=metadata)
    projected = _reference([_request(image), _request(image)])
    assert all(len(items) == 1 and isinstance(items[0], BinaryImage) for items in _content(projected))


def test_forward_batches_do_not_revive_evicted_images_on_revisit():
    a, b, c, d = (_image(color) for color in ("red", "blue", "green", "yellow"))
    policy = ImageInputPolicy(max_images=3, image_retention_ratio=0.5)
    history = [_request(item) for item in (a, b, c, d)]
    before = _content(_reference(history, policy))
    extended = _content(_reference([*history, _request(a), _request(c)], policy))
    removed = filters._removed_max_images(3)
    assert before == [(removed,), (removed,), ("[image:img-3]", c), ("[image:img-4]", d)]
    assert extended == [*before, ("[image:img-5]", a), (_duplicate("img-3"),)]


def test_duplicate_refreshes_anchor_recency_without_moving_it_and_group_evicts_together():
    a, b, c, d, e = (_image(color) for color in ("red", "blue", "green", "yellow", "orange"))
    policy = ImageInputPolicy(max_images=3, image_retention_ratio=1)
    history = [_request(item) for item in (a, b, a, c, d)]
    removed = filters._removed_max_images(3)
    before = _content(_reference(history, policy))
    assert before[:3] == [("[image:img-1]", a), (removed,), (_duplicate("img-1"),)]
    assert _content(_reference([*history, _request(e)], policy)) == [
        (removed,),
        (removed,),
        (removed,),
        *before[3:],
        ("[image:img-5]", e),
    ]


@pytest.mark.parametrize("has_duplicate", [False, True])
def test_straddling_split_is_partial_only_without_duplicates(has_duplicate):
    tall = _image(size=(12, 270), identifier="tall")
    policy = ImageInputPolicy(
        image_split_max_height=100, image_split_overlap=0, max_images=4, image_retention_ratio=0.75
    )
    history = [_request(tall)]
    if has_duplicate:
        history.append(_request(_image(size=(12, 270), identifier="independent-capture")))
    first, *rest = _content(_reference(history, policy))
    assert first[0] == "[image:img-1]"
    assert [item.identifier for item in first[1:]] == ["tall-segment-1", "tall-segment-2", "tall-segment-3"]
    assert rest == ([(_duplicate("img-1"),)] if has_duplicate else [])
    b, c = _image("blue"), _image("green")
    projected = _content(_reference([*history, _request(b), _request(c)], policy))
    removed = filters._removed_max_images(4)
    assert projected[0] == (removed, removed, removed if has_duplicate else first[-1])
    if has_duplicate:
        assert projected[1] == (removed,)
    assert projected[-2:] == [("[image:img-2]", b), ("[image:img-3]", c)]


def test_urls_count_but_never_reference_and_a_zero_budget_disables_anchors():
    url = ImageUrl("https://example.test/image.png")
    image = _image()
    history = [_request(image, url, image, url)]
    projected = _reference(history)
    assert _content(projected) == [("[image:img-1]", image, url, _duplicate("img-1"), url)]
    assert _images(projected)[1] is not url
    assert _content(_reference(history, ImageInputPolicy(max_images=0))) == [(filters._removed_max_images(0),) * 4]


def test_nonreferenceable_binary_replacements_and_gif_order():
    gif = BinaryImage(_animated(size=(14, 14)), media_type="image/gif")
    corrupt = BinaryImage(b"broken", media_type="image/png")
    too_large = BinaryImage(_animated(size=(14, 9000)), media_type="image/gif")
    image = _image()
    history = [_request(gif, gif, corrupt, corrupt, too_large, too_large, image)]
    assert _content(
        _reference(history, ImageInputPolicy(support_gif=False, max_images=2, image_retention_ratio=1))
    ) == [
        (
            filters._removed_max_images(2),
            filters._REMOVED_GIF,
            filters._REMOVED_INVALID,
            filters._REMOVED_INVALID,
            filters._REMOVED_LIMIT,
            filters._REMOVED_LIMIT,
            "[image:img-1]",
            image,
        )
    ]
    assert _content(_reference([_request(gif, gif)])) == [("[image:img-1]", gif, _duplicate("img-1"))]


@pytest.mark.anyio
async def test_oversized_retry_removes_generated_references_but_preserves_user_text():
    native = _image()
    authored_text = "[image:img-1]"
    requests = []

    async def respond(messages, _):
        requests.append(deepcopy(messages))
        if len(requests) == 1:
            raise ModelHTTPError(413, "vision", "payload too large")
        yield "recovered"

    executable = HarnessBuilder().build(
        AgentSpec(reference_duplicate_images=True), model=FunctionModel(stream_function=respond), output_type=str
    )
    result = await executable.run([authored_text, native, native])
    assert result.output_or_raise() == "recovered"
    original, retried = requests
    assert _images(original) == [native]

    def visible_content(messages):
        return [
            item.content if isinstance(item, TextContent) else item
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, UserPromptPart) and not isinstance(part.content, str)
            for item in part.content
        ]

    assert visible_content(original).count(authored_text) == 2
    assert _images(retried) == []
    prompt = visible_content(retried)
    assert prompt.count(authored_text) == 1
    assert "Duplicate image omitted" not in str(prompt)
    assert str(prompt).count("provider's size limit") == 2
    assert result.state is not None and _images(result.state.message_history) == [native, native]


def test_image_filter_uses_default_policy_when_configuration_is_omitted_or_none():
    for capability in (filters.ImageFilterCapability(), filters.ImageFilterCapability(None)):
        assert capability.prepare_images is True
        assert capability.configuration == ImageInputPolicy()


def test_image_filter_rejects_policy_without_preparation():
    with pytest.raises(ValueError, match="configuration cannot be set when prepare_images is False"):
        filters.ImageFilterCapability(ImageInputPolicy(), prepare_images=False)


@pytest.mark.anyio
async def test_image_filter_preserves_raw_byte_mode_in_run():
    capability = filters.ImageFilterCapability(prepare_images=False, reference_duplicate_images=True)
    context = RunContext(deps=cast(AgentContext, None), model=TestModel(), usage=RunUsage())
    active = await capability.for_run(context)

    assert isinstance(active, filters.ImageFilterCapability)
    assert active.prepare_images is False
    assert active.configuration is None
    assert active.reference_duplicate_images is True


@pytest.mark.anyio
@pytest.mark.parametrize("authored_filter", [False, True])
async def test_null_model_policy_enables_raw_byte_references_without_decoding(monkeypatch, authored_filter):
    def unexpected_prepare(*args, **kwargs):
        pytest.fail("A dedup-only filter must not decode images")

    monkeypatch.setattr(filters, "_prepare_binary_image", unexpected_prepare)
    raw = BinaryImage(b"not decoded by this policy", media_type="image/gif")
    url = ImageUrl("https://example.test/image.png")
    assert filters._project_images([_request("text", url)], None, reference_duplicate_images=True) is None
    seen = []

    async def respond(messages, _):
        seen.append(deepcopy(messages))
        yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(reference_duplicate_images=True, model_characteristics=HarnessModelCharacteristics(image_input=None)),
        model=FunctionModel(stream_function=respond),
        output_type=str,
        capabilities=(filters.ImageFilterCapability(prepare_images=False),) if authored_filter else (),
    )
    result = await executable.run([raw, raw, url, url], bindings=RunBindings.embedded())
    assert result.output_or_raise() == "done"
    assert _images(seen[0]) == ([raw, raw, url, url] if authored_filter else [raw, url, url])
    assert result.state is not None and _images(result.state.message_history) == [raw, raw, url, url]
