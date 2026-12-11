from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from a13n_harness import DeferredToolCall, DeferredToolRequests
from a13n_harness_ui.surfaces import ApprovalRequestView
from a13n_harness_ui.terminal_projection import TerminalProjectionService
from a13n_harness_ui.thread_service import ThreadService
from pydantic_ai.messages import ToolCallPart


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("bound", "forwarded", "oversized"),
    [
        (False, False, "none"),
        (True, True, "none"),
        (False, True, "arguments"),
        (True, False, "arguments"),
        (True, True, "arguments"),
        (False, False, "metadata"),
        (True, True, "metadata"),
    ],
)
async def test_approval_projection_preserves_omission_and_override_capabilities(bound, oversized, forwarded):
    metadata = {"note": "x" * (70_000 if oversized == "metadata" else 5)}
    if bound:
        metadata["a13n.harness.tool-approval"] = {"tool_id": "custom.publish", "binding": "captured"}
    request = ToolCallPart("publish", {"value": "x" * (70_000 if oversized == "arguments" else 5)}, "approval")
    model = (
        ToolCallPart("call_tool", {"group": "tools", "tool": "publish", "arguments": request.args}, "model")
        if forwarded
        else request
    )
    pending = DeferredToolRequests(
        approvals=[DeferredToolCall(model, request, "tool/test/publish")], metadata={"approval": metadata}
    )
    thread = SimpleNamespace(
        continuation=SimpleNamespace(logical_digest="a" * 64), read_model=SimpleNamespace(deferred_requests=pending)
    )
    projection = TerminalProjectionService(
        store=SimpleNamespace(threads=SimpleNamespace(get=AsyncMock(return_value=thread))),
        configurations=None,
        thread_service=Mock(spec=ThreadService),
        threads=None,
        thread_links=None,
        root_runs=SimpleNamespace(interaction_deadline=lambda _thread_id, _continuation_id: None),
        children=None,
        configuration_path=None,
        environments=None,
        resolver=None,
    )
    batch = await projection.decisions(thread_id="thread-one")
    assert batch is not None
    approval = batch.requests[0]
    assert isinstance(approval, ApprovalRequestView)
    assert approval.tool_name == "publish" and approval.request_id == "approval"
    assert approval.arguments_omitted is (oversized == "arguments")
    assert approval.metadata_omitted is (oversized == "metadata")
    assert approval.override_allowed is (oversized != "arguments")
    if oversized == "metadata":
        assert approval.metadata is None
    else:
        assert approval.metadata == metadata


@pytest.mark.anyio
@pytest.mark.parametrize("question", [False, True])
@pytest.mark.parametrize("forwarded", [False, True])
async def test_external_and_question_projection_disclose_metadata_omissions(question, forwarded):
    args = (
        {
            "questions": [
                {
                    "header": "Pick",
                    "question": "Where?",
                    "options": [{"label": "Left", "description": "First"}, {"label": "Right", "description": "Second"}],
                }
            ]
        }
        if question
        else {}
    )
    name = "ask_user_question" if question else "lookup"
    request = ToolCallPart("clients__" + name if forwarded else name, args, "call")
    pending = DeferredToolRequests(
        calls=[
            DeferredToolCall(
                ToolCallPart("call_tool", {}, "model") if forwarded else request, request, "tool/test/" + name
            )
        ],
        metadata={
            "call": {"note": "x" * 70_000, "a13n.harness.client-tool": {"declared_name": name, "toolset_id": "editor"}}
        },
    )
    thread = SimpleNamespace(
        continuation=SimpleNamespace(logical_digest="a" * 64), read_model=SimpleNamespace(deferred_requests=pending)
    )
    projection = TerminalProjectionService(
        store=SimpleNamespace(threads=SimpleNamespace(get=AsyncMock(return_value=thread))),
        configurations=None,
        thread_service=Mock(spec=ThreadService),
        threads=None,
        thread_links=None,
        root_runs=SimpleNamespace(interaction_deadline=lambda _thread_id, _continuation_id: None),
        children=None,
        configuration_path=None,
        environments=None,
        resolver=None,
    )
    batch = await projection.decisions(thread_id="thread-one")
    assert batch is not None
    assert batch.requests[0].tool_name == name and batch.requests[0].request_id == "call"
    assert batch.requests[0].kind == ("question" if question else "external")
    assert batch.requests[0].metadata is None
    assert batch.requests[0].metadata_omitted
