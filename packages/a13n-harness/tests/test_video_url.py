from __future__ import annotations

import json
from copy import deepcopy

import pytest
from a13n_harness import (
    AgentSpec,
    HarnessBuilder,
    HarnessModelCharacteristics,
    ModelCapability,
    RunBindings,
)
from a13n_harness._video_urls import video_url_error
from a13n_harness.filters.video_url import project_video_urls
from a13n_harness.tools import (
    InvocationPolicyDecision,
    ToolPermissions,
    ToolPermissionsCapability,
)
from pydantic_ai import BinaryContent, VideoUrl
from pydantic_ai.messages import ModelRequest, ToolReturnPart, UserPromptPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

pytestmark = pytest.mark.anyio
YOUTUBE = "https://www.youtube.com/watch?v=9hE5-98ZeCg"
VIDEO = "https://cdn.example.com/video.mp4"


def _characteristics(*capabilities: str) -> HarnessModelCharacteristics:
    return HarnessModelCharacteristics(
        capabilities=frozenset(ModelCapability(value) for value in capabilities if value != "youtube"),
        url_input={"video": ["youtube"] if "youtube" in capabilities else []},
    )


class _Allow:
    async def __call__(self, invocation, metadata, *, context):
        return InvocationPolicyDecision.allow()


def _videos(messages) -> list[VideoUrl]:
    return [
        item
        for message in messages
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, (UserPromptPart, ToolReturnPart))
        for item in (part.content if isinstance(part.content, (list, tuple)) else [part.content])
        if isinstance(item, VideoUrl)
    ]


@pytest.mark.parametrize(
    ("capabilities", "url", "expected"),
    [
        ((), YOUTUBE, "video_url_unsupported"),
        (("video_understanding",), YOUTUBE, "video_url_unsupported"),
        (("youtube",), YOUTUBE, None),
        (("youtube",), "https://youtu.be/9hE5-98ZeCg", None),
        (("youtube",), VIDEO, "video_url_requires_materialization"),
        (("video_understanding",), VIDEO, "video_url_requires_materialization"),
        (("youtube",), "https://youtube.com.evil.example/video.mp4", "video_url_requires_materialization"),
        (("youtube",), "file:///video.mp4", "video_url_invalid"),
        (("youtube",), "https://user:secret@example.com/video.mp4", "video_url_invalid"),
        (("youtube",), "https://example.com/video.mp4?apikey=secret", "video_url_invalid"),
        (("youtube",), "https://example.com/video.mp4#secret", "video_url_invalid"),
    ],
)
def test_video_url_admission_is_explicit_and_provider_neutral(capabilities, url, expected) -> None:
    assert video_url_error(VideoUrl(url), _characteristics(*capabilities)) == expected


@pytest.mark.parametrize("force_download", [True, "allow-local"])
def test_video_urls_cannot_request_a_download(force_download) -> None:
    assert (
        video_url_error(VideoUrl(VIDEO, force_download=force_download), _characteristics("video_understanding"))
        == "video_url_invalid"
    )


@pytest.mark.parametrize("surface", ["user-list", "user-tuple", "tool-list", "tool-scalar"])
def test_url_filter_preserves_history_and_other_content(surface) -> None:
    supported = VideoUrl(YOUTUBE, identifier="youtube", vendor_metadata={"fps": 1.0})
    unsupported = VideoUrl(VIDEO)
    contents = ["before", supported, unsupported, BinaryContent(b"video", media_type="video/mp4"), "after"]
    part = (
        UserPromptPart(contents if surface == "user-list" else tuple(contents))
        if surface.startswith("user")
        else ToolReturnPart("video", contents if surface == "tool-list" else unsupported, tool_call_id="video-1")
    )
    history = [ModelRequest(parts=[part])]
    snapshot = deepcopy(history)
    projected = project_video_urls(history, _characteristics("youtube"))
    assert projected is not None
    assert history == snapshot
    assert len(_videos(projected)) == (0 if surface == "tool-scalar" else 1)
    assert "filtered-content" in repr(projected)
    if surface != "tool-scalar":
        assert _videos(projected)[0].identifier == "youtube"
        assert _videos(projected)[0].vendor_metadata == {"fps": 1.0}
        assert "before" in repr(projected) and "after" in repr(projected)
    assert project_video_urls(history, _characteristics("youtube", "video_understanding")) is not None


async def test_default_tool_still_obeys_permission_denial() -> None:
    seen = []

    async def stream(messages, info):
        seen.append(deepcopy(messages))
        if len(seen) > 1:
            yield "done"
        else:
            yield {
                0: DeltaToolCall(name="read_media_url", json_args=json.dumps({"url": YOUTUBE}), tool_call_id="denied-1")
            }

    agent = HarnessBuilder().build(
        AgentSpec(model_characteristics=_characteristics("youtube")),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(ToolPermissionsCapability(ToolPermissions(rules={"media.read_video_url": "deny"})),),
    )
    result = await agent.run("Inspect")
    assert result.output_or_raise() == "done"
    assert not _videos(seen[-1])
    assert "denied" in repr(seen[-1]).lower()


@pytest.mark.parametrize("source", ["definition", "run"])
def test_video_url_owner_cannot_be_replaced_by_caller_capabilities(source) -> None:
    from a13n_harness.capabilities import VideoUrlCapability
    from a13n_harness.errors import DefinitionError

    with pytest.raises(DefinitionError) as exc:
        if source == "run":
            executable = HarnessBuilder().build(AgentSpec(), output_type=str)
            executable.stream("Inspect", bindings=RunBindings.embedded(capabilities=(VideoUrlCapability(),)))
        else:
            HarnessBuilder().build(AgentSpec(), output_type=str, capabilities=(VideoUrlCapability(),))
    assert exc.value.code == "capability_scope_invalid"
