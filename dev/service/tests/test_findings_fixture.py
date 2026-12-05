"""The scripted analyst consumes the production task and native, handle-based tool protocol."""

import json
from datetime import UTC, datetime
from pathlib import Path

from a13n_service.runs.findings.inputs import AnalysisInput
from a13n_service.runs.findings.schemas import AnalysisScope, FindingCreate

from dev.fixtures.findings import LIST_TRACES, READ_SPANS, READ_TRACE, SUBMIT, analysis_task, steps
from dev.fixtures.model import planned_tool

ROOT = Path(__file__).resolve().parents[3]
TRACE = "a" * 32
ROOT_SPAN = "b" * 16
CHILD = "c" * 16
RUN = "run_11111111111111111111"
AGENT = "ap_22222222222222222222"
REVISION = "apr_33333333333333333333"


def analysis_prompt(heading="A changed human-readable heading", *, scope=None) -> str:
    task = AnalysisInput(
        analysis_id="fan_fixture",
        scope=scope or AnalysisScope(trace_id=TRACE),
        trigger="manual",
        focus_after=None,
        focus_before=None,
        previous_analysis_id=None,
        previous_run_id=None,
        previous_analysis_at=None,
        trace_queryable_since=datetime(2026, 11, 5, tzinfo=UTC),
        presets={"execution": "Inspect errors."},
        requirements="Read child evidence.",
        auto_reopen=False,
    )
    return f"Current Environment mounts (trusted dynamic context):\n{{}}\n{heading}\n{task.model_dump_json()}"


def root_payload(prompt):
    return json.dumps(
        {
            "attributes": {
                "a13n.observation.metadata.service_run_id": RUN,
                "a13n.observation.metadata.agent_id": AGENT,
                "a13n.observation.metadata.agent_revision_id": REVISION,
                "a13n.input": prompt,
            }
        }
    )


def exchange(messages, action, value):
    name, arguments = action
    call_id = f"call-{len(messages)}"
    messages.extend(
        [
            {
                "role": "assistant",
                "tool_calls": [{"id": call_id, "function": {"name": name, "arguments": json.dumps(arguments)}}],
            },
            {"role": "tool", "tool_call_id": call_id, "content": json.dumps(value)},
        ]
    )


def test_analyst_reads_actual_handles_and_continuations_before_native_submission():
    prompt, messages = analysis_prompt(), []
    payload = root_payload("[finding-shipping]")
    split = payload.index("shipping]")
    responses = [
        {"summary": {"id": ROOT_SPAN, "trace_id": TRACE}, "content": {"all": "opaque-root"}},
        {"fragment": {"text": payload[:split], "has_more": True}, "continuation": "opaque-next"},
        {"fragment": {"text": payload[split:], "has_more": False}, "continuation": None},
        {
            "items": [
                {"id": ROOT_SPAN, "kind": "agent"},
                {"id": "d" * 16, "kind": "span"},
                {"id": CHILD, "kind": "tool"},
            ],
            "next_cursor": None,
        },
        {"summary": {"id": CHILD, "trace_id": TRACE}, "content": {"all": "opaque-child"}},
        {"fragment": {"text": '{"output":"unverified price"}', "has_more": False}, "continuation": None},
    ]
    completed = []
    for response in responses:
        plan = steps(messages, prompt)
        assert plan[:-1] == completed
        action = plan[-1]
        completed.append(action)
        exchange(messages, action, response)
    plan = steps(messages, prompt)
    assert plan[:-1] == completed
    assert [name for name, _ in plan] == [
        READ_TRACE,
        "read_content",
        "read_content",
        READ_SPANS,
        "get_trace_span",
        "read_content",
        SUBMIT,
    ]
    assert plan[1][1] == {"reference": "opaque-root"}
    assert plan[2][1] == {"reference": "opaque-next"}
    assert plan[5][1] == {"reference": "opaque-child"}
    finding = FindingCreate.model_validate(plan[-1][1])
    assert finding.agent_id == AGENT
    assert finding.agent_revision_id == REVISION
    assert finding.evidence[0].run_id == RUN
    assert finding.evidence[0].span_ids == [ROOT_SPAN, CHILD]
    assert finding.source_key == f"fan_fixture:{TRACE}:shipping"
    body = {"messages": messages, "tools": [{"function": {"name": SUBMIT}}]}
    assert planned_tool(body, prompt)["function"]["name"] == SUBMIT
    assert steps(messages, analysis_prompt("Another heading")) == plan


def test_analyst_discovers_candidate_traces_with_the_scope_filters():
    scope = AnalysisScope(agent_id=AGENT, attribute=["kind:preview"], started_after=datetime(2026, 12, 4, tzinfo=UTC))
    prompt, messages = analysis_prompt(scope=scope), []
    discovery = (
        LIST_TRACES,
        {"agent_id": AGENT, "attribute": ["kind:preview"], "started_after": "2026-12-04T00:00:00Z", "limit": 20},
    )
    assert steps(messages, prompt) == [discovery]
    exchange(messages, discovery, {"items": [{"trace_id": TRACE}], "next_cursor": None})
    assert steps(messages, prompt) == [discovery, (READ_TRACE, {"trace_id": TRACE})]


def test_analyst_abstains_from_unread_and_unrecognized_content():
    prompt, messages = analysis_prompt(), []
    assert steps(messages, prompt) == [(READ_TRACE, {"trace_id": TRACE})]
    exchange(messages, steps(messages, prompt)[-1], {"summary": {"id": ROOT_SPAN}, "content": {"all": "opaque"}})
    exchange(
        messages,
        steps(messages, prompt)[-1],
        {"fragment": {"text": root_payload("Ordinary local prompt")}, "continuation": None},
    )
    exchange(messages, steps(messages, prompt)[-1], {"items": [], "next_cursor": None})
    assert SUBMIT not in [name for name, _ in steps(messages, prompt)]
    assert analysis_task("Analysis fan_fixture. malformed investigation") is None
    assert analysis_task("Ordinary local prompt") is None


def test_analyst_tools_name_the_platform_operations():
    paths = json.loads((ROOT / "proto/a13n-service/openapi.json").read_text())["paths"]
    assert (LIST_TRACES, READ_TRACE, READ_SPANS, SUBMIT) == (
        paths["/api/v1/traces"]["get"]["operationId"],
        paths["/api/v1/traces/{trace_id}"]["get"]["operationId"],
        paths["/api/v1/traces/{trace_id}/spans"]["get"]["operationId"],
        paths["/api/v1/findings"]["post"]["operationId"],
    )
