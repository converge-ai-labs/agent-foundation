"""Worker shutdown and lease supervision use the Harness executor, including bounded process exit."""

import asyncio
from dataclasses import replace
from types import SimpleNamespace

import pytest
from a13n_service.infra import outbox
from a13n_service.runs import worker as worker_module
from a13n_service.runs.attempts import AttemptControl
from a13n_service.runs.claim import claim
from a13n_service.runs.execute import execute
from a13n_service.runs.tool_executions import authority
from a13n_service.runs.tool_executions.delivery import tool_results
from a13n_service.runs.tool_executions.store import ORIGIN
from a13n_service.runs.worker import Worker

pytestmark = pytest.mark.anyio


async def test_idle_tool_heartbeat_needs_no_database(runtime, monkeypatch):
    def unavailable(*args):
        pytest.fail("An idle tool heartbeat must not acquire a database connection")

    monkeypatch.setattr(authority, "transaction", unavailable)
    assert not runtime.executions.active
    assert await authority.heartbeat(runtime, "worker-idle") == ((), set())


async def _setup(service, scripted_model, runs_kit, *, grace=0.01, lease_seconds=30):
    await runs_kit.pause_sweeps(service)
    agent = await runs_kit.create_agent(service, scripted_model)
    started = await runs_kit.start_thread(service, agent, "work")
    (lease,) = await claim(service.runtime, worker_id="worker-a", worker_build="test", limit=1)
    settings = service.runtime.settings
    runtime = replace(
        service.runtime,
        settings=settings.model_copy(
            update={
                "worker": settings.worker.model_copy(
                    update={"authority_seconds": 0.01, "lease_seconds": lease_seconds}
                ),
                "tool_executions": settings.tool_executions.model_copy(
                    update={
                        "shutdown_grace_seconds": grace,
                        "finalization_seconds": 2,
                    }
                ),
            }
        ),
    )
    return runtime, lease, started


async def _admit(runtime, lease, operation, *, release=None, call_id="call-original"):
    token = ORIGIN.set(lease)
    try:
        record = runtime.executions.admit(
            operation,
            thread_id=lease.thread_id,
            run_id="harness-original",
            tool_call_id=call_id,
            tool_name="slow_tool",
            release=release,
        )
        await runtime.executions.release_foreground(lease.thread_id, record.execution_id)
        return record
    finally:
        ORIGIN.reset(token)


@pytest.mark.parametrize("natural", [True, False])
async def test_shutdown_keeps_heartbeat_and_publishes_before_closing(
    service, scripted_model, runs_kit, monkeypatch, natural
):
    runtime, lease, _ = await _setup(service, scripted_model, runs_kit, grace=2 if natural else 0.01)
    entered, finish = asyncio.Event(), asyncio.Event()
    cleanup_started, cleanup = asyncio.Event(), asyncio.Event()

    async def operation():
        entered.set()
        await finish.wait()
        return "finished naturally"

    async def release():
        cleanup_started.set()
        await cleanup.wait()

    record = await _admit(runtime, lease, operation, release=release)
    await asyncio.wait_for(entered.wait(), 5)
    scripted_model.say("The original Run finishes first")
    await execute(runtime, lease, AttemptControl())
    worker = Worker(runtime, execute)
    worker.id = lease.worker_id
    if natural:
        stop_admission = runtime.executions.stop_admission

        def finish_after_admission_closes():
            stop_admission()
            assert worker.stopping
            finish.set()

        # Release the invocation at the actual gate, without racing the worker's grace timer.
        monkeypatch.setattr(runtime.executions, "stop_admission", finish_after_admission_closes)
    supervisor = asyncio.create_task(worker._supervise())
    draining = asyncio.create_task(worker._drain())
    try:
        await asyncio.wait_for(cleanup_started.wait(), 5)
        assert runtime.executions.active and not draining.done()
        cleanup.set()
        await asyncio.wait_for(draining, 5)
        result = await runtime.executions.result(lease.thread_id, record.execution_id)
        assert result.record.status == ("succeeded" if natural else "cancelled")
        if natural:
            assert result.result == "finished naturally"
        else:
            assert "Worker shutdown" in result.record.error
        # Publication survives the worker. A control process delivers and admits a successor normally.
        claims = await outbox.claim(
            runtime.storage, "tool_result", owner="control", limit=10, lease_seconds=60, max_attempts=12
        )
        assert len(claims) == 1
        await tool_results(service.runtime)(claims[0])
        (successor,) = await claim(service.runtime, worker_id="worker-b", worker_build="test", limit=1)
        assert successor.thread_id == lease.thread_id
    finally:
        finish.set()
        cleanup.set()
        supervisor.cancel()
        await asyncio.gather(supervisor, draining, return_exceptions=True)
        await runtime.executions.close()


async def test_failed_heartbeat_cancels_locally_once_without_waiting_for_database(
    service,
    scripted_model,
    runs_kit,
    monkeypatch,
):
    runtime, lease, _ = await _setup(service, scripted_model, runs_kit)
    entered, cancelled, cleanup = asyncio.Event(), asyncio.Event(), asyncio.Event()
    cancellations = 0

    async def operation():
        nonlocal cancellations
        entered.set()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancellations += 1
            cancelled.set()
            await cleanup.wait()
            raise

    async def hanging_heartbeat(*args):
        await asyncio.Event().wait()

    async def forbidden_cancel(*args):
        pytest.fail("Local lease cancellation must not call the database-backed cancel operation")

    record = await _admit(runtime, lease, operation)
    await asyncio.wait_for(entered.wait(), 5)
    monkeypatch.setattr(worker_module, "heartbeat", hanging_heartbeat)
    monkeypatch.setattr(runtime.executions, "cancel", forbidden_cancel)
    repeated = asyncio.Event()
    original_cancel = runtime.executions.request_cancellation
    requests = 0

    def request_cancellation(*args, **kwargs):
        nonlocal requests
        original_cancel(*args, **kwargs)
        requests += 1
        if requests >= 3:
            repeated.set()

    monkeypatch.setattr(runtime.executions, "request_cancellation", request_cancellation)
    # Start at the renewal threshold without squeezing cleanup/publication into a 0.2-second window.
    runtime.executions.lease_deadlines[record.execution_id] = (
        asyncio.get_running_loop().time() + runtime.settings.worker.lease_seconds / 3
    )
    supervisor = asyncio.create_task(Worker(runtime, execute)._supervise())
    try:
        await asyncio.wait_for(cancelled.wait(), 2)
        # Repeated failed heartbeats must leave cancellation cleanup intact.
        await asyncio.wait_for(repeated.wait(), 5)
        assert cancellations == 1 and runtime.executions.active
        cleanup.set()
        await runtime.executions.join()
        result = await runtime.executions.result(lease.thread_id, record.execution_id)
        assert result is not None and result.record.status == "cancelled"
        assert not runtime.executions.active
    finally:
        cleanup.set()
        supervisor.cancel()
        await asyncio.gather(supervisor, return_exceptions=True)
        await runtime.executions.close()


class _ForcedExit(BaseException):
    def __init__(self, code: int) -> None:
        super().__init__(code)
        self.code = code


@pytest.mark.parametrize("cause", ["shutdown", "lease_loss"])
async def test_uncooperative_tool_cannot_extend_worker_process_shutdown(cause, monkeypatch, caplog):
    from a13n_harness.tool_execution import ToolExecutionRuntime

    def force_exit(code: int) -> None:
        raise _ForcedExit(code)

    monkeypatch.setattr(worker_module.os, "_exit", force_exit)
    entered = asyncio.Event()
    release = asyncio.Event()

    async def operation():
        entered.set()
        while not release.is_set():
            try:
                await release.wait()
            except asyncio.CancelledError:
                pass

    executions = ToolExecutionRuntime()
    record = executions.admit(operation, thread_id="thread", run_id="run", tool_call_id="call", tool_name="stuck")
    executions.lease_deadlines = {record.execution_id: asyncio.get_running_loop().time() + 0.15}
    await entered.wait()
    runtime = SimpleNamespace(
        executions=executions,
        realtime_bridge=None,
        settings=SimpleNamespace(
            worker=SimpleNamespace(slots=1, drain_seconds=0, authority_seconds=0.01, lease_seconds=0.15),
            tool_executions=SimpleNamespace(shutdown_grace_seconds=0.01, finalization_seconds=0.01),
        ),
    )
    worker = Worker(runtime, None)
    try:
        with pytest.raises(_ForcedExit) as exited:
            if cause != "shutdown":

                async def heartbeat(*args):
                    if cause == "lease_loss":
                        raise ConnectionError("unavailable")
                    return (), {"other-execution"} if cause == "other_renewed" else set()

                monkeypatch.setattr(worker_module, "heartbeat", heartbeat)
                await worker._supervise_executions()
            else:
                await worker._drain()
        assert exited.value.code == 1
        assert any("forcing process exit" in rec.getMessage() for rec in caplog.records)
    finally:
        release.set()
        await executions.close()


async def test_closed_tool_admission_exits_worker_with_all_slots_busy(monkeypatch, caplog):
    from unittest.mock import AsyncMock

    from a13n_harness.tool_execution import ToolExecutionRuntime
    from sqlalchemy.engine import make_url

    def force_exit(code: int) -> None:
        raise _ForcedExit(code)

    async def idle(*args):
        await asyncio.Event().wait()

    async def heartbeat(*args):
        return (), set()

    monkeypatch.setattr(worker_module.os, "_exit", force_exit)
    monkeypatch.setattr(worker_module, "heartbeat", heartbeat)
    executions = ToolExecutionRuntime()
    executions.routing = SimpleNamespace(run=idle)
    executions.output = SimpleNamespace(run=idle)
    executions.recover = idle
    executions.lease_deadlines = {}
    runtime = SimpleNamespace(
        executions=executions,
        realtime_bridge=None,
        settings=SimpleNamespace(
            worker=SimpleNamespace(
                slots=1, drain_seconds=0, authority_seconds=0.01, lease_seconds=30, scan_seconds=0.01
            ),
            tool_executions=SimpleNamespace(shutdown_grace_seconds=0.01, finalization_seconds=0.01),
            redis=SimpleNamespace(timeout=0.1),
        ),
        storage=SimpleNamespace(engine=SimpleNamespace(url=make_url("postgresql://localhost/test"))),
        redis=SimpleNamespace(eval=AsyncMock(return_value=1), zrem=AsyncMock()),
    )
    worker = Worker(runtime, None)
    worker.free = 0
    asyncio.get_running_loop().call_later(0.03, executions.stop_admission)
    with pytest.raises(BaseExceptionGroup) as exited:
        await worker.run()
    assert len(exited.value.exceptions) == 1
    assert isinstance(exited.value.exceptions[0], _ForcedExit) and exited.value.exceptions[0].code == 1
    assert any("forcing process exit after drain" in rec.getMessage() for rec in caplog.records)


@pytest.mark.parametrize("cause", ["supervisor", "shutdown"])
async def test_worker_fatal_boundary_preserves_normal_shutdown(cause, monkeypatch, caplog):
    from unittest.mock import AsyncMock

    from a13n_harness.tool_execution import ToolExecutionRuntime
    from sqlalchemy.engine import make_url

    def force_exit(code: int) -> None:
        raise _ForcedExit(code)

    monkeypatch.setattr(worker_module.os, "_exit", force_exit)
    entered = asyncio.Event()
    drained = asyncio.Event()

    async def idle(*args):
        entered.set()
        await asyncio.Event().wait()

    async def fail(*args):
        await entered.wait()
        raise RuntimeError("injected worker failure")

    executions = ToolExecutionRuntime()
    executions.recover = idle
    executions.routing = SimpleNamespace(run=fail if cause == "routing" else idle)
    executions.output = SimpleNamespace(run=fail if cause == "output" else idle)
    runtime = SimpleNamespace(
        executions=executions,
        realtime_bridge=None,
        settings=SimpleNamespace(
            worker=SimpleNamespace(
                slots=1, drain_seconds=0, authority_seconds=0.01, lease_seconds=30, scan_seconds=0.01
            ),
            tool_executions=SimpleNamespace(shutdown_grace_seconds=0.01, finalization_seconds=0.01),
            redis=SimpleNamespace(timeout=0.1),
        ),
        storage=SimpleNamespace(engine=SimpleNamespace(url=make_url("postgresql://localhost/test"))),
        redis=SimpleNamespace(eval=AsyncMock(return_value=1), zrem=AsyncMock()),
    )
    worker = Worker(runtime, None)
    worker.free = 0
    worker._supervise = fail if cause == "supervisor" else idle
    original = worker._drain

    async def drain():
        if cause == "drain":
            raise RuntimeError("injected drain failure")
        await original()
        drained.set()

    worker._drain = drain
    task = asyncio.create_task(worker.run())
    await entered.wait()
    if cause in {"drain", "shutdown"}:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert drained.is_set() and not executions.accepting
        assert not any("Worker failed; forcing process exit" in rec.getMessage() for rec in caplog.records)
    else:
        with pytest.raises(_ForcedExit) as exited:
            await task
        assert exited.value.code == 1
        assert any("Worker failed; forcing process exit" in rec.getMessage() for rec in caplog.records)


async def test_tool_heartbeat_skips_row_locks_when_not_due_and_uses_supervisor_pool(
    service, scripted_model, runs_kit
) -> None:
    from a13n_service.app import open_storage
    from a13n_service.infra.db import short_session
    from a13n_service.runs.tables import ToolExecutionRow
    from sqlalchemy import event

    await runs_kit.pause_sweeps(service)
    resumed = await runs_kit.large_resume(service, scripted_model)
    runtime = service.runtime
    (lease,) = await claim(runtime, worker_id="worker-a", worker_build="test", limit=1)
    assert lease.run_id == resumed["id"]
    supervisor_storage = open_storage(runtime.settings.database.model_copy(update={"pool_size": 2}))
    runtime = replace(runtime, supervisor_storage=supervisor_storage)
    entered, finish = asyncio.Event(), asyncio.Event()

    async def operation() -> str:
        entered.set()
        await finish.wait()
        return "done"

    primary_sql: list[str] = []
    supervisor_sql: list[str] = []

    def record_primary(connection, cursor, statement, parameters, context, executemany) -> None:  # type: ignore[no-untyped-def]
        primary_sql.append(statement)

    def record_supervisor(connection, cursor, statement, parameters, context, executemany) -> None:  # type: ignore[no-untyped-def]
        supervisor_sql.append(statement)

    record = await _admit(runtime, lease, operation)
    try:
        await asyncio.wait_for(entered.wait(), 5)
        async with short_session(runtime.storage) as session:
            initial_expiry = (await session.get_one(ToolExecutionRow, record.execution_id)).lease_expires_at
        event.listen(runtime.storage.engine.sync_engine, "before_cursor_execute", record_primary)
        event.listen(supervisor_storage.engine.sync_engine, "before_cursor_execute", record_supervisor)
        try:
            cancellations, renewed = await authority.heartbeat(runtime, lease.worker_id, set())
            assert (cancellations, renewed) == ((), set())
            assert primary_sql == []
            assert supervisor_sql and all("FOR UPDATE" not in sql for sql in supervisor_sql)
            [run_select] = [sql for sql in supervisor_sql if "\nFROM runs " in sql]
            assert set(run_select.removeprefix("SELECT ").split("\nFROM runs", 1)[0].strip().split(", ")) == {
                "runs.id",
                "runs.organization_id",
                "runs.workspace_id",
                "runs.principal_id",
                "runs.authority",
                "runs.cancel_requested_at",
            }
            async with short_session(runtime.storage) as session:
                assert (await session.get_one(ToolExecutionRow, record.execution_id)).lease_expires_at == initial_expiry

            primary_sql.clear()
            supervisor_sql.clear()
            cancellations, renewed = await authority.heartbeat(runtime, lease.worker_id, {record.execution_id})
            assert cancellations == () and renewed == {record.execution_id}
            assert primary_sql == []
            assert any("FOR UPDATE" in sql for sql in supervisor_sql)
        finally:
            event.remove(runtime.storage.engine.sync_engine, "before_cursor_execute", record_primary)
            event.remove(supervisor_storage.engine.sync_engine, "before_cursor_execute", record_supervisor)
    finally:
        finish.set()
        await runtime.executions.close()
        await supervisor_storage.close()


async def test_tool_heartbeat_renews_published_shell_during_cleanup(service, scripted_model, runs_kit):
    from a13n_harness.environment.process_recovery import EnvdProcessState, ShellExecutionState
    from a13n_harness.environment.retention import EnvironmentOutputPolicy
    from a13n_service.infra.db import now, transaction
    from a13n_service.runs.tables import RunRow, ToolExecutionRow

    runtime, lease, _ = await _setup(service, scripted_model, runs_kit)
    published, finish = asyncio.Event(), asyncio.Event()

    async def operation() -> str:
        await runtime.executions.checkpoint_shell(
            ShellExecutionState(
                mount_name="primary",
                process=EnvdProcessState(
                    device_id="dev-original",
                    session_id="ses-original",
                    generation=1,
                    start_operation_id="op-original",
                    output_policy=EnvironmentOutputPolicy(
                        max_inline_bytes=1024, max_output_bytes=4096, overflow="retain"
                    ),
                ),
            )
        )
        # The native process manager publishes captured output before releasing native records.
        await runtime.executions.publish_shell_result("captured output")
        published.set()
        await finish.wait()
        return "captured output"

    try:
        record = await _admit(runtime, lease, operation)
        await asyncio.wait_for(published.wait(), 5)
        due = {record.execution_id}
        assert runtime.executions.active
        async with transaction(runtime.storage) as session:
            row = await session.get_one(ToolExecutionRow, record.execution_id)
            before, completed = row.lease_expires_at, row.completed_at
            assert before is not None and completed is not None
            # Cancellation of the origin does not reclassify the saved result or its cleanup.
            (await session.get_one(RunRow, lease.run_id)).cancel_requested_at = await now(session)

        assert await authority.heartbeat(runtime, lease.worker_id, set()) == ((), set())
        assert await authority.heartbeat(runtime, "another-worker", due) == ((), set())
        assert await authority.heartbeat(runtime, lease.worker_id, due) == ((), due)
        async with transaction(runtime.storage) as session:
            row = await session.get_one(ToolExecutionRow, record.execution_id)
            assert row.lease_expires_at > before
            assert row.completed_at == completed and row.cancel_requested_at is None

        finish.set()
        await runtime.executions.join()
        assert await authority.heartbeat(runtime, lease.worker_id, due) == ((), set())
    finally:
        finish.set()
        await runtime.executions.close()


async def test_tool_heartbeat_renews_unlocked_sibling_then_retries_skipped_row(service, scripted_model, runs_kit):
    from a13n_service.infra.db import transaction
    from a13n_service.runs.tables import ToolExecutionRow

    runtime, lease, _ = await _setup(service, scripted_model, runs_kit)
    started = asyncio.Queue()
    finish = asyncio.Event()

    async def operation() -> str:
        started.put_nowait(None)
        await finish.wait()
        return "done"

    try:
        first = await _admit(runtime, lease, operation, call_id="call-first")
        second = await _admit(runtime, lease, operation, call_id="call-second")
        await asyncio.wait_for(started.get(), 5)
        await asyncio.wait_for(started.get(), 5)
        due = {first.execution_id, second.execution_id}
        async with transaction(runtime.storage) as session:
            await session.get_one(ToolExecutionRow, first.execution_id, with_for_update=True)
            async with asyncio.timeout(2):
                assert await authority.heartbeat(runtime, lease.worker_id, due) == ((), {second.execution_id})
        assert await authority.heartbeat(runtime, lease.worker_id, {first.execution_id}) == ((), {first.execution_id})
    finally:
        finish.set()
        await runtime.executions.close()


@pytest.mark.parametrize("blocked", ["heartbeat", "renew"])
async def test_authority_loops_overlap_without_sharing_a_deadline(runtime, monkeypatch, blocked):
    from contextlib import suppress

    from a13n_service.runs.worker import _Running

    worker = Worker(runtime, execute)
    interval = 0.3
    settings = runtime.settings.model_copy(
        update={"worker": runtime.settings.worker.model_copy(update={"authority_seconds": interval})}
    )
    worker.runtime = replace(runtime, settings=settings)
    loop = asyncio.get_running_loop()
    sent = loop.time()
    deadline = sent + 5
    attempt = SimpleNamespace(attempt_id="attempt")
    control = SimpleNamespace(deadline=deadline, renewal_missed=lambda: False)
    worker.running[attempt.attempt_id] = _Running(attempt, control, asyncio.current_task())
    entered = {name: asyncio.Event() for name in ("heartbeat", "renew")}
    expired = asyncio.Event()

    async def ticks():
        yield sent
        await asyncio.Future()

    async def wash(name):
        entered[name].set()
        if name == blocked:
            try:
                await asyncio.Future()
            finally:
                expired.set()

    async def heartbeat(*_):
        await wash("heartbeat")
        return (), set()

    async def renew(storage, access, attempts, **kwargs):
        assert storage is (runtime.supervisor_storage or runtime.storage)
        assert attempts == [attempt] and kwargs["extend"] == {"attempt"}
        await wash("renew")
        return {}, {"attempt"}

    monkeypatch.setattr(worker, "_authority_ticks", ticks)
    monkeypatch.setattr(worker_module, "heartbeat", heartbeat)
    monkeypatch.setattr(worker_module, "renew", renew)
    supervisor = asyncio.create_task(worker._supervise())
    try:
        async with asyncio.timeout(2):
            await asyncio.gather(*(event.wait() for event in entered.values()))
            assert not expired.is_set()
            await expired.wait()
        assert control.deadline == (sent + settings.worker.lease_seconds if blocked == "heartbeat" else deadline)
    finally:
        supervisor.cancel()
        with suppress(asyncio.CancelledError):
            await supervisor


async def test_periodic_budget_keeps_tool_result_pending_until_limit_is_raised(service, scripted_model, runs_kit):
    from a13n_service.runs.accept import ThreadAdvancer

    from .test_budgets import create_budget, path, tagged

    runtime, lease, _ = await _setup(service, scripted_model, runs_kit)
    finish = asyncio.Event()

    async def operation():
        await finish.wait()
        return "Background tool result"

    try:
        await _admit(runtime, lease, operation)
        scripted_model.say("The original Run finishes first")
        await execute(runtime, lease, AttemptControl())
        policy = await create_budget(service, metric="tokens", limit_amount=1)
        assert policy.status_code == 201 and policy.json()["blocking"], policy.text
        finish.set()
        async with asyncio.timeout(5):
            while not (
                claims := await outbox.claim(
                    runtime.storage, "tool_result", owner="control", limit=10, lease_seconds=60, max_attempts=12
                )
            ):
                await asyncio.sleep(0.01)
        [result] = claims
        await tool_results(service.runtime)(result)
        advance = ThreadAdvancer(service.runtime, batch=25)
        await advance()
        [entry] = [item for item in await runs_kit.inbox(service, lease.thread_id) if item["kind"] == "tool_result"]
        assert entry["status"] == "pending"
        raised = await service.client.patch(
            path(service, policy.json()), json={"limit_amount": 10000}, headers=tagged(policy)
        )
        assert raised.status_code == 200 and not raised.json()["blocking"], raised.text
        await advance()
        [continued] = [item for item in await runs_kit.inbox(service, lease.thread_id) if item["kind"] == "tool_result"]
        assert continued["id"] == entry["id"] and continued["status"] == "assigned"
    finally:
        finish.set()
        await runtime.executions.close()
