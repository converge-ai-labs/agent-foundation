"""Opt-in CDP integration without Harness UI, models or a display server."""

from __future__ import annotations

import asyncio
import json
import subprocess
import time
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory

import pytest
from a13n_harness.capabilities import BrowserUseCapability
from a13n_harness.capabilities.browser import BrowserError
from a13n_harness.capabilities.browser.actions import Fill, Press, Ref
from a13n_harness.capabilities.browser.cdp import Chromium
from a13n_harness.capabilities.browser.geometry import BrowserSize, ViewportSize
from a13n_harness.capabilities.browser.scope import CdpBrowserBackend

pytestmark = pytest.mark.anyio
HTML = b"""<!doctype html><title>Harness CDP fixture</title><input aria-label="Message"><button onclick="document.querySelector('output').textContent='clicked'">Submit</button><output></output>"""


@contextmanager
def _launch_browser(request, *, extension_enabled=False):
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
        if extension_enabled:
            extension = Path(directory) / "synthetic-extension"
            extension.mkdir()
            (extension / "manifest.json").write_text(
                json.dumps(
                    {
                        "manifest_version": 3,
                        "name": "Synthetic browser fixture",
                        "version": "1.0",
                        "content_scripts": [{"matches": ["http://127.0.0.1/*"], "js": ["content.js"]}],
                    }
                )
            )
            (extension / "content.js").write_text(
                "document.body.insertAdjacentHTML('beforeend','<button>Synthetic extension content</button>');"
                "document.documentElement.dataset.fixtureExtension='ready'"
            )
            # Test fixture installation only; Harness never installs extensions.
            arguments.append("--load-extension=" + str(extension))
        # Let pytest capture browser diagnostics instead of hiding startup failures.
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
                    connection = await Chromium.connect(url)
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
    with _launch_browser(request, extension_enabled=getattr(request, "param", None) == "extension") as browser:
        yield browser


@pytest.fixture
def isolated_backend(shared_browser):
    """Browser process is reusable; context, storage, targets and CDP client are case-local."""
    endpoint, _ = shared_browser

    @asynccontextmanager
    async def open_backend():
        browser = await Chromium.connect(endpoint)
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


async def test_codeact_browser_flow_uses_native_cdp_and_returns_screenshot(isolated_backend):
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
""")
            ],
            capabilities=(BrowserUseCapability(),),
            bindings=RunBindings.embedded(browser_backend=backend),
        )
        assert seen[0].outcome == "success", seen[0].content
        assert tool_execution_value(seen[0].content, seen[0].metadata)["screenshot"] == "s1"
        images = [item for item in seen[0].content if isinstance(item, BinaryContent)]
        assert len(images) == 1 and images[0].data.startswith(b"\xff\xd8")
        assert await backend.browser.evaluate(backend.page, "document.querySelector('input').value") == "CodeAct native"
        assert await backend.browser.evaluate(backend.page, "document.querySelector('output').textContent") == "clicked"


async def test_url_only_capability_works_and_disconnect_preserves_existing_browser(native_browser):
    endpoint, process = native_browser

    async def serve(reader, writer):
        try:
            await reader.readuntil(b"\r\n\r\n")
            writer.write(
                b"HTTP/1.1 200 OK\r\nContent-Type: text/html\r\nConnection: close\r\nContent-Length: "
                + str(len(HTML)).encode()
                + b"\r\n\r\n"
                + HTML
            )
            await writer.drain()
        except (asyncio.IncompleteReadError, ConnectionError):
            pass
        finally:
            writer.close()
            await writer.wait_closed()

    server = await asyncio.start_server(serve, "127.0.0.1", 0)
    existing = await Chromium.connect(endpoint)
    try:
        other = await existing.create()
        async with server, CdpBrowserBackend.connect(endpoint) as backend:
            target = backend.page.target
            tools = BrowserUseCapability(backend).get_toolset().tools

            async def call(name, /, **kwargs):
                schema = tools[name].function_schema
                return await schema.call(schema.validator.validate_python(kwargs), None)

            url = f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}"
            assert '"verification": "passed"' in await call("browser_navigate", url=url)
            assert "Harness CDP fixture" in await call("browser_observe")
            observation = await call("browser_observe", role="textbox", name="Message")
            field = next(line.strip().split("]")[0][1:] for line in observation.splitlines() if "[e" in line)
            assert '"dispatch": "dispatched"' in await call(
                "browser_act", action={"kind": "fill", "target": {"kind": "ref", "ref": field}, "text": "Harness only"}
            )
            assert (
                await backend.browser.evaluate(backend.page, "document.querySelector('input').value") == "Harness only"
            )
            observation = await call("browser_observe", role="button", name="Submit")
            submit = next(line.strip().split("]")[0][1:] for line in observation.splitlines() if "[e" in line)
            assert '"dispatch": "dispatched"' in await call(
                "browser_act", action={"kind": "click", "target": {"kind": "ref", "ref": submit}}
            )
            assert '"verification": "passed"' in await call(
                "browser_wait", condition={"kind": "text", "text": "clicked"}
            )
            assert (await backend.screenshot()).data.startswith(b"\xff\xd8")
        targets = await existing.send("Target.getTargets")
        identities = {info["targetId"] for info in targets["targetInfos"]}
        assert target not in identities and other.target in identities
        assert process.returncode is None
        assert await existing.evaluate(other, "document.title") == ""
    finally:
        server.close()
        await server.wait_closed()
        await existing.close()


@pytest.mark.parametrize(
    "markup,value_expression",
    [
        ('<input aria-label="Editor" value="old">', "document.querySelector('input').value"),
        ('<textarea aria-label="Editor">old</textarea>', "document.querySelector('textarea').value"),
        (
            '<div contenteditable="true" role="textbox" aria-label="Editor">old</div>',
            "document.querySelector('[contenteditable]').textContent",
        ),
    ],
)
async def test_fill_replaces_existing_text(isolated_backend, markup, value_expression):
    async with isolated_backend() as backend:
        await backend.navigate("data:text/html," + markup)
        for text in ("replacement", ""):
            observation = await backend.observe()
            element = next(item for item in observation.elements if item.description == "Editor")
            await backend.interact(
                Fill(kind="fill", target=Ref(kind="ref", ref=element.target), text=text), revision=observation.revision
            )
            assert await backend.browser.evaluate(backend.page, value_expression) == text


async def test_empty_scope_reopens_in_its_own_window_and_resizes_content(native_browser):
    endpoint, _ = native_browser
    runtime = await Chromium.connect(endpoint)
    try:
        left, right = CdpBrowserBackend(runtime), CdpBrowserBackend(runtime)
        await left.tabs("new")
        await right.tabs("new")
        right_window = (await runtime.window(right.page))["windowId"]
        await left.tabs("close", target=left.page.target)
        assert await left.tabs("list") == ()
        await left.tabs("new")
        assert (await runtime.window(left.page))["windowId"] != right_window
        for width, height in ((768, 1024), (1280, 720), (390, 844)):
            await runtime.resize_window(left.page, width, height)
            assert await runtime.evaluate(left.page, "[innerWidth, innerHeight]") == [width, height]
        assert len(await right.tabs("list")) == 1
    finally:
        await runtime.close()


async def test_target_only_resizes_its_native_window_but_not_a_shared_window(native_browser):
    endpoint, _ = native_browser
    runtime = await Chromium.connect(endpoint)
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
    runtime = await Chromium.connect(endpoint)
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
    runtime = await Chromium.connect(endpoint)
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
        replacement = await Chromium.connect(endpoint)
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
    runtime = await Chromium.connect(endpoint)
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


async def test_js_and_cdp_are_composable_in_existing_codeact_on_real_chromium(isolated_backend):
    from urllib.parse import quote

    from a13n_harness import RunBindings
    from a13n_harness.tools._output import tool_execution_value

    from .test_codeact_state import _code, _run

    async with isolated_backend() as backend:
        _, seen, _ = await _run(
            [
                _code(
                    f"await browser_navigate(url={'data:text/html,' + quote(HTML.decode())!r})\nawait browser_observe()"
                ),
                _code("""
await browser_js(expression="document.querySelector('input').focus(); undefined")
await browser_cdp(method='Input.insertText', params={'text':'Native programming'})
value = await browser_js(expression="Promise.resolve({message:document.querySelector('input').value})")
root = await browser_cdp(method='DOM.getDocument', params={'depth':0})
{'message':value['message'], 'node':root['root']['nodeName']}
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
        assert seen[1].outcome == "success", seen[1].content
        assert tool_execution_value(seen[1].content, seen[1].metadata) == {
            "message": "Native programming",
            "node": "#document",
        }
        assert "earlier effects" in str(seen[2].content)
        assert tool_execution_value(seen[3].content, seen[3].metadata) == "Changed before failure"
        assert "JSON value" in str(seen[4].content)
        assert "outside the selected-page" in str(seen[5].content)
        assert "Correct the request" in str(seen[6].content)
        assert tool_execution_value(seen[7].content, seen[7].metadata) == 4


async def test_cdp_error_replies_allow_followup_on_real_chromium(isolated_backend):
    async with isolated_backend() as backend:
        await backend.navigate("data:text/html,<title>Protocol errors</title>")
        with pytest.raises(BrowserError) as error:
            await backend.cdp("DOM.getOuterHTML", {"nodeId": 999999})
        assert error.value.dispatch == "dispatched"
        assert await backend.js("2+2") == 4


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
