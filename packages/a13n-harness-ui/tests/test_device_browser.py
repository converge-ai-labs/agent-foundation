"""Device browser admission and scope ownership on the real WebUI listener."""

from __future__ import annotations

import asyncio
import hashlib
import json
from contextlib import asynccontextmanager, suppress
from dataclasses import dataclass, field
from typing import TYPE_CHECKING

import httpx
import pytest
from a13n_envd_client.browser import CDP_SUBPROTOCOL, CDP_TUNNEL_TOKEN_HEADER, CdpMessageDecoder, encode_cdp_message
from a13n_harness.capabilities.browser import BrowserError, BrowserRuntimeChanged
from a13n_harness_ui.configuration.models import ApiKeyAuthentication, PairedDeviceAuthentication
from a13n_harness_ui.device_browser import BrowserMode, DeviceBrowserPrepare
from a13n_harness_ui.model_accounts.api_keys import ApiKeyInput, ApiKeyStore
from a13n_harness_ui.surfaces import NewThreadDefaults
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidStatus
from websockets.typing import Subprotocol

from .test_browser_context import browser_context_text
from .test_device_runtime import HEADERS, app_listener, resource

if TYPE_CHECKING:
    from websockets.asyncio.client import ClientConnection

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]
_DEVICE = "device-build"
_NATIVE = "native-build"
_CREDENTIAL = "a" * 64  # Device fixture, not an operator credential.
_CREDENTIAL_REF = "device-test-key"


async def eventually(predicate):
    async with asyncio.timeout(8):
        while not (result := predicate()):
            await asyncio.sleep(0.01)
        return result


def _descriptor(policy):
    return {
        "device_id": _NATIVE,
        "generation": 1,
        "path_style": "posix",
        "default_working_directory": "/work",
        "directory_discovery": False,
        "available_methods": []
        if policy == "off"
        else ["browser.describe", "browser.prepare", "browser.open_cdp", "browser.stop"],
        "boundary": {
            "sandbox": {"mode": "disabled"},
            "egress": "inherit",
            "privilege_gain_blocked": False,
            "backend": "native",
            "policy_digest": "a" * 64,
        },
        "limits": {
            "max_request_bytes": 4096,
            "max_response_bytes": 4096,
            "max_concurrent_operations": 4,
            "max_processes": 4,
            "max_operation_duration_ms": 1000,
            "max_output_preview_bytes": 128,
            "max_output_bytes_per_stream": 1024,
            "max_transfer_frame_bytes": 128 * 1024,
            "max_concurrent_file_transfers": 2,
            "max_file_transfer_bytes": 4096,
            "max_file_bytes": 4096,
        },
        "lifecycle": {"idle_timeout_ms": 30_000},
    }


@dataclass
class BrowserPeer:
    policy: str = "auto"
    resumable: bool = False
    retained_slot: str | None = None
    continuity_key: str | None = field(default=None, repr=False)
    reason: str | None = None
    phase: str = "idle"
    mode: str | None = None
    generation: int = 1
    slot: str = "slot-idle"
    token: asyncio.Future[str] = field(default_factory=lambda: asyncio.get_running_loop().create_future(), repr=False)
    commands: list[str] = field(default_factory=list)
    requested_modes: list[str | None] = field(default_factory=list)
    targets: list[str] = field(default_factory=lambda: ["user-tab"])
    withheld: asyncio.Event = field(default_factory=asyncio.Event)
    withheld_calls: int = 0
    withhold_create: bool = False

    async def eip(self, socket: ClientConnection):
        async for raw in socket:
            call = json.loads(raw)
            method = call["method"]
            self.commands.append(method)
            if method == "initialize":
                descriptor = _descriptor(self.policy)
                if self.resumable:
                    descriptor["available_methods"].append("browser.open_resumable_cdp")
                result = {"server": {"name": "a13n-envd", "version": "0"}, "descriptor": descriptor}
            else:
                assert call["params"]["expected_generation"] == 1
                assert call["params"]["expected_device_id"] == _NATIVE
                if method == "browser.prepare":
                    assert call["params"]["expected_slot"] == self.slot
                    mode = call["params"].get("mode")
                    self.requested_modes.append(mode)
                    if mode is not None and self.policy not in ("auto", mode):
                        await socket.send(
                            json.dumps(
                                {
                                    "jsonrpc": "2.0",
                                    "id": call["id"],
                                    "error": {
                                        "code": -32000,
                                        "message": "Requested mode is forbidden by daemon policy",
                                    },
                                }
                            )
                        )
                        continue
                    self.mode = mode or ("managed" if self.policy == "managed" else "attach")
                    self.slot = "slot-prepared"
                    self.phase = "prepared"
                elif method in ("browser.open_cdp", "browser.open_resumable_cdp"):
                    assert call["params"]["expected_slot"] == self.slot
                    if method == "browser.open_resumable_cdp":
                        key = call["params"]["continuity_key"]
                        if self.retained_slot:
                            assert self.continuity_key == key
                        else:
                            self.retained_slot, self.continuity_key = self.slot, key
                        self.reason = None
                    self.phase = "opening"
                    self.token.set_result(call["params"]["tunnel_token"])
                elif method == "browser.stop":
                    assert call["params"]["expected_slot"] == self.slot
                    self.retained_slot = None
                    self.phase = "stopped" if call["params"]["action"] == "stop" else "disconnected"
                else:
                    assert method == "browser.describe"
                result = {
                    "device_id": _NATIVE,
                    "generation": self.generation,
                    "slot": self.slot,
                    "policy": self.policy,
                    "mode": self.mode,
                    "phase": self.phase,
                    "channel": "chrome",
                }
                if self.retained_slot and (self.phase != "opening" or self.slot != self.retained_slot):
                    result["retained_slot"] = self.retained_slot
                if self.reason:
                    result["reason"] = self.reason
            await socket.send(json.dumps({"jsonrpc": "2.0", "id": call["id"], "result": result}))

    async def cdp(self, socket: ClientConnection):
        decoder = CdpMessageDecoder()
        async for frame in socket:
            message = decoder.feed(frame)
            if message is None:
                continue
            call = json.loads(message)
            match call["method"]:
                case "Target.getBrowserContexts":
                    if self.retained_slot:
                        self.phase = "connected"
                    result = {"browserContextIds": []}
                case "Browser.getVersion":
                    result = {"product": call["params"]["payload"]}
                case "Target.getTargets":
                    result = {
                        "targetInfos": [{"targetId": key, "type": "page", "url": "about:blank"} for key in self.targets]
                    }
                case "Target.createTarget":
                    self.targets.append("owned-tab")
                    if self.withhold_create:
                        self.withheld_calls += 1
                        self.withheld.set()
                        continue
                    result = {"targetId": "owned-tab"}
                case "Target.attachToTarget":
                    result = {"sessionId": call["params"]["targetId"] + "-session"}
                case "Target.closeTarget":
                    self.targets.remove(call["params"]["targetId"])
                    result = {"success": True}
                case _:
                    result = {}
            for part in encode_cdp_message(json.dumps({"id": call["id"], "result": result})):
                await socket.send(part)


@asynccontextmanager
async def attached_peer(app, path, peer):
    async with connect(
        path,
        subprotocols=[Subprotocol("eip.v1")],
        additional_headers={"Authorization": f"Bearer {_CREDENTIAL}"},
        proxy=None,
    ) as socket:
        listener = asyncio.create_task(peer.eip(socket))
        try:
            await eventually(lambda: app._devices.browsers.carrier(_DEVICE))
            yield socket
        finally:
            listener.cancel()
            with suppress(asyncio.CancelledError):
                await listener


@asynccontextmanager
async def attached_browser(tmp_path, *, credential_ref=False, policy="auto", resumable=False):
    if credential_ref:
        store = ApiKeyStore(tmp_path / "data/auth.json")
        await store.put(ApiKeyInput.model_validate({"credential_ref": _CREDENTIAL_REF, "key": _CREDENTIAL}))
        auth = ApiKeyAuthentication(kind="api_key", credential_ref=_CREDENTIAL_REF)
    else:
        auth = PairedDeviceAuthentication(credential_digest=hashlib.sha256(_CREDENTIAL.encode()).hexdigest())
    recipe = resource("websocket", "").model_copy(update={"authentication": auth})
    async with app_listener(tmp_path, recipe) as (app, http, ws):
        path = ws + f"/api/devices/{_DEVICE}/connect"
        peer = BrowserPeer(policy=policy, resumable=resumable)
        async with attached_peer(app, path, peer) as socket:
            yield app, http, path, socket, peer


def cdp_connect(path, token, *, credential=_CREDENTIAL, protocols=(CDP_SUBPROTOCOL,)):
    return connect(
        path,
        subprotocols=[Subprotocol(protocol) for protocol in protocols],
        proxy=None,
        additional_headers={"Authorization": f"Bearer {credential}", CDP_TUNNEL_TOKEN_HEADER: token},
    )


async def denied(*args, **kwargs):
    with pytest.raises(InvalidStatus) as error:
        async with cdp_connect(*args, **kwargs):
            pytest.fail("Invalid CDP admission reached upgrade")
    assert error.value.response.status_code == 403


@pytest.mark.parametrize("fence", ["disconnect", "revoke", "rotate", "stop"])
async def test_shared_device_tunnel_preserves_eip_and_owned_scope_cleanup(tmp_path, fence):
    async with attached_browser(tmp_path, credential_ref=fence == "rotate") as (app, http, path, eip, peer):
        browsers = app._devices.browsers
        async with httpx.AsyncClient(base_url=http, headers=HEADERS, trust_env=False) as api:
            assert (await api.get(f"/api/devices/{_DEVICE}/browser")).json()["phase"] == "idle"
            assert "browser.prepare" not in peer.commands
            thread = await app.create_thread(defaults=NewThreadDefaults(browser_bindings=("device-absent", _DEVICE)))
            capture = await app._root_runs._executor.capture(thread_id=thread.thread_id, prompt="Browser catalog")
            assert [binding.key for binding in capture.browser_catalog.bindings] == ["device-absent", _DEVICE]
            assert capture.browser_catalog.bindings[0].supported_tools == frozenset()
            assert capture.browser_catalog.bindings[1].supports("tabs")
            assert capture.browser_catalog.context.get_toolset() is None
            assert "browser.prepare" not in peer.commands
            first = browsers.binding(_DEVICE, "thread-first")
            second = browsers.binding(_DEVICE, "thread-second")
            assert first is not None and second is not None
            assert not first.supports("files") and not first.supports("resize")
            assert "browser.prepare" not in peer.commands
            tasks = asyncio.gather(first.backend.tabs("list"), second.backend.tabs("list"))
            try:
                token = await asyncio.wait_for(asyncio.shield(peer.token), 8)
                await denied(path, token, protocols=(CDP_SUBPROTOCOL, "eip.v1"))
                await denied(path, token, credential="b" * 64)
                await denied(path.replace(_DEVICE, "device-absent"), token)
                peer.slot = "slot-other"
                await denied(path, token)
                peer.slot = "slot-prepared"
                async with cdp_connect(path, token) as tunnel:
                    responder = asyncio.create_task(peer.cdp(tunnel))
                    try:
                        assert all(tabs[0].target == "user-tab" for tabs in await asyncio.wait_for(tasks, 8))
                        await denied(path, token)
                        assert peer.commands.count("browser.prepare") == 1
                        assert peer.commands.count("browser.open_cdp") == 1
                        scopes = browsers.carrier(_DEVICE).scopes
                        assert await first.backend.tabs("select", target="user-tab")
                        assert scopes["thread-first"].selected_target == "user-tab"
                        assert scopes["thread-first"].targets == frozenset()
                        assert scopes["thread-second"].selected_target is None
                        assert all(
                            scope.tab_access == "global"
                            and scope.tab_placement == "target_only"
                            and not scope.fallback_selection
                            for scope in scopes.values()
                        )
                        await second.backend.tabs("new")
                        await browsers.retire_thread("thread-second")
                        assert peer.targets == ["user-tab"]
                        payload = "x" * (1024 * 1024 + 10)
                        chromium = browsers.carrier(_DEVICE).chromium
                        assert await chromium.send("Browser.getVersion", {"payload": payload}) == {"product": payload}
                        assert (await api.get(f"/api/devices/{_DEVICE}/browser")).json()["phase"] == "connected"
                        if fence == "revoke":
                            assert (await api.post(f"/api/devices/{_DEVICE}/revoke")).status_code == 200
                        elif fence == "rotate":
                            external_store = ApiKeyStore(tmp_path / "data/auth.json")
                            await external_store.put(
                                ApiKeyInput.model_validate(
                                    {"credential_ref": _CREDENTIAL_REF, "key": "rotated-fixture"}
                                )
                            )
                        elif fence == "stop":
                            stopped = await api.post(f"/api/devices/{_DEVICE}/browser/stop", json={"action": "stop"})
                            assert stopped.status_code == 200 and stopped.json()["phase"] == "stopped", stopped.text
                            assert (await browsers.carrier(_DEVICE).connection.browser_describe()).phase == "stopped"
                        else:
                            await eip.close()
                        await asyncio.wait_for(tunnel.wait_closed(), 8)
                        assert not chromium.connected
                        with pytest.raises(BrowserError, match=r"no longer valid"):
                            await first.backend.tabs("list")
                    finally:
                        responder.cancel()
                        with suppress(asyncio.CancelledError, ConnectionClosed):
                            await responder
            finally:
                tasks.cancel()
                await asyncio.gather(tasks, return_exceptions=True)


@pytest.mark.parametrize("fence", ["expiry", "generation", "disconnect", "revoke"])
async def test_pending_device_browser_upgrade_fences(tmp_path, fence):
    async with attached_browser(tmp_path) as (app, _, path, eip, peer):
        browsers = app._devices.browsers
        await browsers.prepare(_DEVICE, DeviceBrowserPrepare())
        token = await asyncio.wait_for(asyncio.shield(peer.token), 8)
        pending = browsers.carrier(_DEVICE).pending
        clock = browsers._clock
        assert 14 < pending.expires - clock() <= 15
        if fence == "expiry":
            browsers._clock = lambda: pending.expires
        elif fence == "generation":
            peer.generation = 2
        elif fence == "disconnect":
            await eip.close()
        elif fence == "revoke":
            await app.revoke_device(_DEVICE)
        await denied(path, token)
        assert not pending.consumed
        if fence == "expiry":
            assert await browsers.carrier(_DEVICE).connection.browser_describe()


@asynccontextmanager
async def opened_peer_tunnel(path, peer):
    token = await asyncio.wait_for(asyncio.shield(peer.token), 8)
    async with cdp_connect(path, token) as tunnel:
        responder = asyncio.create_task(peer.cdp(tunnel))
        try:
            yield tunnel
        finally:
            responder.cancel()
            with suppress(asyncio.CancelledError, ConnectionClosed):
                await responder


async def test_disallowed_browser_switch_leaves_attach_only_tunnel_and_retry_intact(tmp_path):
    async with attached_browser(tmp_path, policy="attach") as (app, http, path, _, peer):
        browsers = app._devices.browsers
        first = browsers.binding(_DEVICE, "thread-first")
        assert first is not None
        await app.prepare_device_browser(_DEVICE, DeviceBrowserPrepare())
        async with opened_peer_tunnel(path, peer):
            assert (await first.backend.tabs("list"))[0].target == "user-tab"
            async with httpx.AsyncClient(base_url=http, headers=HEADERS, trust_env=False) as api:
                rejected = await api.post(
                    f"/api/devices/{_DEVICE}/browser/prepare", json={"action": "switch", "mode": "managed"}
                )
                assert rejected.status_code == 400 and "does not allow managed mode" in rejected.text
                assert "browser.stop" not in peer.commands
                assert peer.requested_modes == [None]
                assert (await first.backend.tabs("list"))[0].target == "user-tab"
                assert browsers.snapshot(_DEVICE).phase == "connected"
                stopped = await api.post(f"/api/devices/{_DEVICE}/browser/stop", json={"action": "disconnect"})
                assert stopped.status_code == 200, stopped.text
        peer.token = asyncio.get_running_loop().create_future()
        await app.prepare_device_browser(_DEVICE, DeviceBrowserPrepare(action="retry"))
        second = browsers.binding(_DEVICE, "thread-second")
        assert second is not None
        async with opened_peer_tunnel(path, peer):
            assert (await second.backend.tabs("list"))[0].target == "user-tab"
            assert peer.requested_modes == [None, None]


@pytest.mark.parametrize("recovery", ["reconnect", "switch", "retry"])
async def test_browser_context_does_not_rebind_a_run_after_device_recovery(tmp_path, recovery):
    async with attached_browser(tmp_path) as (app, _, path, eip, peer):
        browsers = app._devices.browsers
        thread = await app.create_thread(defaults=NewThreadDefaults(browser_bindings=(_DEVICE,)))
        executor = app._root_runs._executor

        async def capture_catalog():
            admitted = await executor.capture(thread_id=thread.thread_id, prompt="Use the bound Device browser")
            return admitted.browser_catalog

        original = browsers.carrier(_DEVICE)
        initial = (
            DeviceBrowserPrepare(action="switch", mode=BrowserMode.MANAGED)
            if recovery == "reconnect"
            else DeviceBrowserPrepare()
        )
        await app.prepare_device_browser(_DEVICE, initial)
        old_catalog = await capture_catalog()
        old_backend = old_catalog.bindings[0].backend

        async def verify_new_run():
            new_catalog = await capture_catalog()
            async with opened_peer_tunnel(path, peer):
                assert (await new_catalog.bindings[0].backend.tabs("list"))[0].target == "user-tab"
                assert new_catalog.context is not None and old_catalog.context is not None
                mode = "managed" if recovery == "switch" else "attach"
                assert (
                    f"{_DEVICE} (Build): ready, {mode}"
                    in (await browser_context_text(new_catalog.context)).splitlines()
                )
                context = await browser_context_text(old_catalog.context)
                assert f"{_DEVICE} (Build): ready" not in context
                assert "binding is no longer valid" in context and "new Run" in context
                with pytest.raises(BrowserError, match="Start a new Run"):
                    await old_backend.tabs("list")

        async with opened_peer_tunnel(path, peer) as tunnel:
            assert (await old_backend.tabs("list"))[0].target == "user-tab"
            assert old_catalog.context is not None
            mode = "managed" if recovery == "reconnect" else "attach"
            assert f"{_DEVICE} (Build): ready, {mode}" in (await browser_context_text(old_catalog.context)).splitlines()
            if recovery == "reconnect":
                assert peer.requested_modes == ["managed"]
                await eip.close()
            elif recovery == "retry":
                await tunnel.close()
                await eventually(lambda: browsers.snapshot(_DEVICE).phase == "disconnected")
            else:
                peer.token = asyncio.get_running_loop().create_future()
                await app.prepare_device_browser(
                    _DEVICE, DeviceBrowserPrepare(action="switch", mode=BrowserMode.MANAGED)
                )
        if recovery == "reconnect":
            await eventually(lambda: not app._devices._browser_carriers)
            peer = BrowserPeer(policy="attach")
            async with attached_peer(app, path, peer):
                assert browsers.carrier(_DEVICE) is not original
                await app.prepare_device_browser(_DEVICE, DeviceBrowserPrepare(action="retry"))
                await verify_new_run()
                assert peer.requested_modes == [None] and peer.mode == "attach"
        else:
            assert browsers.carrier(_DEVICE) is original
            if recovery == "retry":
                peer.token = asyncio.get_running_loop().create_future()
                await app.prepare_device_browser(_DEVICE, DeviceBrowserPrepare(action="retry"))
            await verify_new_run()


async def test_browser_disabled_keeps_device_online(tmp_path):
    async with attached_browser(tmp_path, policy="off") as (_, http, _, _, peer):
        async with httpx.AsyncClient(base_url=http, headers=HEADERS, trust_env=False) as api:
            status = (await api.get(f"/api/devices/{_DEVICE}/browser")).json()
            assert status["online"] and not status["browser_supported"]
            assert status["reason"] == "browser_disabled"
            assert peer.commands == ["initialize"]


async def test_http_device_browser_reports_unsupported_transport(tmp_path):
    async with app_listener(tmp_path, resource("http", "https://example.invalid")) as (_, http, _):
        async with httpx.AsyncClient(base_url=http, headers=HEADERS, trust_env=False) as api:
            status = (await api.get(f"/api/devices/{_DEVICE}/browser")).json()
            assert not status["browser_supported"]
            assert status["reason"] == "transport_unsupported"


async def test_legacy_client_keeps_eip_online_without_device_browser_support(tmp_path, monkeypatch):
    from a13n_envd_client import EIPDeviceConnection
    from a13n_harness_ui.device_browser import _browser_client_available

    monkeypatch.delattr(EIPDeviceConnection, "browser_describe")
    _browser_client_available.cache_clear()
    try:
        async with attached_browser(tmp_path) as (app, http, _, eip, peer):
            async with httpx.AsyncClient(base_url=http, headers=HEADERS, trust_env=False) as api:
                path = f"/api/devices/{_DEVICE}/browser"
                response = await api.get(path)
                assert response.status_code == 200, response.text
                status = response.json()
                assert status["online"] and not status["browser_supported"]
                assert status["reason"] == "envd_client_upgrade_required"
                assert "Upgrade a13n-envd-client" in status["guidance"]
                for action, data in (("prepare", {"action": "prepare"}), ("stop", {"action": "stop"})):
                    unavailable = await api.post(f"{path}/{action}", json=data)
                    assert unavailable.status_code == 400 and "Upgrade a13n-envd-client" in unavailable.text
                assert app._devices.browsers.binding(_DEVICE, "thread-test") is None
                assert not app._devices.browsers.carrier(_DEVICE).connection.is_closed
                assert eip.close_code is None
                assert peer.commands == ["initialize"]
    finally:
        _browser_client_available.cache_clear()


async def test_duplicate_carrier_is_retryable_and_legacy_sdk_can_open_on_new_daemon(tmp_path, monkeypatch):
    from a13n_envd_client import EIPDeviceConnection

    monkeypatch.delattr(EIPDeviceConnection, "browser_open_resumable_cdp", raising=False)
    async with attached_browser(tmp_path, resumable=True) as (app, _, path, _, peer):
        async with connect(
            path,
            subprotocols=[Subprotocol("eip.v1")],
            additional_headers={"Authorization": f"Bearer {_CREDENTIAL}"},
            proxy=None,
        ) as duplicate:
            await asyncio.wait_for(duplicate.wait_closed(), 5)
            assert duplicate.close_code == 1013
        await app.prepare_device_browser(_DEVICE, DeviceBrowserPrepare())
        async with opened_peer_tunnel(path, peer):
            binding = app._devices.browsers.binding(_DEVICE, "thread")
            assert (await binding.backend.tabs("list"))[0].target == "user-tab"
            assert peer.commands.count("browser.open_cdp") == 1


async def test_installed_sdk_negotiates_recovery_on_the_webui_listener(tmp_path):
    from a13n_envd_client import EIPDeviceConnection

    async with attached_browser(tmp_path, resumable=True) as (app, _, path, _, peer):
        browsers = app._devices.browsers
        await app.prepare_device_browser(_DEVICE, DeviceBrowserPrepare())
        async with opened_peer_tunnel(path, peer) as tunnel:
            first = browsers.binding(_DEVICE, "used").backend
            assert (await first.tabs("list"))[0].target == "user-tab"
            unused = browsers.binding(_DEVICE, "unused").backend
            peer.withhold_create = True
            dispatched = asyncio.create_task(first.tabs("new"))
            async with asyncio.timeout(5):
                await peer.withheld.wait()
            peer.slot, peer.phase, peer.reason = "rotated", "disconnected", "timeout"
            peer.token = asyncio.get_running_loop().create_future()
            await tunnel.close()
            with pytest.raises(BrowserError) as error:
                await dispatched
            assert error.value.dispatch == "unknown"
        if not hasattr(EIPDeviceConnection, "browser_open_resumable_cdp"):
            await eventually(lambda: browsers.snapshot(_DEVICE).reason == "timeout")
            assert not browsers.snapshot(_DEVICE).auto_reconnect and not peer.token.done()
            return
        async with opened_peer_tunnel(path, peer):
            assert (await unused.tabs("list"))[0].target == "user-tab"
            assert peer.commands.count("browser.open_resumable_cdp") == 2
            assert peer.commands.count("browser.prepare") == 1 and "browser.stop" not in peer.commands
            with pytest.raises(BrowserRuntimeChanged):
                await first.tabs("list")
            tabs = await first.tabs("list")
            assert {tab.target for tab in tabs} == {"user-tab", "owned-tab"}
            assert not any(tab.selected for tab in tabs)
            assert peer.withheld_calls == 1
