from __future__ import annotations

import asyncio
import os
import subprocess
from contextlib import contextmanager
from pathlib import Path

import httpx2
import pytest
import yaml
from a13n_harness_ui import github_link_status as github
from a13n_harness_ui import gitlab_link_status as gitlab
from a13n_harness_ui import link_status
from anyio import sleep_forever

pytestmark = pytest.mark.anyio


@pytest.fixture(autouse=True)
def isolated_credentials(monkeypatch, tmp_path):
    for key in ("GITLAB_TOKEN", "GITLAB_HOST", "GITLAB_SUBFOLDER", "GLAB_CONFIG_DIR", "XDG_CONFIG_HOME"):
        monkeypatch.delenv(key, raising=False)
    monkeypatch.setattr(Path, "home", lambda: tmp_path / "home")
    monkeypatch.setattr(gitlab.shutil, "which", lambda name: str(tmp_path / "bin" / "glab") if name == "glab" else None)


def mock_client(handle):
    return httpx2.AsyncClient(transport=httpx2.MockTransport(handle), timeout=5, follow_redirects=False)


def no_request(request):
    pytest.fail(f"Unexpected request to {request.url}")


def write_config(directory, text):
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / "config.yml"
    path.write_text(text, encoding="utf-8")
    if os.name == "posix":
        path.chmod(0o600)
    return path


def config_file(directory, *, hosts, **global_options):
    return write_config(directory, yaml.safe_dump({"hosts": hosts, **global_options}))


def assert_static(artifact, label, kind="issue", number=7):
    assert artifact is not None
    assert (artifact.provider, artifact.kind, artifact.project_label, artifact.number) == (
        "gitlab",
        kind,
        label,
        number,
    )
    assert artifact.title is None and artifact.status is None


@pytest.mark.parametrize("authenticated", [False, True])
async def test_public_rest_exact_origin_nested_project_and_cached_subpages(monkeypatch, authenticated):
    if authenticated:
        monkeypatch.setenv("GITLAB_TOKEN", "public-fixture")
    calls = []

    def handle(request):
        calls.append(request.url.raw_path)
        assert request.url.host == "gitlab.com" and request.url.port is None
        assert request.headers["accept"] == "application/json"
        assert request.headers.get("authorization", "").removeprefix("Bearer ") == (
            "public-fixture" if authenticated else ""
        )
        assert "cookie" not in request.headers
        return httpx2.Response(
            200, headers={"Set-Cookie": "test=cookie"}, json={"title": "Reviewed", "state": "opened"}
        )

    statuses = link_status.LinkStatus(share_computer=False)
    async with mock_client(handle) as client:
        base = "https://GITLAB.COM:443/org/nested/proj/-/merge_requests/12"
        mr = await statuses.status(client, f"{base}/diffs?token=ignore#first")
        assert mr is not None and mr.project_label == "org/nested/proj" and mr.kind == "mr" and mr.status == "open"
        for tail in ("", "/commits#commit", "/a/very/long/subpage?tab=3"):
            assert await statuses.status(client, base.lower() + tail) == mr
        issue = await statuses.status(client, "https://gitlab.com/org/nested/proj/-/issues/7")
        assert issue is not None and issue.kind == "issue" and issue.title == "Reviewed"
        for host in ("gitlab.com:8443", "api.gitlab.com", "other.gitlab.com", "gitlab.example"):
            assert_static(await statuses.status(client, f"https://{host}/org/proj/-/issues/7"), "org/proj")
    assert calls == [
        b"/api/v4/projects/org%2Fnested%2Fproj/merge_requests/12",
        b"/api/v4/projects/org%2Fnested%2Fproj/issues/7",
    ]


@pytest.mark.parametrize(
    "url",
    [
        "http://gitlab.com/org/proj/-/issues/7",
        "https://user@gitlab.com/org/proj/-/issues/7",
        "https://gitlab.com:wrong/org/proj/-/issues/7",
        "https://gitlab.com/groups/foo/-/issues/7",
        "https://gitlab.com/org/../proj/-/issues/7",
        "https://gitlab.com/org/%2e%2e/proj/-/issues/7",
        "https://gitlab.com/org//proj/-/issues/7",
        "https://gitlab.com/org%2Fproj/proj/-/issues/7",
        "https://gitlab.com/proj/-/issues/7",
        "https://gitlab.com/org/proj/-/issues/12abc",
        "https://gitlab.com/org/proj/-/issues/0",
        "https://gitlab.com/org/proj/-/issues/12345678901",
        "https://gitlab.com/org/proj/-/issues/\uff17",
        "https://gitlab.com/org/proj/-/issues/%37",
        "https://gitlab.example/org/proj/issues/7",
        *(
            f"https://{host}/org/proj/-/issues/7"
            for host in (
                "github.com",
                "api.github.com",
                "github.localhost",
                "foo.github.localhost",
                "tenant.ghe.com",
                "api.tenant.ghe.com",
            )
        ),
    ],
)
async def test_non_gitlab_routes_never_probe(url):
    statuses = link_status.LinkStatus(share_computer=False)
    async with mock_client(no_request) as client:
        assert statuses.cached_status(url) is None
        assert await statuses.status(client, url) is None


async def test_first_structural_route_wins_even_when_trailing_path_contains_another_iid():
    url = "https://unconfigured.example/gitlab/group/proj/-/issues/7/-/merge_requests/42"
    statuses = link_status.LinkStatus(share_computer=False)
    async with mock_client(no_request) as client:
        assert_static(await statuses.status(client, url), "gitlab/group/proj")


@pytest.mark.parametrize(
    ("configured", "subfolder", "authority", "mount"),
    [
        ("code.example", None, "code.example", ""),
        ("code.example:8443", None, "code.example:8443", ""),
        ("https://CODE.EXAMPLE:8443/apps/gitlab/", "/apps/gitlab", "code.example:8443", "/apps/gitlab"),
        ("code.example", "apps/gitlab/", "code.example", "/apps/gitlab"),
        ("code.example/apps/gitlab", None, "code.example", "/apps/gitlab"),
    ],
)
async def test_env_token_binds_exact_web_origin_and_full_mount(monkeypatch, configured, subfolder, authority, mount):
    monkeypatch.setenv("GITLAB_HOST", configured)
    monkeypatch.setenv("GITLAB_TOKEN", "env-fixture")
    if subfolder is not None:
        monkeypatch.setenv("GITLAB_SUBFOLDER", subfolder)

    def handle(request):
        assert str(request.url) == f"https://{authority}{mount}/api/v4/projects/org%2Fsub%2Fproj/issues/7"
        assert request.headers["authorization"].removeprefix("Bearer ") == "env-fixture"
        return httpx2.Response(200, json={"title": "Private issue", "state": "closed"})

    statuses = link_status.LinkStatus(share_computer=False)
    web_path = f"{mount}/org/sub/proj"
    url = f"https://{authority}{web_path}/-/issues/7"
    async with mock_client(handle) as client:
        assert_static(statuses.cached_status(url), "org/sub/proj")
        observed = await statuses.status(client, url)
        assert observed is not None and observed.status == "closed" and observed.project_label == "org/sub/proj"
    async with mock_client(no_request) as client:
        other_authority = "code.example" if ":" in authority else "code.example:8443"
        for host in (other_authority, f"different.{authority}"):
            assert_static(await statuses.status(client, f"https://{host}{web_path}/-/issues/7"), web_path[1:])
        if mount:
            assert_static(
                await statuses.status(client, f"https://{authority}{mount}-other/org/sub/proj/-/issues/7"),
                f"{mount[1:]}-other/org/sub/proj",
            )
            assert await statuses.status(client, f"https://{authority}{mount}/groups/sub/-/issues/7") is None


@pytest.mark.parametrize(
    ("configured", "subfolder"),
    [
        ("http://code.example", None),
        ("https://user@code.example", None),
        ("code.example:0", None),
        ("code.example:", None),
        ("code.example:65536", None),
        ("code..example", None),
        ("code.example/apps/gitlab", "other"),
        ("code.example", "apps/%2e%2e"),
    ],
)
async def test_invalid_env_bindings_never_probe(monkeypatch, configured, subfolder):
    monkeypatch.setenv("GITLAB_HOST", configured)
    monkeypatch.setenv("GITLAB_TOKEN", "env-fixture")
    if subfolder is not None:
        monkeypatch.setenv("GITLAB_SUBFOLDER", subfolder)
    statuses = link_status.LinkStatus(share_computer=False)
    async with mock_client(no_request) as client:
        assert_static(
            await statuses.status(client, "https://code.example/apps/gitlab/org/proj/-/issues/7"),
            "apps/gitlab/org/proj",
        )


@pytest.mark.parametrize("discovery", ["override", "override-missing", "legacy", "xdg"])
async def test_glab_user_config_discovery_and_cache(monkeypatch, tmp_path, discovery):
    legacy = Path.home() / ".config" / "glab-cli"
    xdg = tmp_path / "xdg" / "glab-cli"
    override = tmp_path / "override"
    monkeypatch.setenv("XDG_CONFIG_HOME", str(xdg.parent))
    if discovery.startswith("override"):
        monkeypatch.setenv("GLAB_CONFIG_DIR", str(override))
    for path, token in ((xdg, "xdg"), (legacy, "legacy"), (override, "override")):
        if (path == legacy and discovery == "xdg") or (path == override and discovery == "override-missing"):
            continue
        config_file(path, hosts={"code.example": {"token": token}})

    def handle(request):
        assert discovery != "override-missing"
        assert request.headers["authorization"].removeprefix("Bearer ") == discovery
        return httpx2.Response(200, json={"title": "Scoped", "state": "opened"})

    reads = 0
    original = gitlab._read_config

    def read():
        nonlocal reads
        reads += 1
        return original()

    monkeypatch.setattr(gitlab, "_read_config", read)
    statuses = link_status.LinkStatus(share_computer=True)
    async with mock_client(handle) as client:
        url = "https://code.example/org/proj/-/issues/7"
        assert_static(statuses.cached_status(url), "org/proj")
        assert reads == 0
        result = await statuses.status(client, url)
        if discovery == "override-missing":
            assert_static(result, "org/proj")
        else:
            assert result is not None and result.title == "Scoped"
        for host in ("unconfigured.example", "other.example"):
            assert_static(await statuses.status(client, f"https://{host}/org/proj/-/issues/7"), "org/proj")
    assert reads == 1


@pytest.mark.parametrize(
    "host_options",
    [
        {"subfolder": "/apps/gitlab/", "api_host": "api.code.example:8443"},
        {"gitlab_subfolder": "apps/gitlab", "api_host": "api.code.example:8443"},
        {"api_host": "api.code.example:8443/apps/gitlab/"},
    ],
)
async def test_glab_separates_api_authority_and_web_binding(monkeypatch, tmp_path, host_options):
    monkeypatch.setenv("GLAB_CONFIG_DIR", str(tmp_path))
    config_file(
        tmp_path,
        hosts={
            "CODE.EXAMPLE:443": {
                **host_options,
                "token": "file-fixture",
                "is_oauth2": True,
                "skip_tls_verify": True,
            }
        },
    )

    async def unexpected_cli(*args, **kwargs):
        pytest.fail("A plaintext host token requires no subprocess")

    monkeypatch.setattr(gitlab, "run_process", unexpected_cli)

    def handle(request):
        assert str(request.url) == "https://api.code.example:8443/apps/gitlab/api/v4/projects/org%2Fsub%2Fproj/issues/7"
        assert request.headers["authorization"].removeprefix("Bearer ") == "file-fixture"
        return httpx2.Response(200, json={"title": "Mounted", "state": "opened"})

    statuses = link_status.LinkStatus(share_computer=True)
    async with mock_client(handle) as client:
        result = await statuses.status(client, "https://code.example/apps/gitlab/org/sub/proj/-/issues/7#here")
        assert result is not None and result.title == "Mounted" and result.project_label == "org/sub/proj"
    async with mock_client(no_request) as client:
        for authority in ("code.example:8443", "api.code.example:8443"):
            assert_static(
                await statuses.status(client, f"https://{authority}/apps/gitlab/org/sub/proj/-/issues/7"),
                "apps/gitlab/org/sub/proj",
            )
        assert await statuses.status(client, "https://code.example/apps/gitlab/groups/squad/-/issues/7") is None


@pytest.mark.parametrize(
    "options",
    [
        {"api_protocol": "http", "token": "unused"},
        {"api_host": "user@code.example", "token": "unused"},
        {"subfolder": "apps", "api_host": "code.example/apps", "token": "unused"},
        {"subfolder": "apps", "gitlab_subfolder": "other", "token": "unused"},
        {},
    ],
)
async def test_unusable_glab_hosts_never_probe(monkeypatch, tmp_path, options):
    monkeypatch.setenv("GLAB_CONFIG_DIR", str(tmp_path))
    config_file(tmp_path, hosts={"code.example": options})

    async def empty_keyring(command, **kwargs):
        return subprocess.CompletedProcess(command, 0, b"")

    monkeypatch.setattr(gitlab, "run_process", empty_keyring)
    async with mock_client(no_request) as client:
        statuses = link_status.LinkStatus(share_computer=True)
        assert_static(await statuses.status(client, "https://code.example/org/proj/-/issues/7"), "org/proj")


async def test_env_token_does_not_use_glab_api_host(monkeypatch, tmp_path):
    monkeypatch.setenv("GLAB_CONFIG_DIR", str(tmp_path))
    monkeypatch.setenv("GITLAB_TOKEN", "env-fixture")
    monkeypatch.setenv("GITLAB_HOST", "code.example/apps/gitlab")
    config_file(
        tmp_path,
        hosts={
            "code.example": {"api_host": "api.code.example:8443", "subfolder": "apps/gitlab", "token": "glab-fixture"}
        },
    )

    def handle(request):
        assert str(request.url) == "https://code.example/apps/gitlab/api/v4/projects/org%2Fproj/issues/7"
        assert request.headers["authorization"].removeprefix("Bearer ") == "env-fixture"
        return httpx2.Response(200, json={"title": "Env", "state": "opened"})

    async with mock_client(handle) as client:
        statuses = link_status.LinkStatus(share_computer=True)
        result = await statuses.status(client, "https://code.example/apps/gitlab/org/proj/-/issues/7")
        assert result is not None and result.title == "Env"


@pytest.mark.parametrize("reply", [b"keyring-fixture\n", b"one\ntwo\n", b"\xff\n"])
async def test_glab_keyring_uses_original_key_and_sanitized_env(monkeypatch, tmp_path, reply):
    monkeypatch.setenv("GLAB_CONFIG_DIR", str(tmp_path))
    for key in ("GITLAB_TOKEN", "CI_JOB_TOKEN", "GITLAB_HOST", "HTTPS_PROXY", "GLAB_DEBUG", "GLAB_CHECK_UPDATE"):
        monkeypatch.setenv(key, "do-not-forward")
    config_file(
        tmp_path,
        hosts={"CODE.EXAMPLE:443": {"token": "stale-file-fixture", "use_keyring": True}},
    )
    calls = []

    async def run(command, *, cwd, env, stdin, stderr, check):
        calls.append(command)
        assert cwd == Path(tmp_path.anchor)
        assert stdin == stderr == subprocess.DEVNULL and not check
        assert env == {
            **{key: os.environ[key] for key in gitlab._GLAB_ENV if key in os.environ},
            "GLAB_CONFIG_DIR": str(tmp_path.resolve()),
            "GLAB_CHECK_UPDATE": "false",
            "CHECK_UPDATE": "false",
            "GLAB_SEND_TELEMETRY": "false",
            "GLAB_NO_PROMPT": "1",
            "NO_PROMPT": "1",
        }
        return subprocess.CompletedProcess(command, 0, reply)

    def handle(request):
        assert reply.startswith(b"keyring-fixture")
        assert request.headers["authorization"].removeprefix("Bearer ") == "keyring-fixture"
        return httpx2.Response(200, json={"title": "Keyring", "state": "opened"})

    monkeypatch.setattr(gitlab, "run_process", run)
    statuses = link_status.LinkStatus(share_computer=True)
    async with mock_client(handle) as client:
        one = await statuses.status(client, "https://code.example/org/proj/-/issues/7")
        await statuses.status(client, "https://code.example/org/proj/-/issues/8")
        if reply.startswith(b"keyring-fixture"):
            assert one is not None and one.title == "Keyring"
        else:
            assert_static(one, "org/proj")
    assert calls == [
        [str(tmp_path / "bin" / "glab"), "config", "get", "token", "--global", "--host", "CODE.EXAMPLE:443"]
    ]


@pytest.mark.parametrize(
    ("collection", "state", "extra", "expected"),
    [
        ("merge_requests", "opened", {}, "open"),
        ("merge_requests", "opened", {"draft": True}, "draft"),
        ("merge_requests", "opened", {"work_in_progress": True}, "draft"),
        ("merge_requests", "opened", {"draft": "true"}, "open"),
        ("merge_requests", "merged", {"draft": True}, "merged"),
        ("merge_requests", "closed", {"draft": True}, "closed"),
        ("merge_requests", "locked", {}, None),
        ("issues", "opened", {"draft": True}, "open"),
        ("issues", "closed", {}, "closed"),
        ("issues", "locked", {}, None),
        ("issues", None, {}, None),
    ],
)
async def test_status_mapping_keeps_title_for_unknown_states(collection, state, extra, expected):
    def handle(_request):
        return httpx2.Response(200, json={"title": "Observed", "state": state, **extra})

    async with mock_client(handle) as client:
        statuses = link_status.LinkStatus(share_computer=False)
        result = await statuses.status(client, f"https://gitlab.com/org/proj/-/{collection}/7")
        assert result is not None and result.title == "Observed" and result.status == expected


@pytest.mark.parametrize("response", ["html", "not-a-dict", "invalid-title", "redirect"])
async def test_rejects_sso_and_non_artifact_responses(response):
    def handle(request):
        assert request.url.host == "gitlab.com"
        if response == "html":
            return httpx2.Response(200, text="<html><title>SSO</title></html>")
        if response == "not-a-dict":
            return httpx2.Response(200, json=[{"title": "not the resource"}])
        if response == "invalid-title":
            return httpx2.Response(200, json={"title": 5, "state": "opened"})
        return httpx2.Response(302, headers={"Location": "https://sso.example/"})

    async with mock_client(handle) as client:
        statuses = link_status.LinkStatus(share_computer=False)
        assert_static(await statuses.status(client, "https://gitlab.com/org/proj/-/issues/7"), "org/proj")


@pytest.mark.parametrize("mount_source", ["cold", "env", "warm"])
async def test_work_items_only_resolve_static_identity(monkeypatch, tmp_path, mount_source):
    monkeypatch.setenv("GITLAB_TOKEN", "fixture")
    monkeypatch.setenv("GLAB_CONFIG_DIR", str(tmp_path))
    config_file(tmp_path, hosts={"code.example": {"subfolder": "apps/gitlab", "use_keyring": True}})
    if mount_source == "env":
        monkeypatch.setenv("GITLAB_HOST", "code.example/apps/gitlab")

    def no_discovery(*_args):
        pytest.fail("Work items must not discover or read the glab configuration")

    def no_token(*_args):
        pytest.fail("Work items must not resolve host credentials")

    statuses = link_status.LinkStatus(share_computer=True)
    async with mock_client(no_request) as client:
        if mount_source == "warm":
            await statuses.status(client, "https://unknown.example/org/proj/-/issues/7")
        monkeypatch.setattr(gitlab, "_discover_glab", no_discovery)
        monkeypatch.setattr(gitlab, "_read_config", no_discovery)
        monkeypatch.setattr(gitlab, "_token", no_token)
        monkeypatch.setattr(gitlab.Credentials, "_glab_token", no_token)
        assert_static(
            await statuses.status(client, "https://gitlab.com/org/proj/-/work_items/7"), "org/proj", "work_item"
        )
        assert_static(
            await statuses.status(client, "https://code.example/apps/gitlab/org/proj/-/work_items/7"),
            "apps/gitlab/org/proj" if mount_source == "cold" else "org/proj",
            "work_item",
        )
        assert_static(
            await statuses.status(client, "https://unknown.example/apps/gitlab/org/proj/-/work_items/7"),
            "apps/gitlab/org/proj",
            "work_item",
        )


@pytest.mark.parametrize("failure", [429, 503, "network"])
async def test_transient_failures_preserve_stale_same_binding(monkeypatch, failure):
    now = 0.0
    monkeypatch.setattr(link_status, "monotonic", lambda: now)
    monkeypatch.setenv("GITLAB_TOKEN", "public-fixture")
    replies = [200, failure]

    def handle(request):
        code = replies.pop(0)
        if code == "network":
            raise httpx2.ConnectError("offline", request=request)
        return httpx2.Response(code, json={"title": "Still open", "state": "opened"})

    async with mock_client(handle) as client:
        statuses = link_status.LinkStatus(share_computer=False)
        url = "https://gitlab.com/org/proj/-/issues/7"
        first = await statuses.status(client, url)
        assert first is not None and first.title == "Still open"
        now = 61.0
        assert await statuses.status(client, url) == first
        assert await statuses.status(client, url) == first
    assert replies == []


@pytest.mark.parametrize("failure", [403, 404])
async def test_unavailable_resource_clears_only_its_metadata(monkeypatch, tmp_path, failure):
    now = 0.0
    monkeypatch.setattr(link_status, "monotonic", lambda: now)
    monkeypatch.setenv("GLAB_CONFIG_DIR", str(tmp_path))
    config_file(tmp_path, hosts={"code.example": {"use_keyring": True}})
    tokens = []

    async def keyring(*args):
        tokens.append(args)
        return "host-token"

    async def handle(request):
        assert request.headers["authorization"] == "Bearer host-token"
        if now and request.url.path.endswith("/7"):
            return httpx2.Response(failure)
        return httpx2.Response(200, json={"title": "Private issue", "state": "opened"})

    monkeypatch.setattr(gitlab, "_keyring_token", keyring)
    statuses = link_status.LinkStatus(share_computer=True)
    base = "https://code.example/org/proj/-/issues"
    target, sibling, new = (f"{base}/{number}" for number in (7, 8, 9))
    async with mock_client(handle) as client:
        first = await statuses.status(client, target)
        second = await statuses.status(client, sibling)
        assert first is not None and first.title == "Private issue" and first.status == "open"
        assert second is not None and second.title == "Private issue"
        now = 61.0
        assert_static(await statuses.status(client, target), "org/proj", number=7)
        assert_static(statuses.cached_status(target), "org/proj", number=7)
        assert statuses.cached_observation(target).cleared
        assert statuses.cached_status(sibling) == second
        assert await statuses.status(client, sibling) == second
        assert (await statuses.status(client, new)).title == "Private issue"
    assert len(tokens) == 1


@pytest.mark.parametrize("expired_sibling", [False, True])
async def test_authenticated_401_fences_cached_and_in_flight_siblings_and_evicts_token(
    monkeypatch, tmp_path, expired_sibling
):
    now = 0.0
    monkeypatch.setattr(link_status, "monotonic", lambda: now)
    monkeypatch.setenv("GLAB_CONFIG_DIR", str(tmp_path))
    config_file(tmp_path, hosts={"code.example": {"use_keyring": True}})
    commands = []

    async def keyring(*args):
        commands.append(args)
        return f"keyring-{len(commands)}"

    monkeypatch.setattr(gitlab, "_keyring_token", keyring)
    started, release = asyncio.Event(), asyncio.Event()
    calls = []

    async def handle(request):
        iid = int(request.url.path.rsplit("/", 1)[1])
        calls.append(iid)
        assert request.headers["authorization"].removeprefix("Bearer ") == f"keyring-{len(commands)}"
        if iid == 8:
            return httpx2.Response(401)
        if iid == 9:
            started.set()
            await release.wait()
        return httpx2.Response(200, json={"title": "Private title", "state": "opened"})

    statuses = link_status.LinkStatus(share_computer=True)
    base = "https://code.example/org/proj/-/issues"
    async with mock_client(handle) as client:
        first = await statuses.status(client, f"{base}/7")
        assert first is not None and first.title == "Private title"
        if expired_sibling:
            now += 61.0
        async with asyncio.TaskGroup() as tasks:
            inflight = tasks.create_task(statuses.status(client, f"{base}/9"))
            await asyncio.wait_for(started.wait(), 5)
            assert_static(await statuses.status(client, f"{base}/8"), "org/proj", number=8)
            assert_static(statuses.cached_status(f"{base}/7"), "org/proj")
            assert_static(await statuses.status(client, f"{base}/7"), "org/proj")
            release.set()
        assert_static(inflight.result(), "org/proj", number=9)
        assert_static(statuses.cached_status(f"{base}/9"), "org/proj", number=9)
        assert calls == [7, 9, 8] and len(commands) == 1
        now += 61.0
        refreshed = await statuses.status(client, f"{base}/7")
        assert refreshed is not None and refreshed.title == "Private title"
        assert len(commands) == 2


async def test_anonymous_401_does_not_revoke_an_authenticated_observation(monkeypatch):
    monkeypatch.setenv("GITLAB_TOKEN", "public-fixture")
    statuses = link_status.LinkStatus(share_computer=False)
    base = "https://gitlab.com/org/proj/-/issues"

    def handle(request):
        if "authorization" in request.headers:
            return httpx2.Response(200, json={"title": "Private", "state": "opened"})
        return httpx2.Response(401)

    async with mock_client(handle) as client:
        first = await statuses.status(client, f"{base}/7")
        monkeypatch.delenv("GITLAB_TOKEN")
        assert_static(await statuses.status(client, f"{base}/8"), "org/proj", number=8)
        assert first is not None and first.title == "Private"
        assert statuses.cached_status(f"{base}/7") == first


async def test_glab_deadline_and_cancelled_owner_allows_follower_to_refresh(monkeypatch, tmp_path):
    monkeypatch.setenv("GLAB_CONFIG_DIR", str(tmp_path))
    config_file(tmp_path, hosts={"code.example": {"use_keyring": True}})
    started = asyncio.Event()
    calls = 0

    @contextmanager
    def deadline(seconds):
        assert seconds == 3
        yield

    monkeypatch.setattr(gitlab, "fail_after", deadline)

    async def run(command, **_kwargs):
        nonlocal calls
        calls += 1
        if calls == 1:
            started.set()
            await sleep_forever()
        if calls == 2:
            raise TimeoutError
        return subprocess.CompletedProcess(command, 0, b"keyring-fixture\n")

    monkeypatch.setattr(gitlab, "run_process", run)
    statuses = link_status.LinkStatus(share_computer=True)
    url = "https://code.example/org/proj/-/issues/7"
    async with mock_client(no_request) as cancelled_client, mock_client(no_request) as follower_client:
        owner = asyncio.create_task(statuses.status(cancelled_client, url))
        await asyncio.wait_for(started.wait(), 5)
        follower = asyncio.create_task(statuses.status(follower_client, url))
        # Allow the follower to attach to the active refresh before cancellation.
        await asyncio.sleep(0)
        owner.cancel()
        with pytest.raises(asyncio.CancelledError):
            await owner
        assert_static(await asyncio.wait_for(follower, 5), "org/proj")
    assert calls == 2


@pytest.mark.parametrize("change", ["before", "during"])
async def test_keyring_result_cannot_cross_glab_config_revisions(monkeypatch, tmp_path, change):
    monkeypatch.setenv("GLAB_CONFIG_DIR", str(tmp_path))
    config_file(tmp_path, hosts={"code.example": {"api_host": "old-api.example", "use_keyring": True}})

    def rotate():
        config_file(tmp_path, hosts={"code.example": {"api_host": "new-api.example"}}, token="new-global-token")

    calls = 0

    async def run(command, **_kwargs):
        nonlocal calls
        calls += 1
        rotate()
        return subprocess.CompletedProcess(command, 0, b"new-global-token\n")

    monkeypatch.setattr(gitlab, "run_process", run)
    statuses = link_status.LinkStatus(share_computer=True)
    async with mock_client(no_request) as client:
        await statuses.status(client, "https://unknown.example/org/proj/-/issues/7")
        if change == "before":
            rotate()
        assert_static(await statuses.status(client, "https://code.example/org/proj/-/issues/7"), "org/proj")
    assert calls == (change == "during")


async def test_symlinked_glab_file_and_cli_use_the_same_config_directory(monkeypatch, tmp_path):
    legacy = Path.home() / ".config" / "glab-cli"
    legacy.mkdir(parents=True)
    # A dotfiles symlink can have a target basename other than config.yml.
    target = tmp_path / "dotfiles" / "glab.yml"
    config_file(target.parent, hosts={"code.example": {"use_keyring": True}}).rename(target)
    try:
        (legacy / "config.yml").symlink_to(target)
    except OSError:
        pytest.skip("Symlinks are unavailable")
    monkeypatch.setattr(gitlab.shutil, "which", lambda _: "bin/glab")

    async def run(command, *, cwd, env, **_kwargs):
        assert command[0] == os.path.abspath("bin/glab")
        assert Path(env["GLAB_CONFIG_DIR"]) == legacy.resolve()
        assert cwd == Path(legacy.anchor)
        return subprocess.CompletedProcess(command, 0, b"keyring-fixture\n")

    def handle(request):
        assert request.headers["authorization"].removeprefix("Bearer ") == "keyring-fixture"
        return httpx2.Response(200, json={"title": "Resolved", "state": "opened"})

    monkeypatch.setattr(gitlab, "run_process", run)
    async with mock_client(handle) as client:
        result = await link_status.LinkStatus(share_computer=True).status(
            client, "https://code.example/org/proj/-/issues/7"
        )
        assert result is not None and result.title == "Resolved"


async def test_glab_uses_specific_mount_and_rejects_equal_matches(monkeypatch, tmp_path):
    monkeypatch.setenv("GLAB_CONFIG_DIR", str(tmp_path))
    config_file(
        tmp_path,
        hosts={
            "CODE.EXAMPLE": {"api_host": "root-api.example", "token": "root-fixture"},
            "code.example:443": {
                "subfolder": "apps/gitlab",
                "api_host": "mounted-api.example",
                "token": "mounted-fixture",
            },
            "CODE.EXAMPLE:443": {"api_host": "ambiguous-api.example", "token": "ambiguous-fixture"},
        },
    )

    def handle(request):
        assert str(request.url) == "https://mounted-api.example/apps/gitlab/api/v4/projects/org%2Fproj/issues/7"
        assert request.headers["authorization"].removeprefix("Bearer ") == "mounted-fixture"
        return httpx2.Response(200, json={"title": "Mounted", "state": "opened"})

    statuses = link_status.LinkStatus(share_computer=True)
    async with mock_client(handle) as client:
        result = await statuses.status(client, "https://code.example/apps/gitlab/org/proj/-/issues/7")
        assert result is not None and result.project_label == "org/proj" and result.title == "Mounted"
        assert_static(await statuses.status(client, "https://code.example/org/proj/-/issues/7"), "org/proj")


async def test_plaintext_401_reloads_only_on_next_use_of_that_binding(monkeypatch, tmp_path):
    now = 0.0
    monkeypatch.setattr(gitlab, "monotonic", lambda: now)
    monkeypatch.setenv("GLAB_CONFIG_DIR", str(tmp_path))

    def configure(code_settings, other_token):
        config_file(tmp_path, hosts={"code.example": code_settings, "other.example": {"token": other_token}})

    configure({"use_keyring": True}, "other-old")

    async def keyring(*_args):
        return "keyring-fixture"

    monkeypatch.setattr(gitlab, "_keyring_token", keyring)
    attempts = []

    def handle(request):
        token = request.headers["authorization"].removeprefix("Bearer ")
        attempts.append(token)
        return httpx2.Response(401 if token == "revoked-file" else 200, json={"title": "Private", "state": "opened"})

    statuses = link_status.LinkStatus(share_computer=True)
    async with mock_client(handle) as client:
        await statuses.status(client, "https://code.example/org/proj/-/issues/1")
        now = 61.0
        configure({"token": "revoked-file"}, "other-old")
        assert_static(await statuses.status(client, "https://code.example/org/proj/-/issues/7"), "org/proj")
        configure({"token": "rotated-file-token"}, "other-rotated")
        await statuses.status(client, "https://other.example/org/proj/-/issues/7")
        await statuses.status(client, "https://code.example/org/proj/-/issues/8")
    assert attempts == ["keyring-fixture", "revoked-file", "other-old", "rotated-file-token"]


async def test_batch_checks_generations_after_all_requests_finish(monkeypatch):
    monkeypatch.setenv("GITLAB_TOKEN", "public-fixture")
    statuses = link_status.LinkStatus(share_computer=False)
    base = "https://gitlab.com/org/proj/-/issues"

    def handle(request):
        code = 200 if request.url.path.endswith("/7") else 401
        return httpx2.Response(code, json={"title": "Private", "state": "opened"})

    async with mock_client(handle) as client:
        first = await statuses.status(client, f"{base}/7")
        assert first is not None and first.title == "Private"
    create_client = httpx2.AsyncClient

    def client_factory(*, timeout, follow_redirects):
        assert timeout == 5 and follow_redirects is False
        return create_client(transport=httpx2.MockTransport(handle), timeout=timeout, follow_redirects=follow_redirects)

    monkeypatch.setattr(link_status.httpx2, "AsyncClient", client_factory)
    first, second = await statuses.statuses([f"{base}/7", f"{base}/8"])
    assert_static(first, "org/proj")
    assert_static(second, "org/proj", number=8)


@pytest.mark.skipif(os.name != "posix", reason="POSIX file modes")
@pytest.mark.parametrize("mode", [0o644, 0o660])
async def test_glab_rejects_insecure_config_modes(monkeypatch, tmp_path, mode):
    monkeypatch.setenv("GLAB_CONFIG_DIR", str(tmp_path))
    path = config_file(
        tmp_path, hosts={"code.example": {"token": "file-fixture"}, "keyring.example": {"use_keyring": True}}
    )
    path.chmod(mode)

    async def no_cli(*_args, **_kwargs):
        pytest.fail("An insecure configuration must not authorize CLI token lookup")

    monkeypatch.setattr(gitlab, "run_process", no_cli)
    statuses = link_status.LinkStatus(share_computer=True)
    async with mock_client(no_request) as client:
        for host in ("code.example", "keyring.example"):
            assert_static(await statuses.status(client, f"https://{host}/org/proj/-/issues/7"), "org/proj")


def test_glab_reads_config_after_in_place_edit(tmp_path):
    path = write_config(tmp_path, "hosts: {}\n")
    initial = gitlab._read_config_text(path)
    assert initial is not None
    updated = "hosts: {code.example: {use_keyring: true}}\n"
    path.write_text(updated, encoding="utf-8")
    # Keep creation time intact while changing the file's metadata and contents.
    os.utime(path, ns=(1_700_000_000_000_000_000, 1_700_000_000_000_000_000))
    result = gitlab._read_config_text(path)
    assert result is not None and result[0] == updated
    assert result[1] == gitlab._config_revision(path) != initial[1]


@pytest.mark.skipif(os.name != "posix", reason="POSIX FIFO and open file replacement")
@pytest.mark.parametrize("replacement", ["fifo", "regular"])
async def test_glab_rejects_nonregular_configs_and_path_swaps(monkeypatch, tmp_path, replacement):
    monkeypatch.setenv("GLAB_CONFIG_DIR", str(tmp_path))
    path = tmp_path / "config.yml"
    if replacement == "fifo":
        os.mkfifo(path, 0o600)
    else:
        config_file(tmp_path, hosts={"code.example": {"token": "old-fixture"}})
        alternate = config_file(tmp_path / "alternate", hosts={"code.example": {"token": "new-fixture"}})
        revision = gitlab._file_revision
        did_replace = False

        def replace_on_open(metadata):
            nonlocal did_replace
            if not did_replace:
                alternate.replace(path)
                did_replace = True
            return revision(metadata)

        monkeypatch.setattr(gitlab, "_file_revision", replace_on_open)

    async with mock_client(no_request) as client:
        statuses = link_status.LinkStatus(share_computer=True)
        assert_static(await statuses.status(client, "https://code.example/org/proj/-/issues/7"), "org/proj")
    if replacement == "regular":
        assert did_replace


@pytest.mark.parametrize(
    "text",
    [
        "token: 123456\nhosts: {code.example: {use_keyring: true, token: old-host-value}}\n",
        "token: true\nhosts: {code.example: {}}\n",
        "token: global-value\ntoken: ''\nhosts: {code.example: {use_keyring: true}}\n",
        "hosts: {old.example: {token: other}}\nhosts: {code.example: {token: host-value}}\n",
        "hosts: {code.example: {}, code.example: {token: host-value}}\n",
        "hosts:\n  code.example:\n    token: first\n    token: second\n",
    ],
)
async def test_glab_global_token_or_ambiguous_yaml_cannot_authorize_lookup(monkeypatch, tmp_path, text):
    monkeypatch.setenv("GLAB_CONFIG_DIR", str(tmp_path))
    write_config(tmp_path, text)

    async def no_token(*_args):
        pytest.fail("Global tokens and ambiguous host settings must not authorize CLI fallback")

    monkeypatch.setattr(gitlab.Credentials, "_glab_token", no_token)
    async with mock_client(no_request) as client:
        statuses = link_status.LinkStatus(share_computer=True)
        assert_static(await statuses.status(client, "https://code.example/org/proj/-/issues/7"), "org/proj")


@pytest.mark.parametrize("token", ["123456", "true", "2026-12-11"])
async def test_glab_keeps_host_token_scalar_text(monkeypatch, tmp_path, token):
    monkeypatch.setenv("GLAB_CONFIG_DIR", str(tmp_path))
    write_config(
        tmp_path, f"token: unrelated-global\nhosts:\n  code.example:\n    token: {token}\n    use_keyring: false\n"
    )

    def handle(request):
        assert request.headers["authorization"].removeprefix("Bearer ") == token
        return httpx2.Response(200, json={"title": "Scoped", "state": "opened"})

    async with mock_client(handle) as client:
        statuses = link_status.LinkStatus(share_computer=True)
        result = await statuses.status(client, "https://code.example/org/proj/-/issues/7")
    assert result is not None and result.title == "Scoped"


async def test_batch_never_sends_provider_response_cookies(monkeypatch):
    monkeypatch.setenv("GITLAB_HOST", "code.example")
    monkeypatch.setenv("GITLAB_TOKEN", "gitlab-fixture")
    cookie_stored = asyncio.Event()
    requests = []
    original_resolve = gitlab.Credentials.resolve
    create_client = httpx2.AsyncClient

    async def github_token(_host):
        await asyncio.wait_for(cookie_stored.wait(), timeout=5)
        return "github-fixture"

    async def gitlab_resolve(self, resource):
        if resource.number != 7:
            await asyncio.wait_for(cookie_stored.wait(), timeout=5)
        return await original_resolve(self, resource)

    def handle(request):
        path = request.url.path
        assert "cookie" not in request.headers
        requests.append(path)
        if path.startswith("/api/v4/"):
            headers = {"Set-Cookie": "session=fixture; Path=/; Secure"} if path.endswith("/7") else {}
            return httpx2.Response(200, headers=headers, json={"title": "GitLab", "state": "opened"})
        if path == "/api/graphql":
            return httpx2.Response(200, json={"data": {"repository": {"discussion": {"title": "Discussion"}}}})
        return httpx2.Response(200, json={"title": "GitHub", "state": "open"})

    def client_factory(**kwargs):
        async def observed(response):
            if response.request.url.path.endswith("/7"):
                assert client.cookies.get("session") == "fixture"
                cookie_stored.set()

        client = create_client(transport=httpx2.MockTransport(handle), event_hooks={"response": [observed]}, **kwargs)
        return client

    monkeypatch.setattr(github, "_host_token", github_token)
    monkeypatch.setattr(gitlab.Credentials, "resolve", gitlab_resolve)
    monkeypatch.setattr(link_status.httpx2, "AsyncClient", client_factory)
    statuses = link_status.LinkStatus(share_computer=True)
    base = "https://code.example/org/proj"
    results = await statuses.statuses(
        [f"{base}/-/issues/7", f"{base}/issues/8", f"{base}/discussions/9", f"{base}/-/issues/10"]
    )
    assert [artifact.title for artifact in results if artifact is not None] == [
        "GitLab",
        "GitHub",
        "Discussion",
        "GitLab",
    ]
    assert requests[0].endswith("/7") and len(requests) == 4
