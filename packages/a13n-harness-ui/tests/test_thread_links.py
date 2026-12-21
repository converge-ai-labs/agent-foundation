from __future__ import annotations

import re
from pathlib import Path

import pytest
from a13n_harness.content import request_input_content
from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.errors import ThreadError
from a13n_harness_ui.model_runtime import HarnessUiModelResolver
from a13n_harness_ui.surfaces import BranchRequest, NewThreadDefaults, RootOperationStatus
from pydantic_ai.messages import ModelMessagesTypeAdapter, ModelRequest
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

from .test_app import _settings, _write_configuration
from .test_host_git import commit, git, repository
from .test_sharing_webui import create_link, shared_server

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]


async def test_tools_project_updates_fork_and_branch_independently(tmp_path, monkeypatch):
    captures = []
    url = "https://example.com/handbook"
    projected = []

    async def resolve(self, context, model_id):
        async def model(messages, info):
            assert {"link_thread_resource", "unlink_thread_resource"} <= {tool.name for tool in info.function_tools}
            captures.append(ModelMessagesTypeAdapter.dump_json(messages).decode())
            projected.append(
                [
                    block
                    for message in messages
                    if isinstance(message, ModelRequest)
                    for item in request_input_content(message)
                    if isinstance(item.value, str)
                    for block in re.findall(
                        r'<thread-links thread_id="[^"]+">.*?</thread-links>', item.value, re.DOTALL
                    )
                ]
            )
            if len(captures) == 1:
                yield {
                    0: DeltaToolCall(
                        name="link_thread_resource",
                        json_args='{"kind":"url","target":"HTTPS://EXAMPLE.COM:443/handbook","label":"Guide"}',
                        tool_call_id="link",
                    )
                }
            else:
                yield "Done."

        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    configuration = _write_configuration(tmp_path)
    settings = _settings(tmp_path / "data").model_copy(update={"pricing_auto_update": False})
    async with open_harness_ui_app(
        settings, configuration_path=configuration, host_mode="webui", instrumentation=None
    ) as app:
        source = await app.create_thread()
        thread_id = source.thread_id
        receipt = await app.submit_thread(thread_id=thread_id, prompt="Save the handbook", input_surface="webui")
        outcome = await app.wait_root_operation(receipt.receipt_id)
        assert outcome.status is RootOperationStatus.completed, outcome.failure
        empty = f'<thread-links thread_id="{thread_id}">\n\n</thread-links>'
        assert projected[0] == []
        assert len(projected[1]) == 1
        assert f'<url url="{url}" label="Guide" />' in projected[1][-1]
        assert "?native=changes&native_path=" in captures[1]
        saved = await app._store.threads.links(thread_id)
        assert saved[0].url == url
        assert await app._thread_links.link(thread_id, "url", url, "Guide", allow_host_git=False) == saved[0]
        updated = await app._thread_links.link(thread_id, "url", url, "Updated label", allow_host_git=False)
        assert updated.created_at == saved[0].created_at
        assert updated.updated_at > saved[0].updated_at
        points = await app.branch_points(thread_id)
        branched = await app.branch_thread(
            thread_id,
            BranchRequest(expected_continuation_id=points.source, turn_key=next(iter(points.points)), side="after"),
        )
        forked = await app.fork_thread(thread_id)
        assert await app._store.threads.links(branched.thread_id) == (updated,)
        assert await app._store.threads.links(forked.thread_id) == (updated,)
        assert await app._thread_links.unlink(thread_id, "url", url)
        assert not await app._thread_links.unlink(thread_id, "url", url)
        assert await app._store.threads.links(thread_id) == ()
        assert await app._store.threads.links(branched.thread_id) == (updated,)
        assert await app._store.threads.links(forked.thread_id) == (updated,)
        receipt = await app.submit_thread(thread_id=thread_id, prompt="Next turn", input_surface="webui")
        assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
        assert projected[-1] == [*projected[1], empty]
        receipt = await app.submit_thread(thread_id=thread_id, prompt="Unchanged", input_surface="webui")
        assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
        assert projected[-1] == projected[-2]


async def test_worktree_status_canonicalization_and_mode_do_not_expand_roots(tmp_path, monkeypatch):
    captures = []

    async def resolve(self, context, model_id):
        async def model(messages, info):
            captures.append(ModelMessagesTypeAdapter.dump_json(messages).decode())
            yield "Done."

        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    configuration = _write_configuration(tmp_path)
    root = repository(tmp_path / "repo")
    (root / "nested").mkdir()
    (root / "nested" / "file").write_text("test\n")
    commit(root)
    linked = tmp_path / "feature"
    git(root, "worktree", "add", "-b", "feature", str(linked))
    async with open_harness_ui_app(
        _settings(tmp_path / "data"),
        configuration_path=configuration,
        host_mode="webui",
        share_computer=True,
        instrumentation=None,
    ) as app:
        source = await app.create_thread(
            defaults=NewThreadDefaults(local_roots=(str(root),), environment_profile_id="environment-native")
        )
        scope = NewThreadDefaults(local_roots=(str(linked),), environment_profile_id="environment-native")
        linked_chat = await app.create_thread(defaults=scope)
        implicit = (await app.thread_links(linked_chat.thread_id)).worktrees
        assert len(implicit) == 1 and implicit[0].implicit and implicit[0].branch == "feature"
        secondary_default = await app.create_thread(
            defaults=NewThreadDefaults(
                local_roots=(str(root), str(linked)),
                default_environment="workspace-2",
                environment_profile_id="environment-native",
            )
        )
        secondary_implicit = (await app.thread_links(secondary_default.thread_id)).worktrees
        assert (
            len(secondary_implicit) == 1
            and secondary_implicit[0].implicit
            and secondary_implicit[0].branch == "feature"
        )
        thread_files_default = await app.create_thread(
            defaults=NewThreadDefaults(
                local_roots=(str(linked),),
                default_environment="thread-files",
                environment_profile_id="environment-native",
            )
        )
        thread_files_view = await app.thread_links(thread_files_default.thread_id)
        assert thread_files_view.worktrees == () and not thread_files_view.worktree_mode_available
        explicit = await app._thread_links.link(
            linked_chat.thread_id, "worktree", str(linked), None, allow_host_git=True
        )
        merged = (await app.thread_links(linked_chat.thread_id)).worktrees
        assert len(merged) == 1 and not merged[0].implicit
        nested = await app._thread_links.link(
            source.thread_id, "worktree", str(linked / "nested"), None, allow_host_git=True
        )
        assert nested == await app._thread_links.link(
            source.thread_id, "worktree", str(linked), None, allow_host_git=True
        )
        assert Path(nested.path).samefile(linked)
        assert explicit.path == nested.path
        git(linked, "checkout", "--detach")
        view = await app.thread_links(source.thread_id)
        assert view.worktrees[0].state == "detached"
        git(root, "worktree", "remove", str(linked))
        view = await app.thread_links(source.thread_id)
        assert view.worktrees[0].state == "removed"
        receipt = await app.submit_thread(
            thread_id=source.thread_id, prompt="Make the change", mode="worktree", input_surface="webui"
        )
        outcome = await app.wait_root_operation(receipt.receipt_id)
        assert outcome.status is RootOperationStatus.completed, outcome.failure
        assert "Work in an isolated linked Git worktree" in captures[-1]
        assert "link_thread_resource" in captures[-1]
        assert (
            await app.get_thread(source.thread_id)
        ).thread.configuration.local_roots == source.configuration.local_roots
        not_git = tmp_path / "not-git"
        not_git.mkdir()
        plain = await app.create_thread(
            defaults=NewThreadDefaults(local_roots=(str(not_git),), environment_profile_id="environment-native")
        )
        with pytest.raises(ThreadError) as error:
            await app.submit_thread(
                thread_id=plain.thread_id, prompt="Make the change", mode="worktree", input_surface="webui"
            )
        assert error.value.code == "worktree_mode_unavailable"


@pytest.mark.parametrize(
    "url", ["https://github.com/org/private/issues/23", "https://gitlab.com/org/private/-/issues/23"]
)
async def test_guest_cannot_read_unlink_or_probe_owner_status(tmp_path, monkeypatch, url):
    from a13n_harness_ui.link_status import LinkStatus

    probes = []

    async def statuses(self, urls):
        targets = list(urls)
        probes.extend(targets)
        return [None for _ in targets]

    monkeypatch.setattr(LinkStatus, "observations", statuses)
    async with shared_server(tmp_path, share_computer=True) as (_, app, client):
        thread_id = (await app.create_thread()).thread_id
        body = {"kind": "url", "target": url}
        await app._store.threads.link(thread_id, "url", url, None)
        owner_route = f"/api/threads/{thread_id}/links"
        prefix, guest = await create_link(client, "thread", thread_id, permission="prompt")
        for route in (owner_route, f"{prefix}/threads/{thread_id}/links"):
            assert (await client.get(route, headers=guest)).status_code in (401, 403, 404)
            assert (await client.request("DELETE", route, json=body, headers=guest)).status_code in (401, 403, 404, 405)
        share_thread = await client.get(f"{prefix}/threads/{thread_id}", headers=guest)
        assert share_thread.is_success and url not in share_thread.text
        assert probes == []
        owner = {"Authorization": "Bearer " + "owner-test-key"}
        viewed = await client.get(owner_route, headers=owner)
        assert viewed.status_code == 200 and viewed.json()["urls"][0]["url"] == url
        assert probes == [url]
        assert (await client.request("DELETE", owner_route, json=body, headers=owner)).status_code == 204
        assert await app._store.threads.links(thread_id) == ()


async def test_background_links_return_cached_targets_and_signal_only_changes(tmp_path, monkeypatch):
    from a13n_harness_ui import github_link_status as github
    from a13n_harness_ui import thread_links
    from anyio import Event, fail_after

    monkeypatch.setattr(thread_links, "_MAX_REFRESHES", 2)
    started, release = Event(), Event()
    calls = []

    async def fetch(client, resource, token):
        calls.append(resource)
        started.set()
        await release.wait()
        return resource.artifact().model_copy(update={"status": "open", "title": "Ready"})

    async def no_token(self, host):
        return None

    monkeypatch.setattr(github, "fetch", fetch)
    monkeypatch.setattr(github.Credentials, "token", no_token)
    async with shared_server(tmp_path, share_computer=True) as (_, app, client):
        first, other, deferred = [(await app.create_thread()).thread_id for _ in range(3)]
        target = "https://github.com/example/project/pull/8"
        params = {"refresh": "background"}
        headers = {"Authorization": "Bearer owner-test-key"}
        # Multiple targets must not turn an unchanged refresh into another links hint.
        await app._store.threads.link(deferred, "url", "https://example.com/guide", None)
        for thread_id in (first, other, deferred):
            await app._store.threads.link(thread_id, "url", target, None)
        save_statuses = app._store.threads.save_url_link_statuses

        async def save_with_cas_loss(thread_id, updates):
            if thread_id == first:
                return False
            return await save_statuses(thread_id, updates)

        monkeypatch.setattr(app._store.threads, "save_url_link_statuses", save_with_cas_loss)
        refreshed = Event()
        refresh = app._thread_links._refresh

        async def observe_refresh(thread_id, *args):
            await refresh(thread_id, *args)
            if thread_id == deferred:
                refreshed.set()

        monkeypatch.setattr(app._thread_links, "_refresh", observe_refresh)
        async with app.summary_events() as summary:
            with fail_after(5):
                for thread_id in (first, first, other):
                    response = await client.get(f"/api/threads/{thread_id}/links", params=params, headers=headers)
                    assert response.status_code == 200, response.text
                    assert response.json()["urls"][0]["artifact"]["title"] is None
                await started.wait()
                waiting = await client.get(f"/api/threads/{deferred}/links", params=params, headers=headers)
                assert waiting.json()["refresh_deferred"] is True
                release.set()
                observed = []
                while len(observed) < 2:
                    event = await summary.receive()
                    if event.kind == "thread_links":
                        observed.append(event.thread_id)
                assert set(observed) == {first, other}
                updated = await client.get(f"/api/threads/{deferred}/links", params=params, headers=headers)
                assert updated.json()["refresh_deferred"] is False
                assert updated.json()["urls"][0]["artifact"]["title"] == "Ready"
                await refreshed.wait()
                event = await summary.receive()
                assert event.kind == "thread_links" and event.thread_id == deferred
                refreshed = Event()
                await client.get(f"/api/threads/{deferred}/links", params=params, headers=headers)
                await refreshed.wait()
                boundary = app._summary_hub.cursor.sequence
                while event.sequence < boundary:
                    event = await summary.receive()
                    assert event.kind != "thread_links"
            assert len(calls) == 1


@pytest.mark.parametrize(
    ("provider", "failure", "cold"),
    [
        ("github", 401, False),
        ("github", 403, True),
        ("github", 404, True),
        ("gitlab", 401, False),
        ("gitlab", 403, False),
        ("gitlab", 404, True),
        ("gitlab", 429, True),
        ("gitlab", "network", True),
    ],
)
async def test_provider_errors_update_retained_sidebar_snapshots(tmp_path, monkeypatch, provider, failure, cold):
    import httpx2
    from a13n_harness_ui import link_status
    from a13n_harness_ui.host_git import HostGit
    from a13n_harness_ui.thread_link_models import UrlLink
    from a13n_harness_ui.thread_links import ThreadLinks

    monkeypatch.setenv("GH_TOKEN", "github-fixture")
    monkeypatch.setenv("GITLAB_TOKEN", "gitlab-fixture")
    monkeypatch.delenv("GITLAB_HOST", raising=False)
    monkeypatch.delenv("GITLAB_SUBFOLDER", raising=False)
    now, failing = 0.0, False
    monkeypatch.setattr(link_status, "monotonic", lambda: now)
    base = (
        "https://github.com/team/private/issues" if provider == "github" else "https://gitlab.com/team/private/-/issues"
    )
    target, sibling, cold_sibling = (f"{base}/{number}" for number in (7, 8, 9))
    alias = target + "?tab=discussion#comment"
    if provider == "gitlab":
        alias = alias.replace("/private/", "/%70rivate/")
    other = (
        "https://gitlab.com/team/other/-/issues/10"
        if provider == "github"
        else "https://github.com/team/other/issues/10"
    )
    original_client = httpx2.AsyncClient

    def handle(request):
        number = int(request.url.path.rsplit("/", 1)[1])
        assert request.headers["authorization"] == (
            "Bearer github-fixture" if "github" in request.url.host else "Bearer gitlab-fixture"
        )
        if failing and number == 7:
            if failure == "network":
                raise httpx2.ConnectError("offline", request=request)
            return httpx2.Response(failure)
        return httpx2.Response(200, json={"title": f"Private title {number}", "state": "closed"})

    class ProviderClient(original_client):
        def __init__(self, **kwargs):
            super().__init__(transport=httpx2.MockTransport(handle), **kwargs)

    monkeypatch.setattr(link_status.httpx2, "AsyncClient", ProviderClient)
    async with shared_server(tmp_path) as (_, app, client):
        repo = app._store.threads
        thread_id = (await app.create_thread()).thread_id
        sibling_thread_id = (await app.create_thread()).thread_id
        await repo.link(thread_id, "url", target, "Bookmark label")
        for url in (alias, sibling, cold_sibling, other):
            await repo.link(sibling_thread_id, "url", url, None)
        await app.thread_links(thread_id)
        await app.thread_links(sibling_thread_id)
        statuses = app._thread_links._link_status
        if cold:
            statuses._statuses.clear()
        else:
            resource = link_status._parse(cold_sibling)
            del statuses._statuses[resource]

        now, failing = 61.0, True
        response = (await app.thread_links(thread_id)).urls[0]
        cleared = failure == 401 or (provider == "gitlab" and failure in (403, 404))
        assert response.artifact is not None and response.artifact.number == 7 and response.label == "Bookmark label"
        assert (response.artifact.title, response.artifact.status) == (
            (None, None) if cleared else ("Private title 7", "closed")
        )
        expected = {
            target: not cleared,
            alias: not cleared,
            sibling: failure != 401,
            cold_sibling: failure != 401,
            other: True,
        }
        ids = (thread_id, sibling_thread_id)
        retained = await repo.url_links_for_threads(ids)
        # A fresh service instance has no observations or revoked bindings to mask retained snapshots.
        fresh = ThreadLinks(repo, HostGit(enabled=False), changed=lambda _: None)
        owner = {"Authorization": "Bearer " + "owner-test-key"}
        activity = await client.post("/api/threads/activity/lookup", headers=owner, json={"thread_ids": ids})
        assert activity.is_success, activity.text
        sidebar = {url["url"]: url["artifact"] for row in activity.json() for url in row["url_links"]}
        for links in retained.values():
            for link in links:
                assert isinstance(link, UrlLink) and (link.status_snapshot is not None) is expected[link.url]
            for view in fresh.activity_urls(links):
                assert view.artifact is not None
                assert (view.artifact.title is not None) is expected[view.url]
                assert (view.artifact.status is not None) is expected[view.url]
                assert sidebar[view.url] == view.artifact.model_dump()


async def test_successful_refresh_replaces_retained_gitlab_title_and_unmapped_state(tmp_path, monkeypatch):
    import httpx2
    from a13n_harness_ui import gitlab_link_status as gitlab
    from a13n_harness_ui import link_status
    from a13n_harness_ui.host_git import HostGit
    from a13n_harness_ui.thread_links import ThreadLinks

    monkeypatch.setenv("GITLAB_TOKEN", "gitlab-fixture")
    monkeypatch.delenv("GITLAB_HOST", raising=False)
    monkeypatch.delenv("GITLAB_SUBFOLDER", raising=False)
    now = 0.0
    monkeypatch.setattr(link_status, "monotonic", lambda: now)
    replies = iter(
        [
            (200, {"title": "Original title", "state": "opened"}),
            (200, {"title": "Renamed title", "state": "locked"}),
            (429, None),
            (429, None),
            ("network", None),
        ]
    )
    requests = []

    def handle(request):
        code, data = next(replies)
        requests.append(code)
        if code == "network":
            raise httpx2.ConnectError("offline", request=request)
        return httpx2.Response(code, json=data)

    fetch = gitlab.fetch
    async with (
        httpx2.AsyncClient(transport=httpx2.MockTransport(handle)) as provider,
        shared_server(tmp_path) as (_, app, _),
    ):

        async def fetch_fixture(_client, target):
            return await fetch(provider, target)

        monkeypatch.setattr(gitlab, "fetch", fetch_fixture)
        repo = app._store.threads
        thread_id = (await app.create_thread()).thread_id
        url = "https://gitlab.com/group/project/-/merge_requests/12"
        await repo.link(thread_id, "url", url, None)
        await app.thread_links(thread_id)
        retained = (await repo.url_links_for_threads((thread_id,)))[thread_id][0].status_snapshot
        assert retained is not None and (retained.title, retained.status) == ("Original title", "open")

        now = 61.0
        refreshed = (await app.thread_links(thread_id)).urls[0].artifact
        assert refreshed is not None and (refreshed.title, refreshed.status) == ("Renamed title", None)
        cold = ThreadLinks(repo, HostGit(enabled=False), changed=lambda _: None)
        assert (await cold.read_activity_urls((thread_id,)))[thread_id][0].artifact == refreshed

        now = 122.0
        assert (await app.thread_links(thread_id)).urls[0].artifact == refreshed
        assert app._thread_links._link_status.cached_observation(url).fetched
        for _ in (429, "network"):
            cold = ThreadLinks(repo, HostGit(enabled=False), changed=lambda _: None)
            assert (await cold.view(thread_id)).urls[0].artifact == refreshed
            assert not cold._link_status.cached_observation(url).fetched
        assert (await repo.url_links_for_threads((thread_id,)))[thread_id][0].status_snapshot == refreshed
        assert requests == [200, 200, 429, 429, "network"]


async def test_unavailable_snapshot_cannot_return_from_an_older_batch_after_eviction(tmp_path, monkeypatch):
    import httpx2
    from a13n_harness_ui import gitlab_link_status as gitlab
    from a13n_harness_ui import link_status
    from anyio import Event, create_task_group, fail_after

    clock = 0.0
    monkeypatch.setattr(link_status, "monotonic", lambda: clock)
    monkeypatch.setattr(link_status, "_CACHE_LIMIT", 1)
    base = "https://gitlab.com/group/project/-/issues"
    target, slow, extra = (f"{base}/{number}" for number in (7, 8, 9))
    started, cached_read, release = Event(), Event(), Event()

    async def fetch(client, resource):
        number = resource.artifact.number
        if number == 8:
            started.set()
            await release.wait()
        if number == 7 and clock > 0:
            httpx2.Response(404, request=httpx2.Request("GET", resource.request_url)).raise_for_status()
        return resource.artifact.model_copy(update={"title": "Private title", "status": "open"})

    monkeypatch.setattr(gitlab, "fetch", fetch)
    async with shared_server(tmp_path) as (_, app, _):
        repo = app._store.threads
        pending, unavailable, evict = [(await app.create_thread()).thread_id for _ in range(3)]
        await repo.link(unavailable, "url", target, None)
        await app.thread_links(unavailable)
        await repo.link(pending, "url", target, None)
        await app.thread_links(pending)
        await repo.link(pending, "url", slow, None)
        await repo.link(evict, "url", extra, None)
        sync, cached = [], []
        worktrees = app._thread_links._worktrees

        async def resolve_worktrees(*args, mode):
            if mode == "cached":
                cached_read.set()
                await release.wait()
            return await worktrees(*args, mode=mode)

        monkeypatch.setattr(app._thread_links, "_worktrees", resolve_worktrees)
        monkeypatch.setattr(app._thread_links, "_tasks", None)

        async def refresh():
            sync.extend((await app.thread_links(pending)).urls)

        async def preview():
            cached.extend((await app.thread_links(pending, refresh="background")).urls)

        with fail_after(5):
            async with create_task_group() as tasks:
                tasks.start_soon(refresh)
                tasks.start_soon(preview)
                await started.wait()
                await cached_read.wait()
                clock = 61.0
                assert (await app.thread_links(unavailable)).urls[0].artifact.title is None
                await app.thread_links(evict)
                release.set()
        for result in (sync, cached):
            view = next(link for link in result if link.url == target)
            assert view.artifact.title is None and view.artifact.status is None
        links = await repo.url_links_for_threads((pending, unavailable))
        assert all(link.status_snapshot_json is None for rows in links.values() for link in rows if link.url == target)


async def test_revocation_uses_each_retained_gitlab_binding_after_config_changes(tmp_path, monkeypatch):
    import httpx2
    from a13n_harness_ui import gitlab_link_status as gitlab
    from a13n_harness_ui import link_status
    from anyio import Event, create_task_group, fail_after

    origin = gitlab.Origin("code.example")
    original = gitlab.Binding(origin, (), gitlab.Origin("old-api.example"))
    updated = gitlab.Binding(origin, (), gitlab.Origin("new-api.example"))
    chosen, clock = original, 0.0
    started, release = Event(), Event()
    monkeypatch.setattr(link_status, "monotonic", lambda: clock)

    async def resolve(self, resource):
        return gitlab._target(resource, resource.artifact(), chosen, "fixture")

    async def fetch(client, target):
        if target.artifact.number == 7:
            assert target.binding == original
            started.set()
            await release.wait()
            httpx2.Response(401, request=httpx2.Request("GET", target.request_url)).raise_for_status()
        title = "Old private title" if target.binding == original else "New private title"
        return target.artifact.model_copy(update={"title": title, "status": "open"})

    monkeypatch.setattr(gitlab.Credentials, "resolve", resolve)
    monkeypatch.setattr(gitlab, "fetch", fetch)
    async with shared_server(tmp_path) as (_, app, _):
        repo = app._store.threads
        revoked, old, new = [(await app.create_thread()).thread_id for _ in range(3)]
        sibling = "https://code.example/group/project/-/issues/8"
        await repo.link(revoked, "url", "https://code.example/group/project/-/issues/7", None)
        await repo.link(old, "url", sibling, None)
        await repo.link(new, "url", sibling, None)
        assert (await app.thread_links(old)).urls[0].artifact.title == "Old private title"

        with fail_after(5):
            async with create_task_group() as tasks:
                tasks.start_soon(app.thread_links, revoked)
                await started.wait()
                clock, chosen = 61.0, updated
                assert (await app.thread_links(new)).urls[0].artifact.title == "New private title"
                release.set()
        app._thread_links._link_status._statuses.clear()
        rows = await app._thread_links.read_activity_urls((old, new))
        assert rows[old][0].artifact.title is None and rows[old][0].artifact.status is None
        assert rows[new][0].artifact.title == "New private title" and rows[new][0].artifact.status == "open"


async def test_cached_url_reads_do_not_wait_for_a_refresh_save(tmp_path):
    from anyio import fail_after

    async with shared_server(tmp_path) as (_, app, _):
        thread = await app.create_thread()
        url = "https://example.com/roadmap"
        await app._store.threads.link(thread.thread_id, "url", url, None)
        links = app._thread_links
        async with links._url_status_writes:
            with fail_after(2):
                rows = await links.read_activity_urls((thread.thread_id,))
                cached = await app.thread_links(thread.thread_id, refresh="background")
            assert rows[thread.thread_id][0].url == cached.urls[0].url == url


@pytest.mark.parametrize("cached_view", [False, True])
async def test_cold_url_read_discards_snapshot_loaded_before_revocation(tmp_path, monkeypatch, cached_view):
    import httpx2
    from a13n_harness_ui import gitlab_link_status as gitlab
    from anyio import Event, create_task_group, fail_after

    origin = gitlab.Origin("code.example")
    binding = gitlab.Binding(origin, (), origin)

    async def resolve(self, resource):
        return gitlab._target(resource, resource.artifact(), binding, "fixture")

    async def fetch(client, target):
        if target.artifact.number == 7:
            httpx2.Response(401, request=httpx2.Request("GET", target.request_url)).raise_for_status()
        return target.artifact.model_copy(update={"title": "Private title", "status": "open"})

    monkeypatch.setattr(gitlab.Credentials, "resolve", resolve)
    monkeypatch.setattr(gitlab, "fetch", fetch)
    async with shared_server(tmp_path) as (_, app, _):
        repo = app._store.threads
        links = app._thread_links
        revoked, sibling = [(await app.create_thread()).thread_id for _ in range(2)]
        await repo.link(revoked, "url", "https://code.example/group/project/-/issues/7", None)
        await repo.link(sibling, "url", "https://code.example/group/project/-/issues/8", None)
        assert (await app.thread_links(sibling)).urls[0].artifact.title == "Private title"
        links._link_status._statuses.clear()
        monkeypatch.setattr(links, "_tasks", None)
        selected, release = Event(), Event()
        read = repo.url_links_for_threads

        async def hold_stale_rows(thread_ids):
            rows = await read(thread_ids)
            if tuple(thread_ids) == (sibling,) and not selected.is_set():
                assert rows[sibling][0].status_snapshot.title == "Private title"
                selected.set()
                await release.wait()
            return rows

        monkeypatch.setattr(repo, "url_links_for_threads", hold_stale_rows)
        observed = []

        async def read_sibling():
            if cached_view:
                observed.extend((await app.thread_links(sibling, refresh="background")).urls)
            else:
                observed.extend((await links.read_activity_urls((sibling,)))[sibling])

        with fail_after(5):
            async with create_task_group() as tasks:
                tasks.start_soon(read_sibling)
                await selected.wait()
                await app.thread_links(revoked)
                assert (await read((sibling,)))[sibling][0].status_snapshot is None
                release.set()
        assert len(observed) == 1
        assert observed[0].artifact.title is None and observed[0].artifact.status is None


async def test_revocation_clear_finishes_when_a_sibling_probe_fails(tmp_path, monkeypatch):
    import httpx2
    from a13n_harness_ui import gitlab_link_status as gitlab
    from anyio import Event, create_task_group, fail_after, wait_all_tasks_blocked

    origin = gitlab.Origin("code.example")
    binding = gitlab.Binding(origin, (), origin)
    clearing, release, sibling_failed, refresh_ended = Event(), Event(), Event(), Event()

    async def resolve(self, resource):
        return gitlab._target(resource, resource.artifact(), binding, "fixture")

    async def fetch(client, target):
        if target.artifact.number == 7:
            httpx2.Response(401, request=httpx2.Request("GET", target.request_url)).raise_for_status()
        if target.artifact.number == 9:
            await clearing.wait()
            sibling_failed.set()
            raise RuntimeError("unexpected sibling failure")
        return target.artifact.model_copy(update={"title": "Private title", "status": "open"})

    monkeypatch.setattr(gitlab.Credentials, "resolve", resolve)
    monkeypatch.setattr(gitlab, "fetch", fetch)
    async with shared_server(tmp_path) as (_, app, _):
        repo = app._store.threads
        links = app._thread_links
        revoked, sibling = [(await app.create_thread()).thread_id for _ in range(2)]
        for number in (7, 9):
            await repo.link(revoked, "url", f"https://code.example/group/project/-/issues/{number}", None)
        await repo.link(sibling, "url", "https://code.example/group/project/-/issues/8", None)
        assert (await app.thread_links(sibling)).urls[0].artifact.title == "Private title"
        links._link_status._statuses.clear()
        clear = links._link_status._clear_snapshots

        async def pause_clear(matches):
            clearing.set()
            await release.wait()
            await clear(matches)

        monkeypatch.setattr(links._link_status, "_clear_snapshots", pause_clear)

        async def refresh():
            with pytest.RaisesGroup(pytest.RaisesExc(RuntimeError, match="unexpected sibling failure")):
                await app.thread_links(revoked)
            refresh_ended.set()

        with fail_after(5):
            async with create_task_group() as tasks:
                tasks.start_soon(refresh)
                await sibling_failed.wait()
                await wait_all_tasks_blocked()
                try:
                    assert not refresh_ended.is_set()
                    visible = (await links.read_activity_urls((sibling,)))[sibling][0]
                    assert visible.artifact is None or visible.artifact.title is None
                finally:
                    release.set()
        assert refresh_ended.is_set()
        assert (await repo.url_links_for_threads((sibling,)))[sibling][0].status_snapshot is None
