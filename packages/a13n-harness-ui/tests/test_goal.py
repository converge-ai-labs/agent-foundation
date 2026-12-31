from __future__ import annotations

import json
from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from a13n_harness import HarnessBuilder, HarnessState, RunBindings
from a13n_harness.capabilities import CompactionCapability, CompactionPolicy, HandoffCapability
from a13n_harness.capabilities.context import _COMPACTION_PROMPT
from a13n_harness.model_context import ModelContextHistory, user_prompt_content
from a13n_harness_ui.errors import StoreConflictError
from a13n_harness_ui.goal import GoalCapability, GoalState, GoalView, saved_goal
from a13n_harness_ui.goal_prompts import (
    activation_guidance,
    goal_check_prompt,
    goal_update_prompt,
    has_blocked_marker,
    has_completion_marker,
    post_restore_audit_prompt,
)
from a13n_harness_ui.root_checkpoint import RootCheckpointCapability
from anyio import Event, fail_after
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.messages import ModelMessage, ModelRequest, ModelResponse, TextPart, UserPromptPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel
from pydantic_ai.usage import RequestUsage

from .app_test_support import _write_configuration, asgi_app

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]


def _text(messages: list[ModelMessage]) -> str:
    return "\n".join(
        item.content
        for message in messages
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, UserPromptPart)
        for item in user_prompt_content(part)
        if isinstance(item.content, str)
    )


@pytest.mark.parametrize(
    ("output", "expected"),
    [
        ("Done\n [GOAL_COMPLETE] \n", True),
        ("Use [GOAL_COMPLETE] later", False),
        ("```text\n\n[GOAL_COMPLETE]\n\n```", True),
        ("```text\n[GOAL_COMPLETE]\nExample text\n```", False),
        ("    [GOAL_COMPLETE]\n", False),
    ],
)
def test_goal_markers_follow_standalone_markdown_rules(output, expected):
    assert has_completion_marker(output) is expected
    assert has_blocked_marker(output.replace("COMPLETE", "BLOCKED")) is expected


def test_goal_markers_are_detected_independently():
    output = "[GOAL_BLOCKED]\n~~~\n[GOAL_COMPLETE]\n~~~"
    assert has_blocked_marker(output)
    assert has_completion_marker(output)


def test_audit_prompts_escape_objective_and_preserve_verification_scope():
    prompt = goal_check_prompt("A & <B>")
    assert "A &amp; &lt;B&gt;" in prompt
    assert "current evidence" in prompt
    assert len(goal_check_prompt("Long " * 5_000, 4, "goal/4/goal.md")) < 200
    audit = post_restore_audit_prompt("<task>", "<source>")
    assert "&lt;task&gt;" in audit
    assert "&lt;source&gt;" in audit
    assert "not proof" in audit
    assert "Re-read goal.md (rev 4)" in post_restore_audit_prompt("task", "compact", 4, "goal/4/goal.md")
    guidance = activation_guidance(coordinator=True)
    assert all(word in guidance for word in ("[GOAL_COMPLETE]", "[GOAL_BLOCKED]", "callback", "end normally"))


def test_goal_diff_names_the_new_file():
    baseline = "Verify the checkout.\n" + "Keep existing evidence.\n" * 80
    objective = baseline.replace("Verify the checkout.", "Verify the load test.")
    update = goal_update_prompt(objective, 3, "goal/id/3/digest/goal.md", 1, baseline)
    assert '<goal-updated from="1" to="3">' in update
    assert "<diff>" in update and "+Verify the load test." in update
    assert "Full objective: goal.md (rev 3) at goal/id/3/digest/goal.md." in update


@pytest.mark.parametrize("delivered_revision", [2, 3])
def test_acp_fresh_session_receives_full_objective_even_with_a_previous_watermark(delivered_revision):
    baseline = "Check everything\n" * 12
    objective = baseline + "Verify recovery"
    goal = GoalState(
        goal_id="goal_example",
        objective=objective,
        revision=3,
        delivered_revision=delivered_revision,
        delivered_objective=baseline,
    )
    capability = GoalCapability(goal)
    blocks = capability.request_blocks(ModelContextHistory(()), goal, fresh_session=True)
    text = "\n".join(block.content for block in blocks)
    assert objective in text and "<diff>" not in text


@pytest.mark.parametrize(
    ("limit", "outputs", "status", "iteration", "restore_audit"),
    [
        (10, ["[GOAL_COMPLETE]\n[GOAL_BLOCKED]"], "blocked", 0, False),
        (0, ["[GOAL_BLOCKED]"], "blocked", 0, True),
        (10, ["part one", "part two", "[GOAL_COMPLETE]"], "verified", 2, False),
        (1, ["part one", "not yet"], "max_iterations", 1, False),
        (0, ["[GOAL_COMPLETE]"], "verified", 0, False),
    ],
)
async def test_native_goal_continuations_stay_inside_one_run(limit, outputs, status, iteration, restore_audit):
    calls = []
    saved = []
    changes = []

    async def save(state):
        saved.append(state)
        return f"checkpoint-{len(saved)}"

    async def changed(goal):
        changes.append(goal)

    async def model(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        calls.append(_text(messages))
        assert len(saved) == len(calls)
        yield outputs[len(calls) - 1]

    capability = GoalCapability(
        GoalView(objective="Implement all requirements", max_iterations=limit, needs_restore_audit=restore_audit),
        changed=changed,
    )
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=model),
        capabilities=(capability, RootCheckpointCapability(save)),
    )
    result = await executable.run("Implement all requirements", bindings=RunBindings.embedded())
    assert result.status == "completed"
    assert result.output == outputs[-1]
    assert len(calls) == len(outputs)
    assert "goal-check" not in calls[0]
    if len(calls) > 1:
        assert "<goal-check>" in calls[1]
        assert saved_goal(saved[1]).iteration == 1
    goal = saved_goal(result.state)
    assert goal.status == status
    assert goal.iteration == iteration
    assert changes[-1].status == status


@pytest.mark.parametrize("kind,limit", [("summarize", 1), ("compact", 0), ("recovery", 1)])
async def test_context_replacement_requires_fresh_audit_before_marker_and_checkpoint(kind, limit):
    from pydantic_ai.exceptions import ModelContextWindowExceededError

    saved = []
    calls = []
    helper_calls = []
    first_root_checkpoint = []

    async def save(state):
        saved.append(state)
        return f"checkpoint-{len(saved)}"

    async def model(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        text = _text(messages)
        if _COMPACTION_PROMPT in text:
            helper_calls.append(text)
            if kind == "recovery":
                raise ModelContextWindowExceededError("test", "summary overflow")
            # A nested helper marker must never verify the root Goal.
            yield "Summary of current work\n[GOAL_COMPLETE]"
            return
        calls.append(text)
        if kind == "recovery" and len(calls) == 1:
            raise ModelContextWindowExceededError("test", "primary overflow")
        if kind == "summarize" and len(calls) == 1:
            yield {
                0: DeltaToolCall(
                    name="summarize", json_args=json.dumps({"content": "Continue auditing"}), tool_call_id="summary"
                )
            }
            return
        if len(calls) == (2 if kind in {"summarize", "recovery"} else 1):
            first_root_checkpoint.append(saved_goal(saved[-1]))
        yield "[GOAL_COMPLETE]"

    goal = GoalCapability(GoalView(objective="Verify every requirement", max_iterations=limit))
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=model),
        capabilities=(
            goal,
            RootCheckpointCapability(save),
            *(
                (HandoffCapability(),)
                if kind == "summarize"
                else (CompactionCapability(CompactionPolicy(trigger_tokens=2000)),)
                if kind == "compact"
                else ()
            ),
        ),
    )
    previous = HarnessState.new(
        message_history=(
            ModelRequest(parts=[UserPromptPart("Previous task")]),
            ModelResponse(parts=[TextPart("Earlier work")], usage=RequestUsage(input_tokens=2100)),
        )
    )
    result = await executable.run("Verify every requirement", bindings=RunBindings.embedded(), previous_state=previous)
    assert result.status == "completed"
    assert first_root_checkpoint
    assert first_root_checkpoint[0].needs_restore_audit
    assert first_root_checkpoint[0].iteration == 0
    assert saved_goal(result.state).status == ("verified" if limit else "max_iterations")
    assert saved_goal(result.state).iteration == limit
    assert saved_goal(result.state).needs_restore_audit is (not limit)
    assert ("<goal-post-restore-audit>" in calls[-1]) is bool(limit)
    assert len(saved) == len(calls)
    assert len(helper_calls) == (1 if kind in {"compact", "recovery"} else 0)


@pytest.mark.parametrize("fail", [False, True])
async def test_steering_after_completion_candidate_requires_another_goal_check(fail):
    from a13n_harness.context import AgentContext
    from pydantic_ai import RunContext
    from pydantic_ai.capabilities import AbstractCapability

    calls = 0

    class Steering(AbstractCapability[AgentContext]):
        async def after_output_process(self, ctx: RunContext[AgentContext], *, output_context, output):
            if calls == 1:
                ctx.enqueue("Requirement B is still incomplete", priority="asap")
            return output

    async def model(messages, info):
        nonlocal calls
        calls += 1
        if calls == 2:
            if fail:
                raise ValueError("Model failed after steering")
            yield "Requirement B still needs work"
        else:
            yield "[GOAL_COMPLETE]"

    goal = GoalCapability(GoalView(objective="Complete A and B"))
    executable = HarnessBuilder().build(
        AgentSpec(), output_type=str, model=FunctionModel(stream_function=model), capabilities=(goal, Steering())
    )
    result = await executable.run("Complete A and B", bindings=RunBindings.embedded())
    state = await goal.finish(result.state, status=result.status, usage=result.usage)
    assert saved_goal(state).status == ("error" if fail else "verified")
    assert calls == (2 if fail else 3)
    assert saved_goal(state).iteration == (0 if fail else 1)


@pytest.mark.parametrize("structured", [False, True])
async def test_app_captures_authored_objective_before_surface_transform_and_clears_on_normal_input(
    tmp_path, monkeypatch, structured
):
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.model_runtime import HarnessUiModelResolver
    from a13n_harness_ui.thread_files import ComposerInput
    from pydantic_ai.messages import TextContent

    from .app_test_support import _settings

    root = _write_configuration(tmp_path)
    root.write_text(root.read_text() + "\nmax_goal_iterations: 0\n")
    objective = 'Implement "all" requirements\nand report the evidence.'

    async def model(messages, info):
        yield "Still incomplete"

    async def resolve(self, context, model_id):
        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    settings = _settings(tmp_path / "state")
    async with open_harness_ui_app(settings, configuration_path=root) as app:
        thread = await app.create_thread()
        prompt = (
            [TextContent(objective), TextContent("Not authored intent", metadata={"display": False})]
            if structured
            else ComposerInput(parts=(objective,))
        )
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt=prompt, mode="goal", input_surface="webui")
        operation = await app.wait_root_operation(receipt.receipt_id)
        assert operation.goal.objective == objective
        assert operation.goal.max_iterations == 0
        assert operation.goal.status == "max_iterations"
        assert operation.goal.iteration == 0
    async with open_harness_ui_app(settings, configuration_path=root) as app:
        detail = await app.get_thread(thread.thread_id)
        assert detail.thread.goal.objective == objective
        assert detail.thread.goal.status == "max_iterations"
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Use normal mode")
        operation = await app.wait_root_operation(receipt.receipt_id)
        assert operation.goal is None
        assert (await app.get_thread(thread.thread_id)).thread.goal is None


@pytest.mark.parametrize("mode", ["normal", "goal"])
async def test_native_root_output_validation_preserves_empty_retry_budget_and_goal_verification(
    tmp_path, monkeypatch, mode
):
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.model_runtime import HarnessUiModelResolver
    from a13n_harness_ui.surfaces import RootOperationStatus

    from .app_test_support import _settings

    calls = 0

    async def model(messages, info):
        nonlocal calls
        calls += 1
        output_tools = {tool.name for tool in info.output_tools}
        if mode == "normal":
            assert "finish_silently" in output_tools
            yield {}  # No assistant text or tool call.
        else:
            assert "finish_silently" in output_tools
            if calls == 1:
                # The model sees the same output tool list but cannot quietly finish an active Goal.
                yield {0: DeltaToolCall(name="finish_silently", json_args="{}", tool_call_id="stale-tool")}
            elif calls == 2:
                yield "Work is done, but I still need to check the evidence."
            else:
                assert "<goal-check>" in _text(messages)
                yield "I checked the evidence.\n[GOAL_COMPLETE]"

    async def resolve(self, context, model_id):
        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    async with open_harness_ui_app(
        _settings(tmp_path / "data"), configuration_path=_write_configuration(tmp_path)
    ) as app:
        thread = await app.create_thread()
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Do and verify the work.", mode=mode)
        operation = await app.wait_root_operation(receipt.receipt_id)
        if mode == "normal":
            assert operation.status is RootOperationStatus.failed
            assert operation.outcome is not None
            failure = operation.outcome.execution.failure
            assert failure is not None and failure.code == "agent_run_failed"
            assert calls == 4  # Initial request plus the three ordinary output retries.
        else:
            assert operation.status is RootOperationStatus.completed
            assert operation.goal is not None and operation.goal.status == "verified"
            assert operation.goal.iteration == 1 and calls == 3


@pytest.mark.parametrize("edit", [False, True])
async def test_goal_http_receipt_tracks_private_check_and_verified_outcome(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, edit: bool
) -> None:
    from a13n_harness_ui.model_runtime import HarnessUiModelResolver

    root = _write_configuration(tmp_path)
    checking, release_check = Event(), Event()
    objective = "Verify the complete task"

    async def model(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        if "<goal-check>" not in _text(messages):
            yield "Implementation complete; about to check it."
        else:
            checking.set()
            await release_check.wait()
            yield "Every requirement checked.\n[GOAL_COMPLETE]"

    async def resolve(self, context, model_id):
        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    async with asgi_app(tmp_path, configuration_path=root) as (api, app):
        created = await api.post("/api/threads", json={})
        assert created.status_code == 200, created.text
        prefix = f"/api/threads/{created.json()['thread_id']}"
        empty = await api.post(prefix + "/submit", json={"parts": ["  "], "mode": "goal"})
        assert empty.status_code == 400
        detail = (await api.get(prefix)).json()["thread"]
        assert detail["goal"] is None and detail["root_activity"]["state"] == "inactive"

        response = await api.post(prefix + "/submit", json={"parts": [objective], "mode": "goal"})
        assert response.status_code == 200, response.text
        receipt = response.json()["receipt_id"]
        operation = f"/api/operations/{receipt}"
        try:
            with fail_after(10):
                await checking.wait()
            active = (await api.get(operation)).json()
            assert active["status"] == "running"
            assert (active["goal"]["status"], active["goal"]["iteration"]) == ("checking", 1)
            if edit:
                update = await api.patch(
                    prefix + "/goal",
                    json={
                        "objective": "Verify the revised requirements",
                        "expected_revision": 1,
                        "expected_goal_id": active["goal"]["goal_id"],
                    },
                )
                assert update.status_code == 200, update.text
                accepted = update.json()["thread"]["goal"]
                assert accepted["revision"] == 2 and accepted["delivered_revision"] == 1
                assert accepted["objective"] == "Verify the revised requirements"
        finally:
            release_check.set()
        await app.wait_root_operation(receipt, timeout_seconds=10)
        saved = (await api.get(operation)).json()
        assert saved["status"] == "completed"
        goal = saved["goal"]
        assert (goal["status"], goal["iteration"]) == ("verified", 1)
        assert goal["objective"] == ("Verify the revised requirements" if edit else objective)
        assert goal["revision"] == goal["delivered_revision"] == (2 if edit else 1)
        assert (await api.get(prefix)).json()["thread"]["goal"] == goal
        history = (await api.get(prefix + "/transcript")).json()
        visible = [
            part
            for entry in history["entries"]
            for part in entry["parts"]
            if (part.get("metadata") or {}).get("display") is not False
        ]
        assert [part["text"] for part in visible if part["kind"] == "user"] == [objective]
        display = json.dumps(visible)
        assert "[GOAL_COMPLETE]" in display and "<goal-check>" not in display


async def test_resumed_goal_token_totals_do_not_double_count_a_segment():
    from a13n_harness.usage import RunUsageSummary

    previous = GoalView(objective="task", input_tokens=10, output_tokens=5, status="suspended")
    capability = GoalCapability(previous)
    usage = RunUsageSummary(input_tokens=20, output_tokens=7)
    first = await capability.finish(HarnessState.new(), status="suspended", usage=usage)
    repeated = await capability.finish(first, status="suspended", usage=usage)
    assert saved_goal(repeated).input_tokens == 30
    assert saved_goal(repeated).output_tokens == 12


async def test_goal_publishes_live_tokens_after_model_requests_without_duplicates():
    from pydantic_ai.capabilities import Capability
    from pydantic_ai.toolsets import FunctionToolset

    changes: list[GoalView] = []
    tool_started = Event()
    release_tool = Event()
    calls = 0

    async def changed(goal: GoalView) -> None:
        changes.append(goal)

    tools = FunctionToolset()

    @tools.tool_plain
    async def inspect_step(note: str) -> str:
        tool_started.set()
        await release_tool.wait()
        return f"checked: {note}"

    async def model(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        nonlocal calls
        calls += 1
        if calls == 1:
            yield {0: DeltaToolCall(name="inspect_step", json_args=json.dumps({"note": "step-1"}), tool_call_id="c1")}
            return
        yield "All checks completed.\n[GOAL_COMPLETE]"

    capability = GoalCapability(GoalView(objective="Verify live token updates"), changed=changed)
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=model),
        capabilities=(capability, Capability(id="test-tools", toolsets=(tools,))),
    )

    observed_during_tool: list[GoalView] = []

    async def observer() -> None:
        with fail_after(10):
            await tool_started.wait()
        observed_during_tool.extend(changes)
        release_tool.set()

    import anyio

    async with anyio.create_task_group() as tg:
        tg.start_soon(observer)
        result = await executable.run("Verify live token updates", bindings=RunBindings.embedded())

    assert result.status == "completed"
    # Before the tool even finished, after_model_request must have published non-zero tokens.
    assert len(observed_during_tool) == 2
    assert (
        observed_during_tool[0].status,
        observed_during_tool[0].input_tokens,
        observed_during_tool[0].output_tokens,
    ) == (
        "working",
        0,
        0,
    )
    assert observed_during_tool[1].status == "working"
    assert observed_during_tool[1].input_tokens > 0
    assert observed_during_tool[1].output_tokens > 0
    from itertools import pairwise

    # Final tokens increase after the second model request and no adjacent duplicate snapshots were emitted.
    assert changes[-1].status == "verified"
    assert changes[-1].input_tokens > observed_during_tool[1].input_tokens
    assert changes[-1].output_tokens > observed_during_tool[1].output_tokens
    assert all(left != right for left, right in pairwise(changes))


async def test_goal_save_progress_skips_publish_when_usage_is_unchanged():
    from types import SimpleNamespace

    from a13n_harness.usage import RunUsageSummary

    changes: list[GoalView] = []
    saved: list[GoalView] = []

    async def changed(goal: GoalView) -> None:
        changes.append(goal)

    class _State:
        async def write(self, key: str, value: GoalView, *, version: str) -> None:
            saved.append(value)

    snapshot = SimpleNamespace(usage_id="usage-1", summary=RunUsageSummary(input_tokens=40, output_tokens=10))
    deps = SimpleNamespace(usage_snapshot=snapshot, state=_State())
    ctx = SimpleNamespace(deps=deps, run_id="run-1")

    capability = GoalCapability(GoalView(objective="Avoid no-op publishes"), changed=changed)
    await capability.save_progress(ctx)  # type: ignore[arg-type]
    await capability.save_progress(ctx)  # type: ignore[arg-type]

    assert len(changes) == 1
    assert (changes[0].input_tokens, changes[0].output_tokens) == (40, 10)
    assert len(saved) == 2

    deps.usage_snapshot = SimpleNamespace(
        usage_id="usage-1", summary=RunUsageSummary(input_tokens=95, output_tokens=25)
    )
    await capability.save_progress(ctx)  # type: ignore[arg-type]
    assert len(changes) == 2
    assert (changes[1].input_tokens, changes[1].output_tokens) == (95, 25)


async def test_steering_invalidates_waiting_without_clearing_pending_restore_audit():
    from a13n_harness.context import AgentContext
    from pydantic_ai import RunContext
    from pydantic_ai.capabilities import AbstractCapability

    calls = []

    async def worker_work():
        return True

    goal = GoalCapability(
        GoalView(objective="Verify all results", needs_restore_audit=True, restore_source="compaction"),
        should_wait_for_workers=worker_work,
    )

    class Steering(AbstractCapability[AgentContext]):
        async def after_output_process(self, ctx: RunContext[AgentContext], *, output_context, output):
            if len(calls) == 1:
                ctx.enqueue("The worker sent the final result", priority="asap")
            return output

    async def model(messages, info):
        calls.append(_text(messages))
        if len(calls) == 1:
            yield "Waiting for the final report."
        elif len(calls) == 2:
            assert goal.goal.status == "working"
            assert goal.goal.iteration == 0 and goal.goal.needs_restore_audit
            yield "I have the final report.\n[GOAL_COMPLETE]"
        else:
            assert "<goal-post-restore-audit>" in calls[-1]
            yield "I reviewed the report after restore.\n[GOAL_COMPLETE]"

    status_changes = []

    async def record(view):
        status_changes.append(view.status)

    goal._changed = record
    executable = HarnessBuilder().build(
        AgentSpec(), output_type=str, model=FunctionModel(stream_function=model), capabilities=(goal, Steering())
    )
    result = await executable.run("Verify all results", bindings=RunBindings.embedded())
    finished = saved_goal(await goal.finish(result.state, status=result.status, usage=result.usage))
    assert "waiting" in status_changes and "auditing" in status_changes
    assert result.status == "completed" and finished.status == "verified"
    assert finished.iteration == 1 and not finished.needs_restore_audit


@pytest.mark.parametrize(
    "status, expected",
    [("completed", "waiting"), ("failed", "error"), ("cancelled", "cancelled"), ("suspended", "suspended")],
)
async def test_only_a_completed_run_retains_parked_goal(status, expected):
    original = GoalView(objective="Wait for a report", status="waiting", iteration=2, needs_restore_audit=True)
    saved = saved_goal(await GoalCapability(original).finish(HarnessState.new(thread_id="thread_goal"), status=status))
    assert (
        saved.model_dump(exclude={"delivered_objective"})
        == original.model_copy(update={"status": expected}).model_dump()
    )


async def test_native_goal_edit_merges_from_last_delivered_revision_and_rejects_old_completion(tmp_path):
    from a13n_harness_ui.thread_files import ThreadFiles

    first_request, allow_old_marker, updated_request, allow_new_marker = (Event() for _ in range(4))
    original = "Inspect all results.\n" + "Keep the existing criteria.\n" * 100 + "Use first review.\n"
    second = original.replace("Inspect all results.", "Inspect current results.")
    third = second.replace("Use first review.", "Use final review.")
    files = ThreadFiles(tmp_path)
    goal = GoalCapability(GoalView(objective=original, goal_id="goal_test"), files=files, thread_id="thread_goal")
    calls = []

    async def model(messages, info):
        calls.append(_text(messages))
        assert all("Goal mode is active" not in (getattr(message, "instructions", None) or "") for message in messages)
        if len(calls) == 1:
            first_request.set()
            await allow_old_marker.wait()
        else:
            assert '<goal-updated from="1" to="3">' in calls[-1]
            assert "+Inspect current results." in calls[-1] and "+Use final review." in calls[-1]
            assert goal.goal.status != "verified"
            updated_request.set()
            await allow_new_marker.wait()
        yield "Checked.\n[GOAL_COMPLETE]"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=model),
        capabilities=(goal,),
    )

    async def edit():
        await first_request.wait()
        v2 = await goal.edit(second, expected_revision=1, expected_goal_id="goal_test")
        v3 = await goal.edit(third, expected_revision=2, expected_goal_id=v2.goal_id)
        assert v3.revision == 3 and v3.delivered_revision == 0
        assert (files.directory("thread_goal") / v3.goal_file_path).read_text() == third
        allow_old_marker.set()
        await updated_request.wait()
        assert goal.goal.delivered_revision == 1
        allow_new_marker.set()

    from anyio import create_task_group

    with fail_after(5):
        async with create_task_group() as group:
            group.start_soon(edit)
            result = await executable.run(original, bindings=RunBindings.embedded())
    final = saved_goal(result.state)
    assert result.status == "completed" and final.status == "verified"
    assert final.revision == final.delivered_revision == 3
    assert final.iteration == 0


async def test_native_goal_rejects_an_edit_after_the_last_continuation_decision():
    requests = 0
    rejected = []

    class FinalReplyGoal(GoalCapability):
        async def after_output_process(self, ctx, *, output_context, output):
            output = await super().after_output_process(ctx, output_context=output_context, output=output)
            if not ctx.partial_output:
                try:
                    await self.edit("Undeliverable objective", expected_revision=1, expected_goal_id="goal_test")
                except StoreConflictError as error:
                    rejected.append(error.code)
            return output

    async def model(messages, info):
        nonlocal requests
        requests += 1
        yield "Verified the original work.\n[GOAL_COMPLETE]"

    objective = "Check the original work"
    goal = FinalReplyGoal(GoalView(objective=objective, goal_id="goal_test"))
    executable = HarnessBuilder().build(
        AgentSpec(), output_type=str, model=FunctionModel(stream_function=model), capabilities=(goal,)
    )
    result = await executable.run(objective, bindings=RunBindings.embedded())
    final = saved_goal(result.state)
    assert requests == 1 and rejected == ["goal_edit_conflict"]
    assert final is not None and final.status == "verified" and final.objective == objective
    assert final.revision == final.delivered_revision == 1


async def test_late_goal_edit_cannot_change_a_new_revision_one_on_the_same_thread(tmp_path, monkeypatch):
    from a13n_harness_ui.model_runtime import HarnessUiModelResolver
    from a13n_harness_ui.thread_files import ThreadFiles

    first_objective = "Verify the original checkout"
    second_objective = "Verify the new account flow"
    projecting, allow_projection = Event(), Event()
    running, allow_completion = Event(), Event()
    original_project = ThreadFiles.project_goal

    async def hold_second_projection(self, thread_id, goal_id, revision, objective):
        if objective == second_objective:
            projecting.set()
            await allow_projection.wait()
        return await original_project(self, thread_id, goal_id, revision, objective)

    async def model(messages, info):
        if second_objective in _text(messages):
            running.set()
            await allow_completion.wait()
        yield "All checks passed.\n[GOAL_COMPLETE]"

    async def resolve(self, context, model_id):
        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    monkeypatch.setattr(ThreadFiles, "project_goal", hold_second_projection)
    root = _write_configuration(tmp_path)
    with fail_after(15):
        async with asgi_app(tmp_path, configuration_path=root) as (api, app):
            thread = await app.create_thread()
            prefix = f"/api/threads/{thread.thread_id}"
            first = await app.submit_thread(thread_id=thread.thread_id, prompt=first_objective, mode="goal")
            finished = await app.wait_root_operation(first.receipt_id)
            assert finished.goal is not None and finished.goal.status == "verified"
            old_id = finished.goal.goal_id
            assert old_id is not None

            second = await app.submit_thread(thread_id=thread.thread_id, prompt=second_objective, mode="goal")
            op_path = f"/api/operations/{second.receipt_id}"
            try:
                await projecting.wait()
                preparing = (await api.get(op_path)).json()
                assert preparing["status"] == "preparing"
                current = preparing["goal"]
                goal_id = current["goal_id"]
                assert goal_id.startswith("goal_") and goal_id != old_id and current["revision"] == 1
                allow_projection.set()
                await running.wait()
                for stale_identity in ({}, {"expected_goal_id": None}, {"expected_goal_id": old_id}):
                    late = await api.patch(
                        prefix + "/goal",
                        json={"objective": "Late edit for the first Goal", "expected_revision": 1, **stale_identity},
                    )
                    assert late.status_code == 409 and late.json()["error"]["code"] == "goal_edit_conflict", late.text
                active = (await api.get(op_path)).json()["goal"]
                assert (active["goal_id"], active["revision"], active["objective"]) == (goal_id, 1, second_objective)
            finally:
                allow_projection.set()
                allow_completion.set()
            settled = await app.wait_root_operation(second.receipt_id)
            assert settled.goal is not None and settled.goal.goal_id == goal_id


async def test_expired_interaction_resumes_the_goal_revision_committed_under_its_fence(tmp_path, monkeypatch):
    from a13n_harness_ui.thread_files import ThreadFiles
    from anyio import create_task_group, wait_all_tasks_blocked
    from pydantic_ai.messages import ToolCallPart, ToolReturnPart

    from .test_restart_recovery import install_model

    root = _write_configuration(tmp_path)
    root.write_text(root.read_text() + "tools:\n  ask_user_question_mode: sync\n  interaction_timeout_seconds: 120\n")
    requests = []

    async def model(messages, info):
        requests.append(messages)
        if len(requests) == 1:
            question = {
                "header": "Checkout",
                "question": "Which path should be checked?",
                "options": [
                    {"label": "Card", "description": "Card payment"},
                    {"label": "Cash", "description": "Cash payment"},
                ],
            }
            return ModelResponse(parts=[ToolCallPart("ask_user_question", {"questions": [question]}, "question")])
        return ModelResponse(parts=[TextPart("I checked the current requirements.\n[GOAL_COMPLETE]")])

    install_model(monkeypatch, model)
    async with asgi_app(tmp_path, configuration_path=root) as (api, app):
        thread = await app.create_thread()
        prefix = f"/api/threads/{thread.thread_id}"
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Verify checkout", mode="goal")
        assert (await app.wait_root_operation(receipt.receipt_id)).status == "suspended"
        before = (await api.get(prefix)).json()
        coordinator = app._root_runs
        pending = coordinator._interaction_waits[thread.thread_id]
        editing, release, expiring = Event(), Event(), Event()
        project = ThreadFiles.project_goal
        submit = coordinator._submit
        saved = []

        async def hold_edit(self, thread_id, goal_id, revision, objective):
            if revision == 2 and not editing.is_set():
                editing.set()
                await release.wait()
            return await project(self, thread_id, goal_id, revision, objective)

        async def watch_timeout(**kwargs):
            if kwargs.get("timeout") is pending:
                expiring.set()
            return await submit(**kwargs)

        async def edit():
            saved.append(
                await api.patch(
                    prefix + "/goal",
                    json={
                        "objective": "Verify card checkout and retries",
                        "expected_revision": 1,
                        "expected_continuation_id": before["continuation_id"],
                    },
                )
            )

        monkeypatch.setattr(ThreadFiles, "project_goal", hold_edit)
        monkeypatch.setattr(coordinator, "_submit", watch_timeout)
        with fail_after(10):
            async with create_task_group() as group:
                group.start_soon(edit)
                await editing.wait()  # PATCH holds the Thread fence.
                monkeypatch.setattr("a13n_harness_ui.root_run.monotonic", lambda: pending.deadline + 1)
                group.start_soon(coordinator._expire_interaction, thread.thread_id, pending)
                await expiring.wait()
                await wait_all_tasks_blocked()
                release.set()
        assert saved[0].status_code == 200, saved[0].text
        latest = await coordinator.active(thread.thread_id) or await coordinator.latest(thread.thread_id)
        assert latest is not None and latest.receipt.receipt_id != receipt.receipt_id
        result = await app.wait_root_operation(latest.receipt.receipt_id, timeout_seconds=10)
        assert result.status == "completed" and result.goal.status == "verified"
        assert result.goal.revision == result.goal.delivered_revision == 2
        assert any(
            isinstance(part, ToolReturnPart) and part.tool_name == "ask_user_question"
            for message in requests[1]
            for part in message.parts
        )
        assert thread.thread_id not in coordinator._interaction_waits
