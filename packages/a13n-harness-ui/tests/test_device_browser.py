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
from a13n_harness.capabilities.browser import BrowserError
from a13n_harness_ui.configuration.models import ApiKeyAuthentication, PairedDeviceAuthentication
from a13n_harness_ui.device_browser import DeviceBrowserPrepare
from a13n_harness_ui.model_accounts.api_keys import ApiKeyInput, ApiKeyStore
from a13n_harness_ui.surfaces import NewThreadDefaults
from websockets.asyncio.client import connect
from websockets.exceptions import ConnectionClosed, InvalidStatus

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


def _descriptor():
    return {
        "device_id": _NATIVE,
        "generation": 1,
        "path_style": "posix",
        "default_working_directory": "/work",
        "directory_discovery": False,
        "available_methods": ["browser.describe", "browser.prepare", "browser.open_cdp", "browser.stop"],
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
    phase: str = "idle"
    generation: int = 1
    slot: str = "slot-idle"
    token: asyncio.Future[str] = field(default_factory=lambda: asyncio.get_running_loop().create_future(), repr=False)
    commands: list[str] = field(default_factory=list)
    targets: list[str] = field(default_factory=lambda: ["user-tab"])

    async def eip(self, socket: ClientConnection):
        async for raw in socket:
            call = json.loads(raw)
            method = call["method"]
            self.commands.append(method)
            if method == "initialize":
                result = {"server": {"name": "a13n-envd", "version": "0"}, "descriptor": _descriptor()}
            else:
                assert call["params"]["expected_generation"] == 1
                assert call["params"]["expected_device_id"] == _NATIVE
                if method == "browser.prepare":
                    assert call["params"]["expected_slot"] == self.slot
                    self.slot = "slot-prepared"
                    self.phase = "prepared"
                elif method == "browser.open_cdp":
                    assert call["params"]["expected_slot"] == self.slot
                    self.phase = "opening"
                    self.token.set_result(call["params"]["tunnel_token"])
                elif method == "browser.stop":
                    assert call["params"]["expected_slot"] == self.slot
                    self.phase = "stopped" if call["params"]["action"] == "stop" else "disconnected"
                else:
                    assert method == "browser.describe"
                result = {
                    "device_id": _NATIVE,
                    "generation": self.generation,
                    "slot": self.slot,
                    "policy": "auto",
                    "mode": None if self.phase == "idle" else "attach",
                    "phase": self.phase,
                    "channel": "chrome",
                }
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
                    result = {"browserContextIds": []}
                case "Browser.getVersion":
                    result = {"product": call["params"]["payload"]}
                case "Target.getTargets":
                    result = {
                        "targetInfos": [{"targetId": key, "type": "page", "url": "about:blank"} for key in self.targets]
                    }
                case "Target.createTarget":
                    self.targets.append("owned-tab")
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
async def attached_browser(tmp_path, *, credential_ref=False):
    if credential_ref:
        store = ApiKeyStore(tmp_path / "data/auth.json")
        await store.put(ApiKeyInput.model_validate({"credential_ref": _CREDENTIAL_REF, "key": _CREDENTIAL}))
        auth = ApiKeyAuthentication(kind="api_key", credential_ref=_CREDENTIAL_REF)
    else:
        auth = PairedDeviceAuthentication(credential_digest=hashlib.sha256(_CREDENTIAL.encode()).hexdigest())
    recipe = resource("websocket", "").model_copy(update={"authentication": auth})
    async with app_listener(tmp_path, recipe) as (app, http, ws):
        path = ws + f"/api/devices/{_DEVICE}/connect"
        async with connect(
            path, subprotocols=["eip.v1"], additional_headers={"Authorization": f"Bearer {_CREDENTIAL}"}, proxy=None
        ) as socket:
            peer = BrowserPeer()
            listener = asyncio.create_task(peer.eip(socket))
            try:
                await eventually(lambda: app._devices.browsers.carrier(_DEVICE))
                yield app, http, path, socket, peer
            finally:
                listener.cancel()
                with suppress(asyncio.CancelledError):
                    await listener


def cdp_connect(path, token, *, credential=_CREDENTIAL, protocols=(CDP_SUBPROTOCOL,)):
    return connect(
        path,
        subprotocols=protocols,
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
                        with pytest.raises(BrowserError, match=r"closed|disconnected|owner recovery"):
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
