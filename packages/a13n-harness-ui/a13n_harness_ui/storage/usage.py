"""Durable, idempotent observed usage, independent of retained conversation history."""

from __future__ import annotations

import sqlite3
from collections import OrderedDict, defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from functools import cache
from hashlib import sha256
from threading import Lock
from time import monotonic
from typing import TYPE_CHECKING, Annotated, Literal, NamedTuple

from a13n_harness import HarnessRunResultEvent, HarnessState
from a13n_harness.events import HarnessEvent, HarnessExtensionEvent, UsageReportPayload
from a13n_harness.pricing import get_current_pricing_catalog
from a13n_harness.usage import (
    ModelUsageRecord,
    ProviderUsageRecord,
    UsageRecord,
    UsageSnapshot,
    select_usage_snapshot,
)
from a13n_logging import get_logger
from anyio import sleep, to_thread
from pydantic import BaseModel, ConfigDict, Field, TypeAdapter
from sqlalchemy import DateTime, func, literal, or_, select, text, true, type_coerce, union_all
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.sql import Select

from a13n_harness_ui.errors import StoreIntegrityError
from a13n_harness_ui.model_presets import configured_price_entry
from a13n_harness_ui.retained_size import retained_size

from .database import DatabaseSessions, short_session, transaction
from .models import ThreadRecord, ThreadUsageRecord, UsageFactRecord, UsageModelRecord
from .usage_index import fact, index_facts, unpack_usage_row, usage_model

if TYPE_CHECKING:
    from a13n_harness_ui.composition.models import ResolvedModelRecipe

logger = get_logger(__name__)

_RECORD = TypeAdapter(Annotated[UsageRecord, Field(discriminator="kind")])
_BATCH = 128
_GROUPS = 32
_COUNTERS = (
    "input_tokens",
    "output_tokens",
    "cache_read_tokens",
    "cache_write_tokens",
    "input_audio_tokens",
    "output_audio_tokens",
    "cache_audio_read_tokens",
)


class _StoredSnapshot(BaseModel):
    """Host observation time is not part of the portable accounting state."""

    model_config = ConfigDict(extra="forbid")
    kind: Literal["snapshot"] = "snapshot"
    snapshot: UsageSnapshot
    observed_through: datetime


def _prepare_snapshot_write(
    snapshot: UsageSnapshot, previous_payload: str | None
) -> tuple[str, datetime, dict[str, ProviderUsageRecord], tuple[UsageRecord, ...]] | None:
    """Validate and serialize detached values; never move the session to a worker."""
    previous = None if previous_payload is None else _StoredSnapshot.model_validate_json(previous_payload).snapshot
    if previous is not None and select_usage_snapshot(previous, snapshot).sequence == previous.sequence:
        return None
    # Retained receipts were checked on admission; selection forbids losing or changing them.
    known = {record.record_id: record for record in previous.records} if previous is not None else {}
    receipts = {
        record.record_id: record
        for record in snapshot.records
        if isinstance(record, ProviderUsageRecord) and record.record_id not in known
    }
    now = datetime.now(UTC)
    payload = _StoredSnapshot(snapshot=snapshot, observed_through=now).model_dump_json()
    return payload, now, receipts, tuple(r for r in snapshot.records if known.get(r.record_id) != r)


def _prepare_snapshot_facts(
    snapshot: UsageSnapshot, previous_payload: str | None, index_all: bool
) -> tuple[str, datetime, dict[str, ProviderUsageRecord], list[dict[str, object]]] | None:
    prepared = _prepare_snapshot_write(snapshot, previous_payload)
    if prepared is None:
        return None
    payload, now, receipts, changed = prepared
    return payload, now, receipts, [fact(record) for record in (snapshot.records if index_all else changed)]


@dataclass(frozen=True, slots=True)
class UsageTotals:
    model_requests: int
    provider_receipts: int
    tokens: tuple[tuple[str, int], ...]
    model_cost_usd: Decimal
    unknown_model_costs: int
    provider_costs: tuple[tuple[str, Decimal], ...]
    unknown_provider_costs: int
    omitted_currency_receipts: int
    unknown_cache_reads: int = 0
    unknown_cache_writes: int = 0


@dataclass(frozen=True, slots=True)
class RunUsageView:
    run_id: str
    agent_instance_id: str
    descendant: bool
    totals: UsageTotals


@dataclass(frozen=True, slots=True)
class ModelUsageView:
    name: str
    root: UsageTotals
    descendants: UsageTotals
    combined: UsageTotals
    display_name: str | None = None
    model_identity: str | None = None


@dataclass(frozen=True, slots=True)
class ModelUsageGroup:
    model: str
    agent_instance_id: str
    descendant: bool
    source: str
    totals: UsageTotals
    reported_models: tuple[str, ...] = ()


@dataclass(frozen=True, slots=True)
class ThreadUsageView:
    thread_id: str
    first_observed_at: datetime | None
    observed_through: datetime | None
    root: UsageTotals
    descendants: UsageTotals
    combined: UsageTotals
    models: tuple[tuple[str, UsageTotals], ...]
    other_models: UsageTotals
    recent_runs: tuple[RunUsageView, ...]
    other_runs: UsageTotals
    model_scopes: tuple[ModelUsageView, ...] = ()
    groups: tuple[ModelUsageGroup, ...] = ()
    other_groups: UsageTotals | None = None


def unknown_acp_cache_counts(record: ModelUsageRecord) -> tuple[bool, bool]:
    """Identify missing ACP cache reads and writes, including ambiguous legacy zeros."""
    if record.source != "acp":
        return False, False
    usage = record.request_usage
    return (
        usage.cache_read_tokens == 0 and "cached_read_tokens" not in usage.details,
        usage.cache_write_tokens == 0 and "cached_write_tokens" not in usage.details,
    )


class _ModelContribution(NamedTuple):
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


class _ReceiptContribution(NamedTuple):
    record_id: str
    run_id: str
    agent_instance_id: str
    cost: Decimal | None
    currency: str | None


type _Contribution = _ModelContribution | _ReceiptContribution


@dataclass
class _Totals:
    requests: int = 0
    receipts: int = 0
    tokens: dict[str, int] = field(default_factory=lambda: dict.fromkeys(_COUNTERS, 0))
    cost: Decimal = Decimal(0)
    unknown: int = 0
    unknown_cache_reads: int = 0
    unknown_cache_writes: int = 0
    currencies: dict[str, Decimal] = field(default_factory=dict)
    unknown_provider: int = 0
    omitted_currency: int = 0

    def add(self, record: _Contribution) -> None:
        if isinstance(record, _ModelContribution):
            self.requests += 1
            for key, count in zip(_COUNTERS, record.tokens, strict=True):
                self.tokens[key] += count
            self.unknown_cache_reads += record.unknown_cache_reads
            self.unknown_cache_writes += record.unknown_cache_writes
            if record.cost is None:
                self.unknown += 1
            else:
                self.cost += record.cost
        else:
            self.receipts += 1
            if record.cost is None or record.currency is None:
                self.unknown_provider += 1
            elif record.currency in self.currencies or len(self.currencies) < _GROUPS:
                self.currencies[record.currency] = self.currencies.get(record.currency, Decimal(0)) + record.cost
            else:
                self.omitted_currency += 1

    def view(self) -> UsageTotals:
        return UsageTotals(
            model_requests=self.requests,
            provider_receipts=self.receipts,
            tokens=tuple(self.tokens.items()),
            model_cost_usd=self.cost,
            unknown_model_costs=self.unknown,
            provider_costs=tuple(sorted(self.currencies.items())),
            unknown_provider_costs=self.unknown_provider,
            omitted_currency_receipts=self.omitted_currency,
            unknown_cache_reads=self.unknown_cache_reads,
            unknown_cache_writes=self.unknown_cache_writes,
        )


async def configured_usage_models(session: AsyncSession) -> dict[str, str]:
    rows = await session.execute(
        select(UsageModelRecord.recipe_id, UsageModelRecord.model_id).where(UsageModelRecord.model_id.is_not(None))
    )
    return {key: model for key, model in rows if model is not None}


@dataclass
class _Aggregation:
    """Bounded display groups derived from one coherent database read."""

    recent_sequences: dict[str, int] = field(default_factory=dict)
    cursor: int = 0
    first: datetime | None = None
    last: datetime | None = None
    root: _Totals = field(default_factory=_Totals)
    children: _Totals = field(default_factory=_Totals)
    combined: _Totals = field(default_factory=_Totals)
    other: _Totals = field(default_factory=_Totals)
    other_runs: _Totals = field(default_factory=_Totals)
    models: dict[str, _Totals] = field(default_factory=lambda: defaultdict(_Totals))
    runs: dict[str, _Totals] = field(default_factory=lambda: defaultdict(_Totals))
    run_agents: dict[str, tuple[str, bool]] = field(default_factory=dict)
    model_owners: dict[tuple[str, bool], _Totals] = field(default_factory=lambda: defaultdict(_Totals))
    reported_names: dict[tuple[str, str, bool, str], set[str]] = field(default_factory=lambda: defaultdict(set))
    groups: dict[tuple[str, str, bool, str], _Totals] = field(default_factory=lambda: defaultdict(_Totals))
    other_groups: _Totals = field(default_factory=_Totals)

    def add(
        self,
        sequence: int,
        descendant: bool,
        record: _Contribution,
        observed: datetime,
        observed_through: datetime,
        recent_sequence: int | None,
        configured: str | None = None,
    ) -> None:
        observed = observed.replace(tzinfo=UTC)
        observed_through = observed_through.replace(tzinfo=UTC)
        self.first = observed if self.first is None else min(self.first, observed)
        self.last = observed_through if self.last is None else max(self.last, observed_through)
        self.combined.add(record)
        if recent_sequence is not None:
            self.recent_sequences[record.run_id] = recent_sequence
            self.runs[record.run_id].add(record)
            self.run_agents[record.run_id] = (record.agent_instance_id, descendant)
        else:
            self.other_runs.add(record)
        (self.children if descendant else self.root).add(record)
        if isinstance(record, _ModelContribution):
            name = (configured or record.recipe_id) if record.recipe_id else record.fallback_name
            if name in self.models or len(self.models) < _GROUPS:
                self.models[name].add(record)
            else:
                self.other.add(record)
                name = "Other models"
            self.model_owners[name, descendant].add(record)
            key = (name, record.agent_instance_id, descendant, record.source)
            if key in self.groups or len(self.groups) < _GROUPS * 4:
                self.groups[key].add(record)
                if record.recipe_id and record.reported_name and len(self.reported_names[key]) < _GROUPS:
                    self.reported_names[key].add(record.reported_name)
            else:
                self.other_groups.add(record)
        self.cursor = sequence

    def view(self, thread_id: str, models: Mapping[str, tuple[str, str]]) -> ThreadUsageView:
        return ThreadUsageView(
            thread_id=thread_id,
            first_observed_at=self.first,
            observed_through=self.last,
            root=self.root.view(),
            descendants=self.children.view(),
            combined=self.combined.view(),
            models=tuple((name, totals.view()) for name, totals in sorted(self.models.items())),
            other_models=self.other.view(),
            recent_runs=tuple(
                RunUsageView(
                    run_id=run_id,
                    agent_instance_id=self.run_agents[run_id][0],
                    descendant=self.run_agents[run_id][1],
                    totals=self.runs[run_id].view(),
                )
                for run_id in sorted(self.recent_sequences, key=lambda key: (-self.recent_sequences[key], key))
            ),
            other_runs=self.other_runs.view(),
            model_scopes=tuple(
                ModelUsageView(
                    name=name,
                    display_name=models[name][0] if name in models else None,
                    model_identity=models[name][1] if name in models else None,
                    root=self.model_owners.get((name, False), _Totals()).view(),
                    descendants=self.model_owners.get((name, True), _Totals()).view(),
                    combined=totals.view(),
                )
                for name, totals in sorted(
                    [*self.models.items(), *([("Other models", self.other)] if self.other.requests else [])]
                )
            ),
            groups=tuple(
                ModelUsageGroup(
                    model=name,
                    agent_instance_id=agent,
                    descendant=child,
                    source=source,
                    totals=totals.view(),
                    reported_models=tuple(sorted(self.reported_names[name, agent, child, source])),
                )
                for (name, agent, child, source), totals in sorted(self.groups.items())
            ),
            other_groups=self.other_groups.view(),
        )


class _LatestCandidate(NamedTuple):
    record_id: str
    payload: str


@dataclass(frozen=True, slots=True)
class _DecodedUsageRow:
    digest: bytes
    revision: int
    observed_through: datetime | None
    records: tuple[_Contribution, ...]
    latest: Mapping[str | None, _LatestCandidate]
    retained_bytes: int


def _qualifies_for_context(record: ModelUsageRecord, run_id: str | None = None) -> bool:
    return (
        record.source == "agent"
        and record.usage_status != "unavailable"
        and (run_id is None or record.run_id == run_id)
    )


def _pack_usage_row(digest: bytes, payload_json: str) -> _DecodedUsageRow:
    revision, observed_through, records = unpack_usage_row(payload_json)
    contributions: list[_Contribution] = []
    latest: dict[str | None, ModelUsageRecord] = {}
    seen: set[str] = set()
    for record in records:
        if record.record_id in seen:
            continue
        seen.add(record.record_id)
        if isinstance(record, ModelUsageRecord):
            if _qualifies_for_context(record):
                latest[record.run_id] = latest[None] = record
            usage = record.request_usage
            unknown_read, unknown_write = unknown_acp_cache_counts(record)
            contributions.append(
                _ModelContribution(
                    record.record_id,
                    record.run_id,
                    record.agent_instance_id,
                    record.source,
                    record.model_id,
                    record.model_name,
                    record.model_id or usage_model(record, None)[1],
                    (
                        usage.input_tokens,
                        usage.output_tokens,
                        usage.cache_read_tokens,
                        usage.cache_write_tokens,
                        usage.input_audio_tokens,
                        usage.output_audio_tokens,
                        usage.cache_audio_read_tokens,
                    ),
                    usage.cost,
                    unknown_read,
                    unknown_write,
                )
            )
        else:
            contributions.append(
                _ReceiptContribution(
                    record.record_id, record.run_id, record.agent_instance_id, record.usage.cost, record.usage.currency
                )
            )

    # Preserve complete latest responses without retaining mutable Pydantic graphs.
    candidates: dict[str | None, _LatestCandidate] = {
        run_id: _LatestCandidate(record.record_id, record.model_dump_json())
        for run_id, record in latest.items()
        if run_id is not None
    }
    unscoped = latest.get(None)
    if unscoped is not None:
        candidates[None] = candidates[unscoped.run_id]
    packed = tuple(contributions)
    # Charge shared objects once within a row, independently of all other rows.
    # The fixed overhead covers the row object, ledger key and LRU bookkeeping.
    size = retained_size((digest, revision, observed_through, packed, candidates), count_once=True) + 256
    return _DecodedUsageRow(digest, revision, observed_through, packed, candidates, size)


@dataclass(slots=True)
class _CachedUsageRow:
    read_generation: int
    value: _DecodedUsageRow


class _UsageRowCache:
    """Retain packed read contributions for the exact content of each ledger row."""

    def __init__(self, max_bytes: int = 16 * 1024 * 1024) -> None:
        self._rows: OrderedDict[int, _CachedUsageRow] = OrderedDict()
        self._pending: dict[int, int] = {}
        self._generation = 0
        self._bytes = 0
        self._max_bytes = max_bytes
        self._lock = Lock()

    def start_read(self) -> int:
        # Take the generation at SQL read admission, not when a worker happens
        # to reach an individual row. Legacy in-place updates have no revision.
        with self._lock:
            self._generation += 1
            return self._generation

    def decode(self, sequence: int, payload_json: str, read_generation: int | None = None) -> _DecodedUsageRow:
        generation = self.start_read() if read_generation is None else read_generation
        with self._lock:
            if generation > self._pending.get(sequence, 0):
                self._pending[sequence] = generation
        try:
            digest = sha256(payload_json.encode()).digest()
            with self._lock:
                cached = self._hit(sequence, digest, generation)
                if cached is not None:
                    return cached

            row = _pack_usage_row(digest, payload_json)
            with self._lock:
                cached = self._hit(sequence, digest, generation)
                if cached is not None:
                    return cached
                entry = self._rows.get(sequence)
                if self._pending.get(sequence) != generation or (
                    entry is not None and (generation < entry.read_generation or row.revision < entry.value.revision)
                ):
                    return row
                if entry is not None:
                    del self._rows[sequence]
                    self._bytes -= entry.value.retained_bytes
                if row.retained_bytes <= self._max_bytes:
                    self._rows[sequence] = _CachedUsageRow(generation, row)
                    self._bytes += row.retained_bytes
                    while self._bytes > self._max_bytes or len(self._rows) > 4096:
                        _, evicted = self._rows.popitem(last=False)
                        self._bytes -= evicted.value.retained_bytes
            return row
        finally:
            with self._lock:
                if self._pending.get(sequence) == generation:
                    del self._pending[sequence]

    def _hit(self, sequence: int, digest: bytes, generation: int) -> _DecodedUsageRow | None:
        entry = self._rows.get(sequence)
        if entry is None or entry.value.digest != digest:
            return None
        if generation >= entry.read_generation:
            entry.read_generation = generation
            self._rows.move_to_end(sequence)
        return entry.value


def _latest_root_from_rows(
    raw_rows: Sequence[tuple[int, str]],
    *,
    run_id: str | None,
    row_cache: _UsageRowCache,
    read_generation: int | None = None,
) -> ModelUsageRecord | None:
    generation = row_cache.start_read() if read_generation is None else read_generation
    seen: set[str] = set()
    latest: str | ModelUsageRecord | None = None
    for sequence, payload_json in raw_rows:
        row = row_cache.decode(sequence, payload_json, generation)
        candidate = row.latest.get(run_id)
        if candidate is not None:
            if candidate.record_id in seen:
                # An earlier row owns this ID. Replay just this row so another
                # qualifying contribution can win without changing ledger order.
                _, _, records = unpack_usage_row(payload_json)
                for record in records:
                    if record.record_id in seen:
                        continue
                    seen.add(record.record_id)
                    if isinstance(record, ModelUsageRecord) and _qualifies_for_context(record, run_id):
                        latest = record
                continue
            latest = candidate.payload
        seen.update(record.record_id for record in row.records)
    return ModelUsageRecord.model_validate_json(latest) if isinstance(latest, str) else latest


def _build_usage_snapshot(
    thread_id: str,
    raw_rows: Sequence[tuple[int, bool, str, datetime]],
    recipe_rows: Sequence[tuple[str, str | None, str | None]],
    model_identities: Mapping[str, tuple[str, str]] | None,
    row_cache: _UsageRowCache,
    read_generation: int | None = None,
) -> ThreadUsageView:
    generation = row_cache.start_read() if read_generation is None else read_generation
    catalog = get_current_pricing_catalog()

    @cache
    def display_name(route: str) -> str:
        entry = configured_price_entry(catalog, route)
        return (entry.key if entry else route).replace(":", "/", 1)

    recipes = {recipe_id: (model_id, route) for recipe_id, model_id, route in recipe_rows}
    deduped: list[tuple[int, bool, _Contribution, datetime, datetime]] = []
    seen: set[str] = set()
    run_last_seq: dict[str, int] = {}
    for sequence, descendant, payload_json, observed_at in raw_rows:
        row = row_cache.decode(sequence, payload_json, generation)
        effective_through = row.observed_through or observed_at
        for record in row.records:
            if record.record_id in seen:
                continue
            seen.add(record.record_id)
            deduped.append((sequence, descendant, record, observed_at, effective_through))
            previous_seq = run_last_seq.get(record.run_id)
            if previous_seq is None or sequence > previous_seq:
                run_last_seq[record.run_id] = sequence

    recent_runs = dict(sorted(run_last_seq.items(), key=lambda item: (-item[1], item[0]))[:_GROUPS])
    models = dict(model_identities or {})
    aggregate = _Aggregation()
    for sequence, descendant, record, observed_at, effective_through in deduped:
        configured_id: str | None = None
        if isinstance(record, _ModelContribution) and record.recipe_id is not None:
            model_id, route = recipes.get(record.recipe_id, (None, None))
            configured_id = model_id
            if model_id and route and model_id not in models:
                models[model_id] = (display_name(route), route)
        aggregate.add(
            sequence,
            descendant,
            record,
            observed_at,
            effective_through,
            recent_runs.get(record.run_id),
            configured=configured_id,
        )
    return aggregate.view(thread_id, models)


def _contributions(root_id: str | Select[tuple[str]], *, root_only: bool = False, record_ids: tuple[str, ...] = ()):
    """Flatten current scopes and legacy facts, retaining the first receipt attribution."""
    # Extract envelope metadata once per scope, not once per contribution.
    # Without materialization SQLite flattens the CTE and reparses a complete
    # growing snapshot for each record, making these reads quadratic.
    scope_predicates = [
        ThreadUsageRecord.root_thread_id == root_id
        if isinstance(root_id, str)
        else ThreadUsageRecord.root_thread_id.in_(root_id),
    ]
    if root_only:
        scope_predicates.append(ThreadUsageRecord.descendant.is_(False))
    if record_ids:
        known_winner = select(UsageFactRecord.sequence).where(
            UsageFactRecord.root_thread_id == root_id
            if isinstance(root_id, str)
            else UsageFactRecord.root_thread_id.in_(root_id),
            UsageFactRecord.record_id.in_(record_ids),
        )
        # The migration trigger invalidates coverage when an older App replaces
        # payload_json. Such scopes can introduce an earlier winner than the index.
        scope_predicates.append(
            or_(ThreadUsageRecord.indexed_through.is_(None), ThreadUsageRecord.sequence.in_(known_winner))
        )
    scopes = (
        select(
            ThreadUsageRecord.sequence,
            ThreadUsageRecord.root_thread_id,
            ThreadUsageRecord.descendant,
            ThreadUsageRecord.payload_json,
            ThreadUsageRecord.observed_at,
            func.json_extract(ThreadUsageRecord.payload_json, "$.kind").label("kind"),
            type_coerce(
                func.json_extract(ThreadUsageRecord.payload_json, "$.observed_through"), DateTime(timezone=True)
            ).label("observed_through"),
        )
        .where(*scope_predicates)
        .cte("usage_scopes")
        .prefix_with("MATERIALIZED")
    )
    table = scopes.c
    entries = func.json_each(table.payload_json, "$.snapshot.records").table_valued("key", "value")
    legacy = select(
        table.sequence,
        table.root_thread_id,
        literal(0).label("ordinal"),
        table.descendant,
        table.payload_json.label("payload"),
        table.observed_at,
        table.observed_at.label("observed_through"),
    ).where(table.kind != "snapshot")
    current = (
        select(
            table.sequence,
            table.root_thread_id,
            entries.c.key.label("ordinal"),
            table.descendant,
            entries.c.value.label("payload"),
            table.observed_at,
            table.observed_through,
        )
        .select_from(scopes)
        .join(entries, true())
        .where(table.kind == "snapshot")
    )
    facts = union_all(legacy, current).cte("usage_contributions")
    identity = func.json_extract(facts.c.payload, "$.record_id")
    rank = select(
        facts,
        func.row_number()
        .over(partition_by=(facts.c.root_thread_id, identity), order_by=(facts.c.sequence, facts.c.ordinal))
        .label("position"),
    )
    if record_ids:
        rank = rank.where(identity.in_(record_ids))
    ranked = rank.cte("distinct_usage")
    return select(ranked).where(ranked.c.position == 1).subquery()


@dataclass(frozen=True)
class ThreadUsageReporter:
    repository: ThreadUsageRepository
    thread_id: str
    configured: Mapping[str, ResolvedModelRecipe] = field(default_factory=dict)

    async def report(self, snapshot: UsageSnapshot) -> None:
        """Own transient storage retries; queueing is cancellable, admitted commits settle."""
        # Inline child scopes have their own Harness Thread, but belong to this Host root.
        started = monotonic()
        for attempt in range(1, 4):
            try:
                await self.repository.save(thread_id=self.thread_id, snapshot=snapshot, configured=self.configured)
            except (TimeoutError, OperationalError) as exc:
                if isinstance(exc, OperationalError) and not (
                    isinstance(exc.orig, sqlite3.OperationalError)
                    and getattr(exc.orig, "sqlite_errorcode", 0) & 0xFF in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)
                ):
                    raise
                logger.warning(
                    "Usage persistence attempt timed out or was busy",
                    extra={
                        "thread_id": self.thread_id,
                        "usage_id": snapshot.usage_id,
                        "usage_sequence": snapshot.sequence,
                        "attempt": attempt,
                        "elapsed_seconds": monotonic() - started,
                        "retrying": attempt < 3,
                    },
                )
                if attempt == 3:
                    raise
                # save() has returned its transaction/connection before this wait.
                await sleep(0.1 * attempt)
            else:
                elapsed = monotonic() - started
                if elapsed >= 5:
                    logger.warning(
                        "Usage persistence completed slowly",
                        extra={
                            "thread_id": self.thread_id,
                            "usage_id": snapshot.usage_id,
                            "usage_sequence": snapshot.sequence,
                            "elapsed_seconds": elapsed,
                        },
                    )
                return


class ThreadUsageRepository:
    def __init__(self, sessions: DatabaseSessions) -> None:
        self._sessions = sessions
        self._row_cache = _UsageRowCache()

    async def observe(self, *, thread_id: str, item: object) -> None:
        """Consume canonical events, not lossy UI summaries or inclusive RunUsage."""
        records: tuple[UsageRecord, ...] = ()
        if isinstance(item, HarnessEvent) and isinstance(item.event, HarnessExtensionEvent):
            event = item.event
            if (
                event.kind == "usage"
                and isinstance(event.payload, dict)
                and event.payload.get("type") == "usage_report"
            ):
                report = UsageReportPayload.model_validate(event.payload)
                if report.usage_id is not None:
                    # Current snapshots arrive through the direct Reporter seam, not display chunks.
                    return
                records = tuple(_RECORD.validate_python(record) for record in report.records)
        elif isinstance(item, HarnessRunResultEvent):
            state = item.result.state
            snapshot = UsageSnapshot.from_state(state) if state is not None else None
            if snapshot is not None:
                await self.save(thread_id=thread_id, snapshot=snapshot)
                return
            records = tuple(item.result.usage_records)
        for start in range(0, len(records), _BATCH):
            await self.append(thread_id=thread_id, records=records[start : start + _BATCH])

    def reporter(
        self, thread_id: str, configured: Mapping[str, ResolvedModelRecipe] | None = None
    ) -> ThreadUsageReporter:
        return ThreadUsageReporter(self, thread_id, configured or {})

    async def save(
        self, *, thread_id: str, snapshot: UsageSnapshot, configured: Mapping[str, ResolvedModelRecipe] | None = None
    ) -> None:
        """Prepare outside the writer queue, then compare and publish atomically."""
        async with short_session(self._sessions) as session:
            root_id = await self._root_id(session, thread_id)
        query = select(ThreadUsageRecord).where(
            ThreadUsageRecord.root_thread_id == root_id,
            ThreadUsageRecord.record_id == snapshot.usage_id,
        )
        while True:
            async with short_session(self._sessions) as session:
                previous = await session.scalar(query)
                if previous is not None and previous.origin_thread_id != thread_id:
                    raise StoreIntegrityError("Usage scope changed its Host owner.", code="usage_record_conflict")
                previous_payload = None if previous is None else previous.payload_json
            # Validation and serialization grow with the ledger. Neither a connection
            # nor SQLite's single writer may be held while that worker runs.
            prepared = await to_thread.run_sync(
                _prepare_snapshot_facts,
                snapshot,
                previous_payload,
                previous is None or previous.indexed_through is None,
            )
            if prepared is None:
                return
            payload, now, receipts, facts_to_publish = prepared
            async with transaction(self._sessions) as session:
                row = await session.scalar(query)
                if row is not None and row.origin_thread_id != thread_id:
                    raise StoreIntegrityError("Usage scope changed its Host owner.", code="usage_record_conflict")
                if (None if row is None else row.payload_json) != previous_payload:
                    # Another App may have advanced the scope during preparation.
                    # Release the writer before comparing its newer accounting state.
                    continue
                # A provider receipt may be returned by several independent scopes.
                # Check new IDs under the writer lock and charge their first owner only.
                if receipts:
                    ids = tuple(receipts)
                    for start in range(0, len(ids), _BATCH):
                        facts = _contributions(root_id, record_ids=ids[start : start + _BATCH])
                        payloads = await session.scalars(select(facts.c.payload))
                        for prior_payload in payloads:
                            prior = _RECORD.validate_json(prior_payload)
                            if (
                                not isinstance(prior, ProviderUsageRecord)
                                or prior.usage != receipts[prior.record_id].usage
                            ):
                                raise StoreIntegrityError("A receipt changed its facts.", code="usage_record_conflict")
                if row is None:
                    if configured:
                        await self.index_models(session, configured)
                    row = ThreadUsageRecord(
                        root_thread_id=root_id,
                        origin_thread_id=thread_id,
                        record_id=snapshot.usage_id,
                        run_id=snapshot.run_id,
                        descendant=thread_id != root_id or snapshot.parent_agent_instance_id is not None,
                        payload_json=payload,
                        observed_at=now,
                    )
                    session.add(row)
                else:
                    row.payload_json = payload
                row.indexed_through = now
                await session.flush()
                await index_facts(session, row.sequence, root_id, facts_to_publish)
            return

    @staticmethod
    async def index_models(session: AsyncSession, models: Mapping[str, ResolvedModelRecipe]) -> None:
        values = [
            {"recipe_id": key, "model_id": recipe.model_id, "route": recipe.route} for key, recipe in models.items()
        ]
        stmt = insert(UsageModelRecord)
        await session.execute(
            stmt.on_conflict_do_update(
                index_elements=["recipe_id"],
                set_={"model_id": stmt.excluded.model_id, "route": stmt.excluded.route},
                where=UsageModelRecord.route.is_(None),
            ),
            values,
        )

    async def restore(self, *, thread_id: str, state: HarnessState) -> HarnessState:
        """Overlay accounting ahead of the selected execution checkpoint before a true resume."""
        previous = UsageSnapshot.from_state(state)
        if previous is None:
            # Shipped checkpoints predate accounting state. Preserve execution recovery,
            # starting fresh accounting while leaving their legacy facts untouched.
            return state
        async with short_session(self._sessions) as session:
            root_id = await self._root_id(session, thread_id)
            payload = await session.scalar(
                select(ThreadUsageRecord.payload_json).where(
                    ThreadUsageRecord.root_thread_id == root_id,
                    ThreadUsageRecord.origin_thread_id == thread_id,
                    ThreadUsageRecord.record_id == previous.usage_id,
                )
            )
        return state if payload is None else _StoredSnapshot.model_validate_json(payload).snapshot.restore(state)

    async def append(self, *, thread_id: str, records: tuple[UsageRecord, ...]) -> None:
        if not records:
            return
        if len(records) > _BATCH:
            raise ValueError("Usage writes are limited to 128 records per transaction.")
        async with transaction(self._sessions) as session:
            root_id = await self._root_id(session, thread_id)
            for record in records:
                existing = await session.scalar(
                    select(ThreadUsageRecord).where(
                        ThreadUsageRecord.root_thread_id == root_id,
                        ThreadUsageRecord.record_id == record.record_id,
                    )
                )
                payload = existing.payload_json if existing is not None else None
                if payload is None:
                    # A no-state terminal may repeat a fact already delivered in a scope.
                    facts = _contributions(root_id, record_ids=(record.record_id,))
                    payload = await session.scalar(select(facts.c.payload))
                if payload is not None:
                    prior = _RECORD.validate_json(payload)
                    # Provider receipt identity is global to a family; attribution is first-observed.
                    same = prior == record
                    if isinstance(prior, ProviderUsageRecord) and isinstance(record, ProviderUsageRecord):
                        same = prior.usage == record.usage
                    if not same:
                        raise StoreIntegrityError(
                            "A usage identity was reused with different facts.", code="usage_record_conflict"
                        )
                    continue
                now = datetime.now(UTC)
                row = ThreadUsageRecord(
                    root_thread_id=root_id,
                    origin_thread_id=thread_id,
                    record_id=record.record_id,
                    run_id=record.run_id,
                    descendant=thread_id != root_id or record.parent_agent_instance_id is not None,
                    payload_json=record.model_dump_json(),
                    observed_at=now,
                    indexed_through=now,
                )
                session.add(row)
                await session.flush()
                await index_facts(session, row.sequence, root_id, [fact(record)])

    async def model_records(
        self, *, thread_id: str, run_id: str, agent_instance_id: str
    ) -> tuple[ModelUsageRecord, ...]:
        """Restore a resumed Agent's model budget across foreground and detached scopes."""
        async with short_session(self._sessions) as session:
            root_id = await self._root_id(session, thread_id)
            facts = _contributions(root_id)
            payloads = await session.scalars(
                select(facts.c.payload).where(
                    func.json_extract(facts.c.payload, "$.kind") == "model",
                    func.json_extract(facts.c.payload, "$.run_id") == run_id,
                    func.json_extract(facts.c.payload, "$.agent_instance_id") == agent_instance_id,
                )
            )
            return tuple(ModelUsageRecord.model_validate_json(payload) for payload in payloads)

    async def latest_root_request(self, *, thread_id: str, run_id: str | None = None) -> ModelUsageRecord | None:
        """Return the latest primary root request with reported usage for context occupancy."""
        async with short_session(self._sessions) as session:
            generation = self._row_cache.start_read()
            raw_rows = (
                (
                    await session.execute(
                        select(ThreadUsageRecord.sequence, ThreadUsageRecord.payload_json)
                        .where(
                            ThreadUsageRecord.root_thread_id == thread_id,
                            ThreadUsageRecord.descendant.is_(False),
                        )
                        .order_by(ThreadUsageRecord.sequence)
                    )
                )
                .tuples()
                .all()
            )
        if not raw_rows:
            return None
        return await to_thread.run_sync(
            lambda: _latest_root_from_rows(
                raw_rows, run_id=run_id, row_cache=self._row_cache, read_generation=generation
            )
        )

    async def snapshot(
        self, *, thread_id: str, model_identities: Mapping[str, tuple[str, str]] | None = None
    ) -> ThreadUsageView:
        """Rebuild bounded groups in a pinned read transaction; no stale cross-process cache."""
        async with short_session(self._sessions) as session:
            # aiosqlite's legacy transaction mode does not BEGIN for SELECT statements.
            await session.execute(text("BEGIN"))
            generation = self._row_cache.start_read()
            root_id = await self._root_id(session, thread_id)
            if root_id != thread_id:
                raise ValueError("Thread usage is available for root Threads.")
            raw_rows = (
                (
                    await session.execute(
                        select(
                            ThreadUsageRecord.sequence,
                            ThreadUsageRecord.descendant,
                            ThreadUsageRecord.payload_json,
                            ThreadUsageRecord.observed_at,
                        )
                        .where(ThreadUsageRecord.root_thread_id == root_id)
                        .order_by(ThreadUsageRecord.sequence)
                    )
                )
                .tuples()
                .all()
            )
            recipe_rows = (
                (
                    await session.execute(
                        select(UsageModelRecord.recipe_id, UsageModelRecord.model_id, UsageModelRecord.route)
                    )
                )
                .tuples()
                .all()
                if raw_rows
                else ()
            )
        return await to_thread.run_sync(
            _build_usage_snapshot,
            thread_id,
            raw_rows,
            recipe_rows,
            model_identities,
            self._row_cache,
            generation,
        )

    @staticmethod
    async def _root_id(session: AsyncSession, thread_id: str) -> str:
        ancestors: set[str] = set()
        current = thread_id
        while current not in ancestors:
            ancestors.add(current)
            row = (
                await session.execute(select(ThreadRecord.parent_thread_id).where(ThreadRecord.thread_id == current))
            ).one_or_none()
            if row is None:
                raise StoreIntegrityError("Usage refers to an unknown Thread.", code="thread_not_found")
            if row.parent_thread_id is None:
                return current
            current = row.parent_thread_id
        raise StoreIntegrityError("Thread ancestry contains a cycle.", code="thread_ancestry_invalid")
