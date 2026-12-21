"""Periodic budget invariants exercised against the production API, triggers and PostgreSQL locks."""

import asyncio
from datetime import datetime
from decimal import Decimal
from importlib import import_module

import pytest
from a13n_harness.usage import BoundedRequestUsage
from a13n_service.distribution import OSS
from a13n_service.infra.db import short_session, transaction
from a13n_service.resources.budgets.tables import BudgetRow
from a13n_service.runs.accept import ThreadAdvancer
from a13n_service.runs.budgets.sweeps import evaluate_budgets
from a13n_service.runs.budgets.tables import BudgetAlertRow, BudgetUsageRow
from a13n_service.runs.claim import claim
from a13n_service.runs.tables import AttemptRow, ModelDispatchRow, RunRow, UsageRecordRow
from a13n_service.runs.usage import UsageReport, ingest, ingest_delta, ingest_late
from sqlalchemy import func, insert, select, text
from sqlalchemy.exc import IntegrityError

from .conftest import domain_http, fresh_key, if_match, message
from .test_schedule_webhooks import deliveries, subscribe
from .test_usage_deltas import delta

pytestmark = pytest.mark.anyio


@pytest.fixture
async def service(runtime):
    async with domain_http(runtime, *OSS.routers) as served:
        yield served


async def create_budget(service, **changes):
    return await service.client.post(
        f"{service.api}/budgets",
        json={
            "scope": "workspace",
            "metric": "usd",
            "period": "day",
            "limit_amount": "100",
            "mode": "block",
            **changes,
        },
    )


def path(service, budget):
    return f"{service.api}/budgets/{budget['id']}"


def tagged(response):
    return {"If-Match": response.headers["etag"]}


async def make_run(service, scripted_model, runs_kit):
    agent = await runs_kit.create_agent(service, scripted_model)
    start = await runs_kit.start_thread(service, agent, "test")
    [lease] = await claim(service.runtime, worker_id="test", worker_build="test", limit=1)
    return agent, start, lease


def usage(owner, tokens, sequence=1, *, cost=None):
    item = delta(owner, tokens, sequence)
    record = item.records[0].model_copy(update={"request_usage": BoundedRequestUsage(input_tokens=tokens, cost=cost)})
    return item.model_copy(update={"records": (record,)})


async def test_crud_if_match_schedule_and_audit(service):
    response = await create_budget(service, period="month", timezone="Asia/Shanghai", warning_percent=None)
    assert response.status_code == 201, response.text
    budget = response.json()
    assert budget["id"].startswith("bgt_")
    assert budget["reset_day"] == 1 and budget["warning_percent"] is None
    assert budget["state"] == "normal" and not budget["blocking"]
    endpoint = path(service, budget)
    assert (await service.client.get(endpoint)).headers["etag"] == response.headers["etag"]
    assert (await service.client.patch(endpoint, json={"limit_amount": "200"})).status_code == 428
    assert (await service.client.patch(endpoint, json={"scope": "agent"}, headers=tagged(response))).status_code == 400
    assert (await create_budget(service, period="month")).status_code == 409
    bad_zone = await service.client.patch(endpoint, json={"timezone": "Nowhere/Fiction"}, headers=tagged(response))
    assert bad_zone.status_code == 400 and bad_zone.json()["error"]["details"]["fields"][0]["field"] == "timezone"
    edited = await service.client.patch(endpoint, json={"period": "day", "reset_hour": 16}, headers=tagged(response))
    assert edited.status_code == 200, edited.text
    assert edited.json()["reset_day"] is None and edited.json()["reset_hour"] == 16
    assert edited.headers["etag"] != response.headers["etag"]
    assert (await service.client.delete(endpoint, headers=tagged(response))).status_code == 412
    assert (await service.client.delete(endpoint, headers=tagged(edited))).status_code == 204
    assert (await service.client.get(endpoint)).status_code == 404
    async with short_session(service.runtime.storage) as session:
        events = (
            (
                await session.execute(
                    text("SELECT action FROM audit_events WHERE target_id = :id ORDER BY occurred_at"),
                    {"id": budget["id"]},
                )
            )
            .scalars()
            .all()
        )
        assert events == ["budget.create", "budget.update", "budget.delete"]


@pytest.mark.parametrize(
    ("period", "zone", "day", "hour", "instant", "start", "end"),
    [
        (
            "month",
            "Asia/Shanghai",
            7,
            9,
            "2026-04-07T00:59:59+00:00",
            "2026-03-07T01:00:00+00:00",
            "2026-04-07T01:00:00+00:00",
        ),
        (
            "month",
            "Asia/Shanghai",
            7,
            9,
            "2026-04-07T01:00:00+00:00",
            "2026-04-07T01:00:00+00:00",
            "2026-05-07T01:00:00+00:00",
        ),
        (
            "day",
            "Pacific/Apia",
            None,
            2,
            "2011-12-30T11:00:00+00:00",
            "2011-12-29T12:00:00+00:00",
            "2011-12-30T12:00:00+00:00",
        ),
        (
            "day",
            "America/New_York",
            None,
            2,
            "2026-03-08T07:00:00+00:00",
            "2026-03-08T07:00:00+00:00",
            "2026-03-09T06:00:00+00:00",
        ),
        (
            "day",
            "America/New_York",
            None,
            1,
            "2026-11-01T05:30:00+00:00",
            "2026-10-31T05:00:00+00:00",
            "2026-11-01T06:00:00+00:00",
        ),
        (
            "day",
            "America/New_York",
            None,
            1,
            "2026-11-01T06:00:00+00:00",
            "2026-11-01T06:00:00+00:00",
            "2026-11-02T06:00:00+00:00",
        ),
    ],
)
async def test_bounds_use_instants_across_offset_changes(runtime, period, zone, day, hour, instant, start, end):
    async with short_session(runtime.storage) as session:
        row = (
            await session.execute(
                text("""
        SELECT * FROM budget_period_bounds(CAST(:ts AS timestamptz), :period, :zone, CAST(:day AS smallint), CAST(:hour AS smallint))
        """),
                {"ts": instant, "period": period, "zone": zone, "day": day, "hour": hour},
            )
        ).one()
    assert list(row) == [datetime.fromisoformat(start), datetime.fromisoformat(end)]


async def test_delta_refinement_replay_checkpoint_late_and_reset(service, scripted_model, runs_kit):
    agent, _, lease = await make_run(service, scripted_model, runs_kit)
    storage = service.runtime.storage
    first = usage("delta-budget", 5)
    await ingest_delta(storage, lease.run_id, lease.attempt_id, first, {})
    created = await create_budget(service, scope="agent", agent_id=agent["id"], metric="tokens", limit_amount="20")
    assert created.status_code == 201, created.text
    assert Decimal(created.json()["spent_amount"]) == 5
    latest = usage("delta-budget", 8, 2, cost=Decimal("0.125"))
    await ingest_delta(storage, lease.run_id, lease.attempt_id, latest, {})
    await ingest_delta(storage, lease.run_id, lease.attempt_id, latest, {})
    async with transaction(storage) as session:
        run = await session.get_one(RunRow, lease.run_id)
        attempt = await session.get_one(AttemptRow, lease.attempt_id)
        await ingest(session, run, attempt, [UsageReport(usage("checkpoint-budget", 3).records[0])])
    await ingest_late(storage, lease.run_id, lease.attempt_id, [UsageReport(usage("late-budget", 4).records[0])])
    endpoint = path(service, created.json())
    live = (await service.client.get(endpoint)).json()
    assert (Decimal(live["spent_amount"]), live["requests"], live["unpriced_requests"]) == (15, 3, 2)
    assert live["state"] == "normal"
    reset = await service.client.post(f"{endpoint}/reset", headers=tagged(created))
    assert reset.status_code == 200, reset.text
    assert reset.json()["version"] == created.json()["version"] + 1
    assert Decimal(reset.json()["spent_amount"]) == 0
    assert reset.json()["last_reset_at"] == reset.json()["effective_start"]
    await ingest_delta(storage, lease.run_id, lease.attempt_id, usage("delta-budget", 25, 3, cost=Decimal("0.25")), {})
    await ingest_late(storage, lease.run_id, lease.attempt_id, [UsageReport(usage("after-reset", 9).records[0])])
    reset_cycle = (await service.client.get(endpoint)).json()
    assert (Decimal(reset_cycle["spent_amount"]), reset_cycle["requests"]) == (9, 1)
    changed = await service.client.patch(endpoint, json={"timezone": "Asia/Shanghai"}, headers=tagged(reset))
    assert changed.status_code == 200, changed.text
    assert (Decimal(changed.json()["spent_amount"]), changed.json()["requests"]) == (9, 1)
    async with short_session(storage) as session:
        assert (
            await session.scalar(
                select(func.count()).select_from(UsageRecordRow).where(UsageRecordRow.run_id == lease.run_id)
            )
            == 5
        )


async def test_jump_rearm_delivery_and_cascade(service, scripted_model, runs_kit):
    agent, _, lease = await make_run(service, scripted_model, runs_kit)
    unrestricted = await subscribe(service)
    agent_only = await subscribe(service, agent_id=agent["id"])
    storage = service.runtime.storage
    created = await create_budget(service)
    assert created.status_code == 201, created.text
    endpoint = path(service, created.json())
    await ingest_delta(storage, lease.run_id, lease.attempt_id, usage("priced-budget", 5, cost=Decimal(50)), {})
    await evaluate_budgets(service.runtime)
    await ingest_delta(storage, lease.run_id, lease.attempt_id, usage("priced-budget", 7, 2, cost=Decimal(105)), {})
    await asyncio.gather(evaluate_budgets(service.runtime), evaluate_budgets(service.runtime))
    assert [p["type"] for p in await deliveries(service, unrestricted) if p["type"].startswith("budget.")] == [
        "budget.exceeded"
    ]
    assert not [p for p in await deliveries(service, agent_only) if p["type"].startswith("budget.")]
    raised = await service.client.patch(endpoint, json={"limit_amount": "110"}, headers=tagged(created))
    assert raised.status_code == 200 and raised.json()["state"] == "warning", raised.text
    await evaluate_budgets(service.runtime)
    assert [p["type"] for p in await deliveries(service, unrestricted) if p["type"].startswith("budget.")] == [
        "budget.exceeded"
    ]
    await ingest_delta(storage, lease.run_id, lease.attempt_id, usage("priced-budget", 9, 3, cost=Decimal(110)), {})
    await evaluate_budgets(service.runtime)
    assert [p["type"] for p in await deliveries(service, unrestricted) if p["type"].startswith("budget.")] == [
        "budget.exceeded",
        "budget.exceeded",
    ]
    assert (await service.client.delete(endpoint, headers=tagged(raised))).status_code == 204
    async with short_session(storage) as session:
        assert await session.scalar(select(func.count()).select_from(BudgetAlertRow)) == 0
        assert await session.scalar(select(func.count()).select_from(BudgetUsageRow)) == 0


async def test_submit_replays_and_advancer_waits_for_reset(service, scripted_model, runs_kit, monkeypatch):
    # Suppress immediate advance after seal so the test can exercise the sweeper explicitly.
    async def defer(*args):
        pass

    for module in ("execute", "seal"):
        monkeypatch.setattr(import_module(f"a13n_service.runs.{module}"), "advance", defer)
    agent, _, quota = await make_run(service, scripted_model, runs_kit)
    first_key = fresh_key()
    start_url = f"{service.api}/threads"
    first_message = message(agent, "hello")
    start = await service.client.post(start_url, json=first_message, headers=first_key)
    assert start.status_code == 201, start.text
    start = start.json()
    run_id = start["run"]["id"]
    queued = await service.client.post(
        f"{start_url}/{start['thread']['id']}/inbox",
        json=message(agent, "next", delivery="next_run"),
        headers=fresh_key(),
    )
    assert queued.status_code == 201 and queued.json()["entry"]["status"] == "pending", queued.text
    scripted_model.say("Done")
    await (await runs_kit.attempt(service))
    sealed = await runs_kit.sealed(service, run_id)
    assert sealed["status"] == "completed", sealed["failure"]
    created = await create_budget(service, metric="tokens", limit_amount=1)
    await ingest_delta(service.runtime.storage, quota.run_id, quota.attempt_id, usage("quota", 2), {})
    denied = await service.client.post(
        f"{start_url}/{start['thread']['id']}/inbox", json=message(agent, "rejected"), headers=fresh_key()
    )
    assert denied.status_code == 409 and denied.json()["error"]["details"]["reason"] == "budget_exceeded", denied.text
    replay = await service.client.post(start_url, json=first_message, headers=first_key)
    assert replay.status_code == 200 and replay.json()["run"]["id"] == run_id
    advance = ThreadAdvancer(service.runtime, batch=25)
    await advance()
    entry_url = f"{start_url}/{start['thread']['id']}/inbox/{queued.json()['entry']['id']}"
    assert (await service.client.get(entry_url)).json()["status"] == "pending"
    reset = await service.client.post(f"{path(service, created.json())}/reset", headers=tagged(created))
    assert reset.status_code == 200, reset.text
    await advance()
    assert (await service.client.get(entry_url)).json()["status"] == "assigned"


async def test_subcent_seed_refinement_and_alert_are_exact(service, scripted_model, runs_kit):
    agent, _, lease = await make_run(service, scripted_model, runs_kit)
    storage = service.runtime.storage
    # Each individual cost is smaller than eight decimal places, but their sum reaches the policy.
    cost = Decimal("0.000000004")
    first = [UsageReport(usage(f"micro-{i}", 1, cost=cost).records[0]) for i in range(249)]
    await ingest_late(storage, lease.run_id, lease.attempt_id, first)
    created = await create_budget(service, limit_amount="0.000001", warning_percent=80)
    assert created.status_code == 201, created.text
    assert Decimal(created.json()["spent_amount"]) == cost * 249
    await evaluate_budgets(service.runtime)
    await ingest_delta(storage, lease.run_id, lease.attempt_id, usage("last-micro", 1), {})
    await ingest_delta(storage, lease.run_id, lease.attempt_id, usage("last-micro", 1, 2, cost=cost), {})
    exceeded = (await service.client.get(path(service, created.json()))).json()
    assert Decimal(exceeded["spent_amount"]) == cost * 250
    assert exceeded["blocking"] and exceeded["unpriced_requests"] == 0
    blocked = await service.client.post(f"{service.api}/threads", json=message(agent, "blocked"), headers=fresh_key())
    assert blocked.status_code == 409 and blocked.json()["error"]["details"]["reason"] == "budget_exceeded"
    await evaluate_budgets(service.runtime)
    async with short_session(storage) as session:
        rows = (
            await session.scalars(
                select(BudgetAlertRow)
                .where(BudgetAlertRow.budget_id == exceeded["id"])
                .order_by(BudgetAlertRow.occurred_at)
            )
        ).all()
    assert [(row.kind, row.observed_amount) for row in rows] == [("warning", cost * 249), ("exceeded", cost * 250)]


async def test_first_seed_waits_for_inflight_usage_and_parallel_runs_count_once(service, scripted_model, runs_kit):
    agent, _, first = await make_run(service, scripted_model, runs_kit)
    storage = service.runtime.storage
    for i in range(12):
        await runs_kit.start_thread(service, agent, f"parallel {i}")
    leases = await claim(service.runtime, worker_id="test", worker_build="test", limit=12)
    assert len(leases) == 12
    async with transaction(storage) as pending:
        await ingest(
            pending,
            await pending.get_one(RunRow, first.run_id),
            await pending.get_one(AttemptRow, first.attempt_id),
            [UsageReport(usage("inflight", 1).records[0])],
        )
        creation = asyncio.create_task(create_budget(service, metric="tokens", limit_amount=1000))
        # Wait until CREATE actually requests the exclusive advisory lock, rather than racing a timer.
        async with asyncio.timeout(5):
            while True:
                async with short_session(storage) as observer:
                    waiting = await observer.scalar(
                        text("""
                        SELECT EXISTS(SELECT FROM pg_locks WHERE locktype = 'advisory' AND NOT granted
                            AND classid::bigint = (hashtext('a13n.budgets')::bigint & 4294967295)
                            AND objid::bigint = (hashtext(:workspace)::bigint & 4294967295))
                        """),
                        {"workspace": first.workspace_id},
                    )
                if waiting:
                    break
                assert not creation.done()
                await asyncio.sleep(0.02)
    created = await creation
    assert created.status_code == 201, created.text
    assert Decimal(created.json()["spent_amount"]) == 1
    await asyncio.gather(
        *(
            ingest_delta(storage, lease.run_id, lease.attempt_id, usage(f"parallel-{i}", i + 1), {})
            for i, lease in enumerate(leases)
        )
    )
    budget = (await service.client.get(path(service, created.json()))).json()
    assert budget["requests"] == 13 and Decimal(budget["spent_amount"]) == 79
    async with short_session(storage) as session:
        expected = await session.scalar(
            text("SELECT count(DISTINCT abs(hashtext(id)::bigint) % 8) FROM runs WHERE id = ANY(:ids) OR id = :first"),
            {"ids": [lease.run_id for lease in leases], "first": first.run_id},
        )
        actual = await session.scalar(
            select(func.count()).select_from(BudgetUsageRow).where(BudgetUsageRow.budget_id == budget["id"])
        )
    assert 1 < expected <= 8 and 1 < actual <= 8


async def test_scope_privacy_target_liveness_and_structural_integrity(service, scripted_model, runs_kit):
    client = service.client
    accounts = f"{service.workspace}/service-accounts"
    account = await client.post(accounts, json={"name": "budgeted bot"})
    assert account.status_code == 201, account.text
    account = account.json()
    sa_id = account["id"]
    credential = await client.post(f"{accounts}/{sa_id}/keys", json={"name": "runner"})
    assert credential.status_code == 201, credential.text
    runner = {"Authorization": f"Bearer {credential.json()['secret']}"}
    agent = await runs_kit.create_agent(service, scripted_model)
    ws_budget = await create_budget(service)
    agent_budget = await create_budget(service, scope="agent", agent_id=agent["id"])
    private = await create_budget(service, scope="service_account", principal_id=sa_id, metric="tokens", limit_amount=1)
    assert all(response.status_code == 201 for response in [ws_budget, agent_budget, private]), private.text
    endpoint = f"{service.api}/budgets"
    assert (await client.get(path(service, private.json()), headers=runner)).status_code == 404
    for query in [{"scope": "service_account"}, {"principal_id": sa_id}]:
        forbidden = await client.get(endpoint, params=query, headers=runner)
        assert forbidden.status_code == 403 and forbidden.json()["error"]["details"]["verb"] == "admin", forbidden.text
    visible = await client.get(endpoint, headers=runner, params={"limit": 1})
    assert [item["scope"] for item in visible.json()["items"]] == ["workspace"]
    admin = await client.get(endpoint, params={"limit": 1})
    mixed = await client.get(endpoint, headers=runner, params={"limit": 1, "cursor": admin.json()["next_cursor"]})
    assert mixed.status_code == 400, mixed.text
    rest = await client.get(endpoint, headers=runner, params={"limit": 1, "cursor": visible.json()["next_cursor"]})
    assert [item["scope"] for item in rest.json()["items"]] == ["agent"] and rest.json()["next_cursor"] is None

    started = await client.post(
        f"{service.api}/threads", json=message(agent, "run as service account"), headers={**runner, **fresh_key()}
    )
    assert started.status_code == 201, started.text
    [lease] = await claim(service.runtime, worker_id="test", worker_build="test", limit=1)
    await ingest_delta(service.runtime.storage, lease.run_id, lease.attempt_id, usage("private-spend", 1), {})
    refusal = await client.post(
        f"{service.api}/threads", json=message(agent, "blocked"), headers={**runner, **fresh_key()}
    )
    assert refusal.status_code == 409 and refusal.json()["error"]["details"]["reason"] == "budget_exceeded", (
        refusal.text
    )
    assert "scope" not in refusal.json()["error"]["details"] and sa_id not in refusal.text

    disabled = await client.patch(f"{accounts}/{sa_id}", json={"status": "disabled"}, headers=if_match(account))
    assert disabled.status_code == 200, disabled.text
    rejected = await create_budget(service, scope="service_account", principal_id=sa_id, period="month")
    assert rejected.status_code == 422 and rejected.json()["error"]["code"] == "disabled", rejected.text
    archived = await client.post(f"{service.api}/agents/{agent['id']}/archive", headers=if_match(agent))
    assert archived.status_code == 200, archived.text
    rejected = await create_budget(service, scope="agent", agent_id=agent["id"], period="month")
    assert rejected.status_code == 409 and rejected.json()["error"]["details"]["reason"] == "archived", rejected.text
    for budget in [private, agent_budget]:
        address = path(service, budget.json())
        inactive = await client.get(address)
        assert inactive.status_code == 200 and not inactive.json()["target_active"]
        reset = await client.post(f"{address}/reset", headers=tagged(inactive))
        assert reset.status_code == 200, reset.text
    # Structural checks apply even if resource validation is bypassed.
    other = await client.post(f"{service.organization}/workspaces", json={"name": "Other workspace"})
    assert other.status_code == 201, other.text
    foreign = await client.post(
        f"/api/v1/workspaces/{other.json()['id']}/service-accounts", json={"name": "Foreign bot"}
    )
    assert foreign.status_code == 201, foreign.text
    foreign_id = foreign.json()["id"]
    rejected = await create_budget(service, scope="service_account", principal_id=foreign_id)
    assert rejected.status_code == 404, rejected.text
    async with short_session(service.runtime.storage) as session:
        foreign_fk = await session.scalar(
            text(
                """SELECT pg_get_constraintdef(oid) FROM pg_constraint WHERE conrelid = 'budgets'::regclass AND contype = 'f' AND confrelid = 'principals'::regclass AND cardinality(conkey) = 2"""
            )
        )
    assert "FOREIGN KEY (workspace_id, principal_id) REFERENCES principals(home_workspace_id, id)" in foreign_fk
    # A direct table write still cannot point at another Workspace account.
    with pytest.raises(IntegrityError):
        async with transaction(service.runtime.storage) as session:
            await session.execute(
                insert(BudgetRow).values(
                    id="bgt_invalid",
                    organization_id=private.json()["organization_id"],
                    workspace_id=private.json()["workspace_id"],
                    scope="service_account",
                    principal_id=foreign_id,
                    metric="usd",
                    period="day",
                    limit_amount=1,
                    mode="notify",
                    created_by_id=private.json()["created_by_id"],
                    updated_by_id=private.json()["updated_by_id"],
                )
            )


async def test_budget_refusal_after_acceptance_rolls_back_paid_model_reservation(service, scripted_model, runs_kit):
    agent = await runs_kit.create_agent(service, scripted_model)
    quota_run = await runs_kit.start_thread(service, agent, "usage producer")
    [quota] = await claim(service.runtime, worker_id="accounting", worker_build="test", limit=1)
    assert quota.run_id == quota_run["run"]["id"]
    target = await runs_kit.start_thread(service, agent, "already accepted", options={"max_usage": {"requests": 4}})
    created = await create_budget(service, metric="tokens", limit_amount=1)
    assert created.status_code == 201, created.text
    await ingest_delta(service.runtime.storage, quota.run_id, quota.attempt_id, usage("over", 1), {})
    await (await runs_kit.attempt(service))
    run_id = target["run"]["id"]
    sealed = await runs_kit.sealed(service, run_id)
    assert sealed["status"] == "failed" and sealed["failure"]["code"] == "budget_exceeded", sealed["failure"]
    async with short_session(service.runtime.storage) as session:
        assert (
            await session.scalar(
                select(func.count()).select_from(ModelDispatchRow).where(ModelDispatchRow.run_id == run_id)
            )
            == 0
        )
        assert (
            await session.scalar(
                select(func.count()).select_from(UsageRecordRow).where(UsageRecordRow.run_id == run_id)
            )
            == 0
        )


async def test_recurring_schedule_budget_refusal_does_not_pause_schedule(service, scripted_model, runs_kit):
    from a13n_service.runs.schedules import dispatch
    from a13n_service.runs.schedules.tables import OccurrenceRow, ScheduleRow

    from .test_schedule_dispatch import schedule_for, trigger

    schedule, agent = await schedule_for(service, scripted_model, runs_kit)
    enabled = await service.client.post(
        f"{service.api}/schedules/{schedule['id']}/enable", json={}, headers=if_match(schedule)
    )
    assert enabled.status_code == 200 and enabled.json()["state"] == "enabled", enabled.text
    schedule = enabled.json()
    await runs_kit.start_thread(service, agent, "budget usage")
    [lease] = await claim(service.runtime, worker_id="test", worker_build="test", limit=1)
    created = await create_budget(service, metric="tokens", limit_amount=1)
    assert created.status_code == 201, created.text
    await ingest_delta(service.runtime.storage, lease.run_id, lease.attempt_id, usage("schedule-budget", 1), {})
    item = await trigger(service, schedule, runs_kit)
    await dispatch.process(service.runtime, schedule["id"])
    async with short_session(service.runtime.storage) as session:
        occurrence = await session.get_one(OccurrenceRow, item["id"])
        schedule_row = await session.get_one(ScheduleRow, schedule["id"])
        assert (occurrence.status, occurrence.reason, occurrence.last_error) == (
            "failed",
            "submission_rejected",
            "conflict:budget_exceeded",
        )
        assert occurrence.thread_id is None and occurrence.entry_id is None
        assert schedule_row.state == "enabled"
