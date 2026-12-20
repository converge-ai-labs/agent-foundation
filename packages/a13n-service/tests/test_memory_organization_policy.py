"""Per-Space timing and saved-mutation thresholds survive polling, pruning and organizer writes."""

import asyncio
from datetime import timedelta

import pytest
from a13n_harness.providers.memory import MemoryStoreError, Origin
from a13n_service.distribution import OSS
from a13n_service.infra.db import now, short_session, transaction
from a13n_service.resources.memories.schemas import OrganizationPolicy
from a13n_service.resources.memories.store import PostgresFileStore
from a13n_service.resources.memories.tables import MemoryFileStoreRow
from a13n_service.runs.memories.organization import organize
from a13n_service.runs.memories.organization_tables import SpaceOrganizationRow
from pydantic import ValidationError

from .conftest import domain_http
from .test_memory_spaces import create_space, due, history, patch, save, status

pytestmark = pytest.mark.anyio


@pytest.fixture
async def service(runtime):
    """Policy tests advance organization explicitly without competing background sweeps."""
    async with domain_http(runtime, *OSS.routers) as served:
        yield served


@pytest.fixture
async def full_service(serve, runs_kit):
    async with serve() as served:
        await runs_kit.pause_sweeps(served)
        yield served


def test_policy_defaults_and_bounds() -> None:
    assert OrganizationPolicy().model_dump() == {
        "enabled": False,
        "model": None,
        "check_interval_seconds": 10,
        "cooldown_seconds": 300,
        "instructions": None,
        "history": None,
        "trigger": {"type": "any_change"},
    }
    for fields in [
        {"check_interval_seconds": 9},
        {"check_interval_seconds": 86401},
        {"cooldown_seconds": -1},
        {"cooldown_seconds": 604801},
        {"trigger": {"type": "change_count", "count": 0}},
        {"trigger": {"type": "change_count", "count": 1000001}},
        {"trigger": {"type": "any_change", "count": 1}},
    ]:
        with pytest.raises(ValidationError):
            OrganizationPolicy.model_validate(fields)


async def test_count_survives_checks_moves_noops_failures_and_history_purge(service, scripted_model, runs_kit):  # type: ignore[no-untyped-def]
    model = await runs_kit.create_model(service, scripted_model)
    space = await create_space(
        service,
        organization={
            "enabled": True,
            "model": model,
            "trigger": {"type": "change_count", "count": 3},
        },
    )
    await save(service, space)
    await organize(service.runtime)
    assert await history(service, space) == []
    raw = PostgresFileStore(service.runtime.storage, space["memory_id"], service.runtime.settings.memory)
    same = await raw.write("global/notes.md", "Useful saved knowledge.", expected="1", origin=Origin())
    assert same == "1"
    with pytest.raises(MemoryStoreError):
        await raw.write("global/notes.md", "Stale", expected="0", origin=Origin())
    moved = await raw.move("global/notes.md", "global/moved.md", expected="1", origin=Origin())
    assert moved == "3"
    purged = await service.client.delete(
        f"{service.api}/memories/{space['memory_id']}/revisions", params={"path": "global/notes.md"}
    )
    assert purged.status_code == 200, purged.text
    await due(service, space)
    await organize(service.runtime)
    assert await history(service, space) == []
    async with short_session(service.runtime.storage) as session:
        store = await session.get_one(MemoryFileStoreRow, space["memory_id"])
        assert store.change_count == 2 and store.pruned_through_seq > 0
    await raw.write("global/moved.md", "Changed", expected=moved, origin=Origin())
    # The threshold is ready, but this Space's previous check still gates discovery.
    await organize(service.runtime)
    assert await history(service, space) == []
    await due(service, space)
    await asyncio.gather(organize(service.runtime), organize(service.runtime))
    assert len(await history(service, space)) == 1


async def test_count_excludes_real_organizer_writes_and_retains_concurrent_mutations(service, scripted_model, runs_kit):  # type: ignore[no-untyped-def]
    model = await runs_kit.create_model(service, scripted_model)
    space = await create_space(
        service,
        organization={
            "enabled": True,
            "model": model,
            "trigger": {"type": "change_count", "count": 2},
            "cooldown_seconds": 600,
        },
    )
    await save(service, space)
    await save(service, space, "global/second.md")
    await organize(service.runtime)
    scripted_model.call(
        "memory_file_create",
        {
            "memory": "space",
            "path": "global/summary.md",
            "content": "Summary",
        },
        call_id="summary",
    )
    scripted_model.say("Done")
    await (await runs_kit.attempt(service))
    await save(service, space, "global/concurrent.md")
    await due(service, space)
    await organize(service.runtime)
    async with short_session(service.runtime.storage) as session:
        store = await session.get_one(MemoryFileStoreRow, space["memory_id"])
        state = await session.get_one(SpaceOrganizationRow, space["id"])
        assert store.change_count == 3 and state.observed_change_count == 2
        assert state.due_at is not None
        assert 590 < (state.due_at - await now(session)).total_seconds() <= 600
    await due(service, space)
    await organize(service.runtime)
    assert len(await history(service, space)) == 1
    await save(service, space, "global/another.md")
    await due(service, space)
    await organize(service.runtime)
    assert len(await history(service, space)) == 2


async def test_manual_bypasses_interval_count_and_cooldown_and_spaces_are_independent(
    service, scripted_model, runs_kit
):  # type: ignore[no-untyped-def]
    model = await runs_kit.create_model(service, scripted_model)
    space = await create_space(
        service,
        organization={
            "enabled": True,
            "model": model,
            "check_interval_seconds": 3600,
            "cooldown_seconds": 1800,
            "trigger": {"type": "change_count", "count": 10},
        },
    )
    await save(service, space)
    await organize(service.runtime)
    async with transaction(service.runtime.storage) as session:
        state = await session.get_one(SpaceOrganizationRow, space["id"])
        at = await now(session)
        assert state.next_check_at is not None
        assert 3590 < (state.next_check_at - at).total_seconds() <= 3600
        state.due_at = at + timedelta(seconds=1800)
    other = await create_space(service, name="Other", organization={"enabled": True, "model": model})
    await save(service, other)
    await organize(service.runtime)
    assert await history(service, space) == []
    assert len(await history(service, other)) == 1
    response = await service.client.post(f"{service.api}/memory-spaces/{space['id']}/organizations")
    assert response.status_code == 202, response.text
    await organize(service.runtime)
    assert len(await history(service, space)) == 1


async def test_failed_admission_preserves_threshold_for_retry(service, scripted_model, runs_kit):  # type: ignore[no-untyped-def]
    model = await runs_kit.create_model(service, scripted_model)
    space = await create_space(
        service,
        organization={
            "enabled": True,
            "model": model,
            "cooldown_seconds": 90,
            "trigger": {"type": "change_count", "count": 1},
        },
    )
    await save(service, space)
    await patch(service, f"models/{model}", enabled=False)
    await organize(service.runtime)
    assert (await status(service, space))["failure"] is not None
    async with short_session(service.runtime.storage) as session:
        state = await session.get_one(SpaceOrganizationRow, space["id"])
        assert state.observed_change_count == 0 and state.configuration_version == 0
        assert state.due_at is not None
        assert 80 < (state.due_at - await now(session)).total_seconds() <= 90
    await patch(service, f"models/{model}", enabled=True)
    await organize(service.runtime)
    assert await history(service, space) == []
    await due(service, space)
    await organize(service.runtime)
    assert len(await history(service, space)) == 1


async def test_below_threshold_checks_do_not_starve_new_work_or_active_settlement(service, scripted_model, runs_kit):  # type: ignore[no-untyped-def]
    from a13n_service.runs.memories.organization import _candidates

    model = await runs_kit.create_model(service, scripted_model)
    policy = {"enabled": True, "model": model, "trigger": {"type": "change_count", "count": 2}}
    waiting, ready = sorted(
        [
            await create_space(service, name="One", organization=policy),
            await create_space(service, name="Two", organization=policy),
        ],
        key=lambda item: item["id"],
    )
    await save(service, waiting)
    await organize(service.runtime)
    await save(service, ready)
    await save(service, ready, "global/second.md")
    async with transaction(service.runtime.storage) as session:
        state = await session.get_one(SpaceOrganizationRow, waiting["id"])
        state.next_check_at = await now(session) - timedelta(seconds=1)
    async with short_session(service.runtime.storage) as session:
        assert list(await session.scalars(_candidates().limit(1))) == [ready["id"]]
    await organize(service.runtime)
    assert len(await history(service, ready)) == 1
    async with transaction(service.runtime.storage) as session:
        at = await now(session)
        waiting_state = await session.get_one(SpaceOrganizationRow, waiting["id"])
        waiting_state.next_check_at = at - timedelta(seconds=1)
        active_state = await session.get_one(SpaceOrganizationRow, ready["id"])
        active_state.due_at = at - timedelta(seconds=2)
    async with short_session(service.runtime.storage) as session:
        assert list(await session.scalars(_candidates().limit(1))) == [ready["id"]]


async def test_empty_manual_request_preserves_count_and_restore_counts_once(service, scripted_model, runs_kit):  # type: ignore[no-untyped-def]
    model = await runs_kit.create_model(service, scripted_model)
    space = await create_space(
        service,
        organization={
            "enabled": True,
            "model": model,
            "trigger": {"type": "change_count", "count": 3},
        },
    )
    await save(service, space)
    root = f"{service.api}/memories/{space['memory_id']}"
    file = await service.client.get(root + "/files/global/notes.md")
    deleted = await service.client.delete(root + "/files/global/notes.md", headers={"if-match": file.headers["etag"]})
    assert deleted.status_code == 204
    requested = await service.client.post(f"{service.api}/memory-spaces/{space['id']}/organizations")
    assert requested.status_code == 202
    await organize(service.runtime)
    assert await history(service, space) == []
    restored = await service.client.post(root + "/revisions/2/restore")
    assert restored.status_code == 200, restored.text
    async with short_session(service.runtime.storage) as session:
        store = await session.get_one(MemoryFileStoreRow, space["memory_id"])
        state = await session.get_one(SpaceOrganizationRow, space["id"])
        assert store.change_count == 3 and state.observed_change_count == 0
    await organize(service.runtime)
    assert len(await history(service, space)) == 1


async def test_automatic_history_consumes_sealed_runs_in_batches_without_file_changes(
    full_service, scripted_model, runs_kit, listen
):
    from dataclasses import replace

    from a13n_service.runs.memories.organization_tables import (
        FileOrganizationRow,
        OrganizationProgressRow,
        OrganizationRow,
    )
    from sqlalchemy import func, select

    from .test_runs_memory import team_memory

    service = full_service
    model = await runs_kit.create_model(service, scripted_model)
    agent = await runs_kit.add_agent(service, "History source", model)
    sources = []
    for text in ("Prefers tea", "Now prefers coffee"):
        source = await runs_kit.start_thread(service, agent, text)
        scripted_model.say("Noted")
        await (await runs_kit.attempt(service))
        sources.append(await runs_kit.get_run(service, source["run"]["id"]))
    policy = {
        "enabled": True,
        "model": model,
        "cooldown_seconds": 0,
        "instructions": "Organize the selected history.",
        "history": {
            "session_ids": [item["session_id"] for item in sources],
            "after": sources[0]["sealed_at"],
            "max_runs": 1,
        },
    }
    async with listen(service.app) as control_url:
        settings = service.runtime.settings
        runtime = replace(
            service.runtime,
            settings=settings.model_copy(
                update={
                    "server": settings.server.model_copy(update={"control_url": control_url}),
                }
            ),
        )
        for target_kind in ("memory", "space"):
            if target_kind == "space":
                space = await create_space(service, organization=policy)
                identifier, memory_id, state_type = space["id"], space["memory_id"], SpaceOrganizationRow
            else:
                memory = await team_memory(service)
                # Delete existing files so history is the only trigger.
                entries = (await service.client.get(f"{service.api}/memories/{memory['id']}/files")).json()["items"]
                for entry in entries:
                    url = f"{service.api}/memories/{memory['id']}/files/{entry['path']}"
                    existing = await service.client.get(url)
                    assert (
                        await service.client.delete(url, headers={"If-Match": existing.headers["etag"]})
                    ).status_code == 204
                identifier = memory_id = memory["id"]
                state_type = FileOrganizationRow
                url = f"{service.api}/memories/{identifier}/organization"
                initial = await service.client.get(url)
                configured = await service.client.put(url, headers={"If-Match": initial.headers["etag"]}, json=policy)
                assert configured.status_code == 200, configured.text
                assert (
                    await service.client.put(url, headers={"If-Match": initial.headers["etag"]}, json=policy)
                ).status_code == 412
            accepted = []
            for source in sources:
                # A completed round first settles, then a later check admits the next bounded batch.
                for _ in range(2):
                    async with transaction(service.runtime.storage) as session:
                        state = await session.get(state_type, identifier)
                        if state is not None:
                            state.due_at = state.next_check_at = None
                    await organize(service.runtime)
                async with short_session(service.runtime.storage) as session:
                    state = await session.get_one(state_type, identifier)
                    assert state.active_run_id is not None
                    organization = await session.scalar(
                        select(OrganizationRow).where(OrganizationRow.run_id == state.active_run_id)
                    )
                    assert organization.sources[0]["run_id"] == source["id"]
                    assert len(organization.sources) == 1
                    accepted.append(organization.run_id)
                scripted_model.say("History organized")
                await (await runs_kit.attempt(service, runtime=runtime))
                finished = await runs_kit.get_run(service, accepted[-1])
                assert finished["status"] == "completed", finished.get("failure")
            for _ in range(2):
                async with transaction(service.runtime.storage) as session:
                    state = await session.get_one(state_type, identifier)
                    state.due_at = state.next_check_at = None
                await organize(service.runtime)
            async with short_session(service.runtime.storage) as session:
                state = await session.get_one(state_type, identifier)
                assert state.active_run_id is None
                assert (
                    await session.scalar(
                        select(func.count())
                        .select_from(OrganizationProgressRow)
                        .where(OrganizationProgressRow.memory_id == memory_id)
                    )
                    == 2
                )
                assert len(set(accepted)) == 2


async def test_realtime_model_is_rejected_when_saving_organization_policies(service):
    from .test_runs_memory import team_memory

    provider = await service.client.post(
        f"{service.api}/model-providers",
        json={"type": "openai", "name": "Realtime", "config": {}, "credential": {"api_key": "test-key"}},
    )
    assert provider.status_code == 201, provider.text
    model = await service.client.post(
        f"{service.api}/models",
        json={
            "provider_id": provider.json()["id"],
            "key": "voice",
            "name": "Voice",
            "config": {"model_name": "gpt-realtime-2.1", "model_api": "openai.realtime"},
        },
    )
    assert model.status_code == 201, model.text
    policy = {"enabled": True, "model": model.json()["key"]}
    memory = await team_memory(service)
    standalone_url = f"{service.api}/memories/{memory['id']}/organization"
    standalone = await service.client.get(standalone_url)
    for refused in [
        await service.client.post(f"{service.api}/memory-spaces", json={"name": "Knowledge", "organization": policy}),
        await service.client.put(standalone_url, headers={"If-Match": standalone.headers["etag"]}, json=policy),
    ]:
        assert refused.status_code == 400, refused.text
        assert refused.json()["error"]["code"] == "invalid_argument"
        assert "non-realtime" in refused.text


async def test_space_policy_compares_the_configuring_authority_as_a_set(service, scripted_model, runs_kit):
    from a13n_service.resources.memories.tables import MemorySpaceRow

    policy = {"enabled": True, "model": await runs_kit.create_model(service, scripted_model)}
    space = await create_space(service, organization=policy)
    path = f"memory-spaces/{space['id']}"
    async with transaction(service.runtime.storage) as session:
        row = await session.get_one(MemorySpaceRow, space["id"])
        row.authority = {**row.authority, "verbs": row.authority["verbs"][::-1]}
    before = (await service.client.get(f"{service.api}/{path}")).json()
    assert (await patch(service, path, organization=policy))["version"] == before["version"]


async def test_standalone_policy_rechecks_model_and_coalesces_file_rounds(service, scripted_model, runs_kit):
    from a13n_service.runs.memories.organization_tables import FileOrganizationRow

    from .test_runs_memory import team_memory

    model = await runs_kit.create_model(service, scripted_model)
    memory = await team_memory(service)
    url = f"{service.api}/memories/{memory['id']}/organization"
    initial = await service.client.get(url)
    assert initial.json()["policy"]["enabled"] is False
    policy = {"enabled": True, "model": model, "cooldown_seconds": 0}
    configured = await service.client.put(url, headers={"If-Match": initial.headers["etag"]}, json=policy)
    assert configured.status_code == 200, configured.text
    # An older process may have serialized the same set of verbs in a different order.
    async with transaction(service.runtime.storage) as session:
        state = await session.get_one(FileOrganizationRow, memory["id"])
        previous = {**state.authority, "verbs": state.authority["verbs"][::-1]}
        state.authority = previous
        state.next_check_at = scheduled = await now(session)
    replay = await service.client.put(url, headers={"If-Match": configured.headers["etag"]}, json=policy)
    assert replay.headers["etag"] == configured.headers["etag"]
    async with short_session(service.runtime.storage) as session:
        state = await session.get_one(FileOrganizationRow, memory["id"])
        assert state.authority == previous and state.next_check_at == scheduled
    await patch(service, f"models/{model}", enabled=False)
    await organize(service.runtime)
    blocked = await service.client.get(url)
    assert blocked.json()["status"]["failure"] is not None
    assert blocked.json()["status"]["active_run_id"] is None
    assert blocked.headers["cache-control"] == "no-store"
    await patch(service, f"models/{model}", enabled=True)
    async with transaction(service.runtime.storage) as session:
        state = await session.get_one(FileOrganizationRow, memory["id"])
        state.due_at = state.next_check_at = None
    await asyncio.gather(organize(service.runtime), organize(service.runtime))
    admitted = (await service.client.get(url)).json()
    run_id = admitted["status"]["active_run_id"]
    assert run_id is not None
    assert (await service.client.get(url)).headers["etag"] == configured.headers["etag"]
    scripted_model.say("Organized")
    await (await runs_kit.attempt(service))
    for _ in range(2):
        async with transaction(service.runtime.storage) as session:
            state = await session.get_one(FileOrganizationRow, memory["id"])
            state.due_at = state.next_check_at = None
        await organize(service.runtime)
    settled = (await service.client.get(url)).json()["status"]
    assert settled["active_run_id"] is None and settled["last_run_id"] == run_id

    config_tag = configured.headers["etag"]
    replacement = {**policy, "cooldown_seconds": 60}
    missing = await service.client.put(url, json=replacement)
    assert missing.status_code == 428, missing.text
    assert missing.json()["error"]["code"] == "precondition_required"
    # The scheduler admitted and settled a run since this configuration was read.
    updated = await service.client.put(url, headers={"If-Match": config_tag}, json=replacement)
    assert updated.status_code == 200, updated.text
    assert updated.json()["policy"]["cooldown_seconds"] == 60
    assert updated.headers["cache-control"] == "no-store"
    assert updated.headers["etag"] != config_tag
    stale = await service.client.put(url, headers={"If-Match": config_tag}, json=policy)
    assert stale.status_code == 412, stale.text
    assert stale.json()["error"]["code"] == "precondition_failed"
    assert stale.json()["error"]["details"]["current_etag"] == updated.headers["etag"]

    space = await create_space(service)
    assert (await service.client.get(f"{service.api}/memories/{space['memory_id']}/organization")).status_code == 409


@pytest.mark.parametrize("outcome", ["failed", "cancelled"])
async def test_failed_history_round_does_not_consume_sources(service, scripted_model, runs_kit, outcome):
    from a13n_service.runs.memories.organization_tables import (
        FileOrganizationRow,
        OrganizationProgressRow,
        OrganizationRow,
    )
    from a13n_service.runs.schemas import Failure, Outcome
    from a13n_service.runs.seal import seal
    from a13n_service.runs.tables import RunRow, ThreadRow
    from sqlalchemy import func, select

    from .test_runs_memory import team_memory

    model = await runs_kit.create_model(service, scripted_model)
    agent = await runs_kit.add_agent(service, "History", model)
    source = await runs_kit.start_thread(service, agent, "Remember tea")
    scripted_model.say("Noted")
    await (await runs_kit.attempt(service))
    source_run = await runs_kit.get_run(service, source["run"]["id"])
    memory = await team_memory(service)
    url = f"{service.api}/memories/{memory['id']}/organization"
    initial = await service.client.get(url)
    policy = {
        "enabled": True,
        "model": model,
        "cooldown_seconds": 0,
        "history": {
            "session_ids": [source_run["session_id"]],
            "after": source_run["sealed_at"],
        },
    }
    no_start = {**policy, "history": {"session_ids": [source_run["session_id"]]}}
    assert (
        await service.client.put(url, headers={"If-Match": initial.headers["etag"]}, json=no_start)
    ).status_code == 400
    configured = await service.client.put(url, headers={"If-Match": initial.headers["etag"]}, json=policy)
    assert configured.status_code == 200, configured.text
    await organize(service.runtime)
    async with transaction(service.runtime.storage) as session:
        state = await session.get_one(FileOrganizationRow, memory["id"])
        first = state.active_run_id
        run = await session.get_one(RunRow, first)
        thread = await session.get_one(ThreadRow, run.thread_id)
        # Use the ordinary transition, including Thread pointers and inbox disposition.
        await seal(
            session,
            service.runtime,
            thread,
            run,
            None,
            Outcome(status=outcome, failure=Failure(code=outcome, message="Test terminal outcome")),
            at=await now(session),
        )
        state.due_at = None
    await organize(service.runtime)
    async with transaction(service.runtime.storage) as session:
        assert await session.scalar(select(func.count()).select_from(OrganizationProgressRow)) == 0
        state = await session.get_one(FileOrganizationRow, memory["id"])
        state.due_at = state.next_check_at = None
    await organize(service.runtime)
    async with short_session(service.runtime.storage) as session:
        state = await session.get_one(FileOrganizationRow, memory["id"])
        assert state.active_run_id is not None and state.active_run_id != first
        organization = await session.scalar(
            select(OrganizationRow).where(OrganizationRow.run_id == state.active_run_id)
        )
        assert [item["run_id"] for item in organization.sources] == [source_run["id"]]
