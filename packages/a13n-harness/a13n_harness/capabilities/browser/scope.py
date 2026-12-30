"""Host-owned tab scopes shared by standalone and embedded browser use."""

from __future__ import annotations

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import asynccontextmanager, contextmanager, nullcontext
from typing import Literal

from pydantic import JsonValue

from a13n_harness.providers.endpoint_policy import EndpointPolicy

from . import (
    BrowserError,
    BrowserHumanControl,
    BrowserObservation,
    BrowserQuery,
    BrowserScreenshot,
    BrowserTab,
    BrowserTabAction,
)
from .actions import Action, Clip, Condition
from .cdp import _DEFAULT_ENDPOINT_POLICY, Chromium, Page, _tab_outcome_unknown, _tab_preflight
from .geometry import BrowserResizeResult, ViewportSize


class SharedWindow(BrowserError):
    """The Host cannot safely resize a window containing foreign tabs."""


class CdpBrowserBackend:
    """Tab access and owned cleanup on a borrowed Chromium connection.

    Hosts authorize the binding and may supply check_access for live revocation.
    tab_access defaults to owned targets; global access includes all live pages
    without claiming them. Bindings share one Chromium runtime and profile.
    """

    def __init__(
        self,
        browser: Chromium,
        page: Page | None = None,
        *,
        check_access: Callable[[], None] | None = None,
        new_window: bool = False,
        tab_access: Literal["owned", "global"] = "owned",
        fallback_selection: bool = True,
        tab_placement: Literal["thread_window", "target_only"] = "thread_window",
    ) -> None:
        if tab_access not in {"owned", "global"}:
            raise ValueError("tab_access must be 'owned' or 'global'.")
        self.browser = browser
        self.tab_access = tab_access
        self.fallback_selection = fallback_selection
        self.new_window = new_window
        self.tab_placement = tab_placement
        self.check_access = check_access
        self._targets: dict[str, None] = {}
        self._download_targets: set[str] = set()
        self._selected: str | None = None
        self._lock = asyncio.Lock()
        self._reference_owner = object()
        self._retired = False
        self._paused = False
        self._handback = asyncio.Event()
        self._handback.set()
        if page is not None:
            if browser.pages.get(page.target) is not page:
                raise BrowserError("Page does not belong to this browser connection.")
            if tab_access == "owned":
                self._claim(page.target)
            self._selected = page.target
        browser.scopes.add(self)

    @property
    def targets(self) -> frozenset[str]:
        """Owned cleanup targets, independent of global visibility; process-local only."""
        return frozenset(self._targets)

    @property
    def selected_target(self) -> str | None:
        """The logical selection, which may not have an attached page session."""
        return self._selected

    @property
    def page(self) -> Page:
        """The selected attached page, for trusted Host presentation operations."""
        page = self.browser.pages.get(self._selected or "")
        if page is None:
            raise BrowserError("No selected page. List tabs, then select or open a tab.")
        return page

    def _claim(self, target: str) -> None:
        owner = self.browser.owners.get(target)
        if owner is not None and owner is not self:
            raise BrowserError("Tab belongs to another browser scope.")
        self.browser.owners[target] = self
        self._targets[target] = None
        self._download_targets.add(target)

    def claim_host_target(self, target: str, *, select: bool = False) -> None:
        """Reconcile an exact live target validated by the Host, even while paused."""
        self._claim(target)
        if select and self._selected != target:
            self._selected = target
            self.invalidate()

    def select_host_target(self, target: str) -> bool:
        """Select an owned target validated by the Host without reclaiming closed tabs."""
        if target not in self._targets:
            return False
        if self._selected != target:
            self._selected = target
            self.invalidate()
        return True

    def drop_closed_targets(self, closed: set[str]) -> None:
        """Prune targets explicitly confirmed gone without touching newly opened tabs."""
        for target in self._targets.keys() & closed:
            self._removed(target)
        if self._selected is not None and self._selected in closed:
            self._removed(self._selected)

    def restore_targets(self, *, owned: frozenset[str], selected: str | None, live: set[str]) -> None:
        """Restore exact Host-verified identities from a prior scope on the same browser."""
        for target in owned & live:
            if target not in self.browser.owners:
                self._claim(target)
        self._selected = selected if selected in live else None

    def reconcile_targets(self, live: set[str]) -> None:
        """Prune closed targets from the Host's live browser inventory."""
        for target in self._targets.keys() - live:
            self._removed(target)
        if self._selected is not None and self._selected not in live:
            self._removed(self._selected)

    def _removed(self, target: str) -> None:
        self._targets.pop(target, None)
        if self.browser.owners.get(target) is self:
            self.browser.owners.pop(target)
        if self._selected == target:
            self._selected = next(reversed(self._targets), None) if self.fallback_selection else None
            self.invalidate()

    def clear_selection(self) -> None:
        """Let a Host clear a lost durable selection without choosing another owned tab."""
        self.invalidate()
        self._selected = None

    def invalidate(self) -> None:
        """Require fresh observation after human input or Host selection changes."""
        for target in self._targets.keys() | {self._selected}:
            if page := self.browser.pages.get(target or ""):
                page.invalidate()
                page.requires_observation = True

    def _check(self) -> None:
        if self._retired or self.browser.disconnected:
            raise BrowserError("Browser scope is closed or disconnected. Ask the Host for a new binding.")
        if self.check_access is not None:
            self.check_access()
        if self._paused:
            raise BrowserHumanControl("Browser scope is paused for human control.")

    @asynccontextmanager
    async def _operation(self) -> AsyncIterator[None]:
        self._check()
        async with self._lock:
            self._check()
            yield

    async def _selected_page(self) -> Page:
        if self._selected is None:
            raise BrowserError("No tabs remain. Open a tab with browser_tabs.")
        if self._selected not in self.browser.pages:
            try:
                page = await self.browser.attach(self._selected, enable_timeout=2)
            except TimeoutError as error:
                raise BrowserError(
                    "The selected tab did not respond while reattaching. "
                    "If a modal JavaScript dialog is open, dismiss it directly in the browser."
                ) from error
            page.requires_observation = True
        return self.page

    @asynccontextmanager
    async def _page_operation(self, page: Page) -> AsyncIterator[None]:
        async with page.lock:
            self._check()
            if self.browser.pages.get(page.target) is not page:
                raise BrowserError("The requested browser tab no longer exists. List tabs again.")
            if page.reference_owner is not self._reference_owner:
                if page.reference_owner is not None:
                    page.invalidate()
                    page.requires_observation = True
                page.reference_owner = self._reference_owner
            yield

    async def _close_target(self, target: str, *, cleanup: bool = False) -> None:
        # Cleanup also drains operations from other bindings using this page.
        if page := self.browser.pages.get(target):
            async with page.lock:
                if not cleanup:
                    self._check()
                await self.browser.close_target(target)
        else:
            if not cleanup:
                self._check()
            await self.browser.close_target(target)

    async def attach(self, target: str, *, select: bool = True) -> None:
        """Host-only admission of an exact live target, including best-effort reattachment."""
        async with self._operation():
            infos = (await self.browser.send("Target.getTargets"))["targetInfos"]
            if not any(info["targetId"] == target and info["type"] == "page" for info in infos):
                raise BrowserError("The requested browser tab no longer exists.")
            self._check()
            if self.tab_access == "owned":
                self._claim(target)
            page = await self.browser.attach(target)
            async with self._page_operation(page):
                page.invalidate()
                page.requires_observation = True
                if select:
                    self._selected = target

    async def _refresh(self) -> list[dict]:
        infos = (await self.browser.send("Target.getTargets"))["targetInfos"]
        # Events normally claim popups synchronously. Reconcile missed events by
        # exact opener ancestry only, never by title, URL or foreground window.
        pending = [info for info in infos if info["type"] == "page"]
        while True:
            added = False
            for info in pending:
                if info["targetId"] not in self.browser.owners and info.get("openerId") in self._targets:
                    self._claim(info["targetId"])
                    added = True
            if not added:
                break
        live = {info["targetId"] for info in pending}
        self.reconcile_targets(live)
        return [info for info in pending if self.tab_access == "global" or info["targetId"] in self._targets]

    async def pause(self) -> None:
        """Block admission immediately and drain this scope before human input."""
        if self._retired or self.browser.disconnected:
            raise BrowserError("Browser scope is closed or disconnected.")
        self._paused = True
        self._handback.clear()
        async with self._lock:
            self.invalidate()

    def resume(self) -> None:
        """Release a drained scope; the Host owns viewer authority and revocation."""
        if self._lock.locked():
            raise BrowserError("Wait for pause to drain before resuming browser tools.")
        self.invalidate()
        self._paused = False
        self._handback.set()

    async def wait_for_handback(self) -> None:
        await self._handback.wait()
        self._check()

    def retire(self) -> None:
        """Revoke this binding without closing targets or disconnecting the client."""
        self._retired = True
        self.invalidate()
        self._handback.set()

    async def close(self) -> None:
        """Retire, drain, then close only owned tabs. Failed cleanup can be retried."""
        self.retire()
        async with self._lock:
            await self._refresh()
            attempted: set[str] = set()
            errors = []
            while remaining := self.targets - attempted:
                for target in remaining:
                    attempted.add(target)
                    try:
                        await self._close_target(target, cleanup=True)
                    except BrowserError as exc:
                        errors.append(exc)
            if errors:
                raise BrowserError("Some scoped tabs could not be closed; the Host may retry cleanup.") from errors[0]
            for guid, item in tuple(self.browser.download_records.items()):
                if item["page"] in self._download_targets:
                    self.browser.download_records.pop(guid)
            for target in self._download_targets:
                self.browser.download_omitted.pop(target, None)
            self._download_targets.clear()
            self.browser.scopes.discard(self)

    @classmethod
    @asynccontextmanager
    async def connect(
        cls, cdp_url: str, *, endpoint_policy: EndpointPolicy = _DEFAULT_ENDPOINT_POLICY
    ) -> AsyncIterator[CdpBrowserBackend]:
        """Own a tab scope and guarded client, never the browser process."""
        browser = await Chromium.connect(cdp_url, endpoint_policy=endpoint_policy)
        backend = None
        try:
            backend = cls(browser, await browser.create())
            yield backend
        finally:
            try:
                if backend is not None:
                    await backend.close()
            finally:
                await browser.close()

    async def resize_selected_viewport(
        self, size: ViewportSize, *, prepare_bounds: Callable[[int, int], Awaitable[None]] | None = None
    ) -> BrowserResizeResult:
        """Host calls this under exclusive geometry admission for the live browser."""
        async with self._operation():
            page = await self._selected_page()
            async with self._page_operation(page):
                if self.tab_placement == "thread_window":
                    return await self.browser.resize_viewport(page, size, prepare_bounds=prepare_bounds)
                return await self.resize_owned_viewport(page, size, prepare_bounds=prepare_bounds)

    async def resize_owned_viewport(
        self,
        page: Page,
        size: ViewportSize,
        *,
        prepare_bounds: Callable[[int, int], Awaitable[None]] | None = None,
        authorize_write: Callable[[], None] | None = None,
    ) -> BrowserResizeResult:
        """Refuse native writes if a page from another scope could share the window."""

        async def verify_window(window: int) -> None:
            check = self._check if authorize_write is None else authorize_write
            check()
            infos = (await self.browser.send("Target.getTargets"))["targetInfos"]
            for info in infos:
                if info["type"] == "page" and info["targetId"] not in self._targets:
                    try:
                        foreign = await self.browser.send("Browser.getWindowForTarget", {"targetId": info["targetId"]})
                    except BrowserError:
                        raise SharedWindow("The browser window's scope could not be verified.") from None
                    if foreign["windowId"] == window:
                        raise SharedWindow("The browser window contains unowned tabs.")
            check()

        try:
            return await self.browser.resize_viewport(
                page, size, prepare_bounds=prepare_bounds, verify_window=verify_window, authorize_write=authorize_write
            )
        except BrowserError as error:
            cause = error.__cause__
            # cdp-use preserves explicit CDP error responses in RuntimeError's payload.
            if isinstance(error, SharedWindow) or (
                isinstance(cause, RuntimeError) and cause.args and isinstance(cause.args[0], dict)
            ):
                return BrowserResizeResult(status="unsupported", requested=size, reobserve=page.requires_observation)
            raise

    async def observe(self, query: BrowserQuery | None = None) -> BrowserObservation:
        async with self._operation():
            page = await self._selected_page()
            async with self._page_operation(page):
                return await self.browser.observe(page, query)

    async def read(
        self,
        kind: Literal["text", "links", "tables", "forms"],
        *,
        target: str = "",
        revision: str = "",
        frame_index: int = 0,
        offset: int = 0,
        limit: int = 100,
    ) -> str:
        async with self._operation():
            page = await self._selected_page()
            async with self._page_operation(page):
                return await self.browser.read(
                    page, kind, target=target, revision=revision, frame_index=frame_index, offset=offset, limit=limit
                )

    @asynccontextmanager
    async def _programming_page(self) -> AsyncIterator[Page]:
        async with self._operation():
            page = await self._selected_page()
            async with self._page_operation(page):
                if page.requires_observation:
                    raise BrowserError("Observe afresh before acting.")
                try:
                    yield page
                finally:
                    page.invalidate()

    async def js(self, expression: str) -> JsonValue:
        from .programming import evaluate

        async with self._programming_page() as page:
            return await evaluate(self.browser, page, expression)

    async def cdp(self, method: str, params: dict[str, JsonValue] | None = None) -> dict[str, JsonValue]:
        from .programming import command

        async with self._programming_page() as page:
            return await command(self.browser, page, method, params)

    async def screenshot(self, *, full_page: bool = False, clip: Clip | None = None) -> BrowserScreenshot:
        from .visual import capture

        async with self._operation():
            page = await self._selected_page()
            async with self._page_operation(page):
                return await capture(self.browser, page, full_page=full_page, clip=clip)

    async def navigate(
        self, url: str = "", *, action: Literal["goto", "back", "forward", "reload"] = "goto", timeout: float = 25
    ) -> str:
        loop = asyncio.get_running_loop()
        end = loop.time() + timeout
        try:
            async with asyncio.timeout_at(end) as admission:
                async with self._operation():
                    page = await self._selected_page()
                    async with self._page_operation(page):
                        if page.requires_observation:
                            raise BrowserError("Observe afresh before acting.")
                        # The page operation owns dispatch-aware timeout reporting.
                        admission.reschedule(None)
                        return await self.browser.navigate(page, url, action=action, timeout=end - loop.time())
        except TimeoutError:
            return '{"verification":"timed_out","dispatch":"not_dispatched"}'

    async def wait(self, condition: Condition, *, revision: str = "", timeout: float = 10) -> str:
        from .interaction import wait

        try:
            async with asyncio.timeout(timeout):
                async with self._operation():
                    page = await self._selected_page()
                    async with self._page_operation(page):
                        return await wait(self.browser, page, condition, revision=revision, check_access=self._check)
        except TimeoutError:
            return '{"verification":"timed_out","dispatch":"not_dispatched"}'

    async def interact(self, action: Action, *, revision: str = "") -> str:
        from .interaction import interact

        async with self._operation():
            page = await self._selected_page()
            async with self._page_operation(page):
                return await interact(self.browser, page, action, revision=revision)

    @contextmanager
    def _after_tab_mutation(self, action: Literal["creation", "close"]) -> Iterator[None]:
        try:
            yield
        except BrowserError as error:
            if error.dispatch != "unknown" or not self.browser.connected:
                raise _tab_outcome_unknown(action) from None
            raise

    async def tabs(self, action: BrowserTabAction, *, target: str = "", url: str = "") -> tuple[BrowserTab, ...]:
        async with self._operation():
            with _tab_preflight() if action in {"new", "close"} else nullcontext():
                infos = await self._refresh()
            if action in {"select", "close"} and target not in {info["targetId"] for info in infos}:
                raise BrowserError("Tab is not owned or accessible in this browser scope. List tabs again.")
            if action == "new":
                if self.tab_placement == "target_only":
                    # Keep a native window when supported, without depending on window grouping to claim a target.
                    page = await self.browser.create(new_window=self.new_window)
                elif self._selected is None or self.browser.owners.get(self._selected) is not self:
                    # Do not use a borrowed opener: its popups belong to its owner.
                    # Recreate a lost owned window when this scope had one.
                    page = await self.browser.create(new_window=self.new_window or bool(self._download_targets))
                else:
                    with _tab_preflight():
                        source = await self._selected_page()
                    async with self._page_operation(source):
                        page = await self.browser.new_tab(source)
                with self._after_tab_mutation("creation"):
                    # Register even if close/pause began during creation: cleanup must
                    # see the late target. Never navigate it after retirement.
                    self._claim(page.target)
                    self._selected = page.target
                    if self._retired or self._paused:
                        raise _tab_outcome_unknown("creation")
                    async with self._page_operation(page):
                        page.invalidate()
                        page.requires_observation = True
                        if url:
                            result = json.loads(await self.browser.navigate(page, url))
                            if result["verification"] != "passed":
                                raise BrowserError(
                                    "Tab opened, but navigation did not finish: "
                                    + result.get("error", "unknown outcome")
                                    + " List tabs before continuing; do not repeat tab creation.",
                                    dispatch="unknown",
                                )
                    infos = await self._refresh()
            elif action == "select":
                page = await self.browser.attach(target)
                async with self._page_operation(page):
                    page.invalidate()
                    page.requires_observation = True
                    self._selected = target
            elif action == "close":
                await self._close_target(target)
                with self._after_tab_mutation("close"):
                    infos = await self._refresh()
            return tuple(
                BrowserTab(
                    info["targetId"], info.get("title", ""), info.get("url", ""), info["targetId"] == self._selected
                )
                for info in infos
            )

    async def dialog(self, action: Literal["inspect", "accept", "dismiss"], *, text: str = "") -> str:
        async with self._operation():
            page = await self._selected_page()
            async with self._page_operation(page):
                return await self.browser.dialog(page, action, text=text)

    async def upload(self, target: str, paths: tuple[str, ...], *, revision: str) -> str:
        async with self._operation():
            page = await self._selected_page()
            async with self._page_operation(page):
                return await self.browser.upload(page, target, paths, revision=revision)

    async def downloads(self) -> str:
        async with self._operation():
            targets = self._download_targets
            if self.tab_access == "global":
                targets = targets | {item["page"] for item in self.browser.download_records.values()}
                targets |= self.browser.download_omitted.keys()
            return self.browser.downloads(targets)
