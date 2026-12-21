"""Browser selection follows the working source without becoming an Environment mount."""

from __future__ import annotations

import json

import pytest
from a13n_harness_ui.configuration.models import ProjectDefaults, ProjectResource
from a13n_harness_ui.environment_bindings import EnvironmentSelectionPatch
from a13n_harness_ui.schedules.controller import resolve_new_target
from a13n_harness_ui.schedules.models import NewThread
from a13n_harness_ui.storage.migration import DatabaseMigrator
from a13n_harness_ui.surfaces import NewThreadDefaults
from a13n_harness_ui.thread_service import project_defaults_patch
from alembic import command
from pydantic import ValidationError
from sqlalchemy import create_engine, text

from .test_browser_context import browser_context_text
from .test_device_configuration import device
from .test_sharing_webui import create_link, shared_server
from .test_working_directory_sources import mutation


def test_browser_only_project_validation_and_empty_defaults():
    recipe = {"schema_version": "1", "kind": "project", "id": "project-browser", "name": "Browser-only"}
    assert (
        ProjectResource.model_validate_json(
            json.dumps({**recipe, "defaults": {"browser_bindings": ["device-build"]}})
        ).roots
        == ()
    )
    for keys in ([], ["host"], ["device-build", "device-build"]):
        with pytest.raises(ValidationError):
            ProjectResource.model_validate_json(json.dumps({**recipe, "defaults": {"browser_bindings": keys}}))
    assert project_defaults_patch(ProjectDefaults(browser_bindings=())).working_directory_mode == "project"
    assert project_defaults_patch(ProjectDefaults()).is_empty


@pytest.mark.anyio
@pytest.mark.usefixtures("migrated_databases")
async def test_browser_only_project_worker_schedule_override_and_guest(tmp_path):
    from .test_app import _write_configuration

    config = _write_configuration(tmp_path)
    (tmp_path / "devices").mkdir()
    office = device().model_copy(update={"name": "Office Mac"})
    home = device().model_copy(update={"id": "device-home", "name": "Home Windows", "device_id": "native-home"})
    (tmp_path / "devices/build.yaml").write_text(office.model_dump_json())
    (tmp_path / "devices/home.yaml").write_text(home.model_dump_json())
    project_path = tmp_path / "projects/main.yaml"
    original = ("device-build", "device-home", "host")
    project = {
        "schema_version": "1",
        "kind": "project",
        "id": "project-main",
        "name": "Only browsers",
        "defaults": {"browser_bindings": original},
    }
    project_path.write_text(json.dumps(project))
    async with shared_server(tmp_path, configuration=config, skip_auth=True) as (_, app, client):
        source = await app._configurations.current()
        assert source is not None
        project_id = next(iter(source.projects))
        lead = await app.create_thread(defaults=NewThreadDefaults(project_id=project_id), coordinator=True)
        worker = await app.create_thread(coordinator_thread_id=lead.thread_id)
        independent = await app.create_thread(defaults=NewThreadDefaults(project_id=project_id, browser_bindings=()))
        assert lead.configuration.working_directory_mode == "project"
        assert worker.configuration.working_directory_mode == "coordinator"
        assert worker.configuration.browser_bindings == original
        assert independent.configuration.browser_bindings == ()
        assert (await app._threads.get(worker.thread_id)).configuration.browser_bindings == ()
        assert (await app._threads.get(lead.thread_id)).configuration.browser_bindings == ()
        _, scheduled = resolve_new_target(source, NewThread(project_id=project_id))
        assert scheduled.browser_bindings == original

        executor = app._root_runs._executor
        capture = await executor.capture(thread_id=worker.thread_id, prompt="Use this Thread's configured browsers")
        recipe = capture.published.value
        assert recipe.browser_bindings == original
        assert capture.browser_catalog.context is not None
        context = await browser_context_text(capture.browser_catalog.context)
        assert "Default browser: device-build." in context
        assert "device-build (Office Mac): offline" in context
        assert "device-home (Home Windows): offline" in context
        assert not recipe.project_roots and not recipe.environment_bindings and not recipe.session_versions
        async with executor._environments.side_preparation(recipe) as environment:
            assert environment.default_environment == "thread-files"
            assert "device-build" not in environment.environments

        captured = await executor.capture(
            thread_id=worker.thread_id,
            prompt="No browser for this Run",
            environment=EnvironmentSelectionPatch(browser_bindings=()),
        )
        assert captured.published.value.browser_bindings == ()
        assert (await app.get_thread(worker.thread_id)).thread.configuration.browser_bindings == original

        prefix, guest = await create_link(client, "thread", worker.thread_id)
        payload = (await client.get(prefix + "/threads", headers=guest)).json()["threads"][0]
        assert payload["configuration"].get("browser_bindings", []) == []
        assert all(key not in json.dumps(payload) for key in original[:-1])

        blocked = await client.delete("/api/configuration/sources/devices/build.yaml")
        assert blocked.status_code == 400
        assert (tmp_path / "devices/build.yaml").exists()

        # Old clients replace the three working-directory fields without changing the browser axis.
        changed = await app.update_thread_configuration(
            thread_id=worker.thread_id,
            mutation=mutation(1, local_roots=(), environment_bindings=(), default_environment=None),
        )
        assert changed.configuration.working_directory_mode == "custom"
        assert changed.configuration.browser_bindings == original
        await app.update_thread_configuration(
            thread_id=worker.thread_id, mutation=mutation(2, working_directory_mode="coordinator")
        )
        changed = await app.update_thread_configuration(
            thread_id=lead.thread_id, mutation=mutation(1, browser_bindings=())
        )
        assert changed.configuration.working_directory_mode == "custom"
        assert (await app.get_thread(worker.thread_id)).thread.configuration.browser_bindings == ()
        await app.update_thread_configuration(
            thread_id=lead.thread_id, mutation=mutation(2, working_directory_mode="project")
        )
        assert (await app.get_thread(worker.thread_id)).thread.configuration.browser_bindings == original

        # Deferred admission may use the previous composition without resolving follower headers.
        from a13n_harness_ui.composition.resolver import ThreadCompositionSelection

        stored = await app._threads.get(worker.thread_id)
        inherited = ThreadCompositionSelection.from_thread(stored).with_environment(None, captured=recipe)
        assert inherited.browser_bindings == original
        old_capture = recipe.model_dump(exclude={"browser_bindings"})
        assert type(recipe).model_validate(old_capture).browser_bindings == ("host",)

        ordinary = await app.create_thread(defaults=NewThreadDefaults(project_id=project_id))
        unlinked = await app.update_thread_configuration(
            thread_id=ordinary.thread_id, mutation=mutation(1, project_id=None)
        )
        assert unlinked.configuration.working_directory_mode == "custom"
        assert unlinked.configuration.browser_bindings == ("host",)


def test_browser_binding_migration_preserves_follower_headers(tmp_path):
    path = tmp_path / "metadata.sqlite3"
    migrator = DatabaseMigrator(path)
    migrator._run(lambda config: command.upgrade(config, "f0a2d4960b04"), write=True)
    engine = create_engine(f"sqlite:///{path}")
    try:
        with engine.begin() as connection:
            for mode in ("legacy", "custom", "project", "coordinator"):
                connection.execute(
                    text(
                        "INSERT INTO thread (thread_id, metadata_version, title, archived, created_at, updated_at, "
                        "initial_state_schema_version, initial_state_digest, continuation_schema_version, continuation_digest) "
                        "VALUES (:id, 1, :id, 0, '2026-01-01', '2026-01-01', '1', :initial, '1', :continuation)"
                    ),
                    {"id": mode, "initial": "a" * 64, "continuation": "b" * 64},
                )
                connection.execute(
                    text(
                        "INSERT INTO thread_configuration (thread_id, version, project_id, agent_source_kind, agent_source_id, "
                        "environment_profile_id, working_directory_mode, local_roots_json, harness_plugin_ids_json, "
                        "environment_run_extension_ids_json, mcp_server_ids_json) "
                        "VALUES (:mode, 2, 'project-main', 'agent', 'agent-main', 'environment-native', :mode, '[]', '[]', '[]', '[]')"
                    ),
                    {"mode": mode},
                )
        migrator.upgrade()
        migrator.upgrade()
        migrator.verify_current()
        with engine.connect() as connection:
            assert dict(
                connection.execute(
                    text("SELECT working_directory_mode, browser_bindings_json FROM thread_configuration")
                ).all()
            ) == {
                "legacy": '["host"]',
                "custom": '["host"]',
                "project": "[]",
                "coordinator": "[]",
            }
    finally:
        engine.dispose()
