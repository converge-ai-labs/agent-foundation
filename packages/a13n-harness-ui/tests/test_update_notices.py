"""Update notice sources, shared cache, and owner read boundary."""

import asyncio
import json
import time
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx
import httpx2
import pytest
from a13n_harness_ui import update_notices, updater, webui
from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.cli import cli
from a13n_harness_ui.interactive.updates import AvailableUpdate, check_update
from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
from click.testing import CliRunner

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]

REPOSITORY_PATH = "/repos/converge-ai-labs/agent-foundation"
RELEASE_URL = "https://github.com/converge-ai-labs/agent-foundation/releases/tag/release/a13n-harness-ui-v1.10.0"
ADVISORY_ID = "GHSA-cfff-gggg-hhhh"
ADVISORY_URL = f"https://github.com/converge-ai-labs/agent-foundation/security/advisories/{ADVISORY_ID}"
AUTH = {"Authorization": "Bearer owner-test"}


@pytest.fixture
def upstream(monkeypatch: pytest.MonkeyPatch):
    client = httpx2.AsyncClient

    def install(handler: Callable):
        def mock_client(**kwargs):
            return client(transport=httpx2.MockTransport(handler), **kwargs)

        monkeypatch.setattr(update_notices, "AsyncClient", mock_client)

    return install


def assert_public_request(request: httpx2.Request) -> None:
    assert request.method == "GET"
    assert request.headers["user-agent"] == "a13n-harness-ui"
    assert not {"authorization", "cookie", "traceparent", "baggage"}.intersection(request.headers.keys())
    assert "1.9.0" not in str(request.url)


def release_response(request: httpx2.Request) -> httpx2.Response:
    assert_public_request(request)
    if request.url.host == "pypi.org":
        assert request.url.path == "/simple/a13n-harness-ui/"
        assert request.headers["accept"] == "application/vnd.pypi.simple.v1+json"
        return httpx2.Response(
            200,
            json={
                "files": [
                    {"filename": "a13n_harness_ui-1.8.0-py3-none-any.whl", "yanked": False},
                    {"filename": "a13n_harness_ui-1.10.0-py3-none-any.whl", "yanked": False},
                    {"filename": "a13n_harness_ui-1.10.1.tar.gz", "yanked": False},
                    {"filename": "a13n_harness_ui-1.10.2.tar.gz", "yanked": False},
                    {"filename": "a13n_harness_ui-1.11.0.tar.gz", "yanked": "Replaced"},
                    {"filename": "a13n_harness_ui-2.0.0rc1.tar.gz", "yanked": False},
                    {"filename": "a13n_harness_ui-2.0.0.dev1.tar.gz", "yanked": False},
                    {"filename": "a13n_service-2.0.0.tar.gz", "yanked": False},
                ]
            },
        )
    assert request.url.host == "api.github.com"
    tag = request.url.path.removeprefix(f"{REPOSITORY_PATH}/releases/tags/")
    if tag == "release/a13n-harness-ui-v1.10.2":
        return httpx2.Response(404)
    if tag == "release/a13n-harness-ui-v1.10.1":
        return httpx2.Response(200, json={"tag_name": tag, "draft": True, "prerelease": False})
    assert tag == "release/a13n-harness-ui-v1.10.0"
    return httpx2.Response(200, json={"tag_name": tag, "draft": False, "prerelease": False})


def advisory(bounds=" >= 1.0.0, < 1.10.0 ", *, package="a13n_harness_ui", ecosystem="pip", **fields):
    return {
        "ghsa_id": ADVISORY_ID,
        "state": "published",
        "summary": "Security update <strong>available</strong>",
        "severity": "high",
        "updated_at": "2026-10-05T12:00:00Z",
        "html_url": "https://example.invalid/advisory",
        "vulnerabilities": [{"package": {"name": package, "ecosystem": ecosystem}, "vulnerable_version_range": bounds}],
        **fields,
    }


@pytest.mark.parametrize(("current", "is_newer"), [("1.9.0", True), ("1.10.0", False), ("1.11.0", False)])
async def test_only_published_stable_releases_are_candidates(tmp_path, upstream, current, is_newer):
    upstream(release_response)
    release = await update_notices.UpdateChecker(tmp_path, current).check_release()
    assert release == update_notices.StableRelease(version="1.10.0", url=RELEASE_URL, is_newer=is_newer)


async def test_advisories_match_only_this_package_and_follow_only_the_cursor(tmp_path, upstream):
    def respond(request: httpx2.Request) -> httpx2.Response:
        assert_public_request(request)
        assert request.url.host == "api.github.com"
        assert request.url.path == f"{REPOSITORY_PATH}/security-advisories"
        assert request.url.params["state"] == "published"
        assert request.url.params["per_page"] == "100"
        if request.url.params.get("after") == "second":
            return httpx2.Response(200, json=[advisory("= 1.9.0", severity="critical", ghsa_id="GHSA-2222-3333-4444")])
        return httpx2.Response(
            200,
            headers={"Link": '<https://example.invalid/other?state=draft&after=second>; rel="next"'},
            json=[
                advisory(">1.9.0"),
                advisory(package="a13n-service"),
                advisory(ecosystem="npm"),
                advisory("not a range"),
                advisory(state="draft"),
                advisory(severity="medium"),
                advisory(withdrawn_at="2026-10-09T12:00:00Z"),
                advisory(ghsa_id="GHSA-../../other"),
                advisory(),
            ],
        )

    upstream(respond)
    checker = update_notices.UpdateChecker(tmp_path, "1.9.0")
    assert await checker._refresh("advisories")
    first, second = checker.snapshot.advisories
    assert first.id == ADVISORY_ID and first.severity == "high"
    assert first.url == ADVISORY_URL
    assert first.summary == "Security update <strong>available</strong>"
    assert second.id == "GHSA-2222-3333-4444" and second.severity == "critical"


async def test_cache_survives_restart_and_rechecks_advisories_on_version_change(tmp_path, upstream):
    requests = []

    def respond(request: httpx2.Request) -> httpx2.Response:
        requests.append(request.url.path)
        if request.url.path.endswith("/security-advisories"):
            return httpx2.Response(200, json=[advisory()])
        return release_response(request)

    upstream(respond)
    checker = update_notices.UpdateChecker(tmp_path, "1.9.0")
    assert await asyncio.gather(checker._refresh("latest_stable"), checker._refresh("advisories")) == [True, True]
    requests.clear()
    restarted = update_notices.UpdateChecker(tmp_path, "1.9.0")
    await restarted.load()
    assert restarted.snapshot == checker.snapshot
    assert 0 < restarted._remaining_delay("latest_stable") <= 120
    assert 0 < restarted._remaining_delay("advisories") <= 21600
    assert await check_update(tmp_path, current="1.9.0") == AvailableUpdate("1.9.0", "1.10.0")
    assert not requests

    upgraded = update_notices.UpdateChecker(tmp_path, "1.10.0")
    await upgraded.load()
    assert upgraded.snapshot.latest_stable is not None and not upgraded.snapshot.latest_stable.is_newer
    assert not upgraded.snapshot.advisories
    assert upgraded._remaining_delay("latest_stable") > 0
    assert upgraded._remaining_delay("advisories") == 0


async def test_failed_source_retries_without_changing_successful_snapshot(tmp_path, upstream, monkeypatch):
    release_retries = 0
    successful_advisories = asyncio.Event()
    release_retried = asyncio.Event()
    original_refresh = update_notices.UpdateChecker._refresh

    async def refresh(self, source):
        nonlocal release_retries
        success = await original_refresh(self, source)
        if source == "advisories":
            assert success
            successful_advisories.set()
        else:
            assert not success
            release_retries += 1
            if release_retries == 2:
                release_retried.set()
        return success

    def respond(request):
        if request.url.host == "pypi.org":
            return httpx2.Response(503)
        return httpx2.Response(200, json=[advisory()])

    checker = update_notices.UpdateChecker(tmp_path, "1.9.0")
    write_cached_release(checker.path, checked_at=time.time() - 86401)
    await checker.load()
    monkeypatch.setattr(update_notices, "_RELEASE_RETRY_SECONDS", 0.01)
    monkeypatch.setattr(update_notices.UpdateChecker, "_refresh", refresh)
    upstream(respond)
    task = asyncio.create_task(checker.run())
    try:
        async with asyncio.timeout(2):
            await successful_advisories.wait()
            await release_retried.wait()
        assert checker.snapshot.latest_stable == update_notices.StableRelease(
            version="1.10.0", url=RELEASE_URL, is_newer=True
        )
        assert checker.snapshot.advisories[0].id == ADVISORY_ID
        assert 0 <= checker._remaining_delay("latest_stable") <= 0.01
        assert checker._remaining_delay("advisories") > 0
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


async def test_release_poll_adopts_shared_success_during_retry(tmp_path, upstream, monkeypatch):
    web = update_notices.UpdateChecker(tmp_path, "1.9.0")
    write_cached_release(web.path, checked_at=time.time() - 86401)
    await web.load()
    failing_check = asyncio.Event()
    terminal_finished = asyncio.Event()
    adopted_release = asyncio.Event()
    remaining_delay = web._remaining_delay
    initial_checked_at = web.snapshot.checked_at

    async def refresh(source):
        assert source == "latest_stable"
        assert not failing_check.is_set(), "A fresh terminal result should prevent another request"
        failing_check.set()
        await terminal_finished.wait()
        web._retry_at[source] = time.monotonic() + 0.01
        return False

    def delay(source):
        remaining = remaining_delay(source)
        if web.snapshot.checked_at != initial_checked_at:
            adopted_release.set()
        return remaining

    monkeypatch.setattr(web, "_refresh", refresh)
    monkeypatch.setattr(web, "_remaining_delay", delay)
    monkeypatch.setattr(update_notices, "_RELEASE_RETRY_SECONDS", 0.01)
    upstream(release_response)
    task = asyncio.create_task(web._poll("latest_stable"))
    try:
        async with asyncio.timeout(2):
            await failing_check.wait()
            assert await check_update(tmp_path, current="1.9.0") == AvailableUpdate("1.9.0", "1.10.0")
            terminal_finished.set()
            await adopted_release.wait()
    finally:
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task


async def test_terminal_keeps_the_last_verified_release_on_fetch_failure(tmp_path, upstream):
    checker = update_notices.UpdateChecker(tmp_path, "1.9.0")
    write_cached_release(checker.path, checked_at=time.time() - 86401)
    upstream(lambda _request: httpx2.Response(503))
    assert await check_update(tmp_path, current="1.9.0") == AvailableUpdate("1.9.0", "1.10.0")


@pytest.mark.parametrize("current", ["0.0.0", "1.9.0rc1", "1.9.0.dev1"])
async def test_source_and_preview_builds_skip_network(tmp_path, upstream, current):
    upstream(lambda request: pytest.fail(f"Unexpected check for {request.url}"))
    checker = update_notices.UpdateChecker(tmp_path, current)
    assert await checker.check_release() is None
    await checker.run()
    assert await checker.check_now()
    assert not checker.snapshot.check_enabled
    assert checker.snapshot.checked_at is None
    assert checker.snapshot.current_version == current
    assert checker.snapshot.latest_stable is None and not checker.snapshot.advisories


async def test_fetch_deadline_and_response_size_are_bounded(tmp_path, upstream):
    checker = update_notices.UpdateChecker(tmp_path, "1.9.0")
    upstream(lambda _request: httpx2.Response(200, content=b" " * (2 * 1024 * 1024) + b'{"files": []}'))
    assert not await checker._refresh("latest_stable")

    async def hang(_request):
        await asyncio.Event().wait()

    upstream(hang)
    assert not await checker._refresh("latest_stable", timeout=0.01)
    assert not checker.path.exists()


def write_cached_release(path: Path, *, checked_at: float) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"latest_stable": {"version": "1.10.0", "checked_at": checked_at}}), encoding="utf-8")


@pytest.mark.parametrize("disabled_by", [None, "configuration", "invocation"])
async def test_webui_reads_owner_snapshot_without_waiting_for_network(tmp_path, monkeypatch, upstream, disabled_by):
    data = tmp_path / "data"
    checked_at = time.time()
    write_cached_release(data / "cache" / "update-notices.json", checked_at=checked_at)
    config = tmp_path / "a13n-harness-ui.yaml"
    config.write_text(
        json.dumps(
            {
                "schema_version": "1",
                "process": {"update_check": disabled_by != "configuration", "terminal_update_check": False},
            }
        ),
        encoding="utf-8",
    )
    requests = []
    started = asyncio.Event()
    cancelled = asyncio.Event()

    async def wait_for_shutdown(request: httpx2.Request) -> httpx2.Response:
        requests.append(request.url.path)
        started.set()
        try:
            await asyncio.Future()
        finally:
            cancelled.set()
        raise AssertionError("The request should have been cancelled")

    upstream(wait_for_shutdown)
    monkeypatch.setattr(webui, "__version__", "1.9.0")
    monkeypatch.setattr(updater, "update_command", lambda: updater.UpdateCommand("uv", tmp_path))
    settings = HarnessUiSettings(storage=StorageSettings(data_root=data), pricing_auto_update=False)
    server = webui.create_webui(
        lambda: open_harness_ui_app(settings, configuration_path=config, host_mode="webui", instrumentation=None),
        api_key="owner-test",
        no_update_check=disabled_by == "invocation",
    )
    async with server.router.lifespan_context(server):
        if disabled_by is None:
            await asyncio.wait_for(started.wait(), 2)
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=server), base_url="http://localhost") as client:
            assert (await client.get("/api/update-notices")).status_code == 401
            assert (await client.post("/api/update-notices/check")).status_code == 401
            response = await client.get("/api/update-notices", headers=AUTH)
            assert response.status_code == 200
            assert response.headers["cache-control"] == "no-store"
            assert response.json() == {
                "current_version": "1.9.0",
                "latest_stable": None if disabled_by else {"version": "1.10.0", "url": RELEASE_URL, "is_newer": True},
                "advisories": [],
                "install_method": "uv_tool",
                "checked_at": None
                if disabled_by
                else datetime.fromtimestamp(checked_at, UTC).isoformat().replace("+00:00", "Z"),
                "check_enabled": disabled_by is None,
            }
            if disabled_by:
                manual = await client.post("/api/update-notices/check", headers=AUTH)
                assert manual.status_code == 200
                assert manual.headers["cache-control"] == "no-store"
                assert manual.json() == response.json()
        assert requests == ([] if disabled_by else [f"{REPOSITORY_PATH}/security-advisories"])
    assert cancelled.is_set() == (disabled_by is None)


async def test_verified_release_skips_github_for_unchanged_highest_candidate(tmp_path, upstream, monkeypatch):
    now = 1000.0
    monkeypatch.setattr(update_notices, "time", SimpleNamespace(time=lambda: now, monotonic=lambda: now))
    etag = '"initial"'
    requests = []

    def respond(request):
        requests.append(request.url.host)
        if request.url.host == "pypi.org":
            if request.headers.get("if-none-match") == etag:
                return httpx2.Response(304)
            return httpx2.Response(
                200, headers={"etag": etag}, json={"files": [{"filename": "a13n_harness_ui-1.10.0.tar.gz"}]}
            )
        return release_response(request)

    upstream(respond)
    checker = update_notices.UpdateChecker(tmp_path, "1.9.0")
    release = await checker.check_release()
    assert release is not None and release.version == "1.10.0"
    assert requests == ["pypi.org", "api.github.com"]
    assert checker._remaining_delay("latest_stable") == 900

    for next_etag in (etag, '"same-highest-new-archive"', '"same-highest-new-archive"'):
        etag = next_etag
        now += 900
        requests.clear()
        previous = checker.snapshot.checked_at
        assert await checker._refresh("latest_stable")
        assert requests == ["pypi.org"]
        snapshot = checker.snapshot
        assert snapshot.latest_stable is not None and snapshot.latest_stable.version == "1.10.0"
        assert snapshot.checked_at is not None and previous is not None and snapshot.checked_at > previous
    assert json.loads(checker.path.read_bytes())["latest_stable"] == {
        "version": "1.10.0",
        "checked_at": now,
        "pypi_etag": etag,
        "pypi_highest": "1.10.0",
    }


async def test_unchanged_pypi_index_rechecks_pending_releases(tmp_path, upstream, monkeypatch):
    now = 1000.0
    monkeypatch.setattr(update_notices, "time", SimpleNamespace(time=lambda: now, monotonic=lambda: now))
    published = False
    requests = []

    def respond(request):
        requests.append((request.url.path, request.headers.get("if-none-match")))
        if request.url.host == "pypi.org":
            if request.headers.get("if-none-match") == '"stable-index"':
                return httpx2.Response(304)
            response = release_response(request)
            response.headers["etag"] = '"stable-index"'
            return response
        if request.url.path.endswith("v1.10.1") and published:
            return httpx2.Response(
                200, json={"tag_name": "release/a13n-harness-ui-v1.10.1", "draft": False, "prerelease": False}
            )
        return release_response(request)

    upstream(respond)
    checker = update_notices.UpdateChecker(tmp_path, "1.9.0")
    release = await checker.check_release()
    assert release is not None and release.version == "1.10.0"
    assert checker._remaining_delay("latest_stable") == 120
    now += 120
    published = True
    requests.clear()
    release = await checker.check_release()
    assert release is not None and release.version == "1.10.1"
    assert [(path, etag) for path, etag in requests if path.startswith("/simple/")] == [
        ("/simple/a13n-harness-ui/", None)
    ]
    assert [path.rsplit("v", 1)[-1] for path, _ in requests if "/releases/tags/" in path] == ["1.10.2", "1.10.1"]
    assert checker._remaining_delay("latest_stable") == 120


async def test_advisory_etag_is_scoped_to_current_version_and_not_reused_for_pagination(
    tmp_path, upstream, monkeypatch
):
    now = 1000.0
    monkeypatch.setattr(update_notices, "time", SimpleNamespace(time=lambda: now, monotonic=lambda: now))
    requests = []
    paginated = False
    full_first_page = False

    def respond(request):
        after = request.url.params.get("after")
        conditional = request.headers.get("if-none-match")
        requests.append((after, conditional))
        if conditional:
            return httpx2.Response(304)
        headers = {"etag": '"advisories"'}
        if paginated and not after:
            headers["link"] = f'<{request.url}&after=second>; rel="next"'
        return httpx2.Response(200, headers=headers, json=[advisory()] * (100 if full_first_page and not after else 1))

    upstream(respond)
    checker = update_notices.UpdateChecker(tmp_path, "1.9.0")
    assert await checker._refresh("advisories")
    original = checker.snapshot.advisories
    now += 21600
    assert await checker._refresh("advisories")
    assert checker.snapshot.advisories == original
    assert checker._remaining_delay("advisories") == 21600
    assert requests == [(None, None), (None, '"advisories"')]

    upgraded = update_notices.UpdateChecker(tmp_path, "1.10.0")
    await upgraded.load()
    requests.clear()
    full_first_page = True
    assert await upgraded._refresh("advisories")
    assert requests == [(None, None)]
    paginated = True
    for _ in range(2):
        requests.clear()
        assert await upgraded._refresh("advisories")
        assert not upgraded.snapshot.advisories
        assert requests == [(None, None), ("second", None)]


@pytest.mark.parametrize(
    ("source", "status", "expected"),
    [
        ("latest_stable", 503, 300),
        ("latest_stable", 403, 3600),
        ("latest_stable", 429, 3600),
        ("advisories", 503, 3600),
    ],
)
async def test_failed_refresh_uses_source_or_rate_limit_cooldown(
    tmp_path, upstream, monkeypatch, source, status, expected
):
    now = 1000.0
    monkeypatch.setattr(update_notices, "time", SimpleNamespace(time=lambda: now, monotonic=lambda: now))

    def respond(request):
        if request.url.host == "pypi.org" and status != 503:
            return release_response(request)
        return httpx2.Response(status)

    upstream(respond)
    checker = update_notices.UpdateChecker(tmp_path, "1.9.0")
    assert not await checker._refresh(source)
    assert checker._remaining_delay(source) == expected
    now += expected
    assert checker._remaining_delay(source) == 0


async def test_owner_manual_check_refreshes_both_sources_with_cooldown_and_preserves_failed_snapshot(
    tmp_path, upstream, monkeypatch
):
    now = 1000.0
    monkeypatch.setattr(update_notices, "time", SimpleNamespace(time=lambda: now, monotonic=lambda: now))
    monkeypatch.setattr(webui, "__version__", "1.9.0")
    monkeypatch.setattr(update_notices.UpdateChecker, "run", AsyncMock())
    requests = []
    fail_release = False
    release_started = asyncio.Event()
    finish_release = asyncio.Event()

    async def respond(request):
        path = request.url.path
        requests.append(path)
        if request.url.host == "pypi.org":
            release_started.set()
            await finish_release.wait()
            if fail_release:
                return httpx2.Response(503)
        if path.endswith("/security-advisories"):
            return httpx2.Response(200, json=[advisory()])
        return release_response(request)

    upstream(respond)
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path), pricing_auto_update=False)
    server = webui.create_webui(
        lambda: open_harness_ui_app(settings, host_mode="webui", instrumentation=None), api_key="owner-test"
    )
    async with (
        server.router.lifespan_context(server),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=server), base_url="http://localhost") as client,
    ):
        async with asyncio.timeout(2), asyncio.TaskGroup() as tasks:
            first = tasks.create_task(client.post("/api/update-notices/check", headers=AUTH))
            await release_started.wait()
            duplicate = tasks.create_task(client.post("/api/update-notices/check", headers=AUTH))
            finish_release.set()
        response = first.result()
        assert response.status_code == duplicate.result().status_code == 200
        assert response.headers["cache-control"] == "no-store"
        snapshot = response.json()
        assert snapshot == duplicate.result().json()
        assert snapshot["latest_stable"]["version"] == "1.10.0"
        assert snapshot["advisories"][0]["id"] == ADVISORY_ID
        assert snapshot["checked_at"] == "1970-01-01T00:16:40Z"
        assert requests.count("/simple/a13n-harness-ui/") == 1
        assert requests.count(f"{REPOSITORY_PATH}/security-advisories") == 1

        requests.clear()
        now += 59
        assert (await client.post("/api/update-notices/check", headers=AUTH)).json() == snapshot
        assert not requests
        now += 1
        fail_release = True
        failed = await client.post("/api/update-notices/check", headers=AUTH)
        assert failed.status_code == 503
        assert failed.headers["cache-control"] == "no-store"
        assert failed.json()["error"]["code"] == "update_check_failed"
        assert requests == ["/simple/a13n-harness-ui/", f"{REPOSITORY_PATH}/security-advisories"]
        assert (await client.get("/api/update-notices", headers=AUTH)).json() == snapshot
        requests.clear()
        fail_release = False
        retried = await client.post("/api/update-notices/check", headers=AUTH)
        assert retried.status_code == 200
        assert retried.json()["latest_stable"] == snapshot["latest_stable"]
        assert retried.json()["checked_at"] == "1970-01-01T00:17:40Z"
        assert requests.count("/simple/a13n-harness-ui/") == 1
        assert requests.count(f"{REPOSITORY_PATH}/security-advisories") == 1
        requests.clear()
        cooled = await client.post("/api/update-notices/check", headers=AUTH)
        assert cooled.status_code == 200 and cooled.json() == retried.json()
        assert not requests


def test_cli_propagates_no_update_check_to_webui(tmp_path, monkeypatch):
    run = AsyncMock()
    monkeypatch.setattr(webui, "run", run)
    result = CliRunner().invoke(cli, ["--config", str(tmp_path / "settings.yaml"), "--no-update-check", "webui"])
    assert result.exit_code == 0, result.output
    assert run.await_args is not None and run.await_args.kwargs["no_update_check"] is True
