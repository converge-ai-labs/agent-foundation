"""Durable, idempotent observed usage, independent of retained conversation history."""

from __future__ import annotations

import sqlite3
from collections import defaultdict
from collections.abc import Awaitable, Callable, Mapping, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from decimal import Decimal
from functools import cache
from itertools import groupby
from operator import itemgetter
from time import monotonic
from typing import TYPE_CHECKING, Annotated, NamedTuple

import zstandard
from a13n_harness import HarnessRunResultEvent, HarnessState
from a13n_harness.errors import StateError
from a13n_harness.events import HarnessEvent, HarnessExtensionEvent, UsageReportPayload
from a13n_harness.pricing import PricingCatalog, get_current_pricing_catalog
from a13n_harness.usage import (
    ModelUsageRecord,
    ProviderUsageRecord,
    UsageDelta,
    UsageRecord,
    UsageScope,
    UsageSnapshot,
    select_usage_snapshot,
    validate_contribution,
)
from a13n_logging import get_logger
from anyio import sleep, to_thread
from pydantic import Field, TypeAdapter
from sqlalchemy import func, select, text
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.exc import OperationalError
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import Session

from a13n_harness_ui.errors import StoreIntegrityError
from a13n_harness_ui.model_presets import configured_price_entry

from .database import DatabaseSessions, short_session, write_transaction
from .models import ThreadRecord, ThreadUsageEntryRecord, ThreadUsageRecord, UsageModelRecord
from .usage_index import StoredScopeHeader, fact, index_facts, usage_model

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

    def observe(self, observed: datetime, observed_through: datetime) -> None:
        observed = observed.replace(tzinfo=UTC)
        observed_through = observed_through.replace(tzinfo=UTC)
        self.first = observed if self.first is None else min(self.first, observed)
        self.last = observed_through if self.last is None else max(self.last, observed_through)

    def add(
        self,
        descendant: bool,
        record: _Contribution,
        recent_sequence: int | None,
        configured: str | None = None,
    ) -> None:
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


_SUMMARY = TypeAdapter(_Contribution)
Ledger = ThreadUsageRecord
Entry = ThreadUsageEntryRecord


def _summarize_record(record: UsageRecord) -> _Contribution:
    if isinstance(record, ProviderUsageRecord):
        return _ReceiptContribution(
            record.record_id, record.run_id, record.agent_instance_id, record.usage.cost, record.usage.currency
        )
    usage = record.request_usage
    unknown_read, unknown_write = unknown_acp_cache_counts(record)
    return _ModelContribution(
        record.record_id,
        record.run_id,
        record.agent_instance_id,
        record.source,
        record.model_id,
        record.model_name,
        record.model_id or usage_model(record, None)[1],
        tuple(getattr(usage, counter) for counter in _COUNTERS),
        usage.cost,
        unknown_read,
        unknown_write,
    )


def encode_usage_entry(record: UsageRecord, ordinal: int, *, descendant: bool) -> dict[str, object]:
    """Encode one canonical fact and its narrow, payload-independent summary contribution."""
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
        "summary_json": _SUMMARY.dump_json(_summarize_record(record)).decode(),
        "payload_zstd": zstandard.ZstdCompressor(level=1).compress(_RECORD.dump_json(record)),
    }


def _decode_record(value: bytes) -> UsageRecord:
    return _RECORD.validate_json(zstandard.ZstdDecompressor().decompress(value))


def _scope_json(row: ThreadUsageRecord | None, thread_id: str) -> str | None:
    if row is None:
        return None
    if row.origin_thread_id != thread_id or row.scope_json is None:
        raise StoreIntegrityError("Usage scope changed its Host owner or kind.", code="usage_record_conflict")
    return row.scope_json


def _restore_snapshot(scope_json: str, values: Sequence[bytes]) -> UsageSnapshot:
    header = StoredScopeHeader.model_validate_json(scope_json)
    return UsageSnapshot(**dict(header.scope), records=tuple(_decode_record(value) for value in values))


def _prepare_scope_write(
    scope: UsageScope,
    records: tuple[UsageRecord, ...],
    previous_json: str | None,
    prior_entries: Sequence[tuple[int, bytes]],
    descendant: bool,
    after_sequence: int | None,
    index_all: bool = False,
) -> tuple[StoredScopeHeader, list[dict[str, object]], dict[str, ProviderUsageRecord], list[dict[str, object]]] | None:
    previous = StoredScopeHeader.model_validate_json(previous_json) if previous_json is not None else None
    known: dict[str, tuple[int, UsageRecord]] = {}
    for ordinal, value in prior_entries:
        record = _decode_record(value)
        known[record.record_id] = (ordinal, record)
    stored_sequence = previous.scope.sequence if previous else 0
    if after_sequence is None:
        if previous is not None:
            if scope.sequence == stored_sequence:
                if (
                    scope != previous.scope
                    or len(records) != len(known)
                    or any((prior := known.get(record.record_id)) is None or prior[1] != record for record in records)
                ):
                    raise StateError("Usage snapshot sequence has conflicting facts.", code="usage_state_conflict")
                return None
            current = UsageSnapshot(**dict(scope), records=records)
            old = UsageSnapshot(**dict(previous.scope), records=tuple(record for _, record in known.values()))
            if select_usage_snapshot(old, current).sequence == stored_sequence:
                return None
    elif after_sequence > stored_sequence:
        raise StateError("Usage delta starts after the stored sequence.", code="usage_state_conflict")
    elif previous is not None:
        identity = {"usage_id", "thread_id", "run_id", "agent_instance_id", "parent_agent_instance_id", "delegation_id"}
        if scope.model_dump(include=identity) != previous.scope.model_dump(include=identity):
            raise StateError("Usage snapshot owner does not match.", code="usage_state_mismatch")
        if scope.sequence == stored_sequence:
            if scope != previous.scope or any(
                record.record_id not in known or record != known[record.record_id][1] for record in records
            ):
                raise StateError("Usage delta sequence has conflicting facts.", code="usage_state_conflict")
            return None
        older = scope.sequence < stored_sequence
        earlier_calls, later_calls = (
            (scope.tool_calls, previous.scope.tool_calls) if older else (previous.scope.tool_calls, scope.tool_calls)
        )
        if later_calls < earlier_calls:
            raise StateError("Usage snapshot lost observed tool calls.", code="usage_state_conflict")
        for record in records:
            prior = known.get(record.record_id)
            if prior is None:
                if older:
                    raise StateError("Usage snapshot lost an observed contribution.", code="usage_state_conflict")
            elif older:
                validate_contribution(record, prior[1])
            else:
                validate_contribution(prior[1], record)
        if older:
            return None

    next_ordinal = 0 if previous is None else previous.record_count
    values: list[dict[str, object]] = []
    receipts: dict[str, ProviderUsageRecord] = {}
    facts: list[dict[str, object]] = []
    for record in records:
        prior = known.get(record.record_id)
        if prior is None:
            ordinal = next_ordinal
            next_ordinal += 1
        else:
            ordinal = prior[0]
        if prior is not None and (ordinal, record) == prior:
            if index_all:
                facts.append(fact(record))
            continue
        values.append(encode_usage_entry(record, ordinal, descendant=descendant))
        facts.append(fact(record))
        if prior is None and isinstance(record, ProviderUsageRecord):
            receipts[record.record_id] = record
    return (
        StoredScopeHeader(scope=scope, observed_through=datetime.now(UTC), record_count=next_ordinal),
        values,
        receipts,
        facts,
    )


def _write_entries(session: Session, root_id: str, sequence: int, values: Sequence[dict[str, object]]) -> None:
    if not values:
        return
    table = Entry.metadata.tables[Entry.__tablename__]
    statement = insert(table)
    statement = statement.on_conflict_do_update(
        index_elements=["usage_sequence", "record_id"],
        set_={column.name: statement.excluded[column.name] for column in table.c if not column.primary_key},
    )
    session.execute(statement, [dict(value, root_thread_id=root_id, usage_sequence=sequence) for value in values])


def _winning_entry(*, root_only: bool = False):
    # Deduplicate before applying model/source filters. Context reads choose only
    # among root scopes; the family summary includes descendant winners as well.
    earlier = Entry.__table__.alias("earlier_usage_entry")
    prior = (
        select(1)
        .select_from(earlier)
        .where(
            earlier.c.root_thread_id == Entry.root_thread_id,
            earlier.c.record_id == Entry.record_id,
            earlier.c.usage_sequence < Entry.usage_sequence,
        )
    )
    if root_only:
        owner = Ledger.__table__.alias("earlier_usage_scope")
        prior = prior.join(owner, owner.c.sequence == earlier.c.usage_sequence).where(owner.c.descendant.is_(False))
    return ~prior.exists()


def _build_usage_snapshot(
    thread_id: str,
    entries: Sequence[tuple[int, str, str]],
    scopes: Mapping[int, tuple[bool, datetime, str | None]],
    recipe_rows: Sequence[tuple[str, str | None, str | None]],
    model_identities: Mapping[str, tuple[str, str]] | None,
) -> ThreadUsageView:
    catalog: PricingCatalog | None = None

    @cache
    def display_name(route: str) -> str:
        nonlocal catalog
        if catalog is None:
            catalog = get_current_pricing_catalog()
        entry = configured_price_entry(catalog, route)
        return (entry.key if entry else route).replace(":", "/", 1)

    recipes = {recipe_id: (model_id, route) for recipe_id, model_id, route in recipe_rows}
    # Rank Runs from the ordered winners before decoding their individual summaries.
    run_last_seq = {run_id: sequence for sequence, run_id, _ in entries}
    recent_runs = dict(sorted(run_last_seq.items(), key=lambda item: (-item[1], item[0]))[:_GROUPS])
    models = dict(model_identities or {})
    aggregate = _Aggregation()
    for sequence, winners in groupby(entries, key=itemgetter(0)):
        descendant, observed_at, scope_json = scopes[sequence]
        through = StoredScopeHeader.model_validate_json(scope_json).observed_through if scope_json else observed_at
        aggregate.observe(observed_at, through)
        for _, run_id, summary_json in winners:
            record = _SUMMARY.validate_json(summary_json)
            configured_id: str | None = None
            if isinstance(record, _ModelContribution) and record.recipe_id is not None:
                configured_id, route = recipes.get(record.recipe_id, (None, None))
                if configured_id and route and configured_id not in models:
                    models[configured_id] = (display_name(route), route)
            aggregate.add(descendant, record, recent_runs.get(run_id), configured=configured_id)
    return aggregate.view(thread_id, models)


@dataclass(frozen=True)
class ThreadUsageReporter:
    repository: ThreadUsageRepository
    thread_id: str
    configured: Mapping[str, ResolvedModelRecipe] = field(default_factory=dict)

    async def report(self, snapshot: UsageSnapshot) -> None:
        await self._retry(
            snapshot,
            lambda: self.repository.save(thread_id=self.thread_id, snapshot=snapshot, configured=self.configured),
        )

    async def report_delta(self, delta: UsageDelta) -> None:
        await self._retry(
            delta.scope,
            lambda: self.repository.save_delta(thread_id=self.thread_id, delta=delta, configured=self.configured),
        )

    async def _retry(self, scope: UsageScope, save: Callable[[], Awaitable[None]]) -> None:
        """Queueing is cancellable; admitted SQLite commits settle before returning."""
        started = monotonic()
        for attempt in range(1, 4):
            try:
                await save()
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
                        "usage_id": scope.usage_id,
                        "usage_sequence": scope.sequence,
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
                            "usage_id": scope.usage_id,
                            "usage_sequence": scope.sequence,
                            "elapsed_seconds": elapsed,
                        },
                    )
                return


class ThreadUsageRepository:
    def __init__(self, sessions: DatabaseSessions) -> None:
        self._sessions = sessions
        self._indexed_recipes: dict[str, tuple[str, str]] = {}
        self._recipe_writes: dict[str, object] = {}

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
        await self._save_scope(thread_id, snapshot.scope, snapshot.records, configured, after_sequence=None)

    async def save_delta(
        self, *, thread_id: str, delta: UsageDelta, configured: Mapping[str, ResolvedModelRecipe] | None = None
    ) -> None:
        await self._save_scope(thread_id, delta.scope, delta.records, configured, after_sequence=delta.after_sequence)

    async def _save_scope(
        self,
        thread_id: str,
        scope: UsageScope,
        records: tuple[UsageRecord, ...],
        configured: Mapping[str, ResolvedModelRecipe] | None,
        *,
        after_sequence: int | None,
    ) -> None:
        ids = tuple(record.record_id for record in records)
        while True:
            async with short_session(self._sessions) as session:
                await session.execute(text("BEGIN"))
                root_id = await self._root_id(session, thread_id)
                query = select(Ledger).where(Ledger.root_thread_id == root_id, Ledger.record_id == scope.usage_id)
                descendant = thread_id != root_id or scope.parent_agent_instance_id is not None
                row = await session.scalar(query)
                previous_json = _scope_json(row, thread_id)
                index_all = after_sequence is None and (row is None or row.indexed_through is None)
                prior_entries: list[tuple[int, bytes]] = []
                if row is not None:
                    entries = select(Entry.ordinal, Entry.payload_zstd).where(Entry.usage_sequence == row.sequence)
                    if after_sequence is None:
                        prior_entries.extend((await session.execute(entries.order_by(Entry.ordinal))).all())
                    else:
                        for start in range(0, len(ids), _BATCH):
                            prior_entries.extend(
                                (
                                    await session.execute(
                                        entries.where(Entry.record_id.in_(ids[start : start + _BATCH]))
                                    )
                                ).all()
                            )
            prepared = await to_thread.run_sync(
                _prepare_scope_write,
                scope,
                records,
                previous_json,
                prior_entries,
                descendant,
                after_sequence,
                index_all,
            )
            recipes = {
                key: recipe
                for key, recipe in (configured or {}).items()
                if self._indexed_recipes.get(key) != (recipe.model_id, recipe.route)
            }
            if prepared is None and not recipes:
                return

            def persist(
                session: Session,
                *,
                attempt=(prepared, recipes, query, previous_json, index_all, root_id, descendant),
            ) -> bool:
                prepared, recipes, query, previous_json, index_all, root_id, descendant = attempt
                if prepared is None:
                    self.index_models(session, recipes, replace_existing=True)
                    return True
                header, values, receipts, facts_to_publish = prepared
                now = header.observed_through
                row = session.scalar(query)
                if _scope_json(row, thread_id) != previous_json:
                    return False
                if after_sequence is None and row is not None and row.indexed_through is None and not index_all:
                    return False
                self._check_receipts(session, root_id, receipts)
                if recipes:
                    self.index_models(session, recipes, replace_existing=True)
                full_coverage = row is None or row.indexed_through is not None or index_all
                if row is None:
                    row = Ledger(
                        root_thread_id=root_id,
                        origin_thread_id=thread_id,
                        record_id=scope.usage_id,
                        run_id=scope.run_id,
                        descendant=descendant,
                        observed_at=now,
                    )
                    session.add(row)
                row.scope_json = header.model_dump_json()
                if full_coverage:
                    row.indexed_through = now
                session.flush()
                _write_entries(session, root_id, row.sequence, values)
                index_facts(session, row.sequence, root_id, facts_to_publish)
                return True

            write = object()
            for key in recipes:
                # Until the latest write is acknowledged, a concurrent save must
                # not skip an upsert using the previous committed mapping.
                self._indexed_recipes.pop(key, None)
                self._recipe_writes[key] = write
            committed = False
            try:
                committed = await write_transaction(self._sessions, persist, group=True)
            finally:
                for key, recipe in recipes.items():
                    if self._recipe_writes.get(key) is write:
                        del self._recipe_writes[key]
                        if committed:
                            self._indexed_recipes[key] = (recipe.model_id, recipe.route)
            if committed:
                return

    @staticmethod
    def _check_receipts(session: Session, root_id: str, receipts: Mapping[str, ProviderUsageRecord]) -> None:
        ids = tuple(receipts)
        for start in range(0, len(ids), _BATCH):
            values = session.scalars(
                select(Entry.payload_zstd).where(
                    Entry.root_thread_id == root_id, Entry.record_id.in_(ids[start : start + _BATCH]), _winning_entry()
                )
            )
            for value in values:
                record = _decode_record(value)
                if not isinstance(record, ProviderUsageRecord) or record.usage != receipts[record.record_id].usage:
                    raise StoreIntegrityError("A receipt changed its facts.", code="usage_record_conflict")

    @staticmethod
    def index_models(
        session: Session, models: Mapping[str, ResolvedModelRecipe], *, replace_existing: bool = False
    ) -> None:
        values = [
            {"recipe_id": key, "model_id": recipe.model_id, "route": recipe.route} for key, recipe in models.items()
        ]
        stmt = insert(UsageModelRecord)
        # Historical recipe discovery only fills missing routes; live configuration can replace them.
        differs = UsageModelRecord.model_id.is_distinct_from(stmt.excluded.model_id) | (
            UsageModelRecord.route.is_distinct_from(stmt.excluded.route)
        )
        session.execute(
            stmt.on_conflict_do_update(
                index_elements=["recipe_id"],
                set_={"model_id": stmt.excluded.model_id, "route": stmt.excluded.route},
                where=differs if replace_existing else UsageModelRecord.route.is_(None),
            ),
            values,
        )

    async def restore(self, *, thread_id: str, state: HarnessState) -> HarnessState:
        """Overlay accounting ahead of the selected execution checkpoint before a true resume."""
        previous = UsageSnapshot.from_state(state)
        if previous is None:
            return state
        async with short_session(self._sessions) as session:
            await session.execute(text("BEGIN"))
            root_id = await self._root_id(session, thread_id)
            row = await session.scalar(
                select(Ledger).where(Ledger.root_thread_id == root_id, Ledger.record_id == previous.usage_id)
            )
            scope_json = _scope_json(row, thread_id)
            values = (
                ()
                if row is None
                else tuple(
                    await session.scalars(
                        select(Entry.payload_zstd).where(Entry.usage_sequence == row.sequence).order_by(Entry.ordinal)
                    )
                )
            )
        if scope_json is None:
            # A resumed ledger acknowledges the checkpoint's sequence; seed that
            # baseline before its first delta when no report reached the store.
            await self.save(thread_id=thread_id, snapshot=previous)
            return state
        restored = await to_thread.run_sync(_restore_snapshot, scope_json, values)
        if restored.sequence < previous.sequence:
            await self.save(thread_id=thread_id, snapshot=previous)
        return await to_thread.run_sync(restored.restore, state)

    async def append(self, *, thread_id: str, records: tuple[UsageRecord, ...]) -> None:
        if not records:
            return
        if len(records) > _BATCH:
            raise ValueError("Usage writes are limited to 128 records per transaction.")
        async with short_session(self._sessions) as session:
            root_id = await self._root_id(session, thread_id)
        prepared = await to_thread.run_sync(
            lambda: [
                encode_usage_entry(
                    record, 0, descendant=(thread_id != root_id or record.parent_agent_instance_id is not None)
                )
                for record in records
            ]
        )

        def persist(session: Session) -> None:
            for record, value in zip(records, prepared, strict=True):
                header = session.scalar(
                    select(Ledger).where(Ledger.root_thread_id == root_id, Ledger.record_id == record.record_id)
                )
                if header is not None and header.scope_json is not None:
                    raise StoreIntegrityError("A usage identity is already a scope.", code="usage_record_conflict")
                query = select(Entry.payload_zstd).where(
                    Entry.root_thread_id == root_id, Entry.record_id == record.record_id
                )
                if header is not None:
                    query = query.where(Entry.usage_sequence == header.sequence)
                else:
                    query = query.order_by(Entry.usage_sequence).limit(1)
                existing = session.scalar(query)
                if existing is not None:
                    prior = _decode_record(existing)
                    same = prior == record
                    if isinstance(prior, ProviderUsageRecord) and isinstance(record, ProviderUsageRecord):
                        same = prior.usage == record.usage
                    if not same:
                        raise StoreIntegrityError(
                            "A usage identity was reused with different facts.", code="usage_record_conflict"
                        )
                    continue
                now = datetime.now(UTC)
                row = Ledger(
                    root_thread_id=root_id,
                    origin_thread_id=thread_id,
                    record_id=record.record_id,
                    run_id=record.run_id,
                    descendant=thread_id != root_id or record.parent_agent_instance_id is not None,
                    observed_at=now,
                    indexed_through=now,
                )
                session.add(row)
                session.flush()
                _write_entries(session, root_id, row.sequence, [value])
                index_facts(session, row.sequence, root_id, [fact(record)])

        await write_transaction(self._sessions, persist, group=True)

    async def model_records(
        self, *, thread_id: str, run_id: str, agent_instance_id: str
    ) -> tuple[ModelUsageRecord, ...]:
        """Restore a resumed Agent's model budget across foreground and detached scopes."""
        async with short_session(self._sessions) as session:
            root_id = await self._root_id(session, thread_id)
            values = tuple(
                await session.scalars(
                    select(Entry.payload_zstd)
                    .where(
                        Entry.root_thread_id == root_id,
                        Entry.kind == "model",
                        Entry.run_id == run_id,
                        Entry.agent_instance_id == agent_instance_id,
                        _winning_entry(),
                    )
                    .order_by(Entry.usage_sequence, Entry.ordinal)
                )
            )
        return await to_thread.run_sync(
            lambda: tuple(
                ModelUsageRecord.model_validate_json(zstandard.ZstdDecompressor().decompress(value)) for value in values
            )
        )

    async def latest_root_request(self, *, thread_id: str, run_id: str | None = None) -> ModelUsageRecord | None:
        """Read only the winning primary root payload, preserving first root-scope ownership."""
        query = select(Entry.payload_zstd).where(
            Entry.root_thread_id == thread_id, Entry.is_root_primary.is_(True), _winning_entry(root_only=True)
        )
        if run_id is not None:
            query = query.where(Entry.run_id == run_id)
        async with short_session(self._sessions) as session:
            value = await session.scalar(query.order_by(Entry.usage_sequence.desc(), Entry.ordinal.desc()).limit(1))
        return (
            None
            if value is None
            else await to_thread.run_sync(
                lambda: ModelUsageRecord.model_validate_json(zstandard.ZstdDecompressor().decompress(value))
            )
        )

    async def snapshot(
        self, *, thread_id: str, model_identities: Mapping[str, tuple[str, str]] | None = None
    ) -> ThreadUsageView:
        """Rebuild groups from narrow winning facts in one pinned read snapshot."""
        async with short_session(self._sessions) as session:
            await session.execute(text("BEGIN"))
            if await self._root_id(session, thread_id) != thread_id:
                raise ValueError("Thread usage is available for root Threads.")
            entries = (
                await session.execute(
                    select(Entry.usage_sequence, Entry.run_id, Entry.summary_json)
                    .where(Entry.root_thread_id == thread_id, _winning_entry())
                    .order_by(Entry.usage_sequence, Entry.ordinal)
                )
            ).all()
            # Fetch each header once, not once per request in its scope.
            scopes = (
                {
                    sequence: (descendant, observed, scope_json)
                    for sequence, descendant, observed, scope_json in await session.execute(
                        select(Ledger.sequence, Ledger.descendant, Ledger.observed_at, Ledger.scope_json).where(
                            Ledger.root_thread_id == thread_id
                        )
                    )
                }
                if entries
                else {}
            )
            # Model summaries are JSON tuples; the recipe ID is field 4.
            recipe_rows = (
                (
                    await session.execute(
                        select(UsageModelRecord.recipe_id, UsageModelRecord.model_id, UsageModelRecord.route).where(
                            UsageModelRecord.recipe_id.in_(
                                select(func.json_extract(Entry.summary_json, "$[4]")).where(
                                    Entry.root_thread_id == thread_id, Entry.kind == "model", _winning_entry()
                                )
                            )
                        )
                    )
                ).all()
                if entries
                else ()
            )
        return await to_thread.run_sync(
            _build_usage_snapshot, thread_id, entries, scopes, recipe_rows, model_identities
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
