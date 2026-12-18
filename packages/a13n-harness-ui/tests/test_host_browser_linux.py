"""Opt-in headed Chromium/cdp-use integration against native VNC adapters."""

from __future__ import annotations

import asyncio
import json
import os
import re
import shutil
import stat
import struct
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from queue import SimpleQueue
from threading import Thread
from unittest.mock import AsyncMock

import pytest
from a13n_harness.capabilities.browser.actions import Click, Ref
from a13n_harness.capabilities.browser.geometry import BrowserSize, DisplaySize, ViewportSize
from a13n_harness_ui.browser import BrowserAccessRequest, BrowserGeometryRequest, HostBrowsers
from a13n_harness_ui.configuration.models import BrowserConfiguration
from a13n_harness_ui.errors import HarnessUiError

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.skipif(
        sys.platform != "linux",
        reason="Opt-in headed Linux VNC validation",
    ),
]


@pytest.fixture
def native_events():
    return SimpleQueue()


@pytest.fixture
async def site(native_events):
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            body = b"""<!doctype html><title>Native VNC fixture</title>
            <style>body{font:20px system-ui;padding:30px}input,button{font:inherit;padding:12px}</style>
            <form onsubmit="return false"><input aria-label="Message" name="username" autocomplete="username"><input type="password" aria-label="Password" autocomplete="current-password"><button type="button" onclick="document.cookie='login=retained;max-age=3600;path=/';document.querySelector('output').textContent='Signed in'">Sign in</button>
            <button type="button" onclick="alert('Native VNC alert')">Alert</button><output>Ready</output></form>"""
            self.send_response(200)
            self.send_header("Content-Type", "text/html")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def do_POST(self):
            native_events.put(self.rfile.read(int(self.headers["Content-Length"])).decode())
            self.send_response(204)
            self.end_headers()

        def log_message(self, format, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/"
    finally:
        await asyncio.to_thread(server.shutdown)
        server.server_close()
        await asyncio.to_thread(thread.join)


@pytest.fixture(params=["tigervnc", "x11vnc", "wayvnc"])
def browser_configuration(request, browser_executable):
    if request.param == "wayvnc" and os.geteuid() == 0:
        pytest.skip("Headless Sway requires a non-root process")
    vnc = shutil.which({"tigervnc": "Xtigervnc", "x11vnc": "x11vnc", "wayvnc": "wayvnc"}[request.param])
    if not vnc:
        pytest.skip("Selected native VNC server is not installed")
    return BrowserConfiguration(executable=browser_executable, vnc_executable=vnc)


async def rfb(browsers, thread, binding, token="", *, native_password=None):
    access = await browsers.access(thread, BrowserAccessRequest(session_id=binding, control_token=token))
    connection = await browsers.connect(thread, access.ticket)
    reader, writer = connection.reader, connection.writer
    assert (await asyncio.wait_for(reader.readexactly(12), 10)).startswith(b"RFB ")
    writer.write(b"RFB 003.008\n")
    count = (await reader.readexactly(1))[0]
    security = await reader.readexactly(count)
    if not access.password:
        assert 1 in security
        writer.write(b"\x01")
        assert await reader.readexactly(4) == b"\0\0\0\0"
    else:
        from cryptography.hazmat.decrepit.ciphers.algorithms import TripleDES
        from cryptography.hazmat.primitives.ciphers import Cipher, modes

        assert 2 in security
        writer.write(b"\x02")
        challenge = await reader.readexactly(16)
        password = bytes(int(f"{byte:08b}"[::-1], 2) for byte in (native_password or access.password).encode())
        encryptor = Cipher(TripleDES(password * 3), modes.ECB()).encryptor()
        writer.write(encryptor.update(challenge) + encryptor.finalize())
        if await reader.readexactly(4) != b"\0\0\0\0":
            await browsers.disconnect(connection)
            raise PermissionError("Native VNC credentials were revoked")
    writer.write(b"\x01")
    header = await reader.readexactly(24)
    await reader.readexactly(struct.unpack(">I", header[-4:])[0])
    # Finish native client initialization, including WayVNC's virtual input
    # devices, before sending input. noVNC requests its first frame as well.
    writer.write(b"\0\0\0\0" + struct.pack(">BBBBHHHBBB3x", 32, 24, 0, 1, 255, 255, 255, 16, 8, 0))
    writer.write(struct.pack(">BBHi", 2, 0, 1, 0))
    writer.write(struct.pack(">BBHHHH", 3, 0, 0, 0, 32, 32))
    await writer.drain()
    update = await asyncio.wait_for(reader.readexactly(4), 10)
    assert update[0] == 0
    for _ in range(int.from_bytes(update[2:], "big")):
        _, _, width, height, encoding = struct.unpack(">HHHHi", await reader.readexactly(12))
        assert encoding == 0
        await reader.readexactly(width * height * 4)
    return reader, writer, (int.from_bytes(header[:2], "big"), int.from_bytes(header[2:4], "big"))


def key(writer, keysym):
    writer.write(struct.pack(">BBHI", 4, 1, 0, keysym) + struct.pack(">BBHI", 4, 0, 0, keysym))


async def wait_value(runtime, page, expression, expected):
    async with asyncio.timeout(5):
        while await runtime.evaluate(page, expression) != expected:
            await asyncio.sleep(0.025)


async def wait_input_paint(reader, writer, point):
    """Wait for the fixture input's distinct color, not the white page behind it."""
    async with asyncio.timeout(5):
        while True:
            writer.write(struct.pack(">BBHHHH", 3, 0, round(point["x"]), round(point["y"]), 1, 1))
            await writer.drain()
            update = await reader.readexactly(4)
            assert update[0] == 0
            for _ in range(int.from_bytes(update[2:], "big")):
                _, _, width, height, encoding = struct.unpack(">HHHHi", await reader.readexactly(12))
                assert encoding == 0
                pixels = await reader.readexactly(width * height * 4)
                if pixels[:3] == b"\x5b\xad\x25":
                    return


async def test_native_viewing_control_lifecycle_and_profile(
    tmp_path, site, native_events, browser_configuration, request
):
    browsers = HostBrowsers(
        root=tmp_path / "browser",
        available=True,
        authorize=AsyncMock(),
        configuration=browser_configuration,
        no_sandbox=request.config.getoption("--browser-no-sandbox"),
    )
    try:
        state = await browsers.enable("thread-a")
        backend = browsers.backend("thread-a", state.session_id)
        await backend.navigate(site)
        runtime = browsers.runtime
        page = browsers.bindings["thread-a"].page
        assert runtime and page and browsers.desktop
        assert "Sign in" in (await backend.observe()).text
        assert "Sign in" in await backend.read("text")
        assert (await backend.screenshot()).data.startswith(b"\xff\xd8")
        if browsers.desktop.desktop.window_manager:
            async with asyncio.timeout(5):
                while (await runtime.window(page))["bounds"]["windowState"] != "maximized":
                    await asyncio.sleep(0.025)
        assert stat.S_IMODE(os.stat(browsers.desktop.control_socket).st_mode) == 0o600
        await runtime.evaluate(
            page, "const input=document.querySelector('input');input.style.background='rgb(37,173,91)';input.focus()"
        )
        reader, readonly, dimensions = await rfb(browsers, "thread-a", state.session_id)
        assert min(dimensions) > 100
        readonly.write(b"\x03\0\0\0\0\0\0\x20\0\x20")
        await readonly.drain()
        update = await asyncio.wait_for(reader.readexactly(4), 10)
        assert update[0] == 0 and int.from_bytes(update[2:], "big") > 0
        key(readonly, ord("x"))
        await readonly.drain()
        await browsers.disconnect(
            next(connection for connection in browsers.connections if connection.writer is readonly)
        )
        point = await runtime.evaluate(
            page,
            """(()=>{const r=document.querySelector('input').getBoundingClientRect();
            const report=body=>fetch('/native-event',{method:'POST',body});
            document.querySelector('input').onpointerup=event=>report('pointer:'+event.isTrusted);
            document.querySelector('input').oninput=event=>report(event.target.value);
            addEventListener('keydown',event=>{
                if(event.key==='F8'){event.preventDefault();report('opening dialog');alert('Native VNC alert');report('closed dialog');}
            });
            return {x:screenX+r.x+r.width/2,y:screenY+outerHeight-innerHeight+r.y+r.height/2}})()""",
        )
        if browsers.desktop.desktop.kind == "wayvnc":
            from a13n_harness_ui.browser_display import sway_request

            def nodes(node):
                yield node
                for child in [*node.get("nodes", []), *node.get("floating_nodes", [])]:
                    yield from nodes(child)

            identity = await browsers.native_window(page)
            tree = await sway_request(browsers.desktop.env, 4)
            bounds = next(node["rect"] for node in nodes(tree) if node["id"] == identity)
            # Wayland screen coordinates do not expose compositor placement;
            # Chromium's outer size also includes invisible CSD shadows.
            left, top, outer_height = await runtime.evaluate(page, "[screenX,screenY,outerHeight]")
            point["x"] += bounds["x"] - left
            point["y"] += bounds["y"] + bounds["height"] - top - outer_height
        control = await browsers.control("thread-a", state.session_id, human=True)
        old_password = browsers.desktop.password
        input_reader, writable, _ = await rfb(browsers, "thread-a", state.session_id, control.control_token)
        assert not runtime.pages
        info = await runtime.send("Target.getTargetInfo", {"targetId": page.target})
        assert not info["targetInfo"]["attached"]
        assert control.state.viewport_resize_available and control.state.url == site
        await wait_input_paint(input_reader, writable, point)
        writable.write(
            struct.pack(">BBHH", 5, 1, round(point["x"]), round(point["y"]))
            + struct.pack(">BBHH", 5, 0, round(point["x"]), round(point["y"]))
        )
        await writable.drain()
        assert await asyncio.to_thread(native_events.get, True, 5) == "pointer:true"
        key(writable, ord("a"))
        await writable.drain()
        assert await asyncio.to_thread(native_events.get, True, 5) == "a"
        # Drop only the isolated browser's WebSocket while VNC owns input.
        await runtime.client.ws.close()
        async with asyncio.timeout(5):
            while browsers.runtime is runtime or not browsers.runtime_ready:
                assert not browsers.runtime_failed
                await asyncio.sleep(0.025)
        runtime = browsers.runtime
        assert runtime is not None and not runtime.pages
        info = await runtime.send("Target.getTargetInfo", {"targetId": page.target})
        assert not info["targetInfo"]["attached"]
        assert browsers.bindings["thread-a"].selected_target == page.target
        assert browsers.control_token == control.control_token
        with pytest.raises(HarnessUiError, match="user controls"):
            await backend.observe()
        # Transfer an active controller without releasing the automation pause.
        old_controller = browsers.controller
        assert old_controller is not None
        renewed = await browsers.control("thread-a", state.session_id, human=True)
        assert writable.is_closing()
        assert not browsers.released.is_set()
        await browsers.disconnect(old_controller)
        assert browsers.control_token == renewed.control_token
        assert renewed.control_token != control.control_token
        with pytest.raises(HarnessUiError, match="revoked"):
            await browsers.access(
                "thread-a", BrowserAccessRequest(session_id=state.session_id, control_token=control.control_token)
            )
        _, writable, _ = await rfb(browsers, "thread-a", state.session_id, renewed.control_token)
        key(writable, ord("b"))
        await writable.drain()
        assert await asyncio.to_thread(native_events.get, True, 5) == "ab"
        key(writable, 0xFFC5)  # F8 opens a fixture dialog without CDP.
        await writable.drain()
        assert await asyncio.to_thread(native_events.get, True, 5) == "opening dialog"
        with pytest.raises(HarnessUiError, match="user controls"):
            await backend.observe()
        await browsers.control("thread-a", state.session_id, human=False)
        assert writable.is_closing()
        assert browsers.released.is_set() and not browsers.runtime_failed
        assert browsers.bindings["thread-a"].selected_target == page.target
        # The renderer's dialog predates the CDP session. Take control again to
        # dismiss it natively, then verify a fresh session instead of restarting.
        resumed = await browsers.control("thread-a", state.session_id, human=True)
        _, writable, _ = await rfb(browsers, "thread-a", state.session_id, resumed.control_token)
        key(writable, 0xFF1B)  # Escape closes the native dialog.
        await writable.drain()
        assert await asyncio.to_thread(native_events.get, True, 5) == "closed dialog"
        await browsers.control("thread-a", state.session_id, human=False)
        reattached = browsers.bindings["thread-a"].page
        assert reattached and reattached.target == page.target and reattached.session != page.session
        page = reattached
        assert await runtime.evaluate(page, "document.querySelector('input').value") == "ab"
        if old_password:
            with pytest.raises(PermissionError):
                await rfb(browsers, "thread-a", state.session_id, native_password=old_password)
        await backend.observe()
        await runtime.evaluate(page, "document.cookie='login=retained; Max-Age=3600; Path=/'")
        other = await browsers.enable("thread-b")
        await browsers.backend("thread-b", other.session_id).navigate(site)
        second = browsers.bindings["thread-b"].page
        assert (await runtime.window(page))["windowId"] != (await runtime.window(second))["windowId"]
        assert await runtime.evaluate(second, "document.cookie") == "login=retained"
        async with backend.operation():
            async with asyncio.timeout(1):
                async with browsers.backend("thread-b", other.session_id).operation():
                    pass
        reset = await browsers.reset("thread-a", state.session_id)
        assert reset.session_id != state.session_id
        assert browsers.bindings["thread-b"].page is second
        assert await runtime.evaluate(second, "document.title") == "Native VNC fixture"
        control = await browsers.control("thread-a", reset.session_id, human=True)
        requested = BrowserGeometryRequest(
            session_id=reset.session_id,
            control_token=control.control_token,
            control_episode=control.state.control_episode,
            runtime_generation=reset.runtime_generation,
            mode="viewport",
            size=ViewportSize(width=768, height=1024),
        )
        sized = await browsers.change_geometry("thread-a", requested)
        if reset.resize_available:
            assert sized.result.actual == BrowserSize(width=768, height=1024)
            assert sized.state.page_viewport == sized.result.actual
        else:
            assert sized.result.status in {"cannot_fit", "clamped"}
            assert sized.state.display_size == reset.display_size
        await browsers.control("thread-a", reset.session_id, human=False)
        stopped = await browsers.stop("thread-a", reset.session_id)
        assert stopped.status == "stopped" and browsers.runtime is runtime
        fresh_second = browsers.bindings["thread-b"].page
        assert fresh_second and fresh_second.target == second.target and fresh_second.session != second.session
        assert await runtime.evaluate(fresh_second, "document.title") == "Native VNC fixture"
        await browsers.close()
        fresh = await browsers.enable("after-restart")
        await browsers.backend("after-restart", fresh.session_id).navigate(site)
        assert (
            await browsers.runtime.evaluate(browsers.bindings["after-restart"].page, "document.cookie")
            == "login=retained"
        )
        # Core actionability brings an offscreen target into view and focuses it.
        backend = browsers.backend("after-restart", fresh.session_id)
        runtime = browsers.runtime
        page = browsers.bindings["after-restart"].page
        await runtime.evaluate(page, "document.querySelector('input').style.marginTop='1500px'")
        observation = await backend.observe()
        target = next(element.target for element in observation.elements if element.description == "Message")
        result = await backend.interact(
            Click(kind="click", target=Ref(kind="ref", ref=target)), revision=observation.revision
        )
        assert json.loads(result)["dispatch"] == "dispatched"
        await wait_value(runtime, page, "scrollY>0 && document.activeElement.name==='username'", True)
    finally:
        await browsers.close()


async def test_initial_desktop_applies_to_new_and_recreated_windows(tmp_path, browser_configuration, request):
    dimensions = DisplaySize(width=1200, height=900)
    host = HostBrowsers(
        root=tmp_path / "browser",
        available=True,
        authorize=AsyncMock(),
        configuration=browser_configuration.model_copy(update={"default_display_size": dimensions}),
        no_sandbox=request.config.getoption("--browser-no-sandbox"),
    )
    try:
        state = await host.enable("a")
        changed = host.geometry_changed
        state = await host.start("a", state.session_id)
        assert changed.is_set() and state.display_size == BrowserSize(width=dimensions.width, height=dimensions.height)
        assert state.page_viewport is not None
        assert state.page_viewport.width <= dimensions.width and state.page_viewport.height <= dimensions.height
        backend = host.backend("a", state.session_id)
        changed = host.geometry_changed
        await host.close_pages("a", state.session_id)
        assert changed.is_set() and not host.state("a").viewport_resize_available
        changed = host.geometry_changed
        await backend.tabs("new")
        state = host.state("a")
        assert (
            changed.is_set()
            and state.display_size == BrowserSize(width=dimensions.width, height=dimensions.height)
            and state.page_viewport is not None
        )
    finally:
        await host.close()


async def test_native_resize_measures_clamps_and_shrinks_shared_desktop(tmp_path, browser_configuration, request):
    host = HostBrowsers(
        root=tmp_path / "browser",
        available=True,
        authorize=AsyncMock(),
        configuration=browser_configuration,
        no_sandbox=request.config.getoption("--browser-no-sandbox"),
    )
    try:
        binding = await host.enable("a")
        state = await host.start("a", binding.session_id)
        other = await host.enable("b")
        await host.start("b", other.session_id)
        page = host.bindings["b"].page
        assert page is not None
        takeover = await host.control("a", state.session_id, human=True)
        requested = BrowserGeometryRequest(
            session_id=state.session_id,
            control_token=takeover.control_token,
            control_episode=takeover.state.control_episode,
            runtime_generation=state.runtime_generation,
            mode="desktop",
            size=ViewportSize(width=800, height=600),
        )
        resized = await host.change_geometry("a", requested)
        if not state.resize_available:
            assert resized.result.status == "unsupported"
            assert resized.result.actual == state.display_size
            return
        assert resized.result.status == "ok"
        assert resized.result.actual == BrowserSize(width=800, height=600)
        assert not host.runtime.pages and resized.state.page_viewport is None
        assert page.requires_observation
        assert host.state("b").display_size == resized.result.actual
        fitted = await host.change_geometry(
            "a",
            requested.model_copy(
                update={
                    "mode": "viewport",
                    "size": ViewportSize(width=390, height=650),
                }
            ),
        )
        assert fitted.result.status == "clamped"
        assert fitted.result.actual is not None and fitted.result.actual.width > 390
        assert fitted.result.actual.height == 650
        assert fitted.result.display is not None and fitted.result.display.width < 800
        assert not host.runtime.pages
        await host.control("a", state.session_id, human=False)
        grown = await host.agent_resize("a", state.session_id, ViewportSize(width=980, height=710))
        assert grown.status == "ok" and grown.actual == BrowserSize(width=980, height=710)
        smaller = await host.agent_resize("a", state.session_id, ViewportSize(width=700, height=500))
        assert smaller.status == "ok" and smaller.display == grown.display
    finally:
        await host.close()


async def test_repeated_geometry_with_another_maximized_thread(tmp_path, browser_configuration, request):
    host = HostBrowsers(
        root=tmp_path / "browser",
        available=True,
        authorize=AsyncMock(),
        configuration=browser_configuration,
        no_sandbox=request.config.getoption("--browser-no-sandbox"),
    )
    try:
        state = await host.enable("a")
        state = await host.start("a", state.session_id)
        assert host.desktop
        if not state.resize_available or not host.desktop.desktop.window_manager:
            pytest.skip("Repeated native geometry requires RandR and a window manager")
        second = await host.enable("b")
        await host.start("b", second.session_id)
        runtime = host.runtime
        page = host.bindings["a"].page
        other = host.bindings["b"].page
        assert runtime and page and other, (
            host.state("a").error,
            [(name, process.returncode) for process, name in host.desktop.processes],
        )
        async with asyncio.timeout(5):
            while (await runtime.window(other))["bounds"]["windowState"] != "maximized":
                await asyncio.sleep(0.025)
        control = await host.control("a", state.session_id, human=True)
        screens = {}
        geometries = {
            "desktop": ("desktop", (1280, 800)),
            "tablet": ("viewport", (768, 1024)),
            "phone": ("viewport", (390, 844)),
            "laptop": ("viewport", (1366, 768)),
        }
        for cycle in range(6):
            for preset in ("desktop", "desktop", "tablet", "desktop", "phone", "laptop"):
                mode, (width, height) = geometries[preset]
                resized = await host.change_geometry(
                    "a",
                    BrowserGeometryRequest(
                        session_id=state.session_id,
                        control_token=control.control_token,
                        control_episode=control.state.control_episode,
                        runtime_generation=state.runtime_generation,
                        mode=mode,
                        size=ViewportSize(width=width, height=height),
                    ),
                )
                # Read the X server's geometry, not renderer-cached screen.width.
                match = re.search(r"current (\d+) x (\d+)", await host.desktop.randr("--current"))
                assert match
                dimensions = tuple(map(int, match.groups()))
                if cycle == 0:
                    screens[preset] = dimensions
                else:
                    assert dimensions == screens[preset], (cycle, preset, screens, dimensions)
                if preset == "tablet":
                    assert resized.result.actual == BrowserSize(width=768, height=1024)
                assert not runtime.pages and host.bindings["b"].selected_target == other.target
    finally:
        await host.close()


async def test_saved_password_autofill_after_restart_without_model_secret_values(
    tmp_path, site, browser_configuration, request
):
    from a13n_harness.capabilities import BrowserUseCapability

    host = HostBrowsers(
        root=tmp_path / "browser",
        available=True,
        authorize=AsyncMock(),
        configuration=browser_configuration,
        no_sandbox=request.config.getoption("--browser-no-sandbox"),
    )
    try:
        state = await host.enable("seed")
        await host.backend("seed", state.session_id).navigate(site)
        runtime = host.runtime
        page = host.bindings["seed"].page
        assert runtime and page
        # Prepare only fictional credentials in the disposable profile using the
        # trusted browser runtime, without giving model tools any secret values.
        await runtime.navigate(page, "chrome://password-manager/passwords")

        async def named(words):
            last = ""
            try:
                async with asyncio.timeout(8):
                    while True:
                        observation = await runtime.observe(page)
                        last = observation.text
                        match = next(
                            (
                                item
                                for item in observation.elements
                                if any(word in item.description.lower() for word in words)
                            ),
                            None,
                        )
                        if match:
                            return match.target, observation.revision
                        await asyncio.sleep(0.05)
            except TimeoutError:
                pytest.fail("Password-manager control missing: " + last)

        target, revision = await named(("add", "添加"))
        await runtime.element(page, target, revision)
        for words, text in (
            (("website", "site", "网站"), site),
            (("username", "用户名"), "fictional-user"),
            (("password", "密码"), "fictional-password"),
        ):
            target, revision = await named(words)
            # Password field lookup excludes headings/buttons using its actual DOM type.
            if words[0] == "password":
                observation = await runtime.observe(page)
                for element in observation.elements:
                    node = page.elements[element.target]
                    resolved = await runtime.send("DOM.resolveNode", {"backendNodeId": node.backend}, page)
                    identity = resolved["object"]["objectId"]
                    try:
                        answer = await runtime.send(
                            "Runtime.callFunctionOn",
                            {
                                "objectId": identity,
                                "returnByValue": True,
                                "functionDeclaration": "function(){return this.type==='password'}",
                            },
                            page,
                        )
                        if answer.get("result", {}).get("value"):
                            target, revision = element.target, observation.revision
                            break
                    finally:
                        await runtime.send("Runtime.releaseObject", {"objectId": identity}, page)
            await runtime.element(page, target, revision)
            await runtime.send("Input.insertText", {"text": text}, page)
        target, revision = await named(("save", "保存"))
        await runtime.element(page, target, revision)
        await host.close()
        import sqlite3

        with sqlite3.connect(host.root / "Default" / "Login Data") as saved:
            rows = saved.execute("select origin_url, username_value, length(password_value) from logins").fetchall()
        assert any(row[1] == "fictional-user" and row[2] > 0 for row in rows), rows
        for thread in ("thread-a", "thread-b"):
            current = await host.enable(thread)
            backend = host.backend(thread, current.session_id)
            tools = BrowserUseCapability(backend).get_toolset().tools

            async def call(name, _tools=tools, **kwargs):
                schema = _tools[name].function_schema
                return await schema.call(schema.validator.validate_python(kwargs), None)

            await call("browser_navigate", url=site)
            snapshot = await call("browser_observe")
            assert "fictional-password" not in snapshot
            ref = re.search(r'\[(e\d+)\] textbox: "Message"', snapshot).group(1)
            await call("browser_act", action={"kind": "click", "target": {"kind": "ref", "ref": ref}})
            active = host.bindings[thread].page
            # This synthetic form prevents submission; retry native suggestion keys
            # until the asynchronous password-store query has produced its result.
            async with asyncio.timeout(5):
                while True:
                    await call("browser_act", action={"kind": "press", "key": "ArrowDown"})
                    await call("browser_act", action={"kind": "press", "key": "Enter"})
                    matched = await host.runtime.evaluate(
                        active,
                        "document.querySelector('[name=username]').value==='fictional-user'&&document.querySelector('[type=password]').value==='fictional-password'",
                    )
                    if matched:
                        break
                    await asyncio.sleep(0.05)
            assert "fictional-password" not in await call("browser_observe")
        await host.runtime.evaluate(active, "document.cookie='login=retained;max-age=3600;path=/'")
        process = host.process
        await host.close()
        # Exit immediately after autofill, with no navigation to dismiss native
        # password UI. A successful Browser.close response alone does not prove
        # that Chromium exited normally or persisted the profile.
        assert process and process.returncode == 0
        current = await host.enable("after-autofill-restart")
        await host.backend("after-autofill-restart", current.session_id).navigate(site)
        assert (
            await host.runtime.evaluate(host.bindings["after-autofill-restart"].page, "document.cookie")
            == "login=retained"
        )
    finally:
        await host.close()
