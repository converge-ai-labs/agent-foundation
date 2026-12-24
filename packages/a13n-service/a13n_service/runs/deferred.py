"""The Harness deferred-tool contract: what a suspended run waits for, and the resume that answers it.

The complete Harness requests are stored in the waiting run's checkpoint so resume retains
model/target correlation, identity and metadata. The public `Pending` projection is derived from them once, when the run suspends.
"""

from a13n_harness import DeferredToolCall, DeferredToolRequests, DeferredToolResume
from a13n_harness.tools.approval import APPROVAL_PRESENTATION_KEY
from a13n_harness.tools.client import client_tool_name
from a13n_harness.tools.identity import source_tool_id
from a13n_harness.tools.tool_search import grouped_tool_name
from pydantic import JsonValue, TypeAdapter
from pydantic_ai import ToolDenied, ToolFailed
from pydantic_ai.tools import DeferredToolResults

from a13n_service.resources.agents.toolsets import PLATFORM_SOURCE
from a13n_service.runs.schemas import Approve, Deny, Failed, Pending, PendingCall, Resume, Returned

ALIAS_PATH_FORMAT = 5
_REQUESTS = TypeAdapter(DeferredToolRequests)


def dump(requests: DeferredToolRequests) -> JsonValue:
    return _REQUESTS.dump_python(requests, mode="json")


def load(value: JsonValue, *, checkpoint_format: int) -> DeferredToolRequests:
    if checkpoint_format < ALIAS_PATH_FORMAT:
        raise ValueError("Deferred calls use an obsolete Environment path format")
    return _REQUESTS.validate_python(value)


def pending(requests: DeferredToolRequests) -> Pending:
    """Expose existing approval details; keep other native metadata in the checkpoint."""

    def project(entry: DeferredToolCall, *, approval: bool = False) -> PendingCall:
        part = entry.target_call
        metadata = requests.metadata.get(part.tool_call_id, {})
        presentation = metadata.get(APPROVAL_PRESENTATION_KEY) if approval else None
        tool_name = part.tool_name if approval else client_tool_name(part, metadata)
        if approval and entry.forwarded and isinstance(entry.model_call.args, str | dict):
            values = entry.model_call.args_as_dict()
            if (
                isinstance(group := values.get("group"), str)
                and isinstance(tool := values.get("tool"), str)
                and grouped_tool_name(group, tool) == part.tool_name
                and entry.target_identity == source_tool_id(PLATFORM_SOURCE, tool, kind="mcp")
            ):
                tool_name = tool
        return PendingCall.model_validate(
            {
                "tool_call_id": part.tool_call_id,
                "tool_name": tool_name,
                "arguments": part.args_as_dict(),
                "presentation": presentation,
                "terminal": not approval and entry.terminal,
            }
        )

    return Pending(
        approvals=tuple(project(entry, approval=True) for entry in requests.approvals),
        calls=tuple(project(entry) for entry in requests.calls),
    )


def fork_results(pending: Pending) -> Resume:
    """Fork abandons inherited waits in the new branch only; this is not a resume omission policy."""
    return Resume(
        approvals={
            item.tool_call_id: Deny(action="deny", reason="No decision was given") for item in pending.approvals
        },
        calls={item.tool_call_id: Failed(status="failed", message="No response was given") for item in pending.calls},
    )


def resume(requests: DeferredToolRequests, answers: Resume) -> DeferredToolResume:
    results = DeferredToolResults(
        approvals={
            call_id: True if isinstance(answer, Approve) else ToolDenied(answer.reason or "The call was rejected")
            for call_id, answer in answers.approvals.items()
        },
        calls={
            call_id: answer.value if isinstance(answer, Returned) else ToolFailed(answer.message)
            for call_id, answer in answers.calls.items()
        },
    )
    return DeferredToolResume(requests=requests, results=results)
