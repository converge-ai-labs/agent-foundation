"""Activity navigation partitions status before pagination and reads only retained metadata."""

from datetime import UTC, datetime

import httpx
import pytest
from a13n_harness_ui.environment_bindings import EnvironmentBindingSelection
from a13n_harness_ui.errors import HarnessUiError
from a13n_harness_ui.host_git import HostGit
from a13n_harness_ui.model_runtime import HarnessUiModelResolver
from a13n_harness_ui.storage.contracts import (
    GitBranchSnapshot,
    ThreadConfigurationMutation,
    ThreadConfigurationPatch,
    ThreadExecution,
)
from a13n_harness_ui.surfaces import NewThreadDefaults
from a13n_harness_ui.thread_link_models import WorktreeLink

from .protocol_test_support import listener_with_app
from .test_app import _DeferredReconstructor, _write_configuration
from .test_configuration_protocol import HEADERS
from .test_device_configuration import device
from .test_host_git import commit, git, repository
from .test_sharing_webui import create_link, shared_server

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]


async def test_status_partitions_off_page_attention_and_coordinator_workers(tmp_path, monkeypatch):
    configuration = _write_configuration(tmp_path)
    async with (
        listener_with_app(tmp_path, configuration_path=configuration) as (http, _, app),
        httpx.AsyncClient(base_url=http, headers=HEADERS, trust_env=False) as client,
    ):
        waiting = await app.create_thread(coordinator=True)
        working = await app.create_thread(coordinator=True)
        waiting_worker = await app.create_thread(coordinator_thread_id=waiting.thread_id)
        working_worker = await app.create_thread(coordinator_thread_id=working.thread_id)
        decision = await app.create_thread()
        failed = await app.create_thread()
        orphaned_attempt = await app.create_thread()
        unread = await app.create_thread()
        unread_state = await app.mark_thread_unread(unread.thread_id)
        run = ThreadExecution(execution_id="run-synthetic", status="preparing", submitted_at=datetime.now(UTC))
        await app._store.threads.save_execution(failed.thread_id, run)
        await app._store.threads.save_execution(failed.thread_id, run.model_copy(update={"status": "failed"}))
        await app._store.threads.save_execution(orphaned_attempt.thread_id, run)

        app._root_runs._executor._agents = _DeferredReconstructor()
        for thread in (waiting_worker, decision):
            receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Defer")
            assert (await app.wait_root_operation(receipt.receipt_id)).status == "suspended"
        await app.mark_thread_unread(decision.thread_id)
        newer = [await app.create_thread() for _ in range(3)]

        async def active_ids():
            return (working_worker.thread_id,)

        monkeypatch.setattr(app._root_runs, "active_thread_ids", active_ids)
        params = {"include_pending": True, "independent_only": True, "pinned": False, "limit": 1}

        async def activity(**extra):
            response = await client.get("/api/threads/activity", params={**params, **extra})
            assert response.is_success, response.text
            return response.json()

        def keyed(rows):
            return {row["thread"]["thread_id"]: row for row in rows}

        first = await activity()
        assert set(keyed(first["active_rows"])) == {working.thread_id}
        assert first["active_rows"][0]["active_worker_count"] == 1
        assert "archive" not in first["active_rows"][0]["available_actions"]
        pending = keyed(first["pending_rows"])
        assert set(pending) == {
            waiting.thread_id,
            decision.thread_id,
            failed.thread_id,
            orphaned_attempt.thread_id,
            unread.thread_id,
        }
        assert pending[waiting.thread_id]["waiting_worker"]
        assert pending[decision.thread_id]["pending_decision"]["count"] == 1
        assert pending[orphaned_attempt.thread_id]["thread"]["last_execution"]["status"] == "unknown"
        assert list(keyed(first["rows"])) == [newer[-1].thread_id]
        second = await activity(cursor=first["next_cursor"])
        assert second["active_rows"] == second["pending_rows"] == []
        assert list(keyed(second["rows"])) == [newer[-2].thread_id]

        reply = await client.post(
            "/api/threads/read",
            json={
                "threads": [
                    {
                        "thread_id": row["thread_id"],
                        "completion_version": 0,
                        "read_state_version": row["read_state_version"],
                    }
                    for row in (pending[decision.thread_id]["thread"], unread_state.model_dump(mode="json"))
                ]
            },
        )
        assert reply.is_success, reply.text
        changed = keyed((await activity())["pending_rows"])
        assert unread.thread_id not in changed
        assert decision.thread_id in changed and not changed[decision.thread_id]["thread"]["unread"]
        assert failed.thread_id in changed


async def test_branch_snapshot_precedence_updates_outside_activity_reads(tmp_path, monkeypatch):
    from pydantic_ai.models.function import FunctionModel

    primary = repository(tmp_path / "repo", branch="primary")
    (primary / "tracked.txt").write_text("fixture")
    commit(primary)
    linked = tmp_path / "linked"
    explicit = tmp_path / "explicit"
    git(primary, "worktree", "add", "-b", "linked-branch", str(linked))
    git(primary, "worktree", "add", "-b", "explicit-branch", str(explicit))
    configuration = _write_configuration(tmp_path)

    async def resolve(self, context, model_id):
        async def model(messages, info):
            yield "Done."

        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    async with shared_server(tmp_path, share_computer=True, configuration=configuration) as (_, app, client):
        defaults = NewThreadDefaults(local_roots=(str(primary),), environment_profile_id="environment-native")
        regular = await app.create_thread(defaults=defaults)
        worktree = await app.create_thread(defaults=defaults.model_copy(update={"local_roots": (str(linked),)}))
        owner = {"Authorization": "Bearer " + "owner-test-key"}

        async def row(thread_id):
            response = await client.post(
                "/api/threads/activity/lookup", json={"thread_ids": [thread_id]}, headers=owner
            )
            assert response.is_success, response.text
            return response.json()[0]

        assert (await row(regular.thread_id))["git_branch"] is None
        receipt = await app.submit_thread(thread_id=regular.thread_id, prompt="Observe during preparation")
        assert (await app.wait_root_operation(receipt.receipt_id)).status == "completed"
        assert (await row(regular.thread_id))["git_branch"] == "primary"
        await app.thread_links(worktree.thread_id)
        assert (await row(worktree.thread_id))["git_branch"] == "linked-branch"
        await app._thread_links.link(worktree.thread_id, "worktree", str(explicit), None, allow_host_git=True)
        assert (await row(worktree.thread_id))["git_branch"] == "explicit-branch"
        await app._thread_links.link(
            worktree.thread_id, "worktree", str(tmp_path / "missing"), None, allow_host_git=True
        )
        assert (await row(worktree.thread_id))["git_branch"] == "explicit-branch"
        git(explicit, "checkout", "--detach")
        response = await client.get(
            "/api/host/git/status", params={"path": str(explicit), "thread_id": worktree.thread_id}, headers=owner
        )
        assert response.is_success, response.text
        assert (await row(worktree.thread_id))["git_detached"]
        probe = HostGit.discover

        async def timed_out(self, path, **kwargs):
            if path == str(explicit):
                raise HarnessUiError("Git timed out", code="host_git_timeout")
            return await probe(self, path, **kwargs)

        with monkeypatch.context() as patch:
            patch.setattr(HostGit, "discover", timed_out)
            await app.thread_links(worktree.thread_id)
            assert (await row(worktree.thread_id))["git_detached"]

        stale_links = [
            link for link in await app._store.threads.links(worktree.thread_id) if isinstance(link, WorktreeLink)
        ]
        await app.unlink_thread_resource(worktree.thread_id, "worktree", str(explicit))
        # Even a probe whose initial stored snapshot is current cannot publish using obsolete links.
        current_thread = await app._store.threads.get(worktree.thread_id)
        assert current_thread is not None
        assert not await app._store.threads.save_git_branch_snapshot(
            current_thread, stale_links, GitBranchSnapshot(branch="old")
        )
        assert (await row(worktree.thread_id))["git_branch"] == "linked-branch"

        async def forbidden_git(*args, **kwargs):
            pytest.fail("Activity reads must not probe Git")

        monkeypatch.setattr(HostGit, "discover", forbidden_git)
        response = await client.get("/api/threads/activity", params={"include_pending": True}, headers=owner)
        assert response.is_success, response.text
        assert (await row(worktree.thread_id))["git_branch"] == "linked-branch"

        prefix, guest = await create_link(client, "thread", worktree.thread_id)
        for path in (prefix + "/threads", prefix + f"/threads/{worktree.thread_id}"):
            response = await client.get(path, headers=guest)
            assert response.is_success
            assert "git_branch" not in response.text and "linked-branch" not in response.text
            assert str(linked) not in response.text
        assert (await client.get("/api/threads/activity", headers=guest)).status_code in (401, 403, 404)


async def test_worker_branch_snapshot_tracks_inherited_primary_root_without_probing(tmp_path):
    primary = repository(tmp_path / "repo", branch="original")
    (primary / "tracked.txt").write_text("fixture")
    commit(primary)
    changed_root = tmp_path / "changed"
    git(primary, "worktree", "add", "-b", "updated", str(changed_root))
    configuration = _write_configuration(tmp_path)
    async with shared_server(tmp_path, share_computer=True, configuration=configuration) as (_, app, _):
        owner = await app.create_thread(
            coordinator=True,
            defaults=NewThreadDefaults(local_roots=(str(primary),), environment_profile_id="environment-native"),
        )
        worker = await app.create_thread(
            coordinator_thread_id=owner.thread_id,
            defaults=NewThreadDefaults(environment_profile_id="environment-native"),
        )
        assert worker.configuration.working_directory_mode == "coordinator"

        async def branch():
            (row,) = await app.lookup_thread_activity(thread_ids=(worker.thread_id,))
            assert row.thread.configuration.version == worker.configuration.version
            return row.git_branch

        await app.thread_links(worker.thread_id)
        assert await branch() == "original"
        await app.update_thread_configuration(
            thread_id=owner.thread_id,
            mutation=ThreadConfigurationMutation(
                expected_version=owner.configuration.version,
                patch=ThreadConfigurationPatch(local_roots=(str(changed_root),)),
            ),
        )
        assert await branch() is None
        await app.thread_links(worker.thread_id)
        assert await branch() == "updated"


async def test_activity_host_uses_accepted_devices_and_hides_them_from_guests(tmp_path):
    configuration = _write_configuration(tmp_path)
    folder = tmp_path / "devices"
    folder.mkdir()
    resource = device()
    (folder / "build.yaml").write_text(resource.model_dump_json())
    test_device = resource.model_copy(update={"id": "device-test", "device_id": "native-test", "name": "Test Device"})
    (folder / "test.yaml").write_text(test_device.model_dump_json())
    bindings = tuple(
        EnvironmentBindingSelection(device_id=device_id, alias=alias, working_directory=path)
        for device_id, alias, path in (
            ("device-build", "build", "/workspace/main"),
            ("device-build", "docs", "/workspace/docs"),
            ("device-test", "test", "/workspace/tests"),
        )
    )
    async with shared_server(tmp_path, configuration=configuration) as (_, app, client):
        local = await app.create_thread(
            defaults=NewThreadDefaults(
                local_roots=(str(tmp_path),), environment_bindings=bindings, default_environment="workspace"
            )
        )
        remote = await app.create_thread(
            defaults=NewThreadDefaults(local_roots=(), environment_bindings=bindings, default_environment="test")
        )
        rows = await app.lookup_thread_activity(thread_ids=(local.thread_id, remote.thread_id))
        by_id = {row.thread.thread_id: row for row in rows}
        local_row, remote_row = by_id[local.thread_id], by_id[remote.thread_id]
        assert not local_row.default_device_remote and local_row.default_device_name is None
        assert local_row.additional_device_count == 2
        assert remote_row.default_device_remote and remote_row.default_device_name == "Test Device"
        assert remote_row.additional_device_count == 1
        prefix, guest = await create_link(client, "thread", remote.thread_id)
        response = await client.get(prefix + f"/threads/{remote.thread_id}", headers=guest)
        assert response.is_success, response.text
        assert "Test Device" not in response.text and "default_device_name" not in response.text
        assert "/workspace/tests" not in response.text
