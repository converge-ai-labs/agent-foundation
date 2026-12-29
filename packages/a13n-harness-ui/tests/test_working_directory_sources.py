from __future__ import annotations

import json
from pathlib import Path

import pytest
from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.configuration import ResourceMutationRequest
from a13n_harness_ui.errors import StoreConflictError
from a13n_harness_ui.model_runtime import HarnessUiModelResolver
from a13n_harness_ui.storage import ThreadConfigurationMutation, ThreadConfigurationPatch
from a13n_harness_ui.storage.repositories import ChildCompletionGuard
from a13n_harness_ui.surfaces import NewThreadDefaults, RootOperationStatus, ThreadMetadataMutation, ThreadMetadataPatch
from anyio import Event, fail_after
from pydantic_ai.models.function import FunctionModel
from sqlalchemy import create_engine, text

from .acp_execution_support import _resource
from .test_app import _settings, _write_configuration
from .test_device_configuration import binding, device
from .test_host_git import commit, git, repository
from .test_project_defaults import _project
from .test_sharing_webui import create_link, shared_server
from .test_thread_collaboration import controller

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]


def mutation(version, **values):
    return ThreadConfigurationMutation(expected_version=version, patch=ThreadConfigurationPatch(**values))


async def test_worker_follows_owner_through_project_custom_and_archive(tmp_path):
    root = _write_configuration(tmp_path)
    original = str(tmp_path / "workspace")
    agent = tmp_path / "agents/assistant.yaml"
    agent.write_text(agent.read_text() + "capabilities:\n  - capability: skills\n")
    project_path = tmp_path / "project-changed"
    project_path.mkdir()
    custom = tmp_path / "owner-only"
    for directory, skill in ((project_path, "project-skill"), (custom, "owner-skill")):
        resource = directory / ".agents" / "skills" / skill / "SKILL.md"
        resource.parent.mkdir(parents=True)
        resource.write_text(f"---\nname: {skill}\ndescription: Fixture skill.\n---\n")
    async with shared_server(tmp_path, configuration=root, skip_auth=True) as (_, app, client):
        lead = await app.create_thread(coordinator=True)
        worker = await app.create_thread(coordinator_thread_id=lead.thread_id)
        assert worker.configuration.working_directory_mode == "coordinator"
        assert worker.configuration.local_roots == (original,)
        assert (await app._threads.get(worker.thread_id)).configuration.local_roots == ()
        prefix, guest = await create_link(client, "thread", worker.thread_id)
        await app.mutate_configuration(
            relative_path="projects/main.yaml",
            request=ResourceMutationRequest(content=_project(project_path, {})),
        )
        shared = await client.get(prefix + "/threads", headers=guest)
        assert shared.status_code == 200
        assert shared.json()["threads"][0]["configuration"]["local_roots"] == []
        assert (await app.get_thread(worker.thread_id)).thread.configuration.local_roots == (str(project_path),)
        await app.update_thread_configuration(
            thread_id=lead.thread_id, mutation=mutation(1, local_roots=(str(custom),))
        )
        preview = await client.post(
            "/api/threads/configuration-preview", params={"coordinator_thread_id": lead.thread_id}, json={}
        )
        assert preview.status_code == 200
        assert preview.json()["configuration"]["local_roots"] == [str(custom)]
        assert preview.json()["provenance"]["local_roots"] == "coordinator"
        for params, included, excluded in (
            ({}, "project-skill", "owner-skill"),
            ({"coordinator_thread_id": lead.thread_id}, "owner-skill", "project-skill"),
        ):
            skills = await client.post("/api/threads/skills-preview", params=params, json={})
            assert skills.status_code == 200, skills.text
            names = {skill["name"] for skill in skills.json()["items"]}
            assert included in names and excluded not in names
        captured = await app._root_runs._executor.capture(thread_id=worker.thread_id, prompt="Worker input")
        assert captured.published.value.project_roots == (str(custom),)
        assert captured.published.value.coordinator_configuration_version == 2
        await app.update_thread_metadata(
            thread_id=lead.thread_id,
            mutation=ThreadMetadataMutation(
                expected_version=lead.metadata_version, patch=ThreadMetadataPatch(archived=True)
            ),
        )
        assert (await app.get_thread(worker.thread_id)).thread.configuration.local_roots == (str(custom),)
        detached = await app.update_thread_configuration(
            thread_id=worker.thread_id, mutation=mutation(1, working_directory_mode="custom")
        )
        assert detached.configuration.local_roots == (str(custom),)
        viewed = (await app.get_thread(worker.thread_id)).thread.configuration
        assert viewed.working_directory_mode == "custom"


async def test_coordinator_directory_expansion_flows_to_manual_and_automatic_runs_and_worker(tmp_path, monkeypatch):
    root = _write_configuration(tmp_path)
    agent = tmp_path / "agents/assistant.yaml"
    agent.write_text(agent.read_text() + "capabilities:\n  - capability: skills\n")
    roots = [tmp_path / f"root-{number}" for number in range(1, 7)]
    for directory in roots[:5]:
        directory.mkdir()
    primary = repository(roots[0] / "repo")
    (primary / "readme").write_text("Worktree fixture")
    commit(primary)
    git(primary, "worktree", "add", "-b", "secondary", str(roots[5]))
    skill = roots[5] / ".agents/skills/new-root/SKILL.md"
    skill.parent.mkdir(parents=True)
    skill.write_text("---\nname: new-root\ndescription: Skill in the added default root.\n---\n")
    before = tuple(map(str, roots[:3]))
    after = tuple(map(str, roots))
    followup_started, finish_followup = Event(), Event()

    async def stream(messages, info):
        if "ended a root operation" in str(messages[-1]):
            followup_started.set()
            await finish_followup.wait()
        yield "Completed"

    async def resolve(self, context, model_id):
        return FunctionModel(stream_function=stream)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    async with shared_server(tmp_path, configuration=root, skip_auth=True, share_computer=True) as (_, app, client):
        lead = await app.create_thread(
            coordinator=True,
            defaults=NewThreadDefaults(local_roots=before, environment_profile_id="environment-native"),
        )
        worker = await app.create_thread(
            coordinator_thread_id=lead.thread_id,
            defaults=NewThreadDefaults(environment_profile_id="environment-native"),
        )
        assert worker.configuration.local_roots == before

        async def capture(receipt_id):
            operation = await app.wait_root_operation(receipt_id)
            assert operation.status is RootOperationStatus.completed, operation.failure
            return await app.inspect_operation_configuration(receipt_id)

        previous = await app.submit_thread(thread_id=lead.thread_id, prompt="Before the directory change")
        old_capture = await capture(previous.receipt_id)
        assert old_capture.project_roots == before
        changed = await client.patch(
            f"/api/threads/{lead.thread_id}/configuration",
            json={
                "expected_version": 1,
                "patch": {"local_roots": list(after), "environment_bindings": [], "default_environment": "workspace-6"},
            },
        )
        assert changed.status_code == 200, changed.text
        assert changed.json()["configuration"]["version"] == 2
        for thread, mode in ((lead, "custom"), (worker, "coordinator")):
            detail = await client.get(f"/api/threads/{thread.thread_id}/configuration")
            assert detail.status_code == 200, detail.text
            configuration = detail.json()["next_run"]["configuration"]
            assert configuration["working_directory_mode"] == mode
            assert configuration["local_roots"] == list(after)
            assert configuration["default_environment"] == "workspace-6"
            skills = await app.skill_catalog(thread_id=thread.thread_id)
            assert "new-root" in {item.name for item in skills.items}
            links = await app.thread_links(thread.thread_id)
            assert links.worktree_mode_available
            assert [(Path(link.path), link.implicit) for link in links.worktrees] == [(roots[5], True)]

        manual = await app.submit_thread(thread_id=lead.thread_id, prompt="Manual send after directory change")
        assignment = await controller(app).send_thread_message(
            source_thread_id=lead.thread_id, thread_id=worker.thread_id, message="Check the expanded workspace"
        )
        assert assignment["mode"] == "run", assignment
        with fail_after(12):
            manual_capture = await capture(manual.receipt_id)
            worker_capture = await capture(assignment["receipt"]["receipt_id"])
            await followup_started.wait()
            followup = await app.active_root_operation(lead.thread_id)
            assert followup is not None and followup.receipt != manual
            finish_followup.set()
            followup_capture = await capture(followup.receipt.receipt_id)
        for current in (manual_capture, worker_capture, followup_capture):
            assert current.project_roots == after
            assert current.default_environment == "workspace-6"
        assert await app.inspect_operation_configuration(previous.receipt_id) == old_capture


async def test_http_project_move_resets_directories_and_preserves_acp_devices(tmp_path):
    root = _write_configuration(tmp_path)
    (tmp_path / "acp_agents").mkdir()
    peer = _resource()
    peer = peer.model_copy(update={"args": (peer.args[0], "ui", "use-http")})
    (tmp_path / "acp_agents/fixture.yaml").write_text(peer.model_dump_json(exclude_none=True))
    (tmp_path / "devices").mkdir()
    (tmp_path / "devices/build.yaml").write_text(device().model_dump_json())
    target_path = tmp_path / "target"
    target_path.mkdir()
    (tmp_path / "custom").mkdir()
    target = json.loads(
        _project(
            target_path,
            {"environment_bindings": [binding().model_dump(mode="json")], "default_environment": "build"},
        )
    )
    target.update(id="project-target", name="Target")
    (tmp_path / "projects/target.yaml").write_text(json.dumps(target))
    async with shared_server(tmp_path, configuration=root, skip_auth=True) as (_, app, client):
        assert (status := await app.status()).accepted_generation_digest, status.candidate_error_message
        native = await app.create_thread(defaults=NewThreadDefaults(local_roots=(str(tmp_path / "custom"),)))
        external_thread = await app.create_thread(defaults=NewThreadDefaults(agent_id="acp-fixture"))
        route = f"/api/threads/{native.thread_id}/configuration"
        invalid = await client.patch(
            route, json={"expected_version": 1, "patch": {"working_directory_mode": "project", "local_roots": []}}
        )
        assert 400 <= invalid.status_code < 500
        no_project = await client.patch(
            route, json={"expected_version": 1, "patch": {"working_directory_mode": "project", "project_id": None}}
        )
        assert no_project.json()["error"]["code"] == "thread_directory_source_invalid"
        transfer = {
            "expected_version": 1,
            "patch": {"project_id": "project-target", "working_directory_mode": "project"},
        }
        moved = await client.patch(route, json=transfer)
        assert moved.status_code == 200
        configuration = moved.json()["configuration"]
        assert configuration["local_roots"] == [str(tmp_path / "target")]
        assert configuration["environment_bindings"][0]["alias"] == "build"
        assert configuration["agent_source"] == native.configuration.agent_source.model_dump()
        assert configuration["environment_profile_id"] == native.configuration.environment_profile_id
        assert configuration["default_environment"] == "build"
        detached = await client.patch(
            route,
            json={
                "expected_version": 2,
                "patch": {"project_id": None, "local_roots": [str(tmp_path / "custom")]},
            },
        )
        assert detached.status_code == 200, detached.text
        configuration = detached.json()["configuration"]
        assert configuration["project_id"] is None
        assert configuration["working_directory_mode"] == "custom"
        assert configuration["local_roots"] == [str(tmp_path / "custom")]
        assert configuration["environment_bindings"] == []
        assert configuration["default_environment"] is None

        external_route = f"/api/threads/{external_thread.thread_id}/configuration"
        moved = await client.patch(external_route, json=transfer)
        assert moved.status_code == 200, moved.text
        assert moved.json()["configuration"]["default_environment"] == "build"
        assert (await app.acp_agent_options("acp-fixture", project_id="project-target")).scope
        blocked = await client.patch(
            external_route, json={"expected_version": 2, "patch": {"environment_profile_id": "environment-sandbox"}}
        )
        assert blocked.json()["error"]["code"] == "acp_requires_native_environment"

        owner = await app.create_thread(
            defaults=NewThreadDefaults(local_roots=(str(tmp_path / "custom"),)), coordinator=True
        )
        path = "/api/acp-agents/acp-fixture/options"
        ordinary_preview = await client.get(path, params={"project_id": "project-main"})
        worker_preview = await client.get(path, params={"coordinator_thread_id": owner.thread_id})
        assert ordinary_preview.status_code == 200, ordinary_preview.text
        assert worker_preview.status_code == 200, worker_preview.text
        assert ordinary_preview.json()["scope"] != worker_preview.json()["scope"]
        worker = await client.post(
            "/api/threads",
            json={
                "coordinator_thread_id": owner.thread_id,
                "defaults": {"agent_id": "acp-fixture"},
                "acp_options": {"scope": worker_preview.json()["scope"], "values": {}},
            },
        )
        assert worker.status_code < 300, worker.text
        assert worker.json()["configuration"]["local_roots"] == [str(tmp_path / "custom")]


async def test_legacy_backfill_uses_last_accepted_generation_and_preserves_version(tmp_path):
    root = _write_configuration(tmp_path)
    settings = _settings(tmp_path / "state")
    original = str(tmp_path / "workspace")
    diverged = str(tmp_path / "independent")
    new = tmp_path / "changed-in-yaml"
    async with open_harness_ui_app(settings, configuration_path=root) as app:
        lead = await app.create_thread(coordinator=True)
        worker = await app.create_thread(coordinator_thread_id=lead.thread_id)
        custom = await app.create_thread(defaults=NewThreadDefaults(local_roots=(diverged,)))
        projectless = await app.create_thread(defaults=NewThreadDefaults(project_id=None))
    engine = create_engine(f"sqlite:///{settings.storage.data_root / 'metadata.sqlite3'}")
    try:
        with engine.begin() as connection:
            connection.execute(
                text(
                    "UPDATE thread_configuration SET working_directory_mode = 'legacy', version = 8, browser_bindings_json = :bindings"
                ),
                {"bindings": json.dumps(["host"])},
            )
            connection.execute(
                text("UPDATE thread_configuration SET local_roots_json = :roots WHERE thread_id IN (:lead, :worker)"),
                {"roots": json.dumps([original]), "lead": lead.thread_id, "worker": worker.thread_id},
            )
    finally:
        engine.dispose()
    (tmp_path / "projects/main.yaml").write_text(_project(new, {}))
    async with open_harness_ui_app(settings, configuration_path=root) as app:
        for created, mode, expected in (
            (lead, "project", (str(new),)),
            (worker, "coordinator", (str(new),)),
            (custom, "custom", (diverged,)),
            (projectless, "custom", ()),
        ):
            current = (await app.get_thread(created.thread_id)).thread.configuration
            assert (current.working_directory_mode, current.local_roots, current.version) == (mode, expected, 8)
        assert not await app._store.threads.has_legacy_working_directories()


async def test_delayed_child_commit_rejects_changed_owner(tmp_path):
    root = _write_configuration(tmp_path)
    async with open_harness_ui_app(_settings(tmp_path / "state"), configuration_path=root) as app:
        lead = await app.create_thread(coordinator=True)
        worker = await app.create_thread(coordinator_thread_id=lead.thread_id)
        captured = await app._root_runs._executor.capture(thread_id=worker.thread_id, prompt="Worker input")
        owner_version = captured.published.value.coordinator_configuration_version
        assert owner_version == 1
        worker_head = await app._threads.get(worker.thread_id)
        child = await app._store.threads.create(
            thread_id="thread_child_followers",
            parent_thread_id=worker.thread_id,
            configuration=worker_head.configuration.model_copy(update={"working_directory_mode": "custom"}),
            initial_state=worker_head.initial_state,
        )
        previous = await app._store.child_executions.create(
            execution_id="execution-followers",
            parent_thread_id=worker.thread_id,
            child_thread_id=child.thread_id,
            child_run_id="run-followers",
            run_composition=captured.published.reference,
        )
        await app.update_thread_configuration(
            thread_id=lead.thread_id,
            mutation=mutation(owner_version, local_roots=()),
        )
        with pytest.raises(StoreConflictError, match="authority changed"):
            await app._store.child_executions.resume(
                previous_execution_id=previous.execution_id,
                execution_id="execution-successor",
                child_run_id="run-successor",
                run_composition=captured.published.reference,
                automatic_completion=ChildCompletionGuard(
                    generation_digest=captured.published.value.generation_digest,
                    parent_configuration_version=worker.configuration.version,
                    child_configuration_version=child.configuration.version,
                    coordinator_configuration_version=owner_version,
                ),
            )
