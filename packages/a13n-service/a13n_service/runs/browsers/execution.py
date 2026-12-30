"""Borrow Harness CDP execution; Service owns admission and exact durable tab identities."""

import asyncio
import json
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AsyncExitStack, asynccontextmanager
from typing import Literal, Never

import anyio
from a13n_harness import RunError
from a13n_harness.capabilities.browser import (
    BrowserError,
    BrowserHumanControl,
    BrowserObservation,
    BrowserQuery,
    BrowserReadKind,
    BrowserReferenceScope,
    BrowserRuntimeChanged,
    BrowserScreenshot,
    BrowserTab,
    BrowserTabAction,
)
from a13n_harness.capabilities.browser.actions import Action, Clip, Condition
from a13n_harness.capabilities.browser.geometry import BrowserResizeResult, BrowserSize, DisplaySize, ViewportSize
from a13n_harness.capabilities.browser.scope import CdpBrowserBackend
from a13n_harness.providers.endpoint_policy import EndpointPolicyError
from a13n_harness.tools import current_invocation_scope
from pydantic import JsonValue
from sqlalchemy import select
from sqlalchemy.dialects.postgresql import insert

from a13n_service.infra.db import transaction
from a13n_service.infra.errors import ServiceError
from a13n_service.infra.ids import new_object_id
from a13n_service.providers.browser.definition import BrowserProviderError, ResizableBrowserProvider
from a13n_service.runs.attempts import AuthorityRevoked, Lease, LeaseLost
from a13n_service.runs.browsers import admission, geometry, lifecycle
from a13n_service.runs.browsers.files import Files
from a13n_service.runs.browsers.schemas import BrowserBinding
from a13n_service.runs.browsers.tables import BrowserSelectionRow, BrowserTabRow
from a13n_service.runs.calls import CallCheck, Refused
from a13n_service.runs.runtime import Runtime
from a13n_service.runs.tool_executions.authority import lock_owner


class _SetupTimedOut(TimeoutError):
    pass


@asynccontextmanager
async def _setup_deadline(deadline: float | None) -> AsyncIterator[asyncio.Timeout]:
    scope = asyncio.timeout_at(deadline)
    try:
        async with scope:
            yield scope
    except TimeoutError:
        # A scheduled deadline means the timeout came from setup, before native handoff or settlement.
        if scope.when() is not None:
            raise _SetupTimedOut from None
        raise


class Backend:
    def __init__(
        self,
        runtime: Runtime,
        lease: Lease,
        binding: BrowserBinding,
        check: CallCheck,
        stack: AsyncExitStack,
        enabled: frozenset[str],
    ):
        self.runtime, self.lease, self.binding, self.check, self.stack = runtime, lease, binding, check, stack
        self.enabled = enabled
        self.native: CdpBrowserBackend | None = None
        self.files: Files | None = None
        self.display_provider: ResizableBrowserProvider | None = None
        self.display_state: dict[str, JsonValue] | None = None
        self.lock = asyncio.Lock()
        self.reference_scope = BrowserReferenceScope()
        self.episode: int | None = None
        self.epoch: int | None = None
        self.generation: int | None = None
        self.selected: str | None = None
        self.connection = AsyncExitStack()
        self.stack.push_async_callback(self._disconnect)

    async def _disconnect(self) -> None:
        if self.native is not None:
            self.native.retire()
        await self.connection.aclose()
        self.native = None
        self.files = None
        self.display_provider = None
        self.display_state = None
        self.epoch = None

    async def _runtime_changed(self) -> Never:
        await self._disconnect()
        self.generation = None
        raise BrowserRuntimeChanged("Browser runtime changed.")

    async def _connect(self, permit: admission.Permit) -> CdpBrowserBackend:
        if self.generation is not None and self.generation != permit.generation:
            await self._runtime_changed()
        selected = await lifecycle.ready_target(
            self.runtime,
            self.lease.workspace_id,
            self.binding.browser_id,
            configuration=permit.configuration,
            activation=permit.activation,
        )
        if selected.generation != permit.generation:
            await self._runtime_changed()
        reconnecting = self.native is not None and not self.native.browser.connected
        if reconnecting:
            self.reference_scope.advance()
            await self._disconnect()
        if self.native is None:
            assert selected.state is not None
            try:
                async with AsyncExitStack() as connection:
                    with anyio.fail_after(self.runtime.settings.providers.operation_seconds):
                        if selected.account is None:
                            browser, fingerprint = await lifecycle.connect_external(
                                self.runtime, selected.state, self.runtime.endpoint_policy.for_run(permit.configuration)
                            )
                            connection.push_async_callback(browser.close)
                            if not await lifecycle.record_external_runtime(self.runtime, selected, fingerprint):
                                await self._runtime_changed()
                        else:
                            provider = await connection.enter_async_context(
                                lifecycle.open_provider(self.runtime, selected.account)
                            )
                            browser = await provider.connect(selected.state)
                            connection.push_async_callback(browser.close)
                            if isinstance(provider, ResizableBrowserProvider):
                                self.display_provider, self.display_state = provider, selected.state
                            if self.runtime.registry.get("browser", selected.account.type).supports_files:
                                self.files = Files(
                                    self.runtime,
                                    self.lease,
                                    self.binding.browser_id,
                                    permit.generation,
                                    provider,
                                    selected.state,
                                )
                    self.native = CdpBrowserBackend(browser, fallback_selection=False)
                    self.generation = permit.generation
                    self.connection = connection.pop_all()
            except BrowserRuntimeChanged:
                raise
            except Exception as error:
                if reconnecting:
                    self.generation = None
                    if isinstance(error, (ServiceError, BrowserProviderError)):
                        reason = f" ({error.code})"
                    elif isinstance(error, TimeoutError):
                        reason = " (timed out)"
                    elif isinstance(error, (BrowserError, EndpointPolicyError)):
                        raise BrowserRuntimeChanged(
                            f"Browser connection was lost and could not reconnect. {error}"
                        ) from None
                    else:
                        reason = ""
                    raise BrowserRuntimeChanged(
                        f"Browser connection was lost and could not reconnect{reason}."
                    ) from None
                raise
        if reconnecting:
            raise BrowserRuntimeChanged("Browser connection was lost and re-established.")
        return self.native

    async def _sync(self, native: CdpBrowserBackend, permit: admission.Permit) -> None:
        infos = (await native.browser.send("Target.getTargets"))["targetInfos"]
        pages = {info["targetId"]: info for info in infos if info["type"] == "page"}
        async with transaction(self.runtime.storage) as session:
            owners = {
                row.target_id: row.thread_id
                for row in await session.scalars(
                    select(BrowserTabRow).where(
                        BrowserTabRow.browser_id == self.binding.browser_id,
                        BrowserTabRow.generation == permit.generation,
                    )
                )
            }
            discovered: dict[str, str] = {}
            while True:
                added = {
                    target: owners[info["openerId"]]
                    for target, info in pages.items()
                    if target not in owners and info.get("openerId") in owners
                }
                if not added:
                    break
                discovered.update(added)
                owners.update(added)
            # Ownership is append-only within a generation. Concurrent discovery may insert the same
            # exact popup, but must never change its opener's owner or invert Thread -> Browser locks.
            await lifecycle.lock_owners(session, discovered.values())
            row = await lifecycle.find(session, self.lease.workspace_id, self.binding.browser_id, lock=True)
            if row.generation != permit.generation:
                raise BrowserRuntimeChanged("Browser runtime changed.")
            for target, owner in discovered.items():
                await session.execute(
                    insert(BrowserTabRow)
                    .values(
                        browser_id=row.id,
                        workspace_id=row.workspace_id,
                        target_id=target,
                        thread_id=owner,
                        generation=permit.generation,
                    )
                    .on_conflict_do_nothing()
                )
            selected_id = permit.selected_id
            if self.binding.tab_access == "thread" and (
                selected_id is None or owners.get(selected_id) != self.lease.thread_id
            ):
                selected_id = None
        if self.epoch != permit.epoch - 1:
            native.invalidate()
        # Restore cleanup ownership before widening visibility; observing a global target never claims it.
        native.tab_access = "owned"
        for target, owner in owners.items():
            if owner == self.lease.thread_id and target in pages and target not in native.targets:
                await native.attach(target, select=False)
        native.tab_access = "global" if self.binding.tab_access == "global" else "owned"
        try:
            local_selected = native.page.target
        except BrowserError:
            local_selected = None
        if selected_id is not None and selected_id in pages:
            if selected_id != local_selected:
                await native.attach(selected_id)
            self.selected = selected_id
        else:
            native.clear_selection()
            self.selected = None
        # No identity inference or implicit replacement after a selected page disappears.

    async def _save(self, native: CdpBrowserBackend, permit: admission.Permit) -> None:
        try:
            selected = native.page.target
        except BrowserError:
            selected = None
        async with transaction(self.runtime.storage) as session:
            await lifecycle.lock_owners(session, (self.lease.thread_id,))
            try:
                await lock_owner(session, self.runtime, self.lease, cleanup=True)
            except (LeaseLost, AuthorityRevoked):
                return
            row = await lifecycle.find(session, self.lease.workspace_id, self.binding.browser_id, lock=True)
            if row.generation != permit.generation:
                return
            for target in native.targets:
                await session.execute(
                    insert(BrowserTabRow)
                    .values(
                        browser_id=row.id,
                        workspace_id=row.workspace_id,
                        target_id=target,
                        thread_id=self.lease.thread_id,
                        generation=row.generation,
                    )
                    .on_conflict_do_nothing()
                )
            await session.execute(
                insert(BrowserSelectionRow)
                .values(
                    browser_id=row.id,
                    workspace_id=row.workspace_id,
                    thread_id=self.lease.thread_id,
                    generation=row.generation,
                    target_id=selected,
                )
                .on_conflict_do_update(
                    index_elements=["browser_id", "thread_id"],
                    set_={
                        "generation": row.generation,
                        "target_id": selected,
                    },
                )
            )
        self.selected, self.epoch = selected, permit.epoch

    async def _call[T](
        self,
        tool: str,
        call: Callable[[CdpBrowserBackend, admission.Permit, float | None], Awaitable[T]],
        *,
        inventory: bool = False,
        browser_wide: bool = False,
        deadline: float | None = None,
    ) -> T:
        if tool not in self.enabled:
            raise BrowserError("This browser tool is disabled for the Agent.")
        async with _setup_deadline(deadline) as timeout_scope, self.lock:
            self.reference_scope.check()
            reference_epoch = self.reference_scope.epoch
            try:
                permit = await admission.admit(
                    self.runtime,
                    self.lease,
                    self.binding,
                    inventory=inventory,
                    browser_wide=browser_wide,
                    expected_generation=self.generation,
                )
            except BrowserRuntimeChanged:
                self.reference_scope.advance()
                await self._disconnect()
                self.generation = None
                raise
            except BrowserHumanControl:
                self.episode = None
                self.reference_scope.advance()
                raise
            except ServiceError as error:
                raise BrowserError(f"Browser access refused ({error.code}).") from None
            known = True
            native = None
            synced = False
            dispatched = False
            try:
                previous_episode, self.episode = self.episode, permit.episode
                if previous_episode is not None and previous_episode != permit.episode:
                    raise BrowserRuntimeChanged("Browser control episode changed.")
                try:
                    invocation = current_invocation_scope().invocation
                except RuntimeError:
                    raise RunError("A browser call has no tool call identity", code="call_unidentified") from None
                try:
                    await self.check.tool_call(
                        call_id=invocation.tool_call_id,
                        source="browser",
                        tool_name=invocation.tool_name,
                        provider_id=permit.provider_id,
                    )
                except Refused as error:
                    raise RunError(str(error), code="call_refused") from error
                permit = await admission.prepare(self.runtime, self.lease, permit)
                native = await self._connect(permit)
                await self._sync(native, permit)
                synced = True
                if not inventory:

                    def exact_selection() -> None:
                        if native.page.target != permit.selected_id:
                            raise BrowserError("The selected page disappeared. List tabs and select explicitly.")

                    native.check_access = exact_selection
                    exact_selection()
                await admission.recheck(self.runtime, self.lease, self.binding, permit)
                remaining = None
                if deadline is not None:
                    remaining = deadline - asyncio.get_running_loop().time()
                    if remaining <= 0:
                        raise _SetupTimedOut
                    # Harness owns dispatch-aware timeouts after handoff.
                    timeout_scope.reschedule(None)
                known = False
                dispatched = True
                result = await call(native, permit, remaining)
                known = not (
                    tool in {"act", "navigate", "wait"}
                    and isinstance(result, str)
                    and result.startswith("{")
                    and json.loads(result).get("dispatch") == "unknown"
                )
                return result
            except asyncio.CancelledError:
                # Cancelling a read-only wait leaves no dispatched page action.
                known = known or tool == "wait"
                raise
            except BrowserError as error:
                if isinstance(error, (BrowserRuntimeChanged, BrowserHumanControl)):
                    if not dispatched:
                        synced = False
                    self.episode = None
                    if reference_epoch == self.reference_scope.epoch:
                        self.reference_scope.advance()
                known = known or error.dispatch != "unknown"
                raise
            except BrowserProviderError as error:
                known = known or error.certainty != "unknown"
                raise BrowserError(
                    f"Browser provider operation failed ({error.code}).",
                    dispatch="not_dispatched" if known else "unknown",
                ) from None
            except ServiceError as error:
                # Asset authorization/publication failures have no unknown page operation.
                known = known or tool == "files"
                raise BrowserError(f"Browser unavailable ({error.code}).") from None
            except Exception as error:
                if deadline is not None and not dispatched and isinstance(error, TimeoutError):
                    raise _SetupTimedOut from None
                if isinstance(error, (RunError, LeaseLost, AuthorityRevoked)):
                    raise
                raise BrowserError(
                    "Browser operation failed; observe before deciding what to do next.",
                    dispatch="not_dispatched" if known else "unknown",
                ) from None
            finally:
                # The setup deadline must not interrupt settlement after an early failure.
                if deadline is not None and not timeout_scope.expired():
                    timeout_scope.reschedule(None)
                # Preserve ownership learned before failure, but don't retain a lock on an unknown outcome.
                with anyio.CancelScope(shield=True):
                    try:
                        if native is not None:
                            native.check_access = None
                            if synced:
                                await self._save(native, permit)
                    finally:
                        if not known:
                            self.epoch = None
                        await admission.settle(self.runtime, permit)

    async def resize_viewport(self, size: ViewportSize) -> BrowserResizeResult:
        async def resize(native: CdpBrowserBackend, permit: admission.Permit, _: float | None) -> BrowserResizeResult:
            provider, state = self.display_provider, self.display_state
            dispatched = False

            def writing() -> None:
                nonlocal dispatched
                dispatched = True

            async def set_display(request: DisplaySize) -> BrowserSize:
                assert provider is not None and state is not None
                writing()
                measured, resize_available = await provider.display_geometry(state, request)
                if not resize_available or measured is None:
                    raise BrowserError("The display resize outcome is unknown.", dispatch="unknown")
                return measured

            try:
                page = native.page
                display, available = (
                    (await provider.display_geometry(state))
                    if provider is not None and state is not None
                    else (None, False)
                )
                if display is None:
                    return BrowserResizeResult(
                        status="unsupported", requested=size, actual=await native.browser.viewport(page)
                    )
                async with page.lock:
                    result = await geometry.resize_viewport(
                        native.browser,
                        page,
                        size,
                        display,
                        set_display if available else None,
                        authorize_write=writing,
                    )
            except (BrowserError, BrowserProviderError, TimeoutError, OSError) as error:
                if not dispatched:
                    raise BrowserError("The browser geometry is unavailable. No resize was dispatched.") from error
                raise
            async with transaction(self.runtime.storage) as session:
                await lifecycle.lock_owners(session, (self.lease.thread_id,))
                await lock_owner(session, self.runtime, self.lease, cleanup=True)
                row = await lifecycle.find(session, self.lease.workspace_id, self.binding.browser_id, lock=True)
                if (
                    row.generation != permit.generation
                    or row.episode != permit.episode
                    or row.control != "automation"
                    or row.status != "ready"
                    or row.geometry_revision != permit.geometry_revision
                ):
                    raise BrowserError(
                        "Browser geometry changed during the call. Observe again before acting.",
                        dispatch="dispatched" if dispatched else "not_dispatched",
                    )
                geometry.record(row, result.display, available, changed=result.reobserve)
            return result

        return await self._call("resize", resize, browser_wide=True)

    async def observe(self, query: BrowserQuery | None = None) -> BrowserObservation:
        return await self._call("observe", lambda native, _permit, _remaining: native.observe(query))

    async def interact(self, action: Action, *, revision: str = "") -> str:
        return await self._call("act", lambda native, _permit, _remaining: native.interact(action, revision=revision))

    async def _timed_call(
        self, tool: str, call: Callable[[CdpBrowserBackend, float], Awaitable[str]], deadline: float
    ) -> str:
        def invoke(native: CdpBrowserBackend, _: admission.Permit, remaining: float | None) -> Awaitable[str]:
            assert remaining is not None
            return call(native, remaining)

        try:
            return await self._call(tool, invoke, deadline=deadline)
        except _SetupTimedOut:
            return '{"verification":"timed_out","dispatch":"not_dispatched"}'

    async def wait(self, condition: Condition, *, revision: str = "", timeout: float = 10) -> str:
        deadline = asyncio.get_running_loop().time() + timeout
        return await self._timed_call(
            "wait", lambda native, remaining: native.wait(condition, revision=revision, timeout=remaining), deadline
        )

    async def navigate(
        self, url: str = "", *, action: Literal["goto", "back", "forward", "reload"] = "goto", timeout: float = 25
    ) -> str:
        deadline = asyncio.get_running_loop().time() + timeout
        return await self._timed_call(
            "navigate", lambda native, remaining: native.navigate(url, action=action, timeout=remaining), deadline
        )

    async def read(
        self,
        kind: BrowserReadKind,
        *,
        target: str = "",
        revision: str = "",
        frame_index: int = 0,
        offset: int = 0,
        limit: int = 100,
    ) -> str:
        return await self._call(
            "read",
            lambda native, _permit, _remaining: native.read(
                kind, target=target, revision=revision, frame_index=frame_index, offset=offset, limit=limit
            ),
        )

    async def js(self, expression: str) -> JsonValue:
        return await self._call("js", lambda native, _permit, _remaining: native.js(expression))

    async def cdp(self, method: str, params: dict[str, JsonValue] | None = None) -> dict[str, JsonValue]:
        return await self._call("cdp", lambda native, _permit, _remaining: native.cdp(method, params))

    async def screenshot(self, *, full_page: bool = False, clip: Clip | None = None) -> BrowserScreenshot:
        return await self._call(
            "screenshot", lambda native, _permit, _remaining: native.screenshot(full_page=full_page, clip=clip)
        )

    async def tabs(self, action: BrowserTabAction, *, target: str = "", url: str = "") -> tuple[BrowserTab, ...]:
        return await self._call(
            "tabs", lambda native, _permit, _remaining: native.tabs(action, target=target, url=url), inventory=True
        )

    async def dialog(self, action: Literal["inspect", "accept", "dismiss"], *, text: str = "") -> str:
        return await self._call("dialog", lambda native, _permit, _remaining: native.dialog(action, text=text))

    async def upload(self, target: str, paths: tuple[str, ...], *, revision: str) -> str:
        async def upload(native: CdpBrowserBackend, _permit: admission.Permit, _remaining: float | None) -> str:
            if self.files is None:
                raise BrowserError("This Browser provider does not expose authorized file transfer.")
            return await self.files.upload(native, target, paths, revision=revision)

        return await self._call("files", upload)

    async def downloads(self) -> str:
        async def downloads(native: CdpBrowserBackend, _permit: admission.Permit, _remaining: float | None) -> str:
            if self.files is None:
                raise BrowserError("This Browser provider does not expose authorized file transfer.")
            return await self.files.downloads(native)

        return await self._call("files", downloads)

    async def wait_for_handback(self) -> None:
        raise BrowserError(admission.GUIDANCE)


@asynccontextmanager
async def open_backend(
    runtime: Runtime, lease: Lease, binding: BrowserBinding, check: CallCheck, enabled: frozenset[str]
) -> AsyncIterator[Backend]:
    async with AsyncExitStack() as stack:
        backend = Backend(runtime, lease, binding, check, stack, enabled)
        if enabled and binding.preparation == "run_start":
            permit = None
            try:
                permit = await admission.admit(runtime, lease, binding, register_blocked=False)
                await check.tool_call(
                    call_id=new_object_id("bprep"),
                    source="browser.prepare",
                    tool_name="browser.prepare",
                    provider_id=permit.provider_id,
                )
                permit = await admission.prepare(runtime, lease, permit)
                await lifecycle.ready_target(
                    runtime,
                    lease.workspace_id,
                    binding.browser_id,
                    configuration=permit.configuration,
                    activation=permit.activation,
                )
            except (BrowserHumanControl, BrowserError, ServiceError):
                # Readiness is independent of the model loop. The next actual browser call reports it.
                pass
            finally:
                if permit is not None:
                    with anyio.CancelScope(shield=True):
                        await admission.settle(runtime, permit)
        try:
            yield backend
        finally:
            # Disconnect only. Neither scope.close() nor supplier.delete() belongs to Run exit.
            if backend.native is not None:
                backend.native.retire()
