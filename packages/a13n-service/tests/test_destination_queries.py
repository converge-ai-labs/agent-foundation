"""Compact discovery preserves scope and eligibility without loading execution data."""

from datetime import UTC, datetime

import pytest
from a13n_service.app_provenance import AppProvenance
from a13n_service.infra.db import transaction
from a13n_service.runs.schemas import SessionCreate
from a13n_service.runs.sessions import new_session
from a13n_service.runs.threads import new_thread
from sqlalchemy import event

pytestmark = pytest.mark.anyio


async def seed(service):
    tenant = service.tenant
    ids = []
    async with transaction(service.runtime.storage) as db:
        for title, app in [("Review one", None), ("Review two", None), ("Review app", "fixture")]:
            owner = new_session(
                tenant.organization_id,
                tenant.workspace_id,
                tenant.principal_id,
                SessionCreate(title=title),
                provenance=AppProvenance(app) if app else None,
            )
            db.add(owner)
            await db.flush()
            threads = [new_thread(owner, mcp_headers={}) for _ in range(3)]
            threads[-1].archived_at = datetime.now(UTC)
            db.add_all(threads)
            ids.append((owner.id, [thread.id for thread in threads]))
    return ids


async def page(service, resource, **params):
    response = await service.client.get(f"{service.api}/{resource}", params=params)
    assert response.status_code == 200, response.text
    return response.json()


async def test_compact_sessions_filter_before_paging_and_keep_detailed_default(service, runs_kit):
    await runs_kit.pause_sweeps(service)
    ids = await seed(service)
    first = await page(service, "sessions", view="compact", title="review", event_target=True, limit=1)
    assert set(first["items"][0]) == {"view", "id", "workspace_id", "title", "created_at", "updated_at"}
    second = await page(
        service, "sessions", view="compact", title="review", event_target=True, limit=1, cursor=first["next_cursor"]
    )
    assert {first["items"][0]["id"], second["items"][0]["id"]} == {ids[0][0], ids[1][0]}
    assert second["next_cursor"] is None
    mismatch = await service.client.get(
        f"{service.api}/sessions",
        params={"view": "compact", "title": "other", "event_target": True, "cursor": first["next_cursor"]},
    )
    assert mismatch.status_code == 400
    exact = await page(service, "sessions", view="compact", q=ids[0][0], event_target=True)
    assert [row["id"] for row in exact["items"]] == [ids[0][0]]
    assert (await page(service, "sessions", view="compact", title="%"))["items"] == []
    assert (await page(service, "sessions", view="compact", q=ids[2][0], event_target=True))["items"] == []
    assert "run_count" in (await page(service, "sessions"))["items"][0]
    other = (await service.client.post(f"{service.organization}/workspaces", json={"name": "Other"})).json()
    response = await service.client.get(
        f"{service.api}/sessions", params={"view": "compact", "q": ids[0][0]}, headers={"x-workspace-id": other["id"]}
    )
    assert response.status_code == 200 and response.json()["items"] == []


async def test_compact_threads_exact_lookup_pagination_and_archived_filter(service):
    ids = await seed(service)
    owner, threads = ids[0]
    first = await page(service, "threads", view="compact", session_id=owner, event_target=True, limit=1)
    second = await page(
        service, "threads", view="compact", session_id=owner, event_target=True, limit=1, cursor=first["next_cursor"]
    )
    assert {first["items"][0]["id"], second["items"][0]["id"]} == set(threads[:2])
    assert second["next_cursor"] is None
    assert set(first["items"][0]) == {"view", "id", "workspace_id", "session_id", "created_at"}
    exact = await page(service, "threads", view="compact", q=threads[0], event_target=True)
    assert [row["id"] for row in exact["items"]] == [threads[0]]
    assert (await page(service, "threads", view="compact", q=threads[-1], event_target=True))["items"] == []
    assert (
        len((await page(service, "threads", view="compact", session_id=owner, q="thread_", event_target=True))["items"])
        == 2
    )
    assert len((await page(service, "threads", session_id=owner))["items"]) == 3
    invalid = await service.client.get(
        f"{service.api}/threads",
        params={"view": "compact", "session_id": ids[1][0], "event_target": True, "cursor": first["next_cursor"]},
    )
    assert invalid.status_code == 400
    other = (await service.client.post(f"{service.organization}/workspaces", json={"name": "Other"})).json()
    response = await service.client.get(
        f"{service.api}/threads", params={"view": "compact", "q": threads[0]}, headers={"x-workspace-id": other["id"]}
    )
    assert response.status_code == 200 and response.json()["items"] == []


async def test_compact_reads_skip_aggregates_and_large_columns(service, runs_kit):
    await runs_kit.pause_sweeps(service)
    ids = await seed(service)
    statements = []
    engine = service.runtime.storage.engine.sync_engine

    def capture(connection, cursor, statement, parameters, context, executemany):
        if statement.startswith("SELECT"):
            statements.append(statement)

    async def counted(resource, **params):
        statements.clear()
        event.listen(engine, "before_cursor_execute", capture)
        try:
            result = await page(service, resource, **params)
        finally:
            event.remove(engine, "before_cursor_execute", capture)
        return result, list(statements)

    detailed, full_sql = await counted("sessions", limit=20)
    compact, compact_sql = await counted("sessions", view="compact", limit=20)
    assert [row["id"] for row in detailed["items"]] == [row["id"] for row in compact["items"]]
    assert len(compact_sql) < len(full_sql)
    assert not any("FROM runs" in sql or "FROM schedules" in sql for sql in compact_sql)
    _, thread_sql = await counted("threads", view="compact", session_id=ids[0][0], event_target=True, limit=20)
    query = next(sql for sql in thread_sql if "FROM threads" in sql)
    projection = query.split("FROM threads")[0]
    assert "message_history" not in projection and "mcp_headers" not in projection and "execution" not in projection
    print(f"Session SELECTs: detailed={len(full_sql)}, compact={len(compact_sql)}; thread SELECTs={len(thread_sql)}")
