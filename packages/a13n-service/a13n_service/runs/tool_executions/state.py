"""Shared explicit CodeAct values; snapshots initialize once and never overwrite late writes."""

from copy import deepcopy

from a13n_harness.codeact.config import CodeActConfig
from a13n_harness.codeact.state import CodeActStateOwner, CodeActStoredValues, StateKey, validate_stored_values
from pydantic import JsonValue
from sqlalchemy import String, case, literal_column, select, update
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.ext.asyncio import AsyncSession

from a13n_service.infra.db import Storage, lock, short_session, transaction
from a13n_service.runs.tables import ThreadCodeActRow

# PostgreSQL stamps each new row version, including writes by older Service workers.
_ROW_VERSION = literal_column("xmin::text", String())


class SharedCodeActState(CodeActStateOwner):
    def __init__(self, storage: Storage, thread_id: str) -> None:
        super().__init__()
        self.storage = storage
        self.thread_id = thread_id
        self._initialized = False
        self._cached: tuple[str, dict[str, JsonValue]] | None = None

    async def initialize(self, thread_id: str, state: CodeActStoredValues) -> None:
        if thread_id != self.thread_id:
            raise ValueError("CodeAct state owner belongs to another Thread")
        self._initialized = True
        if not state.values:
            return
        async with transaction(self.storage) as session:
            await session.execute(
                insert(ThreadCodeActRow)
                .values(thread_id=thread_id, values=state.values)
                .on_conflict_do_nothing(index_elements=[ThreadCodeActRow.thread_id])
            )

    async def _values(self) -> dict[str, JsonValue]:
        # Capture the pair before awaiting: a concurrent store may replace the cache during this read.
        cached = self._cached
        values = ThreadCodeActRow.values
        payload = values if cached is None else case((_ROW_VERSION != cached[0], values))
        async with short_session(self.storage) as session:
            row = (
                await session.execute(select(_ROW_VERSION, payload).where(ThreadCodeActRow.thread_id == self.thread_id))
            ).one_or_none()
        if row is None:
            self._cached = None
            return {}
        version, fetched = row
        if cached is not None and version == cached[0]:
            return cached[1]
        self._cached = (version, fetched)
        return fetched

    async def snapshot(self) -> CodeActStoredValues:
        return CodeActStoredValues(values=await self._values())

    async def keys(self) -> list[str]:
        return sorted(await self._values())

    async def load(self, key: StateKey) -> JsonValue:
        return deepcopy((await self._values())[key])

    async def _write(self, session: AsyncSession, values: dict[str, JsonValue]) -> str:
        result = await session.execute(
            update(ThreadCodeActRow)
            .where(ThreadCodeActRow.thread_id == self.thread_id)
            .values(values=values)
            .returning(_ROW_VERSION)
        )
        return result.scalar_one()

    async def store(self, key: StateKey, value: JsonValue, config: CodeActConfig) -> None:
        async with transaction(self.storage) as session:
            row = await lock(session, ThreadCodeActRow, self.thread_id)
            if row is None:
                if not self._initialized:
                    raise RuntimeError("CodeAct state has not been initialized")
                validate_stored_values(CodeActStoredValues(values={key: value}), config)
                await session.execute(
                    insert(ThreadCodeActRow)
                    .values(thread_id=self.thread_id, values={})
                    .on_conflict_do_nothing(index_elements=[ThreadCodeActRow.thread_id])
                )
                row = await lock(session, ThreadCodeActRow, self.thread_id)
                assert row is not None
            candidate = CodeActStoredValues(values={**row.values, key: value})
            validate_stored_values(candidate, config)
            version = await self._write(session, candidate.values)
        self._cached = (version, candidate.values)

    async def forget(self, key: StateKey) -> bool:
        async with transaction(self.storage) as session:
            row = await lock(session, ThreadCodeActRow, self.thread_id)
            if row is None or key not in row.values:
                return False
            remaining = {name: value for name, value in row.values.items() if name != key}
            version = await self._write(session, remaining)
        self._cached = (version, remaining)
        return True
