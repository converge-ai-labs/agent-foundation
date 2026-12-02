"""normalize local usage and compress transcript inspection.

Revision ID: 5b1b59a2210c
Revises: c3960e3bebe4
Create Date: 2026-12-02 09:25:31.082790+00:00
"""

import json
from collections.abc import Sequence
from datetime import UTC, datetime
from decimal import Decimal
from typing import Annotated, Literal, NamedTuple

import sqlalchemy as sa
import zstandard
from a13n_harness.usage import ModelUsageRecord, ProviderUsageRecord, UsageRecord, UsageScope, UsageSnapshot
from alembic import op
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter
from sqlalchemy.dialects.sqlite import insert

revision: str = "5b1b59a2210c"
down_revision: str | Sequence[str] | None = "c3960e3bebe4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_COUNTERS = (
    "input_tokens",
    "output_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
    "input_audio_tokens",
    "output_audio_tokens",
    "cache_audio_read_tokens",
)


class _OldSnapshot(BaseModel):
    kind: Literal["snapshot"]
    snapshot: UsageSnapshot
    observed_through: datetime


class _ScopeHeader(BaseModel):
    model_config = ConfigDict(extra="forbid")
    scope: UsageScope
    observed_through: datetime
    record_count: int = Field(ge=0)


class _ModelSummary(NamedTuple):
    record_id: str
    run_id: str
    agent_instance_id: str
    source: str
    recipe_id: str | None
    reported_name: str | None
    fallback_name: str
    tokens: tuple[int, ...]
    cost: Decimal | None
    unknown_cache_reads: bool
    unknown_cache_writes: bool


class _ReceiptSummary(NamedTuple):
    record_id: str
    run_id: str
    agent_instance_id: str
    cost: Decimal | None
    currency: str | None


_OldPayload = TypeAdapter(Annotated[_OldSnapshot | UsageRecord, Field(discriminator="kind")])
_RecordAdapter = TypeAdapter(Annotated[UsageRecord, Field(discriminator="kind")])
_SummaryAdapter = TypeAdapter(_ModelSummary | _ReceiptSummary)


def _usage_model(record: ModelUsageRecord) -> tuple[str, str]:
    if record.model_id:
        return json.dumps([record.model_id], separators=(",", ":")), record.model_id
    provider = record.provider_name or "unknown"
    model = record.model_name or "unknown"
    label = model if model.startswith(f"{provider}/") else f"{provider}/{model}"
    return json.dumps([record.provider_name, record.model_name], separators=(",", ":")), label


def _encode_entry(
    record: UsageRecord,
    ordinal: int,
    *,
    descendant: bool,
    compressor: zstandard.ZstdCompressor,
    raw_payload: bytes | None = None,
) -> dict[str, object]:
    if isinstance(record, ProviderUsageRecord):
        summary: _ModelSummary | _ReceiptSummary = _ReceiptSummary(
            record.record_id, record.run_id, record.agent_instance_id, record.usage.cost, record.usage.currency
        )
    else:
        usage = record.request_usage
        unknown_read = (
            record.source == "acp" and usage.cache_read_tokens == 0 and "cached_read_tokens" not in usage.details
        )
        unknown_write = (
            record.source == "acp" and usage.cache_write_tokens == 0 and "cached_write_tokens" not in usage.details
        )
        summary = _ModelSummary(
            record.record_id,
            record.run_id,
            record.agent_instance_id,
            record.source,
            record.model_id,
            record.model_name,
            record.model_id or _usage_model(record)[1],
            tuple(getattr(usage, counter) for counter in _COUNTERS),
            usage.cost,
            unknown_read,
            unknown_write,
        )
    payload_bytes = _RecordAdapter.dump_json(record) if raw_payload is None else raw_payload
    return {
        "record_id": record.record_id,
        "ordinal": ordinal,
        "kind": record.kind,
        "run_id": record.run_id,
        "agent_instance_id": record.agent_instance_id,
        "is_root_primary": not descendant
        and isinstance(record, ModelUsageRecord)
        and record.source == "agent"
        and record.usage_status != "unavailable",
        "summary_json": _SummaryAdapter.dump_json(summary).decode(),
        "payload_zstd": compressor.compress(payload_bytes),
    }


def _fact(record: UsageRecord) -> dict[str, object]:
    model = record if isinstance(record, ModelUsageRecord) else None
    usage = model.request_usage if model else None
    key, label = _usage_model(model) if model else (None, None)
    return {
        "record_id": record.record_id,
        "day": model.response_timestamp.astimezone(UTC).date() if model else None,
        "recipe_id": model.model_id if model else None,
        "model_key": key,
        "model_label": label,
        "input_tokens": usage.input_tokens if usage else 0,
        "output_tokens": usage.output_tokens if usage else 0,
        "cache_read_tokens": usage.cache_read_tokens if usage else 0,
        "cache_write_tokens": usage.cache_write_tokens if usage else 0,
        "cost": str(usage.cost) if usage and usage.cost is not None else None,
    }


def _normalize_usage(connection: sa.Connection) -> None:
    metadata = sa.MetaData()
    usage = sa.Table(
        "thread_usage",
        metadata,
        sa.Column("sequence", sa.Integer(), primary_key=True),
        sa.Column("root_thread_id", sa.String(length=80)),
        sa.Column("descendant", sa.Boolean()),
        sa.Column("payload_json", sa.Text()),
        sa.Column("scope_json", sa.Text()),
        sa.Column("observed_at", sa.DateTime()),
        sa.Column("indexed_through", sa.DateTime()),
    )
    entries = sa.Table(
        "thread_usage_entry",
        metadata,
        sa.Column("usage_sequence", sa.Integer(), primary_key=True),
        sa.Column("record_id", sa.String(length=128), primary_key=True),
        sa.Column("ordinal", sa.Integer()),
        sa.Column("root_thread_id", sa.String(length=80)),
        sa.Column("kind", sa.String(length=16)),
        sa.Column("run_id", sa.String(length=256)),
        sa.Column("agent_instance_id", sa.String(length=256)),
        sa.Column("is_root_primary", sa.Boolean()),
        sa.Column("summary_json", sa.Text()),
        sa.Column("payload_zstd", sa.LargeBinary()),
    )
    facts = sa.Table(
        "usage_fact",
        metadata,
        sa.Column("root_thread_id", sa.String(length=80), primary_key=True),
        sa.Column("record_id", sa.String(length=128), primary_key=True),
        sa.Column("sequence", sa.Integer()),
        sa.Column("day", sa.Date()),
        sa.Column("recipe_id", sa.String(length=128)),
        sa.Column("model_key", sa.Text()),
        sa.Column("model_label", sa.Text()),
        sa.Column("input_tokens", sa.Integer()),
        sa.Column("output_tokens", sa.Integer()),
        sa.Column("cache_read_tokens", sa.Integer()),
        sa.Column("cache_write_tokens", sa.Integer()),
        sa.Column("cost", sa.Text()),
    )
    connection.execute(facts.delete())
    compressor = zstandard.ZstdCompressor(level=1)
    insert_fact = insert(facts).on_conflict_do_nothing(index_elements=["root_thread_id", "record_id"])
    update_usage = (
        usage.update()
        .where(usage.c.sequence == sa.bindparam("b_sequence"))
        .values(scope_json=sa.bindparam("b_scope_json"), indexed_through=sa.bindparam("b_indexed_through"))
    )
    after: int | None = None
    while True:
        query = (
            sa.select(
                usage.c.sequence,
                usage.c.root_thread_id,
                usage.c.descendant,
                usage.c.payload_json,
                usage.c.observed_at,
            )
            .order_by(usage.c.sequence)
            .limit(64)
        )
        if after is not None:
            query = query.where(usage.c.sequence > after)
        rows = connection.execute(query).all()
        if not rows:
            return
        entry_batch: list[dict[str, object]] = []
        fact_batch: list[dict[str, object]] = []
        usage_updates: list[dict[str, object]] = []
        for sequence, root, descendant, payload, first_seen in rows:
            first_seen = first_seen.replace(tzinfo=UTC) if first_seen.tzinfo is None else first_seen.astimezone(UTC)
            value = _OldPayload.validate_json(payload)
            if isinstance(value, _OldSnapshot):
                ordered: dict[str, tuple[int, UsageRecord]] = {}
                next_ordinal = 0
                for record in value.snapshot.records:
                    prior = ordered.get(record.record_id)
                    if prior is None:
                        ordered[record.record_id] = (next_ordinal, record)
                        next_ordinal += 1
                    else:
                        ordered[record.record_id] = (prior[0], record)
                numbered = tuple(ordered.values())
                through = value.observed_through
                header = _ScopeHeader(scope=value.snapshot.scope, observed_through=through, record_count=next_ordinal)
                scope_json = header.model_dump_json()
                raw_payload = None
            else:
                # Legacy append-only records preserve the original JSON bytes.
                numbered = ((0, value),)
                through = first_seen
                scope_json = None
                raw_payload = payload.encode()
            for ordinal, record in numbered:
                entry_batch.append(
                    dict(
                        _encode_entry(
                            record,
                            ordinal,
                            descendant=descendant,
                            compressor=compressor,
                            raw_payload=raw_payload,
                        ),
                        usage_sequence=sequence,
                        root_thread_id=root,
                    )
                )
                fact_batch.append(dict(_fact(record), sequence=sequence, root_thread_id=root))
                if len(entry_batch) >= 500:
                    connection.execute(entries.insert(), entry_batch)
                    connection.execute(insert_fact, fact_batch)
                    entry_batch.clear()
                    fact_batch.clear()
            usage_updates.append(
                {
                    "b_sequence": sequence,
                    "b_scope_json": scope_json,
                    "b_indexed_through": through.astimezone(UTC).replace(tzinfo=None),
                }
            )
        if entry_batch:
            connection.execute(entries.insert(), entry_batch)
            connection.execute(insert_fact, fact_batch)
        connection.execute(update_usage, usage_updates)
        after = rows[-1][0]


def upgrade() -> None:
    """Apply the schema change."""
    # Inspection is a derived read model; selected immutable history stays intact.
    op.execute("DELETE FROM transcript_entry")
    op.execute("DELETE FROM transcript_turn")
    op.execute("DELETE FROM thread_inspection")
    op.execute("DROP TRIGGER IF EXISTS invalidate_usage_fact")
    op.create_table(
        "thread_usage_entry",
        sa.Column("usage_sequence", sa.Integer(), nullable=False),
        sa.Column("record_id", sa.String(length=128), nullable=False),
        sa.Column("ordinal", sa.Integer(), nullable=False),
        sa.Column("root_thread_id", sa.String(length=80), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("run_id", sa.String(length=256), nullable=False),
        sa.Column("agent_instance_id", sa.String(length=256), nullable=False),
        sa.Column("is_root_primary", sa.Boolean(), server_default=sa.text("0"), nullable=False),
        sa.Column("summary_json", sa.Text(), nullable=False),
        sa.Column("payload_zstd", sa.LargeBinary(), nullable=False),
        sa.ForeignKeyConstraint(
            ["usage_sequence"],
            ["thread_usage.sequence"],
            name=op.f("fk_thread_usage_entry_usage_sequence_thread_usage"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("usage_sequence", "record_id", name=op.f("pk_thread_usage_entry")),
    )

    op.create_table(
        "transcript_tool_call",
        sa.Column("thread_id", sa.String(length=80), nullable=False),
        sa.Column("tool_call_id", sa.String(length=256), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["thread_id"],
            ["thread_inspection.thread_id"],
            name=op.f("fk_transcript_tool_call_thread_id_thread_inspection"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("thread_id", "tool_call_id", "position", name=op.f("pk_transcript_tool_call")),
    )
    with op.batch_alter_table("transcript_tool_call", schema=None) as batch_op:
        batch_op.create_index("ix_transcript_tool_call_position", ["thread_id", "position"], unique=False)

    with op.batch_alter_table("thread_inspection", schema=None) as batch_op:
        batch_op.add_column(sa.Column("payload_bytes", sa.Integer(), server_default="0", nullable=False))
        batch_op.add_column(sa.Column("accessed_at", sa.DateTime(), nullable=True))
        batch_op.create_index(batch_op.f("ix_thread_inspection_accessed_at"), ["accessed_at"], unique=False)

    op.add_column("thread_usage", sa.Column("scope_json", sa.Text(), nullable=True))
    _normalize_usage(op.get_bind())
    with op.batch_alter_table("thread_usage_entry", schema=None) as batch_op:
        batch_op.create_index(
            "ix_thread_usage_entry_root_primary",
            ["root_thread_id", "is_root_primary", "usage_sequence", "ordinal"],
            unique=False,
        )
        batch_op.create_index(
            "ix_thread_usage_entry_root_record", ["root_thread_id", "record_id", "usage_sequence"], unique=False
        )
        batch_op.create_index(
            "ix_thread_usage_entry_root_run_primary",
            ["root_thread_id", "run_id", "is_root_primary", "usage_sequence", "ordinal"],
            unique=False,
        )
    with op.batch_alter_table("thread_usage", schema=None) as batch_op:
        batch_op.create_index(batch_op.f("ix_thread_usage_origin_thread_id"), ["origin_thread_id"], unique=False)
        batch_op.drop_column("payload_json")

    with op.batch_alter_table("transcript_entry", schema=None) as batch_op:
        batch_op.add_column(sa.Column("value_zstd", sa.LargeBinary(), nullable=False))
        batch_op.add_column(sa.Column("value_digest", sa.String(length=32), nullable=False))
        batch_op.add_column(sa.Column("has_title_context", sa.Boolean(), server_default=sa.text("0"), nullable=False))
        batch_op.create_index("ix_transcript_entry_title", ["thread_id", "has_title_context", "position"], unique=False)
        batch_op.drop_column("value_json")

    # ### end Alembic commands ###


def downgrade() -> None:
    """Restore a pre-upgrade backup to return to the previous storage format."""
    raise NotImplementedError("The usage ledger cutover is forward-only; restore a pre-upgrade backup.")
