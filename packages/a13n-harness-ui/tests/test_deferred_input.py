"""Host checkpoint serialization preserves native accepted facts, not replay grants."""

from datetime import UTC, datetime

import pytest
from a13n_harness import DeferredToolCall, DeferredToolRequests, DeferredToolResume, HarnessState
from a13n_harness_ui.storage.contracts import (
    CompactChildDisplay,
    StoredChildCheckpoint,
    StoredContinuation,
    StoredDeferredInput,
)
from a13n_harness_ui.storage.objects import ObjectKind, ObjectRef
from pydantic_ai import ToolApproved, ToolDenied, ToolFailed, ToolReturn
from pydantic_ai.messages import ModelRequest, ModelResponse, ToolCallPart, ToolReturnPart
from pydantic_ai.tools import DeferredToolResults

_ORDINARY_VALUE = {"kind": "tool-failed", "message": "ordinary JSON"}
_FAILED_VALUE = ToolFailed("external failure")
_RICH_VALUE = ToolReturn({"ok": True}, content="explanation", metadata={"source": "client"})
_APPROVED = ToolApproved(override_args={"value": 2})
_DENIED = ToolDenied("declined")


@pytest.mark.parametrize(
    ("child", "forwarded", "value", "approval"),
    [
        (False, False, _ORDINARY_VALUE, _DENIED),
        (False, True, _ORDINARY_VALUE, _APPROVED),
        (True, False, _ORDINARY_VALUE, _APPROVED),
        (True, True, _ORDINARY_VALUE, _DENIED),
        (False, True, _FAILED_VALUE, _DENIED),
        (True, False, _FAILED_VALUE, _APPROVED),
        (False, False, _RICH_VALUE, _APPROVED),
        (True, True, _RICH_VALUE, _DENIED),
    ],
)
def test_checkpoint_roundtrip_preserves_native_accepted_input(tmp_path, child, value, approval, forwarded):
    calls = [ToolCallPart("lookup", {}, "call_external"), ToolCallPart("change", {"value": 1}, "call_local")]
    models = (
        [
            ToolCallPart("call_tool", {"tool": call.tool_name, "arguments": call.args}, "model-" + call.tool_call_id)
            for call in calls
        ]
        if forwarded
        else calls
    )
    entries = [
        DeferredToolCall(model, call, "tool/test/" + call.tool_name) for model, call in zip(models, calls, strict=True)
    ]
    state = HarnessState.new(thread_id="thread_test", message_history=[ModelResponse(parts=models)])
    accepted = DeferredToolResume(
        DeferredToolRequests(calls=entries[:1], approvals=entries[1:]),
        DeferredToolResults(
            calls={"call_external": value},
            approvals={"call_local": approval},
            metadata={"call_external": {"accepted": True}},
        ),
    )
    fields = dict(
        harness_release="0.0.0",
        run_composition=ObjectRef(
            object_kind=ObjectKind.run_composition, object_schema_version="1", logical_digest="0" * 64
        ),
        harness_state=state,
        accepted_input=StoredDeferredInput.capture(accepted, state),
        created_at=datetime.now(UTC),
    )
    if child:
        checkpoint = StoredChildCheckpoint(
            **fields,
            execution_id="execution_test",
            child_thread_id=state.thread_id,
            child_run_id="run_test",
            segment_index=0,
            display=CompactChildDisplay(),
            terminal=True,
        )
    else:
        checkpoint = StoredContinuation(**fields)
    path = tmp_path / "checkpoint.json"
    path.write_text(checkpoint.model_dump_json())
    restored = type(checkpoint).model_validate_json(path.read_text())
    assert restored.accepted_input is not None
    recovered = restored.accepted_input.recover()
    assert recovered.recovery
    assert recovered.results.to_tool_call_results() == accepted.results.to_tool_call_results()
    assert recovered.results.metadata == accepted.results.metadata
    assert recovered.requests == accepted.requests

    incorporated = HarnessState.new(
        thread_id=state.thread_id,
        message_history=[
            *state.message_history,
            ModelRequest(parts=[ToolReturnPart(models[0].tool_name, "known", models[0].tool_call_id)]),
        ],
    )
    retained = StoredDeferredInput.capture(recovered, incorporated)
    assert retained is not None and retained.results.calls == {}
    completed = HarnessState.new(
        thread_id=state.thread_id,
        message_history=[
            *incorporated.message_history,
            ModelRequest(parts=[ToolReturnPart(models[1].tool_name, "closed", models[1].tool_call_id)]),
        ],
    )
    assert StoredDeferredInput.capture(retained.recover(), completed) is None


def test_async_child_missing_responses_are_failures_not_successful_answers():
    from a13n_harness_ui.subagent_operator import _deny_deferred

    requests = DeferredToolRequests(
        calls=[
            DeferredToolCall(call, call, "tool/test/" + call.tool_name)
            for call in [ToolCallPart("ask_user_question", {}, "question"), ToolCallPart("external", {}, "external")]
        ],
        approvals=[
            DeferredToolCall(call, call, "tool/test/" + call.tool_name)
            for call in [ToolCallPart("change", {}, "approval")]
        ],
    )
    denied = _deny_deferred(requests)
    assert all(isinstance(result, ToolFailed) for result in denied.results.calls.values())
    assert isinstance(denied.results.approvals["approval"], ToolDenied)
