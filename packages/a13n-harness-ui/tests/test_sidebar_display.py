"""Activity navigation partitions status before pagination and reads only retained metadata."""

from datetime import UTC, datetime, timedelta
from itertools import count

import httpx
import httpx2
import pytest
from a13n_harness_ui import github_link_status as github
from a13n_harness_ui import gitlab_link_status as gitlab
from a13n_harness_ui.environment_bindings import EnvironmentBindingSelection
from a13n_harness_ui.errors import HarnessUiError
from a13n_harness_ui.host_git import HostGit
from a13n_harness_ui.link_status import LinkStatus
from a13n_harness_ui.model_runtime import HarnessUiModelResolver
from a13n_harness_ui.storage.contracts import (
    GitBranchSnapshot,
    ThreadConfigurationMutation,
    ThreadConfigurationPatch,
    ThreadExecution,
)
from a13n_harness_ui.surfaces import NewThreadDefaults, ThreadMetadataMutation, ThreadMetadataPatch
from a13n_harness_ui.thread_link_models import LinkArtifactView, WorktreeLink
from anyio import create_task_group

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
        assert await app._store.threads.waiting_root_ids(coordinators=[waiting.thread_id]) == (
            waiting_worker.thread_id,
        )
        assert not await app._store.threads.waiting_root_ids(coordinators=[working.thread_id])
        lookup = await app.lookup_thread_activity(thread_ids=(waiting.thread_id, working.thread_id))
        assert {row.thread.thread_id for row in lookup if row.waiting_worker} == {waiting.thread_id}
        assert {row.thread.thread_id for row in lookup if row.active_worker_count} == {working.thread_id}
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


async def test_root_sidebar_pages_exclude_workers_and_preserve_active_owner_anchors(tmp_path, monkeypatch):
    configuration = _write_configuration(tmp_path)
    async with (
        listener_with_app(tmp_path, configuration_path=configuration) as (http, _, app),
        httpx.AsyncClient(base_url=http, headers=HEADERS, trust_env=False) as client,
    ):
        working = await app.create_thread(coordinator=True)
        archived = await app.create_thread(coordinator=True)
        archived_worker = await app.create_thread(coordinator_thread_id=archived.thread_id)
        await app.update_thread_metadata(
            thread_id=archived.thread_id,
            mutation=ThreadMetadataMutation(
                expected_version=archived.metadata_version, patch=ThreadMetadataPatch(archived=True)
            ),
        )
        starred = [await app.create_thread(coordinator=True) for _ in range(2)]
        for lead in starred:
            await app.update_thread_metadata(
                thread_id=lead.thread_id,
                mutation=ThreadMetadataMutation(
                    expected_version=lead.metadata_version, patch=ThreadMetadataPatch(starred=True)
                ),
            )
        app_chat = await app.create_thread(defaults=NewThreadDefaults(project_id="project-main"), app_id="fixture")
        await app.mark_thread_unread(app_chat.thread_id)
        await app.create_thread(defaults=NewThreadDefaults(project_id="project-main"), app_id="fixture", hidden=True)
        workers = [await app.create_thread(coordinator_thread_id=working.thread_id) for _ in range(7)]
        for lead in starred:
            await app.create_thread(coordinator_thread_id=lead.thread_id)
        projectless = await app.create_thread(defaults=NewThreadDefaults(project_id=None))
        await app._threads.bot_thread()

        async def active_ids():
            return workers[0].thread_id, archived_worker.thread_id

        monkeypatch.setattr(app._root_runs, "active_thread_ids", active_ids)

        async def activity(**params):
            response = await client.get("/api/threads/activity", params=params)
            assert response.is_success, response.text
            return response.json()

        def ids(page, key):
            return [row["thread"]["thread_id"] for row in page[key]]

        scope = {"independent_only": True, "pinned": False, "include_active": True}
        project = await activity(**scope, project_id="project-main", include_starred=True, limit=5)
        assert project["total"] == 4
        assert set(ids(project, "active_rows")) == {working.thread_id, archived.thread_id}
        for row in project["active_rows"]:
            assert row["thread"]["root_activity"]["state"] == "inactive"
            assert row["active_worker_count"] == 1
        assert set(ids(project, "starred_rows")) == {lead.thread_id for lead in starred}
        assert ids(project, "rows") == [app_chat.thread_id]
        assert project["next_cursor"] is None

        first = await activity(**scope, limit=3)
        assert first["total"] == 5
        assert ids(first, "rows") == [projectless.thread_id, app_chat.thread_id, starred[1].thread_id]
        older = await activity(**scope, limit=3, cursor=first["next_cursor"])
        assert ids(older, "rows") == [starred[0].thread_id]
        assert older["active_rows"] == [] and older["next_cursor"] is None
        assert (await activity(**scope, project_scope="projectless", limit=1))["next_cursor"] is None
        assert ids(await activity(**scope, include_pending=True), "active_rows") == [working.thread_id]

        await app.update_thread_metadata(
            thread_id=working.thread_id,
            mutation=ThreadMetadataMutation(
                expected_version=working.metadata_version, patch=ThreadMetadataPatch(pinned=True)
            ),
        )
        pinned = await activity(pinned=True, include_active=True, limit=1)
        assert ids(pinned, "rows") == [working.thread_id]
        assert pinned["rows"][0]["active_worker_count"] == 1
        assert pinned["total"] == 1 and pinned["next_cursor"] is None
        assert ids(await activity(**scope), "active_rows") == [archived.thread_id]


async def test_branch_snapshot_precedence_updates_outside_activity_reads(tmp_path, monkeypatch):
    from pydantic_ai.models.function import FunctionModel

    primary = repository(tmp_path / "repo", branch="primary")
    (primary / "tracked.txt").write_text("fixture")
    commit(primary)
    linked = tmp_path / "linked"
    explicit = tmp_path / "explicit"
    git(primary, "worktree", "add", "-b", "linked-branch", str(linked))
    git(primary, "worktree", "add", "-b", "main", str(explicit))
    configuration = _write_configuration(tmp_path)

    async def resolve(self, context, model_id):
        async def model(messages, info):
            yield "Done."

        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    async with shared_server(tmp_path, share_computer=True, configuration=configuration) as (_, app, client):
        defaults = NewThreadDefaults(local_roots=(str(primary),), environment_profile_id="environment-native")
        coordinator = await app.create_thread(defaults=defaults, coordinator=True)
        worker = await app.create_thread(
            coordinator_thread_id=coordinator.thread_id,
            defaults=NewThreadDefaults(environment_profile_id="environment-native"),
        )
        worktree = await app.create_thread(defaults=defaults.model_copy(update={"local_roots": (str(linked),)}))
        owner = {"Authorization": "Bearer " + "owner-test-key"}

        async def row(thread_id):
            response = await client.post(
                "/api/threads/activity/lookup", json={"thread_ids": [thread_id]}, headers=owner
            )
            assert response.is_success, response.text
            return response.json()[0]

        assert (await row(coordinator.thread_id))["git_branch"] is None
        receipt = await app.submit_thread(thread_id=coordinator.thread_id, prompt="Observe during preparation")
        assert (await app.wait_root_operation(receipt.receipt_id)).status == "completed"
        assert (await row(coordinator.thread_id))["git_branch"] == "primary"
        assert worker.configuration.working_directory_mode == "coordinator"
        await app.thread_links(worker.thread_id)
        assert (await row(worker.thread_id))["git_branch"] == "primary"
        await app.thread_links(worktree.thread_id)
        assert (await row(worktree.thread_id))["git_branch"] == "linked-branch"
        implicit_main = await app.create_thread(defaults=defaults.model_copy(update={"local_roots": (str(explicit),)}))
        await app.thread_links(implicit_main.thread_id)
        assert (await row(implicit_main.thread_id))["git_branch"] == "main"
        await app._thread_links.link(worktree.thread_id, "worktree", str(explicit), None, allow_host_git=True)
        assert (await row(worktree.thread_id))["git_branch"] == "main"
        await app._thread_links.link(
            worktree.thread_id, "worktree", str(tmp_path / "missing"), None, allow_host_git=True
        )
        assert (await row(worktree.thread_id))["git_branch"] == "main"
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

        # A local-only main repository omits master unless origin/HEAD identifies another default.
        git(primary, "checkout", "-b", "master")
        await app.thread_links(coordinator.thread_id)
        assert (await row(coordinator.thread_id))["git_branch"] is None
        git(primary, "update-ref", "refs/remotes/origin/trunk", "HEAD")
        git(primary, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/trunk")
        await app.thread_links(coordinator.thread_id)
        assert (await row(coordinator.thread_id))["git_branch"] == "master"
        git(primary, "checkout", "-b", "trunk")
        await app._thread_links.link(coordinator.thread_id, "worktree", str(linked), None, allow_host_git=True)
        explicit_link = await app._thread_links.link(
            coordinator.thread_id, "worktree", str(explicit), None, allow_host_git=True
        )
        assert (await row(coordinator.thread_id))["git_detached"]
        git(primary, "worktree", "remove", str(explicit))
        links = await app.thread_links(coordinator.thread_id)
        assert next(link.state for link in links.worktrees if link.path == explicit_link.path) == "removed"
        assert (await row(coordinator.thread_id))["git_branch"] == "linked-branch"
        await app.unlink_thread_resource(coordinator.thread_id, "worktree", str(linked))
        assert (await row(coordinator.thread_id))["git_branch"] is None

        async def forbidden_git(*args, **kwargs):
            pytest.fail("Activity reads must not probe Git")

        await app.update_thread_configuration(
            thread_id=coordinator.thread_id,
            mutation=ThreadConfigurationMutation(
                expected_version=coordinator.configuration.version,
                patch=ThreadConfigurationPatch(local_roots=(str(linked),)),
            ),
        )
        with monkeypatch.context() as patch:
            patch.setattr(HostGit, "discover", forbidden_git)
            patch.setattr(HostGit, "is_default_branch", forbidden_git)
            response = await client.get("/api/threads/activity", params={"include_pending": True}, headers=owner)
            assert response.is_success, response.text
            assert (await row(worktree.thread_id))["git_branch"] == "linked-branch"
            inherited = await row(worker.thread_id)
            assert inherited["thread"]["configuration"]["version"] == worker.configuration.version
            assert inherited["git_branch"] is None
        await app.thread_links(worker.thread_id)
        assert (await row(worker.thread_id))["git_branch"] == "linked-branch"

        prefix, guest = await create_link(client, "thread", worktree.thread_id)
        for path in (prefix + "/threads", prefix + f"/threads/{worktree.thread_id}"):
            response = await client.get(path, headers=guest)
            assert response.is_success
            assert "git_branch" not in response.text and "linked-branch" not in response.text
            assert str(linked) not in response.text
        assert (await client.get("/api/threads/activity", headers=guest)).status_code in (401, 403, 404)


async def test_activity_urls_merge_retained_status_without_enrichment_or_guest_exposure(tmp_path, monkeypatch):
    mr = "https://gitlab.com/example/project/-/merge_requests/12/diffs#code"
    newer_pr = "https://github.com/example/project/pull/13"
    issue = "https://enterprise-test.ghe.com/example/project/issues/14"
    work_item = "https://gitlab.com/example/project/-/work_items/16"
    discussion = "https://github.com/example/project/discussions/15"
    generic = "https://example.net/private"
    title = "Private merge request title"
    requests = []

    async def fetch_mr(client, target):
        requests.append((target.artifact.kind, target.artifact.number))
        return target.artifact.model_copy(update={"status": "merged", "title": title})

    async def fetch_github(client, resource, token):
        raise httpx2.ConnectError("offline")

    monkeypatch.setattr(gitlab, "fetch", fetch_mr)
    monkeypatch.setattr(github, "fetch", fetch_github)
    monkeypatch.delenv("GH_TOKEN", raising=False)
    monkeypatch.delenv("GITHUB_TOKEN", raising=False)
    async with shared_server(tmp_path) as (_, app, client):
        thread = await app.create_thread()
        other = await app.create_thread()
        thread_id = thread.thread_id
        before = await app._store.threads.get(thread_id)
        owner = {"Authorization": "Bearer " + "owner-test-key"}
        ticks = count()

        class Clock(datetime):
            @classmethod
            def now(cls, tz):
                return datetime(2026, 1, 1, tzinfo=tz) + timedelta(seconds=next(ticks))

        async def no_worktrees(*args, **kwargs):
            pytest.fail("Registering a URL must not probe worktrees")

        with monkeypatch.context() as patch:
            patch.setattr("a13n_harness_ui.storage.repositories.datetime", Clock)
            patch.setattr(app._thread_links, "_worktrees", no_worktrees)
            # Let the scheduled task finish by joining its group, without clock-based polling.
            async with create_task_group() as tasks:
                patch.setattr(app._thread_links, "_tasks", tasks)
                await app._thread_links.link(thread_id, "url", generic, "Read me", allow_host_git=False)
                assert app._thread_links._refresh_count == 0
                await app._thread_links.link(thread_id, "url", work_item, None, allow_host_git=False)
                assert app._thread_links._refresh_count == 0
                original = await app._thread_links.link(thread_id, "url", mr, None, allow_host_git=False)
            for url in (newer_pr, issue, discussion):
                await app._store.threads.link(thread_id, "url", url, None)
        assert requests == [("mr", 12)]
        statuses = app._thread_links._link_status
        statuses._statuses.clear()
        saved = next(
            link for link in (await app._store.threads.url_links_for_threads((thread_id,)))[thread_id] if link.url == mr
        )
        assert saved.updated_at == original.updated_at
        assert saved.status_snapshot == LinkArtifactView(
            provider="gitlab", kind="mr", project_label="example/project", number=12, status="merged", title=title
        )
        after = await app._store.threads.get(thread_id)
        assert (after.touched_at, after.metadata_version) == (before.touched_at, before.metadata_version)

        async def lookup():
            response = await client.post(
                "/api/threads/activity/lookup", headers=owner, json={"thread_ids": [thread_id, other.thread_id]}
            )
            assert response.is_success, response.text
            return {row["thread"]["thread_id"]: row["url_links"] for row in response.json()}

        async def forbidden(*args, **kwargs):
            pytest.fail("Activity reads must not look up artifact status")

        with monkeypatch.context() as patch:
            patch.setattr(LinkStatus, "observations", forbidden)
            rows = await lookup()
            links = rows[thread_id]
            assert [link["url"] for link in links] == [newer_pr, mr, issue, work_item, discussion, generic]
            assert [link["artifact"]["number"] if link["artifact"] else None for link in links] == [
                13,
                12,
                14,
                16,
                15,
                None,
            ]
            assert links[1]["artifact"]["title"] == title and links[1]["artifact"]["status"] == "merged"
            assert links[-1]["label"] == "Read me"
            assert rows[other.thread_id] == []
            response = await client.get("/api/threads/activity", headers=owner)
            assert response.is_success, response.text
            assert (
                next(row["url_links"] for row in response.json()["rows"] if row["thread"]["thread_id"] == thread_id)
                == links
            )

        title = "Latest cached title"
        async with httpx2.AsyncClient() as provider_client:
            await statuses.status(provider_client, mr)
        assert (await lookup())[thread_id][1]["artifact"]["title"] == title
        await app.thread_links(thread_id, refresh="sync")
        statuses._statuses.clear()
        assert (await lookup())[thread_id][1]["artifact"]["title"] == title

        prefix, guest = await create_link(client, "thread", thread_id)
        for path in (prefix + "/threads", prefix + f"/threads/{thread_id}"):
            response = await client.get(path, headers=guest)
            assert response.is_success, response.text
            assert "url_links" not in response.text and mr not in response.text and title not in response.text
        response = await client.post("/api/threads/activity/lookup", headers=guest, json={"thread_ids": [thread_id]})
        assert response.status_code in (401, 403, 404)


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
