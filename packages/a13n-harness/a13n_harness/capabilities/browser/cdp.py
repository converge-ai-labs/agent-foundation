"""Chromium page operations over cdp-use; the embedding Host owns the process."""

from __future__ import annotations

import asyncio
import json
import logging
import secrets
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Mapping
from contextlib import asynccontextmanager, contextmanager, suppress
from dataclasses import dataclass, field
from pathlib import PurePosixPath, PureWindowsPath
from typing import TYPE_CHECKING, Any, Literal, Protocol, cast
from urllib.parse import urlsplit

import anyio
from a13n_logging import get_logger
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed, InvalidStatus
from websockets.protocol import State
from websockets.uri import get_proxy, parse_uri

from a13n_harness._timeouts import context_free_timeout, context_free_timeout_at
from a13n_harness.capabilities.browser import (
    BrowserElement,
    BrowserError,
    BrowserObservation,
    BrowserQuery,
)
from a13n_harness.providers.endpoint_policy import EndpointPolicy
from a13n_harness.providers.ssrf import resolve_and_validate_ips

from .geometry import BrowserResizeResult, BrowserSize

if TYPE_CHECKING:
    from cdp_use import CDPClient

    from .scope import CdpBrowserBackend
    from .visual import View

_LOGGER = get_logger(__name__)
_DEFAULT_ENDPOINT_POLICY = EndpointPolicy()


async def websocket_url(cdp_url: str) -> str:
    """Resolve a trusted Host endpoint; never expose it as an Agent tool input."""
    from .discovery import discover_cdp

    return (await discover_cdp(cdp_url)).url


class BrowserCdpTransport(Protocol):
    """An open, message-oriented browser CDP connection owned by Chromium after injection.

    ``recv`` returns one JSON message; EOF or transport failure raises rather than
    returning a sentinel. ``close`` releases the transport and wakes blocked I/O.
    """

    @property
    def connected(self) -> bool:
        """Whether the transport can accept messages."""
        ...

    @property
    def close_code(self) -> int | None:
        """The terminal close code, if the transport has one."""
        ...

    async def send(self, message: str, /) -> None: ...

    async def recv(self) -> str | bytes: ...

    async def close(self) -> None: ...


class DialogInterrupted(BrowserError):
    """A modal blocked further commands on the selected page."""

    def __init__(
        self,
        message: str,
        *,
        dispatch: Literal["not_dispatched", "dispatched"] = "not_dispatched",
        started: bool = False,
    ):
        super().__init__(message, dispatch=dispatch)
        self.started = started


def _tab_outcome_unknown(action: Literal["creation", "close"]) -> BrowserError:
    return BrowserError(
        f"Tab {action} was interrupted and may have completed. "
        "List tabs when browser access resumes; do not replay the action.",
        dispatch="unknown",
    )


@contextmanager
def _tab_preflight() -> Iterator[None]:
    try:
        yield
    except BrowserError as error:
        if error.dispatch == "unknown":
            raise BrowserError(
                "Tab action was interrupted before dispatch. List tabs when browser access resumes."
            ) from None
        raise


class _CdpCommandRejected(RuntimeError):
    """A reply from Chromium, distinct from a write failure on the transport."""


class DirectBrowserWebSocket(connect):
    """One handshake destination: never forward connection secrets through a redirect."""

    def process_redirect(self, exc: Exception) -> Exception | str:
        if isinstance(exc, InvalidStatus) and 300 <= exc.response.status_code < 400:
            return BrowserError("Browser transport redirects are not allowed.")
        return exc


@dataclass(frozen=True)
class Frame:
    identity: str
    session: str
    parent: str = ""
    url: str = ""


@dataclass(frozen=True)
class PointerPoint:
    frame: Frame
    x: float
    y: float
    root_x: float
    root_y: float


@dataclass(frozen=True)
class Node:
    backend: int
    frame: str
    session: str


@dataclass
class Page:
    target: str
    session: str
    url: str = "about:blank"
    revision: str = ""
    elements: dict[str, Node] = field(default_factory=dict)
    frames: dict[str, Frame] = field(default_factory=dict)
    frame_sessions: dict[str, str] = field(default_factory=dict)
    frame_parents: dict[str, str] = field(default_factory=dict)
    dialog: dict | None = None
    dialog_opened: asyncio.Event = field(default_factory=asyncio.Event)
    epoch: int = 0
    visual_epoch: int = 0
    navigation: int = 0
    deferred_objects: list[tuple[Frame, str]] = field(default_factory=list)
    requires_observation: bool = False
    reference_owner: object | None = field(default=None, repr=False)
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    loaded: asyncio.Event = field(default_factory=asyncio.Event)
    visual: View | None = None

    def invalidate(self, frames: set[str] | None = None) -> None:
        self.epoch += 1
        if frames is None:
            self.visual_epoch += 1
            self.visual = None
            self.revision = ""
            self.elements.clear()
        else:
            self.elements = {key: node for key, node in self.elements.items() if node.frame not in frames}

    def descendants(self, frame: str) -> set[str]:
        removed = {frame}
        while children := {key for key, parent in self.frame_parents.items() if parent in removed} - removed:
            removed.update(children)
        return removed


class Chromium:
    """One browser connection, explicit page sessions and bounded protocol calls."""

    @classmethod
    async def connect(
        cls,
        endpoint: str,
        *,
        headers: Mapping[str, str] | None = None,
        timeout: float = 10,
        discover: bool = True,
        use_proxy: bool = True,
        verify_browser: bool = False,
        discover_targets: bool = True,
        endpoint_policy: EndpointPolicy | None = _DEFAULT_ENDPOINT_POLICY,
    ) -> Chromium:
        """Connect with a guarded direct route; pass None for a trusted managed link."""
        from cdp_use import CDPClient

        from .discovery import authorize_cdp_url, discover_cdp

        # cdp-use start() logs the full endpoint and follows redirects. Keep the
        # bounded handshake here and use the same message loop as injected transports.
        if discover:
            url = (await discover_cdp(endpoint, headers, timeout=min(timeout, 5), endpoint_policy=endpoint_policy)).url
        else:
            url = endpoint
        parsed = urlsplit(url)
        if parsed.scheme not in {"ws", "wss"} or not parsed.hostname or parsed.fragment:
            raise BrowserError("Use a direct WS(S) browser CDP endpoint.")
        client = CDPClient("[protected CDP endpoint]")
        transport_logger = logging.Logger(__name__ + ".transport")
        transport_logger.addHandler(logging.NullHandler())
        transport_logger.propagate = False
        transport_logger.disabled = True
        try:
            loop = asyncio.get_running_loop()
            deadline = loop.time() + timeout
            async with context_free_timeout_at(deadline):
                if endpoint_policy is not None:
                    await authorize_cdp_url(endpoint_policy, url)
                proxy = get_proxy(parse_uri(url)) if use_proxy else None
                addresses: tuple[str | None, ...] = (None,)
                if endpoint_policy is not None and proxy is None:
                    addresses = await resolve_and_validate_ips(
                        parsed.hostname,
                        private_network_access=endpoint_policy.effective_private_network_access,
                        timeout=timeout,
                    )
                for index, address in enumerate(addresses):
                    connection_options: dict[str, Any] = {"host": address} if address is not None else {}
                    try:
                        transport = await DirectBrowserWebSocket(
                            url,
                            additional_headers=headers,
                            proxy=proxy,
                            open_timeout=(deadline - loop.time()) / (len(addresses) - index),
                            close_timeout=5,
                            max_size=client.max_ws_frame_size,
                            logger=transport_logger,
                            **connection_options,
                        )
                    except OSError:
                        if index == len(addresses) - 1:
                            raise
                    else:
                        return await cls._attach_transport(client, transport, verify_browser, discover_targets)
                raise AssertionError("Address resolution returned no destinations")
        except Exception:
            raise BrowserError("Cannot connect to the browser CDP endpoint.") from None

    @classmethod
    async def from_transport(
        cls,
        transport: BrowserCdpTransport,
        *,
        timeout: float = 10,
        verify_browser: bool = False,
        discover_targets: bool = True,
    ) -> Chromium:
        """Take ownership of a pre-established browser CDP connection."""
        from cdp_use import CDPClient

        try:
            async with context_free_timeout(timeout):
                return await cls._attach_transport(
                    CDPClient("[injected CDP transport]"), transport, verify_browser, discover_targets
                )
        except Exception:
            raise BrowserError("Cannot initialize the browser CDP transport.") from None

    @classmethod
    async def _attach_transport(
        cls,
        client: CDPClient,
        transport: BrowserCdpTransport | ClientConnection,
        verify_browser: bool,
        discover_targets: bool,
    ) -> Chromium:
        browser = cls(client)
        browser._transport = transport
        # cdp-use types ws as ClientConnection; send_raw only uses its send method.
        client.ws = cast(ClientConnection, transport)
        try:
            if not browser.connected:
                raise BrowserError("Browser connection closed.")
            client._message_handler_task = asyncio.create_task(browser._receive_messages(transport))
            if verify_browser:
                result = await browser.send("Target.getBrowserContexts")
                if not isinstance(result.get("browserContextIds"), list):
                    raise BrowserError("CDP endpoint does not expose browser-level authority.")
            if discover_targets:
                await browser.send("Target.setDiscoverTargets", {"discover": True})
            if not browser.connected:
                raise BrowserError("Browser connection closed.")
            return browser
        except BaseException:
            with anyio.CancelScope(shield=True):
                await browser.close()
            raise

    async def wait_disconnected(self) -> None:
        """Wait for the transport to finish closing without polling or sending a command."""
        await self._transport_closed.wait()

    @property
    def transport_close_code(self) -> int | None:
        return self._transport.close_code if self._transport is not None else None

    @property
    def connected(self) -> bool:
        if self.disconnected:
            return False
        if isinstance(self._transport, ClientConnection):
            return self._transport.state is State.OPEN
        return self._transport is None or self._transport.connected

    def __init__(self, client: Any) -> None:
        self.client = client
        self.disconnected = False
        self._transport: BrowserCdpTransport | ClientConnection | None = None
        self._transport_closed = asyncio.Event()
        self._stop_task: asyncio.Task[None] | None = None
        self.owners: dict[str, CdpBrowserBackend] = {}
        self.scopes: set[CdpBrowserBackend] = set()
        self.pages: dict[str, Page] = {}
        self.orphaned_sessions: dict[str, set[str]] = {}
        self.attach_locks: dict[str, asyncio.Lock] = {}
        self.download_directory: str | None = None
        self.download_records: dict[str, dict] = {}
        self.download_omitted: dict[str, int] = {}
        self.download_started: Callable[[dict], None] = lambda item: None
        self.tasks: set[asyncio.Task] = set()
        self.opened: Callable[[dict], None] = lambda target: None
        self.closed: Callable[[str], None] = lambda target: None
        client.register.Page.frameNavigated(self._navigated)
        client.register.Page.domContentEventFired(self._loaded)
        client.register.Page.navigatedWithinDocument(self._within_document)
        client.register.Target.targetCreated(self._created)
        client.register.Target.targetDestroyed(self._destroyed)
        client.register.Target.detachedFromTarget(self._detached)
        client.register.Page.frameAttached(self._frame_attached)
        client.register.Page.frameDetached(self._frame_detached)
        client.register.Page.javascriptDialogOpening(self._dialog_opened)
        client.register.Page.javascriptDialogClosed(self._dialog_closed)
        client.register.Browser.downloadWillBegin(self._download_started)
        client.register.Browser.downloadProgress(self._download_progress)

    def background(self, operation) -> None:
        task = operation if isinstance(operation, asyncio.Task) else asyncio.create_task(operation)
        self.tasks.add(task)
        task.add_done_callback(self.tasks.discard)

        def completed(done: asyncio.Task) -> None:
            if not done.cancelled() and (error := done.exception()) is not None:
                _LOGGER.warning("Background CDP operation failed: %s", error)

        task.add_done_callback(completed)

    async def _receive_messages(self, transport: BrowserCdpTransport | ClientConnection) -> None:
        # Keep cdp-use's send and event registry, but own receive termination:
        # its reader logs raw errors and swallows failures without closing the socket.
        try:
            while not self.disconnected:
                message = json.loads(await transport.recv())
                if "id" in message:
                    future = self.client.pending_requests.get(message["id"])
                    if future is None or future.done():
                        continue
                    if "error" in message:
                        future.set_exception(_CdpCommandRejected(message["error"]))
                    elif "result" in message:
                        future.set_result(message["result"])
                    else:
                        future.set_exception(_CdpCommandRejected("Missing CDP result."))
                elif "method" in message:
                    await self.client.emit_event(message["method"], message.get("params", {}), message.get("sessionId"))
        except Exception as error:
            initiator = "receive_failure"
            if isinstance(error, ConnectionClosed):
                initiator = {True: "peer", False: "local", None: "transport"}[error.rcvd_then_sent]
            elif isinstance(error, (EOFError, OSError)) or not self.connected:
                initiator = "transport"
            _LOGGER.log(
                logging.INFO if initiator != "receive_failure" else logging.WARNING,
                "browser_cdp_receive_ended",
                extra={
                    "close_code": transport.close_code,
                    "close_initiator": initiator,
                    "exception_type": type(error).__name__,
                },
            )
        finally:
            self._disconnect()

    def _disconnect(self) -> asyncio.Task[None]:
        if self._stop_task is None:
            self.disconnected = True
            for future in self.client.pending_requests.values():
                if not future.done():
                    future.set_exception(ConnectionError("Browser connection closed."))
                if not future.cancelled():
                    # A sender can still be inside transport.send rather than awaiting the future.
                    future.exception()
            self.client.pending_requests.clear()
            self._stop_task = asyncio.create_task(self._stop_client())
        return self._stop_task

    async def _stop_client(self) -> None:
        try:
            # Native websockets enforce their own deadline and abort the TCP connection.
            with anyio.move_on_after(None if isinstance(self._transport, ClientConnection) else 5):
                if self._transport is None:
                    await self.client.stop()
                else:
                    try:
                        # Close first: an injected reader may need close to wake its I/O.
                        await self._transport.close()
                    finally:
                        if reader := self.client._message_handler_task:
                            reader.cancel()
                            with suppress(asyncio.CancelledError):
                                await reader
                        self.client._message_handler_task = None
                        self.client.ws = None
        except Exception:
            _LOGGER.warning("Browser CDP transport cleanup failed.")
        finally:
            self._transport_closed.set()

    async def send(self, method: str, params: dict | None = None, page: Page | Frame | None = None) -> dict:
        if not self.connected:
            self._disconnect()
            raise BrowserError("Browser connection closed.")
        # send_raw registers this request before its first await. Keep the ID so
        # cancellation during transport.send also removes its pending response.
        request_id = self.client.msg_id + 1 if isinstance(self.client.msg_id, int) else None
        try:
            async with context_free_timeout(15):
                try:
                    return await self.client.send_raw(method, params or {}, page.session if page else None)
                except _CdpCommandRejected:
                    raise
                except Exception as exc:
                    if self._transport is None and not isinstance(exc, ConnectionClosed):
                        raise
                    self._disconnect()
                    raise BrowserError(
                        "Browser connection closed; observe before retrying an uncertain action.", dispatch="unknown"
                    ) from None
        except (OSError, RuntimeError) as exc:
            raise BrowserError(
                "Browser operation failed; its outcome may be uncertain. Observe before retrying.", dispatch="unknown"
            ) from exc
        finally:
            if request_id is not None and (future := self.client.pending_requests.pop(request_id, None)) is not None:
                if not future.done():
                    future.cancel()
                elif not future.cancelled():
                    future.exception()

    def _page(self, session: str | None) -> Page | None:
        return next(
            (
                page
                for page in self.pages.values()
                if page.session == session or session in page.frame_sessions.values()
            ),
            None,
        )

    def _created(self, event: dict, session: str | None) -> None:
        info = event["targetInfo"]
        if info["type"] == "page" and (owner := self.owners.get(info.get("openerId", ""))):
            owner._claim(info["targetId"])
        self.opened(info)

    def _destroyed(self, event: dict, session: str | None) -> None:
        target = event["targetId"]
        for scope in self.scopes:
            scope._removed(target)
        if removed := self.pages.get(target):
            self._forget_page(removed)
        self.orphaned_sessions.pop(target, None)
        self.attach_locks.pop(target, None)
        for page in self.pages.values():
            if target in page.frame_sessions:
                page.frame_sessions.pop(target, None)
                page.frames.pop(target, None)
                page.invalidate(page.descendants(target))
        self.closed(target)

    def _forget_page(self, page: Page) -> None:
        if self.pages.get(page.target) is page:
            self.pages.pop(page.target)
        page.invalidate()
        page.requires_observation = True
        page.reference_owner = None
        page.dialog = None
        page.dialog_opened.clear()
        page.deferred_objects.clear()
        page.frames.clear()
        page.frame_sessions.clear()
        page.frame_parents.clear()

    def _detached(self, event: dict, _: str | None) -> None:
        session = event["sessionId"]
        for target, sessions in tuple(self.orphaned_sessions.items()):
            if session in sessions:
                sessions.discard(session)
                if not sessions:
                    self.orphaned_sessions.pop(target, None)
        if not (page := self._page(session)):
            return
        if page.session == session:
            # Flat iframe sessions are attached independently at browser level.
            for child in page.frame_sessions.values():
                self.background(self._detach_session(child))
            self._forget_page(page)
            return
        for frame, child in tuple(page.frame_sessions.items()):
            if child == session:
                page.frame_sessions.pop(frame)
                affected = page.descendants(frame)
                for identity in affected:
                    page.frames.pop(identity, None)
                    page.frame_parents.pop(identity, None)
                page.invalidate(affected)
                if page.dialog and page.dialog.get("session") == session:
                    page.dialog = None
                    page.dialog_opened.clear()
                page.deferred_objects = [(f, obj) for f, obj in page.deferred_objects if f.session != session]

    def _frame_attached(self, event: dict, session: str | None) -> None:
        if page := self._page(session):
            page.frame_parents[event["frameId"]] = event["parentFrameId"]
            page.invalidate({event["frameId"]})

    def _frame_detached(self, event: dict, session: str | None) -> None:
        if page := self._page(session):
            removed = page.descendants(event["frameId"])
            if event.get("reason") != "swap":
                for identity in removed:
                    page.frame_parents.pop(identity, None)
                    page.frames.pop(identity, None)
                    page.frame_sessions.pop(identity, None)
            page.invalidate(removed)

    def _dialog_opened(self, event: dict, session: str | None) -> None:
        if page := self._page(session):
            page.dialog = {**event, "session": session}
            page.dialog_opened.set()
            page.invalidate()

    def _dialog_closed(self, event: dict, session: str | None) -> None:
        if page := self._page(session):
            self.clear_dialog(page)

    def clear_dialog(self, page: Page) -> None:
        page.dialog = None
        page.dialog_opened.clear()
        pending, page.deferred_objects = page.deferred_objects, []
        for frame, identity in pending:
            self.background(self.release_object(page, frame, identity))
        page.invalidate()

    def _download_started(self, event: dict, session: str | None) -> None:
        frame = event["frameId"]
        page = next((page for page in self.pages.values() if frame in page.frames or frame in page.frame_parents), None)
        # A direct attachment popup can download and close before attachment.
        # Chromium uses its page target ID for the root frame; ownership is
        # already known from targetCreated's exact opener ancestry.
        target = page.target if page is not None else frame
        if page is None and target not in self.owners:
            return
        owner = self.owners.get(target)
        targets = owner._download_targets if owner is not None else {target}
        scoped = {key: item for key, item in self.download_records.items() if item["page"] in targets}
        if len(scoped) >= 100:
            completed = next((key for key, item in scoped.items() if item["state"] != "inProgress"), None)
            omitted_target = self.download_records.pop(completed)["page"] if completed else target
            self.download_omitted[omitted_target] = self.download_omitted.get(omitted_target, 0) + 1
            if completed is None:
                return
        self.download_records[event["guid"]] = {**event, "page": target, "state": "inProgress"}
        self.download_started(self.download_records[event["guid"]])

    def _download_progress(self, event: dict, session: str | None) -> None:
        if item := self.download_records.get(event["guid"]):
            item.update(state=event["state"], received=event.get("receivedBytes", 0))

    async def configure_downloads(self, directory: str) -> None:
        await self.send(
            "Browser.setDownloadBehavior",
            {"behavior": "allowAndName", "downloadPath": directory, "eventsEnabled": True},
        )
        self.download_directory = directory

    def downloads(self, targets: set[str]) -> str:
        if self.download_directory is None:
            return "Download tracking is not configured by this browser's Host."
        records = []
        for guid, item in self.download_records.items():
            if item["page"] in targets:
                records.append(
                    {
                        "name": item.get("suggestedFilename", ""),
                        "state": item["state"],
                        "path": self.download_directory.rstrip("/") + "/" + guid
                        if item["state"] == "completed"
                        else None,
                    }
                )
        return json.dumps(
            {"downloads": records, "omitted": sum(self.download_omitted.get(target, 0) for target in targets)},
            ensure_ascii=False,
        )

    def _loaded(self, event: dict, session: str | None) -> None:
        if (page := self._page(session)) and session == page.session:
            page.loaded.set()

    async def navigate(
        self,
        page: Page,
        url: str = "",
        *,
        wait: bool = True,
        action: Literal["goto", "back", "forward", "reload"] = "goto",
        timeout: float = 25,
    ) -> str:
        self.require_document(page)
        dispatch = "not_dispatched"
        outcome = {"verification": "unverified"}
        try:
            async with context_free_timeout(timeout):
                method, params = "Page.navigate", {"url": url}
                navigation = page.navigation
                if action in {"back", "forward"}:
                    history = await self.send("Page.getNavigationHistory", page=page)
                    index = history["currentIndex"] + (-1 if action == "back" else 1)
                    if not 0 <= index < len(history["entries"]):
                        raise BrowserError("No history entry in that direction.")
                    entry = history["entries"][index]
                    method, params = "Page.navigateToHistoryEntry", {"entryId": entry["id"]}
                elif action == "reload":
                    method, params = "Page.reload", {}
                page.loaded.clear()
                page.invalidate()
                dispatch = "unknown"
                result = await self.send(method, params, page)
                dispatch = "dispatched"
                if result.get("errorText"):
                    outcome["error"] = "Navigation failed: " + result["errorText"]
                    outcome["verification"] = "failed"
                elif wait:
                    if action in {"back", "forward"}:
                        # History may restore from BFCache (no DOMContentLoaded event)
                        # or redirect. Require a main-frame commit, then DOM readiness.
                        while page.navigation == navigation:
                            await asyncio.sleep(0.025)
                        while await self.evaluate(page, "document.readyState") == "loading":
                            await asyncio.sleep(0.05)
                    elif action == "reload" or "loaderId" in result:
                        await page.loaded.wait()
                    page.url = await self.evaluate(page, "location.href")
                    outcome["title"] = await self.evaluate(page, "document.title")
                    outcome["verification"] = "passed"
                    outcome["load_state"] = "domcontentloaded"
        except TimeoutError:
            outcome.update(verification="timed_out", error="Navigation deadline reached. Observe before retrying.")
        except BrowserError as exc:
            outcome["error"] = str(exc)
        return json.dumps({"dispatch": dispatch, **outcome, "url": page.url}, ensure_ascii=False)

    def _navigated(self, event: dict, session: str | None) -> None:
        page = self._page(session)
        frame = event["frame"]
        if page is not None:
            page.frames[frame["id"]] = Frame(
                frame["id"],
                session or page.session,
                frame.get("parentId", ""),
                frame["url"] + frame.get("urlFragment", ""),
            )
            if session == page.session and not frame.get("parentId"):
                page.url = frame["url"] + frame.get("urlFragment", "")
                page.navigation += 1
                page.invalidate()
            else:
                page.invalidate(page.descendants(frame["id"]))

    def _within_document(self, event: dict, session: str | None) -> None:
        if page := self._page(session):
            if session == page.session and (
                not page.frames
                or event.get("frameId") in {key for key, frame in page.frames.items() if not frame.parent}
            ):
                page.url = event["url"]
                page.navigation += 1
                page.invalidate()
            else:
                page.invalidate(page.descendants(event["frameId"]))

    async def attach(self, target: str, url: str = "about:blank", *, enable_timeout: float | None = None) -> Page:
        async with self.attach_locks.setdefault(target, asyncio.Lock()):
            if target in self.pages:
                return self.pages[target]
            attached = await self.send("Target.attachToTarget", {"targetId": target, "flatten": True})
            page = Page(target, attached["sessionId"], url)
            self.pages[target] = page
            try:
                if enable_timeout is None:
                    await self.send("Page.enable", page=page)
                else:
                    async with context_free_timeout(enable_timeout):
                        await self.send("Page.enable", page=page)
                if self.pages.get(target) is not page:
                    raise BrowserError("The browser page detached during attachment.")
                return page
            except BaseException:
                self._forget_page(page)
                try:
                    await self._detach_session(page.session)
                except BaseException:
                    self.orphaned_sessions.setdefault(target, set()).add(page.session)
                    raise
                raise

    @asynccontextmanager
    async def presentation_page(self, target: str) -> AsyncIterator[Page]:
        """Provide a temporary session for Host window commands without enabling page events."""
        async with self.attach_locks.setdefault(target, asyncio.Lock()):
            if page := self.pages.get(target):
                yield page
                return
            attached = await self.send("Target.attachToTarget", {"targetId": target, "flatten": True})
            page = Page(target, attached["sessionId"])
            try:
                yield page
            finally:
                try:
                    await self._detach_session(page.session)
                except BaseException:
                    self.orphaned_sessions.setdefault(target, set()).add(page.session)
                    raise

    async def _detach_session(self, session: str) -> None:
        try:
            await self.send("Target.detachFromTarget", {"sessionId": session})
        except BrowserError as error:
            cause = error.__cause__
            if not (
                isinstance(cause, RuntimeError)
                and cause.args
                and isinstance(reply := cause.args[0], dict)
                and reply.get("message") in {"No session with given id", "Session with given id not found."}
            ):
                raise

    async def detach_page(self, target: str) -> None:
        """Drop this connection's sessions while keeping the target and its ownership."""
        if target not in self.pages and target not in self.orphaned_sessions:
            return
        async with self.attach_locks.setdefault(target, asyncio.Lock()):
            if page := self.pages.get(target):
                async with page.lock:
                    for session in tuple(page.frame_sessions.values()):
                        await self._detach_session(session)
                        self._detached({"sessionId": session}, None)
                    await self._detach_session(page.session)
                    self._forget_page(page)
            for session in tuple(self.orphaned_sessions.get(target, ())):
                await self._detach_session(session)
                if sessions := self.orphaned_sessions.get(target):
                    sessions.discard(session)
                    if not sessions:
                        self.orphaned_sessions.pop(target, None)

    async def detach_all_pages(self) -> None:
        """Detach after the Host has drained page calls and stopped new admission."""
        for target in tuple(self.pages.keys() | self.orphaned_sessions.keys()):
            await self.detach_page(target)

    async def create(self, *, new_window: bool = False) -> Page:
        target = await self.send("Target.createTarget", {"url": "about:blank", "newWindow": new_window})
        try:
            return await self.attach(target["targetId"])
        except BaseException as error:
            try:
                await self.send("Target.closeTarget", {"targetId": target["targetId"]})
            except BrowserError:
                if not self.connected and isinstance(error, BrowserError):
                    raise _tab_outcome_unknown("creation") from None
            raise

    async def window(self, page: Page) -> dict:
        return await self.window_for_target(page.target)

    async def window_for_target(self, target: str) -> dict:
        return await self.send("Browser.getWindowForTarget", {"targetId": target})

    async def window_bounds(self, identity: int, bounds: dict) -> None:
        await self.send("Browser.setWindowBounds", {"windowId": identity, "bounds": bounds})

    async def activate(self, page: Page) -> None:
        await self.send("Page.bringToFront", page=page)

    async def viewport(self, page: Page) -> BrowserSize:
        """Measure layout dimensions without trusting page-defined window getters."""
        frame = (await self.send("Page.getFrameTree", page=page))["frameTree"]["frame"]["id"]
        context = await self.send("Page.createIsolatedWorld", {"frameId": frame, "worldName": "a13n-geometry"}, page)
        response = await self.send(
            "Runtime.evaluate",
            {
                "expression": "({width:innerWidth,height:innerHeight})",
                "returnByValue": True,
                "contextId": context["executionContextId"],
            },
            page,
        )
        return BrowserSize.model_validate(response["result"]["value"])

    async def invalidate_window(self, page: Page, identity: int) -> None:
        """Called with the Host's geometry barrier held, including across sibling tabs."""
        candidates = tuple(candidate for candidate in self.pages.values() if candidate is not page)
        try:
            async with context_free_timeout(2):
                windows = await asyncio.gather(
                    *(self.window(candidate) for candidate in candidates), return_exceptions=True
                )
        except TimeoutError:
            self.invalidate_display()
            return
        for candidate, window in zip(candidates, windows, strict=True):
            # A missing reply cannot establish that this page was unaffected.
            if isinstance(window, BaseException) or window["windowId"] == identity:
                candidate.invalidate()
                candidate.requires_observation = True

    def invalidate_display(self) -> None:
        for page in tuple(self.pages.values()):
            page.invalidate()
            page.requires_observation = True

    async def resize_window(
        self,
        page: Page,
        width: int,
        height: int,
        *,
        prepare_bounds: Callable[[int, int], Awaitable[None]] | None = None,
        place: Callable[[int, int], Awaitable[None]] | None = None,
        authorize_write: Callable[[], None] | None = None,
        verify_window: Callable[[int], Awaitable[None]] | None = None,
    ) -> BrowserSize:
        self.require_document(page)
        identity = (await self.window(page))["windowId"]

        async def write(bounds: dict) -> None:
            if verify_window is not None:
                await verify_window(identity)
            if authorize_write is not None:
                authorize_write()
            await self.window_bounds(identity, bounds)

        await write({"windowState": "normal"})
        # Restoring a maximized window may change its native decorations after
        # CDP acknowledges the bounds. Verify the actual content size and adjust
        # against current bounds, without viewport emulation or focus changes.
        matched = False
        previous: tuple[int, int, int, int] | None = None
        clamped = 0
        try:
            async with context_free_timeout(3):
                while True:
                    bounds = (await self.window(page))["bounds"]
                    if bounds.get("windowState", "normal") != "normal":
                        # A WM reacting to a screen resize can overtake the
                        # initial restore. Reassert it within the same deadline.
                        await write({"windowState": "normal"})
                        matched, previous, clamped = False, None, 0
                        await asyncio.sleep(0.05)
                        continue
                    measured = await self.viewport(page)
                    correct = (measured.width, measured.height) == (width, height)
                    if correct and matched:
                        return measured
                    matched = correct
                    if not correct:
                        geometry = (bounds["width"], bounds["height"], measured.width, measured.height)
                        # A settled native minimum or work-area limit is a valid measured result.
                        clamped = clamped + 1 if geometry == previous else 0
                        if clamped >= 3:
                            return measured
                        previous = geometry
                        outer_width = max(200, width + bounds["width"] - measured.width)
                        outer_height = max(200, height + bounds["height"] - measured.height)
                        if prepare_bounds is not None:
                            await prepare_bounds(outer_width, outer_height)
                        if place is None:
                            await write({"left": 0, "top": 0, "width": outer_width, "height": outer_height})
                        else:
                            await place(outer_width, outer_height)
                    await asyncio.sleep(0.05)
        except TimeoutError as exc:
            raise BrowserError(
                f"Browser content did not resize to {width}x{height}. Observe before retrying.", dispatch="unknown"
            ) from exc

    async def resize_viewport(
        self,
        page: Page,
        size: BrowserSize,
        *,
        prepare_bounds: Callable[[int, int], Awaitable[None]] | None = None,
        place: Callable[[int, int], Awaitable[None]] | None = None,
        authorize_write: Callable[[], None] | None = None,
        verify_window: Callable[[int], Awaitable[None]] | None = None,
    ) -> BrowserResizeResult:
        self.require_document(page)
        identity = (await self.window(page))["windowId"]
        size = BrowserSize(width=size.width, height=size.height)
        if await self.viewport(page) == size:
            return BrowserResizeResult(status="ok", requested=size, actual=size)
        try:
            actual = await self.resize_window(
                page,
                size.width,
                size.height,
                prepare_bounds=prepare_bounds,
                place=place,
                authorize_write=authorize_write,
                verify_window=verify_window,
            )
        finally:
            # Invalidate synchronously before awaiting sibling-window discovery, even on cancellation.
            page.invalidate()
            page.requires_observation = True
            with anyio.CancelScope(shield=True):
                await self.invalidate_window(page, identity)
        return BrowserResizeResult(
            status="ok" if actual == size else "clamped",
            requested=size,
            actual=actual,
            reobserve=True,
        )

    async def evaluate(self, page: Page, expression: str) -> Any:
        result = await self.send(
            "Runtime.evaluate",
            {
                "expression": expression,
                "returnByValue": True,
                "awaitPromise": True,
            },
            page,
        )
        if "exceptionDetails" in result:
            raise BrowserError("The page script failed. Observe before retrying.")
        return result.get("result", {}).get("value")

    async def _iframe_session(self, page: Page, identity: str) -> str:
        if identity not in page.frame_sessions:
            attached = await self.send("Target.attachToTarget", {"targetId": identity, "flatten": True})
            page.frame_sessions[identity] = attached["sessionId"]
            frame = Frame(identity, attached["sessionId"])
            await self.send("Page.enable", page=frame)
        if session := page.frame_sessions.get(identity):
            return session
        raise BrowserError("The browser frame detached during attachment.")

    async def documents(self, page: Page) -> tuple[Frame, ...]:
        self.require_document(page)
        tree = (await self.send_page(page, "Page.getFrameTree"))["frameTree"]
        infos = (await self.send("Target.getTargets"))["targetInfos"]
        iframe_targets = {info["targetId"] for info in infos if info["type"] == "iframe"}
        target_parents = {
            info["targetId"]: info["parentFrameId"]
            for info in infos
            if info["type"] == "iframe" and info.get("parentFrameId")
        }
        frames: dict[str, Frame] = {}

        async def visit(node: dict, inherited_session: str, parent: str = "") -> None:
            if len(frames) >= 32:
                return
            info = node["frame"]
            identity = info["id"]
            session = inherited_session
            if identity in iframe_targets:
                session = await self._iframe_session(page, identity)
            frame = Frame(identity, session, parent, info.get("url", "") + info.get("urlFragment", ""))
            if parent:
                page.frame_parents[identity] = parent
            frames[identity] = frame
            for child in node.get("childFrames", []):
                await visit(child, session, identity)

        await visit(tree, page.session)
        # Chromium omits out-of-process children from the parent's frame tree.
        # Target ancestry also covers frames loaded before their parent session attached.
        # Only follow exact parent IDs already reached from this page's frame tree.
        for _ in range(32):
            pending = [
                (key, parent)
                for key, parent in (page.frame_parents | target_parents).items()
                if key not in frames and parent in frames and key in iframe_targets
            ]
            if not pending or len(frames) >= 32:
                break
            for identity, parent in pending[: max(0, 32 - len(frames))]:
                frame = Frame(identity, await self._iframe_session(page, identity), parent)
                child = (await self.send_page(page, "Page.getFrameTree", frame=frame))["frameTree"]
                await visit(child, frame.session, parent)
        page.frames = frames
        return tuple(frames.values())

    @staticmethod
    def require_document(page: Page) -> None:
        if page.dialog is not None:
            raise BrowserError("A JavaScript dialog is pending. Use browser_dialog before continuing.")

    async def semantic(self, page: Page, query: BrowserQuery):
        from .snapshot import Document, documents, rows

        root = self.reference(page, query.target, query.revision)[0] if query.target else None
        epoch = page.epoch
        frames = await self.documents(page)
        snapshots = {}
        entries = []
        for frame in frames:
            if root and frame.identity != root.frame:
                continue
            if frame.session not in snapshots:
                snapshots[frame.session] = documents(
                    await self.send_page(
                        page, "DOMSnapshot.captureSnapshot", {"computedStyles": ["display", "visibility"]}, frame=frame
                    )
                )
            ax = await self.send_page(page, "Accessibility.getFullAXTree", {"frameId": frame.identity}, frame=frame)
            dom = snapshots[frame.session].get(frame.identity, Document())
            entries.extend(
                (frame, row) for row in rows(ax["nodes"], dom, root.backend if root else 0) if row.matches(query)
            )
        if page.epoch != epoch:
            raise BrowserError("Page or frame changed during observation. Observe again.")
        return frames, entries

    async def observe(self, page: Page, query: BrowserQuery | None = None) -> BrowserObservation:
        from .snapshot import OBSERVATION_BUDGET, excerpt, field_text

        query = query or BrowserQuery()
        if not 1 <= query.limit <= 1000 or query.offset < 0:
            raise BrowserError("Observation requires offset >= 0 and limit between 1 and 1000.")
        if page.dialog:
            page.requires_observation = False
            page.revision = secrets.token_hex(12)
            hint = " Use the browser_dialog operation with action='inspect' for full details."
            summary = field_text(await self.dialog(page, "inspect"), OBSERVATION_BUDGET - len(hint))
            return BrowserObservation(summary + hint, page.revision, ())
        frames, entries = await self.semantic(page, query)
        epoch = page.epoch
        viewport = None
        # Some attached Chromium targets cannot establish an isolated world.
        # Geometry is advisory; neither failure nor navigation returns stale rows.
        with suppress(BrowserError, KeyError, ValueError, TimeoutError):
            async with context_free_timeout(1):
                viewport = await self.viewport(page)
        if epoch != page.epoch:
            raise BrowserError("Page or frame changed during observation. Observe again.")
        if not page.revision:
            page.revision = secrets.token_hex(12)
        previous = {node: key for key, node in page.elements.items()}
        current = {query.target: page.elements[query.target]} if query.target else {}

        def footer(emitted: int, *, reserve: bool = False) -> list[str]:
            next_offset = query.offset + emitted
            summary = f"Rows: {emitted} of {len(entries)}; offset={query.offset}."
            if reserve or next_offset < len(entries):
                summary += f" More: browser_observe with offset={next_offset}, or narrow role/name/text/ref."
            return [summary, "Frame coverage is limited to 32 documents."] if len(frames) >= 32 else [summary]

        indices = {frame.identity: index for index, frame in enumerate(frames)}
        lines, elements = [f"URL: {field_text(page.url, 2048)}"], []
        # The tool projection prepends a viewport line and inserts public refs and a subtree note.
        remaining = (
            OBSERVATION_BUDGET - 160 - len(lines[0]) - sum(len(line) + 1 for line in footer(query.limit, reserve=True))
        )
        emitted, last_frame = 0, None
        for frame, row in entries[query.offset : query.offset + query.limit]:
            header = (
                f"Frame {indices[frame.identity]}: {field_text(frame.url, 2048)}"
                if frame.identity != last_frame
                else ""
            )
            overhead = (len(header) + 1 if header else 0) + 1 + (32 if row.backend else 0)
            line = row.text()
            if len(line) + overhead > remaining:
                if emitted:
                    break
                line = excerpt(line, remaining - overhead)
            if header:
                lines.append(header)
                last_frame = frame.identity
            if row.backend:
                node = Node(row.backend, frame.identity, frame.session)
                key = previous.get(node) or secrets.token_hex(8)
                current[key] = node
                elements.append(BrowserElement(key, field_text(row.name, 240), len(lines)))
            lines.append(line)
            remaining -= len(line) + overhead
            emitted += 1
        lines.extend(footer(emitted))
        page.elements = current
        page.requires_observation = False
        return BrowserObservation("\n".join(lines), page.revision, tuple(elements), viewport)

    async def read(
        self,
        page: Page,
        kind: Literal["text", "links", "tables", "forms"],
        *,
        target: str = "",
        revision: str = "",
        frame_index: int = 0,
        offset: int = 0,
        limit: int = 100,
    ) -> str:
        from .snapshot import READ_DOCUMENT

        self.require_document(page)
        if kind not in {"text", "links", "tables", "forms"} or offset < 0 or not 1 <= limit <= 500:
            raise BrowserError("Invalid read kind, offset or limit.")
        epoch = page.epoch
        frames = await self.documents(page)
        arguments = [{"value": value} for value in (kind, offset, limit)]
        if target:
            async with self.node(page, target, revision) as (_, frame, identity):
                response = await self.send(
                    "Runtime.callFunctionOn",
                    {
                        "objectId": identity,
                        "functionDeclaration": READ_DOCUMENT,
                        "arguments": arguments,
                        "returnByValue": True,
                    },
                    frame,
                )
            frame_index = next(index for index, item in enumerate(frames) if item.identity == frame.identity)
            next_frame = None
        else:
            if not 0 <= frame_index < len(frames):
                raise BrowserError("Frame index is unavailable. Observe again.")
            frame = frames[frame_index]
            world = await self.send(
                "Page.createIsolatedWorld",
                {
                    "frameId": frame.identity,
                    "worldName": "a13n-read",
                },
                frame,
            )
            response = await self.send(
                "Runtime.evaluate",
                {
                    "expression": f"({READ_DOCUMENT}).call(document,{json.dumps(kind)},{offset},{limit})",
                    "contextId": world["executionContextId"],
                    "returnByValue": True,
                },
                frame,
            )
            next_frame = frame_index + 1 if frame_index + 1 < len(frames) else None
        if page.epoch != epoch:
            raise BrowserError("Page changed during read. Read again.")
        result = response.get("result", {}).get("value")
        if not isinstance(result, dict):
            raise BrowserError("The rendered document could not be read. Observe again.")
        return json.dumps(
            {
                "url": frame.url,
                "frame_index": frame_index,
                "kind": kind,
                **result,
                "next_frame": next_frame,
                "frame_limit_reached": len(frames) >= 32,
            },
            ensure_ascii=False,
        )

    def reference(self, page: Page, target: str, revision: str) -> tuple[Node, Frame]:
        self.require_document(page)
        node = page.elements.get(target)
        if not revision or revision != page.revision or node is None:
            raise BrowserError("Element reference expired. Observe again.")
        frame = page.frames.get(node.frame)
        if frame is None or frame.session != node.session:
            raise BrowserError("Frame changed. Observe again.")
        return node, frame

    @asynccontextmanager
    async def node(self, page: Page, target: str, revision: str):
        node, frame = self.reference(page, target, revision)
        async with self.object_for(page, frame, node.backend) as identity:
            self.reference(page, target, revision)
            yield node, frame, identity

    @asynccontextmanager
    async def object_for(self, page: Page, frame: Frame, backend: int):
        async def discard(result: dict) -> None:
            await self.release_object(page, frame, result["object"]["objectId"])

        result = await self.send_page(page, "DOM.resolveNode", {"backendNodeId": backend}, frame=frame, discard=discard)
        identity = result["object"]["objectId"]
        try:
            yield identity
        finally:
            await self.release_object(page, frame, identity)

    async def release_object(self, page: Page, frame: Frame, identity: str) -> None:
        try:
            await self.send_page(page, "Runtime.releaseObject", {"objectId": identity}, frame=frame)
        except DialogInterrupted as exc:
            if not exc.started:
                page.deferred_objects.append((frame, identity))
        except BrowserError:
            _LOGGER.warning("Could not release a browser DOM object.")

    async def settle_rendering(self, page: Page, frame: Frame) -> None:
        # Input hit testing uses compositor data, which can trail layout after a
        # scroll. Background tabs can suspend animation frames, so never wait
        # indefinitely for their renderer or turn this into a focus operation.
        await self.send_page(
            page,
            "Runtime.evaluate",
            {
                "expression": """document.hidden ? undefined : new Promise(resolve=>{
                    let frame; const finish=()=>{cancelAnimationFrame(frame);clearTimeout(timer);resolve();};
                    const timer=setTimeout(finish,100);
                    frame=requestAnimationFrame(()=>{frame=requestAnimationFrame(finish);});
                })""",
                "awaitPromise": True,
                "returnByValue": True,
            },
            frame=frame,
        )

    async def call_on(self, page: Page, frame: Frame, identity: str, function: str, *arguments, mutation: bool = False):
        result = await self.send_page(
            page,
            "Runtime.callFunctionOn",
            {
                "objectId": identity,
                "functionDeclaration": function,
                "returnByValue": True,
                "arguments": [{"value": value} for value in arguments],
            },
            frame=frame,
            mutation=mutation,
        )
        return result.get("result", {}).get("value")

    async def send_page(
        self,
        page: Page,
        method: str,
        params: dict | None = None,
        *,
        frame: Frame | None = None,
        mutation: bool = False,
        discard: Callable[[dict], Awaitable[None]] | None = None,
    ) -> dict:
        """Race one page command against a modal and retain any interrupted reply."""
        if method == "Page.handleJavaScriptDialog":
            return await self.send(method, params, frame or page)
        if page.dialog is not None:
            raise DialogInterrupted("A JavaScript dialog is pending. Use browser_dialog before continuing.")
        operation = asyncio.create_task(self.send(method, params, frame or page))
        dialog = asyncio.create_task(page.dialog_opened.wait())
        retained = False
        try:
            await asyncio.wait((operation, dialog), return_when=asyncio.FIRST_COMPLETED)
            if operation.done() and (operation.cancelled() or operation.exception() is not None):
                return await operation
            if not dialog.done() and not page.dialog_opened.is_set():
                return await operation
            if discard is not None:

                async def discard_result() -> None:
                    await discard(await operation)

                self.background(discard_result())
                retained = True
            elif not operation.done():
                self.background(operation)
                retained = True
            raise DialogInterrupted(
                "A JavaScript dialog interrupted the command; its result is unavailable and page effects may continue. "
                "Use browser_dialog, then observe the outcome. Do not replay the command.",
                dispatch="dispatched" if mutation else "not_dispatched",
                started=True,
            )
        finally:
            dialog.cancel()
            if not retained and not operation.done():
                operation.cancel()
            await asyncio.gather(dialog, *(() if retained else (operation,)), return_exceptions=True)

    async def dispatch_input(self, page: Page, method: str, params: dict, *, frame: Frame | None = None) -> None:
        await self.send_page(page, method, params, frame=frame, mutation=True)

    async def release_input(self, page: Page, method: str, params: dict, *, frame: Frame | None = None) -> None:
        try:
            await self.dispatch_input(page, method, params, frame=frame)
        except DialogInterrupted as exc:
            if not exc.started:
                # Release held input even if the renderer won't acknowledge it until handback.
                self.background(self.send(method, params, frame or page))
            raise

    async def mouse_click(self, page: Page, params: dict, *, frame: Frame | None = None) -> None:
        method = "Input.dispatchMouseEvent"
        release = True
        failed = False
        try:
            await self.dispatch_input(page, method, {"type": "mousePressed", **params}, frame=frame)
        except BrowserError as exc:
            failed = True
            release = exc.dispatch != "not_dispatched"
            raise
        except asyncio.CancelledError:
            failed = True
            raise
        finally:
            if release:
                try:
                    await self.release_input(page, method, {"type": "mouseReleased", **params}, frame=frame)
                except DialogInterrupted as exc:
                    if not failed:
                        # Press reached the browser even if the release had to run in the background.
                        exc.dispatch = "dispatched"
                        raise
                except BrowserError:
                    if not failed:
                        raise BrowserError(
                            "Mouse release failed. Observe before acting again.", dispatch="unknown"
                        ) from None

    async def element(
        self,
        page: Page,
        target: str,
        revision: str,
        *,
        fill: str | None = None,
        hover: bool = False,
        button: str = "left",
        count: int = 1,
    ) -> None:
        from .dom import EDITABLE, FOCUSED, INERT, SCROLL_INTO_VIEW
        from .targeting import HitFailure, hit_path, pointer_position

        async with self.node(page, target, revision) as (node, frame, identity):
            if fill is not None:
                valid = await self.call_on(
                    page,
                    frame,
                    identity,
                    """function(value){
                        if(this.tagName!=='INPUT')return 'text';
                        if(this.type==='file')return 'file';
                        if(!['date','time','datetime-local','month','week'].includes(this.type))return 'text';
                        const input=this.ownerDocument.createElement('input');
                        input.type=this.type;
                        Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(input,value);
                        return input.value===value?this.type:'invalid';
                    }""",
                    fill,
                )
                self.reference(page, target, revision)
                if valid == "file":
                    raise BrowserError("Use the browser_files operation with action='upload' to select files.")
                if valid == "invalid":
                    raise BrowserError("Fill received an invalid native date/time value. No value set.")
                if valid in ("date", "time", "datetime-local", "month", "week"):
                    applied = await self.call_on(
                        page,
                        frame,
                        identity,
                        """function(value,type){
                            if(!this.isConnected||this.tagName!=='INPUT'||this.matches(':disabled')||this.readOnly||
                                INERT(this)||!this.checkVisibility({visibilityProperty:true})||
                                this.type!==type)return false;
                            Object.getOwnPropertyDescriptor(HTMLInputElement.prototype,'value').set.call(this,value);
                            this.dispatchEvent(new Event('input',{bubbles:true}));
                            this.dispatchEvent(new Event('change',{bubbles:true}));
                            return true;
                        }""".replace("INERT", f"({INERT})"),
                        fill,
                        valid,
                        mutation=True,
                    )
                    if applied is False:
                        raise BrowserError("Fill requires a visible, enabled and writable date/time input.")
                    if applied is not True:
                        raise BrowserError(
                            "Date/time Fill outcome is unknown. Read the form before retrying.", dispatch="unknown"
                        )
                    return
                if valid != "text":
                    raise BrowserError("Fill target is unavailable. Observe again.")
                await self.call_on(page, frame, identity, SCROLL_INTO_VIEW, "nearest")
                eligibility = (
                    "this.isConnected&&!this.matches(':disabled')&&!("
                    + INERT
                    + ")(this)&&("
                    + EDITABLE
                    + ")(this)&&this.checkVisibility({visibilityProperty:true})"
                )
                focused = await self.call_on(
                    page,
                    frame,
                    identity,
                    """function(){
                        if(!(ELIGIBLE))return false;
                        this.focus({preventScroll:true});
                        if(!FOCUSED(this))return false;
                        if(this.isContentEditable){
                            const range=this.ownerDocument.createRange();
                            range.selectNodeContents(this);
                            const selection=this.ownerDocument.getSelection();
                            selection.removeAllRanges();
                            selection.addRange(range);
                        }else{this.select();}
                        return true;
                    }""".replace("ELIGIBLE", eligibility).replace("FOCUSED", f"({FOCUSED})"),
                )
                self.reference(page, target, revision)
                if (
                    focused is not True
                    or await self.call_on(
                        page, frame, identity, f"function(){{return {eligibility}&&({FOCUSED})(this);}}"
                    )
                    is not True
                ):
                    raise BrowserError("Fill requires an enabled, writable text field with focus. No text inserted.")
                self.reference(page, target, revision)
                await self.send_page(page, "Input.insertText", {"text": fill}, mutation=True)
                return

            local, position = await pointer_position(self, page, frame, node.backend, identity, recover=count == 1)
            self.reference(page, target, revision)
            await self.dispatch_input(
                page,
                "Input.dispatchMouseEvent",
                {"type": "mouseMoved", "x": position.x, "y": position.y, "button": "none"},
                frame=position.frame,
            )
            if hover:
                return
            try:
                self.reference(page, target, revision)
                current = await hit_path(self, page, frame, node.backend, identity, fixed=local)
                if isinstance(current, HitFailure):
                    raise BrowserError(f"{current.error()} No click sent after hover.")
                _, verified = current
                self.reference(page, target, revision)
            except BrowserError as exc:
                if page.dialog is not None:
                    raise DialogInterrupted(str(exc), dispatch="dispatched") from exc
                raise
            if (
                verified.frame.session != position.frame.session
                or abs(verified.root_x - position.root_x) > 1
                or abs(verified.root_y - position.root_y) > 1
                or abs(verified.x - position.x) > 1
                or abs(verified.y - position.y) > 1
            ):
                raise BrowserError("Iframe moved after hover. Observe again; no click sent.")
            await self.mouse_click(
                page, {"x": position.x, "y": position.y, "button": button, "clickCount": count}, frame=position.frame
            )

    async def scroll(self, page: Page, *, x: int, y: int, target: str = "", revision: str = "") -> dict:
        self.require_document(page)
        if page.requires_observation:
            raise BrowserError("Observe afresh before acting.")
        if abs(x) > 10000 or abs(y) > 10000:
            raise BrowserError("Scroll distance exceeds 10000 CSS pixels.")
        if target:
            async with self.node(page, target, revision) as (_, frame, identity):
                outcome = await self.call_on(
                    page,
                    frame,
                    identity,
                    """function(x,y){
                        if(!this.isConnected)return {detached:true};
                        const before=[this.scrollLeft,this.scrollTop];
                        if(x||y)this.scrollBy({left:x,top:y,behavior:'instant'});
                        return this.isConnected?{before,after:[this.scrollLeft,this.scrollTop]}:null;
                    }""",
                    x,
                    y,
                    mutation=True,
                )
                if isinstance(outcome, dict) and outcome.get("detached"):
                    raise BrowserError("Scroll target is detached. Observe again.")
        else:
            result = await self.send_page(
                page,
                "Runtime.evaluate",
                {
                    "expression": f"""(()=>{{const x={x},y={y},before=[scrollX,scrollY];
                    if(x||y)scrollBy({{left:x,top:y,behavior:'instant'}});return {{before,after:[scrollX,scrollY]}};}})()""",
                    "returnByValue": True,
                },
                mutation=True,
            )
            outcome = result.get("result", {}).get("value")
        if not isinstance(outcome, dict) or not all(
            isinstance(outcome.get(key), list) and len(outcome[key]) == 2 for key in ("before", "after")
        ):
            return {"error": "Scroll positions could not be verified. Observe before retrying."}
        return {**outcome, "moved": outcome["before"] != outcome["after"]}

    async def dialog(self, page: Page, action: Literal["inspect", "accept", "dismiss"], *, text: str = "") -> str:
        if action != "inspect" and page.requires_observation:
            raise BrowserError("Observe afresh before answering a dialog.")
        current = page.dialog
        if current is None:
            return "No JavaScript dialog is pending."
        if action == "inspect":
            return "JavaScript dialog: " + json.dumps(
                {key: current.get(key, "") for key in ("type", "message", "defaultPrompt")}, ensure_ascii=False
            )
        session = Frame("", current["session"] or page.session)
        await self.send_page(
            page, "Page.handleJavaScriptDialog", {"accept": action == "accept", "promptText": text}, frame=session
        )
        if page.dialog is current:
            self.clear_dialog(page)
        return "Dialog answered. Observe before continuing."

    async def upload(self, page: Page, target: str, paths: tuple[str, ...], *, revision: str) -> str:
        from .dom import INERT

        dispatch = "not_dispatched"
        try:
            self.require_document(page)
            if page.requires_observation:
                raise BrowserError("Observe afresh before acting.")
            if not 1 <= len(paths) <= 16 or any(
                "\x00" in path
                or len(path) > 4096
                or not (PurePosixPath(path).is_absolute() or PureWindowsPath(path).is_absolute())
                for path in paths
            ):
                raise BrowserError("Supply 1-16 absolute file paths on the browser Host.")
            async with self.node(page, target, revision) as (node, frame, identity):
                field = await self.call_on(
                    page,
                    frame,
                    identity,
                    """function(){
                        return this.isConnected&&this.tagName==='INPUT'&&this.type==='file'&&!this.matches(':disabled')&&
                            !INERT(this)&&!this.webkitdirectory?{multiple:this.multiple}:null;
                    }""".replace("INERT", f"({INERT})"),
                )
                if not isinstance(field, dict) or (len(paths) > 1 and not field["multiple"]):
                    raise BrowserError(
                        "Select an enabled file input supporting this number of files. Select directories directly in the browser."
                    )
                self.reference(page, target, revision)
                await self.send_page(
                    page,
                    "DOM.setFileInputFiles",
                    {"backendNodeId": node.backend, "files": list(paths)},
                    frame=frame,
                    mutation=True,
                )
                dispatch = "dispatched"
        except BrowserError as exc:
            if page.dialog is None:
                raise
            return json.dumps(
                {
                    "dispatch": exc.dispatch if dispatch == "not_dispatched" else dispatch,
                    "verification": "unverified",
                    "dialog_pending": True,
                    "error": str(exc),
                }
            )
        finally:
            page.visual = None
        if page.dialog is not None:
            return json.dumps({"dispatch": dispatch, "verification": "unverified", "dialog_pending": True})
        return "Host files selected. Observe the form before submitting."

    async def new_tab(self, source: Page) -> Page:
        with _tab_preflight():
            self.require_document(source)
            frames = await self.documents(source)
            root = next(frame for frame in frames if not frame.parent)
            world = await self.send(
                "Page.createIsolatedWorld", {"frameId": root.identity, "worldName": "a13n-tab"}, root
            )
            name = "a13n-" + secrets.token_hex(12)
            before = {info["targetId"] for info in (await self.send("Target.getTargets"))["targetInfos"]}
        await self.send(
            "Runtime.evaluate",
            {
                "expression": f"!!window.open('about:blank',{json.dumps(name)})",
                "contextId": world["executionContextId"],
                "returnByValue": True,
                "userGesture": True,
            },
            root,
        )
        try:
            async with context_free_timeout(5):
                while True:
                    infos = (await self.send("Target.getTargets"))["targetInfos"]
                    for info in infos:
                        if (
                            info["type"] == "page"
                            and info["targetId"] not in before
                            and info.get("openerId") == source.target
                        ):
                            page = await self.attach(info["targetId"])
                            if await self.evaluate(page, "window.name") == name:
                                if (await self.window(page))["windowId"] != (await self.window(source))["windowId"]:
                                    await self.close_page(page)
                                    raise BrowserError("The browser opened a different window instead of an owned tab.")
                                await self.evaluate(page, "window.name=''")
                                return page
                    await asyncio.sleep(0.025)
        except TimeoutError as exc:
            raise BrowserError(
                "Tab creation did not settle. List tabs before retrying; the tab may already be open.",
                dispatch="unknown",
            ) from exc
        except BrowserError as error:
            if not self.connected or error.dispatch == "unknown":
                raise _tab_outcome_unknown("creation") from None
            raise

    async def close_target(self, target: str) -> None:
        await self.send("Target.closeTarget", {"targetId": target})
        try:
            async with context_free_timeout(5):
                while any(item["targetId"] == target for item in (await self.send("Target.getTargets"))["targetInfos"]):
                    await asyncio.sleep(0.025)
        except TimeoutError as exc:
            raise BrowserError("Tab close has not settled. List tabs before retrying.", dispatch="unknown") from exc
        except BrowserError as error:
            if not self.connected or error.dispatch == "unknown":
                raise _tab_outcome_unknown("close") from None
            raise
        self._destroyed({"targetId": target}, None)

    async def close_page(self, page: Page) -> None:
        await self.close_target(page.target)

    async def close_browser(self) -> None:
        """Explicit process-owner operation; disconnecting never calls this."""
        await self.send("Browser.close")

    async def release_keys(self, page: Page) -> None:
        for key, code, number in (
            ("Shift", "ShiftLeft", 16),
            ("Control", "ControlLeft", 17),
            ("Alt", "AltLeft", 18),
            ("Meta", "MetaLeft", 91),
        ):
            await self.send(
                "Input.dispatchKeyEvent",
                {"type": "keyUp", "key": key, "code": code, "windowsVirtualKeyCode": number, "modifiers": 0},
                page,
            )

    async def close(self) -> None:
        """Disconnect this client; tabs and the browser process remain Host-owned."""
        stopped = self._disconnect()
        for scope in self.scopes:
            scope.retire()
        self.scopes.clear()
        self.owners.clear()
        for page in self.pages.values():
            page.invalidate()
        for task in tuple(self.tasks):
            task.cancel()
        await asyncio.gather(*self.tasks, return_exceptions=True)
        self.tasks.clear()
        self.pages.clear()
        self.orphaned_sessions.clear()
        self.attach_locks.clear()
        await asyncio.shield(stopped)
