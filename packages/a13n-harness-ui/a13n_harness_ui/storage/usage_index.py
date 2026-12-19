"""Rebuildable response-date index of winning contributions in the retained usage ledger."""

from __future__ import annotations

import json
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from typing import Annotated

import zstandard
from a13n_harness.usage import ModelUsageRecord, UsageRecord, UsageScope
from anyio.to_thread import run_sync
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter
from sqlalchemy import select, text, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from .database import DatabaseSessions, short_session, write_transaction
from .models import ThreadUsageEntryRecord, ThreadUsageRecord, UsageFactRecord

_RECORD = TypeAdapter(Annotated[UsageRecord, Field(discriminator="kind")])
_BACKFILL_BATCH = 64
_BACKFILL_FACT_TARGET = 4096


class StoredScopeHeader(BaseModel):
    """Compact scope metadata retained in thread_usage.scope_json without the records list."""

    model_config = ConfigDict(extra="forbid")
    scope: UsageScope
    observed_through: datetime
    record_count: int = Field(ge=0)


def configured_model(name: str) -> tuple[str, str]:
    return json.dumps([name], separators=(",", ":")), name


def usage_model(record: ModelUsageRecord, configured: str | None) -> tuple[str, str]:
    """Stable filter key and visible label, including pre-selection observations."""
    if record.model_id:
        name = configured or record.model_id
        return configured_model(name)
    return json.dumps([record.provider_name, record.model_name], separators=(",", ":")), reported_model(record)


def reported_model(record: ModelUsageRecord) -> str:
    provider = record.provider_name or "unknown"
    model = record.model_name or "unknown"
    return model if model.startswith(f"{provider}/") else f"{provider}/{model}"


def fact(record: UsageRecord) -> dict[str, object]:
    model = record if isinstance(record, ModelUsageRecord) else None
    usage = model.request_usage if model else None
    key, label = usage_model(model, None) if model else (None, None)
    return dict(
        record_id=record.record_id,
        day=model.response_timestamp.astimezone(UTC).date() if model else None,
        recipe_id=model.model_id if model else None,
        model_key=key,
        model_label=label,
        input_tokens=usage.input_tokens if usage else 0,
        output_tokens=usage.output_tokens if usage else 0,
        cache_read_tokens=usage.cache_read_tokens if usage else 0,
        cache_write_tokens=usage.cache_write_tokens if usage else 0,
        cost=str(usage.cost) if usage and usage.cost is not None else None,
    )


def index_facts(session: Session, sequence: int, root: str, facts: Sequence[dict[str, object]]) -> None:
    if not facts:
        return
    table = UsageFactRecord.metadata.tables[UsageFactRecord.__tablename__]
    stmt = insert(table)
    # A mutable earlier scope can acquire an ID after a later scope published it.
    stmt = stmt.on_conflict_do_update(
        index_elements=["root_thread_id", "record_id"],
        set_={c.name: stmt.excluded[c.name] for c in table.c if not c.primary_key},
        where=stmt.excluded.sequence <= table.c.sequence,
    )
    session.execute(stmt, [dict(f, root_thread_id=root, sequence=sequence) for f in facts])


def _unpack_facts(blobs: Sequence[bytes]) -> list[dict[str, object]]:
    decompressor = zstandard.ZstdDecompressor()
    return [fact(_RECORD.validate_json(decompressor.decompress(blob))) for blob in blobs]


async def backfill_usage_index(sessions: DatabaseSessions) -> None:
    """Backfill unindexed usage scopes in bounded batches without holding the writer during decode."""
    ledger = ThreadUsageRecord
    pending = ledger.indexed_through.is_(None)
    while True:
        async with short_session(sessions) as session:
            headers = (
                (
                    await session.execute(
                        select(ledger.sequence, ledger.root_thread_id, ledger.scope_json, ledger.observed_at)
                        .where(pending)
                        .order_by(ledger.sequence)
                        .limit(_BACKFILL_BATCH)
                    )
                )
                .tuples()
                .all()
            )
        if not headers:
            return
        prepared: list[tuple[int, str, str | None, datetime, list[dict[str, object]]]] = []
        fact_count = 0
        for sequence, root, scope_json, observed in headers:
            through = StoredScopeHeader.model_validate_json(scope_json).observed_through if scope_json else observed
            scope_match = ledger.scope_json.is_(None) if scope_json is None else ledger.scope_json == scope_json
            async with short_session(sessions) as session:
                # Only one scope's compressed payloads are materialized at a time.
                blobs = (
                    await session.scalars(
                        select(ThreadUsageEntryRecord.payload_zstd)
                        .join(ledger, ledger.sequence == ThreadUsageEntryRecord.usage_sequence)
                        .where(ledger.sequence == sequence, pending, scope_match)
                    )
                ).all()
            facts = await run_sync(_unpack_facts, blobs)
            del blobs
            prepared.append((sequence, root, scope_json, through, facts))
            fact_count += len(facts)
            if fact_count >= _BACKFILL_FACT_TARGET:
                break

        def persist(session: Session, batch=prepared) -> None:
            for sequence, root, scope_json, through, facts in batch:
                scope_match = ledger.scope_json.is_(None) if scope_json is None else ledger.scope_json == scope_json
                claimed = session.scalar(
                    update(ledger)
                    .where(ledger.sequence == sequence, pending, scope_match)
                    .values(indexed_through=through)
                    .returning(ledger.sequence)
                )
                if claimed is not None:
                    index_facts(session, sequence, root, facts)

        await write_transaction(sessions, persist)


@asynccontextmanager
async def indexed_usage_session(sessions: DatabaseSessions) -> AsyncIterator[AsyncSession]:
    # Verify coverage in the same SQLite snapshot used to read the report.
    while True:
        async with short_session(sessions) as session:
            await session.execute(text("BEGIN"))
            pending = await session.scalar(
                select(ThreadUsageRecord.sequence).where(ThreadUsageRecord.indexed_through.is_(None)).limit(1)
            )
            if pending is None:
                yield session
                return
        await backfill_usage_index(sessions)
