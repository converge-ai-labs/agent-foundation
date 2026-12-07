"""App-held execution lifetime, completion input and steering integration."""

from __future__ import annotations

import json
from unittest.mock import AsyncMock

import pytest
from a13n_harness import StoredToolExecution, ToolExecutionRecord
from a13n_harness.tools._output import tool_execution_value
from a13n_harness.toolsets import CodeActPolicyToolset, CodeActToolPolicy
from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.composition import AgentReconstructor
from a13n_harness_ui.errors import ThreadError
from a13n_harness_ui.model_runtime import HarnessUiModelResolver
from a13n_harness_ui.surfaces import RootOperationStatus
from a13n_harness_ui.tool_executions import ToolExecutions
from anyio import Event, create_task_group, fail_after
from pydantic_ai import BinaryContent, FunctionToolset, Tool, ToolReturn
from pydantic_ai.capabilities import Capability
from pydantic_ai.messages import ToolReturnPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

from .test_app import _settings, _write_configuration

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]


async def complete(owner, execution_id, *, detached=True, delivered=False):
    record = ToolExecutionRecord(
        execution_id=execution_id,
        thread_id="thread-a",
        run_id="run-a",
        tool_call_id=execution_id,
        tool_name="lookup",
        status="succeeded",
        result_available=True,
        foreground_released=detached,
        delivery_acknowledged=delivered,
    )
    await owner.runtime.store.save(StoredToolExecution(record, 42))
    owner._completed(record)


def test_tool_output_preview_only_encodes_a_bounded_prefix(monkeypatch):
    from a13n_harness_ui.app import _bounded_json_preview

    value = {"stdout": {"text": ('审\x00"\n' * 80_000)}}
    dumps = json.dumps
    expected = dumps(value, ensure_ascii=False, separators=(",", ":"))[:65_536]
    sizes = []

    def encode(item, **kwargs):
        assert isinstance(item, str)
        sizes.append(len(item))
        return dumps(item, **kwargs)

    monkeypatch.setattr(json, "dumps", encode)
    assert _bounded_json_preview(value, 65_536) == (expected, True)
    assert max(sizes) <= 32_768
    assert sum(sizes) < 100_000


async def test_dirty_empty_codeact_owner_survives_until_exact_state_is_selected():
    from a13n_harness.codeact.config import CodeActConfig
    from a13n_harness.codeact.state import CODEACT_STATE_ID, CodeActStoredValues
    from a13n_harness.state import AgentContextStateSnapshot, CapabilityState, HarnessState

    owner = ToolExecutions()
    thread_id = "thr_state"
    live = owner.state(thread_id)
    original = CodeActStoredValues(values={"key": "value"})
    await live.initialize(thread_id, original)
    config = CodeActConfig()
    await live.store("z", 1, config)
    await live.store("a", 2, config)

    def saved(values):
        return HarnessState.new(
            thread_id=thread_id,
            agent_context_state=AgentContextStateSnapshot(
                entries={CODEACT_STATE_ID: CapabilityState(version="1", data=values.model_dump(mode="json"))},
            ),
        )

    non_alpha = await live.snapshot()
    await owner.mark_state_persisted(thread_id, saved(non_alpha))
    for key in ("key", "z", "a"):
        assert await live.forget(key)
    # A stale selected cut cannot prove the current empty revision was saved.
    await owner.mark_state_persisted(thread_id, saved(non_alpha))
    owner.run_settled(thread_id)
    await owner.state(thread_id).initialize(thread_id, original)
    assert owner.state(thread_id) is live
    assert await owner.state(thread_id).keys() == []

    await owner.mark_state_persisted(thread_id, saved(await live.snapshot()))
    owner.run_settled(thread_id)
    assert owner.state(thread_id) is not live

    # Non-alphabetical keys also evict cleanly once their exact snapshot is selected.
    reopened = owner.state(thread_id)
    await reopened.store("z", 1, config)
    await reopened.store("a", 2, config)
    await owner.mark_state_persisted(thread_id, saved(await reopened.snapshot()))
    owner.run_settled(thread_id)
    assert owner.state(thread_id) is not reopened


async def test_completion_hints_coalesce_and_skip_fast_or_delivered_calls():
    owner = ToolExecutions()
    hints = []
    delivered = Event()

    async def deliver(thread_id, prompt, execution_ids):
        hints.append((thread_id, prompt))
        delivered.set()
        return True

    owner.deliver = deliver
    async with create_task_group() as group:
        owner.start(group)
        await complete(owner, "fast", detached=False)
        await complete(owner, "consumed", delivered=True)
        await complete(owner, "first")
        await complete(owner, "second")
        await delivered.wait()
        assert len(hints) == 1
        assert all(
            f"Tool notification · lookup · execution_id={key} · finished" in hints[0][1] for key in ("first", "second")
        )
        assert "fast" not in hints[0][1] and "consumed" not in hints[0][1]
        await owner.close(timeout_seconds=0)


async def test_completion_blocked_by_preparation_retries_after_settlement_without_polling():
    owner = ToolExecutions()
    attempts = []
    attempted, delivered = Event(), Event()
    ready = False

    async def deliver(thread_id, prompt, execution_ids):
        attempts.append(prompt)
        attempted.set()
        if ready:
            delivered.set()
        return ready

    owner.deliver = deliver
    async with create_task_group() as group:
        owner.start(group)
        await complete(owner, "first")
        await attempted.wait()
        # An explicit lifecycle transition retries retained input, not a timer.
        ready = True
        owner.retry("thread-a")
        await delivered.wait()
        assert len(attempts) == 2
        await owner.close(timeout_seconds=0)


async def test_rejected_completion_remains_available_for_new_execution():
    owner = ToolExecutions()
    attempted, delivered = Event(), Event()
    eligible = False
    hints = []

    async def deliver(thread_id, prompt, execution_ids):
        attempted.set()
        if not eligible:
            return False
        hints.append(prompt)
        delivered.set()
        return True

    owner.deliver = deliver
    async with create_task_group() as group:
        owner.start(group)
        await complete(owner, "before-stop")
        await attempted.wait()
        eligible = True
        owner.retry("thread-a")
        await delivered.wait()
        assert len(hints) == 1 and "before-stop" in hints[0]
        assert (await owner.runtime.result("thread-a", "before-stop")).result is not None
        await owner.close(timeout_seconds=0)


async def test_shutdown_joins_retained_cleanup_after_bounded_cancellation():
    owner = ToolExecutions()
    entered, cleaning, finish, closed = Event(), Event(), Event(), Event()

    async def operation():
        entered.set()
        await Event().wait()

    async def release():
        cleaning.set()
        await finish.wait()

    owner.runtime.admit(
        operation, thread_id="thread-a", run_id="run-a", tool_call_id="call", tool_name="slow", release=release
    )
    await entered.wait()

    async def close():
        await owner.close(timeout_seconds=0)
        closed.set()

    async with create_task_group() as group:
        group.start_soon(close)
        await cleaning.wait()
        assert not closed.is_set()
        finish.set()
        await closed.wait()


@pytest.mark.parametrize("failure", ["rejected", "exception"])
async def test_completion_racing_failed_delivery_is_retried_without_loss(failure):
    owner = ToolExecutions()
    entered, release, delivered = Event(), Event(), Event()
    attempts = []

    async def deliver(thread_id, prompt, execution_ids):
        attempts.append(prompt)
        if len(attempts) == 1:
            entered.set()
            await release.wait()
            if failure == "exception":
                raise RuntimeError("preparation failed")
            return False
        delivered.set()
        return True

    owner.deliver = deliver
    async with create_task_group() as group:
        owner.start(group)
        await complete(owner, "first")
        with fail_after(10):
            await entered.wait()
            await complete(owner, "second")
            release.set()
            await delivered.wait()
        assert len(attempts) == 2
        assert "first" in attempts[1] and "second" in attempts[1]
        for execution_id in ("first", "second"):
            assert not (await owner.runtime.info("thread-a", execution_id)).delivery_acknowledged
        await owner.close(timeout_seconds=0)


@pytest.mark.parametrize(
    ("status", "notice_status"),
    [("succeeded", "finished"), ("failed", "failed"), ("cancelled", "cancelled"), ("lost", "lost")],
)
async def test_terminal_notifications_are_status_only_and_refresh_after_rejected_delivery(status, notice_status):
    owner = ToolExecutions()
    changed, delivered = Event(), Event()
    hints = []

    async def refresh(thread_id):
        assert thread_id == "thread-a"
        changed.set()

    async def deliver(thread_id, prompt, execution_ids):
        hints.append(prompt)
        delivered.set()
        return True

    owner.changed, owner.deliver = refresh, deliver
    record = ToolExecutionRecord(
        execution_id="exec-terminal",
        thread_id="thread-a",
        run_id="run-a",
        tool_call_id="call-a",
        tool_name="lookup",
        status=status,
        result_available=status == "succeeded",
        foreground_released=True,
        error="PRIVATE FAILURE DETAIL" if status != "succeeded" else None,
    )
    await owner.runtime.store.save(StoredToolExecution(record, "PRIVATE RESULT BODY"))
    async with create_task_group() as group:
        owner.start(group)
        owner._completed(record)
        with fail_after(10):
            await delivered.wait()
        assert (
            len(hints) == 1 and f"Tool notification · lookup · execution_id=exec-terminal · {notice_status}" in hints[0]
        )
        assert "PRIVATE" not in hints[0]
        assert not (await owner.runtime.info("thread-a", record.execution_id)).delivery_acknowledged
        owner.deliver = None
        changed = Event()
        owner._completed(record)
        with fail_after(10):
            await changed.wait()
        assert len(hints) == 1
        await owner.close(timeout_seconds=0)


def install_slow_tool(monkeypatch, slow):
    original = AgentReconstructor.reconstruct

    def reconstruct(self, composition, **kwargs):
        capabilities = kwargs.pop("root_capabilities", ())
        return original(
            self,
            composition,
            root_capabilities=(
                *capabilities,
                Capability(
                    toolsets=[
                        CodeActPolicyToolset(
                            wrapped=FunctionToolset([Tool(slow, metadata={"a13n.tool-execution": "owned"})]),
                            policy=CodeActToolPolicy(tools={"slow": True}),
                        )
                    ]
                ),
            ),
            **kwargs,
        )

    monkeypatch.setattr(AgentReconstructor, "reconstruct", reconstruct)


@pytest.mark.parametrize("complete_while_active", [False, True])
async def test_app_detached_codeact_completion_resumes_once_and_keeps_late_state(
    tmp_path, monkeypatch, complete_while_active
):
    path = _write_configuration(tmp_path)
    path.write_text(path.read_text() + "tools:\n  execution: {mode: auto, foreground_wait_seconds: 0}\n")
    entered, finish, resumed = Event(), Event(), Event()
    waiting, delivered, continue_model = Event(), Event(), Event()
    calls = 0
    stage = 0
    execution_id = None
    from a13n_harness_ui.external_context import ExternalContext

    observed_contexts = []

    async def slow() -> int:
        nonlocal calls
        calls += 1
        entered.set()
        await finish.wait()
        return 42

    install_slow_tool(monkeypatch, slow)

    async def model(messages, info):
        nonlocal stage, execution_id
        current = stage
        stage += 1
        if current == 0:
            yield {
                0: DeltaToolCall(
                    name="run_code",
                    json_args=json.dumps({"code": 'await slow(); await store(key="late", value=42); 42'}),
                    tool_call_id="runner",
                )
            }
        elif current == 1:
            result = next(
                part
                for message in messages
                for part in message.parts
                if isinstance(part, ToolReturnPart) and part.tool_call_id == "runner"
            )
            execution_id = result.content["execution_id"]
            waiting.set()
            if complete_while_active:
                await continue_model.wait()
            yield "Waiting for the retained operation."
        elif current == 2:
            yield {
                0: DeltaToolCall(
                    name="tool_execution_result",
                    json_args='{"execution_id":"' + execution_id + '"}',
                    tool_call_id="result",
                )
            }
        else:
            resumed.set()
            yield "Result received."

    async def resolve(self, context, model_id):
        observed_contexts.append(
            (context.deps.run_id, dict(context.deps.metadata), dict(context.deps.request_context.headers))
        )
        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    async with open_harness_ui_app(_settings(tmp_path / "state"), configuration_path=path) as app:
        thread = await app.create_thread()
        await app.set_thread_external_context(
            thread_id=thread.thread_id, context=ExternalContext(metadata={"tenant": "one"}, headers={"X-Tenant": "one"})
        )
        original_deliver = app._tool_executions.deliver

        async def observe_delivery(thread_id, prompt, execution_ids):
            accepted = await original_deliver(thread_id, prompt, execution_ids)
            if accepted:
                delivered.set()
            return accepted

        app._tool_executions.deliver = observe_delivery
        first = await app.submit_thread(thread_id=thread.thread_id, prompt="start")
        with fail_after(10):
            await waiting.wait()
            await entered.wait()
            if not complete_while_active:
                outcome = await app.wait_root_operation(first.receipt_id)
                assert outcome.status is RootOperationStatus.completed, outcome
        assert execution_id is not None
        record = await app._tool_executions.runtime.info(thread.thread_id, execution_id)
        assert record.status == "running" and record.foreground_released
        await app.set_thread_external_context(
            thread_id=thread.thread_id, context=ExternalContext(metadata={"tenant": "two"}, headers={"X-Tenant": "two"})
        )
        finish.set()
        with fail_after(10):
            await delivered.wait()
            if complete_while_active:
                active = await app.active_root_operation(thread.thread_id)
                assert active is not None and active.receipt.receipt_id == first.receipt_id
                continue_model.set()
            await resumed.wait()
            while (active := await app.active_root_operation(thread.thread_id)) is not None:
                await app.wait_root_operation(active.receipt.receipt_id)
        result = await app._tool_executions.runtime.result(thread.thread_id, execution_id)
        assert result.record.delivery_acknowledged
        assert calls == 1 and stage == 4
        contexts_by_run = {run_id: (metadata, headers) for run_id, metadata, headers in observed_contexts}
        assert list(contexts_by_run.values()) == (
            [({"tenant": "one"}, {"x-tenant": "one"})]
            if complete_while_active
            else [({"tenant": "one"}, {"x-tenant": "one"}), ({"tenant": "two"}, {"x-tenant": "two"})]
        )
        transcript = await app.get_thread_transcript(thread_id=thread.thread_id)
        hints = [
            part
            for entry in transcript.entries
            for part in entry.parts
            if part.metadata.source_id == "tool_execution.completion"
        ]
        assert len(hints) == 1 and hints[0].metadata.display
        selected = await app._store.threads.get(thread.thread_id)
        assert selected is not None and selected.continuation is not None
        saved = await app._store.read_continuation(thread.thread_id, selected.continuation)
        codeact = saved.harness_state.agent_context_state.get("a13n.codeact")
        assert codeact is not None and codeact.data == {"values": {"late": 42}}
        other = await app.create_thread()
        assert await app.tool_executions(other.thread_id) == ()
        with pytest.raises(Exception, match="unavailable"):
            await app.cancel_tool_execution(other.thread_id, execution_id)
        assert app._tool_executions.state(other.thread_id) is not app._tool_executions.state(thread.thread_id)


async def test_clear_context_replaces_codeact_owner_and_isolates_late_writes(tmp_path, monkeypatch):
    path = _write_configuration(tmp_path)
    path.write_text(path.read_text() + "tools:\n  execution: {mode: auto, foreground_wait_seconds: 0}\n")
    entered, finish = Event(), Event()
    stage = 0

    async def slow() -> int:
        entered.set()
        await finish.wait()
        return 42

    install_slow_tool(monkeypatch, slow)

    async def model(messages, info):
        nonlocal stage
        current = stage
        stage += 1
        if current == 0:
            yield {
                0: DeltaToolCall(
                    name="run_code",
                    json_args=json.dumps(
                        {"code": 'await store(key="old", value=1); await slow(); await store(key="late", value=42)'}
                    ),
                    tool_call_id="runner",
                )
            }
        else:
            yield "Waiting"

    async def resolve(self, context, model_id):
        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    async with open_harness_ui_app(_settings(tmp_path / "state"), configuration_path=path) as app:
        thread = await app.create_thread()
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Start")
        with fail_after(10):
            await entered.wait()
            outcome = await app.wait_root_operation(receipt.receipt_id)
        assert outcome.status is RootOperationStatus.completed
        owner = app._tool_executions.state(thread.thread_id)
        assert (await owner.snapshot()).values == {"old": 1}
        selected = await app.get_thread(thread.thread_id)
        with pytest.raises(ThreadError, match="context changed"):
            await app.clear_thread_context(thread_id=thread.thread_id, expected_continuation_id="stale")
        assert app._tool_executions.state(thread.thread_id) is owner
        await app.clear_thread_context(thread_id=thread.thread_id, expected_continuation_id=selected.continuation_id)
        fresh = app._tool_executions.state(thread.thread_id)
        assert fresh is not owner
        app._tool_executions.deliver = None
        finish.set()
        records = await app.tool_executions(thread.thread_id)
        result = await app._tool_executions.runtime.wait(thread.thread_id, records[0].execution_id, timeout_seconds=10)
        assert result.record.result_available
        assert (await owner.snapshot()).values == {"old": 1, "late": 42}
        next_receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="New context")
        assert (await app.wait_root_operation(next_receipt.receipt_id)).status is RootOperationStatus.completed
        assert (await fresh.snapshot()).values == {}


@pytest.mark.parametrize("change", [None, "source", "stop_checkpoint"])
async def test_child_completion_keeps_lane_and_admitted_authority(tmp_path, monkeypatch, change):
    from a13n_harness_ui.subagent_operator import HarnessUiSubagentOperator
    from a13n_harness_ui.surfaces import NewThreadDefaults

    from .test_builtin_subagents import _source

    # Isolate retained-tool continuation authority from unrelated parent result delivery.
    monkeypatch.setattr(HarnessUiSubagentOperator, "_deliver_parent", AsyncMock())
    path = _source(tmp_path, ("explorer",))
    path.write_text(path.read_text() + "tools:\n  execution: {mode: auto, foreground_wait_seconds: 0}\n")
    finish, resumed, delivered = Event(), Event(), Event()
    stages = {"parent": 0, "child": 0}
    resume_results = []
    continuation_authority = []
    execution_id = None
    from a13n_harness_ui.external_context import ExternalContext

    observed_contexts = []

    async def slow() -> int:
        await finish.wait()
        return 42

    install_slow_tool(monkeypatch, slow)

    async def model(messages, info):
        nonlocal execution_id
        lane = "parent" if "delegate" in {tool.name for tool in info.function_tools} else "child"
        stage = stages[lane]
        stages[lane] += 1
        if lane == "parent":
            if stage == 0:
                yield {
                    0: DeltaToolCall(
                        name="delegate",
                        json_args='{"subagent_name":"explorer","prompt":"Work"}',
                        tool_call_id="delegate",
                    )
                }
            elif stage in {1, 4}:
                if stage == 4:
                    returned = next(
                        part
                        for message in messages
                        for part in message.parts
                        if isinstance(part, ToolReturnPart) and part.tool_call_id == "resume"
                    )
                    resume_results.append(returned.content)
                yield {
                    0: DeltaToolCall(
                        name="wait_subagent", json_args='{"timeout_seconds":10}', tool_call_id=f"wait-{stage}"
                    )
                }
            elif stage == 3:
                yield {
                    0: DeltaToolCall(
                        name="resume_subagent",
                        json_args=json.dumps({"execution_id": first.execution_id, "prompt": "Continue"}),
                        tool_call_id="resume",
                    )
                }
            else:
                yield "Parent finished."
        elif stage == 0:
            yield {0: DeltaToolCall(name="run_code", json_args='{"code":"await slow()"}', tool_call_id="runner")}
        elif stage == 1:
            result = next(
                part
                for message in messages
                for part in message.parts
                if isinstance(part, ToolReturnPart) and part.tool_call_id == "runner"
            )
            execution_id = result.content["execution_id"]
            if change == "stop":
                resumed.set()
                await Event().wait()
            yield "Child waiting."
        elif stage == 2:
            continuation = app._subagent_operator._completion_continuations[child_id]
            continuation_authority.append((continuation.identity, continuation.usage_limits))
            yield {
                0: DeltaToolCall(
                    name="tool_execution_result",
                    json_args=json.dumps({"execution_id": execution_id}),
                    tool_call_id="result",
                )
            }
        else:
            resumed.set()
            yield "Child received result."

    async def resolve(self, context, model_id):
        observed_contexts.append(
            (context.deps.thread_id, dict(context.deps.metadata), dict(context.deps.request_context.headers))
        )
        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    async with open_harness_ui_app(_settings(tmp_path / "state"), configuration_path=path) as app:
        thread = await app.create_thread(defaults=NewThreadDefaults(agent_id="agent-main"))
        await app.set_thread_external_context(
            thread_id=thread.thread_id, context=ExternalContext(metadata={"tenant": "one"}, headers={"X-Tenant": "one"})
        )
        if change == "stop_deferred":
            from a13n_harness import DeferredToolCall, DeferredToolRequests, HarnessRunResult
            from a13n_harness.state import encode_messages
            from pydantic_ai.messages import ModelResponse, ToolCallPart

            consume = app._subagent_operator._consume_run
            injected = False

            async def suspend_once(prepared, active):
                nonlocal injected
                result, display, events = await consume(prepared, active)
                if injected:
                    return result, display, events
                injected = True
                call = ToolCallPart("lookup", {}, "call_external")
                state = result.state
                state = state.model_copy(
                    update={
                        "message_history_json": encode_messages([*state.message_history, ModelResponse(parts=[call])])
                    }
                )
                return (
                    HarnessRunResult(
                        thread_id=result.thread_id,
                        run_id=result.run_id,
                        status="suspended",
                        output=None,
                        state=state,
                        usage=result.usage,
                        suspend_reason="deferred",
                        deferred=DeferredToolRequests(calls=[DeferredToolCall(call, call, "tool/test/lookup")]),
                    ),
                    display,
                    events,
                )

            monkeypatch.setattr(app._subagent_operator, "_consume_run", suspend_once)
        if change in {"stop_checkpoint", "stop_deferred"}:
            publish = app._subagent_operator._publish_checkpoint_object

            async def stop_before_checkpoint(**kwargs):
                prepared = kwargs["prepared"]
                # Request-boundary progress saves now precede owned tool admission.
                # Inject Stop at the terminal/deferred boundary this test targets.
                if (change == "stop_checkpoint" and kwargs["terminal"]) or (
                    change == "stop_deferred" and kwargs["deferred_requests"] is not None
                ):
                    stopped = await app.cancel_child_execution(
                        parent_thread_id=thread.thread_id, execution_id=prepared.head.execution_id
                    )
                    assert stopped.accepted
                return await publish(**kwargs)

            monkeypatch.setattr(app._subagent_operator, "_publish_checkpoint_object", stop_before_checkpoint)
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Delegate")
        if change == "stop":
            with fail_after(10):
                await resumed.wait()
            page = await app.query_child_executions(parent_thread_id=thread.thread_id)
            assert (
                await app.cancel_child_execution(
                    parent_thread_id=thread.thread_id, execution_id=page.executions[0].execution_id
                )
            ).accepted
        with fail_after(10):
            assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
        page = await app.query_child_executions(parent_thread_id=thread.thread_id)
        first = page.executions[0]
        child_id = first.child_thread_id
        assert len(page.executions) == 1
        # The parent's fan-in wait can return on a progress checkpoint. Settle
        # this child before testing delivery to its retained continuation.
        with fail_after(10):
            settled = await app._subagent_operator.wait_executions(
                parent_thread_id=thread.thread_id, execution_id=first.execution_id, timeout_seconds=10
            )
        expected_status = "cancelled" if change in {"stop", "stop_checkpoint", "stop_deferred"} else "succeeded"
        assert settled.executions[0].status == expected_status
        assert execution_id is not None
        assert await app.tool_executions(thread.thread_id) == ()
        assert len(await app.tool_executions(child_id)) == 1
        retained = app._subagent_operator._completion_continuations[child_id]
        assert any(item == (child_id, {"tenant": "one"}, {"x-tenant": "one"}) for item in observed_contexts)
        await app.set_thread_external_context(
            thread_id=child_id, context=ExternalContext(metadata={"tenant": "two"}, headers={"X-Tenant": "two"})
        )
        if change == "source":
            agent = tmp_path / "agents/main.yaml"
            agent.write_text(agent.read_text() + "instructions: Changed authority.\n")
            await app.reload_configuration()
        elif change in {"parent", "child"}:
            selected_id = thread.thread_id if change == "parent" else child_id
            stored = await app._store.threads.get(selected_id)
            await app._store.threads.update_configuration(
                thread_id=selected_id,
                expected_version=stored.configuration.version,
                replacement=stored.configuration.model_copy(update={"version": stored.configuration.version + 1}),
            )
        original = app._tool_executions.deliver
        accepted = []

        async def observe(thread_id, prompt, execution_ids):
            # IDs have left _pending, but delivery still owns the authority.
            app._subagent_operator._release_completion_continuation(thread_id)
            assert app._subagent_operator._completion_continuations[thread_id] is retained
            result = await original(thread_id, prompt, execution_ids)
            accepted.append(result)
            delivered.set()
            return result

        app._tool_executions.deliver = observe
        finish.set()
        with fail_after(10):
            result = await app._tool_executions.runtime.wait(child_id, execution_id, timeout_seconds=10)
            assert result.record.result_available
            await delivered.wait()
            if change is None:
                await resumed.wait()
                continuation = await app._store.child_executions.latest_for_child(child_id)
                assert continuation is not None and continuation.execution_id != first.execution_id
                settled = await app._subagent_operator.wait_executions(
                    parent_thread_id=thread.thread_id, execution_id=continuation.execution_id, timeout_seconds=10
                )
                assert settled.executions[0].status == "succeeded"
        page = await app.query_child_executions(parent_thread_id=thread.thread_id)
        if change is None:
            assert accepted == [True]
            assert len(page.executions) == 2
            assert {item.child_thread_id for item in page.executions} == {child_id}
            assert continuation_authority == [(retained.identity, retained.usage_limits)]
            assert observed_contexts[-1] == (child_id, {"tenant": "two"}, {"x-tenant": "two"})
            assert child_id not in app._subagent_operator._completion_continuations
            assert (await app._tool_executions.runtime.info(child_id, execution_id)).delivery_acknowledged
        else:
            assert accepted == [False]
            assert len(page.executions) == 1
            if change not in {"stop", "stop_checkpoint", "stop_deferred"}:
                assert app._subagent_operator._completion_continuations[child_id] is retained
        assert stages["parent"] == 3
        if change in {"stop_checkpoint", "stop_deferred"}:
            assert stages["child"] == 2
            assert (await app._store.child_executions.latest_for_child(child_id)).status == "cancelled"
            assert not (
                await app.cancel_child_execution(parent_thread_id=thread.thread_id, execution_id=first.execution_id)
            ).accepted
        if change == "stop":
            assert (await app._store.child_executions.latest_for_child(child_id)).status == "cancelled"
            next_receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Resume the child")
            with fail_after(10):
                assert (await app.wait_root_operation(next_receipt.receipt_id)).status is RootOperationStatus.completed
            page = await app.query_child_executions(parent_thread_id=thread.thread_id)
            assert resume_results == ["The retained subagent execution is not resumable."]
            assert len(page.executions) == 1
            assert (await app._store.child_executions.latest_for_child(child_id)).status == "cancelled"


@pytest.mark.parametrize("change", [None, "archived"])
async def test_child_completion_restores_frozen_authority_after_app_restart(tmp_path, monkeypatch, change):
    from dataclasses import replace

    from a13n_harness_ui.composition import resolver
    from a13n_harness_ui.environment_runtime import EnvironmentRunService
    from a13n_harness_ui.storage import StoredChildCheckpoint
    from a13n_harness_ui.subagent_operator import HarnessUiSubagentOperator
    from a13n_harness_ui.surfaces import NewThreadDefaults

    from .test_builtin_subagents import _source

    # Isolate retained-tool continuation authority from unrelated parent result delivery.
    monkeypatch.setattr(HarnessUiSubagentOperator, "_deliver_parent", AsyncMock())
    path = _source(tmp_path, ("explorer",))
    path.write_text(path.read_text() + "tools:\n  execution: {mode: auto, foreground_wait_seconds: 0}\n")
    finish, offered, resumed = Event(), Event(), Event()
    stages = {"parent": 0, "child": 0}
    from a13n_harness_ui.external_context import ExternalContext

    observed_contexts = []

    async def slow() -> int:
        await finish.wait()
        return 42

    install_slow_tool(monkeypatch, slow)

    async def model(messages, info):
        lane = "parent" if "delegate" in {tool.name for tool in info.function_tools} else "child"
        stage = stages[lane]
        stages[lane] += 1
        if lane == "parent" and stage == 0:
            yield {
                0: DeltaToolCall(
                    name="delegate", json_args='{"subagent_name":"explorer","prompt":"Work"}', tool_call_id="delegate"
                )
            }
        elif lane == "parent" and stage == 1:
            yield {0: DeltaToolCall(name="wait_subagent", json_args='{"timeout_seconds":10}', tool_call_id="wait")}
        elif lane == "child" and stage == 0:
            yield {0: DeltaToolCall(name="run_code", json_args='{"code":"await slow()"}', tool_call_id="runner")}
        else:
            if lane == "child" and stage == 2:
                resumed.set()
            yield "Finished."

    async def resolve(self, context, model_id):
        observed_contexts.append(
            (context.deps.thread_id, dict(context.deps.metadata), dict(context.deps.request_context.headers))
        )
        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    settings = _settings(tmp_path / "state")
    async with open_harness_ui_app(settings, configuration_path=path) as app:

        async def defer_delivery(*args):
            offered.set()
            return False

        app._tool_executions.deliver = defer_delivery
        parent = await app.create_thread(defaults=NewThreadDefaults(agent_id="agent-main"))
        await app.set_thread_external_context(
            thread_id=parent.thread_id, context=ExternalContext(metadata={"tenant": "one"}, headers={"X-Tenant": "one"})
        )
        receipt = await app.submit_thread(thread_id=parent.thread_id, prompt="Delegate")
        with fail_after(10):
            assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
        page = await app.query_child_executions(parent_thread_id=parent.thread_id)
        first = page.executions[0]
        child_id = first.child_thread_id
        head = await app._store.child_executions.get(first.execution_id)
        checkpoint = await app._store.objects.read_model(head.selected_checkpoint, StoredChildCheckpoint)
        assert checkpoint.authority is not None
        assert observed_contexts[-1] == (child_id, {"tenant": "one"}, {"x-tenant": "one"})
        await app.set_thread_external_context(
            thread_id=child_id, context=ExternalContext(metadata={"tenant": "two"}, headers={"X-Tenant": "two"})
        )
        if change == "cache_replaced":
            operator = app._subagent_operator
            admitted = operator._completion_continuations.pop(child_id)
            newer = replace(admitted, scope=replace(admitted.scope, run_id="run-new-parent"))
            original_root_thread_id = operator._root_thread_id

            async def install_newer(thread):
                operator._completion_continuations[child_id] = newer
                return await original_root_thread_id(thread)

            with monkeypatch.context() as patch:
                patch.setattr(operator, "_root_thread_id", install_newer)
                assert await operator._restore_completion_continuation(child_id) is newer
            assert operator._completion_continuations[child_id] is newer
        finish.set()
        with fail_after(10):
            await offered.wait()
        if change == "archived":
            await archive_child(app._store, child_id)
        elif change in {"parent", "child"}:
            selected_id = parent.thread_id if change == "parent" else child_id
            stored = await app._store.threads.get(selected_id)
            await app._store.threads.update_configuration(
                thread_id=selected_id,
                expected_version=stored.configuration.version,
                replacement=stored.configuration.model_copy(update={"version": stored.configuration.version + 1}),
            )

    if change == "source":
        agent = tmp_path / "agents/main.yaml"
        agent.write_text(agent.read_text() + "instructions: Changed authority.\n")
    monkeypatch.setattr(resolver, "PACKAGE_SYSTEM_PROMPT", "Updated between child segments")
    original_prepare = EnvironmentRunService.prepare
    prepare_stopped = Event()

    async def prepare(self, composition):
        result = await original_prepare(self, composition)
        if (
            change in {"archive_during_prepare", "parent_during_prepare", "child_during_prepare"}
            and composition.thread_id == child_id
        ):
            # A different App can change admission authority while this App prepares.
            if change == "archive_during_prepare":
                await archive_child(self._store, child_id)
            else:
                selected_id = parent.thread_id if change == "parent_during_prepare" else child_id
                stored = await self._store.threads.get(selected_id)
                await self._store.threads.update_configuration(
                    thread_id=selected_id,
                    expected_version=stored.configuration.version,
                    replacement=stored.configuration.model_copy(update={"version": stored.configuration.version + 1}),
                )
            prepare_stopped.set()
        return result

    monkeypatch.setattr(EnvironmentRunService, "prepare", prepare)
    original_publish = HarnessUiSubagentOperator._publish_checkpoint_object

    async def publish(self, **kwargs):
        if change == "cache_replaced":
            admitted = self._completion_continuations[child_id]
            self._completion_continuations[child_id] = replace(
                admitted, scope=replace(admitted.scope, run_id="run-unrelated-parent")
            )
        return await original_publish(self, **kwargs)

    monkeypatch.setattr(HarnessUiSubagentOperator, "_publish_checkpoint_object", publish)
    async with open_harness_ui_app(settings, configuration_path=path) as successor:
        if change in {None, "cache_replaced"}:
            with fail_after(10):
                await resumed.wait()
                await successor.wait_child_executions(parent_thread_id=parent.thread_id, timeout_seconds=10)
            latest = await successor._store.child_executions.latest_for_child(child_id)
            restored = await successor._store.objects.read_model(latest.selected_checkpoint, StoredChildCheckpoint)
            assert latest.execution_id != first.execution_id
            assert latest.run_composition == head.run_composition
            assert restored.authority == checkpoint.authority
            assert observed_contexts[-1] == (child_id, {"tenant": "two"}, {"x-tenant": "two"})
            assert not await successor._store.tool_executions.pending(child_id)
        else:
            if change in {"archive_during_prepare", "parent_during_prepare", "child_during_prepare"}:
                with fail_after(10):
                    await prepare_stopped.wait()
            # Exercise the public delivery boundary after startup restoration.
            assert not await successor._deliver_tool_completion(child_id, "Completed", ())
            assert not resumed.is_set()
        page = await successor.query_child_executions(parent_thread_id=parent.thread_id)
        assert len(page.executions) == (2 if change in {None, "cache_replaced"} else 1)
        assert {item.child_thread_id for item in page.executions} == {child_id}
        assert stages["parent"] == 3


async def test_http_execution_status_is_non_consuming_and_cancel_is_thread_scoped(tmp_path, monkeypatch):
    from contextlib import asynccontextmanager

    import httpx
    from a13n_harness_ui.surfaces import ChildControlResult, RootControlResult
    from a13n_harness_ui.webui import create_webui

    path = _write_configuration(tmp_path)
    app = None

    @asynccontextmanager
    async def factory():
        nonlocal app
        async with open_harness_ui_app(_settings(tmp_path / "state"), configuration_path=path) as opened:
            app = opened
            yield opened

    server = create_webui(factory, api_key="test-only-key")
    async with server.router.lifespan_context(server):
        assert app is not None
        first, other = await app.create_thread(), await app.create_thread()
        owner = app._tool_executions
        entered = Event()

        async def slow():
            entered.set()
            await Event().wait()

        running = owner.runtime.admit(
            slow, thread_id=first.thread_id, run_id="run-a", tool_call_id="call-a", tool_name="slow"
        )
        await entered.wait()
        completed = ToolExecutionRecord(
            execution_id="tool-exec-ready",
            thread_id=first.thread_id,
            run_id="run-a",
            tool_call_id="call-b",
            tool_name="read",
            status="succeeded",
            result_available=True,
            foreground_released=True,
        )
        await owner.runtime.store.save(StoredToolExecution(completed, {"private": "retained-result"}))
        calls = []

        async def steer_root(**kwargs):
            calls.append(kwargs)
            return RootControlResult(receipt_id=kwargs["receipt_id"], accepted=True)

        async def steer_child(**kwargs):
            calls.append(kwargs)
            return ChildControlResult(execution_id=kwargs["execution_id"], accepted=True)

        monkeypatch.setattr(app, "steer_root_operation", steer_root)
        monkeypatch.setattr(app, "steer_child_execution", steer_child)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server), base_url="http://localhost") as client:
            endpoint = f"/api/threads/{first.thread_id}/tool-executions"
            assert (await client.get(endpoint)).status_code == 401
            client.headers["Authorization"] = "Bearer test-only-key"
            response = await client.get(endpoint)
            assert response.status_code == 200
            assert len(response.json()) == 2 and "retained-result" not in response.text
            assert not (await owner.runtime.info(first.thread_id, completed.execution_id)).delivery_acknowledged
            assert len((await client.get(endpoint, params={"offset": 1, "limit": 1})).json()) == 1
            assert (await client.get(f"/api/threads/{other.thread_id}/tool-executions")).json() == []
            denied = await client.post(f"/api/threads/{other.thread_id}/tool-executions/{running.execution_id}/cancel")
            assert denied.status_code >= 400 and denied.json()["error"]["code"] == "tool_execution_unavailable"
            assert (await owner.runtime.info(first.thread_id, running.execution_id)).status == "running"
            assert (await client.post(f"{endpoint}/{running.execution_id}/cancel")).status_code == 200
            assert (
                await owner.runtime.wait(first.thread_id, running.execution_id, timeout_seconds=10)
            ).record.status == "cancelled"
            for route in ("/api/operations/receipt-a/steer", f"/api/threads/{first.thread_id}/children/child-a/steer"):
                body = {"parts": ["Focus"]} if "/operations/" in route else {"prompt": "Focus"}
                assert (await client.post(route, json=body)).status_code == 200
            assert len(calls) == 2 and all("immediate" not in call for call in calls)


async def test_tool_wait_policy_is_captured_and_old_compositions_default_inline(tmp_path):
    from a13n_harness import ToolExecutionConfig
    from a13n_harness.capabilities import ToolExecutionCapability
    from a13n_harness_ui.composition.models import ResolvedRunComposition
    from a13n_harness_ui.configuration import load_harness_ui_configuration

    from .test_builtin_subagents import _resolve, _source
    from .test_composition import _UnusedOperator

    path = _source(tmp_path, ())
    path.write_text(path.read_text() + "tools:\n  execution: {mode: auto, foreground_wait_seconds: 0.25}\n")
    captured = _resolve(await load_harness_ui_configuration(path))
    expected = ToolExecutionConfig(mode="auto", foreground_wait_seconds=0.25)
    assert captured.tool_execution == expected
    restored = ResolvedRunComposition.model_validate_json(captured.model_dump_json())
    assert restored == captured
    path.write_text('schema_version: "1"\n')
    defaults = _resolve(await load_harness_ui_configuration(path)).tool_execution
    assert defaults.mode == "inline" and defaults.foreground_wait_seconds == 5.0
    rebuilt = AgentReconstructor().reconstruct(restored, subagent_operator=_UnusedOperator())
    capability = next(
        item for item in rebuilt.executable.definition.capabilities if isinstance(item, ToolExecutionCapability)
    )
    assert capability.config == expected
    legacy = captured.model_dump(mode="json")
    legacy.pop("tool_execution")
    assert ResolvedRunComposition.model_validate(legacy).tool_execution == ToolExecutionConfig()


async def test_global_steering_mode_defaults_immediate_for_root_and_child_but_not_completion(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from a13n_harness_ui.surfaces import ChildControlResult, RootControlResult

    path = _write_configuration(tmp_path)
    async with open_harness_ui_app(_settings(tmp_path / "state"), configuration_path=path) as app:
        thread = await app.create_thread()
        receipt = SimpleNamespace(receipt_id="receipt-test", thread_id=thread.thread_id)
        operation = SimpleNamespace(receipt=receipt)
        root = AsyncMock(return_value=RootControlResult(receipt_id=receipt.receipt_id, accepted=False))
        child = AsyncMock(return_value=ChildControlResult(execution_id="child-test", accepted=False))
        monkeypatch.setattr(app._root_runs, "get", AsyncMock(return_value=operation))
        monkeypatch.setattr(app._root_runs, "active", AsyncMock(return_value=operation))
        monkeypatch.setattr(app._root_runs, "steer", root)
        monkeypatch.setattr(app._subagent_operator, "steer_execution", child)
        original = path.read_text()
        for mode in (None, "queued", "immediate"):
            path.write_text(original + (f"\ninput:\n  steering_mode: {mode}\n" if mode else ""))
            await app.reload_configuration()
            await app.steer_root_operation(receipt_id=receipt.receipt_id, message="Focus")
            await app.steer_child_execution(
                parent_thread_id=thread.thread_id, execution_id="child-test", message="Focus"
            )
            assert root.call_args.kwargs["immediate"] is (mode != "queued")
            assert child.call_args.kwargs["immediate"] is (mode != "queued")
            assert child.call_args.kwargs["message"] == "Focus"  # Human input remains unmarked.
            await app._deliver_tool_completion(thread.thread_id, "Tool completed", ("exec-test",))
            assert root.call_args.kwargs["immediate"] is False
            content = root.call_args.kwargs["message"]
            assert content[0].value == "Tool completed"
            assert content[0].metadata.display is True
            assert content[0].metadata.source_id == "tool_execution.completion"
            assert content[0].metadata.model_extra["a13n.steering-source"] == "tool_execution"


async def test_tui_shell_review_handoff_and_completion_wake_admit_each_command_once(tmp_path, monkeypatch):
    import asyncio
    import sys

    import a13n_harness_ui.model_accounts.codex_transport as codex
    from a13n_harness.toolsets.process_manager import _ProcessController
    from a13n_harness_ui.cli import CliRequest
    from a13n_harness_ui.interactive.backend import SessionBackend
    from a13n_harness_ui.interactive.rendering import Status, StreamRenderer
    from a13n_harness_ui.interactive.shell import CliShell
    from anyio.lowlevel import checkpoint
    from prompt_toolkit.application import create_app_session
    from prompt_toolkit.input import DummyInput
    from prompt_toolkit.output import DummyOutput
    from pydantic_ai.messages import UserPromptPart

    from .test_interactive import _seed

    path = await _seed(tmp_path, monkeypatch, shell_review=True)
    reviewing, approve, admitted, finish, resumed = (Event() for _ in range(5))
    reviews = 0
    admissions = []
    model_calls = 0
    execution_id = None
    original_admit = _ProcessController._admit

    async def observe_admission(self, *args, **kwargs):
        entry = await original_admit(self, *args, **kwargs)
        admissions.append(entry)
        if len(admissions) == 1:
            admitted.set()
            # Hold the original Shell invocation after real process admission.
            # Its foreground has already been released by the steering input.
            await finish.wait()
        return entry

    monkeypatch.setattr(_ProcessController, "_admit", observe_admission)

    async def review(messages, info):
        nonlocal reviews
        reviews += 1
        if reviews == 1:
            reviewing.set()
            await approve.wait()
        yield {0: DeltaToolCall(name=info.output_tools[0].name, json_args='{"risk":"low"}')}

    async def model(messages, info):
        nonlocal model_calls, execution_id
        model_calls += 1
        returns = {
            part.tool_call_id: tool_execution_value(part.content, part.metadata)
            for message in messages
            for part in message.parts
            if isinstance(part, ToolReturnPart)
        }
        if model_calls in (1, 3):
            call_id = "first" if model_calls == 1 else "followup"
            yield {
                0: DeltaToolCall(
                    name="shell_exec",
                    json_args=json.dumps(
                        {"command": ("& " if sys.platform == "win32" else "") + f'"{sys.executable}" -c "print(123)"'}
                    ),
                    tool_call_id=call_id,
                )
            }
        elif model_calls == 2:
            assert any(
                isinstance(part, UserPromptPart) and "Continue without waiting" in str(part.content)
                for message in messages
                for part in message.parts
            ), messages
            execution_id = returns["first"]["execution_id"]
            yield "Waiting for completion."
        else:
            assert model_calls == 4, (model_calls, reviews, info.output_tools, returns)
            assert returns["followup"]["stdout"]["text"].strip() == "123"
            resumed.set()
            yield "Follow-up completed."

    def build(model_name, **kwargs):
        return FunctionModel(
            stream_function=review if model_name.endswith("luna") else model,
            profile={"supports_thinking": True, "supports_json_object_output": True},
        )

    monkeypatch.setattr(codex, "SubscriptionCodexModel", build)
    async with open_harness_ui_app(_settings(tmp_path / "state"), configuration_path=path) as app:
        backend = SessionBackend(app, CliRequest(), tmp_path, Status())
        assert await backend.initialize()
        with create_app_session(input=DummyInput(), output=DummyOutput()):
            shell = CliShell(CliRequest())
        shell.backend = backend
        shell.status = backend.status
        shell.renderer = StreamRenderer(backend.status)
        shell.ready = True
        renderer = shell.renderer
        first_done = Event()
        watcher = asyncio.create_task(shell._watch_background_runs())

        async def execute():
            assert await backend.execute(renderer, prompt="Run a reviewed command") == ""
            first_done.set()

        try:
            with fail_after(20):
                async with create_task_group():
                    while not app._summary_hub._subscribers:
                        await checkpoint()
                    shell.launch(execute(), kind="run")
                    await reviewing.wait()
                    assert await backend.steer("Continue without waiting") == "Guidance sent."
                    assert not first_done.is_set() and not admissions
                    approve.set()
                    await admitted.wait()
                    await first_done.wait()
                    await shell.job
                    shell.composer.text = "Unsent draft"
                    records = await app.tool_executions(backend.thread_id)
                    assert len(records) == 1 and records[0].execution_id == execution_id
                    assert records[0].foreground_released
                    finish.set()
                    result = await app._tool_executions.runtime.wait(backend.thread_id, execution_id)
                    assert result.record.status == "succeeded"
                    assert result.result["stdout"]["text"].strip() == "123"
                    await resumed.wait()
                    while (active := await app.active_root_operation(backend.thread_id)) is not None:
                        await app.wait_root_operation(active.receipt.receipt_id)
                    while "Follow-up completed." not in "".join(
                        block.source for block in renderer.transcript.blocks.values()
                    ):
                        await checkpoint()
                    if shell.job is not None:
                        await shell.job
            shown = "".join(block.source for block in renderer.transcript.blocks.values())
            assert shown.count("Follow-up completed.") == 1
            assert not renderer.gap
            assert shown.count("Tool execution succeeded") == 1
            assert "Activity · Tool executions completed. Inspect" in shown
            assert "> Tool executions completed. Inspect" not in shown
            assert shell.composer.text == "Unsent draft"
            assert not shell.busy and backend.receipt_id is None
            records = await app.tool_executions(backend.thread_id)
            assert len(records) == len(admissions) == reviews == 2
            assert {record.tool_call_id for record in records} == {"first", "followup"}
            assert len({record.run_id for record in records}) == 2
            assert all(record.status == "succeeded" for record in records)
            assert model_calls == 4
            transcript = await app.get_thread_transcript(thread_id=backend.thread_id)
            assert (
                sum(
                    part.metadata.source_id == "tool_execution.completion"
                    for entry in transcript.entries
                    for part in entry.parts
                )
                == 1
            )
        finally:
            approve.set()
            finish.set()
            watcher.cancel()
            await asyncio.gather(watcher, return_exceptions=True)
            if shell.job is not None and not shell.job.done():
                shell.job.cancel()
                await asyncio.gather(shell.job, return_exceptions=True)
            renderer.transcript.close()


@pytest.mark.parametrize("attach", ["live", "terminal", "cancel"])
async def test_tui_observes_existing_goal_receipt_and_stop_before_attach(tmp_path, monkeypatch, attach):
    import asyncio

    import a13n_harness_ui.model_accounts.codex_transport as codex
    from a13n_harness_ui.cli import CliRequest
    from a13n_harness_ui.interactive.backend import SessionBackend
    from a13n_harness_ui.interactive.rendering import Status, StreamRenderer
    from anyio.lowlevel import checkpoint

    from .test_interactive import _seed

    path = await _seed(tmp_path, monkeypatch)
    started, finish = Event(), Event()
    calls = 0

    async def model(messages, info):
        nonlocal calls
        calls += 1
        started.set()
        if calls == 1:
            await finish.wait()
        yield "First iteration." if calls == 1 else "Final iteration.\n[GOAL_COMPLETE]"

    monkeypatch.setattr(codex, "SubscriptionCodexModel", lambda *args, **kwargs: FunctionModel(stream_function=model))
    async with open_harness_ui_app(_settings(tmp_path / "state"), configuration_path=path) as app:
        backend = SessionBackend(app, CliRequest(), tmp_path, Status())
        assert await backend.initialize()
        thread_id = await backend.ensure_session()
        renderer = StreamRenderer(backend.status)
        try:
            receipt = await app.submit_thread(thread_id=thread_id, prompt="Verify the objective", mode="goal")
            await started.wait()
            if attach == "terminal":
                finish.set()
                await app.wait_root_operation(receipt.receipt_id)
            observation = backend.observe_operation(renderer, receipt.receipt_id)
            if attach == "cancel":
                await backend.cancel()
            with fail_after(10):
                observing = asyncio.create_task(observation)
                if attach == "live":
                    while backend.receipt_id is None:
                        await checkpoint()
                    finish.set()
                result = await observing
            operation = await app.get_root_operation(receipt.receipt_id)
            assert backend.receipt_id is None
            if attach == "cancel":
                assert operation.status.value == "cancelled"
                assert "No operation was submitted" not in result
            else:
                assert result == ""
                assert calls == 2
                shown = "".join(block.source for block in renderer.transcript.blocks.values())
                assert shown.count("Final iteration.") == 1
                if attach == "live":
                    assert shown.count("First iteration.") == 1
                assert operation.goal.status == "verified"
        finally:
            finish.set()
            renderer.transcript.close()


@pytest.mark.parametrize("switch_thread", [False, True])
async def test_tui_background_observer_drains_burst_and_handles_terminal_receipt(tmp_path, monkeypatch, switch_thread):
    import asyncio

    import a13n_harness_ui.model_accounts.codex_transport as codex
    from a13n_harness_ui.cli import CliRequest
    from a13n_harness_ui.interactive.backend import SessionBackend
    from a13n_harness_ui.interactive.rendering import Status, StreamRenderer
    from a13n_harness_ui.interactive.shell import CliShell
    from anyio.lowlevel import checkpoint
    from prompt_toolkit.application import create_app_session
    from prompt_toolkit.input import DummyInput
    from prompt_toolkit.output import DummyOutput

    from .test_interactive import _seed

    path = await _seed(tmp_path, monkeypatch)

    async def model(messages, info):
        yield "Background answer."

    monkeypatch.setattr(codex, "SubscriptionCodexModel", lambda *args, **kwargs: FunctionModel(stream_function=model))
    async with open_harness_ui_app(_settings(tmp_path / "state"), configuration_path=path) as app:
        backend = SessionBackend(app, CliRequest(), tmp_path, Status())
        assert await backend.initialize()
        thread_id = await backend.ensure_session()
        with create_app_session(input=DummyInput(), output=DummyOutput()):
            shell = CliShell(CliRequest())
        shell.backend = backend
        shell.status = backend.status
        shell.renderer = StreamRenderer(backend.status)
        shell.ready = True
        release = Event()

        async def foreground():
            await release.wait()
            return ""

        watcher = asyncio.create_task(shell._watch_background_runs())
        try:
            with fail_after(10):
                while not app._summary_hub._subscribers:
                    await checkpoint()
                shell.launch(foreground(), kind="command")
                await app._summary_hub.publish(kind="thread", thread_id=thread_id)
                await checkpoint()
                for _ in range(100):
                    await app._summary_hub.publish(kind="thread", thread_id="thread-other")
                    await checkpoint()
                receipt = await app.submit_thread(thread_id=thread_id, prompt="Complete in background")
                await app.wait_root_operation(receipt.receipt_id)
                if switch_thread:
                    other = await app.create_thread(title="Other conversation")
                    backend.thread_id = other.thread_id
                shell.composer.text = "Keep this draft"
                release.set()
                await shell.job
                if switch_thread:
                    for _ in range(20):
                        await checkpoint()
                    assert receipt.receipt_id not in backend.observed_receipts
                else:
                    while receipt.receipt_id not in backend.observed_receipts:
                        await checkpoint()
                    await shell.job
                assert not watcher.done()
                shown = "".join(block.source for block in shell.renderer.transcript.blocks.values())
                assert shown.count("Background answer.") == (0 if switch_thread else 1)
                assert shell.composer.text == "Keep this draft"
        finally:
            release.set()
            watcher.cancel()
            await asyncio.gather(watcher, return_exceptions=True)
            if shell.job is not None:
                await shell.job
            shell.renderer.transcript.close()


@pytest.mark.parametrize("outcome", ["accepted", "rejected", "exception", "deleted"])
async def test_pending_work_includes_inflight_delivery_until_final_bookkeeping(outcome):
    owner = ToolExecutions()
    entered, finish, settled = Event(), Event(), Event()
    observed = []

    def on_settled(thread_id):
        observed.append(owner.has_pending_work(thread_id))
        if entered.is_set():
            settled.set()

    async def deliver(thread_id, prompt, execution_ids):
        assert thread_id not in owner._pending
        assert owner.has_pending_work(thread_id)
        entered.set()
        await finish.wait()
        if outcome == "exception":
            raise RuntimeError("Delivery failed")
        return outcome == "accepted"

    owner.deliver = deliver
    owner.settled = on_settled
    async with create_task_group() as group:
        owner.start(group)
        await complete(owner, "first")
        await entered.wait()
        if outcome == "deleted":
            owner.forget("thread-a")
        finish.set()
    assert settled.is_set()
    assert observed[0] is True
    assert owner.has_pending_work("thread-a") is (outcome in {"rejected", "exception"})
    assert observed[-1] is (outcome in {"rejected", "exception"})


async def test_pending_work_retains_cleanup_and_notifies_after_inline_completion():
    owner = ToolExecutions()
    cleaning, finish, settled = Event(), Event(), Event()

    async def operation():
        return 42

    async def release():
        cleaning.set()
        await finish.wait()

    def on_settled(thread_id):
        assert not owner.has_pending_work(thread_id)
        settled.set()

    owner.settled = on_settled
    record = owner.runtime.admit(
        operation, thread_id="thread-a", run_id="run-a", tool_call_id="call", tool_name="fast", release=release
    )
    await cleaning.wait()
    assert owner.has_pending_work("thread-a")
    assert not owner.has_pending_work("thread-other")
    finish.set()
    with fail_after(5):
        await settled.wait()
    assert (await owner.runtime.result("thread-a", record.execution_id)).result == 42
    await owner.close(timeout_seconds=0)


async def test_durable_execution_roundtrip_preserves_native_payload_and_monotonic_flags(tmp_path):
    from datetime import UTC, datetime

    from a13n_harness.environment.process_recovery import EnvdProcessState, ShellExecutionState
    from a13n_harness.environment.retention import EnvironmentOutputPolicy
    from a13n_harness.tool_execution import ToolExecutionArtifact
    from a13n_harness_ui.storage.runtime import open_local_store

    settings = _settings(tmp_path).storage
    record = ToolExecutionRecord(
        execution_id="exec-retained",
        thread_id="thread-a",
        run_id="run-a",
        tool_call_id="call-a",
        tool_name="shell_exec",
    )
    shell = ShellExecutionState(
        mount_name="workspace",
        process=EnvdProcessState(
            device_id="device-a",
            session_id="session-a",
            generation=1,
            start_operation_id="operation-a",
            output_policy=EnvironmentOutputPolicy(max_inline_bytes=4096, max_output_bytes=4096, overflow="truncate"),
        ),
    )
    async with open_local_store(settings) as store:
        repository = store.tool_executions
        await repository.save(StoredToolExecution(record, shell=shell))
        await repository.release_foreground(record.thread_id, record.execution_id)
        await repository.request_cancellation(record.thread_id, record.execution_id)
        await repository.save(StoredToolExecution(record.model_copy(update={"status": "running"}), shell=shell))
        saved = await repository.get(record.thread_id, record.execution_id)
        assert saved.record.cancel_requested and saved.record.foreground_released
        terminal = record.model_copy(
            update={"status": "succeeded", "result_available": True, "completed_at": datetime.now(UTC)}
        )
        await repository.save(
            StoredToolExecution(
                terminal,
                ToolReturn(
                    return_value={"output": "native"}, content=[BinaryContent(data=b"evidence", media_type="image/png")]
                ),
                artifacts=(ToolExecutionArtifact("output", b"artifact", ".txt"),),
                shell=shell,
            )
        )
        await repository.acknowledge_delivery(record.thread_id, record.execution_id)
        # Neither a stale running checkpoint nor another final publication can
        # replace the first result or reset independent delivery/cancel metadata.
        await repository.save(StoredToolExecution(record, shell=shell))
        await repository.save(StoredToolExecution(terminal, "replacement"))
    async with open_local_store(settings) as store:
        saved = await store.tool_executions.get(record.thread_id, record.execution_id)
        assert saved.record.terminal and saved.record.delivery_acknowledged
        assert saved.record.foreground_released and saved.record.cancel_requested
        assert isinstance(saved.result, ToolReturn)
        assert saved.result.return_value == {"output": "native"}
        assert len(saved.result.content) == 1
        assert isinstance(saved.result.content[0], BinaryContent)
        assert saved.result.content[0].data == b"evidence"
        assert saved.result.content[0].media_type == "image/png"
        assert saved.artifacts[0].data == b"artifact"
        assert saved.shell == shell
        assert await store.tool_executions.get("another-thread", record.execution_id) is None
        assert await store.tool_executions.pending(record.thread_id) == ()


@pytest.mark.parametrize("settlement", ["uncheckpointed", "consumed"])
async def test_completion_restart_uses_durable_intent_not_callback_or_enqueue(tmp_path, settlement):
    from a13n_harness_ui.storage.database import transaction
    from a13n_harness_ui.storage.runtime import open_local_store
    from a13n_harness_ui.storage.tool_executions import consume_completions

    from .test_tool_execution_retention import seed_thread

    settings = _settings(tmp_path).storage
    async with open_local_store(settings) as store:
        owner = ToolExecutions(store.tool_executions)
        await seed_thread(store)
        # No task group and no callback delivery: simulate termination directly
        # after terminal storage, before the process-local completion observer.
        await complete(owner, "exec-completed")
        if settlement == "consumed":
            async with transaction(store.database.sessions) as session:
                await consume_completions(session, "thread-a", ("exec-completed",))
    async with open_local_store(settings) as store:
        owner = ToolExecutions(store.tool_executions)
        deliveries = []
        delivered = Event()

        async def deliver(thread_id, prompt, execution_ids):
            deliveries.append(execution_ids)
            delivered.set()
            return True

        owner.deliver = deliver
        async with create_task_group() as group:
            owner.start(group)
            await owner.restore()
            if settlement == "uncheckpointed":
                with fail_after(3):
                    await delivered.wait()
                assert deliveries == [("exec-completed",)]
                assert len(await store.tool_executions.pending("thread-a")) == 1
                assert not (await store.tool_executions.get("thread-a", "exec-completed")).record.delivery_acknowledged
            else:
                assert await store.tool_executions.pending("thread-a") == ()
                assert not owner.has_pending_work("thread-a")
            await owner.close(timeout_seconds=0)


async def test_completion_consumption_rolls_back_with_checkpoint_transaction(tmp_path):
    from a13n_harness_ui.storage.database import transaction
    from a13n_harness_ui.storage.runtime import open_local_store
    from a13n_harness_ui.storage.tool_executions import consume_completions

    async with open_local_store(_settings(tmp_path).storage) as store:
        await complete(ToolExecutions(store.tool_executions), "exec-completed")
        with pytest.raises(ValueError, match="checkpoint rejected"):
            async with transaction(store.database.sessions) as session:
                await consume_completions(session, "thread-a", ("exec-completed",))
                raise ValueError("checkpoint rejected")
        assert len(await store.tool_executions.pending("thread-a")) == 1
        async with transaction(store.database.sessions) as session:
            await consume_completions(session, "another-thread", ("exec-completed",))
        assert len(await store.tool_executions.pending("thread-a")) == 1


async def test_completion_delivery_drains_later_pages_before_consumption(tmp_path, monkeypatch):
    from functools import partial

    from a13n_harness_ui.storage.runtime import open_local_store

    async with open_local_store(_settings(tmp_path).storage) as store:
        # Exercise real SQLite paging and exclusion without hundreds of serial reads.
        monkeypatch.setattr(store.tool_executions, "pending", partial(store.tool_executions.pending, limit=2))
        owner = ToolExecutions(store.tool_executions)
        expected = {"exec-001", "exec-002", "exec-003"}
        for execution_id in sorted(expected):
            await complete(owner, execution_id)
        batches = []
        delivered = Event()

        async def deliver(thread_id, prompt, execution_ids):
            batches.append(execution_ids)
            if sum(map(len, batches)) == len(expected):
                delivered.set()
            return True

        owner.deliver = deliver
        async with create_task_group() as group:
            owner.start(group)
            await owner.restore()
            with fail_after(5):
                await delivered.wait()
            assert [len(batch) for batch in batches] == [2, 1]
            assert {value for batch in batches for value in batch} == expected
            assert len(await store.tool_executions.pending("thread-a")) == 2
            assert await store.tool_executions.pending("thread-a", exclude=tuple(expected)) == ()
            await owner.close(timeout_seconds=0)


async def test_completion_thread_scans_use_bounded_keyset_pages(tmp_path):
    from a13n_harness_ui.storage.runtime import open_local_store

    async with open_local_store(_settings(tmp_path).storage) as store:
        for index in range(3):
            record = ToolExecutionRecord(
                execution_id=f"exec-{index}",
                thread_id=f"thread-{index}",
                run_id="run-a",
                tool_call_id=f"call-{index}",
                tool_name="read",
                status="succeeded",
                result_available=True,
                foreground_released=True,
            )
            await store.tool_executions.save(StoredToolExecution(record, "done"))
        assert await store.tool_executions.pending_threads(limit=2) == ("thread-0", "thread-1")
        assert await store.tool_executions.pending_threads(after="thread-1", limit=2) == ("thread-2",)


async def test_recovered_execution_holds_ownership_through_terminal_publication(tmp_path, monkeypatch):
    from functools import partial

    from a13n_harness.environment.process_recovery import EnvdProcessState, ShellExecutionState
    from a13n_harness.environment.retention import EnvironmentOutputPolicy
    from a13n_harness.tool_execution import ToolExecutionRuntime
    from a13n_harness_ui.storage.runtime import open_local_store

    record = ToolExecutionRecord(
        execution_id="exec-recovery",
        thread_id="thread-a",
        run_id="run-original",
        tool_call_id="call-shell",
        tool_name="shell_exec",
    )
    execution = StoredToolExecution(
        record,
        shell=ShellExecutionState(
            mount_name="workspace",
            process=EnvdProcessState(
                device_id="device-a",
                session_id="session-a",
                generation=1,
                start_operation_id="operation-a",
                output_policy=EnvironmentOutputPolicy(
                    max_inline_bytes=4096, max_output_bytes=4096, overflow="truncate"
                ),
            ),
        ),
    )
    async with (
        open_local_store(_settings(tmp_path).storage) as owner,
        open_local_store(_settings(tmp_path).storage) as competitor,
    ):
        await owner.tool_executions.save(execution)
        save = owner.tool_executions.save
        checked = False

        async def save_terminal(value):
            nonlocal checked
            if value.record.terminal:
                assert not await competitor.tool_executions.owners.acquire(record.execution_id)
                checked = True
            await save(value)

        monkeypatch.setattr(owner.tool_executions, "save", save_terminal)
        runtime = ToolExecutionRuntime(store=owner.tool_executions)

        async def recover():
            raise ValueError("Native process is gone")

        runtime.resume_shell(
            execution,
            recover,
            release_ownership=partial(owner.tool_executions.owners.release, record.execution_id),
        )
        await runtime.join()
        assert checked and runtime.accepting
        assert (await owner.tool_executions.get(record.thread_id, record.execution_id)).record.status == "failed"
        assert await competitor.tool_executions.owners.acquire(record.execution_id)
        await competitor.tool_executions.owners.release(record.execution_id)


async def test_shell_recovery_distinguishes_retryable_preparation_from_terminal_failure(tmp_path, monkeypatch):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from a13n_harness.environment.process_recovery import EnvdProcessState, ShellExecutionState
    from a13n_harness.environment.retention import EnvironmentOutputPolicy
    from a13n_harness_ui.errors import EnvironmentLifecycleError
    from a13n_harness_ui.storage import ObjectKind, ObjectRef
    from a13n_harness_ui.storage.runtime import open_local_store
    from a13n_harness_ui.storage.tool_executions import execution_composition

    shell = ShellExecutionState(
        mount_name="build",
        process=EnvdProcessState(
            device_id="device-a",
            session_id="session-a",
            generation=1,
            start_operation_id="operation-a",
            output_policy=EnvironmentOutputPolicy(max_inline_bytes=4096, max_output_bytes=4096, overflow="truncate"),
        ),
    )
    reference = ObjectRef(object_kind=ObjectKind.run_composition, object_schema_version="1", logical_digest="a" * 64)
    cases = (
        ("device_revoked", True),
        ("device_authentication_failed", True),
        ("shell_mount_missing", True),
        ("device_connections_closed", False),
        ("device_unavailable", False),
    )
    async with open_local_store(_settings(tmp_path).storage) as store:
        read_model = store.objects.read_model
        current_thread = ""

        async def read(ref, model):
            if ref == reference:
                return SimpleNamespace(thread_id=current_thread)
            return await read_model(ref, model)

        monkeypatch.setattr(store.objects, "read_model", read)
        for index, (code, terminal) in enumerate(cases):
            current_thread = f"thread-{index}"
            record = ToolExecutionRecord(
                execution_id=f"exec-recovery-{index}",
                thread_id=current_thread,
                run_id=f"run-{index}",
                tool_call_id=f"call-{index}",
                tool_name="shell_exec",
            )
            with execution_composition(reference):
                await store.tool_executions.save(StoredToolExecution(record, shell=shell))
            prepare = AsyncMock(side_effect=EnvironmentLifecycleError("Preparation failed", code=code))
            owner = ToolExecutions(store.tool_executions, environments=SimpleNamespace(prepare_recovery=prepare))
            await owner.recover()
            saved = await store.tool_executions.get(record.thread_id, record.execution_id)
            assert saved.record.terminal is terminal
            assert not owner.runtime.active
            if terminal:
                assert saved.record.status == "failed"
                assert code in saved.record.error
                assert saved.record.foreground_released
                assert len(await store.tool_executions.pending(record.thread_id)) == 1
            await owner.recover()
            assert prepare.await_count == (1 if terminal else 2)
            if not terminal:
                await store.tool_executions.save(
                    StoredToolExecution(record.model_copy(update={"status": "failed", "error": "retired"}), shell=shell)
                )


async def test_recovery_skips_live_generic_owner_and_marks_unowned_call_lost(tmp_path):
    from types import SimpleNamespace

    from a13n_harness_ui.storage.runtime import open_local_store

    async with (
        open_local_store(_settings(tmp_path).storage) as first,
        open_local_store(_settings(tmp_path).storage) as second,
    ):
        record = ToolExecutionRecord(
            execution_id="exec-generic", thread_id="thread-a", run_id="run-a", tool_call_id="call-a", tool_name="python"
        )
        await first.tool_executions.save(StoredToolExecution(record))
        owner = ToolExecutions(second.tool_executions, environments=SimpleNamespace())
        await owner.recover()
        assert not (await second.tool_executions.get(record.thread_id, record.execution_id)).record.terminal
        await first.tool_executions.owners.close()
        await owner.recover()
        saved = await second.tool_executions.get(record.thread_id, record.execution_id)
        assert saved.record.status == "lost"
        assert saved.record.foreground_released
        assert len(await second.tool_executions.pending(record.thread_id)) == 1


async def test_recovery_maintenance_survives_scan_failure(monkeypatch):
    owner = ToolExecutions()
    calls = 0

    async def recover():
        nonlocal calls
        calls += 1
        if calls == 1:
            raise OSError("Store temporarily unavailable")
        owner.stop()

    wake = owner._wake
    wake.set()
    monkeypatch.setattr(owner, "recover", recover)
    with fail_after(1):
        await owner.maintain()
    assert calls == 2


async def archive_child(store, child_id):
    from a13n_harness_ui.storage.database import transaction
    from a13n_harness_ui.storage.models import ThreadRecord

    async with transaction(store.database.sessions) as session:
        child = await session.get(ThreadRecord, child_id)
        child.archived = True


async def test_root_completion_after_restart_uses_execution_state(tmp_path, monkeypatch):
    from datetime import UTC, datetime
    from unittest.mock import AsyncMock

    from a13n_harness_ui.storage.contracts import ThreadExecution

    from .test_tool_execution_retention import execution

    path = _write_configuration(tmp_path)
    settings = _settings(tmp_path / "state")
    calls = []

    async def model(messages, info):
        calls.append(messages)
        yield "Done"

    async def resolve(self, context, model_id):
        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    statuses = ("completed", "suspended", "running")
    threads: list[tuple[str, str]] = []
    async with open_harness_ui_app(settings, configuration_path=path) as app:
        for index, status in enumerate(statuses):
            thread = await app.create_thread()
            initial = ThreadExecution(
                execution_id=f"receipt-old-{index}", status="preparing", submitted_at=datetime.now(UTC)
            )
            assert await app._store.threads.save_execution(thread.thread_id, initial)
            assert await app._store.threads.save_execution(
                thread.thread_id, initial.model_copy(update={"status": status})
            )
            threads.append((status, thread.thread_id))

    async with open_harness_ui_app(settings, configuration_path=path) as successor:
        successor._tool_executions.deliver = None
        capture = AsyncMock(wraps=successor._root_runs._executor.capture)
        monkeypatch.setattr(successor._root_runs._executor, "capture", capture)
        repo = successor._store.tool_executions
        for index, (status, thread_id) in enumerate(threads):
            calls.clear()
            capture.reset_mock()
            exec_id = f"exec-a-{index}"
            await repo.save(execution(identity=exec_id, thread_id=thread_id))
            accepted = await successor._deliver_tool_completion(thread_id, "Completed", (exec_id,))
            assert accepted is (status == "completed")
            if accepted:
                active = await successor._root_runs.active(thread_id)
                if active is not None:
                    await successor.wait_root_operation(active.receipt.receipt_id)
            else:
                assert not await successor._deliver_tool_completion(thread_id, "Completed", (exec_id,))
                capture.assert_not_awaited()
                assert calls == []
                assert (await repo.get(thread_id, exec_id)).result == "same result"
                receipt = await successor.submit_thread(thread_id=thread_id, prompt="Continue explicitly")
                assert (await successor.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
            capture.assert_awaited_once()
            assert len(calls) == 1


async def test_user_stop_of_released_tool_delivers_cancelled_parent_input(tmp_path, monkeypatch):
    from a13n_harness.content import request_input_content
    from pydantic_ai.messages import ModelRequest

    entered, notified = Event(), Event()
    inputs = []

    async def model(messages, info):
        for message in messages:
            if isinstance(message, ModelRequest):
                for item in request_input_content(message):
                    if (item.metadata.model_extra or {}).get("a13n.steering-source") == "tool_execution":
                        inputs.append(str(item.value))
                        notified.set()
        yield "Ready"

    async def resolve(self, context, model_id):
        return FunctionModel(stream_function=model)

    async def slow():
        entered.set()
        await Event().wait()

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    path = _write_configuration(tmp_path)
    async with open_harness_ui_app(_settings(tmp_path / "state"), configuration_path=path) as app:
        thread = await app.create_thread()
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Start")
        await app.wait_root_operation(receipt.receipt_id, timeout_seconds=10)
        owner = app._tool_executions
        record = owner.runtime.admit(
            slow, thread_id=thread.thread_id, run_id="run-tool", tool_call_id="call-tool", tool_name="slow"
        )
        await entered.wait()
        await owner.runtime.release_foreground(thread.thread_id, record.execution_id)
        stopped = await app.cancel_tool_execution(thread.thread_id, record.execution_id)
        assert stopped.cancel_requested
        with fail_after(10):
            await notified.wait()
        assert f"Tool notification · slow · execution_id={record.execution_id} · cancelled" in inputs[-1]


@pytest.mark.parametrize("sequential", [False, True])
async def test_persisted_execution_ordering_is_internal_to_recovery(tmp_path, sequential):
    from a13n_harness_ui.storage.runtime import open_local_store
    from a13n_harness_ui.tool_executions import execution_view

    record = ToolExecutionRecord(
        execution_id="exec-ordering",
        thread_id="thread-a",
        run_id="run-a",
        tool_call_id="call-a",
        tool_name="shell_exec",
        sequential=sequential,
    )
    async with open_local_store(_settings(tmp_path).storage) as store:
        await store.tool_executions.save(StoredToolExecution(record))
        saved = await store.tool_executions.get(record.thread_id, record.execution_id)
        assert saved.record.sequential is sequential
        assert "sequential" not in execution_view(saved.record).model_dump()
