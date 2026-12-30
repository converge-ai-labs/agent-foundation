import asyncio
import json
import logging
from collections.abc import Awaitable, Callable

import anyio
import pytest
from a13n_harness.capabilities.browser import BrowserError
from a13n_harness.capabilities.browser.cdp import BrowserCdpTransport, Chromium, Page
from a13n_harness.capabilities.browser.scope import CdpBrowserBackend
from websockets.exceptions import ConnectionClosedError

pytestmark = pytest.mark.anyio


class MemoryTransport:
    def __init__(self) -> None:
        self.connected = True
        self.close_code: int | None = None
        self.closed = asyncio.Event()
        self.close_count = 0
        self.incoming: asyncio.Queue[str | bytes | Exception] = asyncio.Queue()
        self.outgoing: asyncio.Queue[dict] = asyncio.Queue()
        self.on_send: Callable[[dict], Awaitable[None]] | None = None

    async def send(self, message: str) -> None:
        request = json.loads(message)
        self.outgoing.put_nowait(request)
        if self.on_send is not None:
            await self.on_send(request)

    async def recv(self) -> str | bytes:
        frame = await self.incoming.get()
        if isinstance(frame, Exception):
            raise frame
        return frame

    async def close(self) -> None:
        self.close_count += 1
        self.connected = False
        self.closed.set()

    def reply(self, request: dict, **body: object) -> None:
        self.incoming.put_nowait(json.dumps({"id": request["id"], **body}).encode())


@pytest.mark.parametrize("discover_targets", [False, True])
async def test_injected_transport_verifies_browser_and_dispatches_commands_and_events(discover_targets):
    transport = MemoryTransport()
    injected: BrowserCdpTransport = transport
    bootstrap = []

    async def start(request):
        bootstrap.append(request)
        result = {"browserContextIds": ["context"]} if request["method"] == "Target.getBrowserContexts" else {}
        transport.reply(request, result=result)

    transport.on_send = start
    async with asyncio.timeout(2):
        browser = await Chromium.from_transport(injected, verify_browser=True, discover_targets=discover_targets)
        assert browser.connected
        assert browser.transport_close_code is None
        assert bootstrap[0]["method"] == "Target.getBrowserContexts"
        assert [(r["method"], r["params"]) for r in bootstrap[1:]] == (
            [("Target.setDiscoverTargets", {"discover": True})] if discover_targets else []
        )

        transport.on_send = None
        for _ in bootstrap:
            transport.outgoing.get_nowait()
        page = Page("target", "session")
        browser.pages[page.target] = page
        pending = asyncio.create_task(browser.send("Page.getFrameTree", page=page))
        request = await transport.outgoing.get()
        assert request["method"] == "Page.getFrameTree" and request["sessionId"] == page.session
        transport.incoming.put_nowait(
            json.dumps({"method": "Page.domContentEventFired", "sessionId": page.session, "params": {"timestamp": 1}})
        )
        transport.reply(request, result={"frameTree": {"frame": {"id": "root"}}})
        assert await pending == {"frameTree": {"frame": {"id": "root"}}}
        assert page.loaded.is_set()

        disconnected = asyncio.create_task(browser.wait_disconnected())
        transport.close_code = 4003
        transport.connected = False
        assert not browser.connected  # The injected connection can report closed before recv processes EOF.
        transport.incoming.put_nowait(EOFError())
        await disconnected
        assert browser.transport_close_code == 4003
        await browser.close()
        assert transport.close_count == 1


@pytest.mark.parametrize(
    ("verify", "response"),
    [
        (True, {"result": {}}),
        (True, {"error": {"message": "private-endpoint"}}),
        (False, {"error": {"message": "private-endpoint"}}),
        (False, EOFError("private-endpoint")),
        (False, None),  # No response before the startup deadline.
    ],
)
async def test_injected_startup_failure_closes_transport_and_redacts_details(verify, response, caplog):
    transport = MemoryTransport()
    caplog.set_level(logging.DEBUG)

    async def start(request):
        if isinstance(response, Exception):
            transport.incoming.put_nowait(response)
        elif response is not None:
            transport.reply(request, **response)

    transport.on_send = start
    async with asyncio.timeout(2):
        with pytest.raises(BrowserError, match="Cannot initialize") as error:
            await Chromium.from_transport(transport, verify_browser=verify, timeout=0.05)
    assert not transport.connected and transport.close_count == 1
    request = transport.outgoing.get_nowait()
    assert request["method"] == ("Target.getBrowserContexts" if verify else "Target.setDiscoverTargets")
    assert transport.outgoing.empty()
    assert "private-endpoint" not in str(error.value)
    assert "private-endpoint" not in caplog.text


@pytest.mark.parametrize("failure", [EOFError, OSError, lambda: ConnectionClosedError(None, None)])
async def test_injected_receive_failure_settles_all_inflight_calls(failure):
    transport = MemoryTransport()

    async def pause_second_write(request):
        if request["method"] == "Page.reload":
            await transport.closed.wait()
            raise EOFError()

    transport.on_send = pause_second_write
    async with asyncio.timeout(2):
        browser = await Chromium.from_transport(transport, discover_targets=False)
        assert transport.outgoing.empty()
        first = asyncio.create_task(browser.send("Page.navigate", {"url": "about:blank"}))
        await transport.outgoing.get()
        second = asyncio.create_task(browser.send("Page.reload"))
        await transport.outgoing.get()
        transport.incoming.put_nowait(failure())

        for call in (first, second):
            with pytest.raises(BrowserError, match="connection closed") as error:
                await call
            assert error.value.dispatch == "unknown"
        await browser.wait_disconnected()
        assert not browser.connected and transport.closed.is_set()
        assert browser.transport_close_code is None
        assert not browser.client.pending_requests
        assert browser.client._message_handler_task is None
        with pytest.raises(BrowserError, match="connection closed") as error:
            await browser.send("Page.navigate")
        assert error.value.dispatch == "not_dispatched"
        assert transport.outgoing.empty()  # Neither an interrupted call nor the new call was sent again.


@pytest.mark.parametrize("write_failure", [OSError, anyio.BrokenResourceError])
async def test_injected_write_cancellation_and_failure_clean_up_pending_requests(write_failure):
    transport = MemoryTransport()

    async def write(request):
        if request["method"] == "Page.reload":
            await asyncio.Future()
        if request["method"] == "Page.navigate":
            raise write_failure("private-endpoint")

    transport.on_send = write
    async with asyncio.timeout(2):
        browser = await Chromium.from_transport(transport, discover_targets=False)
        cancelled = asyncio.create_task(browser.send("Page.reload"))
        await transport.outgoing.get()
        cancelled.cancel()
        with pytest.raises(asyncio.CancelledError):
            await cancelled
        assert not browser.client.pending_requests
        assert browser.connected

        waiting = asyncio.create_task(browser.send("Target.getTargets"))
        await transport.outgoing.get()
        with pytest.raises(BrowserError, match="connection closed") as error:
            await browser.send("Page.navigate")
        assert error.value.dispatch == "unknown"
        with pytest.raises(BrowserError, match="connection closed") as error:
            await waiting
        assert error.value.dispatch == "unknown"
        await browser.wait_disconnected()
        assert not browser.connected and transport.close_count == 1
        assert not browser.client.pending_requests


async def test_injected_close_releases_reader_before_waiting_for_its_cleanup(monkeypatch):
    transport = MemoryTransport()
    reading = asyncio.Event()
    reader_finished = asyncio.Event()

    async def recv():
        reading.set()
        try:
            await transport.closed.wait()
            raise EOFError()
        finally:
            # A transport can use the close signal to release receive resources.
            await transport.closed.wait()
            reader_finished.set()

    monkeypatch.setattr(transport, "recv", recv)
    async with asyncio.timeout(2):
        browser = await Chromium.from_transport(transport, discover_targets=False)
        await reading.wait()
        await browser.close()
        await browser.wait_disconnected()
        assert reader_finished.is_set() and transport.close_count == 1


async def test_injected_reply_during_cancelled_write_does_not_leave_an_unretrieved_error(caplog):
    transport = MemoryTransport()
    page = Page("target", "session")

    async def write(request):
        transport.reply(request, error={"code": -32601})
        transport.incoming.put_nowait(json.dumps({"method": "Page.domContentEventFired", "sessionId": page.session}))
        await asyncio.Future()

    transport.on_send = write
    async with asyncio.timeout(2):
        browser = await Chromium.from_transport(transport, discover_targets=False)
        browser.pages[page.target] = page
        pending = asyncio.create_task(browser.send("Page.reload"))
        await page.loaded.wait()  # The reader processed the error reply, but the write has not returned.
        pending.cancel()
        with pytest.raises(asyncio.CancelledError):
            await pending
        await browser.close()
        assert not browser.client.pending_requests
    assert "Future exception was never retrieved" not in caplog.text


@pytest.mark.parametrize(
    ("action", "disconnect_at", "dispatch"),
    [
        ("new", "preflight", "not_dispatched"),
        ("close", "preflight", "not_dispatched"),
        ("new", "Target.createTarget", "unknown"),
        ("new", "Page.enable", "unknown"),
        ("close", "Target.closeTarget", "unknown"),
        ("close", "close_verification", "unknown"),
    ],
)
async def test_tab_mutation_certainty_accounts_for_transport_loss_before_or_after_dispatch(
    action, disconnect_at, dispatch
):
    transport = MemoryTransport()
    commands = []
    targets = [{"targetId": "existing-tab", "type": "page"}]

    async def reply(request):
        method = request["method"]
        commands.append(method)
        if disconnect_at == "preflight":
            assert method == "Target.getTargets"
            transport.incoming.put_nowait(EOFError())
            return
        if method == "Target.getTargets":
            result = {"targetInfos": targets.copy()}
        elif method == "Target.closeTarget":
            targets.clear()
            result = {"success": True}
        else:
            result = {
                "Target.createTarget": {"targetId": "created-tab"},
                "Target.attachToTarget": {"sessionId": "created-session"},
                "Page.enable": {},
            }[method]
        transport.reply(request, result=result)
        if method == disconnect_at or (
            disconnect_at == "close_verification" and method == "Target.getTargets" and not targets
        ):
            transport.connected = False

    transport.on_send = reply
    async with asyncio.timeout(2):
        browser = await Chromium.from_transport(transport, discover_targets=False)
        scope = CdpBrowserBackend(browser, tab_access="global", tab_placement="target_only")
        with pytest.raises(BrowserError) as error:
            await scope.tabs(action, target="existing-tab")
        assert error.value.dispatch == dispatch
        expected = 0 if dispatch == "not_dispatched" else 1
        assert commands.count("Target.createTarget" if action == "new" else "Target.closeTarget") == expected
        if dispatch == "unknown":
            assert "List tabs" in str(error.value)
        await browser.close()
