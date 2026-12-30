"""Opt-in CDP integration without Harness UI, models or a display server."""

from __future__ import annotations

import asyncio
import json
import re
import subprocess
import time
from contextlib import asynccontextmanager, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
from urllib.parse import parse_qs, urlsplit

import pytest
from a13n_harness import RunConfiguration
from a13n_harness.capabilities import BrowserUseCapability
from a13n_harness.capabilities.browser import BrowserError
from a13n_harness.capabilities.browser.actions import Fill, Press, Ref
from a13n_harness.capabilities.browser.cdp import Chromium
from a13n_harness.capabilities.browser.geometry import BrowserSize, ViewportSize
from a13n_harness.capabilities.browser.scope import CdpBrowserBackend
from a13n_harness.providers.endpoint_policy import EndpointPolicy

LOCAL = EndpointPolicy(configuration=RunConfiguration(private_network_access="allow_local"))
pytestmark = pytest.mark.anyio
HTML = b"""<!doctype html><title>Harness CDP fixture</title><input aria-label="Message"><button onclick="document.querySelector('output').textContent='clicked'">Submit</button><output></output>"""


@contextmanager
def _launch_browser(request):
    browser_executable = request.config.getoption("--browser-executable")
    if not browser_executable:
        pytest.skip("Native browser tests require --browser-executable=PATH")
    with TemporaryDirectory(prefix="harness-cdp-") as directory:
        arguments = [
            browser_executable,
            f"--user-data-dir={directory}",
            "--remote-debugging-address=127.0.0.1",
            "--remote-debugging-port=0",
            "--headless=new",
            "--mute-audio",
            # Disposable test profiles must not depend on a desktop keyring.
            "--password-store=basic",
            "--no-first-run",
            "--no-default-browser-check",
            "about:blank",
        ]
        if request.config.getoption("--browser-no-sandbox"):
            arguments.extend(["--no-sandbox", "--disable-dev-shm-usage"])
        process = subprocess.Popen(arguments, stdout=subprocess.DEVNULL)
        url = None
        try:
            endpoint = Path(directory) / "DevToolsActivePort"
            deadline = time.monotonic() + 20
            while time.monotonic() < deadline:
                if process.poll() is not None:
                    pytest.fail(f"Chromium exited before CDP startup (exit code {process.returncode})")
                if endpoint.exists():
                    parts = endpoint.read_text().splitlines()
                    if len(parts) == 2:
                        url = f"http://127.0.0.1:{parts[0]}"
                        break
                time.sleep(0.025)
            if url is None:
                pytest.fail("Chromium never published its CDP endpoint")
            yield url, process
        finally:
            if process.poll() is None and url is not None:

                async def close_browser():
                    connection = await Chromium.connect(url, endpoint_policy=LOCAL)
                    try:
                        await connection.close_browser()
                    finally:
                        await connection.close()

                try:
                    asyncio.run(close_browser())
                    process.wait(timeout=8)
                except (OSError, TimeoutError, subprocess.TimeoutExpired, BrowserError):
                    pass
            if process.poll() is None:
                process.terminate()
                try:
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    process.kill()
                    process.wait()


@pytest.fixture(scope="session")
def shared_browser(request):
    with _launch_browser(request) as browser:
        yield browser


@pytest.fixture
def native_browser(request):
    """Dedicated process for browser-global behavior or launch flags."""
    with _launch_browser(request) as browser:
        yield browser


@pytest.fixture
def isolated_backend(shared_browser):
    """Browser process is reusable; context, storage, targets and CDP client are case-local."""
    endpoint, _ = shared_browser

    @asynccontextmanager
    async def open_backend():
        browser = await Chromium.connect(endpoint, endpoint_policy=LOCAL)
        try:
            context_id = (await browser.send("Target.createBrowserContext", {"disposeOnDetach": True}))[
                "browserContextId"
            ]
            target = await browser.send("Target.createTarget", {"url": "about:blank", "browserContextId": context_id})
            backend = CdpBrowserBackend(browser, await browser.attach(target["targetId"]))
            try:
                yield backend
            finally:
                await backend.close()
        finally:
            await browser.close()

    return open_backend


async def test_url_only_disconnect_closes_only_owned_targets(shared_browser):
    endpoint, process = shared_browser
    existing = await Chromium.connect(endpoint, endpoint_policy=LOCAL)
    other = await existing.create()
    try:
        async with CdpBrowserBackend.connect(endpoint, endpoint_policy=LOCAL) as backend:
            target = backend.page.target
            assert target != other.target
            assert {tab.target for tab in await backend.tabs("list")} == {target}
            tabs = await backend.tabs("new")
            owned = {tab.target for tab in tabs}
            assert len(owned) == 2 and target in owned and other.target not in owned
        identities = {info["targetId"] for info in (await existing.send("Target.getTargets"))["targetInfos"]}
        assert owned.isdisjoint(identities) and other.target in identities
        assert process.returncode is None
        assert await existing.evaluate(other, "document.title") == ""
    finally:
        await existing.close_target(other.target)
        await existing.close()


async def test_fill_replaces_and_clears_contenteditable(isolated_backend):
    async with isolated_backend() as backend:
        await backend.navigate(
            'data:text/html,<div contenteditable="true" role="textbox" aria-label="Editor">old</div>'
        )
        for text in ("replacement", ""):
            observation = await backend.observe()
            element = next(item for item in observation.elements if item.description == "Editor")
            await backend.interact(
                Fill(kind="fill", target=Ref(kind="ref", ref=element.target), text=text), revision=observation.revision
            )
            assert (
                await backend.browser.evaluate(backend.page, "document.querySelector('[contenteditable]').textContent")
                == text
            )


async def test_empty_scope_reopens_in_its_own_window_and_resizes_content(native_browser):
    endpoint, _ = native_browser
    runtime = await Chromium.connect(endpoint, endpoint_policy=LOCAL)
    try:
        left, right = CdpBrowserBackend(runtime), CdpBrowserBackend(runtime)
        await left.tabs("new")
        await right.tabs("new")
        right_window = (await runtime.window(right.page))["windowId"]
        original = left.page
        window = (await runtime.window(original))["windowId"]
        await runtime.activate(original)
        await left.tabs("new")
        sibling = left.page
        assert (await runtime.window(sibling))["windowId"] == window
        await left.tabs("select", target=original.target)
        assert left.page is original
        await left.tabs("close", target=original.target)
        await left.tabs("close", target=sibling.target)
        assert await left.tabs("list") == ()
        await left.tabs("new")
        assert (await runtime.window(left.page))["windowId"] != right_window
        for width, height in ((768, 1024), (1280, 720)):
            await runtime.resize_window(left.page, width, height)
            assert await runtime.evaluate(left.page, "[innerWidth, innerHeight]") == [width, height]
        assert len(await right.tabs("list")) == 1
    finally:
        await runtime.close()


async def test_target_only_resizes_its_native_window_but_not_a_shared_window(native_browser):
    endpoint, _ = native_browser
    runtime = await Chromium.connect(endpoint, endpoint_policy=LOCAL)
    try:
        foreign = await runtime.create(new_window=False)
        scope = CdpBrowserBackend(runtime, new_window=True, tab_placement="target_only")
        await scope.tabs("new")
        assert {tab.target for tab in await scope.tabs("list")} == {scope.page.target}
        assert (await runtime.window(foreign))["windowId"] != (await runtime.window(scope.page))["windowId"]
        before = await runtime.viewport(foreign)
        owned_size = ViewportSize(width=806, height=642)
        actual = BrowserSize(width=owned_size.width, height=owned_size.height)
        assert (await scope.resize_selected_viewport(owned_size)).actual == actual
        assert await runtime.viewport(foreign) == before

        # A human opens a tab in the foreground window without an opener.
        await runtime.activate(scope.page)
        sibling = await runtime.create(new_window=False)
        assert (await runtime.window(sibling))["windowId"] == (await runtime.window(scope.page))["windowId"]
        refused = await scope.resize_selected_viewport(ViewportSize(width=700, height=510))
        assert refused.status == "unsupported"
        assert await runtime.viewport(scope.page) == actual
        await scope.close()
        live = {target["targetId"] for target in (await runtime.send("Target.getTargets"))["targetInfos"]}
        assert {foreign.target, sibling.target} <= live
    finally:
        await runtime.close()


async def test_input_stays_on_target_when_another_page_is_activated(native_browser, monkeypatch):
    endpoint, _ = native_browser
    runtime = await Chromium.connect(endpoint, endpoint_policy=LOCAL)
    try:
        left, right = CdpBrowserBackend(runtime), CdpBrowserBackend(runtime)
        for scope in (left, right):
            await scope.tabs("new", url='data:text/html,<input aria-label="Editor">')
        original_send = runtime.send
        activations = 0

        async def send(method, params=None, page=None):
            nonlocal activations
            if method.startswith("Input."):
                # Interleave real presentation focus changes at dispatch boundaries.
                await original_send("Page.bringToFront", page=right.page)
                activations += 1
            return await original_send(method, params, page)

        monkeypatch.setattr(runtime, "send", send)
        observation = await left.observe()
        element = next(item for item in observation.elements if item.description == "Editor")
        result = await left.interact(
            Fill(kind="fill", target=Ref(kind="ref", ref=element.target), text="Target text"),
            revision=observation.revision,
        )
        assert json.loads(result)["verification"] == "passed"
        await left.observe()
        result = await left.interact(Press(kind="press", key="!"))
        assert json.loads(result)["dispatch"] == "dispatched"
        assert activations > 1
        assert await runtime.evaluate(left.page, "document.querySelector('input').value") == "Target text!"
        assert await runtime.evaluate(right.page, "document.querySelector('input').value") == ""
    finally:
        await runtime.close()


async def test_scopes_survive_runs_reconcile_popups_and_reattach(native_browser):
    from a13n_harness import AgentSpec, HarnessBuilder, RunBindings
    from pydantic_ai.models.function import DeltaToolCall, FunctionModel

    endpoint, process = native_browser
    runtime = await Chromium.connect(endpoint, endpoint_policy=LOCAL)
    replacement = None
    try:
        left, right = CdpBrowserBackend(runtime), CdpBrowserBackend(runtime)
        await asyncio.gather(left.tabs("new"), right.tabs("new"))
        left_target, right_target = left.page.target, right.page.target
        await asyncio.gather(
            runtime.navigate(left.page, "data:text/html,<title>Left</title><button>Left action</button>"),
            runtime.navigate(right.page, "data:text/html,<title>Right</title><button>Right action</button>"),
        )
        assert {tab.target for tab in await left.tabs("list")} == {left_target}
        with pytest.raises(BrowserError, match="not owned"):
            await left.tabs("select", target=right_target)

        calls = 0

        async def model(messages, info):
            nonlocal calls
            calls += 1
            if calls % 2:
                yield {0: DeltaToolCall(name="browser_observe", json_args="{}", tool_call_id=str(calls))}
            else:
                assert "Left action" in str(messages)
                yield "observed"

        executable = HarnessBuilder().build(
            AgentSpec(),
            model=FunctionModel(stream_function=model),
            capabilities=(BrowserUseCapability(),),
            output_type=str,
        )
        first = await executable.run("observe", bindings=RunBindings.embedded(browser_backend=left))
        assert first.output_or_raise() == "observed"
        second = await executable.run(
            "observe again", previous_state=first.state, bindings=RunBindings.embedded(browser_backend=left)
        )
        assert second.output_or_raise() == "observed"
        assert left.page.target == left_target

        created, destroyed = asyncio.Queue(), asyncio.Queue()

        def on_created(event, session):
            runtime._created(event, session)
            if event["targetInfo"].get("openerId") == left_target:
                created.put_nowait(event["targetInfo"]["targetId"])

        def on_destroyed(event, session):
            runtime._destroyed(event, session)
            destroyed.put_nowait(event["targetId"])

        runtime.client.register.Target.targetCreated(on_created)
        runtime.client.register.Target.targetDestroyed(on_destroyed)
        await runtime.send(
            "Runtime.evaluate", {"expression": "window.open('about:blank') !== null", "userGesture": True}, left.page
        )
        popup = await asyncio.wait_for(created.get(), 5)
        assert popup in left.targets and popup not in right.targets
        await runtime.send("Target.closeTarget", {"targetId": popup})
        assert await asyncio.wait_for(destroyed.get(), 5) == popup
        assert popup not in left.targets
        await runtime.close()
        assert process.returncode is None
        replacement = await Chromium.connect(endpoint, endpoint_policy=LOCAL)
        restored = CdpBrowserBackend(replacement)
        await restored.attach(left_target)
        assert "Observe" in await restored.interact(Press(kind="press", key="Enter"))
        assert "Left action" in (await restored.observe()).text
        await restored.close()
        ids = {item["targetId"] for item in (await replacement.send("Target.getTargets"))["targetInfos"]}
        assert left_target not in ids and right_target in ids
        await replacement.send("Target.closeTarget", {"targetId": right_target})
    finally:
        if not runtime.disconnected:
            await runtime.close()
        if replacement is not None:
            await replacement.close()


async def test_global_and_owned_bindings_share_pages_but_not_cleanup(native_browser):

    endpoint, process = native_browser
    runtime = await Chromium.connect(endpoint, endpoint_policy=LOCAL)
    try:
        existing = {
            item["targetId"]
            for item in (await runtime.send("Target.getTargets"))["targetInfos"]
            if item["type"] == "page"
        }
        owned = CdpBrowserBackend(runtime)
        await owned.tabs("new", url='data:text/html,<input aria-label="Editor">')
        target = owned.page.target
        global_scope = CdpBrowserBackend(runtime, tab_access="global")
        global_tools = BrowserUseCapability(global_scope).get_toolset().tools
        listing = await global_tools["browser_tabs"].function(action="list")
        assert listing.count("[t") == len(existing) + 1
        assert not global_scope.targets
        await global_scope.tabs("select", target=target)
        original = await owned.observe()
        old = next(item for item in original.elements if item.description == "Editor")
        observation = await global_scope.observe()
        editor = next(item for item in observation.elements if item.description == "Editor")
        result = await global_scope.interact(
            Fill(kind="fill", target=Ref(kind="ref", ref=editor.target), text="shared"), revision=observation.revision
        )
        assert json.loads(result)["dispatch"] == "dispatched"
        stale = await owned.interact(
            Fill(kind="fill", target=Ref(kind="ref", ref=old.target), text="stale"), revision=original.revision
        )
        assert json.loads(stale)["dispatch"] == "not_dispatched"
        assert await runtime.evaluate(owned.page, "document.querySelector('input').value") == "shared"
        await owned.observe()
        assert "shared" in await owned.read("forms")
        await global_scope.tabs("new")
        created = global_scope.page.target
        assert global_scope.targets == {created}
        assert owned.targets == {target} and owned.page.target == target
        await global_scope.close()
        remaining = {item["targetId"] for item in (await runtime.send("Target.getTargets"))["targetInfos"]}
        assert created not in remaining and {target} | existing <= remaining
        # Exact reattachment borrows the surviving target without claiming it.
        replacement = CdpBrowserBackend(runtime, tab_access="global")
        await replacement.attach(target)
        assert replacement.page.requires_observation and not replacement.targets
        await replacement.observe()
        await owned.close()
        with pytest.raises(BrowserError, match="No tabs"):
            await replacement.observe()
        await replacement.close()
        assert process.returncode is None
    finally:
        await runtime.close()


async def test_codeact_drives_native_browser_and_returns_screenshot(isolated_backend):
    from urllib.parse import quote

    from a13n_harness import RunBindings
    from a13n_harness.tools._output import tool_execution_value
    from pydantic_ai.messages import BinaryContent

    from .test_codeact_state import _code, _run

    url = "data:text/html," + quote(HTML.decode())
    async with isolated_backend() as backend:
        _, seen, _ = await _run(
            [
                _code(f"""
await browser_navigate(url={url!r})
observation = await browser_observe(role='textbox', name='Message')
field = [line.strip().split(']')[0][1:] for line in observation.splitlines() if '[e' in line][0]
await browser_act(action={{'kind':'fill','target':{{'kind':'ref','ref':field}},'text':'CodeAct native'}})
observation = await browser_observe(role='button', name='Submit')
submit = [line.strip().split(']')[0][1:] for line in observation.splitlines() if '[e' in line][0]
await browser_act(action={{'kind':'click','target':{{'kind':'ref','ref':submit}}}})
await browser_wait(condition={{'kind':'text','text':'clicked'}})
await browser_screenshot()
"""),
                _code("""
await browser_js(expression="document.querySelector('input').value=''; document.querySelector('input').focus(); undefined")
await browser_cdp(method='Input.insertText', params={'text':'Native programming'})
value = await browser_js(expression="Promise.resolve({message:document.querySelector('input').value})")
root = await browser_cdp(method='DOM.getDocument', params={'depth':0})
{'message':value['value']['message'], 'node':root['value']['root']['nodeName']}
"""),
                ("browser_js", {"expression": "document.title='Changed before failure'; throw Error('later')"}),
                ("browser_js", {"expression": "document.title"}),
                ("browser_js", {"expression": "NaN"}),
                ("browser_cdp", {"method": "Target.getTargets"}),
                ("browser_cdp", {"method": "Runtime.evaluate", "params": {}}),
                ("browser_js", {"expression": "2 + 2"}),
            ],
            capabilities=(BrowserUseCapability(),),
            bindings=RunBindings.embedded(browser_backend=backend),
        )
        assert seen[0].outcome == "success", seen[0].content
        assert tool_execution_value(seen[0].content, seen[0].metadata)["screenshot"] == "s1"
        [image] = [item for item in seen[0].content if isinstance(item, BinaryContent)]
        assert image.data.startswith(b"\xff\xd8")
        assert await backend.browser.evaluate(backend.page, "document.querySelector('output').textContent") == "clicked"
        assert seen[1].outcome == "success", seen[1].content
        assert tool_execution_value(seen[1].content, seen[1].metadata) == {
            "message": "Native programming",
            "node": "#document",
        }
        assert "earlier effects" in str(seen[2].content)
        assert tool_execution_value(seen[3].content, seen[3].metadata) == {
            "ok": True,
            "value": "Changed before failure",
        }
        assert "JSON value" in str(seen[4].content)
        assert "outside the selected-page" in str(seen[5].content)
        assert "Correct the request" in str(seen[6].content)
        assert tool_execution_value(seen[7].content, seen[7].metadata) == {"ok": True, "value": 4}


async def test_programming_dialog_can_be_handled_without_replaying(isolated_backend):

    async with isolated_backend() as backend:
        await backend.navigate("data:text/html,<title>Programming dialogs</title>")
        expression = "alert('programming'); window.dialogEffects=(window.dialogEffects||0)+1"
        with pytest.raises(BrowserError, match="Use browser_dialog") as error:
            async with asyncio.timeout(2):
                await backend.js(expression)
        assert error.value.dispatch == "dispatched"
        with pytest.raises(BrowserError, match="dialog is pending") as blocked:
            await backend.cdp("Runtime.evaluate", {"expression": "42"})
        assert blocked.value.dispatch == "not_dispatched"
        await backend.dialog("accept")
        async with asyncio.timeout(2):
            assert await backend.js("window.dialogEffects") == 1
            assert await backend.js("2+2") == 4


async def test_cdp_drag_rejects_host_files_but_delivers_text(isolated_backend, tmp_path):
    from urllib.parse import quote

    host_file = tmp_path / "private-host-file.txt"
    host_file.write_text("not an authorized browser upload")
    markup = """<body style="height:500px" ondragover="event.preventDefault()"><script>
    window.dropped=null;
    document.body.ondrop=async event=>{event.preventDefault();window.dropped={
        text:event.dataTransfer.getData('text/plain'),
        files:await Promise.all([...event.dataTransfer.files].map(file=>file.text()))
    }};</script>"""
    async with isolated_backend() as backend:
        await backend.navigate("data:text/html," + quote(markup))
        data = {"items": [], "files": [str(host_file)], "dragOperationsMask": 1}
        with pytest.raises(BrowserError, match="browser_files") as error:
            await backend.cdp("Input.dispatchDragEvent", {"type": "dragEnter", "x": 20, "y": 20, "data": data})
        assert error.value.dispatch == "not_dispatched"
        assert await backend.js("window.dropped") is None
        data = {"items": [{"mimeType": "text/plain", "data": "allowed drag"}], "dragOperationsMask": 1}
        for event in ("dragEnter", "dragOver", "drop"):
            await backend.cdp("Input.dispatchDragEvent", {"type": event, "x": 20, "y": 20, "data": data})
        assert await backend.js("window.dropped") == {"text": "allowed drag", "files": []}


@pytest.fixture(scope="session")
def workflow_site():
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self):
            route = urlsplit(self.path)
            if route.path == "/download":
                body = b"synthetic download"
                self.send_response(200)
                self.send_header("Content-Disposition", 'attachment; filename="fixture.txt"')
                self.send_header("Content-Type", "text/plain")
            else:
                self.send_response(200)
                self.send_header("Content-Type", "text/html")
                if route.path == "/nested":
                    depth = int(parse_qs(route.query).get("depth", ["0"])[0])
                    if depth == 3:
                        body = b"""<!doctype html><div id=host></div><script>
                        const root=host.attachShadow({mode:'open'});
                        root.innerHTML='<input aria-label="Nested name"><button>Nested submit</button>';
                        root.querySelector('button').onclick=()=>top.postMessage(root.querySelector('input').value,'*');
                        </script>"""
                    else:
                        host = "localhost" if depth % 2 == 0 else "127.0.0.1"
                        body = f"""<!doctype html><style>
                        body{{height:1600px}}iframe{{display:block;width:{600 - depth * 100}px;height:300px;
                        margin-top:{500 if depth == 0 else 60}px;border:4px solid;
                        transform:scale({0.8 if depth == 1 else 0.9});transform-origin:top left}}
                        </style><iframe src="http://{host}:{self.server.server_port}/nested?depth={depth + 1}"></iframe>
                        <output id=result>Ready</output><script>addEventListener('message',e=>result.textContent=e.data)</script>""".encode()
                elif route.path == "/frame":
                    label = parse_qs(route.query)["label"][0]
                    body = f'''<!doctype html><button onclick="parent.postMessage('{label} clicked','*')">{label} button</button><input aria-label="{label} input"><button onclick="alert('{label} frame alert')">{label} alert</button><input type="file" aria-label="{label} upload" onchange="parent.postMessage(this.files[0].name,'*')">'''.encode()
                else:
                    body = f"""<!doctype html><title>Browser workflows</title>
                    <style>body{{height:2600px}}iframe{{width:400px;height:120px;display:block;margin:20px;border:4px solid}}
                    [role=region]{{height:70px;width:300px;overflow:auto}}</style>
                    <input aria-label="Name"><input type="password" aria-label="Fixture password" autocomplete="off">
                    <button onclick="result.textContent=prompt('fixture prompt','default')">Prompt</button>
                    <a href="/download" download>Download fixture</a>
                    <div role="region" aria-label="Scroll region"><div style="height:800px">Scrollable content</div></div>
                    <iframe src="/frame?label=Same"></iframe>
                    <iframe src="http://localhost:{self.server.server_port}/frame?label=Cross"></iframe>
                    <output id=result>Ready</output><script>addEventListener('message',e=>result.textContent=e.data)</script>""".encode()
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *args):
            pass

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    thread = Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{server.server_port}/"
    finally:
        server.shutdown()
        server.server_close()
        thread.join()


async def test_frame_input_then_click_does_not_scroll_during_hover_verification(isolated_backend, workflow_site):
    async with isolated_backend() as backend:
        tools = BrowserUseCapability(backend).get_toolset().tools

        async def call(name, **kwargs):
            schema = tools[name].function_schema
            return await schema.call(schema.validator.validate_python(kwargs), None)

        await call("browser_navigate", url=workflow_site)
        await backend.browser.send(
            "Emulation.setDeviceMetricsOverride",
            {"width": 780, "height": 437, "deviceScaleFactor": 1, "mobile": False},
            backend.page,
        )
        await backend.browser.evaluate(
            backend.page,
            """document.querySelector('iframe').style.marginTop='190.59375px';
            for(const f of document.querySelectorAll('iframe')){f.style.height='100px';f.style.marginBottom='12px';}
            """,
        )
        # Main-document readiness does not imply that either iframe has loaded.
        for label in ("Same", "Cross"):
            ready = json.loads(
                await call(
                    "browser_wait",
                    condition={
                        "kind": "element",
                        "target": {"kind": "locator", "name": label + " input"},
                        "state": "visible",
                    },
                )
            )
            assert ready["verification"] == "passed", ready
        calls = []
        original_send = backend.browser.send

        async def traced(method, params=None, page=None):
            calls.append((method, params or {}))
            return await original_send(method, params, page)

        backend.browser.send = traced
        for _ in range(3):
            for label in ("Same", "Cross"):
                for kind, extra in (("fill", {"text": label}), ("type", {"text": "!"})):
                    result = json.loads(
                        await call(
                            "browser_act",
                            action={"kind": kind, "target": {"kind": "locator", "name": label + " input"}, **extra},
                        )
                    )
                    assert result["dispatch"] == "dispatched", result
                calls.clear()
                result = json.loads(
                    await call(
                        "browser_act",
                        action={"kind": "click", "target": {"kind": "locator", "name": label + " button"}},
                    )
                )
                assert result["dispatch"] == "dispatched", result
                hover_index = next(
                    i
                    for i, (method, params) in enumerate(calls)
                    if method == "Input.dispatchMouseEvent" and params["type"] == "mouseMoved"
                )
                assert not any(method == "DOM.scrollIntoViewIfNeeded" for method, _ in calls[hover_index:])
                await call("browser_wait", condition={"kind": "text", "text": label + " clicked"})
                assert await backend.browser.evaluate(backend.page, "result.textContent") == label + " clicked"


async def test_semantic_observation_and_fill_never_write_to_previous_focus(isolated_backend, workflow_site):
    async with isolated_backend() as backend:
        tools = BrowserUseCapability(backend).get_toolset().tools

        async def call(name, /, **kwargs):
            schema = tools[name].function_schema
            return await schema.call(schema.validator.validate_python(kwargs), None)

        async def ref(name):
            observation = await call("browser_observe", name=name)
            references = [
                line.strip().split("]")[0][1:] for line in observation.splitlines() if line.strip().startswith("[e")
            ]
            assert references, observation
            return references[0]

        await call("browser_navigate", url=workflow_site)
        # Main-document readiness does not imply that either iframe has loaded.
        for label in ("Same", "Cross"):
            ready = json.loads(
                await call(
                    "browser_wait",
                    condition={
                        "kind": "element",
                        "target": {"kind": "locator", "name": label + " input"},
                        "state": "visible",
                    },
                )
            )
            assert ready["verification"] == "passed", ready
        empty = await call("browser_observe", name="Name")
        assert any(line.strip().startswith("[e") for line in empty.splitlines()), empty
        assert "value=" not in empty
        original = await ref("Name")
        assert original == await ref("Name")
        assert '"dispatch": "dispatched"' in await call(
            "browser_act", action={"kind": "fill", "target": {"kind": "ref", "ref": original}, "text": "Ada"}
        )
        assert 'value="Ada"' in await call("browser_observe", name="Name")
        forms = json.loads(await call("browser_read", kind="forms"))
        assert next(item for item in forms["items"] if item["name"] == "Name")["value"] == "Ada"
        assert next(item for item in forms["items"] if item["type"] == "password")["value"] == "[redacted]"
        assert forms["next_frame"] == 1
        assert "Same input" in await call("browser_read", kind="forms", frame_index=1)
        assert "Cross input" in await call("browser_read", kind="forms", frame_index=2)
        links = json.loads(await call("browser_read", kind="links"))
        assert links["items"][0]["url"] == workflow_site + "download"
        # Reading other frames and representations never revokes an observed target.
        assert '"dispatch": "dispatched"' in await call(
            "browser_act", action={"kind": "fill", "target": {"kind": "ref", "ref": original}, "text": "Ada"}
        )
        # A reference determines the actual document even when frame_index is omitted.
        cross = await ref("Cross input")
        referenced = json.loads(await call("browser_read", kind="forms", ref=cross))
        assert referenced["frame_index"] == 2
        assert referenced["items"][0]["name"] == "Cross input"
        await backend.browser.evaluate(
            backend.page,
            """(()=>{
            document.body.insertAdjacentHTML('afterbegin', `
                <input aria-label="Read only" readonly value="locked">
                <fieldset disabled><input aria-label="Disabled field" value="locked"></fieldset>
                <input aria-label="Redirect focus" onfocus="document.querySelector('[aria-label=Name]').focus()">
                <button aria-label="Partially covered" style="position:fixed;left:0;top:0;width:300px;height:40px" onclick="result.textContent='side clicked'">Wide button</button>
                <div style="position:fixed;left:130px;top:0;width:40px;height:40px;z-index:99"></div>`);
        })()""",
        )
        for label in ("Read only", "Disabled field", "Redirect focus"):
            target = await ref(label)
            response = await call(
                "browser_act",
                action={"kind": "fill", "target": {"kind": "ref", "ref": target}, "text": "wrong target text"},
            )
            assert "completed" not in response, response
            assert (
                await backend.browser.evaluate(backend.page, "document.querySelector('[aria-label=Name]').value")
                == "Ada"
            )
        target = await ref("Partially covered")
        assert '"dispatch": "dispatched"' in await call(
            "browser_act", action={"kind": "click", "target": {"kind": "ref", "ref": target}}
        )
        assert await backend.browser.evaluate(backend.page, "result.textContent") == "side clicked"
        # Paging and filtering apply to the complete semantic set, not an initial truncation.
        await backend.browser.evaluate(
            backend.page,
            """(()=>{
            document.body.innerHTML='<form aria-label="Long form">'+Array.from({length:220},(_,i)=>`<button>Choice ${i}</button>`).join('')+'</form>';
        })()""",
        )
        full = await call("browser_observe", role="button", limit=10)
        assert "Rows: 10 of 220" in full and "offset=10" in full
        last = await ref("Choice 219")
        assert last.startswith("e")
        root = await ref("Long form")
        first = await call("browser_observe", ref=root, role="button", limit=1)
        assert 'button: "Choice 0"' in first and f"Subtree [{root}]" in first
        last = await call("browser_observe", ref=root, role="button", offset=219, limit=1)
        assert 'button: "Choice 219"' in last and 'button: "Choice 0"' not in last
        assert "Choice 1" in await call("browser_read", ref=root)
        await call("browser_navigate", url="about:blank")
        assert json.loads(await call("browser_observe", ref=root))["reason"] == "reference_unavailable"


async def test_typed_form_actions_verify_local_state(isolated_backend, workflow_site):
    async with isolated_backend() as backend:
        tools = BrowserUseCapability(backend).get_toolset().tools

        async def call(name, /, **kwargs):
            schema = tools[name].function_schema
            return await schema.call(schema.validator.validate_python(kwargs), None)

        async def act(kind, name=None, **kwargs):
            action = {"kind": kind, **kwargs}
            if name:
                action["target"] = {"kind": "locator", "name": name}
            return json.loads(await call("browser_act", action=action))

        await call("browser_navigate", url=workflow_site)
        await call("browser_wait", condition={"kind": "text", "text": "Cross button"})
        await backend.browser.evaluate(
            backend.page,
            """(()=>{
            document.body.insertAdjacentHTML('afterbegin', `<select aria-label="Plan"><option value="basic">Basic</option><option value="pro">Professional</option></select>
                <input type="checkbox" aria-label="Accept">
                <input aria-label="Read only" readonly value="locked">
                <button>Duplicate</button><button>Duplicate</button>
                <table><caption>Results</caption><tr><th>Plan</th><th>Cost</th></tr><tr><td>Pro</td><td>20</td></tr></table>`);
        })()""",
        )
        result = await act("fill", "Name", text="Ada")
        assert result["dispatch"] == "dispatched" and result["verification"] == "passed", result
        rejected = await act("fill", "Read only", text="wrong")
        assert rejected["dispatch"] == "not_dispatched", rejected
        assert (
            await backend.browser.evaluate(backend.page, "document.querySelector('[aria-label=Name]').value") == "Ada"
        )
        result = await act(
            "select",
            values=["Professional"],
            by="label",
            target={"kind": "locator", "role": "combobox", "name": "Plan"},
        )
        assert result["verification"] == "passed" and result["state"]["selected"] == ["pro"], result
        result = await act("check", "Accept")
        assert result["verification"] == "passed" and result["state"]["checked"] is True, result
        result = await act("check", "Accept")
        assert result["dispatch"] == "not_dispatched" and result["verification"] == "passed", result
        result = await act("check", "Accept", checked=False)
        assert result["verification"] == "passed" and result["state"]["checked"] is False, result
        result = await act("click", "Duplicate")
        assert result["dispatch"] == "not_dispatched" and "2 targets" in result["error"], result
        result = await act("press", "Name", key="Control+A")
        assert result["dispatch"] == "dispatched", result
        result = await act("type", "Name", text="Grace+1")
        assert result["state"]["value"] == "Grace+1", result
        for label in ("Same input", "Cross input"):
            result = await act("fill", label, text="frame value")
            assert result["verification"] == "passed" and result["state"]["value"] == "frame value", result
        table = json.loads(await call("browser_read", kind="tables", limit=1))
        assert table["items"][0]["cells"][0]["header"] is True and table["next_offset"] == 1
        table = json.loads(await call("browser_read", kind="tables", offset=1))
        assert [cell["text"] for cell in table["items"][0]["cells"]] == ["Pro", "20"]


async def test_semantic_wait_preserves_refs_and_observes_future_controls(isolated_backend, workflow_site):
    async with isolated_backend() as backend:
        tools = BrowserUseCapability(backend).get_toolset().tools

        async def call(name, /, **kwargs):
            schema = tools[name].function_schema
            return await schema.call(schema.validator.validate_python(kwargs), None)

        await call("browser_navigate", url=workflow_site)
        await call("browser_wait", condition={"kind": "text", "text": "Cross button"})
        observed = await call("browser_observe", name="Name", role="textbox")
        ref = next(line.strip().split("]")[0][1:] for line in observed.splitlines() if "[e" in line)
        await backend.browser.evaluate(
            backend.page, "setTimeout(()=>document.body.insertAdjacentHTML('afterbegin','<button>Later</button>'),150)"
        )
        result = json.loads(
            await call(
                "browser_wait",
                condition={"kind": "element", "target": {"kind": "locator", "role": "button", "name": "Later"}},
                timeout=2,
            )
        )
        assert result["verification"] == "passed", result
        result = json.loads(
            await call(
                "browser_act", action={"kind": "fill", "target": {"kind": "ref", "ref": ref}, "text": "Still valid"}
            )
        )
        assert result["verification"] == "passed", result
        result = json.loads(
            await call(
                "browser_wait",
                condition={"kind": "element", "target": {"kind": "locator", "name": "Never exists"}},
                timeout=0.2,
            )
        )
        assert result["verification"] == "timed_out", result
        await backend.browser.evaluate(backend.page, "document.querySelector('button').remove()")
        result = json.loads(
            await call(
                "browser_wait",
                condition={"kind": "element", "target": {"kind": "locator", "name": "Later"}, "state": "hidden"},
            )
        )
        assert result["verification"] == "passed", result
        # A same-document replacement during hover must never redirect a click.
        await backend.browser.evaluate(
            backend.page,
            "document.body.innerHTML='<button onmouseenter=\"this.outerHTML=\\'<button onclick=&quot;document.body.dataset.clicked=1&quot;>Replacement</button>\\'\">Original</button>'",
        )
        result = json.loads(
            await call("browser_act", action={"kind": "click", "target": {"kind": "locator", "name": "Original"}})
        )
        assert result["dispatch"] == "not_dispatched" and "no click" in result["error"].lower(), result
        assert await backend.browser.evaluate(backend.page, "document.body.dataset.clicked") is None


async def test_navigation_reports_final_url_history_and_load_state(isolated_backend, workflow_site):
    async with isolated_backend() as backend:
        tools = BrowserUseCapability(backend).get_toolset().tools

        async def navigate(**kwargs):
            schema = tools["browser_navigate"].function_schema
            result = json.loads(await schema.call(schema.validator.validate_python(kwargs), None))
            assert result["verification"] == "passed", result
            assert result["dispatch"] == "dispatched", result
            return result

        result = await navigate(url=workflow_site)
        assert result["url"] == workflow_site and result["title"] == "Browser workflows"
        await navigate(url=workflow_site + "#second")
        assert (await navigate(action="back"))["url"] == workflow_site
        assert (await navigate(action="forward"))["url"] == workflow_site + "#second"
        assert (await navigate(action="reload"))["url"] == workflow_site + "#second"
        assert (await navigate(url=workflow_site + "frame?label=Other"))["url"].endswith("label=Other")
        assert (await navigate(action="back"))["url"] == workflow_site + "#second"


async def test_screenshot_visual_click_crop_and_stale_viewport(isolated_backend):
    device_scale = 2
    from urllib.parse import quote

    from pydantic_ai import ToolReturn

    async with isolated_backend() as backend:
        await backend.browser.send(
            "Emulation.setDeviceMetricsOverride",
            {"width": 800, "height": 600, "deviceScaleFactor": device_scale, "mobile": False},
            backend.page,
        )
        markup = """<style>body{margin:0;height:1600px}button{position:absolute;left:40px;top:40px;width:80px;height:40px}</style>
        <button onclick="document.body.dataset.clicks=Number(document.body.dataset.clicks||0)+1">Paint</button>"""
        await backend.navigate("data:text/html," + quote(markup))
        tools = BrowserUseCapability(backend).get_toolset().tools

        async def call(name, /, **kwargs):
            schema = tools[name].function_schema
            return await schema.call(schema.validator.validate_python(kwargs), None)

        observation = await call("browser_observe")
        ref = re.search(r'\[(e\d+)\] button: "Paint"', observation)[1]
        shot = await call("browser_screenshot", clip={"x": 20, "y": 20, "width": 200, "height": 100})
        assert isinstance(shot, ToolReturn)
        assert shot.content[0].data.startswith(b"\xff\xd8")
        assert shot.return_value == {"screenshot": "s1", "width_css": 200, "height_css": 100, "visual_action": True}
        await call("browser_read")
        outcome = json.loads(
            await call(
                "browser_act",
                action={"kind": "click", "target": {"kind": "visual", "screenshot": "s1", "x": 0.3, "y": 0.4}},
            )
        )
        assert outcome["dispatch"] == "dispatched", outcome
        assert await backend.browser.evaluate(backend.page, "document.body.dataset.clicks") == "1"
        outcome = json.loads(
            await call(
                "browser_act",
                action={"kind": "click", "target": {"kind": "visual", "screenshot": "s1", "x": 0.3, "y": 0.4}},
            )
        )
        assert outcome["dispatch"] == "not_dispatched"
        assert outcome["verification"] == "unverified"
        assert outcome["reason"] == "screenshot_unavailable"
        assert await backend.browser.evaluate(backend.page, "document.body.dataset.clicks") == "1"
        # Screenshot/read do not revoke semantic refs.
        assert (
            json.loads(await call("browser_act", action={"kind": "click", "target": {"kind": "ref", "ref": ref}}))[
                "dispatch"
            ]
            == "dispatched"
        )
        assert await backend.browser.evaluate(backend.page, "document.body.dataset.clicks") == "2"
        shot = await call("browser_screenshot", full_page=True)
        assert isinstance(shot, ToolReturn), shot
        assert shot.return_value["height_css"] >= 1600
        assert not shot.return_value["visual_action"]
        shot = await call("browser_screenshot")
        assert isinstance(shot, ToolReturn), shot
        # Uncontrolled scroll is detected even without a navigation event.
        await backend.browser.evaluate(backend.page, "scrollTo(0,300)")
        outcome = json.loads(
            await call(
                "browser_act",
                action={
                    "kind": "click",
                    "target": {"kind": "visual", "screenshot": shot.return_value["screenshot"], "x": 0.1, "y": 0.1},
                },
            )
        )
        assert outcome["dispatch"] == "not_dispatched" and "Viewport changed" in outcome["error"]
        assert await backend.browser.evaluate(backend.page, "document.body.dataset.clicks") == "2"


async def test_visual_double_click_stops_after_page_scroll(isolated_backend):
    from urllib.parse import quote

    async with isolated_backend() as backend:
        await backend.navigate(
            "data:text/html,"
            + quote("""
            <style>body{height:2000px;margin:0}button{position:fixed;left:20px;top:20px;width:100px;height:60px}</style>
            <button onclick="document.body.dataset.clicks=Number(document.body.dataset.clicks||0)+1;window.scrollTo(0,300)">Move</button>
        """)
        )
        tools = BrowserUseCapability(backend).get_toolset().tools

        async def call(name, /, **kwargs):
            schema = tools[name].function_schema
            return await schema.call(schema.validator.validate_python(kwargs), None)

        await call("browser_observe")
        shot = await call("browser_screenshot", clip={"x": 20, "y": 20, "width": 100, "height": 60})
        result = json.loads(
            await call(
                "browser_act",
                action={
                    "kind": "click",
                    "count": 2,
                    "target": {"kind": "visual", "screenshot": shot.return_value["screenshot"], "x": 0.5, "y": 0.5},
                },
            )
        )
        assert result["dispatch"] == "dispatched", result
        actual = await backend.browser.evaluate(backend.page, "[document.body.dataset.clicks,scrollY]")
        assert "remaining clicks were not sent" in result.get("error", ""), (result, actual)
        assert actual == ["1", 300]


def _completed_downloads(browser):
    completed = asyncio.Queue()

    def progress(event, session):
        browser._download_progress(event, session)
        if event["state"] == "completed":
            completed.put_nowait(event["guid"])

    browser.client.register.Browser.downloadProgress(progress)
    return completed


async def test_dialog_upload_and_popup_download(native_browser, workflow_site, tmp_path):
    endpoint, _ = native_browser
    async with CdpBrowserBackend.connect(endpoint, endpoint_policy=LOCAL) as backend:
        tools = BrowserUseCapability(backend).get_toolset().tools

        async def call(name, /, **kwargs):
            schema = tools[name].function_schema
            return await schema.call(schema.validator.validate_python(kwargs), None)

        async def locate(role, name):
            target = {"kind": "locator", "role": role, "name": name}
            waited = await call("browser_wait", condition={"kind": "element", "target": target, "state": "visible"})
            assert json.loads(waited)["verification"] == "passed", waited
            return target

        await call("browser_navigate", url=workflow_site)
        target = await locate("button", "Prompt")
        await call("browser_act", action={"kind": "click", "target": target})
        await asyncio.wait_for(backend.page.dialog_opened.wait(), 5)
        assert "fixture prompt" in await call("browser_dialog")
        assert "answered" in await call("browser_dialog", action="accept", text="Ada")
        assert await backend.browser.evaluate(backend.page, "result.textContent") == "Ada"

        upload = tmp_path / "synthetic-upload.txt"
        upload.write_text("fictional fixture")
        await locate("button", "Cross button")
        observed = await call("browser_observe", name="Cross upload")
        ref = re.search(r"\[(e\d+)\]", observed)[1]
        assert "selected" in await call("browser_files", action="upload", ref=ref, paths=[str(upload)])
        waited = await call("browser_wait", condition={"kind": "text", "text": upload.name})
        assert json.loads(waited)["verification"] == "passed", waited

        await backend.browser.evaluate(backend.page, "document.querySelector('a').target='_blank'")
        await backend.browser.configure_downloads(str(tmp_path))
        completed = _completed_downloads(backend.browser)
        target = await locate("link", "Download fixture")
        action = await call("browser_act", action={"kind": "click", "target": target})
        assert json.loads(action)["dispatch"] == "dispatched", action
        await asyncio.wait_for(completed.get(), 5)
        [download] = json.loads(await call("browser_files", action="downloads"))["downloads"]
        assert download["state"] == "completed"
        assert Path(download["path"]).read_bytes() == b"synthetic download"
        other = CdpBrowserBackend(backend.browser)
        assert json.loads(await other.downloads()) == {"downloads": [], "omitted": 0}
        await other.close()


async def test_nested_scaled_cross_site_frames_with_shadow_form(isolated_backend, workflow_site):
    async with isolated_backend() as backend:
        tools = BrowserUseCapability(backend).get_toolset().tools

        async def call(name, **kwargs):
            schema = tools[name].function_schema
            return await schema.call(schema.validator.validate_python(kwargs), None)

        await call("browser_navigate", url=workflow_site + "nested")
        waited = await call(
            "browser_wait",
            condition={"kind": "element", "target": {"kind": "locator", "name": "Nested name"}, "state": "visible"},
        )
        assert json.loads(waited)["verification"] == "passed", waited
        observation = await call("browser_observe")
        assert 'textbox: "Nested name"' in observation
        frames = list(backend.page.frames.values())
        assert len(frames) == 4
        assert len({frame.session for frame in frames}) == 4
        value = "Ada"
        result = json.loads(
            await call(
                "browser_act",
                action={"kind": "fill", "target": {"kind": "locator", "name": "Nested name"}, "text": value},
            )
        )
        assert result["verification"] == "passed", result
        result = json.loads(
            await call(
                "browser_act",
                action={"kind": "type", "target": {"kind": "locator", "name": "Nested name"}, "text": "!"},
            )
        )
        assert result["dispatch"] == "dispatched", result
        forms = await call("browser_read", kind="forms", frame_index=3)
        assert value + "!" in forms, (forms, result)
        result = json.loads(
            await call("browser_act", action={"kind": "click", "target": {"kind": "locator", "name": "Nested submit"}})
        )
        assert result["dispatch"] == "dispatched", result
        await call("browser_wait", condition={"kind": "text", "text": value + "!"})
        assert await backend.browser.evaluate(backend.page, "result.textContent") == value + "!"


async def test_main_frame_refs_and_screenshot_survive_iframe_removal(isolated_backend):
    from urllib.parse import quote

    from a13n_harness.capabilities.browser.actions import Click, Clip, ElementCondition, Visual

    async with isolated_backend() as backend:
        await backend.navigate(
            "data:text/html,"
            + quote("""
            <style>body{margin:0}button{position:fixed;left:20px;top:20px;width:100px;height:60px}
            iframe{position:fixed;left:400px;top:200px;width:20px;height:20px}</style>
            <button onclick="this.dataset.clicks=Number(this.dataset.clicks||0)+1">Stable</button>
        """)
        )
        browser, page = backend.browser, backend.page
        observed = await backend.observe()
        ref = next(item.target for item in observed.elements if item.description == "Stable")
        shot = await backend.screenshot(clip=Clip(x=20, y=20, width=100, height=60))
        attached, detached = asyncio.Event(), asyncio.Event()
        frame_id = None

        def frame_attached(event, session):
            nonlocal frame_id
            browser._frame_attached(event, session)
            if session == page.session:
                frame_id = event["frameId"]
                attached.set()

        def frame_detached(event, session):
            browser._frame_detached(event, session)
            if session == page.session and event["frameId"] == frame_id and event.get("reason") == "remove":
                detached.set()

        browser.client.register.Page.frameAttached(frame_attached)
        browser.client.register.Page.frameDetached(frame_detached)
        await browser.evaluate(
            page,
            """new Promise(resolve => {
            const iframe = document.createElement('iframe');
            iframe.onload = () => resolve();
            iframe.srcdoc = '<p>Unrelated</p>';
            document.body.append(iframe);
        })""",
        )
        await asyncio.wait_for(attached.wait(), 5)
        await browser.evaluate(page, "document.querySelector('iframe').remove()")
        await asyncio.wait_for(detached.wait(), 5)
        result = json.loads(
            await backend.interact(
                Click(kind="click", target=Visual(kind="visual", screenshot=shot.token, x=0.5, y=0.5))
            )
        )
        assert result["dispatch"] == "dispatched", result
        target = Ref(kind="ref", ref=ref)
        waited = await backend.wait(ElementCondition(kind="element", target=target), revision=observed.revision)
        assert json.loads(waited)["verification"] == "passed", waited
        result = json.loads(await backend.interact(Click(kind="click", target=target), revision=observed.revision))
        assert result["dispatch"] == "dispatched", result
        assert await browser.evaluate(page, "document.querySelector('button').dataset.clicks") == "2"


async def test_idle_background_screenshot_preserves_foreground(native_browser):
    from urllib.parse import quote

    from a13n_harness.capabilities.browser.actions import Click, Clip, Visual

    endpoint, _ = native_browser
    async with CdpBrowserBackend.connect(endpoint, endpoint_policy=LOCAL) as backend:
        await backend.navigate(
            "data:text/html,"
            + quote("""
            <style>body{margin:0}button{position:absolute;left:20px;top:20px;width:100px;height:60px}</style>
            <button onclick="document.body.dataset.clicked='yes'">Target</button>
        """)
        )
        # Paint the fixture before backgrounding it. Once hidden, it has no
        # animation or timer that would keep producing compositor frames.
        browser = backend.browser
        await browser.evaluate(
            backend.page, "new Promise(resolve => requestAnimationFrame(() => requestAnimationFrame(resolve)))"
        )
        other = CdpBrowserBackend(browser)
        await other.tabs("new")
        await browser.evaluate(
            backend.page,
            """new Promise(resolve => {
            if (document.hidden) resolve();
            else document.addEventListener('visibilitychange', resolve, {once:true});
        })""",
        )
        tracking = """window.events=[];
            for(const name of ['visibilitychange','focus','blur'])
                addEventListener(name,()=>events.push(name));"""
        await browser.evaluate(backend.page, tracking)
        await browser.evaluate(other.page, tracking)
        async with asyncio.timeout(3):
            shot = await backend.screenshot(clip=Clip(x=20, y=20, width=100, height=60))
        assert shot.data.startswith(b"\xff\xd8")
        assert (shot.width, shot.height) == (100, 60)
        assert await backend.browser.evaluate(backend.page, "[document.hidden,document.hasFocus(),events]") == [
            True,
            False,
            [],
        ]
        assert await backend.browser.evaluate(other.page, "[document.hidden,document.hasFocus(),events]") == [
            False,
            True,
            [],
        ]
        outcome = json.loads(
            await backend.interact(
                Click(kind="click", target=Visual(kind="visual", screenshot=shot.token, x=0.5, y=0.5))
            )
        )
        assert outcome["dispatch"] == "dispatched", outcome
        assert await backend.browser.evaluate(backend.page, "document.body.dataset.clicked") == "yes"
        await other.close()


async def test_screenshot_leaves_other_session_screencast_running(isolated_backend):
    import base64
    import io

    from a13n_harness.capabilities.browser.cdp import Frame
    from PIL import Image

    async with isolated_backend() as backend:
        browser = backend.browser
        await backend.navigate("data:text/html,<body>Stream</body>")
        attached = await browser.send("Target.attachToTarget", {"targetId": backend.page.target, "flatten": True})
        observer = Frame(backend.page.target, attached["sessionId"])
        received = asyncio.Event()
        painted_red = asyncio.Event()

        def on_frame(event, session):
            if session == observer.session:
                browser.background(browser.send("Page.screencastFrameAck", {"sessionId": event["sessionId"]}, observer))
                received.set()
                with Image.open(io.BytesIO(base64.b64decode(event["data"]))) as image:
                    red, green, blue = image.convert("RGB").getpixel((0, 0))
                    if red > 200 and green < 30 and blue < 30:
                        painted_red.set()

        browser.client.register.Page.screencastFrame(on_frame)
        try:
            await browser.send("Page.enable", page=observer)
            await browser.send("Page.startScreencast", {"format": "jpeg", "maxWidth": 96, "maxHeight": 96}, observer)
            async with asyncio.timeout(3):
                await received.wait()
            await backend.screenshot()
            # Only a frame containing the new paint proves the observer survived.
            await browser.evaluate(backend.page, "document.body.style.background='red'")
            await asyncio.wait_for(painted_red.wait(), 3)
        finally:
            await browser.send("Page.stopScreencast", page=observer)
            await browser.send("Target.detachFromTarget", {"sessionId": observer.session})


async def test_browser_tools_navigate_chromium_settings_and_host_files(native_browser, tmp_path):
    endpoint, _ = native_browser
    document = tmp_path / "browser-fixture.html"
    document.write_text("<!doctype html><title>Host file fixture</title><h1>Local browser document</h1>")
    async with CdpBrowserBackend.connect(endpoint, endpoint_policy=LOCAL) as backend:
        tools = BrowserUseCapability(backend).get_toolset().tools
        navigate = tools["browser_navigate"].function_schema
        assert '"verification": "passed"' in await navigate.call({"url": "chrome://settings"}, None)
        assert backend.page.url.startswith("chrome://settings")
        assert '"verification": "passed"' in await navigate.call({"url": document.as_uri()}, None)
        assert "Local browser document" in await tools["browser_observe"].function_schema.call({}, None)


async def test_attach_keeps_runtime_reporting_opt_in_for_page_and_cross_site_frame(isolated_backend, workflow_site):
    from a13n_harness.capabilities.browser.actions import ElementCondition, LoadCondition, Locator
    from a13n_harness.capabilities.browser.cdp import Frame

    async with isolated_backend() as backend:
        browser = backend.browser
        contexts: set[str] = set()
        browser.client.register.Runtime.executionContextCreated(lambda event, session: contexts.add(session))
        assert json.loads(await backend.navigate(workflow_site))["verification"] == "passed"
        assert json.loads(await backend.wait(LoadCondition(kind="load")))["verification"] == "passed"
        # Main-document readiness can precede discovery of the cross-site document.
        cross_site = ElementCondition(kind="element", target=Locator(kind="locator", name="Cross input"))
        ready = json.loads(await backend.wait(cross_site))
        assert ready["verification"] == "passed", ready
        await backend.observe()
        page = backend.page
        assert page.frame_sessions, "fixture must include an attached out-of-process iframe"
        cross_site_index = next(
            index for index, frame in enumerate(page.frames.values()) if frame.identity in page.frame_sessions
        )
        read = json.loads(await backend.read("text", frame_index=cross_site_index))
        assert read["frame_index"] == cross_site_index and urlsplit(read["url"]).query == "label=Cross"
        assert await backend.js("Promise.resolve(document.readyState)") in {"interactive", "complete"}
        assert (await backend.cdp("Runtime.evaluate", {"expression": "21 * 2"}))["result"]["value"] == 42
        assert not contexts

        # Positive control: the same connection receives events on explicit subscription.
        await browser.send("Runtime.enable", page=page)
        for identity, session in page.frame_sessions.items():
            await browser.send("Runtime.enable", page=Frame(identity, session))
        assert {page.session, *page.frame_sessions.values()} <= contexts


async def _fixture_tools(backend, markup):
    from urllib.parse import quote

    tools = BrowserUseCapability(backend).get_toolset().tools

    async def call(name, /, **kwargs):
        schema = tools[f"browser_{name}"].function_schema
        return await schema.call(schema.validator.validate_python(kwargs), None)

    await call("navigate", url="data:text/html," + quote(f"<!doctype html>{markup}"))
    return call


def _locator(name):
    return {"kind": "locator", "name": name}


@pytest.mark.parametrize("mirror", [False, True])
async def test_padded_scaled_iframe_click_projects_from_content_box(isolated_backend, mirror):
    async with isolated_backend() as backend:
        scale = "scale(-1.4, 1.2)" if mirror else "scale(1.4, 1.2)"
        call = await _fixture_tools(
            backend,
            f"""
            <iframe style="margin:40px;width:150px;height:90px;border:8px solid;padding:19px 24px;
              transform:{scale};transform-origin:top left;position:relative;left:{340 if mirror else 0}px"
              srcdoc="<body style='margin:0'><button style='width:18px;height:18px;padding:0'
                aria-label='Small target' onclick='parent.clicked=(parent.clicked||0)+1'>X</button>"></iframe>
        """,
        )
        obs = await call("observe", name="Small target")
        assert "Frame 1: about:srcdoc" in obs
        [ref] = re.findall(r"\[(e\d+)\]", obs)
        subtree = await call("observe", ref=ref)
        assert "Frame 1: about:srcdoc" in subtree and f"[{ref}] button" in subtree
        action = {"kind": "click", "target": {"kind": "ref", "ref": ref}}
        result = json.loads(await call("act", action=action))
        clicks = await backend.browser.evaluate(backend.page, "window.clicked||0")
        if mirror:
            assert result["dispatch"] == "not_dispatched" and "unsupported geometry" in result["error"], result
            assert clicks == 0
        else:
            assert result["dispatch"] == "dispatched" and clicks == 1, result


@pytest.mark.parametrize("inside_frame", [False, True])
async def test_sticky_footer_recovery_and_bounded_blocker(isolated_backend, inside_frame):
    async with isolated_backend() as backend:
        if inside_frame:
            control = """<iframe id="placed" style="height:90px;border:0" srcdoc="<button
                onclick='parent.clicks=(parent.clicks||0)+1'>Start</button>"></iframe>"""
        else:
            control = """<button id="placed" onclick="window.clicks=(window.clicks||0)+1">Start</button>"""
        call = await _fixture_tools(
            backend,
            f"""
            <style>body{{height:2500px}} #placed{{position:absolute;top:calc(100vh - 95px);left:20px}}
            footer{{position:fixed;bottom:0;height:110px;width:100%;left:0;background:white}}</style>
            {control}<footer role="banner" aria-label="Cookie notice">Consent</footer>
        """,
        )
        await call("observe", name="Start")
        action = {"kind": "click", "target": _locator("Start")}
        result = json.loads(await call("act", action=action))
        assert result["dispatch"] == "dispatched", result
        assert await backend.browser.evaluate(backend.page, "scrollY>0 && window.clicks===1") is True
        await backend.browser.evaluate(backend.page, "document.querySelector('footer').style.height='100%'")
        result = json.loads(await call("act", action=action))
        assert result["dispatch"] == "not_dispatched" and "covered" in result["error"], result
        assert "footer, banner, Cookie notice" in result["error"]
        assert await backend.browser.evaluate(backend.page, "window.clicks") == 1


@pytest.mark.parametrize("kind", ["fill", "press", "press-with-modifier"])
async def test_microtask_focus_change_never_writes_to_replacement(isolated_backend, kind):
    async with isolated_backend() as backend:
        onfocus = "" if kind == "press-with-modifier" else 'onfocus="queueMicrotask(()=>other.focus())"'
        onkeydown = (
            "onkeydown=\"if(event.key==='Shift')queueMicrotask(()=>other.focus())\""
            if kind == "press-with-modifier"
            else ""
        )
        call = await _fixture_tools(
            backend,
            f"""
            <input id="original" aria-label="Original" value="old" {onfocus} {onkeydown}>
            <input id="other" aria-label="Other" value="keep">
        """,
        )
        await call("observe")
        fields = (
            {"kind": "fill", "text": "wrong"}
            if kind == "fill"
            else {
                "kind": "press",
                "key": "Shift+q" if kind == "press-with-modifier" else "q",
            }
        )
        result = json.loads(await call("act", action={"target": _locator("Original"), **fields}))
        expected_dispatch = "dispatched" if kind == "press-with-modifier" else "not_dispatched"
        assert result["dispatch"] == expected_dispatch and result["verification"] == "unverified", result
        assert await backend.browser.evaluate(
            backend.page, "[original.value,other.value,document.activeElement.id]"
        ) == [
            "old",
            "keep",
            "other",
        ]


async def test_check_only_accepts_checkables_and_mixed_is_neither_wait_state(isolated_backend):
    async with isolated_backend() as backend:
        call = await _fixture_tools(
            backend,
            """
            <input type="button" aria-label="Ordinary" onclick="window.clicked=true" aria-checked="true">
            <input type="checkbox" id="mixed" aria-label="Mixed">
            <input type="radio" aria-label="Chosen radio" checked>
            <button role="switch" aria-label="Switch" aria-checked="false"
              onclick="this.setAttribute('aria-checked','true')">Switch</button>
            <script>mixed.indeterminate=true</script>
        """,
        )
        await call("observe")
        for name in ("Ordinary", "Chosen radio"):
            result = json.loads(await call("act", action={"kind": "check", "target": _locator(name), "checked": False}))
            assert result["dispatch"] == "not_dispatched", result
            assert ("cannot be unchecked" if name == "Chosen radio" else "checkable") in result["error"]
        assert await backend.browser.evaluate(backend.page, "Boolean(window.clicked)") is False
        for name, check_state in [("Ordinary", "unchecked"), ("Mixed", "checked"), ("Mixed", "unchecked")]:
            result = json.loads(
                await call(
                    "wait",
                    timeout=0.3,
                    condition={
                        "kind": "element",
                        "target": _locator(name),
                        "state": check_state,
                    },
                )
            )
            assert result["verification"] == "timed_out", result
        result = json.loads(await call("act", action={"kind": "check", "target": _locator("Mixed"), "checked": False}))
        assert result["dispatch"] == "dispatched" and result["state"]["checked"] is True, result
        result = json.loads(await call("act", action={"kind": "check", "target": _locator("Switch")}))
        assert result["verification"] == "passed" and result["state"]["checked"] == "true", result


async def test_hidden_file_upload_expires_latest_screenshot(isolated_backend, tmp_path):
    host_file = tmp_path / "upload.txt"
    host_file.write_text("authorized test upload")
    async with isolated_backend() as backend:
        call = await _fixture_tools(
            backend,
            """
            <input type="file" id="file" hidden aria-label="Hidden file">
            <input hidden aria-label="Hidden other">
        """,
        )
        obs = await call("observe")
        assert "Hidden other" not in obs
        [line] = [line for line in obs.splitlines() if "Hidden file" in line]
        assert "hidden=true upload-only" in line
        [ref] = re.findall(r"\[(e\d+)\]", line)
        shot = (await call("screenshot")).return_value["screenshot"]
        token = backend.page.visual
        await call("files")
        missed = json.loads(await call("files", action="upload", ref="e999", paths=[str(host_file)]))
        assert missed["reason"] == "reference_unavailable"
        assert backend.page.visual is token
        assert "Host files selected" in await call("files", action="upload", ref=ref, paths=[str(host_file)])
        assert backend.page.visual is None
        assert await backend.browser.evaluate(backend.page, "file.files[0].name") == "upload.txt"
        result = json.loads(
            await call(
                "act",
                action={
                    "kind": "click",
                    "target": {"kind": "visual", "screenshot": shot, "x": 0.5, "y": 0.5},
                },
            )
        )
        assert result["reason"] == "screenshot_unavailable"


async def test_select_and_upload_reject_inert_shadow_descendants(isolated_backend, tmp_path):
    host_file = tmp_path / "upload.txt"
    host_file.write_text("test")
    async with isolated_backend() as backend:
        call = await _fixture_tools(
            backend,
            """
            <div id="host"></div><script>
                const shadow = host.attachShadow({mode:'open'});
                shadow.innerHTML='<input type="file" aria-label="Shadow file">'
                  +'<select aria-label="Shadow select"><option>A</option><option>B</option></select>';
            </script>
        """,
        )
        obs = await call("observe")
        [ref] = re.findall(r"\[(e\d+)\].*Shadow file", obs)
        [select] = re.findall(r"\[(e\d+)\].*Shadow select", obs)
        await backend.browser.evaluate(backend.page, "host.inert=true")
        result = json.loads(
            await call(
                "act",
                action={
                    "kind": "select",
                    "target": {"kind": "ref", "ref": select},
                    "values": ["B"],
                },
            )
        )
        assert result["dispatch"] == "not_dispatched" and "enabled" in result["error"], result
        assert "enabled file input" in await call("files", action="upload", ref=ref, paths=[str(host_file)])
        assert await backend.browser.evaluate(backend.page, "host.shadowRoot.querySelector('input').files.length") == 0


@pytest.mark.parametrize(
    ("kind", "value"),
    [
        ("date", "2026-12-30"),
        ("time", "12:34"),
        ("datetime-local", "2026-12-30T12:34"),
        ("month", "2026-12"),
        ("week", "2026-W51"),
    ],
)
async def test_date_time_fill_validates_then_sets_native_values(isolated_backend, kind, value):
    async with isolated_backend() as backend:
        call = await _fixture_tools(
            backend,
            f"""
            <input id="field" aria-label="Date control" type="{kind}">
            <script>window.events=[]; for(const type of ['input','change'])
                document.addEventListener(type, e=>events.push([e.type,e.target.value]));</script>
        """,
        )
        await call("observe")
        action = {"kind": "fill", "target": _locator("Date control")}
        result = json.loads(await call("act", action={**action, "text": value}))
        assert (result["dispatch"], result["verification"], result["state"]["value"]) == (
            "dispatched",
            "passed",
            value,
        ), result
        bad_values = ["invalid"]
        if kind == "datetime-local":
            noncanonical = "2026-12-30 12:34:00.000"
            assert (
                await backend.browser.evaluate(
                    backend.page,
                    f"(()=>{{const probe=field.cloneNode();probe.value={json.dumps(noncanonical)};return probe.value}})()",
                )
                == value
            )
            bad_values.append(noncanonical)
        for bad_value in bad_values:
            invalid = json.loads(await call("act", action={**action, "text": bad_value}))
            assert invalid["dispatch"] == "not_dispatched" and "invalid" in invalid["error"], invalid
        assert await backend.browser.evaluate(backend.page, "[field.value,window.events]") == [
            value,
            [["input", value], ["change", value]],
        ]
        cleared = json.loads(await call("act", action={**action, "text": ""}))
        assert cleared["verification"] == "passed" and cleared["state"]["value"] == "", cleared


async def test_select_verifies_requested_labels_and_detached_check_or_select_is_unverified(isolated_backend):
    async with isolated_backend() as backend:
        call = await _fixture_tools(
            backend,
            """
            <select aria-label="Reverting select" onchange="this.selectedIndex=0">
              <option value="same">First</option><option value="same">Second</option></select>
            <select aria-label="Detached select" onchange="this.remove()"><option>Before</option><option>After</option></select>
            <input type="checkbox" aria-label="Detached check" onchange="this.remove()">
        """,
        )
        await call("observe")
        result = json.loads(
            await call(
                "act",
                action={
                    "kind": "select",
                    "target": _locator("Reverting select"),
                    "by": "label",
                    "values": ["Second"],
                },
            )
        )
        assert result["dispatch"] == "dispatched" and result["verification"] == "failed", result
        for action in (
            {"kind": "select", "target": _locator("Detached select"), "values": ["After"]},
            {"kind": "check", "target": _locator("Detached check")},
        ):
            result = json.loads(await call("act", action=action))
            assert result["dispatch"] == "dispatched" and result["verification"] == "unverified", result


async def test_scroll_reports_actual_positions_and_boundary(isolated_backend):
    async with isolated_backend() as backend:
        call = await _fixture_tools(
            backend,
            """
            <body style="height:2000px">
              <section aria-label="Scroll region" style="height:100px;overflow:auto">
                <div style="height:400px">Scroll test</div>
              </section>
        """,
        )
        await call("observe")
        for y, before, after, moved, verification in [
            (-150, 0, 0, False, "failed"),
            (150, 0, 150, True, "passed"),
            (0, 150, 150, False, "passed"),
        ]:
            result = json.loads(await call("act", action={"kind": "scroll", "x": 0, "y": y}))
            assert (result["dispatch"], result["verification"], result["moved"]) == ("dispatched", verification, moved)
            assert (result["before"], result["after"]) == ([0, before], [0, after])
        nested = json.loads(
            await call("act", action={"kind": "scroll", "target": _locator("Scroll region"), "x": 0, "y": 30})
        )
        assert (nested["verification"], nested["before"], nested["after"], nested["moved"]) == (
            "passed",
            [0, 0],
            [0, 30],
            True,
        )


@pytest.mark.parametrize("during", ["focus", "fill", "select", "file", "scroll"])
async def test_native_action_yields_dialog_and_keeps_dispatch_truthful(isolated_backend, tmp_path, during):
    host_file = tmp_path / "upload.txt"
    host_file.write_text("test")
    async with isolated_backend() as backend:
        call = await _fixture_tools(
            backend,
            f"""
            <input aria-label="Field" onfocus="if('{during}'==='focus')alert('focus')" oninput="alert('fill')">
            <select aria-label="Plan" onchange="alert('select')"><option>A</option><option>B</option></select>
            <input type="file" aria-label="Upload" onchange="alert('file')">
            <script>const original=scrollBy.bind(window); window.scrollBy=(...args)=>{{alert('scroll');original(...args)}};</script>
        """,
        )
        obs = await call("observe")
        async with asyncio.timeout(3):
            if during == "file":
                [ref] = re.findall(r"\[(e\d+)\].*Upload", obs)
                raw = await call("files", action="upload", ref=ref, paths=[str(host_file)])
            else:
                action = {
                    "scroll": {"kind": "scroll", "x": 0, "y": 100},
                    "select": {"kind": "select", "target": _locator("Plan"), "values": ["B"]},
                }.get(during, {"kind": "fill", "target": _locator("Field"), "text": "value"})
                raw = await call("act", action=action)
            result = json.loads(raw)
            assert result["dialog_pending"] is True and result["verification"] == "unverified", result
            assert result["dispatch"] == ("not_dispatched" if during == "focus" else "dispatched"), result
            assert not {"before", "after", "moved"} & result.keys()
            assert f'"message": "{during}"' in await call("dialog", action="inspect")
            assert "answered" in await call("dialog", action="accept")


async def test_native_programming_envelope_preserves_null_and_raw_exception_details(isolated_backend):
    async with isolated_backend() as backend:
        call = await _fixture_tools(backend, "<title>Envelopes</title>")
        assert await call("js", expression="undefined") == {"ok": True, "value": None}
        inner = {"ok": False, "dispatch": "unknown", "error": "page data"}
        assert await call("js", expression=f"({json.dumps(inner)})") == {"ok": True, "value": inner}
        result = await call("cdp", method="Runtime.evaluate", params={"expression": "throw Error('fixture')"})
        assert result["ok"] is True and "exceptionDetails" in result["value"]
        result = await call("js", expression="throw Error('fixture')")
        assert result["ok"] is False and result["dispatch"] == "dispatched" and "earlier effects" in result["error"]


async def test_double_click_does_not_retry_occlusion_after_the_first_click(isolated_backend):
    async with isolated_backend() as backend:
        call = await _fixture_tools(
            backend,
            """
            <style>body{height:2400px} button{position:absolute;top:calc(100vh - 80px);left:20px}
                footer{position:fixed;bottom:0;height:110px;width:100%;left:0;background:white}</style>
            <button onclick="window.clicks=(window.clicks||0)+1;document.querySelector('footer').hidden=false;">Start</button>
            <footer hidden>Cookie notice</footer>
        """,
        )
        await call("observe")
        report = json.loads(await call("act", action={"kind": "click", "target": _locator("Start"), "count": 2}))
        assert report["dispatch"] == "dispatched" and "covered" in report["error"], report
        assert await backend.browser.evaluate(backend.page, "[scrollY,window.clicks]") == [0, 1]
