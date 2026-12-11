"""Opt-in attached runtime integration with real Chromium, X11, RFB and RandR."""

from __future__ import annotations

import asyncio
import json
import shutil
import socket
import sys
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from a13n_harness.capabilities.browser.geometry import ViewportSize
from a13n_harness_ui.browser import BrowserAccessRequest, BrowserGeometryRequest, HostBrowsers
from a13n_harness_ui.browser_drivers import A13nRuntimeDriver, OwnerFenced
from a13n_harness_ui.configuration.models import A13nRuntimeBrowserBackend, BrowserConfiguration
from a13n_harness_ui.errors import HarnessUiError

pytestmark = [pytest.mark.anyio, pytest.mark.skipif(sys.platform != "linux", reason="Linux attached runtime")]


async def test_attached_runtime_view_and_control_are_revocable_and_independent(tmp_path, monkeypatch, request):
    chrome = request.config.getoption("--browser-executable")
    if not chrome:
        pytest.skip("Native browser tests require --browser-executable=PATH")
    if not (shutil.which("Xtigervnc") or shutil.which("Xvnc")) or any(
        not shutil.which(name) for name in ("xauth", "openbox", "x11vnc", "websockify", "xrandr")
    ):
        pytest.skip("Attached runtime test requires TigerVNC and its X11/VNC tools")
    packages = Path(__file__).resolve().parents[2]
    providers = packages / "a13n-service/a13n_service/providers"
    runtime_script = providers / "browser/runtime.py"
    if not runtime_script.is_file():
        pytest.skip("Attached runtime test requires the workspace Service sources")
    secret = "disposable-attached-browser-fixture-token"
    monkeypatch.setenv("ATTACHED_BROWSER_FIXTURE_KEY", secret)
    key = tmp_path / "credential"
    key.write_text(secret)
    key.chmod(0o600)
    with socket.socket() as viewer_socket, socket.socket() as gateway_socket:
        viewer_socket.bind(("127.0.0.1", 0))
        gateway_socket.bind(("127.0.0.1", 0))
        viewer = viewer_socket.getsockname()[1]
        gateway = gateway_socket.getsockname()[1]
    root = tmp_path / "runtime"
    arguments = [
        sys.executable,
        str(runtime_script),
        "--root",
        str(root),
        "--guest",
        str(providers / "environment/desktop_guest.py"),
        "--randr-path",
        str(packages / "a13n-harness/a13n_harness/capabilities/browser/randr.py"),
        "--chromium",
        chrome,
        "--viewer-port",
        str(viewer),
        "--cdp-port",
        str(gateway),
        "--access-mode",
        "attached",
        "--credential-file",
        str(key),
    ]
    if request.config.getoption("--browser-no-sandbox"):
        arguments.append("--no-sandbox")
    process = await asyncio.create_subprocess_exec(*arguments)
    host = successor = successor_attachment = None
    try:
        state_file = root / "runtime.json"
        async with asyncio.timeout(25):
            while not state_file.is_file() or not (launch := json.loads(state_file.read_text())).get("ready"):
                assert process.returncode is None, f"Attached runtime exited with {process.returncode}"
                await asyncio.sleep(0.05)
        config = BrowserConfiguration(
            backend={
                "kind": "a13n_runtime",
                "base_url": f"http://127.0.0.1:{launch['cdp_port']}",
                "authentication": {"kind": "api_key", "env": "ATTACHED_BROWSER_FIXTURE_KEY"},
            }
        )
        assert isinstance(config.backend, A13nRuntimeBrowserBackend)
        host = HostBrowsers(root=tmp_path / "host", available=True, authorize=AsyncMock(), configuration=config)
        driver = host.driver
        assert isinstance(driver, A13nRuntimeDriver)
        assert (await host.inspect(config)).ready
        assert (await driver.describe()).phase == "detached"
        state = await host.open("thread-a")
        assert state.page_count == 1 and state.session_id and host.runtime
        live = {page["targetId"] for page in (await host.runtime.send("Target.getTargets"))["targetInfos"]}
        assert len(live) >= 2  # The externally started page remains unowned.

        scope = host.backend("thread-a", state.session_id)
        (first_tab,) = await scope.tabs("list")
        assert (await scope.resize_viewport(ViewportSize(width=900, height=980))).status == "ok"
        assert host.display_size() is not None and host.display_size().height > 980
        await scope.tabs("new")

        view = await host.access("thread-a", BrowserAccessRequest(session_id=state.session_id))
        assert not view.control and view.password is None and not driver.grants
        observer = await host.connect("thread-a", view.ticket)
        assert (await asyncio.wait_for(observer.read(40), 3)).startswith(b"RFB ")
        observer_grant = driver.grants["view"]
        control = await host.control("thread-a", state.session_id, human=True)
        access = await host.access(
            "thread-a",
            BrowserAccessRequest(
                session_id=state.session_id,
                control_token=control.control_token,
            ),
        )
        controller = await host.connect("thread-a", access.ticket)
        assert access.control and (await asyncio.wait_for(controller.read(40), 3)).startswith(b"RFB ")
        assert not observer.is_closing() and driver.grants["view"] == observer_grant

        resized = await host.change_geometry(
            "thread-a",
            BrowserGeometryRequest(
                session_id=state.session_id,
                control_token=control.control_token,
                control_episode=control.state.control_episode,
                runtime_generation=state.runtime_generation,
                mode="desktop",
                size=ViewportSize(width=1024, height=768),
            ),
        )
        assert resized.result.status == "ok" and resized.state.display_size and resized.state.display_size.width == 1024
        fitted = await host.change_geometry(
            "thread-a",
            BrowserGeometryRequest(
                session_id=state.session_id,
                control_token=control.control_token,
                control_episode=control.state.control_episode,
                runtime_generation=state.runtime_generation,
                mode="viewport",
                size=ViewportSize(width=768, height=1024),
            ),
        )
        assert fitted.result.status == "ok" and fitted.result.actual.height == 1024
        assert fitted.state.display_size is not None
        controlled = host.bindings["thread-a"].page
        bounds = (await host.runtime.window(controlled))["bounds"]
        assert bounds["width"] <= fitted.state.display_size.width <= bounds["width"] + 2
        assert bounds["height"] <= fitted.state.display_size.height <= bounds["height"] + 2
        await host.runtime.activate(host.runtime.pages[first_tab.target])
        resumed = await host.control("thread-a", state.session_id, human=False, episode=control.state.control_episode)
        assert resumed.state.control == "agent" and "control" not in driver.grants
        assert controller.is_closing() and not observer.is_closing() and driver.grants["view"] == observer_grant
        assert host.bindings["thread-a"].page.target == first_tab.target
        assert (await scope.observe()).revision
        live = {page["targetId"] for page in (await host.runtime.send("Target.getTargets"))["targetInfos"]}

        process.terminate()
        await asyncio.wait_for(process.wait(), 12)
        process = await asyncio.create_subprocess_exec(*arguments)
        async with asyncio.timeout(15):
            while not host.runtime_ready or host.runtime_generation == state.runtime_generation:
                await asyncio.sleep(0.05)
        replacement = host.state("thread-a")
        assert not driver.fenced and observer.is_closing()
        assert replacement.session_id != state.session_id and replacement.page_count == 0
        with pytest.raises(HarnessUiError, match="session changed"):
            await host.backend("thread-a", state.session_id).tabs("list")
        state = await host.open("thread-a")
        assert state.page_count == 1 and host.runtime
        live = {page["targetId"] for page in (await host.runtime.send("Target.getTargets"))["targetInfos"]}
        assert len(live) >= 2
        view = await host.access("thread-a", BrowserAccessRequest(session_id=state.session_id))
        observer = await host.connect("thread-a", view.ticket)
        assert (await asyncio.wait_for(observer.read(40), 3)).startswith(b"RFB ")

        successor = A13nRuntimeDriver(config.backend, None)
        successor_attachment = await successor.attach()
        async with asyncio.timeout(6):
            while not host.runtime_failed:
                await asyncio.sleep(0.05)
        assert driver.fenced and observer.is_closing()
        with pytest.raises(OwnerFenced):
            await driver.attach()
        await host.close()
        remaining = {
            page["targetId"] for page in (await successor_attachment.chromium.send("Target.getTargets"))["targetInfos"]
        }
        assert live <= remaining
        await successor.detach()
        assert (await successor.describe()).phase == "detached" and process.returncode is None
    finally:
        if host is not None:
            await host.close()
        if successor_attachment is not None:
            await successor_attachment.chromium.close()
        if successor is not None:
            await successor.detach()
        if process.returncode is None:
            process.terminate()
            await asyncio.wait_for(process.wait(), 12)
