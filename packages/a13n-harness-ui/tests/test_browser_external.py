from __future__ import annotations

import asyncio
import json
from http import HTTPStatus
from unittest.mock import AsyncMock, Mock

import pytest
from a13n_harness.capabilities.browser import BrowserError
from a13n_harness_ui.browser import BrowserAccessRequest, BrowserConfigurationSummary, HostBrowsers
from a13n_harness_ui.configuration.models import BrowserConfiguration
from a13n_harness_ui.errors import HarnessUiError
from pydantic import ValidationError
from websockets.asyncio.server import serve

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize(
    "backend, local",
    [
        ({"kind": "external_cdp", "endpoint": "ws://user:token@example.test/browser"}, {}),
        ({"kind": "external_cdp", "endpoint": "https://example.test?token=secret"}, {}),
        ({"kind": "external_cdp", "endpoint": "https://example.test", "headers": {"Host": {"env": "CDP_HOST"}}}, {}),
        ({"kind": "external_cdp", "endpoint": "https://example.test"}, {"executable": "/usr/bin/chromium"}),
        (
            {
                "kind": "a13n_runtime",
                "base_url": "https://example.test/#other",
                "authentication": {"kind": "api_key", "env": "RUNTIME_KEY"},
            },
            {},
        ),
    ],
)
async def test_remote_configuration_rejects_invalid_destinations_and_local_fields(backend, local):
    with pytest.raises(ValidationError):
        BrowserConfiguration(backend=backend, **local)


async def test_runtime_status_excludes_endpoint_paths_and_key_settings():
    hidden = BrowserConfiguration(
        backend={
            "kind": "external_cdp",
            "endpoint": {"env": "BROWSER_ENDPOINT"},
            "headers": {"X-Private-Header": {"credential_ref": "credential-external"}},
        }
    )
    summary = BrowserConfigurationSummary.from_configuration(hidden)
    assert summary.backend.endpoint_display == "configured via environment variable BROWSER_ENDPOINT"
    assert "credential-external" not in summary.model_dump_json()
    assert "X-Private-Header" not in summary.model_dump_json()
    plain = BrowserConfiguration(backend={"kind": "external_cdp", "endpoint": "wss://example.test:8040/a/private/path"})
    assert BrowserConfigurationSummary.from_configuration(plain).backend.endpoint_display == "wss://example.test:8040"


async def test_external_cdp_check_and_pause_do_not_adopt_or_mutate_existing_pages(tmp_path, monkeypatch):
    requests = []
    configured_headers = []
    target_infos = [{"targetId": "foreign", "type": "page", "url": "https://example.test"}]
    guid = "first-chromium"

    async def discovery(connection, request):
        configured_headers.append(request.headers.get("X-CDP-Auth"))
        if request.path.startswith("/tenant/json/version"):
            return connection.respond(
                HTTPStatus.OK,
                json.dumps(
                    {
                        "webSocketDebuggerUrl": f"ws://advertised.invalid/devtools/browser/{guid}",
                    }
                ),
            )
        assert request.path == f"/tenant/devtools/browser/{guid}"
        return None

    responses = {
        "Target.getBrowserContexts": {"browserContextIds": []},
        "Target.setDiscoverTargets": {},
        "Target.getTargets": {"targetInfos": target_infos},
    }

    async def handle(connection):
        async for message in connection:
            request = json.loads(message)
            method = request["method"]
            requests.append(method)
            await connection.send(json.dumps({"id": request["id"], "result": responses[method]}))

    monkeypatch.setenv("TEST_BROWSER_HEADER", "configured-header-value")
    async with serve(handle, "127.0.0.1", 0, process_request=discovery) as server:
        port = server.sockets[0].getsockname()[1]
        config = BrowserConfiguration(
            backend={
                "kind": "external_cdp",
                "endpoint": f"http://127.0.0.1:{port}/tenant/json/version",
                "headers": {"X-CDP-Auth": {"env": "TEST_BROWSER_HEADER"}},
            }
        )
        host = HostBrowsers(root=tmp_path, available=True, authorize=AsyncMock(), configuration=config)
        assert (await host.inspect(config)).ready
        assert requests == ["Target.getBrowserContexts"]
        await host.prepare()
        try:
            assert host.runtime_ready
            assert host.keepalive is None
            binding = await host.admit("thread-a")
            assert binding is not None
            backend = host.backend("thread-a", binding)
            assert await backend.tabs("list") == ()
            with pytest.raises(BrowserError, match="unavailable on external browsers"):
                await backend.downloads()
            paused = await host.control("thread-a", binding, human=True)
            assert paused.state.control == "human"
            assert paused.control_token == ""
            with pytest.raises(HarnessUiError):
                await host.access("thread-a", BrowserAccessRequest(session_id=binding))
            resumed = await host.control("thread-a", binding, human=False, episode=paused.state.control_episode)
            assert resumed.state.control == "agent"

            old_generation = host.runtime_generation
            guid = "replacement-chromium"
            (original,) = server.connections
            await original.close()
            async with asyncio.timeout(3):
                while not host.runtime_ready or old_generation == host.runtime_generation:
                    await asyncio.sleep(0.01)
            replacement = host.binding("thread-a")
            assert replacement is not None and replacement != binding
            with pytest.raises(HarnessUiError, match="session changed"):
                await backend.tabs("list")
            assert await host.backend("thread-a", replacement).tabs("list") == ()
        finally:
            await host.close()
        assert set(configured_headers) == {"configured-header-value"}
        assert set(requests) <= set(responses)


@pytest.mark.usefixtures("migrated_databases")
async def test_remote_status_and_explicit_check_keep_saved_authority_separate(tmp_path, monkeypatch):
    import yaml
    from a13n_harness_ui.browser_drivers import A13nRuntimeDriver
    from a13n_harness_ui.browser_setup import BrowserSetup

    from .test_app import _write_configuration
    from .test_sharing_webui import shared_server

    saved = {
        "kind": "a13n_runtime",
        "base_url": "https://saved.example.test/private-path",
        "authentication": {"kind": "api_key", "env": "SAVED_BROWSER_KEY"},
    }
    draft = {
        "kind": "a13n_runtime",
        "base_url": "https://draft.example.test/other-prefix",
        "authentication": {
            "kind": "api_key",
            "credential_ref": "credential-draft",
        },
    }
    path = _write_configuration(tmp_path)
    document = yaml.safe_load(path.read_text())
    document["browser"] = {"backend": saved}
    path.write_text(yaml.safe_dump(document))
    original = path.read_text()
    checked = []

    async def check(self):
        checked.append(self.configuration.model_dump())
        return BrowserSetup(platform="linux", supported=True, ready=True)

    monkeypatch.setattr(A13nRuntimeDriver, "check", check)
    # Test the status/check routes without scheduling the ordinary App-start claim.
    monkeypatch.setattr(HostBrowsers, "prepare", AsyncMock())
    attach = AsyncMock(side_effect=AssertionError("Check cannot claim runtime ownership"))
    monkeypatch.setattr(A13nRuntimeDriver, "attach", attach)
    async with shared_server(tmp_path, configuration=path, share_computer=True) as (_, app, client):
        assert (await client.post("/api/browser/check", json={"backend": draft})).status_code == 401
        assert not checked
        auth = {"Authorization": "Bearer owner-test-key"}
        response = await client.get("/api/browser", headers=auth)
        assert response.status_code == 200
        assert response.json()["configuration"]["backend"] == {
            "kind": "a13n_runtime",
            "endpoint_display": "https://saved.example.test",
        }
        assert "SAVED_BROWSER_KEY" not in response.text and "private-path" not in response.text
        refused = await client.post(
            "/api/browser/check",
            headers=auth,
            json={
                "backend": {"kind": "a13n_runtime", "base_url": draft["base_url"]},
            },
        )
        assert refused.status_code == 400 and not checked
        response = await client.post("/api/browser/check", headers=auth, json={"backend": draft})
        assert response.status_code == 200 and response.json()["ready"] is True
        assert checked == [{**draft, "authentication": {**draft["authentication"], "env": None}}]
        assert path.read_text() == original
        attach.assert_not_awaited()
        assert not (await client.get("/api/browser", headers=auth)).json()["restart_required"]
        document["browser"] = {"backend": draft}
        path.write_text(yaml.safe_dump(document))
        await app.reload_configuration()
        status = await client.get("/api/browser", headers=auth)
        assert status.json()["restart_required"] is True
        assert status.json()["configuration"]["backend"]["endpoint_display"] == "https://saved.example.test"
        assert "credential-draft" not in status.text and "other-prefix" not in status.text


@pytest.mark.parametrize("delivered", [False, True])
async def test_runtime_reacquires_with_fresh_owner_after_lost_detach(monkeypatch, delivered):
    from a13n_harness.capabilities.browser.cdp import Chromium
    from a13n_harness_ui.browser_drivers import A13nRuntimeDriver
    from a13n_harness_ui.configuration.models import A13nRuntimeBrowserBackend

    config = A13nRuntimeBrowserBackend(
        kind="a13n_runtime",
        base_url="https://runtime.example.test",
        authentication={"kind": "api_key", "env": "RUNTIME_KEY"},
    )
    monkeypatch.setenv("RUNTIME_KEY", "fixture-key")
    chromium = AsyncMock()
    monkeypatch.setattr(Chromium, "connect", AsyncMock(return_value=chromium))
    driver = A13nRuntimeDriver(config, None)
    owner, epoch = None, 0
    settled = []

    async def request(operation, **params):
        nonlocal owner, epoch
        if operation == "attach":
            if params["owner_id"] != owner:
                assert params["expected_owner_epoch"] == epoch
                owner, epoch = params["owner_id"], epoch + 1
                settled.append(owner)
        elif operation == "detach":
            assert (params["owner_id"], params["owner_epoch"]) == (owner, epoch)
            if delivered:
                owner, epoch = None, epoch + 1
                settled.append(owner)
            raise BrowserError("transport dropped")
        else:
            assert operation == "describe"
        return {
            "runtime_id": "fixture",
            "owner_epoch": epoch,
            "phase": "ready" if owner else "detached",
            "protocol_version": 1,
            "viewer_generation": "fixture-viewer",
            "display_size": None,
            "capabilities": {"observer": True, "clipboard": "none", "desktop_resize": True, "viewer_path": "/viewer"},
        }

    monkeypatch.setattr(driver, "request", request)
    first = await driver.attach()
    previous = driver.owner
    driver.sequences["control"] = 7
    await driver.detach()
    second = await driver.attach()
    assert driver.owner != previous and second.incarnation != first.incarnation
    assert settled == ([previous, None, driver.owner] if delivered else [previous, driver.owner])
    assert driver.sequences == {"view": 0, "control": 0}


async def test_generic_browser_creation_does_not_request_a_native_window(tmp_path):
    from a13n_harness.capabilities.browser.cdp import Chromium, Page
    from a13n_harness_ui.browser import Binding

    config = BrowserConfiguration(backend={"kind": "external_cdp", "endpoint": "http://localhost:1"})
    host = HostBrowsers(root=tmp_path, available=True, authorize=AsyncMock(), configuration=config)
    runtime = Chromium(Mock())
    page = Page("owned-target", "fixture-session")
    runtime.pages[page.target] = page
    host.runtime = runtime
    binding = host.bindings["thread-a"] = Binding(status="ready")
    scope = host.make_scope("thread-a", binding)
    create = AsyncMock(return_value=page)
    runtime.create = create
    runtime.send = AsyncMock(
        side_effect=[{"targetInfos": []}, {"targetInfos": [{"type": "page", "targetId": page.target}]}]
    )
    assert [tab.target for tab in await scope.tabs("new")] == [page.target]
    create.assert_awaited_once_with(new_window=False)


async def test_failed_retake_preserves_control_lease_expiry(tmp_path, monkeypatch):
    from a13n_harness.capabilities.browser.cdp import Chromium
    from a13n_harness_ui import browser as module
    from a13n_harness_ui.browser import Binding
    from a13n_harness_ui.browser_drivers import A13nRuntimeDriver, BrowserAttachment

    monkeypatch.setattr(module, "CONTROL_LEASE_SECONDS", 0.08)
    config = BrowserConfiguration(
        backend={
            "kind": "a13n_runtime",
            "base_url": "https://runtime.example.test",
            "authentication": {"kind": "api_key", "env": "RUNTIME_KEY"},
        }
    )
    host = HostBrowsers(root=tmp_path, available=True, authorize=AsyncMock(), configuration=config)
    assert isinstance(host.driver, A13nRuntimeDriver)
    runtime = Chromium(Mock())
    runtime.send = AsyncMock(return_value={"targetInfos": []})
    host.runtime = runtime
    host.runtime_ready = True
    host.attachment = BrowserAttachment(runtime, "inc-1", host.driver)
    binding = host.bindings["thread-a"] = Binding(status="ready")
    binding.scope = host.make_scope("thread-a", binding)

    take_control = AsyncMock(side_effect=[None, BrowserError("runtime rejected lease")])
    settle_input = AsyncMock()
    monkeypatch.setattr(host.driver, "take_control", take_control)
    monkeypatch.setattr(host.driver, "settle_input", settle_input)

    await host.control("thread-a", binding.identity, human=True)
    initial_task = host.lease_task
    assert initial_task is not None and not initial_task.done()

    with pytest.raises(BrowserError, match="runtime rejected lease"):
        await host.control("thread-a", binding.identity, human=True)

    assert not host.runtime_failed
    assert host.human_thread == "thread-a"
    assert host.lease_task is not None and not host.lease_task.done()
    assert settle_input.await_count >= 2

    await asyncio.wait_for(host.released.wait(), timeout=1.0)
    assert host.human_thread == ""
    assert host.state("thread-a").control == "agent"
