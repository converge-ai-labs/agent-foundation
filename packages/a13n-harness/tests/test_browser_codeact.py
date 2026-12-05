"""Browser tools use the existing CodeAct catalog and final tool dispatcher."""

from io import BytesIO
from unittest.mock import AsyncMock

import pytest
from a13n_harness import RunBindings
from a13n_harness.capabilities import BrowserUseCapability
from a13n_harness.capabilities.browser import (
    BrowserBackend,
    BrowserElement,
    BrowserObservation,
    BrowserScreenshot,
    BrowserTab,
)
from a13n_harness.tools import ToolPermissions, ToolPermissionsCapability
from a13n_harness.tools._output import tool_execution_value
from PIL import Image
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.messages import ToolReturnPart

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


@pytest.mark.parametrize("embedded", [True])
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


@pytest.mark.parametrize("enabled", [frozenset({"read", "tabs"})])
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


@pytest.mark.parametrize("mode", ["deny"])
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
