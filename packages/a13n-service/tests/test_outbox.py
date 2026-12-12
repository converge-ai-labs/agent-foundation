"""Shared delivery policies and settlement-based retention across kinds."""

import asyncio
from datetime import UTC, datetime, timedelta

import pytest
from a13n_service.infra import outbox
from a13n_service.infra.db import short_session, transaction
from a13n_service.infra.outbox import Delivery, OutboxRow, Policy, claim, enqueue, purge_settled, settle
from a13n_service.runs.backlog import BacklogReporter
from sqlalchemy import event, func, select, update

pytestmark = pytest.mark.anyio


async def test_retention_uses_settlement_and_never_purges_pending(runtime, tenant) -> None:  # type: ignore[no-untyped-def]
    current = datetime.now(UTC)
    ids = {}
    async with transaction(runtime.storage) as session:
        for name, kind, status, age in (
            ("old-success", "email", "delivered", 10),
            ("new-success", "email", "delivered", 0),
            ("old-dead", "email", "dead", 10),
            ("kept-dead", "email", "dead", 2),
            ("pending", "email", "pending", 100),
            ("override-keeps", "webhook", "delivered", 10),
        ):
            identity = enqueue(
                session,
                organization_id=tenant.organization_id,
                workspace_id=tenant.workspace_id,
                kind=kind,
                target={},
                payload={},
            )
            await session.flush()
            row = await session.get_one(OutboxRow, identity)
            row.created_at = current - timedelta(days=100)
            row.status = status
            row.settled_at = current - timedelta(days=age) if status != "pending" else None
            row.delivered_at = row.settled_at if status == "delivered" else None
            ids[name] = identity
    policies = {
        "email": Policy(delivered_retention_seconds=86400, dead_retention_seconds=7 * 86400),
        "webhook": Policy(delivered_retention_seconds=30 * 86400),
    }
    assert await purge_settled(runtime.storage, policies=policies, limit=1, budget_seconds=5) == 2
    async with short_session(runtime.storage) as session:
        remaining = set(await session.scalars(select(OutboxRow.id)))
    assert remaining == {value for name, value in ids.items() if name not in {"old-success", "old-dead"}}


async def test_each_kind_uses_its_own_attempt_and_concurrency_policy(runtime, tenant) -> None:  # type: ignore[no-untyped-def]
    async with transaction(runtime.storage) as session:
        for kind in ("email", "webhook"):
            for _ in range(3):
                enqueue(
                    session,
                    organization_id=tenant.organization_id,
                    workspace_id=tenant.workspace_id,
                    kind=kind,
                    target={},
                    payload={},
                )
    active = {"email": 0, "webhook": 0}
    peak = dict(active)
    entered, release = asyncio.Event(), asyncio.Event()

    async def fail(claimed) -> None:  # type: ignore[no-untyped-def]
        active[claimed.kind] += 1
        peak[claimed.kind] = max(peak[claimed.kind], active[claimed.kind])
        if active["email"] == 1 and active["webhook"] == 2:
            entered.set()
        try:
            await release.wait()
            raise ValueError("private detail")
        finally:
            active[claimed.kind] -= 1

    delivery = Delivery(
        runtime.storage,
        {"email": fail, "webhook": fail},
        owner="test",
        policies={
            "email": Policy(batch=1, parallel=1, max_attempts=1),
            "webhook": Policy(batch=2, parallel=2, max_attempts=2),
        },
    )
    task = asyncio.create_task(delivery())
    try:
        async with asyncio.timeout(2):
            await entered.wait()
        release.set()
        await task
    finally:
        release.set()
        await asyncio.gather(task, return_exceptions=True)
    assert peak == {"email": 1, "webhook": 2}
    async with short_session(runtime.storage) as session:
        attempted = list(await session.scalars(select(OutboxRow).where(OutboxRow.attempts > 0)))
        assert len(attempted) == 3
        assert {row.status for row in attempted if row.kind == "email"} == {"dead"}
        assert {row.status for row in attempted if row.kind == "webhook"} == {"pending"}
        assert {row.last_error for row in attempted} == {"ValueError"}


async def test_dead_at_enqueue_and_expired_final_claim_get_settlement_timestamps(runtime, tenant) -> None:  # type: ignore[no-untyped-def]
    async with transaction(runtime.storage) as session:
        dead = enqueue(
            session,
            organization_id=tenant.organization_id,
            workspace_id=tenant.workspace_id,
            kind="email",
            target={},
            payload={},
            dead="unusable",
        )
        pending = enqueue(
            session,
            organization_id=tenant.organization_id,
            workspace_id=tenant.workspace_id,
            kind="email",
            target={},
            payload={},
        )
    (first,) = await claim(runtime.storage, "email", owner="one", limit=1, lease_seconds=60, max_attempts=1)
    async with transaction(runtime.storage) as session:
        await session.execute(
            update(OutboxRow)
            .where(OutboxRow.id == pending)
            .values(lease_expires_at=func.clock_timestamp() - timedelta(seconds=1))
        )
    assert await claim(runtime.storage, "email", owner="two", limit=1, lease_seconds=60, max_attempts=1) == []
    async with transaction(runtime.storage) as session:
        assert not await settle(session, first, "delivered")
        for identity in (dead, pending):
            row = await session.get_one(OutboxRow, identity)
            assert row.status == "dead" and row.settled_at is not None


async def test_backlog_alert_requires_sustained_threshold_and_recovers(runtime, tenant, monkeypatch) -> None:  # type: ignore[no-untyped-def]
    from a13n_service.runs import backlog

    current = datetime.now(UTC)
    size = 2

    async def values(*args):  # type: ignore[no-untyped-def]
        return {"email": (size, 0)}

    async def now(session):  # type: ignore[no-untyped-def]
        return current

    monkeypatch.setattr(backlog, "report_backlog", values)
    monkeypatch.setattr(backlog, "now", now)
    reporter = BacklogReporter(runtime.storage, {"email": Policy(backlog_count=2, backlog_alert_seconds=300)})
    await reporter()
    assert not reporter.alerting
    current += timedelta(seconds=299)
    await reporter()
    assert not reporter.alerting
    current += timedelta(seconds=1)
    await reporter()
    assert reporter.alerting == {"email"}
    size = 0
    await reporter()
    assert not reporter.alerting and not reporter.since
    async with transaction(runtime.storage) as session:
        enqueue(
            session,
            organization_id=tenant.organization_id,
            workspace_id=tenant.workspace_id,
            kind="email",
            target={},
            payload={},
            dead="unusable",
        )
    await reporter()
    assert reporter.dead == {"email"}


@pytest.mark.parametrize("stage", ["claim", "handler"])
async def test_stopping_delivery_allows_inflight_io_to_finish_cancellation_cleanup(runtime, monkeypatch, stage) -> None:  # type: ignore[no-untyped-def]
    async with transaction(runtime.storage) as session:
        enqueue(session, organization_id=None, workspace_id=None, kind="email", target={}, payload={})
    entered, cleaned = asyncio.Event(), asyncio.Event()

    async def interrupted(*args, **kwargs):  # type: ignore[no-untyped-def]
        entered.set()
        try:
            await asyncio.Event().wait()
        finally:
            # Database drivers await their server-side query cancellation before unwinding.
            # A second cancellation here interrupts that cleanup and can corrupt a pipeline.
            await asyncio.sleep(0)
            cleaned.set()

    if stage == "claim":
        monkeypatch.setattr(outbox, "claim", interrupted)
    task = asyncio.create_task(
        Delivery(runtime.storage, {"email": interrupted}, owner="test", policies={"email": Policy()})()
    )
    try:
        async with asyncio.timeout(5):
            await entered.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
        assert cleaned.is_set()
    finally:
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)


async def test_a_delivery_deadline_allows_cleanup_and_schedules_a_retry(runtime) -> None:  # type: ignore[no-untyped-def]
    async with transaction(runtime.storage) as session:
        identity = enqueue(session, organization_id=None, workspace_id=None, kind="email", target={}, payload={})
    cleaned = asyncio.Event()

    async def interrupted(claimed):  # type: ignore[no-untyped-def]
        try:
            await asyncio.Event().wait()
        finally:
            await asyncio.sleep(0)
            cleaned.set()

    # Shorten only this test's clock; deployment settings retain their minimum lease.
    policy = Policy(batch=1).model_copy(update={"lease_seconds": 0.02})
    async with asyncio.timeout(5):
        await Delivery(runtime.storage, {"email": interrupted}, owner="test", policies={"email": policy})()
    assert cleaned.is_set()
    async with short_session(runtime.storage) as session:
        row = await session.get_one(OutboxRow, identity)
        assert (row.status, row.attempts, row.last_error) == ("pending", 1, "TimeoutError")
        assert row.lease_owner is None


@pytest.mark.parametrize("own_deadline", [True, False])
async def test_purge_budget_allows_cleanup_and_only_suppresses_its_own_timeout(
    runtime, monkeypatch, own_deadline
) -> None:  # type: ignore[no-untyped-def]
    cleaned = asyncio.Event()
    calls = 0

    async def batch(*args, **kwargs):  # type: ignore[no-untyped-def]
        nonlocal calls
        calls += 1
        if calls == 1:
            return 3
        try:
            if not own_deadline:
                raise TimeoutError("backend deadline")
            await asyncio.Event().wait()
        finally:
            await asyncio.sleep(0)
            cleaned.set()

    monkeypatch.setattr(outbox, "_purge_batch", batch)
    work = purge_settled(runtime.storage, policies={"email": Policy()}, limit=5, budget_seconds=0.02)
    async with asyncio.timeout(5):
        if own_deadline:
            assert await work == 3
        else:
            with pytest.raises(TimeoutError, match="backend deadline"):
                await work
    assert cleaned.is_set()


@pytest.mark.parametrize("sizes, expected", [([1, 1, 1], [2, 1]), ([40, 40, 1], [1, 2]), ([200, 1], [1, 1]), ([], [])])
async def test_batch_enqueue_bounds_rows_and_bytes_without_dropping_oversized_rows(
    runtime, tenant, monkeypatch, sizes, expected
) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setattr(outbox, "_BATCH_ROWS", 2)
    monkeypatch.setattr(outbox, "_BATCH_BYTES", 100)
    rows = [
        outbox.prepare(
            organization_id=tenant.organization_id,
            workspace_id=tenant.workspace_id,
            kind="webhook",
            target={},
            payload={"data": "x" * size},
        )
        for size in sizes
    ]
    statements = []

    def capture(connection, cursor, statement, parameters, context, executemany):
        if statement.startswith("INSERT INTO outbox"):
            assert context.execute_style.name != "EXECUTEMANY"
            statements.append(len(parameters) // 11)

    engine = runtime.storage.engine.sync_engine
    event.listen(engine, "before_cursor_execute", capture)
    try:
        async with transaction(runtime.storage) as session:
            await outbox.enqueue_batch(session, rows)
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    assert statements == expected
    async with short_session(runtime.storage) as session:
        stored = list(await session.scalars(select(OutboxRow)))
    assert {row.id: row.payload for row in stored} == {row.id: row.payload for row in rows}


async def test_idle_multi_kind_delivery_uses_one_read_and_settlement_uses_one_update(runtime, tenant) -> None:  # type: ignore[no-untyped-def]
    statements: list[str] = []
    engine = runtime.storage.engine.sync_engine

    def capture(connection, cursor, statement, parameters, context, executemany) -> None:  # type: ignore[no-untyped-def]
        statements.append(statement)

    handlers = {kind: (lambda claimed: asyncio.sleep(0)) for kind in runtime.settings.outbox.policies}
    delivery = Delivery(runtime.storage, handlers, owner="idle-test", policies=runtime.settings.outbox.policies)
    event.listen(engine, "before_cursor_execute", capture)
    try:
        await delivery()
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    assert len(statements) == 1
    assert "FOR UPDATE" not in statements[0]

    async with transaction(runtime.storage) as session:
        identity = enqueue(
            session,
            organization_id=tenant.organization_id,
            workspace_id=tenant.workspace_id,
            kind="email",
            target={},
            payload={},
        )
    (claimed,) = await claim(runtime.storage, "email", owner="settler", limit=1, lease_seconds=60, max_attempts=3)
    statements.clear()
    event.listen(engine, "before_cursor_execute", capture)
    try:
        async with transaction(runtime.storage) as session:
            assert await settle(session, claimed, "delivered")
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    assert len(statements) == 1 and statements[0].startswith("UPDATE outbox SET")
    async with short_session(runtime.storage) as session:
        row = await session.get_one(OutboxRow, identity)
        assert row.status == "delivered" and row.delivered_at is not None and row.settled_at is not None


async def test_delivery_probes_only_due_kinds_when_retries_are_backed_up(runtime, tenant) -> None:  # type: ignore[no-untyped-def]
    rows = [
        outbox.prepare(
            organization_id=tenant.organization_id,
            workspace_id=tenant.workspace_id,
            kind="webhook",
            target={},
            payload={},
        )
        for _ in range(512)
    ]
    async with transaction(runtime.storage) as session:
        await outbox.enqueue_batch(session, rows)
        await session.execute(
            update(OutboxRow)
            .where(OutboxRow.kind == "webhook")
            .values(attempts=1, available_at=func.now() + timedelta(days=1))
        )
        due_id = enqueue(
            session,
            organization_id=tenant.organization_id,
            workspace_id=tenant.workspace_id,
            kind="email",
            target={},
            payload={},
        )

    delivered: list[str] = []

    async def deliver(claimed: outbox.Claim) -> None:
        delivered.append(claimed.id)
        async with transaction(runtime.storage) as session:
            assert await settle(session, claimed, "delivered")

    probes = []
    engine = runtime.storage.engine.sync_engine

    def capture(connection, cursor, statement, parameters, context, executemany):
        if statement.startswith("SELECT EXISTS"):
            probes.append((statement, parameters))
        assert not ("FOR UPDATE" in statement and isinstance(parameters, dict) and "webhook" in parameters.values())

    event.listen(engine, "before_cursor_execute", capture)
    try:
        await Delivery(
            runtime.storage,
            {"webhook": deliver, "email": deliver},
            owner="test",
            policies=runtime.settings.outbox.policies,
        )()
    finally:
        event.remove(engine, "before_cursor_execute", capture)
    assert delivered == [due_id]
    [(statement, parameters)] = probes
    async with short_session(runtime.storage) as session:
        connection = await session.connection()
        await connection.exec_driver_sql("ANALYZE outbox")
        plan = (await connection.exec_driver_sql(f"EXPLAIN (COSTS OFF) {statement}", parameters)).scalars().all()
    assert any("ix_outbox_due" in line for line in plan), plan
    assert any("Index Cond:" in line and "available_at <= statement_timestamp()" in line for line in plan), plan


async def test_kind_sweeps_keep_polling_tools_while_a_webhook_is_blocked(runtime, tenant, monkeypatch):
    from contextlib import suppress
    from dataclasses import replace

    from a13n_service import distribution
    from a13n_service.infra.sweeps import run_sweeps

    async def enqueue_kind(kind):
        async with transaction(runtime.storage) as session:
            return enqueue(
                session,
                organization_id=tenant.organization_id,
                workspace_id=tenant.workspace_id,
                kind=kind,
                target={},
                payload={},
            )

    started, tool_done, claim_failed = asyncio.Event(), asyncio.Event(), asyncio.Event()
    webhook_id = await enqueue_kind("webhook")
    claimed = []

    async def webhook(item):
        assert item.id == webhook_id
        started.set()
        await asyncio.Future()

    async def tool(item):
        claimed.append(item.id)
        async with transaction(runtime.storage) as session:
            assert await settle(session, item, "delivered")
        tool_done.set()

    async def claim_kind(storage, kind, **kwargs):
        if kind == "child_result":
            await started.wait()
            claim_failed.set()
            raise RuntimeError("Claim failed for one kind")
        return await claim(storage, kind, **kwargs)

    monkeypatch.setattr(distribution, "WebhookSender", lambda *args, **kwargs: webhook)
    monkeypatch.setattr(distribution, "tool_results", lambda _: tool)
    monkeypatch.setattr(outbox, "claim", claim_kind)
    control = runtime.settings.control.model_copy(update={"scan_seconds": 0.01})
    runtime = replace(runtime, settings=runtime.settings.model_copy(update={"control": control}))
    kinds = ["webhook", "tool_result", "child_result"]
    sweeps = [distribution._deliver_outbox(runtime, kind=kind) for kind in kinds]
    supervisor = asyncio.create_task(run_sweeps(sweeps))
    try:
        async with asyncio.timeout(4):
            await claim_failed.wait()
            for _ in range(2):
                tool_done.clear()
                tool_id = await enqueue_kind("tool_result")
                await tool_done.wait()
                assert claimed[-1] == tool_id
        async with short_session(runtime.storage) as session:
            assert (await session.get_one(OutboxRow, webhook_id)).status == "pending"
            assert (await session.get_one(OutboxRow, tool_id)).status == "delivered"
    finally:
        supervisor.cancel()
        with suppress(asyncio.CancelledError):
            await supervisor
