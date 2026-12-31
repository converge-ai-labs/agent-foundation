"""Browser tools use the existing CodeAct catalog and final tool dispatcher."""

import asyncio
import json
from io import BytesIO
from unittest.mock import AsyncMock

import pytest
from a13n_harness import RunBindings
from a13n_harness.capabilities import BrowserUseCapability
from a13n_harness.capabilities.browser import (
    BrowserBackend,
    BrowserElement,
    BrowserError,
    BrowserHumanControl,
    BrowserObservation,
    BrowserScreenshot,
    BrowserTab,
)
from a13n_harness.capabilities.browser.scope import CdpBrowserBackend
from a13n_harness.environment import EnvironmentFileRef
from a13n_harness.tools import ToolPermissions, ToolPermissionsCapability
from a13n_harness.tools._output import tool_execution_value
from PIL import Image
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.messages import BinaryContent, ToolReturnPart

from .test_browser_scope import scoped_browser as scoped_browser
from .test_codeact import _control_runner_timeout
from .test_codeact_state import _code, _run

pytestmark = pytest.mark.anyio
BROWSER_KEYS = ("observe", "read", "navigate", "act", "wait", "tabs", "dialog", "files", "screenshot", "js", "cdp")


@pytest.fixture
def backend():
    backend = AsyncMock(spec=BrowserBackend)
    backend.observe.return_value = BrowserObservation(
        "Page", "revision-a", (BrowserElement("opaque-button", "button Continue"),)
    )
    backend.interact.return_value = "Clicked"
    backend.navigate.return_value = '{"dispatch":"dispatched","verification":"passed"}'
    backend.read.return_value = '{"items":["Alpha","Beta"]}'
    backend.tabs.return_value = (BrowserTab("page-a", "Page A", "about:blank", True),)
    backend.wait.return_value = '{"verification":"passed"}'
    backend.dialog.return_value = "No dialog"
    backend.js.return_value = {"items": ["Alpha", "Beta"]}
    backend.cdp.return_value = {"nodes": []}
    backend.downloads.return_value = '{"downloads":[]}'
    image = BytesIO()
    Image.new("RGB", (8, 8), "red").save(image, format="JPEG")
    backend.screenshot.return_value = BrowserScreenshot(image.getvalue(), "opaque-screenshot", 800, 600)
    return backend


def value(part):
    assert isinstance(part, ToolReturnPart)
    return tool_execution_value(part.content, part.metadata)


@pytest.mark.parametrize("embedded", [False, True])
async def test_all_browser_tools_enter_catalog_and_dispatch_through_hooks(backend, embedded):
    executions = []

    class Hooks(AbstractCapability):
        async def before_tool_execute(self, ctx, *, call, tool_def, args):
            executions.append(call.tool_name)
            return args

    _, seen, contexts = await _run(
        [
            _code("""
import json
await browser_tabs()
await browser_navigate(url='https://example.test')
await browser_observe()
await browser_act(action={'kind':'click','target':{'kind':'ref','ref':'e1'}})
await browser_wait(condition={'kind':'text','text':'done'})
read = json.loads(await browser_read(kind='links'))
await browser_dialog()
await browser_files()
shot = await browser_screenshot()
await browser_js(expression='document.title')
await browser_cdp(method='Accessibility.getFullAXTree', params={})
{'count': len(read['items']), 'shot': shot['screenshot']}
""")
        ],
        capabilities=(BrowserUseCapability(backend if embedded else None), Hooks()),
        bindings=RunBindings.embedded(browser_backend=None if embedded else backend),
    )
    assert all(f"`browser_{key}`" in contexts[0] for key in BROWSER_KEYS)
    assert value(seen[0]) == {"count": 2, "shot": "s1"}
    assert executions == [
        "run_code",
        "browser_tabs",
        "browser_navigate",
        "browser_observe",
        "browser_act",
        "browser_wait",
        "browser_read",
        "browser_dialog",
        "browser_files",
        "browser_screenshot",
        "browser_js",
        "browser_cdp",
    ]
    assert backend.interact.call_args.kwargs["revision"] == "revision-a"
    assert backend.interact.call_args.args[0].target.ref == "opaque-button"


async def test_direct_and_codeact_calls_share_refs_and_navigation_invalidation(backend):
    _, seen, _ = await _run(
        [
            ("browser_observe", {}),
            _code("await browser_act(action={'kind':'click','target':{'kind':'ref','ref':'e1'}})"),
            ("browser_navigate", {"url": "https://example.test"}),
            _code("await browser_act(action={'kind':'click','target':{'kind':'ref','ref':'e1'}})"),
            _code("await browser_observe()"),
            ("browser_act", {"action": {"kind": "click", "target": {"kind": "ref", "ref": "e2"}}}),
        ],
        capabilities=(BrowserUseCapability(),),
        bindings=RunBindings.embedded(browser_backend=backend),
    )
    assert seen[1].outcome == "success"
    assert seen[3].outcome == "success"
    assert json.loads(value(seen[3]))["reason"] == "reference_unavailable"
    assert seen[-1].outcome == "success"
    assert backend.interact.await_count == 2


@pytest.mark.parametrize("enabled", [None, frozenset({"read", "tabs"})])
async def test_catalog_does_not_grant_missing_or_disabled_browser_tools(backend, enabled):
    _, seen, contexts = await _run(
        [_code("await browser_act(action={})")],
        capabilities=() if enabled is None else (BrowserUseCapability(enabled_tools=enabled),),
        bindings=RunBindings.embedded(browser_backend=backend) if enabled is not None else None,
    )
    assert ("`browser_read`" in contexts[0]) is (enabled is not None)
    assert "`browser_act`" not in contexts[0]
    assert seen[0].outcome == "failed"
    backend.interact.assert_not_awaited()


async def test_screenshot_metadata_and_native_image_survive_codeact_and_visual_action(backend):
    _, seen, _ = await _run(
        [
            _code("shot = await browser_screenshot()\nshot"),
            _code(
                "await browser_act(action={'kind':'click','target':{'kind':'visual','screenshot':shot['screenshot'],'x':0.5,'y':0.5}})"
            ),
        ],
        capabilities=(BrowserUseCapability(),),
        bindings=RunBindings.embedded(browser_backend=backend),
    )
    assert value(seen[0]) == {"screenshot": "s1", "width_css": 800, "height_css": 600, "visual_action": True}
    images = [item for item in seen[0].content if isinstance(item, BinaryContent)]
    assert len(images) == 1 and images[0].data == backend.screenshot.return_value.data
    assert seen[0].metadata["a13n.image.geometries"] == {images[0].identifier: "normalized"}
    assert backend.interact.call_args.args[0].target.screenshot == "opaque-screenshot"
    assert seen[1].outcome == "success"


@pytest.mark.parametrize("mode", ["deny", "ask"])
async def test_nested_browser_calls_retain_tool_permissions(backend, mode):
    _, seen, _ = await _run(
        [_code("await browser_navigate(url='https://example.test')")],
        capabilities=(
            BrowserUseCapability(),
            ToolPermissionsCapability(ToolPermissions(default="allow", rules={"browser.navigate": mode})),
        ),
        bindings=RunBindings.embedded(browser_backend=backend),
    )
    assert seen[0].outcome == "failed"
    backend.navigate.assert_not_awaited()


async def test_current_run_backend_overrides_embedded_backend(backend):
    stale = AsyncMock(spec=BrowserBackend)
    _, seen, _ = await _run(
        [_code("await browser_read()")],
        capabilities=(BrowserUseCapability(stale),),
        bindings=RunBindings.embedded(browser_backend=backend),
    )
    assert value(seen[0]) == backend.read.return_value
    stale.read.assert_not_awaited()
    backend.read.assert_awaited_once()


@pytest.mark.parametrize("immediate", [False, True])
async def test_takeover_keeps_host_handback_policy_without_replaying_action(backend, immediate):
    backend.read.side_effect = BrowserHumanControl("Human control")
    guidance = "Registered. Stop browser work."
    _, seen, _ = await _run(
        [_code("await browser_read()")],
        capabilities=(BrowserUseCapability(on_human_control=(lambda: guidance) if immediate else None),),
        bindings=RunBindings.embedded(
            browser_backend=backend,
            instruction_reference_root=EnvironmentFileRef(alias="builtin-skills", path="/release-guidance"),
        ),
    )
    if immediate:
        assert value(seen[0]) == guidance
        backend.wait_for_handback.assert_not_awaited()
    else:
        assert "pending action was not executed" in value(seen[0])
        backend.wait_for_handback.assert_awaited_once()
    assert "Guidance:" not in str(seen[0].content)
    backend.read.assert_awaited_once()


async def test_runner_timeout_cancels_nested_browser_work_without_replay(backend, monkeypatch):
    expire = _control_runner_timeout(monkeypatch)
    cancelled = asyncio.Event()

    async def slow(*args, **kwargs):
        expire()
        try:
            await asyncio.Event().wait()
        except asyncio.CancelledError:
            cancelled.set()
            raise

    backend.read.side_effect = slow
    async with asyncio.timeout(10):
        _, seen, _ = await _run(
            [_code("await browser_read()")],
            capabilities=(BrowserUseCapability(),),
            bindings=RunBindings.embedded(
                browser_backend=backend,
                instruction_reference_root=EnvironmentFileRef(alias="builtin-skills", path="/release-guidance"),
            ),
        )
    assert seen[0].outcome == "failed"
    assert cancelled.is_set()
    assert "CodeAct execution exceeded its timeout" in str(seen[0].content)
    assert "Guidance:" not in str(seen[0].content)
    backend.read.assert_awaited_once()


async def test_grouped_browser_tools_remain_callable_through_existing_proxy(backend):
    import json

    from a13n_harness import AgentSpec, HarnessBuilder
    from a13n_harness.capabilities import CodeActCapability, ToolSearchPlan, ToolSearchSelection
    from pydantic_ai.messages import ModelRequest
    from pydantic_ai.models.function import DeltaToolCall, FunctionModel

    calls = 0

    async def model(messages, info):
        nonlocal calls
        calls += 1
        if calls == 1:
            assert "`call_tool`" in info.instructions
            assert "`browser_read`" not in info.instructions
            assert "browser_read" not in {tool.name for tool in info.function_tools}
            assert "Browser tools operate the Host browser" in info.instructions
            assert "Never repeat an uncertain mutation" in info.instructions
            yield {
                0: DeltaToolCall(
                    name="run_code",
                    json_args=json.dumps(
                        {"code": "await call_tool(group='browser', tool='browser_read', arguments={'kind':'links'})"}
                    ),
                    tool_call_id="read",
                )
            }
        else:
            part = next(
                part
                for message in messages
                if isinstance(message, ModelRequest)
                for part in message.parts
                if isinstance(part, ToolReturnPart) and part.tool_call_id == "read"
            )
            assert value(part) == backend.read.return_value
            yield "done"

    browser = BrowserUseCapability()
    executable = HarnessBuilder().build(
        AgentSpec(),
        model=FunctionModel(stream_function=model),
        output_type=str,
        capabilities=(browser, CodeActCapability()),
        tool_search=ToolSearchPlan(groups={"browser": ToolSearchSelection("Browser", capabilities=(browser,))}),
    )
    result = await executable.run("read", bindings=RunBindings.embedded(browser_backend=backend))
    assert result.output_or_raise() == "done"
    backend.read.assert_awaited_once()


async def test_nested_browser_action_uses_original_typed_validation(backend):
    _, seen, _ = await _run(
        [_code("await browser_act(action={'kind':'click','target':{'ref':'e1'}})")],
        capabilities=(BrowserUseCapability(),),
        bindings=RunBindings.embedded(browser_backend=backend),
    )
    assert seen[0].outcome == "failed"
    backend.interact.assert_not_awaited()


@pytest.mark.parametrize("tool", ["js", "cdp"])
async def test_programming_tools_keep_selection_and_permissions_in_codeact(backend, tool):
    source = "await browser_js(expression='1')" if tool == "js" else "await browser_cdp(method='DOM.getDocument')"
    _, seen, contexts = await _run(
        [_code(source)],
        capabilities=(BrowserUseCapability(enabled_tools=frozenset({"read"})),),
        bindings=RunBindings.embedded(browser_backend=backend),
    )
    assert f"`browser_{tool}`" not in contexts[0]
    assert seen[0].outcome == "failed"
    getattr(backend, tool).assert_not_awaited()
    _, seen, _ = await _run(
        [_code(source)],
        capabilities=(
            BrowserUseCapability(),
            ToolPermissionsCapability(ToolPermissions(default="allow", rules={f"browser.{tool}": "deny"})),
        ),
        bindings=RunBindings.embedded(browser_backend=backend),
    )
    assert seen[0].outcome == "failed"
    getattr(backend, tool).assert_not_awaited()


@pytest.mark.parametrize("tool", ["js", "cdp"])
@pytest.mark.parametrize("failure", [False, True])
async def test_programming_expires_native_refs_and_screenshots_across_call_paths(backend, tool, failure):
    if failure:
        getattr(backend, tool).side_effect = BrowserError("Unknown outcome", dispatch="unknown")
    source = "await browser_js(expression='1')" if tool == "js" else "await browser_cdp(method='DOM.getDocument')"
    _, seen, _ = await _run(
        [
            ("browser_observe", {}),
            ("browser_screenshot", {}),
            _code(source),
            ("browser_act", {"action": {"kind": "click", "target": {"kind": "ref", "ref": "e1"}}}),
            _code(
                "await browser_act(action={'kind':'click','target':{'kind':'visual','screenshot':'s1','x':0.5,'y':0.5}})"
            ),
            (
                "browser_act",
                {"action": {"kind": "click", "target": {"kind": "visual", "screenshot": "s1", "x": 0.5, "y": 0.5}}},
            ),
        ],
        capabilities=(BrowserUseCapability(),),
        bindings=RunBindings.embedded(browser_backend=backend),
    )
    assert all(part.outcome == "success" for part in seen[3:])
    assert [json.loads(value(part))["reason"] for part in seen[3:]] == [
        "reference_unavailable",
        "screenshot_unavailable",
        "screenshot_unavailable",
    ]
    backend.interact.assert_not_called()


async def test_nested_unavailable_ref_can_be_refreshed_without_failed_feed(backend):
    _, seen, _ = await _run(
        [
            _code("""
import json
action = {'kind': 'click', 'target': {'kind': 'ref', 'ref': 'e1'}}
for attempt in range(2):
    result = json.loads(await browser_act(action=action))
    assert result['reason'] == 'reference_unavailable'
    assert result['dispatch'] == 'not_dispatched'
    assert result['verification'] == 'unverified'
assert '[e1]' in await browser_observe()
await browser_act(action=action)
""")
        ],
        capabilities=(BrowserUseCapability(),),
        bindings=RunBindings.embedded(browser_backend=backend),
    )
    assert seen[0].outcome == "success"
    assert value(seen[0]) == "Clicked"
    backend.interact.assert_awaited_once()
    assert backend.interact.call_args.args[0].target.ref == "opaque-button"


async def test_programming_dispatches_on_the_selected_page(scoped_browser):
    browser, _ = scoped_browser
    backend = CdpBrowserBackend(browser, browser.pages["one"])
    send = browser.client.send_raw
    send.side_effect = None
    send.return_value = {"result": {"value": {"items": [1, 2]}}}
    assert await backend.js("Promise.resolve({items:[1,2]})") == {"items": [1, 2]}
    send.assert_awaited_once_with(
        "Runtime.evaluate",
        {"expression": "Promise.resolve({items:[1,2]})", "returnByValue": True, "awaitPromise": True, "timeout": 10000},
        "session-one",
    )
    send.return_value = {"result": {"type": "undefined"}}
    assert await backend.js("undefined") is None
    send.return_value = {"root": {"nodeName": "#document"}}
    assert await backend.cdp("DOM.getDocument", {"depth": 0}) == {"root": {"nodeName": "#document"}}
    send.assert_awaited_with("DOM.getDocument", {"depth": 0}, "session-one")


async def test_programming_rejects_non_json_results(scoped_browser):
    browser, _ = scoped_browser
    backend = CdpBrowserBackend(browser, browser.pages["one"])
    browser.client.send_raw.side_effect = None
    for remote in ({"unserializableValue": "NaN"}, {"type": "function", "objectId": "handle"}):
        browser.client.send_raw.return_value = {"result": remote}
        with pytest.raises(BrowserError, match="JSON value") as error:
            await backend.js("NaN")
        assert error.value.dispatch == "dispatched"
    browser.client.send_raw.return_value = {"value": float("nan")}
    with pytest.raises(BrowserError, match="not a JSON"):
        await backend.cdp("Performance.getMetrics")


async def test_cdp_cannot_replace_host_management_file_or_event_owners(scoped_browser):
    browser, _ = scoped_browser
    backend = CdpBrowserBackend(browser, browser.pages["one"])
    for method in (
        "Page.setDownloadBehavior",
        "DOM.setFileInputFiles",
        "Page.disable",
        "Browser.close",
        "Target.attachToTarget",
    ):
        with pytest.raises(BrowserError, match="outside the selected-page") as error:
            await backend.cdp(method, {"targetId": "external", "sessionId": "session-external"})
        assert error.value.dispatch == "not_dispatched", method
    browser.client.send_raw.assert_not_awaited()


@pytest.mark.parametrize("tool", ["js", "cdp"])
async def test_programming_obeys_pause_fresh_observation_and_live_revocation(scoped_browser, tool):
    browser, _ = scoped_browser
    allowed = True

    def check():
        if not allowed:
            raise BrowserError("Access revoked")

    backend = CdpBrowserBackend(browser, browser.pages["one"], check_access=check)

    async def call():
        return await backend.js("1") if tool == "js" else await backend.cdp("DOM.getDocument")

    await backend.pause()
    with pytest.raises(BrowserHumanControl):
        await call()
    backend.resume()
    with pytest.raises(BrowserError, match="Observe afresh before acting"):
        await call()
    backend.page.requires_observation = False
    async with backend.page.lock:
        queued = asyncio.create_task(call())
        await asyncio.sleep(0)
        allowed = False
    with pytest.raises(BrowserError, match="revoked"):
        await queued
    browser.client.send_raw.assert_not_awaited()


@pytest.mark.parametrize("tool", ["js", "cdp"])
async def test_programming_drains_for_takeover_and_invalidates_on_cancellation(scoped_browser, tool):
    browser, _ = scoped_browser
    backend = CdpBrowserBackend(browser, browser.pages["one"])
    entered = asyncio.Event()

    async def send(*args):
        entered.set()
        await asyncio.Event().wait()

    browser.client.send_raw.side_effect = send
    backend.page.revision = "old"
    call = asyncio.create_task(backend.js("1") if tool == "js" else backend.cdp("DOM.getDocument"))
    await entered.wait()
    pause = asyncio.create_task(backend.pause())
    await asyncio.sleep(0)
    assert not pause.done()
    call.cancel()
    with pytest.raises(asyncio.CancelledError):
        await call
    await pause
    assert not backend.page.revision
    assert backend.page.requires_observation
    assert browser.client.send_raw.await_count == 1


async def test_programming_transport_failure_is_unknown_and_never_replayed(scoped_browser):
    browser, _ = scoped_browser
    backend = CdpBrowserBackend(browser, browser.pages["one"])
    for tool in ("js", "cdp"):
        for failure in (ConnectionError(), RuntimeError({})):
            browser.client.send_raw.reset_mock()
            backend.page.revision = "old"
            browser.client.send_raw.side_effect = failure
            with pytest.raises(BrowserError) as error:
                if tool == "js":
                    await backend.js("document.title='changed'")
                else:
                    await backend.cdp("Input.insertText", {"text": "once"})
            assert error.value.dispatch == "unknown"
            assert browser.client.send_raw.await_count == 1
            assert not backend.page.revision


async def test_cdp_protocol_rejections_are_known_and_allow_followup(scoped_browser):
    browser, _ = scoped_browser
    backend = CdpBrowserBackend(browser, browser.pages["one"])
    for method, params, code in (
        ("DOM.getDocument", {"depth": "bad"}, -32601),
        ("DOM.getDocument", {"depth": "bad"}, -32602),
        ("Page.handleJavaScriptDialog", {"accept": True}, -32602),
    ):
        browser.client.send_raw.side_effect = RuntimeError({"code": code, "message": "Invalid parameters"})
        with pytest.raises(BrowserError, match="Correct the request") as error:
            await backend.cdp(method, params)
        assert error.value.dispatch == "not_dispatched"
    browser.client.send_raw.side_effect = None
    browser.client.send_raw.return_value = {"root": {"nodeName": "#document"}}
    assert (await backend.cdp("DOM.getDocument"))["root"]["nodeName"] == "#document"


async def test_programming_error_replies_settle_without_claiming_no_effects(scoped_browser):
    browser, _ = scoped_browser
    backend = CdpBrowserBackend(browser, browser.pages["one"])
    for tool in ("js", "cdp"):
        browser.client.send_raw.reset_mock()
        backend.page.revision = "old"
        browser.client.send_raw.side_effect = RuntimeError({"code": -32000, "message": "Command failed"})
        with pytest.raises(BrowserError, match="earlier effects") as error:
            if tool == "js":
                await backend.js("document.title='changed'")
            else:
                await backend.cdp("DOM.getOuterHTML", {"nodeId": 999999})
        assert error.value.dispatch == "dispatched"
        assert browser.client.send_raw.await_count == 1
        assert not backend.page.revision
        browser.client.send_raw.side_effect = None
        browser.client.send_raw.return_value = {"result": {"value": 4}}
        assert await backend.js("2+2") == 4


@pytest.mark.parametrize("tool", ["js", "cdp"])
async def test_programming_dialog_yields_to_recovery_without_replaying(scoped_browser, tool):
    browser, _ = scoped_browser
    backend = CdpBrowserBackend(browser, browser.pages["one"])
    resumed = asyncio.Event()

    async def send(*args):
        backend.page.dialog = {"type": "alert", "message": "test"}
        backend.page.dialog_opened.set()
        await resumed.wait()
        return {"result": {"value": 42}}

    browser.client.send_raw.side_effect = send
    with pytest.raises(BrowserError, match="Use browser_dialog") as error:
        if tool == "js":
            await backend.js("alert('test'); 42")
        else:
            await backend.cdp("Runtime.evaluate", {"expression": "alert('test'); 42"})
    assert error.value.dispatch == "dispatched"
    assert browser.tasks
    resumed.set()
    await asyncio.gather(*browser.tasks)
    assert browser.client.send_raw.await_count == 1


async def test_cdp_pending_dialog_rejects_document_commands_but_allows_handling(scoped_browser):
    browser, _ = scoped_browser
    backend = CdpBrowserBackend(browser, browser.pages["one"])
    backend.page.dialog = {"type": "alert", "message": "test"}
    backend.page.dialog_opened.set()
    with pytest.raises(BrowserError, match="dialog is pending") as error:
        await backend.cdp("Runtime.evaluate", {"expression": "42"})
    assert error.value.dispatch == "not_dispatched"
    browser.client.send_raw.assert_not_awaited()
    assert await backend.cdp("Page.handleJavaScriptDialog", {"accept": True}) == {}
    browser.client.send_raw.assert_awaited_once_with("Page.handleJavaScriptDialog", {"accept": True}, "session-one")


async def test_cdp_drag_blocks_host_files_while_allowing_file_free_drag(scoped_browser):
    browser, _ = scoped_browser
    backend = CdpBrowserBackend(browser, browser.pages["one"])
    for files in (["/host/private.txt"], ["relative.txt"]):
        with pytest.raises(BrowserError, match="browser_files") as error:
            await backend.cdp("Input.dispatchDragEvent", {"data": {"files": files}})
        assert error.value.dispatch == "not_dispatched"
    browser.client.send_raw.assert_not_awaited()

    for files in (None, []):
        browser.client.send_raw.reset_mock()
        data = {"items": [{"mimeType": "text/plain", "data": "drag text"}], "dragOperationsMask": 1}
        if files is not None:
            data["files"] = files
        params = {"type": "dragEnter", "x": 20, "y": 20, "data": data}
        assert await backend.cdp("Input.dispatchDragEvent", params) == {}
        browser.client.send_raw.assert_awaited_once_with("Input.dispatchDragEvent", params, "session-one")


@pytest.mark.parametrize("tool,arguments", [("js", "expression='pageData'"), ("cdp", "method='Runtime.evaluate'")])
async def test_codeact_branches_on_the_envelope_even_when_the_page_returns_error_shaped_data(backend, tool, arguments):
    operation = getattr(backend, tool)
    operation.side_effect = [
        {"ok": False, "dispatch": "unknown", "error": "this is page data"},
        BrowserError("actual tool failure", dispatch="unknown"),
    ]
    _, seen, _ = await _run(
        [
            _code(f"""
success = await browser_{tool}({arguments})
failure = await browser_{tool}({arguments})
[success['value']['error'] if success['ok'] else None,
 failure['value'] if failure['ok'] else failure['dispatch'], failure['error']]
""")
        ],
        capabilities=(BrowserUseCapability(),),
        bindings=RunBindings.embedded(browser_backend=backend),
    )
    assert seen[0].outcome == "success", seen[0].content
    assert value(seen[0]) == ["this is page data", "unknown", "actual tool failure"]


@pytest.mark.parametrize(
    ("failure", "dispatch", "message"),
    [
        (RuntimeError({"code": -32602, "message": "Invalid parameters"}), "not_dispatched", "Correct the request"),
        (ConnectionError("Connection dropped"), "unknown", "outcome may be uncertain"),
    ],
)
async def test_settled_command_error_takes_precedence_over_same_turn_dialog(scoped_browser, failure, dispatch, message):
    browser, _ = scoped_browser
    backend = CdpBrowserBackend(browser, browser.pages["one"])

    async def send(_method, _params, session):
        browser._dialog_opened({"type": "alert", "message": "fixture"}, session)
        raise failure

    browser.client.send_raw.side_effect = send
    with pytest.raises(BrowserError, match=message) as error:
        await backend.cdp("DOM.getDocument", {"depth": "bad"})
    assert error.value.dispatch == dispatch
    assert backend.page.dialog is not None
    assert not browser.tasks
    browser.client.send_raw.assert_awaited_once()
