"""Attached gateway authority and retained Desktop observer slots."""

import asyncio
import json
import time
from argparse import Namespace
from pathlib import Path
from unittest.mock import AsyncMock, Mock

import pytest
from a13n_service.providers.browser import runtime
from a13n_service.providers.environment import desktop_guest
from websockets.asyncio.client import connect
from websockets.asyncio.server import serve
from websockets.exceptions import InvalidStatus
from websockets.typing import Subprotocol

pytestmark = pytest.mark.anyio
INFO = {"viewer_generation": "viewer", "desktop_resize_available": True, "display_size": None}
TOKEN = "fixture-runtime-token-" * 2
BINARY = Subprotocol("binary")


@pytest.fixture
def instance(tmp_path):
    credential = tmp_path / "credential"
    credential.write_text(TOKEN)
    instance = runtime.Runtime(
        Namespace(
            root=tmp_path,
            guest=Path(desktop_guest.__file__),
            access_mode="attached",
            credential_file=credential,
            listen="127.0.0.1",
            cdp_port=0,
        )
    )
    return instance


def headers(owner=None, grant=None):
    values = {"Authorization": f"Bearer {TOKEN}"}
    if owner is not None:
        values.update({"X-A13n-Owner-Id": owner, "X-A13n-Owner-Epoch": "1"})
    if grant is not None:
        values["X-A13n-Viewer-Grant"] = grant
    return values


async def control(endpoint, operation, **kwargs):
    async with connect(endpoint + "/control", additional_headers=headers(), proxy=None) as socket:
        assert socket.subprotocol is None
        await socket.send(json.dumps({"operation": operation, **kwargs}))
        return json.loads(await socket.recv())


async def test_attached_gateway_fences_both_relays_before_settle(instance, monkeypatch):
    received = []
    settling, finish = asyncio.Event(), asyncio.Event()

    async def echo(socket):
        received.append(socket.request)
        async for raw in socket:
            await socket.send(raw)

    async def guest(_root, command):
        if command["operation"] == "verify_viewer":
            return {"result": {"active": command["token"] == "view/+?"}}
        if command["operation"] == "settle_owner":
            if command["owner_epoch"] == 2:
                settling.set()
                await finish.wait()
            return {"result": {"input_cleanup_complete": True}}
        return {"result": {}}

    monkeypatch.setattr(instance.guest, "call", guest)
    async with serve(echo, "127.0.0.1", 0, subprotocols=[BINARY]) as viewer, serve(echo, "127.0.0.1", 0) as cdp:
        instance.args.viewer_port = viewer.sockets[0].getsockname()[1]
        instance.cdp_url = f"ws://127.0.0.1:{cdp.sockets[0].getsockname()[1]}"
        async with instance.gateway(0, INFO) as port:
            endpoint = f"ws://127.0.0.1:{port}"
            cdp_path = endpoint + f"/cdp/{instance.nonce}"
            viewer_path = endpoint + "/viewer"
            with pytest.raises(InvalidStatus) as unfenced:
                async with connect(cdp_path, additional_headers=headers(), proxy=None):
                    pytest.fail("CDP admitted without an owner")
            assert unfenced.value.response.status_code == 403
            attached = await control(
                endpoint, "attach", runtime_id=instance.nonce, expected_owner_epoch=0, owner_id="first"
            )
            assert attached["phase"] == "ready" and attached["owner_epoch"] == 1
            assert (
                await control(endpoint, "attach", runtime_id=instance.nonce, expected_owner_epoch=0, owner_id="first")
                == attached
            )
            for supplied in (headers("first", "invalid"), headers("other", "view/+?")):
                with pytest.raises(InvalidStatus) as denied:
                    async with connect(viewer_path, additional_headers=supplied, proxy=None, subprotocols=[BINARY]):
                        pytest.fail("Viewer accepted an unauthorized grant")
                assert denied.value.response.status_code == 403
            async with (
                connect(
                    viewer_path, additional_headers=headers("first", "view/+?"), proxy=None, subprotocols=[BINARY]
                ) as view,
                connect(cdp_path, additional_headers=headers("first"), proxy=None) as browser,
            ):
                assert view.subprotocol == "binary"
                assert browser.subprotocol is None
                await view.send(b"RFB binary")
                assert await view.recv() == b"RFB binary"
                await browser.send('{"id":1}')
                assert await browser.recv() == '{"id":1}'
                viewer_request = next(request for request in received if request.path.startswith("/?token="))
                assert viewer_request.path == "/?token=view%2F%2B%3F"
                assert "Authorization" not in viewer_request.headers
                assert "X-A13n-Owner-Id" not in viewer_request.headers
                transition = asyncio.create_task(
                    control(endpoint, "attach", runtime_id=instance.nonce, expected_owner_epoch=1, owner_id="second")
                )
                try:
                    async with asyncio.timeout(3):
                        await settling.wait()
                        await asyncio.gather(view.wait_closed(), browser.wait_closed())
                    assert view.close_code == browser.close_code == 4003
                    assert (await control(endpoint, "describe"))["phase"] == "settling"
                    assert not transition.done()
                finally:
                    finish.set()
                assert (await transition)["owner_epoch"] == 2
            assert await control(
                endpoint, "attach", runtime_id=instance.nonce, expected_owner_epoch=1, owner_id="first"
            ) == {"error": "owner_conflict"}
            assert await control(endpoint, "detach", runtime_id=instance.nonce, owner_epoch=1, owner_id="first") == {
                "error": "owner_fenced"
            }
            detached = await control(endpoint, "detach", runtime_id=instance.nonce, owner_epoch=2, owner_id="second")
            assert detached["phase"] == "detached" and detached["owner_epoch"] == 3
            assert (
                await control(endpoint, "detach", runtime_id=instance.nonce, owner_epoch=2, owner_id="second")
                == detached
            )


async def test_failed_settle_does_not_publish_ready_and_same_owner_retry_can_finish(instance, monkeypatch):
    guest = AsyncMock(
        side_effect=[{"error": "input_cleanup_unconfirmed"}, {"result": {"input_cleanup_complete": True}}]
    )
    monkeypatch.setattr(instance.guest, "call", guest)
    request = {"operation": "attach", "runtime_id": instance.nonce, "owner_id": "first", "expected_owner_epoch": 0}
    assert await instance.attached_control(request, INFO) == {"error": "input_cleanup_unconfirmed"}
    assert instance.phase == "settling" and not instance.owner_matches(1, "first")
    assert (await instance.attached_control(request, INFO))["phase"] == "ready"
    assert instance.owner_matches(1, "first")
    assert [call.args[1]["owner_epoch"] for call in guest.await_args_list] == [1, 1]


async def test_attached_observer_history_is_constant_and_independent(tmp_path, monkeypatch):
    supervisor = desktop_guest.Supervisor(tmp_path, ":0", None, 6081, "websockify", attached=True)
    settle = AsyncMock()
    monkeypatch.setattr(supervisor, "settle", settle)
    monkeypatch.setattr(supervisor, "terminate", AsyncMock())

    async def grant(request):
        identity, mode, epoch = request["id"], request["mode"], request["epoch"]
        value = desktop_guest.Grant(
            identity,
            mode,
            epoch,
            identity,
            "password",
            Mock(returncode=None),
            123,
            time.monotonic() + 60,
            time.time() + 60,
        )
        supervisor.grants[identity] = value
        return value.public(supervisor.generation, credential=True)

    monkeypatch.setattr(supervisor, "grant", grant)
    monkeypatch.setattr(supervisor, "tokens", Mock())
    request = {"protocol_version": 2, "generation": supervisor.generation, "owner_epoch": 1}
    await supervisor.dispatch({**request, "operation": "settle_owner"})
    control_grant = await supervisor.dispatch({**request, "operation": "ensure_viewer", "mode": "control", "seq": 1})
    deadline = supervisor.grants[control_grant["id"]].deadline
    for seq in range(1, desktop_guest.MAX_HISTORY + 2):
        view = {**request, "mode": "view", "seq": seq}
        await supervisor.dispatch({**view, "operation": "ensure_viewer"})
        await supervisor.dispatch({**view, "operation": "revoke_viewer"})
    assert not supervisor.revocations
    assert list(supervisor.grants) == [control_grant["id"]]
    assert supervisor.grants[control_grant["id"]].deadline == deadline
    settle.assert_awaited_once()
    with pytest.raises(desktop_guest.Refused, match="grant_not_active"):
        await supervisor.dispatch({**request, "operation": "ensure_viewer", "mode": "view", "seq": 1})
    await supervisor.dispatch({**request, "operation": "settle_owner", "owner_epoch": 2})
    assert not supervisor.grants
    with pytest.raises(desktop_guest.Refused, match="owner_fenced"):
        await supervisor.dispatch({**request, "operation": "verify_viewer", "token": control_grant["token"]})


@pytest.mark.parametrize("error", [OSError(), TimeoutError(), ValueError()])
async def test_guest_transport_failure_returns_stable_control_error(instance, monkeypatch, error):
    guest = AsyncMock(side_effect=error)
    monkeypatch.setattr(instance.guest, "call", guest)
    instance.cdp_url = "ws://127.0.0.1:1"
    owner = {"runtime_id": instance.nonce, "owner_id": "first"}
    async with instance.gateway(1, INFO) as port:
        endpoint = f"ws://127.0.0.1:{port}"
        assert await control(endpoint, "attach", **owner, expected_owner_epoch=0) == {
            "error": "input_cleanup_unconfirmed",
        }
        assert instance.phase == "settling"
        assert not instance.owner_matches(1, "first")
        guest.side_effect = None
        guest.return_value = {"result": {"input_cleanup_complete": True}}
        assert (await control(endpoint, "attach", **owner, expected_owner_epoch=0))["phase"] == "ready"
        guest.side_effect = error
        assert await control(endpoint, "geometry", **owner, owner_epoch=1) == {"error": "guest_unavailable"}


@pytest.mark.parametrize("partial", [False, True])
async def test_attached_slot_reaps_expiry_and_partial_publication(tmp_path, monkeypatch, partial):
    supervisor = desktop_guest.Supervisor(tmp_path, ":0", None, 6081, "websockify", attached=True)
    monkeypatch.setattr(supervisor, "tokens", Mock())
    monkeypatch.setattr(supervisor, "settle", AsyncMock())
    terminate = AsyncMock()
    monkeypatch.setattr(supervisor, "terminate", terminate)

    async def grant(request):
        identity, epoch = request["id"], request["epoch"]
        entry = desktop_guest.Grant(
            identity,
            "view",
            epoch,
            identity,
            "password",
            Mock(returncode=1 if partial else None),
            123,
            time.monotonic() + 60,
            time.time() + 60,
        )
        supervisor.grants[identity] = entry
        if partial:
            raise OSError("publication failed")
        return entry.public(supervisor.generation, credential=True)

    monkeypatch.setattr(supervisor, "grant", grant)
    owner = {"protocol_version": 2, "generation": supervisor.generation, "owner_epoch": 1}
    await supervisor.dispatch({**owner, "operation": "settle_owner"})
    request = {**owner, "operation": "ensure_viewer", "mode": "view", "seq": 1}
    if partial:
        with pytest.raises(OSError):
            await supervisor.dispatch(request)
    else:
        await supervisor.dispatch(request)
    (identity,) = supervisor.grants
    supervisor.grants[identity].deadline = time.monotonic() - 1
    await supervisor.dispatch({"protocol_version": 2, "operation": "describe"})
    assert supervisor.viewer_slots["view"] == (1, identity)
    with pytest.raises(desktop_guest.Refused, match="grant_not_active"):
        await supervisor.dispatch(request)
    assert not supervisor.grants and supervisor.viewer_slots["view"] == (1, None)
    assert not supervisor.revocations
    terminate.assert_awaited_once()
