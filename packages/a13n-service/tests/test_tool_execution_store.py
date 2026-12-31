"""Persistent adapters use real Harness execution, PostgreSQL, object storage and mailbox delivery."""

import asyncio
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest
from a13n_harness.codeact.config import CodeActConfig
from a13n_harness.codeact.state import CodeActStoredValues
from a13n_harness.environment.process_recovery import EnvdProcessState, ShellExecutionState
from a13n_harness.environment.retention import EnvironmentOutputPolicy
from a13n_harness.tool_execution import (
    StoredToolExecution,
    ToolExecutionAdmissionRejected,
    ToolExecutionArtifact,
    ToolExecutionRecord,
    ToolExecutionRuntime,
)
from a13n_harness.tool_execution_payload import ToolExecutionPayload as Payload
from a13n_service.infra import outbox
from a13n_service.infra.db import transaction
from a13n_service.resources.agents.routes import router as agents_router
from a13n_service.resources.models.routes import router as models_router
from a13n_service.resources.providers.routes import router as providers_router
from a13n_service.runs.attempts import AttemptControl, LeaseLost
from a13n_service.runs.claim import claim
from a13n_service.runs.execute import execute
from a13n_service.runs.routes import router as runs_router
from a13n_service.runs.tables import InboxEntryRow, ToolExecutionRow
from a13n_service.runs.tool_executions.claims import claim_shells, relinquish_shell
from a13n_service.runs.tool_executions.cleanup import prune, reconcile
from a13n_service.runs.tool_executions.delivery import tool_results
from a13n_service.runs.tool_executions.state import SharedCodeActState
from a13n_service.runs.tool_executions.store import ORIGIN, Store
from pydantic import JsonValue
from pydantic_ai import BinaryContent, ToolReturn
from sqlalchemy import func, select, update

from .conftest import domain_http

pytestmark = pytest.mark.anyio


@pytest.fixture
async def execution_http(runtime):
    async with domain_http(runtime, providers_router, models_router, agents_router, runs_router) as served:
        yield served


async def _origin(service, scripted_model, runs_kit):
    if service.app.state.background:
        await runs_kit.pause_sweeps(service)
    agent = await runs_kit.create_agent(service, scripted_model)
    started = await runs_kit.start_thread(service, agent, "work")
    (lease,) = await claim(service.runtime, worker_id="worker-a", worker_build="test", limit=1)
    return started, lease


def _record(lease, name="exec-original"):
    return ToolExecutionRecord(
        execution_id=name,
        thread_id=lease.thread_id,
        run_id="harness-original",
        tool_call_id="call-original",
        tool_name="slow_tool",
    )


async def _save(store, lease, value):
    token = ORIGIN.set(lease)
    try:
        await store.save(value)
    finally:
        ORIGIN.reset(token)


async def _deliver(runtime):
    claims = await outbox.claim(
        runtime.storage, "tool_result", owner="control-test", limit=10, lease_seconds=60, max_attempts=12
    )
    for item in claims:
        await tool_results(runtime)(item)
    return claims


async def test_native_start_evidence_is_durable_without_a_result_object(execution_http, scripted_model, runs_kit):
    _, lease = await _origin(execution_http, scripted_model, runs_kit)
    store, record = Store(execution_http.runtime), _record(lease)
    await _save(store, lease, StoredToolExecution(record))
    shell = ShellExecutionState(
        mount_name="primary",
        process=EnvdProcessState(
            device_id="dev-original",
            session_id="ses-original",
            generation=1,
            start_operation_id="op-original",
            output_policy=EnvironmentOutputPolicy(max_inline_bytes=1024, max_output_bytes=4096, overflow="retain"),
        ),
    )
    running = record.model_copy(update={"status": "running"})
    await _save(store, lease, StoredToolExecution(running, shell=shell))
    # Foreground release/progress must not erase pre-effect evidence.
    await _save(store, lease, StoredToolExecution(running.model_copy(update={"foreground_released": True})))
    restored = await Store(execution_http.runtime).get(lease.thread_id, record.execution_id)
    assert restored is not None and restored.shell == shell
    assert restored.record.foreground_released
    async with transaction(execution_http.runtime.storage) as session:
        row = await session.get_one(ToolExecutionRow, record.execution_id)
        assert row.result_ref is None
        assert row.shell == shell.model_dump(mode="json")
    stale = replace(lease, token="not-the-owner")
    with pytest.raises(LeaseLost):
        await _save(store, stale, StoredToolExecution(running, shell=shell))


@pytest.mark.parametrize("cancel_requested", [False, True])
async def test_native_supervision_claim_is_exclusive_and_fences_old_owner(
    execution_http, scripted_model, runs_kit, cancel_requested
):
    _, lease = await _origin(execution_http, scripted_model, runs_kit)
    store, record = Store(execution_http.runtime), _record(lease)
    await _save(store, lease, StoredToolExecution(record))
    shell = ShellExecutionState(
        mount_name="primary",
        process=EnvdProcessState(
            device_id="dev-original",
            session_id="ses-original",
            generation=1,
            start_operation_id="op-original",
            output_policy=EnvironmentOutputPolicy(max_inline_bytes=1024, max_output_bytes=4096, overflow="retain"),
        ),
    )
    running = record.model_copy(update={"status": "running"})
    await _save(store, lease, StoredToolExecution(running, shell=shell))
    scripted_model.say("The origin is finished")
    await execute(execution_http.runtime, lease, AttemptControl())
    assert await claim_shells(execution_http.runtime, worker_id="worker-b", limit=10) == []
    if cancel_requested:
        await store.request_cancellation(lease.thread_id, record.execution_id)
    await relinquish_shell(execution_http.runtime, lease, record.execution_id)
    # Control reconciliation leaves native evidence to the worker recovery scanner.
    assert await reconcile(execution_http.runtime) == 0
    batches = await asyncio.gather(
        claim_shells(execution_http.runtime, worker_id="worker-b", limit=10),
        claim_shells(execution_http.runtime, worker_id="worker-c", limit=10),
    )
    (claimed,) = [item for batch in batches for item in batch]
    assert claimed.execution.shell == shell
    assert claimed.execution.record.execution_id == record.execution_id
    assert claimed.execution.record.cancel_requested is cancel_requested
    assert claimed.lease.attempt_id == lease.attempt_id
    assert claimed.lease.token != lease.token
    await relinquish_shell(execution_http.runtime, lease, record.execution_id)
    assert await claim_shells(execution_http.runtime, worker_id="worker-d", limit=10) == []
    with pytest.raises(LeaseLost):
        await _save(store, lease, StoredToolExecution(running, shell=shell))
    complete = running.model_copy(
        update={"status": "succeeded", "completed_at": datetime.now(UTC), "result_available": True}
    )
    await _save(store, claimed.lease, StoredToolExecution(complete, "original output"))
    result = await store.get(lease.thread_id, record.execution_id)
    assert result is not None and result.result == "original output"
    assert result.record.foreground_released
    assert len(await _deliver(execution_http.runtime)) == 1


async def test_original_invocation_survives_run_and_another_runtime_reads_result(
    execution_http, scripted_model, runs_kit
):
    _, lease = await _origin(execution_http, scripted_model, runs_kit)
    first = ToolExecutionRuntime(store=Store(execution_http.runtime))
    second = ToolExecutionRuntime(store=Store(execution_http.runtime))
    entered, finish = asyncio.Event(), asyncio.Event()
    calls = 0

    async def operation():
        nonlocal calls
        calls += 1
        entered.set()
        await finish.wait()
        return {"answer": 42}

    token = ORIGIN.set(lease)
    try:
        record = first.admit(
            operation,
            thread_id=lease.thread_id,
            run_id="harness-original",
            tool_call_id="call-original",
            tool_name="slow_tool",
        )
    finally:
        ORIGIN.reset(token)
    try:
        await asyncio.wait_for(entered.wait(), 5)
        await first.release_foreground(lease.thread_id, record.execution_id)
        scripted_model.say("The original Run can finish")
        await execute(execution_http.runtime, lease, AttemptControl())
        assert (await runs_kit.get_run(execution_http, lease.run_id))["status"] == "completed"
        assert (await second.info(lease.thread_id, record.execution_id)).status == "running"
        finish.set()
        await first.join()
        result = await second.result(lease.thread_id, record.execution_id)
        assert result.result == {"answer": 42}
        assert result.record.foreground_released
        assert calls == 1
        assert await second.result("another-thread", record.execution_id) is None
        assert len(await _deliver(execution_http.runtime)) == 1
        entries = await runs_kit.inbox(execution_http, lease.thread_id)
        assert entries[-1]["kind"] == "tool_result"
        assert entries[-1]["input"]["execution_id"] == record.execution_id
        assert not (await second.result(lease.thread_id, record.execution_id)).record.delivery_acknowledged
        async with transaction(execution_http.runtime.storage) as session:
            row = await session.get_one(ToolExecutionRow, record.execution_id)
            maximum_deadline = row.expires_at
            assert row.first_delivered_at is None
        # Delivery admits an ordinary successor. No worker affinity is introduced.
        (successor,) = await claim(execution_http.runtime, worker_id="worker-b", worker_build="test", limit=1)
        assert successor.thread_id == lease.thread_id
        assert execution_http.runtime.executions.reports_background_completions
        scripted_model.say("The result is available")
        await execute(execution_http.runtime, successor, AttemptControl())
        requests = [scripted_model.requests.get_nowait() for _ in range(scripted_model.requests.qsize())]
        messages = requests[-1]["messages"]
        last_reply = max(i for i, m in enumerate(messages) if m["role"] == "assistant")
        delivered_text = str([m["content"] for m in messages[last_reply + 1 :] if m["role"] == "user"])
        assert "A retained tool execution ended" in delivered_text
        assert delivered_text.count(record.execution_id) == 1
        assert (await second.result(lease.thread_id, record.execution_id)).record.delivery_acknowledged
        async with transaction(execution_http.runtime.storage) as session:
            row = await session.get_one(ToolExecutionRow, record.execution_id)
            assert row.first_delivered_at is not None
            assert row.expires_at < maximum_deadline
        assert await _deliver(execution_http.runtime) == []
        assert (await second.result(lease.thread_id, record.execution_id)).result == {"answer": 42}
    finally:
        finish.set()
        await first.close()
        await second.close()


@pytest.mark.parametrize("acknowledge", [False, True])
async def test_retention_expires_reads_objects_and_pending_delivery(
    execution_http, scripted_model, runs_kit, acknowledge
):
    _, lease = await _origin(execution_http, scripted_model, runs_kit)
    store, record = Store(execution_http.runtime), _record(lease)
    await _save(store, lease, StoredToolExecution(record))
    complete = record.model_copy(
        update={
            "status": "succeeded",
            "completed_at": datetime.now(UTC),
            "result_available": True,
            "foreground_released": True,
        }
    )
    value = StoredToolExecution(
        complete, {"file": "old/path"}, (ToolExecutionArtifact("old/path", b"\xffbytes", ".bin"),)
    )
    await _save(store, lease, value)
    if acknowledge:
        await store.acknowledge_delivery(lease.thread_id, record.execution_id)
    async with transaction(execution_http.runtime.storage) as session:
        row = await session.get_one(ToolExecutionRow, record.execution_id)
        deadline, delivered_at = row.expires_at, row.first_delivered_at
    assert (await store.get(lease.thread_id, record.execution_id)).artifacts == value.artifacts
    await _save(store, lease, value)
    if acknowledge:
        await store.acknowledge_delivery(lease.thread_id, record.execution_id)
    async with transaction(execution_http.runtime.storage) as session:
        row = await session.get_one(ToolExecutionRow, record.execution_id)
        assert (row.expires_at, row.first_delivered_at) == (deadline, delivered_at)
        assert deadline <= complete.completed_at + timedelta(
            seconds=execution_http.runtime.settings.tool_executions.max_retention_seconds
        )
        row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    assert await store.get(lease.thread_id, record.execution_id) is None
    assert await store.list(lease.thread_id, offset=0, limit=10) == ()
    assert await prune(execution_http.runtime) == 1
    assert (
        await execution_http.runtime.objects.keys(
            f"tool-executions/{lease.workspace_id}/{record.execution_id}", limit=10
        )
        == []
    )
    assert await _deliver(execution_http.runtime) == []


async def test_lost_owner_is_terminal_and_late_publication_cannot_replace_it(execution_http, scripted_model, runs_kit):
    _, lease = await _origin(execution_http, scripted_model, runs_kit)
    store, record = Store(execution_http.runtime), _record(lease)
    await _save(store, lease, StoredToolExecution(record))
    async with transaction(execution_http.runtime.storage) as session:
        await session.execute(update(ToolExecutionRow).values(lease_expires_at=func.now() - timedelta(seconds=1)))
    assert await reconcile(execution_http.runtime) == 1
    assert await reconcile(execution_http.runtime) == 0
    late = record.model_copy(
        update={"status": "succeeded", "completed_at": datetime.now(UTC), "result_available": True}
    )
    await _save(store, lease, StoredToolExecution(late, "too late"))
    result = await store.get(lease.thread_id, record.execution_id)
    assert result.record.status == "lost"
    assert result.result is None
    assert len(await _deliver(execution_http.runtime)) == 1


async def test_publication_retry_commits_result_and_notification_once(
    execution_http, scripted_model, runs_kit, monkeypatch
):
    _, lease = await _origin(execution_http, scripted_model, runs_kit)
    store, record = Store(execution_http.runtime), _record(lease)
    await _save(store, lease, StoredToolExecution(record))
    complete = record.model_copy(
        update={
            "status": "succeeded",
            "completed_at": datetime.now(UTC),
            "result_available": True,
            "foreground_released": True,
        }
    )
    save, attempts = store._save, 0

    async def uncertain(value, **kwargs):
        nonlocal attempts
        attempts += 1
        await save(value, **kwargs)
        if attempts == 1:
            raise ConnectionError("Commit response lost")

    monkeypatch.setattr(store, "_save", uncertain)
    await _save(store, lease, StoredToolExecution(complete, 42))
    assert attempts == 2
    assert (await store.get(lease.thread_id, record.execution_id)).result == 42
    assert len(await _deliver(execution_http.runtime)) == 1
    async with transaction(execution_http.runtime.storage) as session:
        assert (
            await session.scalar(
                select(func.count()).select_from(InboxEntryRow).where(InboxEntryRow.kind == "tool_result")
            )
            == 1
        )


async def test_admission_waits_for_thread_before_locking_run(execution_http, scripted_model, runs_kit, monkeypatch):
    from a13n_service.infra.db import lock, short_session
    from a13n_service.runs import attempts
    from a13n_service.runs.tables import RunRow, ThreadRow
    from sqlalchemy import text

    _, lease = await _origin(execution_http, scripted_model, runs_kit)
    store, record = Store(execution_http.runtime), _record(lease)
    with pytest.raises(ToolExecutionAdmissionRejected):
        await _save(store, replace(lease, token="stale"), StoredToolExecution(record))
    with pytest.raises(LeaseLost):
        await _save(store, lease, StoredToolExecution(record.model_copy(update={"thread_id": "other"})))
    assert await store.get(lease.thread_id, record.execution_id) is None

    entered = asyncio.Event()
    admission_pid = None
    native_lock = attempts.lock

    async def observe_lock(session, model, key, **kwargs):
        nonlocal admission_pid
        if admission_pid is None:
            admission_pid = await session.scalar(text("SELECT pg_backend_pid()"))
            entered.set()
        return await native_lock(session, model, key, **kwargs)

    monkeypatch.setattr(attempts, "lock", observe_lock)
    async with asyncio.timeout(5), asyncio.TaskGroup() as tasks:
        async with transaction(execution_http.runtime.storage) as session:
            await lock(session, ThreadRow, lease.thread_id)
            holder_pid = await session.scalar(text("SELECT pg_backend_pid()"))
            admission = tasks.create_task(_save(store, lease, StoredToolExecution(record)))
            await entered.wait()
            # Wait for real database contention, then exercise the poller's Thread → Run suffix.
            while True:
                async with short_session(execution_http.runtime.storage) as observation:
                    blocked = await observation.scalar(
                        text("SELECT :holder = ANY(pg_blocking_pids(:admission))"),
                        {"holder": holder_pid, "admission": admission_pid},
                    )
                if blocked:
                    break
                await asyncio.sleep(0)
            assert await lock(session, RunRow, lease.run_id, skip_locked=True) is not None
        await admission
    assert await store.get(lease.thread_id, record.execution_id) is not None


async def test_codeact_reads_and_concurrent_writes_track_committed_values_across_owners(
    service, scripted_model, runs_kit
):
    _, lease = await _origin(service, scripted_model, runs_kit)
    writer, reader = (SharedCodeActState(service.runtime.storage, lease.thread_id) for _ in range(2))
    seed = CodeActStoredValues(values={"seed": "original"})
    config = CodeActConfig()
    await writer.initialize(lease.thread_id, seed)
    await writer.store("late", 42, config)
    await reader.initialize(lease.thread_id, seed)
    await asyncio.gather(writer.store("a", 1, config), reader.store("b", 2, config))
    assert (await reader.snapshot()).values == {"seed": "original", "late": 42, "a": 1, "b": 2}
    await writer.forget("seed")
    assert not await reader.forget("seed")
    assert "seed" not in (await reader.snapshot()).values

    for key in ("a", "b", "late"):
        assert await writer.forget(key)
    value: list[JsonValue] = [1]
    await writer.store("orders", value, config)
    value.append(2)
    assert await writer.load("orders") == [1]
    loaded = await reader.load("orders")
    assert isinstance(loaded, list)
    loaded.append(3)
    assert await reader.load("orders") == [1]
    await writer.store("orders", None, config)
    assert await reader.load("orders") is None
    await reader.store("cursor", 42, config)
    assert await writer.keys() == ["cursor", "orders"]
    with pytest.raises(ValueError, match="max_state_entries"):
        await writer.store("excess", 1, CodeActConfig(max_state_entries=1))
    assert await writer.keys() == ["cursor", "orders"]
    assert await writer.forget("orders")
    assert await reader.keys() == ["cursor"]
    with pytest.raises(KeyError):
        await reader.load("orders")


def test_native_payload_preserves_media_order_and_spill_bytes():
    record = _record(SimpleNamespace(thread_id="thread"))
    image = BinaryContent(data=b"\x89PNG\xff", media_type="image/png")
    result = ToolReturn(return_value={"z": 1, "a": 2}, content=["before", image, "after"], metadata={"key": "value"})
    stored = StoredToolExecution(record, result, (ToolExecutionArtifact("old/path", b"\xffbinary", ".bin"),))
    loaded = Payload.model_validate_json(Payload.encode(stored)).execution(record)
    assert isinstance(loaded.result, ToolReturn)
    assert list(loaded.result.return_value) == ["z", "a"]
    assert loaded.result.content[0] == "before"
    assert loaded.result.content[1].data == image.data
    assert loaded.result.content[2] == "after"
    assert loaded.artifacts == stored.artifacts


async def test_service_retains_real_mcp_call_after_run_seals(service, scripted_model, runs_kit, monkeypatch):
    import a13n_service.resources.connections.runtime as connections
    from fastmcp import FastMCP

    from .test_connections import create, serve

    await runs_kit.pause_sweeps(service)
    server = FastMCP("Retained call")
    entered, finish = asyncio.Event(), asyncio.Event()
    calls = 0
    clients: list[object] = []
    original = connections.mcp_client

    def capture(*args, **kwargs):
        client = original(*args, **kwargs)
        clients.append(client)
        return client

    monkeypatch.setattr(connections, "mcp_client", capture)

    @server.tool
    async def slow() -> str:
        nonlocal calls
        calls += 1
        entered.set()
        await finish.wait()
        return "retained answer"

    async with serve(server.http_app(path="/mcp")) as url:
        connection = await create(service, {"name": "Docs", "config": {"url": url + "/mcp"}})
        agent = await runs_kit.create_agent(
            service,
            scripted_model,
            connection_tools=[
                {"connection_id": connection["id"], "permission": "allow"},
            ],
        )
        for handoff, continuation in (("timeout", "automatic"), ("steer", "inline")):
            entered.clear()
            finish.clear()
            calls = 0
            clients.clear()
            policy = service.runtime.settings.tool_executions.model_copy(
                update={"foreground_wait_seconds": 0.05 if handoff == "timeout" else 60}
            )
            runtime = replace(
                service.runtime, settings=service.runtime.settings.model_copy(update={"tool_executions": policy})
            )
            started = await runs_kit.start_thread(
                service,
                agent,
                "start slow work",
                options={
                    "execution": {
                        "tools": {
                            "mode": "auto" if handoff == "timeout" else "inline",
                            "foreground_wait_seconds": policy.foreground_wait_seconds,
                        },
                        "steering": "immediate",
                    }
                },
            )
            scripted_model.call("docs_slow", {}, call_id="call-retained")
            scripted_model.say("Working in the background")
            (lease,) = await claim(runtime, worker_id="worker-a", worker_build="test", limit=1)
            running = asyncio.create_task(execute(runtime, lease, AttemptControl()))
            try:
                await asyncio.wait_for(entered.wait(), 10)
                if handoff == "steer":
                    response = await runs_kit.submit(service, lease.thread_id, runs_kit.message(agent, "continue now"))
                    assert response.status_code == 201, response.text
                await asyncio.wait_for(running, 10)
                assert (await runs_kit.get_run(service, started["run"]["id"]))["status"] == "completed"
                assert clients and clients[0].is_connected()
                (record,) = await runtime.executions.summarize(lease.thread_id)
                assert record.status == "running" and record.foreground_released
                assert calls == 1
                if handoff == "steer":
                    assert any(
                        entry["status"] == "consumed" and "continue now" in str(entry["input"])
                        for entry in await runs_kit.inbox(service, lease.thread_id)
                    )
                finish.set()
                await asyncio.wait_for(runtime.executions.join(), 10)
                assert not clients[0].is_connected()
                # A different worker has only shared state, yet retrieves the original native MCP return.
                second = replace(runtime)
                result = await second.executions.result(lease.thread_id, record.execution_id)
                assert result.record.status == "succeeded"
                assert "retained answer" in str(result.result)
                thread = await runs_kit.get_thread(service, lease.thread_id)
                changed = await service.client.patch(
                    f"{service.api}/threads/{lease.thread_id}",
                    json={"execution": {"tools": {"mode": "inline"}, "steering": "boundary"}},
                    headers=runs_kit.if_match(thread),
                )
                assert changed.status_code == 200, changed.text
                if continuation == "inline":
                    submitted = await runs_kit.submit(
                        service, lease.thread_id, runs_kit.message(agent, "read previous result")
                    )
                    assert submitted.status_code == 201, submitted.text
                assert len(await _deliver(runtime)) == 1
                (successor,) = await claim(second, worker_id="worker-b", worker_build="test", limit=1)
                accepted = await runs_kit.get_run(service, successor.run_id)
                if continuation == "automatic":
                    assert accepted["options"]["execution"] == started["run"]["options"]["execution"]
                else:
                    assert accepted["options"]["execution"]["tools"]["mode"] == "inline"
                    assert accepted["options"]["execution"]["steering"] == "boundary"
                scripted_model.call(
                    "tool_execution_result", {"execution_id": record.execution_id}, call_id="read-result"
                )
                scripted_model.say("Read the retained result")
                await execute(second, successor, AttemptControl())
                assert (await runs_kit.get_run(service, successor.run_id))["status"] == "completed"
                assert calls == 1
            finally:
                finish.set()
                await runtime.executions.close()
                if not running.done():
                    running.cancel()
                await asyncio.gather(running, return_exceptions=True)


async def test_whole_codeact_continues_nested_dispatch_after_origin_seals(
    service, scripted_model, runs_kit, monkeypatch, listen, caplog
):
    from a13n_harness.capabilities import CodeActCapability
    from a13n_harness.toolsets import CodeActPolicyToolset, CodeActToolPolicy
    from a13n_service.api_tools import tool_name
    from a13n_service.runs.host import Host
    from fastmcp import FastMCP
    from pydantic_ai.capabilities import AbstractCapability, CapabilityOrdering

    from .test_connections import create, serve
    from .test_platform_tools import set_role
    from .test_runs_memory import mount, team_memory

    # A distribution can contribute CodeAct through its Harness capabilities. Exercise the actual runner,
    # not a task that simulates its nested dispatch or state owner.
    capabilities = Host.capabilities
    read_name = tool_name(service.app.openapi()["paths"]["/api/v1/agents"]["get"]["operationId"])

    class ProgramTools(AbstractCapability):
        def get_ordering(self):
            return CapabilityOrdering(wrapped_by=(CodeActCapability,))

        def get_wrapper_toolset(self, toolset):
            return CodeActPolicyToolset(
                wrapped=toolset,
                policy=CodeActToolPolicy(
                    tools={
                        "docs_slow": True,
                        "memory_file_create": True,
                        read_name: True,
                        "store": True,
                        "load": True,
                        "forget": True,
                    }
                ),
            )

    def with_codeact(self, agent, *, retain_tools=False, **kwargs):
        return capabilities(self, agent, retain_tools=retain_tools, **kwargs) + (
            [ProgramTools(), CodeActCapability()] if retain_tools else []
        )

    monkeypatch.setattr(Host, "capabilities", with_codeact)
    await runs_kit.pause_sweeps(service)
    memory = await team_memory(service)
    entered, finish = asyncio.Event(), asyncio.Event()
    calls = 0
    server = FastMCP("CodeAct gate")

    @server.tool
    async def slow() -> str:
        nonlocal calls
        calls += 1
        entered.set()
        await finish.wait()
        return "original invocation"

    async with serve(server.http_app(path="/mcp")) as url, listen(service.app) as control_url:
        connection = await create(service, {"name": "Docs", "config": {"url": url + "/mcp"}})
        agent = await runs_kit.create_agent(
            service,
            scripted_model,
            connection_tools=[{"connection_id": connection["id"], "permission": "allow"}],
            toolsets={"memory": {"enabled": True}, "agents": {"enabled": True}},
        )
        code = (
            "first = await docs_slow()\n"
            "saved = await memory_file_create(memory='team', path='late.md', content='After the Run')\n"
            f"agents = await {read_name}()\n"
            "await store(key='late', value={'first': first, 'saved': saved, 'agents': agents})\n"
            "'program completed' if (await load(key='late'))['first'] else 'missing result'"
        )
        settings = service.runtime.settings
        for revoke in (False, True):
            entered.clear()
            finish.clear()
            calls = 0
            started = await runs_kit.start_thread(
                service,
                agent,
                "run the program",
                memories=[mount(memory)],
                options={"execution": {"tools": {"foreground_wait_seconds": 0.05}}},
            )
            scripted_model.call("run_code", {"code": code}, call_id="whole-program")
            scripted_model.say("Program retained")
            runtime = replace(
                service.runtime,
                settings=settings.model_copy(
                    update={
                        "server": settings.server.model_copy(update={"control_url": control_url}),
                        "tool_executions": settings.tool_executions.model_copy(
                            update={"foreground_wait_seconds": 0.05}
                        ),
                    }
                ),
            )
            (lease,) = await claim(runtime, worker_id="worker-codeact", worker_build="test", limit=1)
            running = asyncio.create_task(execute(runtime, lease, AttemptControl()))
            try:
                await asyncio.wait_for(entered.wait(), 10)
                await asyncio.wait_for(running, 10)
                observed = await runs_kit.get_run(service, started["run"]["id"])
                assert observed["status"] == "completed", (
                    observed,
                    [entry.__dict__.get("exception_details") for entry in caplog.records if entry.levelno >= 40],
                )
                (record,) = await runtime.executions.summarize(lease.thread_id)
                assert record.tool_name == "run_code" and record.status == "running"
                if revoke:
                    async with transaction(runtime.storage) as session:
                        await set_role(session, service, "viewer")
                finish.set()
                await asyncio.wait_for(runtime.executions.join(), 10)
                result = await runtime.executions.result(lease.thread_id, record.execution_id)
                snapshot = await SharedCodeActState(runtime.storage, lease.thread_id).snapshot()
                assert calls == 1
                if revoke:
                    assert "late" not in snapshot.values
                else:
                    assert "program completed" in str(result.result), result
                    assert snapshot.values["late"]["first"]
                    assert agent["id"] in str(snapshot.values["late"]["agents"])
                    saved = await service.client.get(f"{service.api}/memories/{memory['id']}/files/late.md")
                    assert saved.status_code == 200 and saved.json()["content"] == "After the Run"
            finally:
                finish.set()
                await runtime.executions.close()
                if not running.done():
                    running.cancel()
                await asyncio.gather(running, return_exceptions=True)


@pytest.mark.parametrize(
    ("status", "outcome"), [("running", "success"), ("succeeded", "retried"), ("expired", "success")]
)
async def test_recovery_preserves_admission_and_other_pending_calls(service, scripted_model, runs_kit, status, outcome):
    from a13n_harness import HarnessState
    from a13n_harness.recovery import prepare_tool_recovery
    from a13n_service.runs.tool_executions.recovery import restore
    from pydantic_ai.messages import ModelRequest, ModelResponse, ToolCallPart, ToolReturnPart

    _, lease = await _origin(service, scripted_model, runs_kit)
    store, record = Store(service.runtime), _record(lease)
    await _save(store, lease, StoredToolExecution(record))
    if status != "queued":
        terminal = status != "running"
        record = record.model_copy(
            update={
                "status": "succeeded" if status == "expired" else status,
                "completed_at": datetime.now(UTC) if terminal else None,
                "result_available": status in {"succeeded", "expired"},
                "foreground_released": terminal,
            }
        )
        await _save(store, lease, StoredToolExecution(record, "retained" if record.result_available else None))
    if status == "expired":
        async with transaction(service.runtime.storage) as session:
            row = await session.get_one(ToolExecutionRow, record.execution_id)
            row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
        await prune(service.runtime)
        assert await store.get(lease.thread_id, record.execution_id) is None
        async with transaction(service.runtime.storage) as session:
            assert await session.get(ToolExecutionRow, record.execution_id) is not None
    state = HarnessState.new(
        thread_id=lease.thread_id,
        message_history=[
            ModelResponse(
                parts=[
                    ToolCallPart("slow_tool", {}, "call-original"),
                    ToolCallPart("unadmitted", {}, "call-new"),
                    ToolCallPart("answered", {}, "call-done"),
                ]
            ),
            ModelRequest(parts=[ToolReturnPart("answered", "already delivered", "call-done", outcome=outcome)]),
        ],
    )
    claims = []
    if status in {"succeeded", "lost"}:
        claims = await outbox.claim(
            service.runtime.storage,
            "tool_result",
            owner="existing-delivery",
            limit=1,
            lease_seconds=60,
            max_attempts=12,
        )
        assert len(claims) == 1
    assert await restore(service.runtime, state, thread_id="other-thread", origin_run_id=lease.run_id) == state
    assert await restore(service.runtime, state, thread_id=lease.thread_id, origin_run_id="other-run") == state
    restored = await restore(service.runtime, state, thread_id=lease.thread_id, origin_run_id=lease.run_id)
    plan = prepare_tool_recovery(restored.message_history, "always")
    assert set(plan.pending) == {"call-new"}
    returns = [
        part for message in restored.message_history for part in message.parts if isinstance(part, ToolReturnPart)
    ]
    assert len(returns) == 2
    assert returns[0].outcome == outcome
    assert returns[-1].content["execution_id"] == record.execution_id
    assert (
        "expired" in returns[-1].content["message"]
        if status == "expired"
        else "do not reissue" in returns[-1].content["message"]
    )
    assert await restore(service.runtime, restored, thread_id=lease.thread_id, origin_run_id=lease.run_id) == restored
    if not record.terminal:
        completed = record.model_copy(
            update={"status": "succeeded", "completed_at": datetime.now(UTC), "result_available": True}
        )
        await _save(store, lease, StoredToolExecution(completed, "late"))
        assert (await store.get(lease.thread_id, record.execution_id)).record.foreground_released
    if status == "expired":
        scripted_model.say("Completed")
        await execute(service.runtime, lease, AttemptControl())
        await prune(service.runtime)
        async with transaction(service.runtime.storage) as session:
            assert await session.get(ToolExecutionRow, record.execution_id) is None
    elif claims:
        # Restoration must preserve the active claim rather than reset or duplicate it.
        assert await _deliver(service.runtime) == []
        await tool_results(service.runtime)(claims[0])
        assert not (await store.get(lease.thread_id, record.execution_id)).record.delivery_acknowledged
    else:
        assert len(await _deliver(service.runtime)) == 1


async def test_takeover_restores_original_execution_without_repeating_effects(
    service, scripted_model, runs_kit, monkeypatch
):
    from a13n_service.runs.seal import LeaseExpirer
    from a13n_service.runs.tables import AttemptRow, RunRow
    from fastmcp import FastMCP

    from .test_connections import create, serve

    await runs_kit.pause_sweeps(service)
    entered, finish = asyncio.Event(), asyncio.Event()
    calls = 0
    server = FastMCP("Retained takeover")

    @server.tool
    async def slow() -> str:
        nonlocal calls
        calls += 1
        entered.set()
        await finish.wait()
        return "executed once"

    async with serve(server.http_app(path="/mcp")) as url:
        connection = await create(service, {"name": "Docs", "config": {"url": url + "/mcp"}})
        agent = await runs_kit.create_agent(
            service,
            scripted_model,
            connection_tools=[
                {"connection_id": connection["id"], "permission": "allow"},
            ],
        )
        await runs_kit.start_thread(service, agent, "perform once")
        scripted_model.call("docs_slow", {}, call_id="retained-original")
        (lease,) = await claim(service.runtime, worker_id="worker-a", worker_build="test", limit=1)
        running = asyncio.create_task(execute(service.runtime, lease, AttemptControl()))
        try:
            await asyncio.wait_for(entered.wait(), 10)
            (original,) = await service.runtime.executions.summarize(lease.thread_id)
            running.cancel()
            await asyncio.gather(running, return_exceptions=True)
            async with transaction(service.runtime.storage) as session:
                await session.execute(
                    update(AttemptRow)
                    .where(AttemptRow.id == lease.attempt_id)
                    .values(
                        lease_expires_at=AttemptRow.created_at,
                    )
                )
            await LeaseExpirer(service.runtime, batch=10)()
            async with transaction(service.runtime.storage) as session:
                await session.execute(
                    update(RunRow).where(RunRow.id == lease.run_id).values(available_at=RunRow.created_at)
                )
            second = replace(service.runtime)
            (successor,) = await claim(second, worker_id="worker-b", worker_build="test", limit=1)
            scripted_model.say("Original execution retained")
            await execute(second, successor, AttemptControl())
            result = await runs_kit.get_run(service, lease.run_id)
            assert result["status"] == "completed" and result["attempts"] == 2, result
            await scripted_model.request()
            resumed = await scripted_model.request()
            returned = [message for message in resumed["messages"] if message["role"] == "tool"]
            assert any(original.execution_id in str(message["content"]) for message in returned), returned
            finish.set()
            await asyncio.wait_for(service.runtime.executions.join(), 10)
            assert calls == 1
            assert (await second.executions.result(lease.thread_id, original.execution_id)).record.status == "succeeded"
        finally:
            finish.set()
            await service.runtime.executions.close()
            if not running.done():
                running.cancel()
            await asyncio.gather(running, return_exceptions=True)


@pytest.mark.parametrize("pruned", [False, True])
async def test_owner_loss_during_upload_does_not_leave_orphan_payload(
    service, scripted_model, runs_kit, monkeypatch, pruned
):

    _, lease = await _origin(service, scripted_model, runs_kit)
    store, record = Store(service.runtime), _record(lease)
    await _save(store, lease, StoredToolExecution(record))
    put = service.runtime.objects.put

    async def lose_during_upload(key, data, *, content_type):
        async with transaction(service.runtime.storage) as session:
            row = await session.get_one(ToolExecutionRow, record.execution_id)
            row.lease_expires_at = datetime.now(UTC) - timedelta(seconds=1)
        assert await reconcile(service.runtime) == 1
        if pruned:
            scripted_model.say("Completed")
            await execute(service.runtime, lease, AttemptControl())
            async with transaction(service.runtime.storage) as session:
                row = await session.get_one(ToolExecutionRow, record.execution_id)
                row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
            await prune(service.runtime)
        return await put(key, data, content_type=content_type)

    # Only intercept the execution namespace; checkpoint writes retain their ordinary transport.
    async def intercept(key, data, *, content_type):
        if key.startswith("tool-executions/"):
            return await lose_during_upload(key, data, content_type=content_type)
        return await put(key, data, content_type=content_type)

    monkeypatch.setattr(service.runtime.objects, "put", intercept)
    complete = record.model_copy(
        update={"status": "succeeded", "completed_at": datetime.now(UTC), "result_available": True}
    )
    if pruned:
        with pytest.raises(LeaseLost):
            await _save(store, lease, StoredToolExecution(complete, "late bytes"))
    else:
        await _save(store, lease, StoredToolExecution(complete, "late bytes"))
        assert (await store.get(lease.thread_id, record.execution_id)).record.status == "lost"
    assert (
        await service.runtime.objects.keys(f"tool-executions/{lease.workspace_id}/{record.execution_id}", limit=10)
        == []
    )


async def test_execution_inspection_api_scopes_pages_results_and_cancellation(service, scripted_model, runs_kit):
    started, lease = await _origin(service, scripted_model, runs_kit)
    store = Store(service.runtime)
    first, second = _record(lease, "exec-first"), _record(lease, "exec-second")
    for record in (first, second):
        await _save(store, lease, StoredToolExecution(record))
    base = f"{service.api}/threads/{lease.thread_id}/tool-executions"
    page = await service.client.get(base, params={"limit": 1, "run_id": lease.run_id})
    assert page.status_code == 200, page.text
    assert page.json()["items"][0]["run_id"] == lease.run_id
    assert page.json()["items"][0]["attempt_id"] == lease.attempt_id
    tail = await service.client.get(
        base, params={"limit": 1, "run_id": lease.run_id, "cursor": page.json()["next_cursor"]}
    )
    assert tail.status_code == 200, tail.text
    assert {page.json()["items"][0]["execution_id"], tail.json()["items"][0]["execution_id"]} == {
        first.execution_id,
        second.execution_id,
    }
    assert tail.json()["next_cursor"] is None
    denied = await service.client.get(base, headers={"X-Workspace-ID": "ws_" + "f" * 20})
    assert denied.status_code in {403, 404}
    other = await runs_kit.start_thread(service, {"id": started["run"]["agent_id"]}, "unrelated")
    wrong = f"{service.api}/threads/{other['thread']['id']}/tool-executions/{first.execution_id}"
    assert (await service.client.get(wrong)).status_code == 404
    assert (await service.client.post(wrong + "/cancel")).status_code == 404
    cancelled = await service.client.post(f"{base}/{first.execution_id}/cancel")
    assert cancelled.status_code == 202, cancelled.text
    assert cancelled.json()["cancel_requested_at"] is not None
    assert cancelled.json()["status"] == "queued"
    again = await service.client.post(f"{base}/{first.execution_id}/cancel")
    assert again.json()["cancel_requested_at"] == cancelled.json()["cancel_requested_at"]
    complete = second.model_copy(
        update={"status": "succeeded", "completed_at": datetime.now(UTC), "result_available": True}
    )
    await _save(store, lease, StoredToolExecution(complete, {"text": "x" * 5000}))
    result = await service.client.get(f"{base}/{second.execution_id}/result", params={"limit": 100})
    assert result.status_code == 200, result.text
    assert len(result.json()["text"]) == 100
    assert result.json()["has_more"]
    continued = await service.client.get(
        f"{base}/{second.execution_id}/result", params={"offset": 100, "version": result.json()["version"]}
    )
    assert continued.status_code == 200, continued.text
    assert not (await store.get(lease.thread_id, second.execution_id)).record.delivery_acknowledged
    active = await service.client.get(base, params={"active": True})
    assert [item["execution_id"] for item in active.json()["items"]] == [first.execution_id]
    async with transaction(service.runtime.storage) as session:
        row = await session.get_one(ToolExecutionRow, second.execution_id)
        row.expires_at = datetime.now(UTC) - timedelta(seconds=1)
    assert (await service.client.get(f"{base}/{second.execution_id}")).status_code == 404
    assert (await service.client.get(f"{base}/{second.execution_id}/result")).status_code == 404
    schema = service.app.openapi()
    queries = [
        operation
        for path, methods in schema["paths"].items()
        if "/tool-executions" in path and not path.endswith("/observation")
        for method, operation in methods.items()
        if method == "get"
    ]
    assert len(queries) == 3
    assert all(operation.get("x-a13n-mcp") for operation in queries)
    cancel = schema["paths"]["/api/v1/threads/{thread_id}/tool-executions/{execution_id}/cancel"]["post"]
    assert not cancel.get("x-a13n-mcp")
    observe = schema["paths"]["/api/v1/threads/{thread_id}/tool-executions/{execution_id}/observation"]["get"]
    assert not observe.get("x-a13n-mcp")


async def test_published_result_keeps_only_fenced_cleanup_authority(service, scripted_model, runs_kit):
    from a13n_service.infra.db import lock
    from a13n_service.runs.tables import RunRow
    from a13n_service.runs.tool_executions.authority import lock_execution
    from sqlalchemy import text

    from .test_browser_control_leases import wait_for_blocked_transaction

    _, lease = await _origin(service, scripted_model, runs_kit)
    store, record = Store(service.runtime), _record(lease)
    await _save(store, lease, StoredToolExecution(record))
    complete = record.model_copy(
        update={
            "status": "succeeded",
            "completed_at": datetime.now(UTC),
            "result_available": True,
            "foreground_released": True,
        }
    )
    await _save(store, lease, StoredToolExecution(complete, "captured output"))
    # Pause owner cleanup after its first lock. Delivery must wait here, not
    # hold the execution while the inbox foreign key waits for the same Run.
    async with asyncio.TaskGroup() as tasks:
        async with transaction(service.runtime.storage) as session:
            await lock(session, RunRow, lease.run_id)
            blocker = await session.scalar(text("SELECT pg_backend_pid()"))
            delivery = tasks.create_task(_deliver(service.runtime))
            await wait_for_blocked_transaction(service.runtime.storage, blocker)
            await lock_execution(session, lease, record.execution_id, cleanup=True)
    assert len(delivery.result()) == 1
    for candidate, cleanup in [(lease, False), (replace(lease, token="stale"), True)]:
        with pytest.raises(LeaseLost):
            async with transaction(service.runtime.storage) as session:
                await lock_execution(session, candidate, record.execution_id, cleanup=cleanup)
    async with transaction(service.runtime.storage) as session:
        row = await session.get_one(ToolExecutionRow, record.execution_id)
        row.lease_expires_at = row.created_at
    with pytest.raises(LeaseLost):
        async with transaction(service.runtime.storage) as session:
            await lock_execution(session, lease, record.execution_id, cleanup=True)


@pytest.mark.parametrize(("sequential", "legacy_json"), [(False, False), (True, True)])
async def test_original_ordering_intent_uses_durable_column_including_legacy_json(
    execution_http, scripted_model, runs_kit, sequential, legacy_json
):
    _, lease = await _origin(execution_http, scripted_model, runs_kit)
    store = Store(execution_http.runtime)
    record = _record(lease).model_copy(update={"sequential": sequential})
    await _save(store, lease, StoredToolExecution(record))
    async with transaction(execution_http.runtime.storage) as session:
        row = await session.get_one(ToolExecutionRow, record.execution_id)
        assert row.sequential is sequential
        assert row.record["sequential"] is sequential
        if legacy_json:
            row.record = {key: value for key, value in row.record.items() if key != "sequential"}
    restored = await store.get(lease.thread_id, record.execution_id)
    assert restored.record.sequential is sequential
    assert (await store.list(lease.thread_id, offset=0, limit=20))[0].sequential is sequential


async def test_mcp_task_sweep_parks_input_and_notifies_once(service, scripted_model, runs_kit, monkeypatch):
    from a13n_harness.mcp_task_state import McpTaskExecutionState, McpTaskInputRequest
    from a13n_service.runs.tool_executions import mcp

    _, lease = await _origin(service, scripted_model, runs_kit)
    runtime, record = service.runtime, _record(lease)
    state = McpTaskExecutionState(
        connection_id="connection",
        server_id="binding",
        mcp_task_id="task-42",
        tool_name="slow_tool",
        expires_at=datetime.now(UTC) + timedelta(minutes=1),
        next_poll_at=datetime.now(UTC),
    )
    store = Store(runtime)
    await _save(store, lease, StoredToolExecution(record))
    await _save(store, lease, StoredToolExecution(record.model_copy(update={"status": "running"}), mcp_task=state))
    await relinquish_shell(runtime, lease, record.execution_id)
    polls = []

    async def poll(host, owner, execution):
        polls.append(execution.mcp_task.status)
        async with transaction(host.storage) as session:
            # The claim must already have committed, with no lock held around remote I/O.
            row = await session.scalar(
                select(ToolExecutionRow).where(ToolExecutionRow.id == record.execution_id).with_for_update(nowait=True)
            )
            assert row.worker_id == owner.worker_id
        if len(polls) == 1:
            parked = state.model_copy(
                update={
                    "status": "input_required",
                    "next_poll_at": None,
                    "input_required": {"question": McpTaskInputRequest(mode="form", message="Choose")},
                }
            )
            return replace(execution, mcp_task=parked)
        terminal = execution.record.model_copy(
            update={"status": "succeeded", "completed_at": datetime.now(UTC), "result_available": True}
        )
        return StoredToolExecution(terminal, "remote output", mcp_task=state)

    monkeypatch.setattr(mcp, "_poll", poll)
    assert await mcp.poll_mcp_tasks(runtime, limit=2) == 1
    saved = await store.get(record.thread_id, record.execution_id)
    assert saved.mcp_task.input_required["question"].message == "Choose"
    assert await mcp.poll_mcp_tasks(runtime, limit=2) == 0
    async with transaction(runtime.storage) as session:
        # Emulate the post-tasks/update state that a subsequent change will publish.
        await session.execute(
            update(ToolExecutionRow)
            .where(ToolExecutionRow.id == record.execution_id)
            .values(
                mcp_task=state.model_dump(mode="json"),
                mcp_poll_at=func.clock_timestamp(),
            )
        )
    assert await mcp.poll_mcp_tasks(runtime, limit=2) == 1
    assert (await store.get(record.thread_id, record.execution_id)).result == "remote output"
    assert len(await _deliver(runtime)) == 1
    assert await mcp.poll_mcp_tasks(runtime, limit=2) == 0


@pytest.mark.parametrize("expired_at_dispatch", [False, True])
async def test_run_stop_wakes_parked_mcp_task_and_sends_cancel(
    execution_http, scripted_model, runs_kit, monkeypatch, expired_at_dispatch
):
    from contextlib import asynccontextmanager
    from unittest.mock import AsyncMock

    from a13n_harness.mcp_task_state import McpTaskExecutionState, McpTaskInputRequest
    from a13n_service.runs.seal import stop
    from a13n_service.runs.tables import RunRow, ThreadRow
    from a13n_service.runs.tool_executions import mcp

    _, lease = await _origin(execution_http, scripted_model, runs_kit)
    runtime, record = execution_http.runtime, _record(lease)
    state = McpTaskExecutionState(
        connection_id="connection",
        server_id="binding",
        mcp_task_id="task-42",
        tool_name="slow_tool",
        expires_at=datetime.now(UTC) + timedelta(hours=24),
        next_poll_at=None,
        status="input_required",
        input_required={"question": McpTaskInputRequest(mode="form", message="Choose")},
    )
    store = Store(runtime)
    await _save(store, lease, StoredToolExecution(record))
    await _save(store, lease, StoredToolExecution(record.model_copy(update={"status": "running"}), mcp_task=state))
    await relinquish_shell(runtime, lease, record.execution_id)
    assert await mcp._claim(runtime) is None
    async with transaction(runtime.storage) as session:
        thread = await session.get_one(ThreadRow, lease.thread_id, with_for_update=True)
        run = await session.get_one(RunRow, lease.run_id, with_for_update=True)
        await stop(session, runtime, thread, run)
    job = await mcp._claim(runtime)
    assert job is not None
    owner, pending = job
    assert pending.record.cancel_requested
    if expired_at_dispatch:
        pending = replace(pending, mcp_task=state.model_copy(update={"expires_at": datetime.now(UTC)}))

    @asynccontextmanager
    async def open_http(*_, **__):
        yield SimpleNamespace(headers={})

    @asynccontextmanager
    async def open_remote(*_, **__):
        yield SimpleNamespace(server_capabilities={}, session=remote_session)

    remote_session = object()
    cancel = AsyncMock()
    connection = SimpleNamespace(id=state.connection_id, config=SimpleNamespace(url="https://mcp.test"))
    monkeypatch.setattr(mcp, "_binding", AsyncMock(return_value=(connection, {}, False)))
    monkeypatch.setattr(mcp, "open_mcp_client", open_http)
    monkeypatch.setattr(mcp, "mcp_client", open_remote)
    monkeypatch.setattr(mcp, "has_tasks", lambda _: True)
    monkeypatch.setattr(mcp, "cancel_mcp_task", cancel)
    result = await mcp._poll(runtime, owner, pending)
    assert result.record.status == "cancelled"
    cancel.assert_awaited_once_with(remote_session, pending.mcp_task)


async def test_durable_mcp_task_hands_off_to_control_over_http(service, scripted_model, runs_kit, monkeypatch):
    from typing import Any

    from a13n_harness.mcp_task_state import McpTaskExecutionState
    from a13n_harness.mcp_tasks import TASKS_EXTENSION_ID
    from a13n_service.infra.errors import ServiceError
    from a13n_service.runs.tool_executions import mcp as mcp_runtime
    from a13n_service.runs.tool_executions.mcp import poll_mcp_tasks
    from fastmcp import FastMCP
    from fastmcp.server.extensions import MethodBinding, ServerExtension
    from mcp.shared.exceptions import MCPError
    from mcp.types import INVALID_PARAMS, REQUEST_TIMEOUT, RequestParams
    from pydantic import BaseModel, Field

    from .test_budgets import create_budget
    from .test_connections import create, serve

    scenario = ""
    calls = 0
    polls = 0
    allow_finish = False
    waiting = False
    prompt_message = "Choose"
    updates: list[Any] = []
    execution_id = None
    created_at = datetime.now(UTC).isoformat()

    class Params(RequestParams):
        task_id: str = Field(alias="taskId")

    class UpdateParams(Params):
        input_responses: dict[str, Any] = Field(alias="inputResponses")

    class Result(BaseModel):
        resultType: str
        taskId: str = "task-original"
        status: str
        createdAt: str = created_at
        ttlMs: int = 60000
        pollIntervalMs: int = 250
        result: dict[str, Any] | None = None
        inputRequests: dict[str, Any] | None = None

    async def get_task(context, params):
        nonlocal polls
        polls += 1
        assert params.task_id == "task-original"
        assert context.request.headers["mcp-name"] == params.task_id
        assert context.request.headers["x-origin-test"] == "frozen"
        if allow_finish:
            return Result(
                resultType="complete",
                status="completed",
                result={
                    "content": [{"type": "text", "text": "remote outcome"}],
                },
            )
        if waiting:
            return Result(
                resultType="complete",
                status="input_required",
                inputRequests={
                    "name": {
                        "method": "elicitation/create",
                        "params": {
                            "mode": "form",
                            "message": prompt_message,
                            "requestedSchema": {
                                "type": "object",
                                "properties": {"name": {"type": "string"}},
                                "required": ["name"],
                            },
                        },
                    }
                },
            )
        return Result(resultType="complete", status="working")

    async def update_task(context, params):
        nonlocal allow_finish
        assert context.request.headers["mcp-name"] == params.task_id
        assert context.request.headers["x-origin-test"] == "frozen"
        async with transaction(service.runtime.storage) as session:
            claimed = await session.scalar(
                select(ToolExecutionRow).where(ToolExecutionRow.id == execution_id).with_for_update(nowait=True)
            )
            assert claimed.worker_id.startswith("control:mcp-")
        updates.append(params.input_responses)
        if len(updates) == 1 and scenario == "rejected":
            raise MCPError(code=INVALID_PARAMS, message="Input rejected")
        if len(updates) == 1 and scenario == "unconfirmed":
            raise MCPError(code=REQUEST_TIMEOUT, message="Update not confirmed")
        allow_finish = True
        return {}

    class Tasks(ServerExtension):
        identifier = TASKS_EXTENSION_ID

        def methods(self):
            return (
                MethodBinding("tasks/get", Params, get_task, frozenset({"2026-07-28"})),
                MethodBinding("tasks/update", UpdateParams, update_task, frozenset({"2026-07-28"})),
            )

        async def intercept_tool_call(self, params, context, call_next):
            nonlocal calls
            calls += 1
            return Result(resultType="task", status="working")

    await runs_kit.pause_sweeps(service)
    server = FastMCP("Durable task")
    server.add_extension(Tasks())

    @server.tool
    async def slow():
        pytest.fail("The ordinary tool path must not run")

    async with serve(server.http_app(path="/mcp")) as url:
        connection = await create(
            service,
            {
                "name": "Docs",
                "config": {"url": url + "/mcp", "durable_tasks": True, "headers": ["x-origin-test"]},
                "auth": "headers",
                "credential": {"headers": {"x-origin-test": "frozen"}},
            },
        )
        agent = await runs_kit.create_agent(
            service, scripted_model, connection_tools=[{"connection_id": connection["id"], "permission": "allow"}]
        )
        runtime = service.runtime
        for current in ("answer", "scheduled", "rejected", "unconfirmed", "interrupted", "budget"):
            scenario = current
            calls = 0
            allow_finish = False
            waiting = False
            prompt_message = "Choose"
            updates.clear()
            execution_id = None
            started = await runs_kit.start_thread(
                service,
                agent,
                f"Start slow work {scenario}",
                options={
                    "execution": {"tools": {"mode": "auto", "foreground_wait_seconds": 0.10}},
                },
            )
            scripted_model.call("docs_slow", {}, call_id="call-task")
            scripted_model.say("The task will continue")
            (lease,) = await claim(runtime, worker_id="worker-mcp", worker_build="test", limit=1)
            await asyncio.wait_for(execute(runtime, lease, AttemptControl()), 10)
            await asyncio.wait_for(runtime.executions.join(), 10)
            assert (await runs_kit.get_run(service, started["run"]["id"]))["status"] == "completed"
            (record,) = await runtime.executions.summarize(lease.thread_id)
            saved = await Store(runtime).get(lease.thread_id, record.execution_id)
            assert saved.record.foreground_released and saved.mcp_task.mcp_task_id == "task-original"
            assert calls == 1
            waiting = True
            execution_id = record.execution_id
            async with transaction(runtime.storage) as session:
                await session.execute(
                    update(ToolExecutionRow)
                    .where(ToolExecutionRow.id == record.execution_id)
                    .values(mcp_poll_at=func.clock_timestamp())
                )
            if scenario == "budget":
                budget = await create_budget(
                    service, scope="agent", agent_id=agent["id"], metric="tokens", limit_amount=1
                )
                assert budget.status_code == 201 and budget.json()["blocking"], budget.text
                before = polls
                assert await poll_mcp_tasks(replace(runtime), limit=1) == 1
                refused = await Store(runtime).get(lease.thread_id, record.execution_id)
                assert refused.record.status == "failed", refused.record.error
                assert polls == before and calls == 1
                continue
            with monkeypatch.context() as scenario_patch:
                if scenario == "scheduled":
                    original_binding = mcp_runtime._binding

                    async def unattended(*args, _orig=original_binding):
                        conn, headers, _ = await _orig(*args)
                        return conn, headers, True

                    scenario_patch.setattr(mcp_runtime, "_binding", unattended)
                assert await poll_mcp_tasks(replace(runtime), limit=1) == 1
                run_id = started["run"]["id"]
                if scenario != "scheduled":
                    listing = f"{service.api}/runs/{run_id}/mcp-inputs"
                    inputs = await service.client.get(listing)
                    assert inputs.status_code == 200, inputs.text
                    (request,) = inputs.json()
                    assert request["tool_call_id"] == "call-task" and request["server_id"] == connection["id"]
                    assert request["schema"]["required"] == ["name"]
                    endpoint = f"{service.api}/runs/{run_id}/mcp-inputs/{request['request_id']}/response"
                    invalid_response = await service.client.post(endpoint, json={"action": "accept", "content": {}})
                    assert invalid_response.status_code == 422 or invalid_response.status_code == 400
                    answer = {"action": "accept", "content": {"name": "Ada"}}
                    if scenario in {"rejected", "unconfirmed"}:
                        rejected = await service.client.post(endpoint, json=answer)
                        assert rejected.status_code == 503, rejected.text
                        assert (await service.client.get(listing)).json() == []
                        stored = await Store(runtime).get(lease.thread_id, record.execution_id)
                        assert stored.mcp_task is not None and not stored.mcp_task.answered_inputs
                        assert (stored.mcp_task.unconfirmed_input is not None) == (scenario == "unconfirmed")
                        if scenario == "unconfirmed":
                            assert await poll_mcp_tasks(replace(runtime), limit=1) == 1
                            assert (await service.client.get(listing)).json() == []
                            retry = await service.client.post(endpoint, json=answer)
                            assert retry.status_code == 409, retry.text
                            assert len(updates) == 1
                            async with transaction(runtime.storage) as session:
                                row = await session.get_one(ToolExecutionRow, record.execution_id)
                                state = McpTaskExecutionState.model_validate(row.mcp_task)
                                assert state.unconfirmed_input is not None
                                past = datetime.now(UTC) - timedelta(seconds=1)
                                delivery = state.unconfirmed_input.model_copy(update={"reconcile_until": past})
                                row.mcp_task = state.model_copy(update={"unconfirmed_input": delivery}).model_dump(
                                    mode="json"
                                )
                                row.mcp_poll_at = past
                        else:
                            prompt_message = "Choose again"
                        assert await poll_mcp_tasks(replace(runtime), limit=1) == 1
                        (fresh,) = (await service.client.get(listing)).json()
                        if scenario == "rejected":
                            assert fresh["message"] == prompt_message and fresh["request_id"] != request["request_id"]
                            stale = await service.client.post(endpoint, json=answer)
                            assert stale.status_code == 409, stale.text
                            endpoint = f"{listing}/{fresh['request_id']}/response"
                        assert len(updates) == 1
                    if scenario == "interrupted":

                        async def lose_publication(*args, **kwargs):
                            raise ServiceError("unavailable", "Input owner lost before publication")

                        async def lose_relinquish(*args):
                            pass

                        # Remote ACK arrived, but the input owner never publishes or relinquishes.
                        with monkeypatch.context() as crash:
                            crash.setattr(Store, "save", lose_publication)
                            crash.setattr(mcp_runtime, "relinquish_shell", lose_relinquish)
                            interrupted = await service.client.post(endpoint, json=answer)
                        assert interrupted.status_code == 503, interrupted.text
                        async with transaction(runtime.storage) as session:
                            row = await session.get_one(ToolExecutionRow, record.execution_id)
                            state = McpTaskExecutionState.model_validate(row.mcp_task)
                            assert state.unconfirmed_input is not None and not state.answered_inputs
                            row.lease_expires_at = row.created_at
                        assert updates == [{"name": answer}]
                    else:
                        replies = await asyncio.gather(*(service.client.post(endpoint, json=answer) for _ in range(2)))
                        assert sorted(reply.status_code for reply in replies) == [204, 409], [
                            reply.text for reply in replies
                        ]
                        assert updates == [{"name": answer}] * (1 if scenario == "answer" else 2)
                else:
                    assert updates == [{"name": {"action": "decline"}}]
                assert (await service.client.get(f"{service.api}/runs/{run_id}/mcp-inputs")).json() == []
                assert await poll_mcp_tasks(replace(runtime), limit=1) == 1
                completed = await Store(runtime).get(lease.thread_id, record.execution_id)
                assert completed.record.status == "succeeded", completed.record.error
                assert completed.result == "remote outcome" and calls == 1
                if scenario == "interrupted":
                    assert updates == [{"name": answer}]
                assert len(await _deliver(runtime)) == 1
                from a13n_service.runs.tables import RunRow

                async with transaction(runtime.storage) as session:
                    await session.execute(
                        update(RunRow)
                        .where(RunRow.thread_id == lease.thread_id, RunRow.status == "accepted")
                        .values(available_at=datetime.now(UTC) + timedelta(hours=1))
                    )


async def test_mcp_poll_bounds_parallel_claims_and_isolates_endpoint_failure(monkeypatch):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    from a13n_service.runs.tool_executions import mcp

    pending = iter(range(mcp._POLL_PARALLEL + 2))
    full, release = asyncio.Event(), asyncio.Event()
    started, released, saved = [], [], []
    active = peak = 0

    async def claim(_):
        task = next(pending, None)
        if task is not None:
            return task, SimpleNamespace(record=SimpleNamespace(execution_id=task, status="succeeded"))

    async def poll(_, lease, item):
        nonlocal active, peak
        assert mcp.ORIGIN.get() == lease == item.record.execution_id
        started.append(lease)
        active += 1
        peak = max(peak, active)
        try:
            if lease < mcp._POLL_PARALLEL:
                if len(started) == mcp._POLL_PARALLEL:
                    full.set()
                await release.wait()
            if lease == 0:
                raise RuntimeError("Endpoint failed")
            return item
        finally:
            active -= 1

    async def save(item, **_):
        saved.append(item.record.execution_id)

    async def relinquish(_, lease, execution_id):
        assert lease == execution_id and mcp.ORIGIN.get(None) is None
        released.append(execution_id)

    monkeypatch.setattr(mcp, "_claim", claim)
    monkeypatch.setattr(mcp, "_poll", poll)
    monkeypatch.setattr(mcp, "Store", Mock(return_value=SimpleNamespace(save=AsyncMock(side_effect=save))))
    monkeypatch.setattr(mcp, "relinquish_shell", relinquish)
    async with asyncio.TaskGroup() as group:
        task = group.create_task(mcp.poll_mcp_tasks(object(), limit=100))
        try:
            async with asyncio.timeout(2):
                await full.wait()
            assert sorted(started) == list(range(mcp._POLL_PARALLEL))
        finally:
            release.set()
    assert task.result() == peak + 2 and peak == mcp._POLL_PARALLEL
    assert sorted(released) == list(range(task.result()))
    assert sorted(saved) == list(range(1, task.result()))
