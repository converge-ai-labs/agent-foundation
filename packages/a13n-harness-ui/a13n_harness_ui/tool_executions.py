"""App-lifetime tool ownership and coalesced completion input delivery."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import AsyncGenerator, Awaitable, Callable, Iterable
from contextlib import asynccontextmanager
from contextvars import Context, copy_context
from dataclasses import replace
from datetime import UTC, datetime
from functools import partial
from typing import TYPE_CHECKING, Literal

from a13n_harness import (
    AgentIdentityRef,
    AgentInstanceContext,
    CodeActStateOwner,
    HarnessState,
    ToolExecutionRecord,
    ToolExecutionRuntime,
    format_external_completion_notice,
)
from a13n_harness.content import ContentItem, request_input_content
from a13n_harness.environment.errors import (
    SESSION_GENERATION_CHANGED,
    SESSION_GENERATION_LOST_MESSAGE,
    EnvironmentProviderError,
    EnvironmentProviderErrorCategory,
)
from a13n_harness.environment.models import EnvironmentError
from a13n_harness.environment.providers import EnvironmentRuntime
from a13n_harness.execution_identity import format_execution_header
from a13n_harness.tool_execution import ExternalExecutionState, StoredToolExecution, ToolExecutionLost
from a13n_harness.toolsets.interaction import AskUserQuestionRequest
from a13n_harness.toolsets.process_manager import recover_shell
from a13n_logging import get_logger
from anyio import CancelScope, Event, Lock, move_on_after
from anyio.abc import TaskGroup
from anyio.lowlevel import checkpoint
from pydantic_ai import ModelRequest

from a13n_harness_ui.background_input import SUBAGENT_COMPLETION_SOURCE, background_input, completion_input_ids
from a13n_harness_ui.composition import ResolvedRunComposition
from a13n_harness_ui.errors import ConfigurationError, EnvironmentLifecycleError, StoreIntegrityError
from a13n_harness_ui.question_receipts import bound_question_receipts
from a13n_harness_ui.storage.tool_executions import ToolExecutionRepository

if TYPE_CHECKING:
    from a13n_harness_ui.environment_runtime import EnvironmentRunService
from a13n_harness_ui.surfaces import (
    ExternalClientToolView,
    ExternalQuestionView,
    ExternalToolExecutionView,
    ToolExecutionView,
)


def execution_view(record: ToolExecutionRecord, external: ExternalExecutionState | None = None) -> ToolExecutionView:
    details: ExternalToolExecutionView | None = None
    if external is not None:
        if external.kind == "ask_user_question":
            details = ExternalQuestionView(
                kind=external.kind,
                awaiting_response=external.awaiting_response,
                arguments=AskUserQuestionRequest.model_validate(external.arguments),
            )
        else:
            details = ExternalClientToolView(
                kind=external.kind,
                awaiting_response=external.awaiting_response,
                arguments=external.arguments,
            )
    return ToolExecutionView(
        **record.model_dump(exclude={"error", "sequential"}),
        available_actions=() if record.terminal else ("cancel",),
        external=details,
    )


class ToolExecutions:
    """Hold Harness owners; schedule UI hints on the existing root task group."""

    def __init__(
        self,
        store: ToolExecutionRepository | None = None,
        *,
        environments: EnvironmentRunService | None = None,
        recover_mcp: Callable[[ResolvedRunComposition, StoredToolExecution], Awaitable[object]] | None = None,
    ) -> None:
        self.store = store
        self._environments = environments
        self._recover_mcp = recover_mcp
        self._recovery_lock = Lock()
        self.runtime = ToolExecutionRuntime(store=store, max_active=256, on_completed=self._completed)
        self._states: dict[str, CodeActStateOwner] = {}
        self._persisted_state_revisions: dict[str, int] = {}
        self._pending: OrderedDict[str, set[str]] = OrderedDict()
        self._subagent_inputs: dict[str, list[tuple[str, tuple[str, ...]]]] = {}
        self.deliver_subagent: Callable[[str, str, tuple[str, ...]], Awaitable[bool]] | None = None
        self._scheduled: set[str] = set()
        self._changed: set[str] = set()
        self._offered: dict[str, set[str]] = {}
        self._retry: set[str] = set()
        self._deliveries: dict[str, CancelScope] = {}
        self._delivering: set[str] = set()
        self._suppressed: set[str] = set()
        self._group: TaskGroup | None = None
        self._startup_context: Context | None = None
        self.deliver: Callable[[str, str, tuple[str, ...]], Awaitable[bool | Literal["unknown"]]] | None = None
        if store is not None:
            store.external_admitted = self.external_admitted
        self.changed: Callable[[str], Awaitable[None]] | None = None
        self.prompt_only: Callable[[str], Awaitable[bool]] | None = None
        self.prompt_ready: Callable[[str, str], None] | None = None
        self.settled: Callable[[str], None] | None = None
        self._accepting = True
        self._wake = Event()

    def _signal_maintain(self) -> None:
        self._wake.set()
        self._wake = Event()

    def has_pending_work(self, thread_id: str) -> bool:
        """Include hints in flight, whose IDs have already left the pending queue."""
        return (
            thread_id in self._pending
            or thread_id in self._subagent_inputs
            or thread_id in self._scheduled
            or any(record.thread_id == thread_id for record in self.runtime.active)
        )

    @asynccontextmanager
    async def suppress_delivery(self, thread_ids: Iterable[str]) -> AsyncGenerator[set[str]]:
        """Pause background completion delivery for Threads draining toward deletion."""
        owner = self
        added: set[str] = set()

        class _SuppressedSet(set[str]):
            def add(self, element: str) -> None:
                if element not in owner._suppressed:
                    owner._suppressed.add(element)
                    added.add(element)
                super().add(element)

            def update(self, *others: Iterable[str]) -> None:
                for other in others:
                    for element in other:
                        self.add(element)

        tracked: set[str] = _SuppressedSet()
        tracked.update(thread_ids)
        self.cancel_deliveries(tracked)
        failed = False
        try:
            yield tracked
        except BaseException:
            failed = True
            raise
        finally:
            for tid in added:
                self._suppressed.discard(tid)
                if failed:
                    self.retry(tid, refresh=self.store is not None)

    def cancel_deliveries(self, thread_ids: Iterable[str]) -> None:
        for thread_id in thread_ids:
            if (scope := self._deliveries.get(thread_id)) is not None:
                scope.cancel()

    def has_active_work(self, thread_ids: frozenset[str]) -> bool:
        """Drain all dispatch tasks, including refresh probes, during stop and delete."""
        return any(record.thread_id in thread_ids for record in self.runtime.active) or any(
            thread_id in self._deliveries or thread_id in self._scheduled for thread_id in thread_ids
        )

    def busy_thread_ids(self, *, exclude_queued_for: frozenset[str] = frozenset()) -> frozenset[str]:
        """Report queued or in-flight work; a refresh probe alone leaves the Thread idle."""
        queued = (frozenset(self._pending) | frozenset(self._subagent_inputs)) - exclude_queued_for
        return queued | frozenset(self._delivering) | frozenset(record.thread_id for record in self.runtime.active)

    def _notify_settled(self, thread_id: str) -> None:
        if self.settled is not None:
            self.settled(thread_id)

    def state(self, thread_id: str) -> CodeActStateOwner:
        return self._states.setdefault(thread_id, CodeActStateOwner())

    async def mark_state_persisted(self, thread_id: str, state: HarnessState) -> None:
        """Refresh the eviction hint after the caller commits the native checkpoint."""
        owner = self._states.get(thread_id)
        if owner is None:
            return
        revision = None
        try:
            revision = await owner.checkpoint_revision(state.agent_context_state)
        except Exception as exc:
            get_logger(__name__).warning(
                "Could not compare tool state with committed checkpoint: thread_id=%s exception_type=%s",
                thread_id,
                type(exc).__name__,
            )
        finally:
            if self._states.get(thread_id) is owner:
                if revision is None:
                    self._persisted_state_revisions.pop(thread_id, None)
                else:
                    self._persisted_state_revisions[thread_id] = revision

    def clear_state(self, thread_id: str) -> None:
        # Admitted calls retain their original owner; late writes cannot restore
        # values into the fresh namespace selected by explicit context clearing.
        self._states.pop(thread_id, None)
        self._persisted_state_revisions.pop(thread_id, None)

    def start(self, group: TaskGroup) -> None:
        self._startup_context = copy_context()
        self._group = group

    async def restore(self) -> None:
        await self._restore_pending()

    async def _restore_pending(self) -> None:
        if self.store is None:
            return
        after = ""
        local_pending = set(self._pending)
        while batch := await self.store.pending_threads(after=after):
            for thread_id in batch:
                local_pending.discard(thread_id)
                self.retry(thread_id, refresh=True)
            after = batch[-1]
        # Refresh local offers that another App consumed or expired.
        for thread_id in local_pending:
            self.retry(thread_id, refresh=True)

    async def recover(self) -> None:
        """Claim unfinished calls without admitting a model Run or replaying tools."""
        if self.store is None or self._environments is None:
            return
        async with self._recovery_lock:
            after = ""
            while self._accepting and self.runtime.accepting and (batch := await self.store.active(after=after)):
                for record in batch:
                    after = record.execution_id
                    if not self._accepting:
                        return
                    if any(item.execution_id == after for item in self.runtime.active):
                        if record.cancel_requested:
                            self.runtime.request_cancellation(record.thread_id, after)
                        continue
                    if not await self.store.owners.acquire(after):
                        continue
                    retained = False
                    try:
                        # A previous owner may have completed between enumeration and claim.
                        execution = await self.store.get(record.thread_id, after)
                        if execution is None or execution.record.terminal:
                            continue
                        reference = await self.store.composition(record.thread_id, after)
                        if execution.mcp_task is not None and reference is not None and self._recover_mcp is not None:
                            composition = await self.store.objects.read_model(reference, ResolvedRunComposition)
                            self.runtime.resume_mcp_task(
                                execution,
                                partial(self._recover_mcp, composition, execution),
                                release_ownership=partial(self.store.owners.release, after),
                            )
                            retained = True
                            continue
                        if execution.shell is None or reference is None:
                            terminal = execution.record.model_copy(
                                update={
                                    "status": "lost",
                                    "foreground_released": True,
                                    "completed_at": datetime.now(UTC),
                                    "error": "The owning App exited; this tool cannot be resumed or replayed.",
                                }
                            )
                            await self.store.save(replace(execution, record=terminal))
                            self._completed(terminal)
                            continue
                        try:
                            composition = await self.store.objects.read_model(reference, ResolvedRunComposition)
                            environment = await self._environments.prepare_recovery(
                                composition,
                                execution.shell.mount_name,
                                original_session_id=execution.shell.process.session_id,
                            )
                        except (ConfigurationError, EnvironmentLifecycleError, StoreIntegrityError) as exc:
                            if isinstance(exc, EnvironmentLifecycleError) and exc.code in {
                                "device_unavailable",
                                "device_connections_closed",
                            }:
                                continue
                            terminal = execution.record.model_copy(
                                update={
                                    "status": "failed",
                                    "foreground_released": True,
                                    "completed_at": datetime.now(UTC),
                                    "error": f"Shell recovery failed: {exc.code}",
                                }
                            )
                            await self.store.save(replace(execution, record=terminal))
                            self._completed(terminal)
                            continue
                        if not self._accepting:
                            return
                        self.runtime.resume_shell(
                            execution,
                            partial(self._supervise, execution, environment),
                            release_ownership=partial(self.store.owners.release, after),
                        )
                        retained = True
                    except Exception:
                        get_logger(__name__).warning("Tool recovery deferred: %s", after, exc_info=True)
                    finally:
                        if not retained:
                            await self.store.owners.release(after)

    async def maintain(self) -> None:
        while self._accepting:
            wake = self._wake
            try:
                await self.recover()
                await self._restore_pending()
            except Exception:
                get_logger(__name__).warning("Tool recovery scan failed", exc_info=True)
            if not self._accepting:
                return
            delay = 1.0 if (self._pending or self._scheduled or self.runtime.active) else 10.0
            with move_on_after(delay):
                await wake.wait()

    async def _supervise(self, execution: StoredToolExecution, environment: EnvironmentRuntime) -> object:
        record = execution.record
        assert execution.shell is not None
        instance = AgentInstanceContext(
            identity=AgentIdentityRef(issuer="a13n-harness-ui", subject=record.thread_id),
            agent_instance_id=f"agent-{record.execution_id}",
        )
        try:
            async with environment.bind(
                thread_id=record.thread_id, run_id=record.run_id, instance=instance, host_refs={}
            ) as bound:
                await environment._activate()
                return await recover_shell(
                    bound, execution.shell, runtime=self.runtime, execution_id=record.execution_id
                )
        except EnvironmentError as exc:
            if exc.code == SESSION_GENERATION_CHANGED:
                raise ToolExecutionLost(SESSION_GENERATION_LOST_MESSAGE) from exc
            if exc.code in {"environment_unavailable", "environment_timeout", "environment_busy"}:
                self.runtime.suspend_shell(record.execution_id)
            raise
        except EnvironmentProviderError as exc:
            if exc.category in {EnvironmentProviderErrorCategory.UNAVAILABLE, EnvironmentProviderErrorCategory.TIMEOUT}:
                self.runtime.suspend_shell(record.execution_id)
            raise

    def forget(self, thread_id: str) -> None:
        """Release local delivery bookkeeping when a Thread is deleted."""
        self._suppressed.discard(thread_id)
        self._pending.pop(thread_id, None)
        self._subagent_inputs.pop(thread_id, None)
        self._offered.pop(thread_id, None)
        if (scope := self._deliveries.get(thread_id)) is not None:
            scope.cancel()
        self._notify_settled(thread_id)

    def stop(self) -> None:
        self._accepting = False
        self._pending.clear()
        self._subagent_inputs.clear()
        for scope in self._deliveries.values():
            scope.cancel()
        self._signal_maintain()

    def external_admitted(self, thread_id: str) -> None:
        self._changed.add(thread_id)
        self._signal_maintain()
        self.retry(thread_id, refresh=True)

    def _completed(self, record: ToolExecutionRecord) -> None:
        if not self._accepting or not record.foreground_released or record.thread_id in self._suppressed:
            self._notify_settled(record.thread_id)
            return
        thread_id = record.thread_id
        self._changed.add(thread_id)
        pending = self._pending.setdefault(thread_id, set())
        if self.store is not None or len(pending) < 256:
            pending.add(record.execution_id)
        # Memory-only owners retain the original bounded hint queue.
        while self.store is None and len(self._pending) > 256:
            evicted, _ = self._pending.popitem(last=False)
            self._notify_settled(evicted)
        self.retry(thread_id, refresh=True)
        self._notify_settled(thread_id)

    def run_settled(self, thread_id: str) -> None:
        self._offered.pop(thread_id, None)
        if not self.has_pending_work(thread_id):
            owner = self._states.get(thread_id)
            if owner is not None and (
                (owner.revision == 0 and owner.is_empty)
                or owner.revision == self._persisted_state_revisions.get(thread_id)
            ):
                self._states.pop(thread_id, None)
                self._persisted_state_revisions.pop(thread_id, None)
        self.retry(thread_id, refresh=self.store is not None)

    def offer_subagent_input(self, thread_id: str, text: str, execution_ids: tuple[str, ...]) -> None:
        """Use the existing dispatch/retry lane for process-local child inputs."""
        if not self._accepting:
            return
        self._subagent_inputs.setdefault(thread_id, []).append((text, execution_ids))
        self.retry(thread_id)

    def retry(self, thread_id: str, *, refresh: bool = False) -> None:
        if (
            not self._accepting
            or thread_id in self._suppressed
            or self._group is None
            or (thread_id not in self._pending and thread_id not in self._subagent_inputs and not refresh)
        ):
            return
        if thread_id in self._scheduled:
            self._retry.add(thread_id)
            return
        self._scheduled.add(thread_id)
        assert self._startup_context is not None
        self._startup_context.copy().run(self._group.start_soon, self._deliver, thread_id)

    async def _completion_notices(
        self, thread_id: str, records: Iterable[ToolExecutionRecord | None]
    ) -> tuple[str, tuple[str, ...], tuple[StoredToolExecution, ...]]:
        notices: dict[str, str] = {}
        external: list[StoredToolExecution] = []
        for record in records:
            if record is None or record.delivery_acknowledged:
                continue
            if record.external_kind is not None:
                execution = await self.runtime.result(thread_id, record.execution_id)
                if execution is not None and execution.external is not None:
                    notices[record.execution_id] = format_external_completion_notice(execution)
                    external.append(execution)
            else:
                notices[record.execution_id] = format_execution_header(
                    "Tool notification",
                    record.tool_name,
                    record.execution_id,
                    "finished" if record.status == "succeeded" else record.status,
                )
        text = "Tool executions completed. Inspect or retrieve their retained results:\n" + "\n".join(notices.values())
        return text, tuple(notices), tuple(external)

    @asynccontextmanager
    async def prompt_inputs(
        self, thread_id: str
    ) -> AsyncGenerator[tuple[tuple[ContentItem, ...], Callable[[HarnessState], None]]]:
        """Attach pending results to an admitted ACP prompt, holding ownership through checkpoint selection."""
        store = self.store
        owned = False
        items: list[ContentItem] = []
        child = tuple(self._subagent_inputs.get(thread_id, ()))

        def acknowledge_child(state: HarnessState) -> None:
            if not child:
                return
            incorporated = {
                (item.value, completion_input_ids((item,), source_id=SUBAGENT_COMPLETION_SOURCE))
                for message in state.message_history
                if isinstance(message, ModelRequest)
                for item in request_input_content(message)
                if item.metadata.source_id == SUBAGENT_COMPLETION_SOURCE and isinstance(item.value, str)
            }
            pending = self._subagent_inputs.get(thread_id)
            if pending is not None:
                for notice in child:
                    if notice in incorporated:
                        pending.remove(notice)
                if not pending:
                    self._subagent_inputs.pop(thread_id, None)

        try:
            if store is not None and await store.pending(thread_id, limit=1):
                with CancelScope(shield=True):
                    owned = await store.completion_owners.acquire(thread_id, allow_owned=False)
                if owned:
                    text, ids, external = await self._completion_notices(thread_id, await store.pending(thread_id))
                    if ids:
                        receipts = bound_question_receipts(external)
                        items.extend(
                            background_input(
                                text, ids, source="tool_execution", private=True, question_receipts=receipts
                            )
                        )
            for text, ids in child:
                items.extend(background_input(text, ids, source="async_subagent", private=True))
            yield tuple(items), acknowledge_child
        finally:
            if owned and store is not None:
                await store.completion_owners.release(thread_id)

    async def _deliver(self, thread_id: str) -> None:
        scope = CancelScope()
        self._deliveries[thread_id] = scope
        execution_ids: set[str] = set()
        in_flight_ids: tuple[str, ...] = ()
        prompt_only = self.prompt_only is not None
        try:
            with scope:
                await checkpoint()  # Coalesce completions from the same dispatch batch.
                if thread_id in self._suppressed:
                    return
                if thread_id in self._changed:
                    self._changed.discard(thread_id)
                    if self.changed is not None:
                        await self.changed(thread_id)
                if thread_id in self._suppressed:
                    return
                prompt_only = self.prompt_only is not None and await self.prompt_only(thread_id)
                if prompt_only:
                    self._pending.pop(thread_id, None)
                    if self.prompt_ready is not None and self.store is not None:
                        for record in await self.store.pending(thread_id):
                            self.prompt_ready(thread_id, record.execution_id)
                        for _, ids in self._subagent_inputs.get(thread_id, ()):
                            for execution_id in ids:
                                self.prompt_ready(thread_id, execution_id)
                    return
                notices = self._subagent_inputs.pop(thread_id, [])
                if notices and self.deliver_subagent is not None:
                    self._delivering.add(thread_id)
                    text = "\n\n".join(item[0] for item in notices)
                    references = tuple(dict.fromkeys(key for item in notices for key in item[1]))
                    try:
                        accepted = await self.deliver_subagent(thread_id, text, references)
                    except BaseException as exc:
                        if isinstance(exc, Exception) or thread_id in self._suppressed:
                            self._subagent_inputs.setdefault(thread_id, [])[:0] = notices
                        raise
                    if not accepted:
                        self._subagent_inputs.setdefault(thread_id, [])[:0] = notices
                if self.store is not None:
                    # Probe idle Threads before touching the OS lock. Re-read
                    # under ownership because another App may deliver or delete.
                    if thread_id not in self._pending and not self._offered.get(thread_id):
                        if not await self.store.pending(thread_id, limit=1):
                            return
                        self._delivering.add(thread_id)
                    # Keep the offer owner through Run settlement, not merely
                    # enqueue. Process death releases the OS lock for takeover.
                    if not await self.store.completion_owners.acquire(thread_id):
                        return
                    records = await self.store.pending(thread_id, exclude=tuple(self._offered.get(thread_id, ())))
                    pending = {record.execution_id for record in records}
                    if pending:
                        self._pending[thread_id] = pending
                    else:
                        self._pending.pop(thread_id, None)
                if thread_id in self._suppressed or thread_id not in self._pending or self.deliver is None:
                    return
                # Pop before awaiting: racing completions receive their own hint.
                self._delivering.add(thread_id)
                execution_ids = self._pending.pop(thread_id)
                records = [await self.runtime.info(thread_id, key) for key in sorted(execution_ids)]
                prompt, ids, _ = await self._completion_notices(thread_id, records)
                if not ids:
                    return
                self._offered.setdefault(thread_id, set()).update(ids)
                in_flight_ids = ids
                delivery = await self.deliver(thread_id, prompt, ids)
                in_flight_ids = ()
                if delivery == "unknown":
                    if self.store is not None:
                        with CancelScope(shield=True):
                            await self.store.mark_uncertain(thread_id, ids)
                elif not delivery:
                    self._offered.get(thread_id, set()).difference_update(ids)
                    self._pending.setdefault(thread_id, set()).update(ids)
                elif self.store is not None:
                    self.retry(thread_id, refresh=True)
            if scope.cancelled_caught and in_flight_ids:
                self._offered.get(thread_id, set()).difference_update(in_flight_ids)
                if thread_id in self._suppressed:
                    self._pending.setdefault(thread_id, set()).update(in_flight_ids)
        except Exception:
            self._offered.get(thread_id, set()).difference_update(execution_ids)
            if execution_ids:
                self._pending.setdefault(thread_id, set()).update(execution_ids)
            get_logger(__name__).warning("Could not deliver tool completion hint: %s", thread_id, exc_info=True)
        finally:
            if self.store is not None and not prompt_only and not self._offered.get(thread_id):
                with CancelScope(shield=True):
                    await self.store.completion_owners.release(thread_id)
            self._delivering.discard(thread_id)
            self._deliveries.pop(thread_id, None)
            self._scheduled.discard(thread_id)
            if thread_id in self._retry:
                self._retry.discard(thread_id)
                self.retry(thread_id, refresh=self.store is not None)
            self._notify_settled(thread_id)

    async def close(self, *, timeout_seconds: float) -> None:
        self.stop()
        pending = await self.runtime.close(timeout_seconds=timeout_seconds, preserve_recoverable=True)
        if pending:
            get_logger(__name__).warning("Joining retained tool cleanup after grace: %s", ", ".join(pending))
        # Storage, MCP clients and Environment collaborators outlive retained scopes.
        await self.runtime.join()
        if self.store is not None:
            await self.store.completion_owners.close()
