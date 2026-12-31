from __future__ import annotations

import asyncio
from unittest.mock import AsyncMock, Mock

import httpx2
import pytest
from a13n_harness.capabilities import BrowserUseCapability
from a13n_harness.capabilities.browser import BrowserError
from a13n_harness.capabilities.browser.actions import Click, Press, Ref
from a13n_harness.capabilities.browser.cdp import Chromium, Page, websocket_url
from a13n_harness.capabilities.browser.geometry import BrowserSize
from a13n_harness.capabilities.browser.interaction import interact
from a13n_harness.capabilities.browser.scope import CdpBrowserBackend

pytestmark = pytest.mark.anyio


@pytest.fixture
def browser():
    client = Mock()
    client.pending_requests = {}
    client.send_raw = AsyncMock(return_value={})
    client.stop = AsyncMock()
    return Chromium(client)


async def test_standalone_backend_supplies_capability_tools_without_ui(browser):
    page = Page("page-one", "session-one")
    browser.pages[page.target] = page

    async def send(method, params, session):
        if method == "Target.getTargets":
            assert session is None
            return {"targetInfos": []}
        assert session == page.session
        if method == "Page.getFrameTree":
            return {"frameTree": {"frame": {"id": "frame-one", "url": page.url}}}
        if method == "DOMSnapshot.captureSnapshot":
            return {"strings": [], "documents": []}
        if method == "Accessibility.getFullAXTree":
            return {"nodes": [{"role": {"value": "button"}, "name": {"value": "Continue"}, "backendDOMNodeId": 11}]}
        if method == "DOM.resolveNode":
            return {"object": {"objectId": "node-one"}}
        if method == "Runtime.callFunctionOn":
            return {"result": {"value": {"points": [[20, 30]], "connected": True}}}
        return {}

    browser.client.send_raw.side_effect = send
    tools = BrowserUseCapability(CdpBrowserBackend(browser, page)).get_toolset().tools
    observation = await tools["browser_observe"].function_schema.call({}, None)
    assert '[e1] button: "Continue"' in observation
    schema = tools["browser_act"].function_schema
    args = schema.validator.validate_python({"action": {"kind": "click", "target": {"kind": "ref", "ref": "e1"}}})
    assert '"dispatch": "dispatched"' in await schema.call(args, None)
    mutations = [
        call.args for call in browser.client.send_raw.await_args_list if call.args[0] == "Input.dispatchMouseEvent"
    ]
    assert [args[1]["type"] for args in mutations] == ["mouseMoved", "mousePressed", "mouseReleased"]
    browser.client.send_raw.assert_any_await("Runtime.releaseObject", {"objectId": "node-one"}, page.session)


async def test_documents_follow_exact_nested_target_ancestry_without_attach_events(browser):
    page = Page("owned", "session-root")
    # Deliberately reverse the nesting order and share URLs with unrelated targets.
    infos = [
        {"targetId": target, "type": "iframe", "parentFrameId": parent, "url": "https://same.example/"}
        for target, parent in (("deep", "child"), ("foreign", "other-root"), ("child", "root"))
    ]
    infos.append({"targetId": "unlinked", "type": "iframe", "url": "https://same.example/"})

    async def send(method, params, session):
        if method == "Target.getTargets":
            return {"targetInfos": infos}
        if method == "Target.attachToTarget":
            assert params["targetId"] in {"child", "deep"}
            return {"sessionId": "session-" + params["targetId"]}
        if method == "Page.getFrameTree":
            return {"frameTree": {"frame": {"id": session.removeprefix("session-"), "url": "https://same.example/"}}}
        return {}

    browser.client.send_raw.side_effect = send
    assert not page.frame_parents
    frames = await browser.documents(page)
    assert [(frame.identity, frame.parent, frame.session) for frame in frames] == [
        ("root", "", "session-root"),
        ("child", "root", "session-child"),
        ("deep", "child", "session-deep"),
    ]
    assert set(page.frame_sessions) == {"child", "deep"}


async def test_direct_connection_closes_only_its_page_on_exception(monkeypatch, browser):
    page = Page("owned", "session")
    browser.pages = {page.target: page, "existing": Page("existing", "other-session")}
    browser.create = AsyncMock(return_value=page)
    targets = set(browser.pages)

    async def send(method, params, session):
        if method == "Target.closeTarget":
            targets.discard(params["targetId"])
        return {"targetInfos": [{"targetId": key, "type": "page"} for key in targets]}

    browser.client.send_raw.side_effect = send
    connect = AsyncMock(return_value=browser)
    monkeypatch.setattr(Chromium, "connect", connect)
    with pytest.raises(ValueError, match="run failed"):
        async with CdpBrowserBackend.connect("ws://localhost:9222/devtools/browser/test") as backend:
            assert backend.page is page and backend.browser is browser
            raise ValueError("run failed")
    browser.client.send_raw.assert_any_await("Target.closeTarget", {"targetId": "owned"}, None)
    assert set(browser.pages) == set()  # Disconnect drops sessions, not remote targets.
    assert [call.args[0] for call in browser.client.send_raw.await_args_list].count("Target.closeTarget") == 1
    assert "Browser.close" not in [call.args[0] for call in browser.client.send_raw.await_args_list]
    browser.client.stop.assert_awaited_once()


async def test_cdp_discovery_accepts_http_base_urls_and_preserves_query(monkeypatch):
    urls = []

    def response(request):
        urls.append(str(request.url))
        return httpx2.Response(200, json={"webSocketDebuggerUrl": "wss://browser.example/devtools/browser/test"})

    monkeypatch.setattr(
        "a13n_harness.capabilities.browser.discovery.GuardedHTTPTransport",
        lambda *args, **kwargs: httpx2.MockTransport(response),
    )
    assert (
        await websocket_url("https://browser.example/cdp?token=example")
        == "wss://browser.example/cdp/devtools/browser/test"
    )
    assert urls == ["https://browser.example/cdp/json/version?token=example"]
    assert (
        await websocket_url("ws://localhost:9222/devtools/browser/test") == "ws://localhost:9222/devtools/browser/test"
    )


async def test_discovery_failure_is_a_browser_error(monkeypatch):
    monkeypatch.setattr(
        "a13n_harness.capabilities.browser.discovery.GuardedHTTPTransport",
        lambda *args, **kwargs: httpx2.MockTransport(lambda request: httpx2.Response(200, json={})),
    )
    with pytest.raises(BrowserError, match="Cannot discover"):
        await websocket_url("http://localhost:9222")
    with pytest.raises(BrowserError, match="CDP base URL"):
        await websocket_url("file:///tmp/browser")


async def test_page_input_requires_fresh_observation_and_a_supported_key(browser):
    page = Page("one", "session", requires_observation=True)
    assert "Observe afresh" in await interact(browser, page, Press(kind="press", key="Enter"))
    page.requires_observation = False
    assert "Unsupported" in await interact(browser, page, Press(kind="press", key="Unknown"))
    browser.client.send_raw.assert_not_awaited()


async def test_closed_socket_is_a_browser_error_and_does_not_accumulate_requests():
    from cdp_use import CDPClient
    from websockets.exceptions import ConnectionClosedError

    client = CDPClient("ws://localhost:9222/devtools/browser/fixture")
    client.ws = AsyncMock()
    client.ws.send.side_effect = ConnectionClosedError(None, None)
    browser = Chromium(client)
    try:
        for _ in range(3):
            with pytest.raises(BrowserError, match="connection closed"):
                await browser.send("Target.getTargets")
            assert not client.pending_requests
    finally:
        await browser.close()


async def test_dialog_completion_does_not_wait_for_paused_input_or_leak_node_handles(browser):
    page = Page("one", "main")
    browser.pages[page.target] = page
    released = asyncio.Event()

    async def send(method, params, session):
        if method == "Target.getTargets":
            return {"targetInfos": []}
        if method == "Page.getFrameTree":
            return {"frameTree": {"frame": {"id": "frame-one", "url": page.url}}}
        if method == "DOMSnapshot.captureSnapshot":
            return {"strings": [], "documents": []}
        if method == "Accessibility.getFullAXTree":
            return {"nodes": [{"role": {"value": "button"}, "name": {"value": "Alert"}, "backendDOMNodeId": 11}]}
        if method == "DOM.resolveNode":
            return {"object": {"objectId": "alert-node"}}
        if method == "Runtime.callFunctionOn":
            return {"result": {"value": {"points": [[5, 5]], "connected": True}}}
        if method == "Input.dispatchMouseEvent" and params["type"] == "mouseReleased":
            browser._dialog_opened({"type": "alert", "message": "fixture"}, page.session)
            await released.wait()
        if method == "Page.handleJavaScriptDialog":
            browser._dialog_closed({}, page.session)
            released.set()
        return {}

    browser.client.send_raw.side_effect = send
    observation = await browser.observe(page)
    result = await asyncio.wait_for(
        interact(
            browser,
            page,
            Click(kind="click", target=Ref(kind="ref", ref=observation.elements[0].target)),
            revision=observation.revision,
        ),
        1,
    )
    assert '"dialog_pending": true' in result
    assert page.deferred_objects
    with pytest.raises(BrowserError, match="dialog"):
        await CdpBrowserBackend(browser, page).screenshot()
    assert "answered" in await browser.dialog(page, "accept")
    await asyncio.gather(*browser.tasks)
    assert not page.deferred_objects
    browser.client.send_raw.assert_any_await("Runtime.releaseObject", {"objectId": "alert-node"}, page.session)


async def test_download_events_never_list_another_page_or_unknown_frame(browser):
    import json

    from a13n_harness.capabilities.browser.cdp import Frame

    one, two = Page("one", "a"), Page("two", "b")
    one.frames["frame-a"] = Frame("frame-a", "a")
    two.frames["frame-b"] = Frame("frame-b", "b")
    browser.pages = {one.target: one, two.target: two}
    await browser.configure_downloads("/browser-host/downloads")
    for frame, guid in (("frame-a", "download-a"), ("frame-b", "download-b"), ("unowned", "unknown")):
        browser._download_started({"frameId": frame, "guid": guid, "suggestedFilename": "fixture.txt"}, None)
        browser._download_progress({"guid": guid, "state": "completed"}, None)
    assert json.loads(browser.downloads({"one"}))["downloads"] == [
        {"name": "fixture.txt", "state": "completed", "path": "/browser-host/downloads/download-a"}
    ]
    assert "unknown" not in browser.download_records


async def test_scroll_and_upload_reject_stale_references_and_non_host_paths(browser):
    page = Page("one", "session")
    with pytest.raises(BrowserError, match="expired"):
        await browser.scroll(page, x=0, y=10, target="old", revision="old")
    with pytest.raises(BrowserError, match="absolute"):
        await browser.upload(page, "old", ("client-file.txt",), revision="old")
    browser.client.send_raw.assert_not_awaited()


async def test_failed_attach_rolls_back_its_partial_page_and_detaches_session(browser):
    async def send(method, params, session):
        if method == "Target.attachToTarget":
            return {"sessionId": "partial"}
        if method == "Page.enable":
            raise RuntimeError("target disappeared")
        return {}

    browser.client.send_raw.side_effect = send
    with pytest.raises(BrowserError):
        await browser.attach("gone")
    assert "gone" not in browser.pages
    browser.client.send_raw.assert_any_await("Target.detachFromTarget", {"sessionId": "partial"}, None)


@pytest.mark.parametrize("stage", ["resolve", "geometry", "hover", "focus", "upload"])
async def test_navigation_before_mutation_rejects_stale_target(browser, stage):
    from a13n_harness.capabilities.browser.cdp import Frame, Node

    page = Page("one", "session", revision="observed")
    page.frames["frame"] = Frame("frame", "session")
    page.elements["ref"] = Node(1, "frame", "session")
    browser.pages[page.target] = page

    async def send(method, params, session):
        invalidate = (
            (stage == "resolve" and method == "DOM.resolveNode")
            or (stage == "geometry" and method == "Runtime.callFunctionOn")
            or (stage == "hover" and method == "Input.dispatchMouseEvent" and params["type"] == "mouseMoved")
            or (
                stage == "focus"
                and method == "Runtime.callFunctionOn"
                and "this.focus(" in params["functionDeclaration"]
            )
            or (stage == "upload" and method == "Runtime.callFunctionOn")
        )
        if invalidate:
            browser._within_document({"frameId": "frame", "url": "https://example.com/changed"}, session)
        if method == "DOM.resolveNode":
            return {"object": {"objectId": "node"}}
        if method == "Runtime.callFunctionOn":
            function = params["functionDeclaration"]
            value = {"points": [[10, 10]], "multiple": True}
            if "createElement('input')" in function:
                value = "text"
            elif "this.focus(" in function:
                value = True
            return {"result": {"value": value}}
        return {}

    browser.client.send_raw.side_effect = send
    with pytest.raises(BrowserError, match="expired"):
        if stage == "upload":
            await browser.upload(page, "ref", ("/host/file.txt",), revision="observed")
        else:
            await browser.element(page, "ref", "observed", fill="text" if stage == "focus" else None)
    for call in browser.client.send_raw.await_args_list:
        method, params, _ = call.args
        assert method not in {"Input.insertText", "DOM.setFileInputFiles"}
        assert method != "Input.dispatchMouseEvent" or params["type"] == "mouseMoved"
    browser.client.send_raw.assert_any_await("Runtime.releaseObject", {"objectId": "node"}, "session")


async def test_navigation_caused_by_mouse_press_still_releases_gesture(browser):
    from a13n_harness.capabilities.browser.cdp import Frame, Node

    page = Page("one", "session", revision="observed")
    page.frames["frame"] = Frame("frame", "session")
    page.elements["ref"] = Node(1, "frame", "session")
    browser.pages[page.target] = page

    async def send(method, params, session):
        if method == "DOM.resolveNode":
            return {"object": {"objectId": "node"}}
        if method == "Runtime.callFunctionOn":
            return {"result": {"value": {"points": [[10, 10]], "connected": True}}}
        if method == "Input.dispatchMouseEvent" and params["type"] == "mousePressed":
            browser._within_document({"frameId": "frame", "url": "https://example.com/result"}, session)
        return {}

    browser.client.send_raw.side_effect = send
    assert '"dispatch": "dispatched"' in await interact(
        browser, page, Click(kind="click", target=Ref(kind="ref", ref="ref")), revision="observed"
    )
    events = [
        call.args[1]["type"]
        for call in browser.client.send_raw.await_args_list
        if call.args[0] == "Input.dispatchMouseEvent"
    ]
    assert events == ["mouseMoved", "mousePressed", "mouseReleased"]


@pytest.mark.parametrize("failed_key", ["A", "Shift"])
async def test_key_release_failure_does_not_skip_remaining_modifiers(browser, failed_key):
    import json

    page = Page("page", "session")
    page.requires_observation = False

    async def send(method, params, session):
        if params.get("type") == "keyUp" and params["key"] == failed_key:
            raise BrowserError("release interrupted", dispatch="unknown")
        return {}

    browser.client.send_raw.side_effect = send
    result = json.loads(await interact(browser, page, Press(kind="press", key="Control+Shift+A")))
    assert result["dispatch"] == "unknown"
    assert "Key release failed" in result["error"]
    events = [call.args[1] for call in browser.client.send_raw.await_args_list]
    assert [(e["type"], e["key"]) for e in events] == [
        ("rawKeyDown", "Control"),
        ("rawKeyDown", "Shift"),
        ("keyDown", "A"),
        ("keyUp", "A"),
        ("keyUp", "Shift"),
        ("keyUp", "Control"),
    ]
    assert [e["modifiers"] for e in events[-3:]] == [10, 2, 0]


@pytest.mark.parametrize("event", ["attach", "detach", "swap", "navigate", "within", "destroy"])
async def test_subframe_events_preserve_unrelated_refs(browser, event):
    from a13n_harness.capabilities.browser.cdp import Frame, Node

    page = Page("root", "session", revision="revision")
    browser.pages[page.target] = page
    page.frames = {key: Frame(key, "session", "" if key == "root" else "root") for key in ("root", "child", "sibling")}
    page.frame_parents = {"child": "root", "deep": "child", "sibling": "root"}
    page.frame_sessions["child"] = "child-session"
    page.elements = {key: Node(index, key, "session") for index, key in enumerate(("root", "child", "deep", "sibling"))}
    if event == "attach":
        browser._frame_attached({"frameId": "new", "parentFrameId": "root"}, "session")
    elif event in {"detach", "swap"}:
        browser._frame_detached({"frameId": "child", "reason": "swap" if event == "swap" else "remove"}, "session")
    elif event == "navigate":
        browser._navigated({"frame": {"id": "child", "parentId": "root", "url": "https://example.test/new"}}, "session")
    elif event == "within":
        browser._within_document({"frameId": "child", "url": "https://example.test/#changed"}, "session")
    else:
        browser._destroyed({"targetId": "child"}, None)
    assert page.revision == "revision"
    assert page.navigation == 0
    assert browser.reference(page, "root", "revision")[0].frame == "root"
    assert browser.reference(page, "sibling", "revision")[0].frame == "sibling"
    if event != "attach":
        assert "child" not in page.elements and "deep" not in page.elements


async def test_download_limits_are_scoped_and_report_omissions(browser):
    import json

    page_a, page_b = Page("a", "sa"), Page("b", "sb")
    browser.pages = {"a": page_a, "b": page_b}
    a, b = CdpBrowserBackend(browser, page_a), CdpBrowserBackend(browser, page_b)
    b._claim("b-popup")
    await browser.configure_downloads("/downloads")
    browser._download_started({"frameId": "a", "guid": "a-first"}, None)
    browser._download_progress({"guid": "a-first", "state": "completed"}, None)
    for index in range(101):
        browser._download_started({"frameId": "b" if index % 2 else "b-popup", "guid": f"b-{index}"}, None)
        browser._download_progress({"guid": f"b-{index}", "state": "completed"}, None)
    assert len(json.loads(await a.downloads())["downloads"]) == 1
    assert json.loads(await a.downloads())["omitted"] == 0
    report = json.loads(await b.downloads())
    assert len(report["downloads"]) == 100 and report["omitted"] == 1
    browser.download_records.clear()
    for index in range(101):
        browser._download_started({"frameId": "a", "guid": f"active-{index}"}, None)
    report = json.loads(await a.downloads())
    assert len(report["downloads"]) == 100 and report["omitted"] == 1
    assert all(item["state"] == "inProgress" for item in report["downloads"])


async def test_wait_repolls_document_change_but_preserves_errors(browser, monkeypatch):
    from a13n_harness.capabilities.browser import interaction
    from a13n_harness.capabilities.browser.actions import ElementCondition, Locator

    page = Page("owned", "session")
    browser.pages[page.target] = page
    backend = CdpBrowserBackend(browser, page)
    condition = ElementCondition(kind="element", target=Locator(kind="locator", name="Ready"))
    polls = 0

    async def changed(*args):
        nonlocal polls
        polls += 1
        if polls == 1:
            page.invalidate({"new-frame"})
            raise BrowserError("Page or frame changed during observation")
        return True

    monkeypatch.setattr(interaction, "condition_met", changed)
    assert '"verification": "passed"' in await backend.wait(condition)
    assert polls == 2
    monkeypatch.setattr(interaction, "condition_met", AsyncMock(side_effect=BrowserError("ambiguous")))
    with pytest.raises(BrowserError, match="ambiguous"):
        await backend.wait(condition)


async def test_wait_yields_to_human_takeover(browser, monkeypatch):
    from a13n_harness.capabilities.browser import BrowserHumanControl, interaction
    from a13n_harness.capabilities.browser.actions import UrlCondition

    page = Page("owned", "session")
    browser.pages[page.target] = page
    backend = CdpBrowserBackend(browser, page)
    polled = asyncio.Event()

    async def missing(*args):
        polled.set()
        return False

    monkeypatch.setattr(interaction, "condition_met", missing)
    waiting = asyncio.create_task(backend.wait(UrlCondition(kind="url", text="never"), timeout=10))
    await polled.wait()
    async with asyncio.timeout(1):
        await backend.pause()
    with pytest.raises(BrowserHumanControl):
        await waiting
    backend.resume()


async def test_new_tab_timeout_reports_unknown_after_open_dispatch(browser):
    from a13n_harness.capabilities.browser.cdp import Frame

    page = Page("owned", "session")
    browser.documents = AsyncMock(return_value=[Frame("root", page.session)])
    opened = False

    async def send(method, params=None, page=None):
        nonlocal opened
        if method == "Page.createIsolatedWorld":
            return {"executionContextId": 1}
        if method == "Runtime.evaluate":
            assert "window.open" in params["expression"]
            opened = True
        if method == "Target.getTargets":
            if opened:
                raise TimeoutError
            return {"targetInfos": []}
        return {}

    browser.send = AsyncMock(side_effect=send)
    with pytest.raises(BrowserError, match="Tab creation did not settle") as caught:
        await browser.new_tab(page)
    assert opened and caught.value.dispatch == "unknown"


@pytest.mark.parametrize("key,code", [("!", 0), ("'", 0), (".", 0), ("a", 65), ("5", 53), ("é", 0)])
async def test_text_characters_do_not_alias_unrelated_virtual_keys(browser, key, code):
    from a13n_harness.capabilities.browser.interaction import press

    browser.dispatch_input = AsyncMock()
    await press(browser, Page("owned", "session"), key, literal=True)
    events = [call.args[2] for call in browser.dispatch_input.await_args_list]
    assert events[0]["text"] == key
    assert [event["windowsVirtualKeyCode"] for event in events] == [code, code]
    assert [event["type"] for event in events] == ["keyDown", "keyUp"]


async def test_shift_letter_sends_uppercase_text_and_releases_keys(browser):
    from a13n_harness.capabilities.browser.interaction import press

    browser.dispatch_input = AsyncMock()
    await press(browser, Page("owned", "session"), "Shift+a")
    events = [call.args[2] for call in browser.dispatch_input.await_args_list]
    assert events[1]["text"] == events[1]["key"] == "A"
    assert [event["key"] for event in events[2:]] == ["A", "Shift"]


async def test_shift_punctuation_chords(browser):
    from a13n_harness.capabilities.browser.interaction import press

    page = Page("owned", "session")
    for key, expected in zip("1234567890-=[]\\;',./`", '!@#$%^&*()_+{}|:"<>?~', strict=True):
        browser.dispatch_input = AsyncMock()
        await press(browser, page, "Shift+" + key)
        events = [call.args[2] for call in browser.dispatch_input.await_args_list]
        assert events[1]["text"] == events[1]["key"] == expected, key
        assert [event["key"] for event in events[2:]] == [expected, "Shift"], key


@pytest.mark.parametrize("whole_page", [False, True])
async def test_capture_checks_page_invalidation_not_unrelated_frame_events(browser, whole_page):
    from a13n_harness.capabilities.browser.actions import Visual
    from a13n_harness.capabilities.browser.visual import capture, pointer

    page = Page("owned", "session")
    viewport = {"pageX": 0, "pageY": 0, "clientWidth": 100, "clientHeight": 100, "scale": 1}

    async def send(method, params=None, page=None):
        if method == "Page.getLayoutMetrics":
            return {"cssVisualViewport": viewport}
        if method == "Page.captureScreenshot":
            page.invalidate(None if whole_page else {"child"})
            return {"data": "/9j/2Q=="}
        return {}

    browser.send = AsyncMock(side_effect=send)
    if whole_page:
        with pytest.raises(BrowserError, match="changed during capture"):
            await capture(browser, page)
        assert page.visual is None
    else:
        shot = await capture(browser, page)
        target = Visual(kind="visual", screenshot=shot.token, x=0.5, y=0.5)
        page.invalidate({"another-child"})
        await pointer(browser, page, Click(kind="click", target=target), target)
        page.invalidate()
        with pytest.raises(BrowserError, match="expired"):
            await pointer(browser, page, Click(kind="click", target=target), target)


@pytest.mark.parametrize("event_stage", ["Runtime.callFunctionOn", "Runtime.releaseObject"])
@pytest.mark.parametrize("invalidated_frame", ["unrelated", "root", None])
async def test_element_wait_revalidates_after_read_and_release(browser, event_stage, invalidated_frame):
    from a13n_harness.capabilities.browser.actions import ElementCondition
    from a13n_harness.capabilities.browser.cdp import Frame, Node

    page = Page("owned", "session", revision="observed")
    page.frames["root"] = Frame("root", "session")
    page.elements["button"] = Node(1, "root", "session")
    browser.pages[page.target] = page
    backend = CdpBrowserBackend(browser, page)

    async def send(method, params, session):
        if method == event_stage:
            page.invalidate(None if invalidated_frame is None else {invalidated_frame})
        if method == "DOM.resolveNode":
            return {"object": {"objectId": "button"}}
        if method == "Runtime.callFunctionOn":
            return {"result": {"value": True}}
        return {}

    browser.client.send_raw.side_effect = send
    condition = ElementCondition(kind="element", target=Ref(kind="ref", ref="button"))
    if invalidated_frame == "unrelated":
        result = await backend.wait(condition, revision="observed", timeout=0.2)
        assert '"verification": "passed"' in result
    else:
        with pytest.raises(BrowserError, match="expired"):
            await backend.wait(condition, revision="observed", timeout=0.2)
    assert page.epoch == 1


@pytest.mark.parametrize("failure", ["start", "capture", "cancel", "stop"])
async def test_capture_stops_own_screencast_on_failure(browser, failure):
    from a13n_harness.capabilities.browser.visual import capture

    page = Page("owned", "session")
    viewport = {"pageX": 0, "pageY": 0, "clientWidth": 100, "clientHeight": 100, "scale": 1}
    capture_started = asyncio.Event()

    async def send(method, params, session):
        assert session == "session"
        if method == "Page.getLayoutMetrics":
            return {"cssVisualViewport": viewport}
        if method == "Page.startScreencast" and failure == "start":
            raise RuntimeError("start failed")
        if method == "Page.captureScreenshot":
            capture_started.set()
            if failure == "capture":
                raise RuntimeError("capture failed")
            if failure == "cancel":
                await asyncio.Event().wait()
            return {"data": "/9j/2Q=="}
        if method == "Page.stopScreencast" and failure == "stop":
            raise RuntimeError("stop failed")
        return {}

    browser.client.send_raw.side_effect = send
    if failure == "cancel":
        task = asyncio.create_task(capture(browser, page))
        await capture_started.wait()
        task.cancel()
        with pytest.raises(asyncio.CancelledError):
            await task
    else:
        with pytest.raises(BrowserError):
            await capture(browser, page)
    assert browser.client.send_raw.call_args_list[-1].args == ("Page.stopScreencast", {}, "session")
    assert page.visual is None


async def test_resize_corrects_delayed_window_manager_decorations(browser):
    page = Page("page", "session")
    bounds = {"windowState": "maximized", "width": 1280, "height": 880}
    decoration = {"width": 0, "height": 80}
    sizes = []

    async def set_bounds(identity, values):
        bounds.update(values)
        if "width" in values:
            sizes.append((values["width"], values["height"]))
            # The WM applies borders only after the first resize from maximized.
            decoration.update(width=8, height=84)

    browser.window = AsyncMock(side_effect=lambda page: {"windowId": 1, "bounds": dict(bounds)})
    browser.window_bounds = AsyncMock(side_effect=set_bounds)
    browser.viewport = AsyncMock(
        side_effect=lambda page: BrowserSize(
            width=bounds["width"] - decoration["width"],
            height=bounds["height"] - decoration["height"],
        )
    )
    await browser.resize_window(page, 768, 1024)
    assert sizes == [(768, 1104), (776, 1108)]
    assert await browser.viewport(page) == BrowserSize(width=768, height=1024)


async def test_resize_prepares_screen_before_setting_window_bounds(browser):
    page = Page("page", "session")
    bounds = {"windowState": "normal", "width": 1288, "height": 891}
    screen = dict(width=1288, height=891)

    async def prepare(width, height):
        screen.update(width=width + 1, height=height + 1)

    async def set_bounds(identity, values):
        if "width" in values:
            assert values["width"] < screen["width"]
            assert values["height"] < screen["height"]
        bounds.update(values)

    browser.window = AsyncMock(side_effect=lambda page: {"windowId": 1, "bounds": dict(bounds)})
    browser.window_bounds = AsyncMock(side_effect=set_bounds)
    browser.viewport = AsyncMock(
        side_effect=lambda page: BrowserSize(width=bounds["width"] - 8, height=bounds["height"] - 91)
    )
    await browser.resize_window(page, 768, 1024, prepare_bounds=prepare)
    assert await browser.viewport(page) == BrowserSize(width=768, height=1024)


@pytest.mark.parametrize("actual_width", [500, 389])
async def test_resize_reports_settled_native_clamp(browser, actual_width):
    page = Page("page", "session")
    browser.window = AsyncMock(return_value={"windowId": 1, "bounds": {"width": actual_width + 8, "height": 935}})
    browser.window_bounds = AsyncMock()
    actual = BrowserSize(width=actual_width, height=844)
    browser.viewport = AsyncMock(return_value=actual)
    assert await browser.resize_window(page, 390, 844) == actual
    assert browser.window_bounds.await_count >= 4


@pytest.mark.parametrize("state", ["maximized", "fullscreen"])
async def test_resize_restores_window_after_screen_change(browser, state):
    page = Page("page", "session")
    bounds = {"windowState": state, "width": 1288, "height": 891}
    prepares = 0
    restores = 0

    async def prepare(width, height):
        nonlocal prepares
        prepares += 1
        if prepares == 1:
            # A delayed WM reaction to RandR overtakes the initial restore.
            bounds["windowState"] = state

    async def set_bounds(identity, values):
        nonlocal restores
        if "windowState" in values:
            restores += 1
            bounds.update(values)
        elif bounds["windowState"] == "normal":
            bounds.update(values)

    browser.window = AsyncMock(side_effect=lambda page: {"windowId": 1, "bounds": dict(bounds)})
    browser.window_bounds = AsyncMock(side_effect=set_bounds)
    browser.viewport = AsyncMock(
        side_effect=lambda page: BrowserSize(width=bounds["width"] - 8, height=bounds["height"] - 91)
    )
    await browser.resize_window(page, 768, 1024, prepare_bounds=prepare)
    assert restores >= 2
    assert await browser.viewport(page) == BrowserSize(width=768, height=1024)


@pytest.mark.parametrize("code", [-32601, -32602])
async def test_native_chord_retains_uncertainty_after_an_accepted_modifier(browser, code):
    import json

    page = Page("page", "session")

    async def send(method, params, session):
        if params.get("type") == "keyDown":
            raise RuntimeError({"code": code, "message": "Rejected main key"})
        return {}

    browser.client.send_raw.side_effect = send
    result = json.loads(await interact(browser, page, Press(kind="press", key="Control+A")))
    assert result["dispatch"] == "unknown"
    events = [call.args[1] for call in browser.client.send_raw.await_args_list]
    assert [(event["type"], event["key"]) for event in events] == [
        ("rawKeyDown", "Control"),
        ("keyDown", "A"),
        ("keyUp", "A"),
        ("keyUp", "Control"),
    ]


async def test_detach_preserves_scope_downloads_and_ignores_superseded_session_events(browser):
    from unittest.mock import call

    from a13n_harness.capabilities.browser.cdp import Frame, Node

    page = Page("one", "first", revision="observed")
    browser.pages[page.target] = page
    browser.attach_locks[page.target] = asyncio.Lock()
    scope = CdpBrowserBackend(browser, page)
    child = Frame("iframe", "old-frame", parent="one")
    page.frames[child.identity] = child
    page.frame_parents[child.identity] = page.target
    page.frame_sessions[child.identity] = child.session
    page.elements["ref"] = Node(1, child.identity, child.session)
    page.dialog = {"session": child.session}
    page.dialog_opened.set()
    page.deferred_objects.append((child, "object"))
    browser.download_records["file"] = {"page": page.target, "state": "completed"}
    browser.download_omitted[page.target] = 2

    async def send(method, params, session):
        if method == "Target.attachToTarget":
            return {"sessionId": "replacement"}
        if method == "Target.detachFromTarget" and params["sessionId"] == child.session:
            raise RuntimeError({"code": -32602, "message": "No session with given id"})
        return {}

    browser.client.send_raw.side_effect = send
    await browser.detach_all_pages()
    assert browser.client.send_raw.await_args_list == [
        call("Target.detachFromTarget", {"sessionId": child.session}, None),
        call("Target.detachFromTarget", {"sessionId": page.session}, None),
    ]
    assert not browser.pages
    assert page.requires_observation and not page.elements and not page.revision and not page.dialog
    assert not page.dialog_opened.is_set() and not page.deferred_objects
    assert not page.frames and not page.frame_sessions and not page.frame_parents
    assert scope in browser.scopes and browser.owners == {page.target: scope}
    assert scope.selected_target == page.target and scope.targets == {page.target}
    assert browser.download_records["file"]["page"] == page.target
    assert browser.download_omitted[page.target] == 2 and page.target in scope._download_targets

    new = await browser.attach(page.target)
    new.frame_sessions[child.identity] = "new-frame"
    new.frame_parents[child.identity] = page.target
    browser._detached({"sessionId": page.session, "targetId": page.target}, None)
    browser._detached({"sessionId": child.session, "targetId": child.identity}, None)
    assert scope.page is new and new.frame_sessions[child.identity] == "new-frame"
    browser._detached({"sessionId": "new-frame"}, None)
    assert scope.page is new and not new.frame_sessions and child.identity not in new.frame_parents
    browser._detached({"sessionId": new.session}, None)
    assert not browser.pages and scope.selected_target == page.target


async def test_attach_enable_timeout_scopes_to_page_enable_and_surfaces_detach_failures(browser):
    async def slow_attach(method, params, session):
        if method == "Target.attachToTarget":
            await asyncio.sleep(0.03)
            return {"sessionId": "slow-session"}
        return {}

    browser.client.send_raw.side_effect = slow_attach
    page = await browser.attach("slow", enable_timeout=0.01)
    assert browser.pages["slow"] is page and page.session == "slow-session"
    browser.attach_locks.pop("slow")
    await browser.detach_page("slow")
    assert "slow" not in browser.pages

    async def blocked_enable(method, params, session):
        if method == "Target.attachToTarget":
            return {"sessionId": "dialog-session"}
        if method == "Page.enable":
            await asyncio.Future()
        return {}

    browser.client.send_raw.reset_mock()
    browser.client.send_raw.side_effect = blocked_enable
    with pytest.raises(TimeoutError):
        await browser.attach("dialog", enable_timeout=0.01)
    assert "dialog" not in browser.pages
    browser.client.send_raw.assert_any_await("Target.detachFromTarget", {"sessionId": "dialog-session"}, None)

    async def broken_detach(method, params, session):
        if method == "Target.attachToTarget":
            return {"sessionId": "leaked-session"}
        if method == "Page.enable":
            await asyncio.Future()
        if method == "Target.detachFromTarget":
            raise RuntimeError("transport failed")
        return {}

    browser.client.send_raw.side_effect = broken_detach
    with pytest.raises(BrowserError):
        await browser.attach("broken", enable_timeout=0.01)
    assert "broken" not in browser.pages
    assert browser.orphaned_sessions == {"broken": {"leaked-session"}}

    browser.client.send_raw.reset_mock()
    browser.client.send_raw.side_effect = None
    browser.client.send_raw.return_value = {}
    await browser.detach_all_pages()
    browser.client.send_raw.assert_awaited_once_with("Target.detachFromTarget", {"sessionId": "leaked-session"}, None)
    assert not browser.orphaned_sessions


async def test_selected_page_reattach_timeout_reports_dialog_guidance(browser, monkeypatch):
    page = Page("one", "session-1")
    browser.pages[page.target] = page
    scope = CdpBrowserBackend(browser, page)
    browser.pages.clear()

    async def timeout_attach(target, url="about:blank", *, enable_timeout=None):
        assert enable_timeout is not None and enable_timeout > 0
        raise TimeoutError

    monkeypatch.setattr(browser, "attach", timeout_attach)
    with pytest.raises(BrowserError, match="modal JavaScript dialog"):
        await scope._selected_page()


@pytest.mark.parametrize("offset", [0, 1])
async def test_observation_budget_keeps_progress_and_ref_with_an_oversized_first_row(browser, monkeypatch, offset):
    from a13n_harness.capabilities.browser import BrowserQuery
    from a13n_harness.capabilities.browser.cdp import Frame
    from a13n_harness.capabilities.browser.snapshot import Row

    long_url = "data:text/html," + "x" * 30000 + "\nnot a frame"
    page = Page("one", "session", url=long_url)
    root = Frame("root", page.session, url=long_url)
    child = Frame("child", page.session, parent=root.identity, url=long_url)
    frames = (root, child)
    rows = [(child, Row(n + 1, "button", f"Choice {n}", 0, " " + "x" * 30000)) for n in range(3)]
    monkeypatch.setattr(browser, "semantic", AsyncMock(return_value=(frames, rows)))
    monkeypatch.setattr(browser, "viewport", AsyncMock(return_value=BrowserSize(width=800, height=600)))
    observation = await browser.observe(page, BrowserQuery(offset=offset, limit=1000))
    assert len(observation.text) <= 24000
    url, frame, choice, footer = observation.text.split("\n")
    assert url.startswith("URL: data:") and frame.startswith("Frame 1: data:")
    assert url.endswith("…") and frame.endswith("…")
    assert choice.startswith(f'button: "Choice {offset}"') and choice.endswith("…")
    assert len(observation.elements) == 1 and observation.elements[0].line == 2
    assert page.elements[observation.elements[0].target].backend == offset + 1
    assert f"Rows: 1 of 3; offset={offset}." in footer and f"offset={offset + 1}," in footer


async def test_observation_budget_counts_all_frame_headers_and_footer(browser, monkeypatch):
    from a13n_harness.capabilities.browser import BrowserQuery
    from a13n_harness.capabilities.browser.cdp import Frame
    from a13n_harness.capabilities.browser.snapshot import Row

    page = Page("one", "session")
    frames = tuple(Frame(f"frame-{n}", page.session, url="data:text/html," + "a" * 4000) for n in range(32))
    rows = [(frame, Row(n + 1, "button", f"Choice {n}", 0)) for n, frame in enumerate(frames)]
    monkeypatch.setattr(browser, "semantic", AsyncMock(return_value=(frames, rows)))
    monkeypatch.setattr(browser, "viewport", AsyncMock(return_value=BrowserSize(width=800, height=600)))
    offset, observed = 0, []
    while offset < len(rows):
        obs = await browser.observe(page, BrowserQuery(offset=offset))
        assert len(obs.text) < 24000
        assert "Frame coverage is limited to 32 documents." in obs.text
        for item in obs.elements:
            assert obs.text.split("\n")[item.line - 1].startswith(f"Frame {len(observed)}:")
            observed.append(item.description)
        assert obs.elements
        offset += len(obs.elements)
    assert observed == [f"Choice {i}" for i in range(32)]


def test_snapshot_display_is_single_line_bounded_and_hidden_fallback_is_file_only():
    from a13n_harness.capabilities.browser.snapshot import Document, DomNode, rows

    breaks = "\r\n\u2028\u2029\u0085"
    kinds = Document(
        {
            1: DomNode(1, 0, "input", {"type": "file", "aria-label": "Upload"}),
            2: DomNode(2, 0, "input", {"type": "text", "aria-label": "Do not expose"}),
            3: DomNode(
                3, 0, "div", {"role": breaks + "r" * 50000, "type": breaks + "t" * 50000}, clickable=True, rendered=True
            ),
            4: DomNode(4, 0, "button", {"placeholder": breaks + "p" * 2000}, rendered=True),
        }
    )
    tree = [
        {"nodeId": "one", "backendDOMNodeId": 1, "role": {"value": "button"}, "ignored": True},
        {
            "nodeId": "four",
            "backendDOMNodeId": 4,
            "role": {"value": "role" + breaks},
            "name": {"value": "name" + breaks},
            "value": {"value": "value" + breaks},
        },
    ]
    decoded = rows(tree, kinds)
    assert [row.backend for row in decoded] == [4, 1, 3]
    assert "hidden=true upload-only" in decoded[1].text()
    assert all(len(row.text().splitlines()) == 1 for row in decoded)
    assert "name\\r\\n\\u2028\\u2029\\u0085" in decoded[0].text()
    assert len(decoded[2].text()) < 430 and "…" in decoded[2].text()


@pytest.mark.parametrize(
    "operation",
    ["resolve", "fill", "focus", "select", "scroll", "upload", "releaseObject", "visual", "visual-after-first-click"],
)
async def test_each_action_yields_to_a_modal_and_does_not_replay(browser, operation):
    import json

    from a13n_harness.capabilities.browser.actions import Fill, Scroll, Select, Visual
    from a13n_harness.capabilities.browser.cdp import Frame, Node
    from a13n_harness.capabilities.browser.visual import View

    page = Page("one", "session", revision="observed")
    frame = Frame("root", page.session)
    page.frames[frame.identity] = frame
    page.elements["ref"] = Node(1, frame.identity, frame.session)
    browser.pages[page.target] = page
    viewport = {"pageX": 0, "pageY": 0, "clientWidth": 100, "clientHeight": 100}
    page.visual = View("shot", page.visual_epoch, viewport, {"x": 0, "y": 0, "width": 100, "height": 100})
    unblock = asyncio.Event()
    interrupted = 0
    inserted = False
    metric_calls = 0
    hover_sent = False

    async def send(method, params, session):
        nonlocal inserted, interrupted, metric_calls, hover_sent
        if method == "Page.handleJavaScriptDialog":
            browser._dialog_closed({}, session)
            unblock.set()
            return {}
        if method == "Input.insertText":
            inserted = True
        if method == "Page.getLayoutMetrics":
            metric_calls += 1
        if method == "Input.dispatchMouseEvent" and params.get("type") == "mouseMoved":
            hover_sent = True
        function = params.get("functionDeclaration", "")
        triggers = {
            "resolve": method == "DOM.resolveNode",
            "fill": method == "Input.insertText",
            "focus": "this.focus(" in function,
            "select": "function(values,by)" in function,
            "scroll": method == "Runtime.evaluate" and "scrollBy" in params.get("expression", ""),
            "upload": method == "DOM.setFileInputFiles",
            "releaseObject": method == "Runtime.releaseObject" and inserted,
            "visual": method == "Page.getLayoutMetrics" and metric_calls == 2 and hover_sent,
            "visual-after-first-click": method == "Page.getLayoutMetrics" and metric_calls == 3 and hover_sent,
        }
        if triggers[operation]:
            interrupted += 1
            browser._dialog_opened({"type": "alert", "message": operation}, session)
            await unblock.wait()
        if method == "DOM.resolveNode":
            return {"object": {"objectId": "field"}}
        if method == "Page.getLayoutMetrics":
            return {"cssVisualViewport": viewport}
        if method == "Runtime.callFunctionOn":
            value = (
                "text"
                if "createElement('input')" in function
                else ({"multiple": False} if "this.webkitdirectory" in function else True)
            )
            return {"result": {"value": value}}
        return {}

    browser.client.send_raw.side_effect = send
    target = Ref(kind="ref", ref="ref")
    async with asyncio.timeout(2):
        if operation == "upload":
            raw = await browser.upload(page, "ref", ("/test.txt",), revision="observed")
        else:
            action = {
                "select": Select(kind="select", target=target, values=["B"]),
                "scroll": Scroll(kind="scroll"),
                **{
                    kind: Click(kind="click", count=2, target=Visual(kind="visual", screenshot="shot", x=0.5, y=0.5))
                    for kind in ("visual", "visual-after-first-click")
                },
            }.get(operation, Fill(kind="fill", target=target, text="value"))
            raw = await interact(browser, page, action, revision="observed")
        try:
            report = json.loads(raw)
            assert report["dialog_pending"] and report["verification"] == "unverified", report
            assert report["dispatch"] == ("not_dispatched" if operation in {"focus", "resolve"} else "dispatched"), (
                report
            )
            assert not {"before", "after", "moved"} & report.keys()
            assert len(browser.tasks) == 1 and interrupted == 1
            assert page.visual is None
        finally:
            await browser.dialog(page, "accept")
            await asyncio.gather(*browser.tasks)
    assert interrupted == 1
    if operation == "resolve":
        browser.client.send_raw.assert_any_await("Runtime.releaseObject", {"objectId": "field"}, page.session)
    if operation.startswith("visual"):
        assert metric_calls == (2 if operation == "visual" else 3)
        events = [
            call.args[1]["type"]
            for call in browser.client.send_raw.await_args_list
            if call.args[0] == "Input.dispatchMouseEvent"
        ]
        assert events == (["mouseMoved"] if operation == "visual" else ["mouseMoved", "mousePressed", "mouseReleased"])


@pytest.mark.parametrize("action_kind", ["type", "click"])
@pytest.mark.parametrize("failure", ["second_mutation", "readback"])
async def test_action_preserves_partial_dispatch_uncertainty_but_not_readback_uncertainty(
    browser, monkeypatch, action_kind, failure
):
    import json

    from a13n_harness.capabilities.browser import interaction
    from a13n_harness.capabilities.browser.actions import TypeText
    from a13n_harness.capabilities.browser.cdp import Frame, Node

    page = Page("one", "session", revision="observed")
    page.frames["root"] = Frame("root", page.session)
    page.elements["ref"] = Node(1, "root", page.session)
    error = BrowserError("transport failed", dispatch="unknown")
    mutate = AsyncMock(side_effect=[None, error if failure == "second_mutation" else None])
    readback = AsyncMock(side_effect=error)
    monkeypatch.setattr(interaction, "focus", AsyncMock())
    monkeypatch.setattr(interaction, "press", mutate)
    monkeypatch.setattr(interaction, "state", readback)
    monkeypatch.setattr(browser, "element", mutate)
    target = Ref(kind="ref", ref="ref")
    action = (
        TypeText(kind="type", target=target, text="ab")
        if action_kind == "type"
        else Click(kind="click", target=target, count=2)
    )
    result = json.loads(await interact(browser, page, action, revision="observed"))
    assert result["verification"] == "unverified" and result["error"] == "transport failed"
    assert result["dispatch"] == ("unknown" if failure == "second_mutation" else "dispatched")
    assert mutate.await_count == 2 and readback.await_count == int(failure == "readback")


@pytest.mark.parametrize(
    ("y", "before", "after", "expected"),
    [
        (10, [0, 0], [0, 10], "passed"),
        (10, [0, 0], [0, 0], "failed"),
        (0, [0, 0], [0, 0], "passed"),
        (10, None, None, "unverified"),
    ],
)
async def test_scroll_projects_actual_measurements(browser, y, before, after, expected):
    import json

    from a13n_harness.capabilities.browser.actions import Scroll

    page = Page("one", "session")
    outcome = None if before is None else {"before": before, "after": after}
    browser.client.send_raw.return_value = {"result": {"value": outcome}}
    result = json.loads(await interact(browser, page, Scroll(kind="scroll", y=y)))
    assert result["dispatch"] == "dispatched" and result["verification"] == expected
    if outcome is None:
        assert not {"before", "after", "moved"} & result.keys()
    else:
        assert result["before"] == before and result["after"] == after and result["moved"] is (before != after)


@pytest.mark.parametrize(
    ("before", "after", "desired", "dispatch", "verification"),
    [
        (None, None, True, "not_dispatched", "unverified"),
        ("mixed", {"connected": True, "checked": False}, False, "dispatched", "passed"),
        (False, {"connected": False, "checked": True}, True, "dispatched", "unverified"),
    ],
)
async def test_check_dispatches_only_for_checkable_state_and_verifies_connected_readback(
    browser,
    monkeypatch,
    before,
    after,
    desired,
    dispatch,
    verification,
):
    import json

    from a13n_harness.capabilities.browser import interaction
    from a13n_harness.capabilities.browser.actions import Check
    from a13n_harness.capabilities.browser.cdp import Frame, Node

    page = Page("one", "session", revision="observed")
    page.frames["root"] = Frame("root", page.session)
    page.elements["ref"] = Node(1, "root", page.session)
    state = {
        "connected": True,
        "checked": before,
        "disabled": False,
        "readonly": False,
        "type": "button" if before is None else "checkbox",
    }
    monkeypatch.setattr(interaction, "state", AsyncMock(side_effect=[state, after]))
    pointer = AsyncMock()
    monkeypatch.setattr(browser, "element", pointer)
    result = json.loads(
        await interact(
            browser,
            page,
            Check(kind="check", target=Ref(kind="ref", ref="ref"), checked=desired),
            revision="observed",
        )
    )
    assert (result["dispatch"], result["verification"]) == (dispatch, verification), result
    assert pointer.await_count == int(dispatch == "dispatched")


@pytest.mark.parametrize(
    ("selected_labels", "connected", "verification"),
    [(["First"], True, "failed"), (["Second", "Second"], True, "failed"), (["Second"], False, "unverified")],
)
async def test_select_checks_exact_label_counts_and_connectivity(browser, selected_labels, connected, verification):
    import json

    from a13n_harness.capabilities.browser.actions import Select
    from a13n_harness.capabilities.browser.cdp import Frame, Node

    page = Page("one", "session", revision="observed")
    page.frames["root"] = Frame("root", page.session)
    page.elements["ref"] = Node(1, "root", page.session)
    calls = []

    async def send(method, params, _session):
        if method == "DOM.resolveNode":
            return {"object": {"objectId": "node"}}
        if method != "Runtime.callFunctionOn":
            return {}
        args = [arg["value"] for arg in params["arguments"]]
        calls.append(args)
        value = (
            {"values": ["shared"]}
            if len(calls) == 1
            else {
                "connected": connected,
                "selected": ["shared"] * len(selected_labels),
                "selectedLabels": selected_labels,
            }
        )
        return {"result": {"value": value}}

    browser.client.send_raw.side_effect = send
    action = Select(kind="select", target=Ref(kind="ref", ref="ref"), values=["Second"], by="label")
    result = json.loads(await interact(browser, page, action, revision="observed"))
    assert (result["dispatch"], result["verification"]) == ("dispatched", verification), result
    assert calls == [[["Second"], "label"], [None, "label"]]


@pytest.mark.parametrize("kind", ["press", "type"])
async def test_keyboard_focus_revalidates_after_releasing_the_node(browser, kind):
    import json

    from a13n_harness.capabilities.browser.actions import TypeText
    from a13n_harness.capabilities.browser.cdp import Frame, Node

    page = Page("one", "session", revision="observed")
    page.frames["root"] = Frame("root", page.session)
    page.elements["ref"] = Node(1, "root", page.session)
    browser.pages[page.target] = page
    releases = 0
    events = []

    async def send(method, params, session):
        nonlocal releases
        if method == "DOM.resolveNode":
            return {"object": {"objectId": "old-field"}}
        if method == "Runtime.callFunctionOn":
            return {"result": {"value": True}}
        if method == "Runtime.releaseObject":
            releases += 1
            if releases == 2:
                browser._navigated({"frame": {"id": "root", "url": "https://example.test/new"}}, session)
        if method == "Input.dispatchKeyEvent":
            events.append((params["type"], params["key"]))
        return {}

    browser.client.send_raw.side_effect = send
    target = Ref(kind="ref", ref="ref")
    action = (
        Press(kind="press", target=target, key="Control+a")
        if kind == "press"
        else TypeText(kind="type", target=target, text="abc")
    )
    result = json.loads(await interact(browser, page, action, revision="observed"))
    assert result["dispatch"] == ("dispatched" if kind == "press" else "not_dispatched"), result
    assert result["navigated"] is True and "expired" in result["error"]
    assert events == ([("rawKeyDown", "Control"), ("keyUp", "Control")] if kind == "press" else [])


async def test_modifier_focus_change_reports_partial_dispatch_without_dialog(browser):
    import json

    from a13n_harness.capabilities.browser.cdp import Frame, Node

    page = Page("one", "session", revision="observed")
    page.frames["root"] = Frame("root", page.session)
    page.elements["ref"] = Node(1, "root", page.session)
    focused = True
    events = []

    async def send(method, params, _session):
        nonlocal focused
        if method == "DOM.resolveNode":
            return {"object": {"objectId": "field"}}
        if method == "Runtime.callFunctionOn":
            return {"result": {"value": focused}}
        if method == "Input.dispatchKeyEvent":
            event = (params["type"], params["key"])
            events.append(event)
            if event == ("rawKeyDown", "Shift"):
                focused = False
        return {}

    browser.client.send_raw.side_effect = send
    action = Press(kind="press", target=Ref(kind="ref", ref="ref"), key="Shift+Tab")
    result = json.loads(await interact(browser, page, action, revision="observed"))
    assert result["dispatch"] == "dispatched" and result["verification"] == "unverified", result
    assert result["dialog_pending"] is False
    assert events == [("rawKeyDown", "Shift"), ("keyUp", "Shift")]


@pytest.mark.parametrize("outcome", ["unknown", "acknowledged", "cancelled"])
async def test_release_object_after_disconnect_preserves_fill_outcome(browser, outcome):
    import json

    from a13n_harness.capabilities.browser.actions import Fill
    from a13n_harness.capabilities.browser.cdp import Frame, Node

    page = Page("one", "session", revision="observed")
    page.frames["root"] = Frame("root", page.session)
    page.elements["ref"] = Node(1, "root", page.session)
    entered = asyncio.Event()

    async def send(method, params, _session):
        if method == "DOM.resolveNode":
            return {"object": {"objectId": "field"}}
        if method == "Runtime.callFunctionOn":
            value = "text" if "createElement('input')" in params["functionDeclaration"] else True
            return {"result": {"value": value}}
        if method == "Input.insertText":
            try:
                if outcome == "unknown":
                    raise ConnectionError("CDP write interrupted")
                if outcome == "cancelled":
                    entered.set()
                    await asyncio.Event().wait()
            finally:
                browser.disconnected = True
        return {}

    browser.client.send_raw.side_effect = send
    action = Fill(kind="fill", target=Ref(kind="ref", ref="ref"), text="once")
    async with asyncio.timeout(2):
        if outcome == "cancelled":
            task = asyncio.create_task(interact(browser, page, action, revision="observed"))
            await entered.wait()
            task.cancel("stop fill")
            with pytest.raises(asyncio.CancelledError, match="stop fill"):
                await task
        else:
            result = json.loads(await interact(browser, page, action, revision="observed"))
            assert result["verification"] == "unverified"
            assert result["dispatch"] == ("unknown" if outcome == "unknown" else "dispatched"), result
    assert sum(call.args[0] == "Input.insertText" for call in browser.client.send_raw.await_args_list) == 1


async def test_cancel_during_key_up_still_releases_modifiers(browser):
    page = Page("one", "session")
    first_release = asyncio.Event()
    events = []

    async def send(_method, params, _session):
        event = (params["type"], params["key"], params["modifiers"])
        events.append(event)
        if event[:2] == ("keyUp", "a"):
            first_release.set()
            await asyncio.Event().wait()
        return {}

    browser.client.send_raw.side_effect = send
    async with asyncio.timeout(2):
        task = asyncio.create_task(interact(browser, page, Press(kind="press", key="Control+a")))
        await first_release.wait()
        task.cancel("stop during keyUp")
        with pytest.raises(asyncio.CancelledError, match="stop during keyUp"):
            await task
    assert events == [
        ("rawKeyDown", "Control", 2),
        ("keyDown", "a", 2),
        ("keyUp", "a", 2),
        ("keyUp", "Control", 0),
    ]


async def test_observe_bounds_pending_dialog_but_inspect_keeps_full_text(browser):
    import json

    page = Page("one", "session")
    browser.pages[page.target] = page
    message = "Example\u2028notice\n" + "x" * 27000
    prompt = "p" * 8000
    browser._dialog_opened({"type": "prompt", "message": message, "defaultPrompt": prompt}, page.session)
    report = await browser.observe(page)
    assert len(report.text) <= 24000 and len(report.text.splitlines()) == 1
    assert r"Example\u2028notice\n" in report.text
    assert "…" in report.text and "browser_dialog operation with action='inspect'" in report.text
    assert report.elements == ()
    full = await browser.dialog(page, "inspect")
    assert json.loads(full.removeprefix("JavaScript dialog: ")) == {
        "type": "prompt",
        "message": message,
        "defaultPrompt": prompt,
    }
    browser.client.send_raw.assert_not_awaited()


async def test_grouped_cdp_responses_use_dialog_and_upload_operation_ids(browser):
    import json

    from a13n_harness import AgentSpec, HarnessBuilder
    from a13n_harness.capabilities import ToolSearchPlan, ToolSearchSelection
    from pydantic_ai.messages import ToolReturnPart
    from pydantic_ai.models.function import DeltaToolCall, FunctionModel

    page = Page("one", "session")
    browser.pages[page.target] = page

    async def send(method, params, _session):
        if method == "Target.getTargets":
            return {"targetInfos": []}
        if method == "Page.getFrameTree":
            return {"frameTree": {"frame": {"id": "root", "url": page.url}}}
        if method == "DOMSnapshot.captureSnapshot":
            return {"strings": [], "documents": []}
        if method == "Accessibility.getFullAXTree":
            return {"nodes": [{"role": {"value": "button"}, "name": {"value": "Attach"}, "backendDOMNodeId": 11}]}
        if method == "DOM.resolveNode":
            return {"object": {"objectId": "field"}}
        if method == "Runtime.callFunctionOn" and "this.type==='file'" in params["functionDeclaration"]:
            return {"result": {"value": "file"}}
        return {}

    browser.client.send_raw.side_effect = send
    step = 0
    responses = []

    async def model(messages, info):
        nonlocal step
        assert not {"browser_observe", "browser_dialog", "browser_files"} & {tool.name for tool in info.function_tools}
        step += 1
        tool, arguments = "browser_observe", {}
        if step > 1:
            [returned] = [part for part in messages[-1].parts if isinstance(part, ToolReturnPart)]
            responses.append(returned.content)
        if step == 2:
            tool = "browser_act"
            arguments = {"action": {"kind": "fill", "target": {"kind": "ref", "ref": "e1"}, "text": "name"}}
        elif step == 3:
            browser._dialog_opened({"type": "alert", "message": "Example notice"}, page.session)
        elif step == 4:
            yield "done"
            return
        yield {
            0: DeltaToolCall(
                name="call_tool",
                json_args=json.dumps({"group": "web", "tool": tool, "arguments": arguments}),
                tool_call_id=f"step-{step}",
            )
        }

    capability = BrowserUseCapability(CdpBrowserBackend(browser, page))
    executable = HarnessBuilder().build(
        AgentSpec(),
        model=FunctionModel(stream_function=model),
        output_type=str,
        capabilities=(capability,),
        tool_search=ToolSearchPlan(groups={"web": ToolSearchSelection("Browser", capabilities=(capability,))}),
    )
    result = await executable.run("Observe the file input and dialog")
    assert result.output_or_raise() == "done"
    observation, upload_hint, dialog_hint = responses
    assert "[e1]" in observation
    assert "browser_files operation with action='upload'" in upload_hint
    assert "browser_files(" not in upload_hint
    assert "browser_dialog operation with action='inspect'" in dialog_hint
    assert "browser_dialog(" not in dialog_hint


@pytest.mark.parametrize(("limit", "expected"), [(-1, ""), (0, ""), (1, "…")])
def test_snapshot_excerpt_respects_small_limits(limit, expected):
    from a13n_harness.capabilities.browser.snapshot import excerpt

    assert excerpt("long", limit) == expected
