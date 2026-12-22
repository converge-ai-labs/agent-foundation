"""A run's memories: the memories its frozen mounts still name, in the root agent's file and record memory
capabilities.

The plan session reads each mounted memory, skipping memories deleted since the run froze its mounts and record
memories whose provider is disabled. A file memory gets one PostgreSQL store; a record memory gets one store of its
provider, opened for the attempt over the host transport and skipped when it does not open. Each store call first
rechecks the run principal under the run's frozen authority: a refusal is the store error `forbidden`, and a
memory deleted meanwhile is `memory_deleted`. A record store also rechecks that its provider is still enabled
(`unavailable`), in its own short session before the backend call. The file capability shares the attempt's
cursors, which each checkpoint commits.
"""

from collections.abc import AsyncGenerator, Awaitable, Callable, Collection, Sequence
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from datetime import UTC, datetime

from a13n_harness.capabilities import (
    FileMemoryCapability,
    FileMemoryLimits,
    FileMount,
    FileToolKey,
    MemoryCursors,
    RecordMemoryCapability,
    RecordMemoryLimits,
    RecordMount,
    RecordToolKey,
)
from a13n_harness.configuration import RunConfiguration
from a13n_harness.providers.memory import (
    MemoryRecord,
    MemoryStoreError,
    Origin,
    RecordFilter,
    RecordMetadata,
    RecordPage,
    RecordStore,
    SupermemoryStore,
    supermemory_options,
)
from a13n_harness.tools import current_invocation_scope
from a13n_logging import exception_details, get_logger
from pydantic import JsonValue
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from a13n_service.app_plugins import AppActivation
from a13n_service.infra.db import Storage, short_session
from a13n_service.infra.errors import ServiceError
from a13n_service.providers.registry import Registry
from a13n_service.resources.memories import provenance
from a13n_service.resources.memories.records import RecordMemory, backend, open_record_store, record_memory
from a13n_service.resources.memories.schemas import MemoryRecordSource
from a13n_service.resources.memories.service import inherited_record_guide
from a13n_service.resources.memories.store import PostgresFileStore, file_format
from a13n_service.resources.memories.tables import MemoryRow
from a13n_service.resources.providers.tables import MemoryProviderRow
from a13n_service.runs.attempts import Lease
from a13n_service.runs.memories.schemas import FrozenMemoryMount
from a13n_service.runs.memories.view import SpaceFileView
from a13n_service.runs.runtime import Runtime
from a13n_service.runs.tables import RunRow, ThreadRow
from a13n_service.runs.tool_executions.authority import prove
from a13n_service.settings import MemorySettings
from a13n_service.tenancy.authorize import ExecutionAuthority, Principal, Verb, WorkspaceScope, authorize

logger = get_logger(__name__)

type Gate = Callable[[Verb], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class PlannedMemory:
    """One frozen mount whose memory exists, with the memory's configuration as the attempt read it."""

    mount: FrozenMemoryMount
    guide: str | None
    always_load: tuple[str, ...]
    # A record memory with its enabled provider; None for a file memory.
    record: RecordMemory | None = None
    organizing: bool = False


async def resolve_memories(
    session: AsyncSession, run: RunRow, *, registry: Registry | None = None, activation: AppActivation | None = None
) -> tuple[PlannedMemory, ...]:
    mounts = [FrozenMemoryMount.model_validate(mount) for mount in run.memory_mounts]
    if not mounts:
        return ()
    purpose = await session.scalar(select(ThreadRow.purpose).where(ThreadRow.id == run.thread_id))
    rows = {
        row.id: row
        for row in await session.scalars(
            select(MemoryRow).where(
                MemoryRow.workspace_id == run.workspace_id,
                MemoryRow.id.in_([mount.memory_id for mount in mounts]),
            )
        )
    }
    planned: list[PlannedMemory] = []
    for mount in mounts:
        if (row := rows.get(mount.memory_id)) is None:
            continue
        record = None
        if row.kind == "record":
            try:
                record = await record_memory(session, row, registry=registry, activation=activation)
            except ServiceError as error:
                if error.code != "disabled" or "app_id" in error.details:
                    raise
                logger.warning("Record memory skipped", extra={"memory_id": row.id, "reason": "provider_disabled"})
                continue
        always_load = tuple(row.always_load)
        if mount.space_id is not None:
            always_load = tuple(path for path in always_load if path.startswith(mount.roots))
            own_index = f"sessions/{run.session_id}/MEMORY.md"
            if own_index.startswith(mount.roots) and own_index not in always_load:
                always_load += (own_index,)
        planned.append(
            PlannedMemory(
                mount,
                row.guide if record is not None else mount.file_guide,
                always_load,
                record,
                organizing=purpose == "memory_organization",
            )
        )
    return tuple(planned)


def _gate(runtime: Runtime, lease: Lease, principal: Principal, authority: ExecutionAuthority) -> Gate:
    """The per-call check of the run principal under the run's frozen authority."""
    scope = WorkspaceScope(lease.organization_id, lease.workspace_id)

    async def gate(verb: Verb) -> None:
        try:
            authorize(principal, scope, verb, authority=authority)
            current = await prove(runtime, lease)
            authorize(current, scope, verb, authority=authority)
        except ServiceError as error:
            if error.code != "forbidden":
                raise
            raise MemoryStoreError("forbidden", "The run is not allowed to use this memory") from None

    return gate


def _guide(memory: PlannedMemory, settings: MemorySettings) -> str:
    if memory.record is not None:
        guide = memory.guide if memory.guide is not None else inherited_record_guide(settings)
    else:
        if memory.guide is None:
            raise ServiceError(
                "internal",
                "File memory snapshot is missing frozen guidance",
                {"memory_id": memory.mount.memory_id, "reason": "missing_memory_guidance"},
            )
        guide = memory.guide + (
            f"\nMemory time zone: {memory.mount.timezone}. "
            "Use current_time from runtime request context, converted to this zone, for the current date and time."
        )
    if memory.mount.space_id is not None:
        guide += "\nThis Memory Space exposes: " + ", ".join(memory.mount.roots)
        guide += (
            ". Resolve shared MEMORY.md, topics/ and journal/ paths beneath global/. "
            "Session-specific notes and events belong under the visible sessions/<session-id>/ root. "
            "Never link shared knowledge to another Session as its only usable evidence; preserve the "
            "necessary supported context within the shared view. Respect each mount's read/write access."
        )
    return guide


def file_memory(
    runtime: Runtime,
    planned: tuple[PlannedMemory, ...],
    *,
    lease: Lease,
    principal: Principal,
    authority: ExecutionAuthority,
    cursors: MemoryCursors,
    tools: Collection[FileToolKey],
) -> FileMemoryCapability | None:
    """The capability over the planned file memories, or None when the run mounts none."""
    storage, settings = runtime.storage, runtime.settings.memory
    files = [memory for memory in planned if memory.record is None]
    if not files:
        return None
    gate = _gate(runtime, lease, principal, authority)
    mounts = [
        FileMount(
            name=memory.mount.name,
            store=(
                SpaceFileView(
                    PostgresFileStore(
                        storage,
                        memory.mount.memory_id,
                        settings,
                        gate=gate,
                        count_changes=not memory.organizing,
                    ),
                    memory.mount.roots,
                    file_format(settings),
                )
                if memory.mount.space_id is not None
                else PostgresFileStore(
                    storage, memory.mount.memory_id, settings, gate=gate, count_changes=not memory.organizing
                )
            ),
            access=memory.mount.access,
            guide=_guide(memory, settings),
            always_load=memory.always_load,
            cursor_key=memory.mount.cursor_key,
        )
        for memory in files
    ]
    limits = FileMemoryLimits(
        format=file_format(settings),
        context_bytes=settings.context_bytes,
        always_load_bytes=settings.always_load_bytes,
        write_retries=settings.write_retries,
    )
    origin = Origin(run_id=lease.run_id, principal_id=principal.id)
    return FileMemoryCapability(mounts, limits=limits, cursors=cursors, origin=origin, tools=tools)


@dataclass(frozen=True, slots=True)
class RunRecordStore:
    """A record memory's store as a run uses it: every call rechecks the run and the memory, then calls the backend
    outside any session."""

    store: RecordStore
    storage: Storage
    memory: RecordMemory
    gate: Gate
    lease: Lease
    principal_id: str

    def _source(self, tool_call_id: str) -> MemoryRecordSource:
        return MemoryRecordSource(
            principal_id=self.principal_id,
            run_id=self.lease.run_id,
            attempt_id=self.lease.attempt_id,
            tool_call_id=tool_call_id,
            confirmed_at=datetime.now(UTC),
        )

    async def _check(self, verb: Verb) -> None:
        await self.gate(verb)
        async with short_session(self.storage) as session:
            enabled = await session.scalar(
                select(MemoryProviderRow.enabled)
                .join(MemoryRow, MemoryRow.provider_id == MemoryProviderRow.id)
                .where(MemoryRow.id == self.memory.id)
            )
        if enabled is None:
            raise MemoryStoreError("memory_deleted", "The memory was deleted")
        if not enabled:
            raise MemoryStoreError("unavailable", "The memory's provider is disabled")

    async def search(self, query: str, *, limit: int, filter: RecordFilter | None = None) -> tuple[MemoryRecord, ...]:
        await self._check("read")
        with backend():
            return await supermemory_options.search_records(self.store, query, limit, filter)

    async def list(self, *, limit: int, cursor: str | None = None) -> RecordPage:
        await self._check("read")
        with backend():
            return await self.store.list(limit=limit, cursor=cursor)

    async def add(self, text: str, *, metadata: RecordMetadata | None = None) -> MemoryRecord:
        await self._check("run")
        tool_call_id = current_invocation_scope().invocation.tool_call_id
        with backend(write=True):
            item = await supermemory_options.add_record(self.store, text, metadata)
        await provenance.remember(self.storage, self.memory.id, item, self._source(tool_call_id), created=True)
        return item

    async def update(self, record_id: str, text: str, *, metadata: RecordMetadata | None = None) -> MemoryRecord:
        await self._check("run")
        tool_call_id = current_invocation_scope().invocation.tool_call_id
        with backend(write=True):
            item = await supermemory_options.update_record(self.store, record_id, text, metadata)
        await provenance.remember(self.storage, self.memory.id, item, self._source(tool_call_id), created=False)
        return item

    async def delete(self, record_id: str) -> None:
        await self._check("run")
        with backend(write=True):
            await self.store.delete(record_id)
        await provenance.forget(self.storage, self.memory.id, record_id)

    async def purge(self) -> None:
        await self._check("write")
        with backend():
            await self.store.purge()


@dataclass(frozen=True, slots=True)
class _RunSupermemoryStore(RunRecordStore):
    store: SupermemoryStore

    async def sm_get_profile(self, *, buckets: Sequence[str] | None = None) -> dict[str, JsonValue]:
        await self._check("read")
        with backend():
            return await self.store.sm_get_profile(buckets=buckets)


@asynccontextmanager
async def record_memory_capability(
    runtime: Runtime,
    planned: tuple[PlannedMemory, ...],
    *,
    lease: Lease,
    principal: Principal,
    authority: ExecutionAuthority,
    tools: Collection[RecordToolKey],
    configuration: RunConfiguration | None = None,
) -> AsyncGenerator[RecordMemoryCapability | None]:
    """The capability over the planned record memories whose stores open, which stay open until the context
    exits; None when there is none."""
    gate = _gate(runtime, lease, principal, authority)
    settings = runtime.settings.memory
    async with AsyncExitStack() as stack:
        mounts: list[RecordMount] = []
        for memory in planned:
            if (record := memory.record) is None:
                continue
            try:
                store = await stack.enter_async_context(
                    open_record_store(runtime, record.provider, record.namespace, configuration=configuration)
                )
            except (ServiceError, ValueError, MemoryStoreError) as error:
                logger.warning(
                    "Record memory skipped",
                    extra={
                        "memory_id": record.id,
                        "reason": "store_unavailable",
                        "error_type": type(error).__name__,
                        "exception_details": exception_details(error),
                    },
                )
                continue
            guarded = (
                _RunSupermemoryStore(store, runtime.storage, record, gate, lease, principal.id)
                if isinstance(store, SupermemoryStore)
                else RunRecordStore(store, runtime.storage, record, gate, lease, principal.id)
            )
            mounts.append(
                RecordMount(
                    name=memory.mount.name,
                    store=guarded,
                    access=memory.mount.access,
                    guide=_guide(memory, settings),
                    recall=memory.mount.recall,
                )
            )
        limits = RecordMemoryLimits(
            record_chars=settings.record_chars,
            recall_limit=settings.recall_limit,
            recall_bytes=settings.recall_bytes,
            recall_seconds=settings.recall_seconds,
        )
        yield RecordMemoryCapability(mounts, limits=limits, tools=tools) if mounts else None
