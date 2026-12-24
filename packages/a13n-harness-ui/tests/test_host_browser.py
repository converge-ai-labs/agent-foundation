from __future__ import annotations

import asyncio
import time
from unittest.mock import AsyncMock, Mock

import pytest
from a13n_harness.capabilities.browser import BrowserError, BrowserObservation
from a13n_harness.capabilities.browser.actions import Scroll
from a13n_harness.capabilities.browser.cdp import Chromium, Page
from a13n_harness.capabilities.browser.geometry import BrowserSize, ViewportSize
from a13n_harness.capabilities.browser.scope import CdpBrowserBackend
from a13n_harness_ui.browser import (
    Binding,
    BrowserAccessRequest,
    BrowserGeometryRequest,
    HostBrowsers,
)
from a13n_harness_ui.browser_display import VncDesktop, sway_command
from a13n_harness_ui.browser_setup import VncExecutable
from a13n_harness_ui.errors import HarnessUiError

pytestmark = pytest.mark.anyio


@pytest.fixture
def browsers(tmp_path):
    host = HostBrowsers(root=tmp_path, available=True, authorize=AsyncMock())
    runtime = host.runtime = Chromium(Mock())
    runtime.client.ws.wait_closed = asyncio.Event().wait
    host.runtime_ready = True
    host.runtime_generation = "runtime-fixture"
    live: set[str] = set()
    sessions = 0

    def opened(info):
        if info["type"] == "page":
            live.add(info["targetId"])
        host.opened(info)

    def closed(target):
        live.discard(target)
        host.page_closed(target)

    runtime.closed = closed
    runtime.opened = opened

    async def send(method, params=None, **kwargs):
        nonlocal sessions
        if method == "Target.getTargets":
            return {"targetInfos": [{"type": "page", "targetId": target} for target in live | runtime.pages.keys()]}
        if method == "Target.attachToTarget":
            assert params is not None and params["targetId"] in live
            sessions += 1
            return {"sessionId": f"reattached-{sessions}"}
        if method == "Target.detachFromTarget":
            assert params is not None
            if page := runtime._page(params["sessionId"]):
                live.add(page.target)
            return {}
        assert method == "Page.enable", method
        return {}

    async def close_target(target):
        live.discard(target)
        runtime._destroyed({"targetId": target}, None)

    runtime.send = AsyncMock(side_effect=send)
    runtime.close_target = AsyncMock(side_effect=close_target)
    runtime.close_page = AsyncMock(side_effect=lambda page: close_target(page.target))
    runtime.close_browser = AsyncMock()
    runtime.close = AsyncMock()
    runtime.observe = AsyncMock(return_value=BrowserObservation("", "", ()))
    runtime.viewport = AsyncMock(return_value=BrowserSize(width=1280, height=720))
    runtime.navigate = AsyncMock()
    runtime.evaluate = AsyncMock(return_value={})
    runtime.release_keys = AsyncMock()
    runtime.activate = AsyncMock()
    runtime.window_for_target = AsyncMock(return_value={"windowId": 7})
    runtime.window_bounds = AsyncMock()
    desktop = host.desktop = VncDesktop(VncExecutable(path="/usr/bin/Xvnc", source="custom", xrandr="/usr/bin/xrandr"))
    host.desktop.settle_input = AsyncMock()
    host.desktop.close = AsyncMock()
    host.desktop.resize = AsyncMock()
    host.desktop.measure = AsyncMock(side_effect=lambda: desktop.size)
    host.desktop.control_socket = "/private/desktop.sock"
    host.desktop.readonly_socket = "/private/readonly.sock"
    host.desktop.password = "control-password"
    host.desktop.readonly_password = "view-password"
    host.focus = AsyncMock()
    host.layout = AsyncMock()
    for name in ("thread-a", "thread-b"):
        page = Page(name, "session-" + name)
        runtime.pages[page.target] = page
        runtime.attach_locks[page.target] = asyncio.Lock()
        host.bindings[name] = Binding(status="ready", scope=CdpBrowserBackend(runtime, page))
    return host


@pytest.mark.parametrize(
    "snapshots,expected",
    [
        ([OSError("unavailable"), {456}], None),
        ([{456}, OSError("unavailable")], None),
        ([{456}, {456, 789}], 789),
        ([set(), {789}], 789),
        ([set(), {456, 789}], None),
    ],
)
async def test_macos_preview_binds_only_a_proven_new_window(browsers, monkeypatch, snapshots, expected):
    from a13n_harness_ui import browser as module
    from a13n_harness_ui.browser_macos import MacDesktop

    browsers.desktop = MacDesktop()
    browsers.process = Mock(pid=123)
    browsers.launch = AsyncMock()
    page = Page("new-target", "new-session")
    browsers.runtime.pages[page.target] = page
    browsers.runtime.create = AsyncMock(return_value=page)
    item = browsers.bindings["new-thread"] = Binding()
    discover = Mock(side_effect=snapshots)
    monkeypatch.setattr(module, "window_ids", discover)
    state = await browsers.start("new-thread", item.identity)
    assert state.status == "ready"
    assert item.preview_window == expected
    assert item.page is page
    if isinstance(snapshots[0], OSError):
        discover.assert_called_once_with(123)
    browsers.process = None


async def test_viewer_admission_is_readonly_and_tickets_are_single_use(browsers, monkeypatch):
    identity = browsers.state("thread-a").session_id
    access = await browsers.access("thread-a", BrowserAccessRequest(session_id=identity))
    assert not access.control and access.password == "view-password"
    reader = AsyncMock()
    writer = Mock(wait_closed=AsyncMock())
    connect = AsyncMock(return_value=(reader, writer))
    monkeypatch.setattr(asyncio, "open_unix_connection", connect, raising=False)
    connection = await browsers.connect("thread-a", access.ticket)
    assert (connection.reader, connection.writer) == (reader, writer)
    connect.assert_awaited_once_with("/private/readonly.sock")
    with pytest.raises(HarnessUiError, match="expired"):
        await browsers.connect("thread-a", access.ticket)


async def test_tickets_reject_other_threads_expiry_and_authority_changes(browsers):
    identity = browsers.state("thread-a").session_id
    access = await browsers.access("thread-a", BrowserAccessRequest(session_id=identity))
    with pytest.raises(HarnessUiError, match="expired"):
        await browsers.connect("thread-b", access.ticket)
    access = await browsers.access("thread-a", BrowserAccessRequest(session_id=identity))
    claim = browsers.tickets[access.ticket]
    browsers.tickets[access.ticket] = (*claim[:4], time.monotonic() - 1)
    with pytest.raises(HarnessUiError, match="expired"):
        await browsers.connect("thread-a", access.ticket)
    access = await browsers.access("thread-a", BrowserAccessRequest(session_id=identity))
    await browsers.control("thread-a", identity, human=True)
    with pytest.raises(HarnessUiError, match="expired"):
        await browsers.connect("thread-a", access.ticket)


async def test_control_revokes_native_connections_and_old_tokens(browsers):
    identity = browsers.state("thread-a").session_id
    viewer = Mock(wait_closed=AsyncMock())
    browsers.connections[viewer] = "thread-a"
    control = await browsers.control("thread-a", identity, human=True)
    viewer.close.assert_called()
    access = await browsers.access(
        "thread-a", BrowserAccessRequest(session_id=identity, control_token=control.control_token)
    )
    assert access.control and access.password == "control-password"
    await browsers.control("thread-a", identity, human=False)
    with pytest.raises(HarnessUiError, match="revoked"):
        await browsers.access(
            "thread-a", BrowserAccessRequest(session_id=identity, control_token=control.control_token)
        )
    assert all(page.requires_observation for page in browsers.runtime.pages.values())


async def test_losing_controller_revokes_input_without_resuming_agent(browsers):
    identity = browsers.state("thread-a").session_id
    await browsers.control("thread-a", identity, human=True)
    writer = Mock(wait_closed=AsyncMock())
    browsers.controller = writer
    browsers.connections[writer] = "thread-a"
    await browsers.disconnect(writer)
    assert not browsers.control_token and browsers.human_thread == "thread-a"
    assert not browsers.released.is_set()


async def test_reconnect_control_renews_authority_without_resuming_agent(browsers):
    identity = browsers.state("thread-a").session_id
    first = await browsers.control("thread-a", identity, human=True)
    ticket = await browsers.access(
        "thread-a", BrowserAccessRequest(session_id=identity, control_token=first.control_token)
    )
    # A failed handshake may leave an unclaimed token; explicit retry replaces it.
    second = await browsers.control("thread-a", identity, human=True)
    assert second.control_token and second.control_token != first.control_token
    assert not browsers.released.is_set()
    assert all(item.scope._paused for item in browsers.bindings.values())
    with pytest.raises(HarnessUiError, match="expired"):
        await browsers.connect("thread-a", ticket.ticket)
    with pytest.raises(HarnessUiError, match="revoked"):
        await browsers.access("thread-a", BrowserAccessRequest(session_id=identity, control_token=first.control_token))
    writer = Mock(wait_closed=AsyncMock())
    browsers.controller = writer
    browsers.connections[writer] = "thread-a"
    third = await browsers.control("thread-a", identity, human=True)
    writer.close.assert_called()
    writer.wait_closed.assert_awaited_once()
    assert writer not in browsers.connections
    assert third.control_token and third.control_token != second.control_token
    assert browsers.human_thread == "thread-a" and not browsers.released.is_set()
    replacement = Mock(wait_closed=AsyncMock())
    browsers.controller = replacement
    browsers.connections[replacement] = "thread-a"
    # Cleanup from the replaced viewer cannot revoke the new controller.
    await browsers.disconnect(writer)
    assert browsers.controller is replacement
    assert browsers.control_token == third.control_token


@pytest.mark.parametrize("destination", ["thread-a", "thread-b"])
async def test_transfer_settles_old_controller_before_issuing_authority(browsers, destination):
    identity = browsers.state("thread-a").session_id
    first = await browsers.control("thread-a", identity, human=True)
    ticket = await browsers.access(
        "thread-a", BrowserAccessRequest(session_id=identity, control_token=first.control_token)
    )
    closing = asyncio.Event()
    settled = asyncio.Event()

    async def wait_closed():
        closing.set()
        await settled.wait()

    writer = Mock(wait_closed=AsyncMock(side_effect=wait_closed))
    browsers.controller = writer
    browsers.connections[writer] = "thread-a"
    transfer = asyncio.create_task(browsers.control(destination, browsers.state(destination).session_id, human=True))
    await asyncio.wait_for(closing.wait(), 1)
    assert not transfer.done() and not browsers.control_token
    assert browsers.controller is None and not browsers.released.is_set()
    assert browsers.human_thread == "thread-a"
    assert all(item.scope._paused for item in browsers.bindings.values())
    with pytest.raises(HarnessUiError, match="expired"):
        await browsers.connect("thread-a", ticket.ticket)
    settled.set()
    second = await asyncio.wait_for(transfer, 1)
    assert browsers.human_thread == destination
    assert browsers.focus.await_args.args[0].target == browsers.bindings[destination].selected_target
    assert not browsers.runtime.pages
    assert second.control_token and second.control_token != first.control_token
    with pytest.raises(HarnessUiError, match="revoked"):
        await browsers.access("thread-a", BrowserAccessRequest(session_id=identity, control_token=first.control_token))


async def test_competing_transfers_leave_only_the_latest_authority(browsers):
    identity = browsers.state("thread-a").session_id
    await browsers.control("thread-a", identity, human=True)
    first, second = await asyncio.gather(
        browsers.control("thread-a", identity, human=True),
        browsers.control("thread-a", identity, human=True),
    )
    assert first.control_token != second.control_token == browsers.control_token
    assert not browsers.released.is_set()
    with pytest.raises(HarnessUiError, match="revoked"):
        await browsers.access("thread-a", BrowserAccessRequest(session_id=identity, control_token=first.control_token))


async def test_failed_control_reconnect_preserves_pause(browsers):
    identity = browsers.state("thread-a").session_id
    await browsers.control("thread-a", identity, human=True)
    browsers.focus.side_effect = RuntimeError("Focus failed")
    with pytest.raises(RuntimeError, match="Focus failed"):
        await browsers.control("thread-a", identity, human=True)
    assert browsers.human_thread == "thread-a" and not browsers.released.is_set()
    assert not browsers.control_token
    assert all(item.scope._paused for item in browsers.bindings.values())
    browsers.focus.side_effect = None
    await browsers.control("thread-a", identity, human=False)
    assert browsers.released.is_set()


@pytest.mark.parametrize("mac", [False, True])
@pytest.mark.parametrize("empty", [False, True])
async def test_global_handback_from_another_thread(browsers, mac, empty):
    from a13n_harness_ui.browser_macos import MacDesktop

    if mac:
        browsers.desktop = MacDesktop()
    first = browsers.state("thread-a").session_id
    other = browsers.bindings["thread-b"]
    if empty:
        await other.scope.close()
        other.scope = CdpBrowserBackend(browsers.runtime)
    await browsers.control("thread-a", first, human=True)
    assert all(browsers.state(thread).control == "human" for thread in browsers.bindings)
    pending = asyncio.create_task(browsers.backend("thread-a", first).wait_for_handback())
    result = await browsers.control("thread-b", other.identity, human=False)
    await asyncio.wait_for(pending, 1)
    assert result.state.control == "agent" and not result.control_token
    assert browsers.released.is_set()
    assert all(not item.scope._paused for item in browsers.bindings.values())
    assert all(page.requires_observation for page in browsers.runtime.pages.values())
    browsers.authorize.assert_awaited_with("thread-b")


async def test_handback_allows_enabling_another_thread_during_scope_sync(browsers, monkeypatch):
    from a13n_harness_ui import browser as module

    monkeypatch.setattr(module, "require_browser", AsyncMock())
    entered, proceed = asyncio.Event(), asyncio.Event()
    original = browsers.sync_selected_tab

    async def sync(thread):
        if thread == "thread-a":
            entered.set()
            await proceed.wait()
        await original(thread)

    browsers.sync_selected_tab = AsyncMock(side_effect=sync)
    identity = browsers.state("thread-a").session_id
    await browsers.control("thread-a", identity, human=True)
    handback = asyncio.create_task(browsers.control("thread-a", identity, human=False))
    try:
        await asyncio.wait_for(entered.wait(), 1)
        for thread in ("thread-a", "thread-b"):
            item = browsers.bindings[thread]
            assert item.page and item.page.requires_observation and item.scope._paused
            with pytest.raises(HarnessUiError, match="user controls"):
                await browsers.backend(thread, item.identity).observe()
        await browsers.enable("thread-c")
    finally:
        proceed.set()
        await asyncio.wait_for(handback, 1)
    assert not browsers.runtime_failed
    assert browsers.released.is_set() and browsers.handback.available
    assert browsers.state("thread-c").control == "agent"
    assert all(browsers.bindings[thread].status == "ready" for thread in ("thread-a", "thread-b"))
    assert browsers.sync_selected_tab.await_count == 2


async def test_handback_prunes_a_tab_closed_during_page_attach(browsers):
    identity = browsers.state("thread-a").session_id
    await browsers.control("thread-a", identity, human=True)
    runtime = browsers.runtime
    send = runtime.send.side_effect

    async def close_during_enable(method, params=None, **kwargs):
        if method == "Page.enable" and kwargs["page"].target == "thread-a":
            await runtime.close_target("thread-a")
        return await send(method, params, **kwargs)

    runtime.send.side_effect = close_during_enable
    await browsers.control("thread-a", identity, human=False)
    assert browsers.bindings["thread-a"].selected_target is None
    assert browsers.bindings["thread-a"].scope.targets == frozenset()
    assert set(runtime.pages) == set(runtime.owners) == {"thread-b"}
    assert browsers.released.is_set() and not browsers.runtime_failed
    other = browsers.bindings["thread-b"]
    await browsers.backend("thread-b", other.identity).observe()


async def test_browser_failure_discards_pending_handback_notices(browsers):
    from anyio import create_task_group, wait_all_tasks_blocked

    browsers.handback.deliver = AsyncMock(return_value=True)
    async with create_task_group() as group:
        browsers.handback.start(group)
        await browsers.control("thread-a", browsers.state("thread-a").session_id, human=True)
        browsers.handback.blocked("thread-b")
        browsers.failed("Browser process exited")
        assert not browsers.handback.available
        assert browsers.state("thread-b").status == "failed"
        browsers.handback.released()
        await wait_all_tasks_blocked()
        browsers.handback.deliver.assert_not_awaited()
        browsers.handback.stop()


async def test_failed_cross_thread_transfer_preserves_global_pause(browsers):
    await browsers.control("thread-a", browsers.state("thread-a").session_id, human=True)
    browsers.focus.side_effect = RuntimeError("Focus failed")
    with pytest.raises(RuntimeError, match="Focus failed"):
        await browsers.control("thread-b", browsers.state("thread-b").session_id, human=True)
    assert browsers.human_thread == "thread-a" and not browsers.released.is_set()
    assert not browsers.control_token
    assert all(item.scope._paused for item in browsers.bindings.values())
    await browsers.control("thread-b", browsers.state("thread-b").session_id, human=False)
    assert browsers.released.is_set()


async def test_takeover_settles_operations_without_waiting_for_the_entire_agent_task(browsers):
    finished = asyncio.Event()
    release = asyncio.Event()

    async def agent():
        backend = browsers.backend("thread-b", browsers.state("thread-b").session_id)
        async with backend.operation():
            await release.wait()
        finished.set()
        await asyncio.Event().wait()

    agent_task = asyncio.create_task(agent())
    await asyncio.sleep(0)
    control = asyncio.create_task(browsers.control("thread-a", browsers.state("thread-a").session_id, human=True))
    await asyncio.sleep(0)
    assert not control.done()
    release.set()
    await asyncio.wait_for(control, 1)
    assert finished.is_set() and not agent_task.done()
    agent_task.cancel()
    await asyncio.gather(agent_task, return_exceptions=True)


async def test_stop_retires_only_its_thread_and_preserves_shared_runtime(browsers):
    first, other = browsers.state("thread-a"), browsers.state("thread-b")
    runtime = browsers.runtime
    page = browsers.bindings["thread-a"].page
    stopped = await browsers.stop("thread-a", first.session_id)
    assert stopped.status == "stopped" and stopped.session_id != first.session_id
    assert browsers.runtime is runtime
    assert browsers.state("thread-b") == other
    runtime.close_target.assert_awaited_once_with(page.target)
    with pytest.raises(HarnessUiError, match="session changed"):
        browsers.checked("thread-a", first.session_id)


@pytest.mark.parametrize("action", ["stop", "reset"])
async def test_stop_settles_inflight_tab_creation(browsers, action):
    binding = browsers.bindings["thread-a"]
    original = binding.page
    other = browsers.state("thread-b")
    runtime = browsers.runtime
    created = Page("late-tab", "late-session")
    replacement = Page("replacement", "replacement-session")
    reached = asyncio.Event()
    resume = asyncio.Event()

    async def pause():
        reached.set()
        await resume.wait()

    async def new_tab(page):
        await pause()
        runtime.pages[created.target] = created
        return created

    async def create(**kwargs):
        runtime.pages[replacement.target] = replacement
        return replacement

    runtime.new_tab = AsyncMock(side_effect=new_tab)
    runtime.create = AsyncMock(side_effect=create)
    browsers.launch = AsyncMock()
    pending = asyncio.create_task(
        browsers.backend("thread-a", binding.identity).tabs("new", url="https://example.com/")
    )
    async with asyncio.timeout(2):
        await reached.wait()
        stopping = asyncio.create_task(getattr(browsers, action)("thread-a", binding.identity))
        await binding.closed.wait()
        assert not stopping.done()
        # Stopping this Thread must not wait for or block another Thread's tools.
        await browsers.backend("thread-b", other.session_id).observe()
        resume.set()
        with pytest.raises(BrowserError, match="interrupted"):
            await pending
        result = await stopping

    assert {call.args[0] for call in runtime.close_target.await_args_list} == {original.target, created.target}
    assert created.target not in runtime.pages and created.target not in browsers.owners
    assert original.target not in runtime.pages and original.target not in browsers.owners
    runtime.navigate.assert_not_awaited()
    assert browsers.state("thread-b") == other
    assert browsers.runtime is runtime
    assert result.status == ("ready" if action == "reset" else "stopped")
    if action == "reset":
        assert browsers.bindings["thread-a"].page is replacement
        assert browsers.owners[replacement.target] == "thread-a"


async def test_page_operations_in_distinct_threads_can_overlap(browsers):
    async with browsers.backend("thread-a", browsers.state("thread-a").session_id).operation():
        async with asyncio.timeout(1):
            async with browsers.backend("thread-b", browsers.state("thread-b").session_id).operation():
                assert len(browsers.operations) == 2


async def test_handback_waiter_wakes_on_local_stop_without_replaying(browsers):
    identity = browsers.state("thread-b").session_id
    await browsers.control("thread-a", browsers.state("thread-a").session_id, human=True)
    pending = asyncio.create_task(browsers.backend("thread-b", identity).wait_for_handback())
    await asyncio.sleep(0)
    await browsers.stop("thread-b", identity)
    with pytest.raises(HarnessUiError, match="session changed"):
        await asyncio.wait_for(pending, 1)
    assert browsers.human_thread == "thread-a"


async def test_stopped_binding_cannot_dispatch_a_queued_action(browsers):
    identity = browsers.state("thread-a").session_id
    entered, resume = asyncio.Event(), asyncio.Event()

    async def observe(page, query):
        entered.set()
        await resume.wait()
        return BrowserObservation("", "", ())

    browsers.runtime.observe.side_effect = observe
    backend = browsers.backend("thread-a", identity)
    admitted = asyncio.create_task(backend.observe())
    await entered.wait()
    queued = asyncio.create_task(backend.observe())
    await asyncio.sleep(0)
    stopping = asyncio.create_task(browsers.stop("thread-a", identity))
    await browsers.bindings["thread-a"].closed.wait()
    resume.set()
    await admitted
    await stopping
    with pytest.raises(BrowserError, match="closed"):
        await queued
    browsers.runtime.observe.assert_awaited_once()


async def test_viewport_rechecks_authority_after_serialized_control_transition(browsers):
    identity = browsers.state("thread-a").session_id
    request = await take_geometry(browsers, mode="viewport")
    await browsers.control_lock.acquire()
    release = asyncio.create_task(browsers.control("thread-a", identity, human=False))
    resize = asyncio.create_task(browsers.change_geometry("thread-a", request))
    await asyncio.sleep(0)
    browsers.control_lock.release()
    await release
    with pytest.raises(HarnessUiError, match="Take control"):
        await resize
    browsers.layout.assert_not_awaited()


async def test_shutdown_waits_for_profile_flush_before_disconnecting_and_stopping_display(browsers):
    events = []

    def event(name):
        events.append(name)

    runtime = browsers.runtime

    async def close_target(target):
        event("page-close:" + target)
        runtime._destroyed({"targetId": target}, None)

    runtime.close_target.side_effect = close_target
    runtime.close_browser.side_effect = lambda: event("browser-close")
    runtime.close.side_effect = lambda: event("disconnect")
    process = Mock(returncode=None)
    process.wait = AsyncMock(side_effect=lambda: event("process-exit"))
    browsers.process = process
    browsers.desktop.close.side_effect = lambda: event("display-close")
    viewer = Mock(
        close=Mock(side_effect=lambda: event("viewer-close")),
        wait_closed=AsyncMock(side_effect=lambda: event("viewer-settled")),
    )
    browsers.connections[viewer] = "thread-a"
    browsers.controller = viewer
    await browsers.close_runtime()
    assert events == [
        "viewer-close",
        "viewer-settled",
        "page-close:thread-a",
        "page-close:thread-b",
        "browser-close",
        "process-exit",
        "disconnect",
        "display-close",
    ]
    process.terminate.assert_not_called()


def test_shared_profile_is_always_under_the_data_root(tmp_path):
    from a13n_harness_ui.configuration.models import BrowserConfiguration

    # Additive configuration fields are retained but do not redirect profile storage.
    configuration = BrowserConfiguration.model_validate({"profile_root": "/old/custom/profile"})
    host = HostBrowsers(root=tmp_path / "browsers", available=True, authorize=AsyncMock(), configuration=configuration)
    assert "profile_root" not in BrowserConfiguration.model_fields
    assert host.root == tmp_path / "browsers" / "profile"


async def test_reads_and_writes_respect_global_human_takeover(browsers):
    from a13n_harness.capabilities.browser import BrowserHumanControl

    backend = browsers.backend("thread-a", browsers.state("thread-a").session_id)
    browsers.human_thread = "thread-b"
    with pytest.raises(BrowserHumanControl):
        await backend.read("text")
    with pytest.raises(BrowserHumanControl):
        await backend.interact(Scroll(kind="scroll", y=500))
    browsers.runtime.send.assert_not_awaited()


async def test_tab_operations_reject_cross_thread_targets(browsers):
    backend = browsers.backend("thread-a", browsers.state("thread-a").session_id)
    for action in ("select", "close"):
        with pytest.raises(BrowserError, match="not owned"):
            await backend.tabs(action, target="thread-b")
    browsers.runtime.activate.assert_not_awaited()
    browsers.runtime.close_target.assert_not_awaited()


@pytest.mark.parametrize("close_original", [False, True])
@pytest.mark.parametrize("transfer", [False, True])
async def test_handback_admits_exact_human_tabs_without_stealing_other_scopes(browsers, close_original, transfer):
    binding = browsers.bindings["thread-a"]
    runtime = browsers.runtime
    original = binding.page
    unowned = Page("preexisting", "preexisting-session")
    runtime.pages[unowned.target] = unowned
    await browsers.control("thread-a", binding.identity, human=True)
    runtime._created({"targetInfo": {"type": "page", "targetId": "manual"}}, None)
    runtime._created({"targetInfo": {"type": "page", "targetId": "popup-b", "openerId": "thread-b"}}, None)
    runtime.evaluate.side_effect = lambda page, expression: {
        "visible": page.target == "manual",
        "focused": page.target == "manual",
    }
    if close_original:
        await runtime.close_target(original.target)
        assert binding.status == "ready"
    if transfer:
        await browsers.control("thread-b", browsers.state("thread-b").session_id, human=True)
        runtime._created({"targetInfo": {"type": "page", "targetId": "manual-b"}}, None)
    await browsers.control("thread-b", browsers.state("thread-b").session_id, human=False)
    if transfer:
        assert browsers.owners["manual-b"] == "thread-b"
    assert browsers.owners["manual"] == "thread-a"
    assert browsers.owners["popup-b"] == "thread-b"
    assert unowned.target not in browsers.owners
    assert binding.page is runtime.pages["manual"]
    assert binding.page.requires_observation
    assert not browsers.human_tabs


async def test_shutdown_drains_scoped_operations_before_closing_browser(browsers):
    entered, resume = asyncio.Event(), asyncio.Event()

    async def observe(page, query):
        entered.set()
        await resume.wait()
        return BrowserObservation("", "", ())

    browsers.runtime.observe.side_effect = observe
    runtime = browsers.runtime
    browsers.process = Mock(returncode=None, wait=AsyncMock(return_value=0))
    identity = browsers.state("thread-a").session_id
    pending = asyncio.create_task(browsers.backend("thread-a", identity).observe())
    await entered.wait()
    closing = asyncio.create_task(browsers.close())
    await browsers.bindings["thread-a"].closed.wait()
    runtime.close_browser.assert_not_awaited()
    resume.set()
    await pending
    await closing
    runtime.close_browser.assert_awaited_once()
    assert not runtime.owners and not runtime.scopes


@pytest.mark.parametrize("kind", ["tigervnc", "x11vnc"])
async def test_private_x11_desktop_does_not_inherit_host_wayland(monkeypatch, kind):
    import a13n_harness_ui.browser_display as module
    from a13n_harness_ui.browser_setup import VncExecutable

    monkeypatch.setenv("WAYLAND_DISPLAY", "wayland-host")
    monkeypatch.setenv("SWAYSOCK", "/host/sway.sock")
    monkeypatch.setenv("DISPLAY", ":host")
    monkeypatch.setenv("XDG_SESSION_TYPE", "wayland")
    process = Mock(stdout=Mock(readline=AsyncMock(return_value=b"123\n")))
    monkeypatch.setattr(asyncio, "create_subprocess_exec", AsyncMock(return_value=process))
    spawn = AsyncMock(return_value=process)
    monkeypatch.setattr(module, "spawn", spawn)
    monkeypatch.setattr(module, "terminate", AsyncMock())
    monkeypatch.setattr(module, "wait_socket", AsyncMock())
    desktop = module.VncDesktop(
        VncExecutable(
            path="/prepared/vnc",
            source="custom",
            kind=kind,
            display_server="/prepared/Xvfb",
            window_manager="/prepared/openbox",
        )
    )
    try:
        await desktop.start()
        assert desktop.env["DISPLAY"] == ":123"
        assert desktop.env["XDG_SESSION_TYPE"] == "x11"
        assert "WAYLAND_DISPLAY" not in desktop.env and "SWAYSOCK" not in desktop.env
        for call in spawn.await_args_list:
            assert call.kwargs["env"] == desktop.env
    finally:
        await desktop.close()


@pytest.mark.parametrize("no_sandbox", [False, True])
@pytest.mark.parametrize("platform", ["linux", "macos"])
async def test_chromium_launch_storage_and_sandbox_policy(tmp_path, monkeypatch, no_sandbox, platform):
    import a13n_harness_ui.browser as module
    from a13n_harness_ui.browser_setup import BrowserExecutable, BrowserSetup, VncExecutable

    host = HostBrowsers(root=tmp_path, available=True, authorize=AsyncMock(), no_sandbox=no_sandbox)
    desktop = AsyncMock()
    desktop.env = {}
    desktop.chromium_arguments = ("--ozone-platform=x11",) if platform == "linux" else ()
    preparation = BrowserSetup(
        platform=platform,
        supported=True,
        ready=True,
        browser=BrowserExecutable(name="Chromium", path="/prepared/chromium", source="custom"),
        vnc=VncExecutable(path="/prepared/Xvnc", source="custom"),
    )
    monkeypatch.setattr(module, "require_browser", AsyncMock(return_value=preparation))
    if platform == "linux":
        monkeypatch.setattr(host, "create_linux_desktop", Mock(return_value=desktop))
    else:
        monkeypatch.setattr(module, "MacDesktop", Mock(return_value=desktop))
    spawn = AsyncMock(return_value=Mock(returncode=1))
    monkeypatch.setattr(asyncio, "create_subprocess_exec", spawn)
    with pytest.raises(RuntimeError, match="exited during startup"):
        await host.launch()
    assert ("--no-sandbox" in spawn.call_args.args) is no_sandbox
    assert ("--password-store=basic" in spawn.call_args.args) is (platform == "linux")
    assert ("--ozone-platform=x11" in spawn.call_args.args) is (platform == "linux")
    desktop.close.assert_awaited_once()
    assert host.desktop is None and host.process is None


async def test_reconnect_failure_retires_bindings_and_offers_retry(browsers, monkeypatch):
    browsers.runtime.wait_disconnected = AsyncMock()
    connect = AsyncMock(side_effect=BrowserError("endpoint unavailable"))
    monkeypatch.setattr(Chromium, "connect", connect)
    await browsers.watch_connection("ws://original-endpoint")
    connect.assert_awaited_once_with("ws://original-endpoint", endpoint_policy=None, use_proxy=False)
    assert browsers.runtime_state().status == "failed"
    assert "endpoint unavailable" in browsers.startup_error
    assert all(item.closed.is_set() for item in browsers.bindings.values())
    browsers.runtime.close_browser.assert_not_awaited()


async def test_start_retry_closes_failed_scope_before_replacing_binding(browsers):
    runtime = browsers.runtime
    browsers.bindings["new-thread"] = Binding()
    failed = browsers.bindings["new-thread"]
    pages = [Page("first-start", "first-session"), Page("retry", "retry-session")]

    async def create(**kwargs):
        page = pages.pop(0)
        runtime.pages[page.target] = page
        return page

    runtime.create = AsyncMock(side_effect=create)
    browsers.launch = AsyncMock()
    browsers.layout.side_effect = [TimeoutError("layout failed"), None]
    with pytest.raises(HarnessUiError, match="startup failed"):
        await browsers.start("new-thread", failed.identity)
    scope = failed.scope
    assert scope is not None
    # A failed cleanup must retain ownership for a subsequent explicit retry.
    close_target = runtime.close_target.side_effect
    runtime.close_target.side_effect = BrowserError("close failed")
    with pytest.raises(BrowserError, match="could not be closed"):
        await browsers.start("new-thread", failed.identity, explicit=True)
    assert browsers.bindings["new-thread"] is failed and failed.scope is scope
    runtime.close_target.side_effect = close_target
    state = await browsers.start("new-thread", failed.identity, explicit=True)
    assert scope not in runtime.scopes and "first-start" not in runtime.pages
    await browsers.stop("new-thread", state.session_id)
    assert "retry" not in runtime.pages
    assert set(runtime.pages) == {"thread-a", "thread-b"}


async def test_failed_display_is_not_reused_even_while_chromium_is_alive(browsers, monkeypatch):
    import a13n_harness_ui.browser as module

    browsers.process = Mock(returncode=None, wait=AsyncMock(return_value=0))
    runtime, desktop = browsers.runtime, browsers.desktop
    browsers.failed("VNC exited")
    preparation = AsyncMock(side_effect=RuntimeError("new preparation reached"))
    monkeypatch.setattr(module, "require_browser", preparation)
    with pytest.raises(RuntimeError, match="new preparation reached"):
        await browsers.launch()
    runtime.close.assert_awaited_once()
    desktop.close.assert_awaited_once()
    preparation.assert_awaited_once()
    assert browsers.runtime is None


async def test_viewer_connect_rechecks_stop_after_socket_open(browsers, monkeypatch):
    binding = browsers.bindings["thread-a"]
    access = await browsers.access("thread-a", BrowserAccessRequest(session_id=binding.identity))
    opening, connected, observing, release = (asyncio.Event() for _ in range(4))
    writer = Mock(wait_closed=AsyncMock())

    async def open_socket(path):
        opening.set()
        await connected.wait()
        return AsyncMock(), writer

    async def observe(page, query):
        observing.set()
        await release.wait()
        return BrowserObservation("", "", ())

    monkeypatch.setattr(asyncio, "open_unix_connection", open_socket, raising=False)
    browsers.runtime.observe.side_effect = observe
    operation = asyncio.create_task(browsers.backend("thread-a", binding.identity).observe())
    await observing.wait()
    viewer = asyncio.create_task(browsers.connect("thread-a", access.ticket))
    await opening.wait()
    stopping = asyncio.create_task(browsers.stop("thread-a", binding.identity))
    await binding.closed.wait()
    connected.set()
    try:
        with pytest.raises(HarnessUiError, match="revoked"):
            await asyncio.wait_for(viewer, 1)
        writer.close.assert_called_once()
        assert writer not in browsers.connections
    finally:
        release.set()
        await operation
        await stopping


async def test_takeover_focus_failure_rolls_back_all_scopes(browsers):
    item = browsers.bindings["thread-a"]
    browsers.focus.side_effect = BrowserError("focus failed")
    with pytest.raises(BrowserError, match="focus failed"):
        await browsers.control("thread-a", item.identity, human=True)
    assert not browsers.human_thread and browsers.released.is_set()
    assert not browsers.control_token and not browsers.tickets
    for thread, binding in browsers.bindings.items():
        await browsers.backend(thread, binding.identity).observe()
    browsers.desktop.settle_input.assert_awaited()


async def test_cancelled_takeover_drains_before_resuming(browsers):
    item = browsers.bindings["thread-b"]
    entered, finish = asyncio.Event(), asyncio.Event()

    async def observe(page, query):
        entered.set()
        await finish.wait()
        return BrowserObservation("", "", ())

    browsers.runtime.observe.side_effect = observe
    operation = asyncio.create_task(browsers.backend("thread-b", item.identity).observe())
    await entered.wait()
    takeover = asyncio.create_task(browsers.control("thread-a", browsers.binding("thread-a"), human=True))
    while not item.scope._paused:
        await asyncio.sleep(0)
    takeover.cancel()
    await asyncio.sleep(0)
    assert not takeover.done() and not browsers.released.is_set()
    finish.set()
    await operation
    with pytest.raises(asyncio.CancelledError):
        await takeover
    assert browsers.released.is_set() and not browsers.human_thread
    assert not item.scope._paused
    await browsers.backend("thread-b", item.identity).observe()


async def test_takeover_input_failure_requires_explicit_restart(browsers):
    browsers.desktop.settle_input.side_effect = RuntimeError("display gone")
    with pytest.raises(RuntimeError, match="display gone"):
        await browsers.control("thread-a", browsers.binding("thread-a"), human=True)
    assert browsers.runtime_failed and browsers.released.is_set()
    assert not browsers.human_thread and not browsers.control_token
    assert all(item.status == "failed" for item in browsers.bindings.values())


async def test_pause_failure_waits_for_other_scope_before_retiring(browsers):
    item = browsers.bindings["thread-b"]
    entered, finish = asyncio.Event(), asyncio.Event()

    async def observe(page, query):
        entered.set()
        await finish.wait()
        return BrowserObservation("", "", ())

    browsers.runtime.observe.side_effect = observe
    browsers.bindings["thread-a"].scope.pause = AsyncMock(side_effect=BrowserError("scope closed"))
    operation = asyncio.create_task(browsers.backend("thread-b", item.identity).observe())
    await entered.wait()
    takeover = asyncio.create_task(browsers.control("thread-a", browsers.binding("thread-a"), human=True))
    while not item.scope._paused:
        await asyncio.sleep(0)
    assert not takeover.done() and not browsers.released.is_set()
    finish.set()
    await operation
    with pytest.raises(BrowserError, match="scope closed"):
        await takeover
    assert browsers.runtime_failed and browsers.released.is_set()
    assert all(item.status == "failed" for item in browsers.bindings.values())


@pytest.mark.parametrize("measure_available", [True, False])
async def test_unconfirmed_geometry_preserves_runtime_and_active_control(browsers, measure_available):
    runtime = browsers.runtime
    first = browsers.bindings["thread-a"].page
    second = browsers.bindings["thread-b"].page
    request = await take_geometry(browsers)
    ready = browsers.geometry_changed
    browsers.desktop.resize.side_effect = TimeoutError
    if not measure_available:
        browsers.desktop.measure.side_effect = TimeoutError
        runtime.viewport.side_effect = BrowserError("viewport read failed")

    with pytest.raises(HarnessUiError, match="could not be verified") as raised:
        await browsers.change_geometry("thread-a", request)
    assert raised.value.code == "browser_geometry_unconfirmed"
    assert ready.is_set() and not browsers.runtime_failed and browsers.runtime is runtime
    assert browsers.control_token == request.control_token
    assert all(item.status == "ready" for item in browsers.bindings.values())
    assert first.requires_observation and second.requires_observation
    state = browsers.state("thread-a")
    assert (state.display_size is not None) == measure_available
    assert state.page_viewport is None
    runtime.viewport.assert_not_awaited()
    if not measure_available:
        browsers.desktop.measure.side_effect = None
        browsers.desktop.measure.return_value = (800, 600)
        await browsers.control("thread-a", request.session_id, human=False)
        assert browsers.state("thread-a").display_size == BrowserSize(width=800, height=600)


async def take_geometry(browsers, *, mode="desktop", width=640, height=480):
    state = browsers.state("thread-a")
    takeover = await browsers.control("thread-a", state.session_id, human=True)
    return BrowserGeometryRequest(
        session_id=state.session_id,
        control_episode=takeover.state.control_episode,
        control_token=takeover.control_token,
        runtime_generation=state.runtime_generation,
        mode=mode,
        size=ViewportSize(width=width, height=height),
    )


async def test_desktop_geometry_shrinks_shared_display_and_invalidates_other_threads(browsers):
    runtime = browsers.runtime
    first = browsers.bindings["thread-a"].page
    second = browsers.bindings["thread-b"].page
    browsers.desktop.size = (1600, 1200)

    async def set_display(width, height, *, authorize_write):
        authorize_write()
        browsers.desktop.size = (width, height)

    browsers.desktop.resize.side_effect = set_display
    resize = await take_geometry(browsers)
    for change in (
        {"control_episode": resize.control_episode + 1},
        {"runtime_generation": "old"},
        {"control_token": "old"},
    ):
        with pytest.raises(HarnessUiError):
            await browsers.change_geometry("thread-a", resize.model_copy(update=change))
    browsers.desktop.resize.assert_not_awaited()
    revision = browsers.geometry_revision
    change = await browsers.change_geometry("thread-a", resize)
    assert change.result.status == "ok" and change.result.actual == BrowserSize(width=640, height=480)
    runtime.window_for_target.assert_awaited_once_with(first.target)
    assert not runtime.pages and change.state.page_viewport is None
    assert first.requires_observation and second.requires_observation
    assert browsers.state("thread-b").display_size == change.result.actual
    assert browsers.geometry_revision > revision
    await browsers.control("thread-a", resize.session_id, human=False)


async def test_geometry_expiry_closes_input_before_the_geometry_gate_and_refuses_pending_native_write(browsers):
    resize = await take_geometry(browsers)
    input_transport = Mock()
    disconnected = asyncio.Event()
    input_transport.close.side_effect = disconnected.set
    browsers.controller = input_transport
    browsers.lease_task.cancel()
    entered, proceed = asyncio.Event(), asyncio.Event()
    writes = []

    async def set_display(width, height, *, authorize_write):
        entered.set()
        await proceed.wait()
        authorize_write()
        writes.append((width, height))

    browsers.desktop.resize.side_effect = set_display
    browsers.control_deadline = time.monotonic() + 60
    resize_task = asyncio.create_task(browsers.change_geometry("thread-a", resize))
    await entered.wait()
    browsers.control_deadline = time.monotonic() - 1
    lease_task = asyncio.create_task(browsers.expire_control(resize.control_episode))
    async with asyncio.timeout(1):
        await disconnected.wait()
    assert not resize_task.done() and not lease_task.done()
    proceed.set()
    with pytest.raises(HarnessUiError, match="expired"):
        await resize_task
    await lease_task
    assert writes == [] and browsers.released.is_set()
    browsers.runtime.window_bounds.assert_not_awaited()


async def test_sway_resize_checks_the_lease_after_connecting(monkeypatch):
    socket_opening, finish_connect = asyncio.Event(), asyncio.Event()
    writer = Mock(wait_closed=AsyncMock())

    async def connect(path):
        socket_opening.set()
        await finish_connect.wait()
        return Mock(), writer

    def validate():
        raise BrowserError("Human control has expired.")

    monkeypatch.setattr(asyncio, "open_unix_connection", connect, raising=False)
    pending = asyncio.create_task(
        sway_command({"SWAYSOCK": "/private/sway.sock"}, 1, "fullscreen enable", authorize_write=validate)
    )
    await socket_opening.wait()
    assert not pending.done()
    finish_connect.set()
    with pytest.raises(BrowserError, match="expired"):
        await pending
    writer.write.assert_not_called()
    writer.close.assert_called_once()


async def test_macos_pause_never_grants_remote_input(browsers, monkeypatch):
    from a13n_harness_ui.browser_capture import WindowPreview
    from a13n_harness_ui.browser_macos import MacDesktop

    browsers.desktop = MacDesktop()
    browsers.process = Mock(pid=123)
    item = browsers.bindings["thread-a"]
    item.preview_window = 456
    control = await browsers.control("thread-a", item.identity, human=True)
    from a13n_harness.capabilities.browser.geometry import BrowserResizeResult

    requested = ViewportSize(width=640, height=480)
    actual = BrowserSize(width=640, height=480)
    resize = AsyncMock(return_value=BrowserResizeResult(status="ok", requested=requested, actual=actual))
    browsers.runtime.resize_viewport = resize
    geometry = await browsers.change_geometry(
        "thread-a",
        BrowserGeometryRequest(
            session_id=item.identity,
            control_token=control.control_token,
            control_episode=control.state.control_episode,
            runtime_generation=control.state.runtime_generation,
            mode="viewport",
            size=requested,
        ),
    )
    assert geometry.result.actual == actual
    resize.assert_awaited_once()
    access = await browsers.access(
        "thread-a",
        BrowserAccessRequest(
            session_id=item.identity,
            control_token=control.control_token,
        ),
    )
    assert access.protocol == "jpeg" and not access.control and not access.password
    viewer = Mock(spec=WindowPreview, wait_closed=AsyncMock())
    start = AsyncMock(return_value=viewer)
    monkeypatch.setattr(WindowPreview, "start", start)
    assert await browsers.connect("thread-a", access.ticket) is viewer
    start.assert_awaited_once_with(123, 456)
    assert browsers.controller is None
    await browsers.control("thread-a", item.identity, human=False)
    viewer.close.assert_called()
    viewer.wait_closed.assert_awaited_once()
    assert item.page.requires_observation and browsers.released.is_set()


async def test_macos_missing_window_never_falls_back_to_another_window(browsers, monkeypatch):
    from a13n_harness_ui.browser_capture import WindowPreview
    from a13n_harness_ui.browser_macos import MacDesktop

    browsers.desktop = MacDesktop()
    browsers.process = Mock(pid=123)
    start = AsyncMock()
    monkeypatch.setattr(WindowPreview, "start", start)
    item = browsers.bindings["thread-a"]
    access = await browsers.access("thread-a", BrowserAccessRequest(session_id=item.identity))
    with pytest.raises(HarnessUiError, match="Window preview unavailable"):
        await browsers.connect("thread-a", access.ticket)
    start.assert_not_awaited()
    assert item.status == "ready"


async def test_auto_prepare_is_once_and_admission_allocates_no_pages(browsers):
    browsers.launch = AsyncMock()
    browsers.runtime.create = AsyncMock()
    await asyncio.gather(browsers.prepare(), browsers.prepare())
    first, second = await asyncio.gather(browsers.admit("new-thread"), browsers.admit("new-thread"))
    assert first == second and first
    browsers.launch.assert_awaited_once()
    browsers.runtime.create.assert_not_awaited()
    assert browsers.state("new-thread").page_count == 0
    assert browsers.state("new-thread").status == "ready"


@pytest.mark.parametrize("available,mode", [(False, "auto"), (True, "disabled")])
async def test_auto_policy_gates_preparation_and_admission(tmp_path, available, mode):
    from a13n_harness_ui.configuration.models import BrowserConfiguration

    host = HostBrowsers(
        root=tmp_path, available=available, authorize=AsyncMock(), configuration=BrowserConfiguration(mode=mode)
    )
    host.launch = AsyncMock()
    await host.prepare()
    assert await host.admit("thread") is None
    assert host.state("thread").status == "disabled"
    host.launch.assert_not_awaited()


async def test_failed_preparation_is_optional_and_explicit_open_retries(browsers):
    browsers.launch = AsyncMock(side_effect=BrowserError("Missing runtime"))
    await browsers.prepare()
    assert await browsers.admit("new-thread") is None
    assert browsers.state("new-thread").error == "Missing runtime"
    browsers.launch.assert_awaited_once()

    async def recover():
        browsers.runtime_failed = False

    browsers.launch = AsyncMock(side_effect=recover)
    page = Page("first", "first-session")
    browsers.runtime.pages[page.target] = page
    browsers.runtime.create = AsyncMock(return_value=page)
    opened = await browsers.open("new-thread")
    assert opened.status == "ready" and opened.page_count == 1
    assert browsers.startup_error is None
    browsers.runtime.create.assert_awaited_once()


@pytest.mark.parametrize("action", ["navigate", "new"])
async def test_close_pages_preserves_run_binding_and_can_reopen(browsers, action):
    identity = browsers.state("thread-a").session_id
    backend = browsers.backend("thread-a", identity)
    other = browsers.bindings["thread-b"].page
    closed = await browsers.close_pages("thread-a", identity)
    assert closed.session_id == identity and closed.page_count == 0
    assert not browsers.bindings["thread-a"].closed.is_set()
    assert browsers.bindings["thread-b"].page is other
    page = Page("replacement", "replacement-session")
    browsers.runtime.pages[page.target] = page
    browsers.runtime.create = AsyncMock(return_value=page)
    if action == "navigate":

        async def observe(page, query=None):
            page.requires_observation = False
            return BrowserObservation("", "", ())

        browsers.runtime.observe = AsyncMock(side_effect=observe)
        await backend.navigate("https://example.com")
        browsers.runtime.navigate.assert_awaited_once()
    else:
        await backend.tabs("new")
    assert browsers.state("thread-a").page_count == 1
    assert browsers.state("thread-a").session_id == identity


async def test_auto_admission_during_takeover_retains_handback_barrier(browsers):
    browsers.launch = AsyncMock()
    await browsers.control("thread-a", browsers.state("thread-a").session_id, human=True)
    identity = await browsers.admit("new-thread")
    assert identity
    backend = browsers.backend("new-thread", identity)
    with pytest.raises(HarnessUiError, match="user controls"):
        await backend.tabs("new")
    await browsers.control("thread-a", browsers.state("thread-a").session_id, human=False)
    assert await backend.tabs("list") == ()


async def test_handback_notifies_only_tool_blocked_threads_after_native_release(browsers):
    from functools import partial

    from a13n_harness.capabilities import BrowserUseCapability
    from anyio import create_task_group, wait_all_tasks_blocked

    a = browsers.bindings["thread-a"]
    b = browsers.bindings["thread-b"]
    delivered = []

    async def deliver(thread, prompt, current):
        assert current() and not browsers.human_thread
        assert browsers.released.is_set()
        assert not browsers.control_token
        assert b.page.requires_observation
        delivered.append(thread)
        return True

    browsers.handback.deliver = deliver
    async with create_task_group() as group:
        browsers.handback.start(group)
        await browsers.control("thread-a", a.identity, human=True)
        tools = (
            BrowserUseCapability(
                browsers.backend("thread-b", b.identity),
                on_human_control=partial(browsers.handback.blocked, "thread-b"),
            )
            .get_toolset()
            .tools
        )
        for tool in ("browser_observe", "browser_screenshot"):
            result = await tools[tool].function_schema.call({}, None)
            text = result.return_value if tool == "browser_screenshot" else result
            assert "notification is registered" in text
        assert not delivered
        await browsers.control("thread-b", b.identity, human=False)
        await wait_all_tasks_blocked()
        assert delivered == ["thread-b"]
        browsers.handback.stop()


@pytest.fixture
def lease_clock(monkeypatch):
    from types import SimpleNamespace

    from a13n_harness_ui import browser as module

    clock = SimpleNamespace(now=100.0, sleeps=asyncio.Queue())

    async def sleep(delay):
        wake = asyncio.Event()
        clock.sleeps.put_nowait((delay, wake))
        await wake.wait()

    monkeypatch.setattr(module, "time", SimpleNamespace(monotonic=lambda: clock.now))
    monkeypatch.setattr(module, "asyncio", SimpleNamespace(**(vars(asyncio) | {"sleep": sleep})))
    monkeypatch.setattr(module, "CONTROL_LEASE_SECONDS", 60)
    return clock


async def test_control_lease_expires_after_controller_disconnect(browsers, lease_clock):
    identity = browsers.state("thread-a").session_id
    await browsers.control("thread-a", identity, human=True)
    writer = Mock(wait_closed=AsyncMock())
    browsers.controller = writer
    browsers.connections[writer] = "thread-a"
    await browsers.disconnect(writer)
    assert not browsers.control_token and not browsers.released.is_set()
    delay, wake = await asyncio.wait_for(lease_clock.sleeps.get(), 5)
    assert delay == 60
    lease_clock.now = 160
    wake.set()
    await asyncio.wait_for(browsers.released.wait(), 1)
    assert browsers.state("thread-a").control == "agent"
    assert browsers.state("thread-a").control_remaining_seconds is None


async def test_control_lease_renewal_and_late_request(browsers, lease_clock):
    identity = browsers.state("thread-a").session_id
    control = await browsers.control("thread-a", identity, human=True)
    request = BrowserAccessRequest(session_id=identity, control_token=control.control_token)
    delay, old_wake = await asyncio.wait_for(lease_clock.sleeps.get(), 5)
    assert delay == 60
    lease_clock.now = 130
    renewed = await browsers.renew_control("thread-a", request)
    assert renewed.control_remaining_seconds == 60
    assert browsers.control_deadline == 190
    lease_clock.now = 160
    old_wake.set()
    # Reaching the next sleep proves the old wake was processed under the renewed deadline.
    delay, renewed_wake = await asyncio.wait_for(lease_clock.sleeps.get(), 5)
    assert delay == 30
    assert not browsers.released.is_set()
    lease_clock.now = 190
    renewed_wake.set()
    await asyncio.wait_for(browsers.released.wait(), 1)
    with pytest.raises(HarnessUiError):
        await browsers.renew_control("thread-a", request)


async def test_expired_control_cannot_renew_before_timer_finishes(browsers):
    import time

    identity = browsers.state("thread-a").session_id
    control = await browsers.control("thread-a", identity, human=True)
    request = BrowserAccessRequest(session_id=identity, control_token=control.control_token)
    browsers.control_deadline = time.monotonic() - 1
    assert browsers.control_token == control.control_token
    assert browsers.lease_task and not browsers.lease_task.done()
    with pytest.raises(HarnessUiError, match="expired"):
        await browsers.renew_control("thread-a", request)
    assert browsers.control_token == control.control_token and not browsers.released.is_set()


async def test_old_episode_cannot_release_transferred_control(browsers):
    first = browsers.state("thread-a").session_id
    second = browsers.state("thread-b").session_id
    control = await browsers.control("thread-a", first, human=True)
    old_episode = browsers.control_episode
    await browsers.control("thread-b", second, human=True)
    await browsers.expire_control(old_episode)
    assert browsers.human_thread == "thread-b" and not browsers.released.is_set()
    with pytest.raises(HarnessUiError):
        await browsers.renew_control(
            "thread-a", BrowserAccessRequest(session_id=first, control_token=control.control_token)
        )
    await browsers.control("thread-b", second, human=False)
    assert browsers.released.is_set()


async def test_lease_expiry_keeps_barrier_during_input_drain(browsers, lease_clock):
    identity = browsers.state("thread-a").session_id
    await browsers.control("thread-a", identity, human=True)
    entered, finish = asyncio.Event(), asyncio.Event()

    async def settle():
        entered.set()
        await finish.wait()

    browsers.desktop.settle_input = AsyncMock(side_effect=settle)
    delay, wake = await asyncio.wait_for(lease_clock.sleeps.get(), 5)
    assert delay == 60
    lease_clock.now = 160
    wake.set()
    await asyncio.wait_for(entered.wait(), 1)
    assert not browsers.released.is_set()
    state = browsers.state("thread-a")
    assert state.control == "human" and state.control_remaining_seconds == 0
    finish.set()
    await asyncio.wait_for(browsers.released.wait(), 1)


async def test_stale_handback_does_not_release_transferred_episode(browsers):
    first = browsers.state("thread-a").session_id
    second = browsers.state("thread-b").session_id
    old = (await browsers.control("thread-a", first, human=True)).state.control_episode
    await browsers.control("thread-b", second, human=True)
    with pytest.raises(HarnessUiError):
        await browsers.control("thread-a", first, human=False, episode=old)
    assert browsers.human_thread == "thread-b" and not browsers.released.is_set()
    current = browsers.state("thread-a").control_episode
    await browsers.control("thread-a", first, human=False, episode=current)
    assert browsers.released.is_set()


async def test_expiry_notifies_only_blocked_threads_after_handback(browsers, monkeypatch):
    from a13n_harness_ui import browser as module
    from a13n_harness_ui.browser_handback import HANDBACK
    from anyio import create_task_group

    monkeypatch.setattr(module, "CONTROL_LEASE_SECONDS", 0.05)
    delivered = []
    notice = asyncio.Event()

    async def deliver(thread, prompt, current):
        assert browsers.released.is_set() and current()
        delivered.append((thread, prompt))
        notice.set()
        return True

    browsers.handback.deliver = deliver
    async with create_task_group() as group:
        browsers.handback.start(group)
        await browsers.control("thread-a", browsers.state("thread-a").session_id, human=True)
        browsers.handback.blocked("thread-b")
        browsers.handback.blocked("thread-b")
        await asyncio.wait_for(notice.wait(), 1)
        assert delivered == [
            ("thread-b", HANDBACK + " Final desktop: 1366x1024 pixels. Selected viewport: 1280x720 CSS pixels.")
        ]
        browsers.handback.stop()


async def test_runtime_teardown_revokes_admission_before_waiting(browsers):
    entered, release = asyncio.Event(), asyncio.Event()

    async def settle():
        entered.set()
        await release.wait()

    browsers.settle_viewers = settle
    task = asyncio.create_task(browsers.close_runtime())
    try:
        await entered.wait()
        assert browsers.runtime is not None
        assert not browsers.runtime_ready
        assert await browsers.admit("new-thread") is None
        assert "new-thread" not in browsers.bindings
    finally:
        release.set()
        await task


@pytest.mark.parametrize("status,command", [("ready", "stop"), ("failed", "stop"), ("failed", "start")])
async def test_admission_skips_binding_until_lifecycle_cleanup_finishes(browsers, status, command):
    item = browsers.bindings["thread-a"]
    item.status = status
    entered, release = asyncio.Event(), asyncio.Event()
    close = item.scope.close

    async def delayed_close():
        entered.set()
        await release.wait()
        await close()

    item.scope.close = delayed_close
    browsers.launch = AsyncMock()
    page = Page("replacement", "replacement-session")
    browsers.runtime.pages[page.target] = page
    browsers.runtime.create = AsyncMock(return_value=page)
    task = asyncio.create_task(
        browsers.stop("thread-a", item.identity)
        if command == "stop"
        else browsers.start("thread-a", item.identity, explicit=True)
    )
    try:
        await entered.wait()
        assert await browsers.admit("thread-a") is None
        assert browsers.bindings["thread-a"] is item
        assert await browsers.admit("thread-b")
    finally:
        release.set()
        await task
    identity = await browsers.admit("thread-a")
    assert identity and identity != item.identity
    assert browsers.checked("thread-a", identity).status == "ready"


@pytest.mark.parametrize("tool", ["js", "cdp"])
async def test_programming_forwarding_keeps_thread_page_and_live_authorization(browsers, tool):
    backend = browsers.backend("thread-a", browsers.state("thread-a").session_id)
    page = browsers.bindings["thread-a"].page
    browsers.runtime.send.return_value = {"result": {"value": "ok"}}
    browsers.runtime.send.side_effect = None
    if tool == "js":
        assert await backend.js("document.title") == "ok"
    else:
        assert await backend.cdp("DOM.getDocument", {"depth": 0}) == {"result": {"value": "ok"}}
    assert browsers.runtime.send.call_args.args[-1] is page
    browsers.authorize.assert_awaited_with("thread-a")
    browsers.authorize.side_effect = BrowserError("Revoked")
    before = browsers.runtime.send.await_count
    with pytest.raises(BrowserError, match="Revoked"):
        if tool == "js":
            await backend.js("1")
        else:
            await backend.cdp("DOM.getDocument")
    assert browsers.runtime.send.await_count == before


@pytest.mark.parametrize("measurement", ["matched", "unavailable", "restarted"])
async def test_lost_remote_resize_response_remeasures_exact_attachment(browsers, monkeypatch, measurement):
    from a13n_harness_ui.browser_drivers import A13nRuntimeDriver, RuntimeDescription
    from a13n_harness_ui.configuration.models import A13nRuntimeBrowserBackend

    config = A13nRuntimeBrowserBackend(
        kind="a13n_runtime", base_url="http://localhost:1", authentication={"kind": "api_key", "env": "RUNTIME_KEY"}
    )
    driver = browsers.driver = A13nRuntimeDriver(config, None)
    browsers.desktop = None
    driver.description = RuntimeDescription.model_validate(
        {
            "runtime_id": "original",
            "owner_epoch": 1,
            "phase": "ready",
            "protocol_version": 1,
            "viewer_generation": "viewer",
            "display_size": {"width": 1280, "height": 800},
            "capabilities": {"observer": True, "clipboard": "none", "desktop_resize": True, "viewer_path": "/viewer"},
        }
    )
    driver.size = driver.description.display_size
    expected = BrowserSize(width=900, height=700)
    resize = AsyncMock(side_effect=BrowserError("response lost"))
    monkeypatch.setattr(driver, "owner_request", resize)
    monkeypatch.setattr(driver, "take_control", AsyncMock())
    request = await take_geometry(browsers, width=900, height=700)
    stamp = driver.description.model_copy(
        update={
            "display_size": None if measurement == "unavailable" else expected,
            "runtime_id": "new" if measurement == "restarted" else "original",
        }
    )
    describe = AsyncMock(return_value=stamp)
    monkeypatch.setattr(driver, "describe", describe)
    monkeypatch.setattr(driver, "grants", {"control": Mock(seq=1)})
    with pytest.raises(HarnessUiError, match="could not be verified"):
        await browsers.change_geometry("thread-a", request)
    resize.assert_awaited_once_with("geometry", size={"width": 900, "height": 700}, seq=1)
    describe.assert_awaited_once()
    assert browsers.display_size() == (expected if measurement == "matched" else None)
    assert browsers.control_token == request.control_token
    assert all(binding.page.requires_observation for binding in browsers.bindings.values())
    browsers.clear_lease()


async def test_handback_preserves_other_thread_popup_opened_during_restore(browsers):
    identity = browsers.state("thread-a").session_id
    await browsers.control("thread-a", identity, human=True)
    runtime = browsers.runtime
    send = runtime.send.side_effect
    opened_popup = False

    async def spawn_popup_during_enable(method, params=None, **kwargs):
        nonlocal opened_popup
        if method == "Page.enable" and kwargs["page"].target == "thread-a" and not opened_popup:
            opened_popup = True
            runtime._created({"targetInfo": {"type": "page", "targetId": "popup-b", "openerId": "thread-b"}}, None)
        return await send(method, params, **kwargs)

    runtime.send.side_effect = spawn_popup_during_enable
    await browsers.control("thread-a", identity, human=False)
    assert browsers.owners["popup-b"] == "thread-b"
    assert "popup-b" not in browsers.human_tabs

    await browsers.control("thread-a", identity, human=True)
    await browsers.control("thread-a", identity, human=False)
    assert browsers.owners["popup-b"] == "thread-b"
    assert "popup-b" in browsers.bindings["thread-b"].scope.targets
    assert "popup-b" not in browsers.bindings["thread-a"].scope.targets


async def test_handback_sync_does_not_reclaim_tab_closed_mid_visibility_check(browsers):
    runtime = browsers.runtime
    scope_a = browsers.bindings["thread-a"].scope
    extra = Page("extra-a", "session-extra-a")
    runtime.pages[extra.target] = extra
    runtime.attach_locks[extra.target] = asyncio.Lock()
    scope_a.claim_host_target(extra.target, select=False)
    identity = browsers.state("thread-a").session_id
    await browsers.control("thread-a", identity, human=True)

    extra_closed = asyncio.Event()

    async def visibility(page, expression):
        if page.target == "extra-a":
            await runtime.close_target("extra-a")
            extra_closed.set()
            return {"visible": True, "focused": True}
        if page.target == "thread-a":
            await extra_closed.wait()
            return {"visible": True, "focused": False}
        return {}

    runtime.evaluate.side_effect = visibility
    await browsers.control("thread-a", identity, human=False)
    assert "extra-a" not in scope_a.targets
    assert "extra-a" not in browsers.owners
    assert browsers.bindings["thread-a"].selected_target == "thread-a"
    assert browsers.bindings["thread-a"].page is runtime.pages["thread-a"]


async def test_local_wayland_desktop_resize_resolves_unique_new_window_without_attaching(browsers, monkeypatch):
    from a13n_harness_ui import browser as module

    desktop = browsers.desktop = VncDesktop(
        VncExecutable(kind="wayvnc", path="/usr/bin/wayvnc", source="custom", display_server="/usr/bin/sway")
    )
    desktop.wayland_output = "HEADLESS-1"
    desktop.settle_input = AsyncMock()
    desktop.close = AsyncMock()
    desktop.resize = AsyncMock()
    desktop.measure = AsyncMock(side_effect=lambda: desktop.size)
    browsers.native_windows = {7: 101}
    sway_win = AsyncMock(return_value={101: "Original", 202: "Dragged"})
    sway_cmd = AsyncMock()
    monkeypatch.setattr(module, "sway_windows", sway_win)
    monkeypatch.setattr(module, "sway_command", sway_cmd)

    identity = browsers.state("thread-a").session_id
    control = await browsers.control("thread-a", identity, human=True)
    assert not browsers.runtime.pages
    browsers.runtime.window_for_target.return_value = {"windowId": 8}

    request = BrowserGeometryRequest(
        session_id=identity,
        control_token=control.control_token,
        control_episode=control.state.control_episode,
        runtime_generation=control.state.runtime_generation,
        mode="desktop",
        size=ViewportSize(width=1200, height=800),
    )
    change = await browsers.change_geometry("thread-a", request)
    assert change.result.status in {"ok", "clamped"}
    assert not browsers.runtime.pages
    assert browsers.native_windows[8] == 202
    sway_cmd.assert_awaited_once()
    assert sway_cmd.await_args.args[1:3] == (202, "fullscreen enable")

    browsers.runtime.window_for_target.return_value = {"windowId": 9}
    sway_win.return_value = {101: "Original", 202: "Dragged", 303: "Ambiguous A", 304: "Ambiguous B"}
    with pytest.raises(HarnessUiError, match="unavailable"):
        await browsers.change_geometry("thread-a", request)
    assert not browsers.runtime.pages
    browsers.clear_lease()


async def test_local_handback_releases_keys_only_for_reattached_non_dialog_pages(browsers, monkeypatch):
    identity = browsers.state("thread-a").session_id
    await browsers.control("thread-a", identity, human=True)
    runtime = browsers.runtime
    runtime.release_keys.reset_mock()
    send = runtime.send.side_effect
    original_attach = runtime.attach

    async def short_timeout_attach(target, url="about:blank", *, enable_timeout=None):
        return await original_attach(target, url, enable_timeout=0.02 if enable_timeout else None)

    async def block_thread_b(method, params=None, **kwargs):
        if method == "Page.enable" and kwargs["page"].target == "thread-b":
            await asyncio.Future()
        return await send(method, params, **kwargs)

    monkeypatch.setattr(runtime, "attach", short_timeout_attach)
    runtime.send.side_effect = block_thread_b
    await browsers.control("thread-a", identity, human=False)
    assert "thread-a" in runtime.pages and "thread-b" not in runtime.pages
    runtime.release_keys.assert_awaited_once_with(runtime.pages["thread-a"])
    assert browsers.released.is_set() and not browsers.runtime_failed


async def test_handback_preserves_dialog_blocked_selection_when_sibling_is_visible_but_unfocused(browsers, monkeypatch):
    runtime = browsers.runtime
    scope_a = browsers.bindings["thread-a"].scope
    sibling = Page("sibling-a", "session-sibling-a")
    runtime.pages[sibling.target] = sibling
    runtime.attach_locks[sibling.target] = asyncio.Lock()
    scope_a.claim_host_target(sibling.target, select=False)
    identity = browsers.state("thread-a").session_id
    await browsers.control("thread-a", identity, human=True)

    send = runtime.send.side_effect
    original_attach = runtime.attach

    async def short_timeout_attach(target, url="about:blank", *, enable_timeout=None):
        return await original_attach(target, url, enable_timeout=0.02 if enable_timeout else None)

    async def block_selected(method, params=None, **kwargs):
        if method == "Page.enable" and kwargs["page"].target == "thread-a":
            await asyncio.Future()
        return await send(method, params, **kwargs)

    monkeypatch.setattr(runtime, "attach", short_timeout_attach)
    runtime.send.side_effect = block_selected
    runtime.evaluate.side_effect = lambda page, expression: {"visible": True, "focused": False}

    await browsers.control("thread-a", identity, human=False)
    assert browsers.bindings["thread-a"].selected_target == "thread-a"
    assert "thread-a" not in runtime.pages and "sibling-a" in runtime.pages

    # Positive focus evidence on the sibling still updates selection.
    await browsers.control("thread-a", identity, human=True)
    runtime.evaluate.side_effect = lambda page, expression: {
        "visible": True,
        "focused": page.target == "sibling-a",
    }
    await browsers.control("thread-a", identity, human=False)
    assert browsers.bindings["thread-a"].selected_target == "sibling-a"


async def test_handback_restore_settles_sibling_tasks_before_failing(browsers):
    identity = browsers.state("thread-a").session_id
    await browsers.control("thread-a", identity, human=True)
    runtime = browsers.runtime
    send = runtime.send.side_effect
    sibling_started = asyncio.Event()
    sibling_done = False

    async def fail_a_slow_b(method, params=None, **kwargs):
        nonlocal sibling_done
        if method == "Page.enable" and kwargs["page"].target == "thread-b":
            sibling_started.set()
            await asyncio.sleep(0.03)
            result = await send(method, params, **kwargs)
            sibling_done = True
            return result
        if method == "Page.enable" and kwargs["page"].target == "thread-a":
            await sibling_started.wait()
            raise BrowserError("attach failed on a")
        return await send(method, params, **kwargs)

    runtime.send.side_effect = fail_a_slow_b
    with pytest.raises(BrowserError, match="attach failed on a"):
        await browsers.control("thread-a", identity, human=False)
    assert sibling_done
    assert browsers.runtime_failed


async def test_wayland_takeover_succeeds_when_dialog_blocks_window_title_lookup(browsers, monkeypatch):
    from a13n_harness_ui import browser as module

    desktop = browsers.desktop = VncDesktop(
        VncExecutable(kind="wayvnc", path="/usr/bin/wayvnc", source="custom", display_server="/usr/bin/sway")
    )
    desktop.wayland_output = "HEADLESS-1"
    desktop.settle_input = AsyncMock()
    desktop.close = AsyncMock()
    desktop.resize = AsyncMock()
    desktop.measure = AsyncMock(side_effect=lambda: desktop.size)
    browsers.focus = HostBrowsers.focus.__get__(browsers, HostBrowsers)
    browsers.native_windows = {}
    monkeypatch.setattr(module, "sway_windows", AsyncMock(return_value={101: "A", 202: "B"}))
    monkeypatch.setattr(module, "sway_command", AsyncMock())

    browsers.bindings["thread-a"].page.dialog = {"type": "alert", "message": "Blocking"}
    identity = browsers.state("thread-a").session_id
    result = await browsers.control("thread-a", identity, human=True)
    assert result.state.control == "human"
    assert not browsers.runtime.pages
    browsers.runtime.activate.assert_awaited_once()
    browsers.clear_lease()


async def test_local_auto_startup_stays_lazy_until_first_browser_use(tmp_path, monkeypatch):
    from a13n_harness_ui import browser as module
    from a13n_harness_ui.browser_context import BrowserContextCapability
    from a13n_harness_ui.browser_setup import BrowserExecutable, BrowserSetup

    preparation = BrowserSetup(
        platform="macos",
        supported=True,
        ready=True,
        browser=BrowserExecutable(name="Chrome", path="/Applications/Chrome", source="system"),
    )
    require = AsyncMock(return_value=preparation)
    monkeypatch.setattr(module, "require_browser", require)
    host = HostBrowsers(root=tmp_path, available=True, authorize=AsyncMock())
    runtime = Chromium(Mock())
    runtime.close = AsyncMock()
    page = Page("lazy-target", "lazy-session")
    runtime.pages[page.target] = page
    runtime.send = AsyncMock(return_value={"targetInfos": [{"type": "page", "targetId": page.target}]})
    runtime.create = AsyncMock(return_value=page)

    async def observe(target_page, query=None):
        target_page.requires_observation = False
        return BrowserObservation("", "", ())

    runtime.observe = AsyncMock(side_effect=observe)
    runtime.navigate = AsyncMock(return_value="Navigated")
    runtime.viewport = AsyncMock(return_value=BrowserSize(width=1280, height=720))

    async def launch() -> None:
        host.runtime = runtime
        host.runtime_failed = False

    host.launch = AsyncMock(side_effect=launch)
    host.focus = AsyncMock()
    host.layout = AsyncMock()

    await host.prepare_startup()
    require.assert_awaited_once()
    host.launch.assert_not_awaited()
    assert host.runtime_state().status == "ready"
    assert host.state("thread-lazy").status == "enabled"

    binding = await host.admit("thread-lazy")
    assert binding is not None
    host.launch.assert_not_awaited()

    backend = host.backend("thread-lazy", binding)
    context = BrowserContextCapability(backend)
    assert await context.availability() is True
    assert await backend.tabs("list") == ()
    host.launch.assert_not_awaited()

    await backend.navigate("https://example.com")
    host.launch.assert_awaited_once()
    runtime.create.assert_awaited_once()
    runtime.navigate.assert_awaited_once()


async def test_reclaim_local_profile_cleans_stale_locks_and_only_verified_orphans(tmp_path, monkeypatch):
    import socket

    from a13n_harness_ui import browser_drivers as drivers

    profile = tmp_path / "profile"
    profile.mkdir()
    (profile / "SingletonLock").symlink_to(f"{socket.gethostname()}-999991")
    (profile / "SingletonCookie").write_text("cookie")
    (profile / "SingletonSocket").write_text("socket")
    monkeypatch.setattr(drivers, "_process_alive", lambda pid: False)

    await drivers.reclaim_local_profile(profile)
    for name in ("SingletonLock", "SingletonCookie", "SingletonSocket"):
        assert not (profile / name).exists()

    # A live process that does NOT own this exact --user-data-dir must never be killed.
    (profile / "SingletonLock").symlink_to(f"{socket.gethostname()}-42424")
    terminate_pid = AsyncMock()
    monkeypatch.setattr(drivers, "_process_alive", lambda pid: pid == 42424)
    monkeypatch.setattr(drivers, "_process_owns_profile", AsyncMock(return_value=False))
    monkeypatch.setattr(drivers, "_terminate_pid", terminate_pid)
    await drivers.reclaim_local_profile(profile)
    terminate_pid.assert_not_awaited()
    assert (profile / "SingletonLock").is_symlink()

    # A verified orphaned Harness browser owning this profile is terminated and its lock removed.
    alive = {42424}

    async def kill_orphan(pid: int) -> None:
        alive.discard(pid)

    monkeypatch.setattr(drivers, "_process_alive", lambda pid: pid in alive)
    monkeypatch.setattr(drivers, "_process_owns_profile", AsyncMock(return_value=True))
    monkeypatch.setattr(drivers, "_terminate_pid", AsyncMock(side_effect=kill_orphan))
    await drivers.reclaim_local_profile(profile)
    assert 42424 not in alive
    assert not (profile / "SingletonLock").exists()


async def test_keepalive_close_cleans_up_local_chromium_process(browsers):
    browsers.keepalive = "keepalive-target"
    browsers.process = Mock(returncode=None, wait=AsyncMock(return_value=0))
    browsers.close_runtime = AsyncMock()
    browsers.page_closed("keepalive-target")
    assert browsers.runtime_failed
    assert browsers._cleanup_task is not None
    await browsers._cleanup_task
    browsers.close_runtime.assert_awaited_once()


async def test_chromium_exit_code_zero_reports_profile_lock_conflict(tmp_path, monkeypatch):
    import a13n_harness_ui.browser as module
    from a13n_harness_ui.browser_setup import BrowserExecutable, BrowserSetup

    host = HostBrowsers(root=tmp_path, available=True, authorize=AsyncMock())
    desktop = AsyncMock()
    desktop.env = {}
    desktop.chromium_arguments = ()
    preparation = BrowserSetup(
        platform="macos",
        supported=True,
        ready=True,
        browser=BrowserExecutable(name="Chrome", path="/Applications/Chrome", source="custom"),
    )
    monkeypatch.setattr(module, "require_browser", AsyncMock(return_value=preparation))
    monkeypatch.setattr(module, "MacDesktop", Mock(return_value=desktop))
    monkeypatch.setattr(asyncio, "create_subprocess_exec", AsyncMock(return_value=Mock(pid=12345, returncode=0)))
    with pytest.raises(RuntimeError, match="code 0"):
        await host.launch()
