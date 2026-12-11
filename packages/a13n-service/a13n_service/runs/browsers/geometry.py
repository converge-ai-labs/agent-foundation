"""Arbitrate managed Browser geometry before dispatch and publish verified measurements."""

from collections.abc import Awaitable, Callable
from datetime import UTC, datetime, timedelta

import anyio
from a13n_harness.capabilities.browser import BrowserError
from a13n_harness.capabilities.browser.cdp import Chromium, Page
from a13n_harness.capabilities.browser.geometry import (
    BrowserResizeResult,
    BrowserSize,
    DisplaySize,
    ViewportSize,
    display_bounds,
)
from pydantic import ValidationError

from a13n_service.infra.db import now, transaction
from a13n_service.infra.errors import conflict, invalid
from a13n_service.infra.ids import new_object_id
from a13n_service.providers.browser.definition import (
    BrowserProviderError,
    DisplayChangeAuthority,
    ResizableBrowserProvider,
)
from a13n_service.runs.browsers import control, lifecycle
from a13n_service.runs.browsers.schemas import Browser, BrowserViewer, GeometryChange, GeometryResult
from a13n_service.runs.browsers.tables import BrowserRow, BrowserSelectionRow
from a13n_service.runs.runtime import Runtime
from a13n_service.tenancy.access import workspace_scope
from a13n_service.tenancy.authorize import Principal


def record(row: BrowserRow, display: BrowserSize | None, resize: bool, *, changed: bool = False) -> None:
    size = display.model_dump() if display is not None else None
    if changed or row.display_size != size or row.desktop_resize_available != resize:
        row.display_size = size
        row.desktop_resize_available = resize
        row.geometry_revision += 1


class CannotFit(BrowserError):
    pass


def display_for(width: int, height: int) -> DisplaySize:
    try:
        return display_bounds(width, height)
    except ValueError as error:
        raise CannotFit("The native window exceeds the supported desktop.") from error


async def resize_viewport(
    browser: Chromium,
    page: Page,
    size: ViewportSize,
    display: BrowserSize | None,
    resize_display: Callable[[DisplaySize], Awaitable[BrowserSize]] | None,
    *,
    tight: bool = False,
    authorize_write: Callable[[], None] | None = None,
) -> BrowserResizeResult:
    async def prepare(width: int, height: int) -> None:
        nonlocal display
        if display is None:
            raise CannotFit("The available work area is unknown.")
        if width < display.width and height < display.height:
            return
        if resize_display is None:
            raise CannotFit("The native window exceeds the fixed desktop.")
        display = await resize_display(display_for(max(width, display.width - 1), max(height, display.height - 1)))
        browser.invalidate_display()

    try:
        result = await browser.resize_viewport(page, size, prepare_bounds=prepare, authorize_write=authorize_write)
        if tight and resize_display is not None:
            bounds = (await browser.window(page))["bounds"]
            fitted = display_for(bounds["width"], bounds["height"])
            if fitted != display:
                display = await resize_display(fitted)
                browser.invalidate_display()
                actual = await browser.viewport(page)
                result = BrowserResizeResult(
                    status="ok" if actual == BrowserSize(**size.model_dump()) else "clamped",
                    requested=size,
                    actual=actual,
                    reobserve=True,
                )
    except CannotFit:
        result = BrowserResizeResult(
            status="cannot_fit", requested=size, actual=await browser.viewport(page), reobserve=True
        )
    return result.model_copy(update={"display": display})


async def live_page(browser: Chromium, target: str) -> Page | None:
    async def exists() -> bool:
        result = await browser.send("Target.getTargets")
        return any(info["type"] == "page" and info["targetId"] == target for info in result["targetInfos"])

    if not await exists():
        return None
    try:
        return await browser.attach(target)
    except BrowserError:
        # Human input can close the tab after inventory. A read or attachment
        # failure before native mutation cannot leave geometry unsettled.
        if await exists():
            raise
        return None


async def human_geometry(
    runtime: Runtime,
    actor: Principal,
    workspace_id: str,
    browser_id: str,
    body: GeometryChange,
) -> GeometryResult:
    size = body.size
    if body.mode == "desktop":
        try:
            size = DisplaySize.model_validate(size.model_dump())
        except ValidationError as error:
            raise invalid("size", "desktop width and height must be even and in range") from error

    claim = new_object_id("bclaim")
    async with transaction(runtime.storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "run")
        row = await lifecycle.find(session, workspace_id, browser_id, lock=True)
        lifecycle.usable(row)
        control.require_viewer(row)
        await lifecycle.authorize_use(session, actor, row, scope)
        current = await now(session)
        if (
            row.control != "human"
            or row.controller_id != actor.id
            or row.generation != body.generation
            or row.episode != body.episode
            or row.viewer is None
            or row.viewer_id is None
            or row.control_expires_at is None
            or row.control_expires_at <= current
            or (row.expires_at is not None and row.expires_at <= current)
            or not await control.controller_allowed(session, runtime, row)
        ):
            raise conflict("browser", browser_id, "browser_control_changed")
        if row.claim_id is not None:
            raise conflict("browser", browser_id, "browser_operation_pending")
        viewer = BrowserViewer.model_validate(lifecycle.reveal(runtime, row, "viewer", row.viewer))
        deadline = min(row.control_expires_at, viewer.expires_at, row.expires_at or viewer.expires_at)
        seconds = min(runtime.settings.providers.operation_seconds, (deadline - current).total_seconds())
        if seconds < 1:
            raise conflict("browser", browser_id, "browser_control_expired")
        selected = await lifecycle.target(session, runtime, row)
        assert selected.account is not None and selected.state is not None
        selection = await session.get(BrowserSelectionRow, (row.id, row.controller_thread_id))
        target = selection.target_id if selection is not None and selection.generation == row.generation else None
        if body.mode == "viewport" and target is None:
            raise conflict("browser", browser_id, "browser_selection_missing")
        authority = DisplayChangeAuthority(
            row.viewer_id, row.episode, min(deadline, current + timedelta(seconds=seconds))
        )
        row.claim_id, row.claim_until = claim, current + timedelta(seconds=seconds + 15)
        previous_display = BrowserSize.model_validate(row.display_size) if row.display_size is not None else None
        resize_available = row.desktop_resize_available

    state = selected.state
    assert state is not None

    # Native work and connection cleanup are bounded and outside the DB. Request
    # cancellation does not release a claim before the native outcome is accounted for.
    result: BrowserResizeResult | None = None
    writes = 0
    missing_selection = False
    uncertain = False

    def write() -> None:
        nonlocal writes
        if datetime.now(UTC) >= authority.expires_at:
            raise BrowserError("Human control has expired.")
        writes += 1

    with anyio.CancelScope(shield=True):
        try:
            with anyio.fail_after(seconds):
                async with lifecycle.open_provider(runtime, selected.account) as provider:
                    if not isinstance(provider, ResizableBrowserProvider):
                        result = BrowserResizeResult(status="unsupported", requested=size, display=previous_display)
                    else:
                        display, resize_available = await provider.display_geometry(state)

                        async def set_display(requested: DisplaySize) -> BrowserSize:
                            nonlocal writes
                            write()
                            try:
                                actual, supported = await provider.display_geometry(
                                    state, requested, controller=authority
                                )
                            except BrowserProviderError as error:
                                if error.certainty != "unknown":
                                    writes -= 1  # An explicit refusal leaves only earlier writes to account for.
                                raise
                            if not supported or actual is None:
                                raise BrowserError("The display resize outcome is unknown.", dispatch="unknown")
                            return actual

                        if body.mode == "desktop" and not resize_available:
                            result = BrowserResizeResult(
                                status="unsupported", requested=size, actual=display, display=display
                            )
                        else:
                            browser = await provider.connect(state) if target is not None else None
                            try:
                                page = await live_page(browser, target) if browser is not None and target else None
                                if body.mode == "viewport":
                                    if browser is None or page is None:
                                        missing_selection = True
                                    else:
                                        result = await resize_viewport(
                                            browser,
                                            page,
                                            size,
                                            display,
                                            set_display if resize_available else None,
                                            tight=True,
                                            authorize_write=write,
                                        )
                                else:
                                    assert isinstance(size, DisplaySize)
                                    window = (
                                        (await browser.window(page))["windowId"]
                                        if browser is not None and page is not None
                                        else None
                                    )
                                    actual = await set_display(size)
                                    if browser is not None and page is not None and window is not None:
                                        write()
                                        await browser.activate(page)
                                        write()
                                        await browser.window_bounds(window, {"windowState": "maximized"})
                                    result = BrowserResizeResult(
                                        status="ok" if actual == BrowserSize(**size.model_dump()) else "clamped",
                                        requested=size,
                                        actual=actual,
                                        display=actual,
                                        reobserve=True,
                                    )
                            finally:
                                if browser is not None:
                                    with anyio.move_on_after(5, shield=True):
                                        await browser.close()
        except BrowserProviderError as error:
            uncertain = writes > 0 and error.certainty == "unknown"
            result = None
        except BrowserError as error:
            uncertain = writes > 0 and error.dispatch == "unknown"
            result = None
        except Exception:
            uncertain = writes > 0
            result = None
        async with transaction(runtime.storage) as session:
            row = await lifecycle.find(session, workspace_id, browser_id, lock=True)
            current = await now(session)
            owns_claim = (
                row.claim_id == claim
                and row.claim_until is not None
                and row.claim_until > current
                and row.generation == body.generation
                and row.episode == body.episode
            )
            if owns_claim:
                row.claim_id = row.claim_until = None
                if result is None and writes:
                    record(row, None, resize_available)
                    row.observation_epoch += 1
                elif result is not None:
                    record(row, result.display, resize_available, changed=result.reobserve)
                if result is not None and result.reobserve:
                    row.observation_epoch += 1
            await session.flush()
            metadata = Browser.model_validate(row)

    if uncertain:
        with anyio.move_on_after(10, shield=True):
            await control.reconcile(runtime, workspace_id, browser_id)
    if not owns_claim or metadata.control != "human":
        raise conflict("browser", browser_id, "browser_control_changed")
    if missing_selection:
        raise conflict("browser", browser_id, "browser_selection_missing")
    if result is None:
        raise conflict(
            "browser", browser_id, "browser_geometry_unconfirmed" if uncertain else "browser_geometry_refused"
        )
    return GeometryResult(browser=metadata, result=result)
