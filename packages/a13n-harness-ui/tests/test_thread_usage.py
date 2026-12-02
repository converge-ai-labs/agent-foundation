from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from hashlib import sha256
from pathlib import Path
from random import Random
from weakref import ref

import pytest
from a13n_harness import HarnessRunResult, HarnessRunResultEvent
from a13n_harness.events import HarnessEvent, HarnessExtensionEvent, UsageReportPayload
from a13n_harness.usage import (
    BoundedRequestUsage,
    ModelUsageRecord,
    ProviderUsage,
    ProviderUsageRecord,
    RunUsageSummary,
    UsageMeasure,
    UsageSnapshot,
)
from a13n_harness_ui.errors import StoreIntegrityError
from a13n_harness_ui.interactive.usage import thread_usage_text
from a13n_harness_ui.settings import StorageSettings
from a13n_harness_ui.storage.database import open_database, transaction
from a13n_harness_ui.storage.migration import DatabaseMigrator
from a13n_harness_ui.storage.models import ThreadRecord
from a13n_harness_ui.storage.usage import ThreadUsageRepository
from alembic import command
from sqlalchemy import MetaData, Table, create_engine, select

pytestmark = pytest.mark.anyio
_NOW = datetime(2026, 9, 7, tzinfo=UTC)


def _thread(name: str, parent: str | None = None) -> ThreadRecord:
    return ThreadRecord(
        thread_id=name,
        parent_thread_id=parent,
        created_at=_NOW,
        updated_at=_NOW,
        initial_state_schema_version="1",
        initial_state_digest="a" * 64,
    )


def _model(index: int, *, run: str = "run-root", child: bool = False, cost: Decimal | None = None) -> ModelUsageRecord:
    return ModelUsageRecord(
        call_id="call_fixture",
        record_id=f"usage-{run}-{index}",
        run_id=run,
        response_ordinal=index,
        agent_instance_id=f"agent-{run}",
        parent_agent_instance_id="agent-root" if child else None,
        response_state="complete",
        model_name="test-model",
        provider_name="test-provider",
        response_timestamp=_NOW,
        request_usage=BoundedRequestUsage(
            input_tokens=100, output_tokens=20, cache_read_tokens=60, input_audio_tokens=5, cost=cost
        ),
        cost_source="unknown" if cost is None else "custom",
        pricing_status="disabled" if cost is None else "applied",
    )


def _receipt(
    *, run: str = "run-root", cost: Decimal | None = Decimal("0.2"), currency: str | None = "EUR"
) -> ProviderUsageRecord:
    return ProviderUsageRecord(
        record_id="usage-receipt",
        run_id=run,
        ordinal=0,
        agent_instance_id=f"agent-{run}",
        source="test",
        usage=ProviderUsage(
            usage_id="receipt-one",
            provider="test-provider",
            product="test-product",
            timestamp=_NOW,
            measures=(UsageMeasure(unit="requests", quantity=Decimal(1)),),
            cost=cost,
            currency=currency,
        ),
    )


def _report(*records: ModelUsageRecord | ProviderUsageRecord) -> HarnessEvent:
    return HarnessEvent(
        thread_id="thread-root",
        run_id="run-root",
        sequence=1,
        occurred_at=_NOW,
        event=HarnessExtensionEvent(
            schema_version="1",
            kind="usage",
            payload=UsageReportPayload(
                report_id="usage-report",
                reason="model_request",
                chunk_index=0,
                chunk_count=2,
                records=tuple(record.model_dump(mode="json") for record in records),
            ).model_dump(mode="json"),
        ),
    )


@pytest.mark.usefixtures("migrated_databases")
async def test_projection_sums_each_token_counter_without_adding_subsets_to_totals(tmp_path: Path) -> None:
    counters = {
        "input_tokens": 100,
        "output_tokens": 20,
        "cache_read_tokens": 30,
        "cache_write_tokens": 7,
        "input_audio_tokens": 11,
        "output_audio_tokens": 3,
        "cache_audio_read_tokens": 5,
    }
    settings = StorageSettings(data_root=tmp_path)
    async with open_database(tmp_path / "metadata.sqlite3", settings) as database:
        async with transaction(database.sessions) as session:
            session.add(_thread("root"))
        repository = ThreadUsageRepository(database.sessions)
        records = tuple(
            _model(index, child=bool(index)).model_copy(
                update={"request_usage": BoundedRequestUsage(**counters, cost=Decimal("0.125"))}
            )
            for index in range(2)
        )
        await repository.append(thread_id="root", records=records)
        view = await repository.snapshot(thread_id="root")
        assert dict(view.root.tokens) == counters
        assert dict(view.descendants.tokens) == counters
        assert dict(view.combined.tokens) == {name: value * 2 for name, value in counters.items()}
        assert view.combined.model_cost_usd == Decimal("0.250")
        assert view.model_scopes[0].root == view.root
        assert view.model_scopes[0].descendants == view.descendants
        assert view.model_scopes[0].combined == view.combined
        assert view.models[0][1] == view.combined
        assert view.recent_runs[0].totals == view.combined
        assert len(view.groups) == 2
        assert all(dict(group.totals.tokens) == counters for group in view.groups)


def test_usage_aggregation_reuses_existing_group_totals(monkeypatch) -> None:
    from a13n_harness_ui.storage import usage as usage_module

    aggregate = usage_module._Aggregation()
    contributions = [usage_module._pack_usage_row(b"", _model(i).model_dump_json()).records[0] for i in range(65)]
    aggregate.add(1, False, contributions[0], _NOW, _NOW, 1)
    allocations = 0
    original = usage_module._Totals.__init__

    def count_allocation(self, *args, **kwargs):
        nonlocal allocations
        allocations += 1
        original(self, *args, **kwargs)

    monkeypatch.setattr(usage_module._Totals, "__init__", count_allocation)
    for index, contribution in enumerate(contributions[1:], start=2):
        aggregate.add(index, False, contribution, _NOW, _NOW, 65)
    assert allocations == 0
    view = aggregate.view("thread-root", {})
    assert view.combined.model_requests == 65
    assert dict(view.combined.tokens)["input_tokens"] == 6500
    assert view.root == view.recent_runs[0].totals == view.models[0][1] == view.groups[0].totals
    assert view.descendants.model_requests == 0


def test_legacy_acp_cache_coverage_is_independent_for_reads_and_writes() -> None:
    from a13n_harness_ui.storage.usage import _Aggregation, _pack_usage_row

    aggregate = _Aggregation()
    record = _model(1).model_copy(update={"source": "acp"})
    aggregate.add(1, False, _pack_usage_row(b"", record.model_dump_json()).records[0], _NOW, _NOW, 1)
    root = aggregate.view("thread-root", {}).root
    assert dict(root.tokens)["cache_read_tokens"] == 60
    assert (root.unknown_cache_reads, root.unknown_cache_writes) == (0, 1)

    usage = BoundedRequestUsage(input_tokens=100, output_tokens=20, cache_write_tokens=8)
    child = _model(2, child=True).model_copy(update={"source": "acp", "request_usage": usage})
    aggregate.add(2, True, _pack_usage_row(b"", child.model_dump_json()).records[0], _NOW, _NOW, 2)
    view = aggregate.view("thread-root", {})
    assert dict(view.combined.tokens)["cache_write_tokens"] == 8
    assert (view.descendants.unknown_cache_reads, view.descendants.unknown_cache_writes) == (1, 0)
    assert (view.combined.unknown_cache_reads, view.combined.unknown_cache_writes) == (1, 1)


@pytest.mark.usefixtures("migrated_databases")
async def test_reports_terminal_and_receipts_deduplicate_across_root_inline_and_async_runs(tmp_path: Path) -> None:
    settings = StorageSettings(data_root=tmp_path)
    path = tmp_path / "metadata.sqlite3"
    async with open_database(path, settings) as database:
        async with transaction(database.sessions) as session:
            session.add(_thread("thread-root"))
            session.add(_thread("thread-other"))
            await session.flush()
            session.add(_thread("thread-child", "thread-root"))
            await session.flush()
            session.add(_thread("thread-grandchild", "thread-child"))
        repository = ThreadUsageRepository(database.sessions)
        record = _model(0, cost=Decimal("0.125"))
        report = _report(record, _model(0, run="run-inline", child=True), _receipt())
        await repository.observe(thread_id="thread-root", item=report)
        await repository.observe(thread_id="thread-root", item=report)
        await repository.append(
            thread_id="thread-child", records=(_model(0, run="run-async"), _receipt(run="run-async"))
        )
        await repository.append(thread_id="thread-grandchild", records=(_model(0, run="run-nested"),))
        await repository.append(thread_id="thread-other", records=(record, _receipt()))
        # Inclusive native totals are deliberately enormous: the Host must use only records.
        result = HarnessRunResult(
            thread_id="thread-root",
            run_id="run-root",
            status="cancelled",
            state=None,
            output=None,
            usage=RunUsageSummary(input_tokens=999999),
            usage_records=(record, _receipt()),
        )
        await repository.observe(
            thread_id="thread-root",
            item=HarnessRunResultEvent(
                thread_id="thread-root",
                run_id="run-root",
                sequence=2,
                occurred_at=_NOW,
                result=result,
            ),
        )
        snapshot = await repository.snapshot(thread_id="thread-root")
        assert snapshot.root.model_requests == 1
        assert snapshot.descendants.model_requests == 3
        assert snapshot.combined.model_requests == 4
        assert dict(snapshot.combined.tokens)["input_tokens"] == 400
        assert dict(snapshot.combined.tokens)["cache_read_tokens"] == 240
        assert snapshot.combined.model_cost_usd == Decimal("0.125")
        assert snapshot.combined.unknown_model_costs == 3
        assert snapshot.combined.provider_receipts == 1
        assert snapshot.combined.provider_costs == (("EUR", Decimal("0.2")),)
        assert sum(run.totals.model_requests for run in snapshot.recent_runs) == 4
        assert {run.run_id for run in snapshot.recent_runs} == {"run-root", "run-inline", "run-async", "run-nested"}
        assert snapshot.recent_runs[0].run_id == "run-nested"
        assert (await repository.snapshot(thread_id="thread-other")).combined.model_requests == 1
        with pytest.raises(ValueError, match="root Threads"):
            await repository.snapshot(thread_id="thread-child")
        summary = thread_usage_text(snapshot)
        assert "Thread usage · All" in summary and "### By model" in summary
        assert "Cache read 240 (50.0%)" in summary
        assert "Recent Runs" not in summary and "### Coverage" not in summary
        assert "3 unknown-cost responses" in summary and "EUR 0.2" in summary
        assert "/usage details" in summary and "Root 1 / Subagents 3" in summary
        text = thread_usage_text(snapshot, details=True)
        assert "50.0%" in text and "$0.125" in text
        assert "3 unknown-cost responses" in text and "EUR 0.2" in text
        assert "Recent Runs" in text and "run-inline" in text
        assert "Not a provider invoice" in text
    async with open_database(path, settings) as database:
        restored = await ThreadUsageRepository(database.sessions).snapshot(thread_id="thread-root")
        assert restored == snapshot


@pytest.mark.usefixtures("migrated_databases")
async def test_conflicting_usage_is_not_overwritten_and_chunk_is_atomic(tmp_path: Path) -> None:
    async with open_database(tmp_path / "metadata.sqlite3", StorageSettings(data_root=tmp_path)) as database:
        async with transaction(database.sessions) as session:
            session.add(_thread("thread-root"))
        repository = ThreadUsageRepository(database.sessions)
        await repository.append(thread_id="thread-root", records=(_model(0), _receipt()))
        with pytest.raises(StoreIntegrityError, match="different facts"):
            await repository.append(thread_id="thread-root", records=(_model(1), _model(0, cost=Decimal(1))))
        with pytest.raises(StoreIntegrityError, match="different facts"):
            await repository.append(thread_id="thread-root", records=(_receipt(run="other", cost=Decimal(1)),))
        snapshot = await repository.snapshot(thread_id="thread-root")
        assert snapshot.combined.model_requests == 1
        assert snapshot.combined.provider_costs == (("EUR", Decimal("0.2")),)


@pytest.mark.usefixtures("migrated_databases")
async def test_bounded_batches_keep_all_totals_and_recent_run_details(tmp_path: Path) -> None:
    async with open_database(tmp_path / "metadata.sqlite3", StorageSettings(data_root=tmp_path)) as database:
        async with transaction(database.sessions) as session:
            session.add(_thread("thread-root"))
        repository = ThreadUsageRepository(database.sessions)
        empty = await repository.snapshot(thread_id="thread-root")
        assert empty.first_observed_at is None
        assert "No recorded usage yet." in thread_usage_text(empty)
        assert "not proven zero" in thread_usage_text(empty)
        assert "not proven zero" in thread_usage_text(empty, details=True)
        for batch in range(3):
            await repository.append(
                thread_id="thread-root",
                records=tuple(
                    _model(index, run=f"run-{index}").model_copy(update={"model_name": f"model-{index}"})
                    for index in range(batch * 100, (batch + 1) * 100)
                ),
            )
        snapshot = await repository.snapshot(thread_id="thread-root")
        assert snapshot.combined.model_requests == 300
        assert len(snapshot.models) == 32
        assert snapshot.other_models.model_requests == 268
        assert len(snapshot.recent_runs) == 32
        assert snapshot.recent_runs[0].run_id == "run-299"
        assert snapshot.other_runs.model_requests == 268
        assert (
            sum(run.totals.model_requests for run in snapshot.recent_runs) + snapshot.other_runs.model_requests == 300
        )
        # A Run can reappear after many other Runs. Its recent total must include
        # its earlier facts, not just the contribution that made it recent again.
        await repository.append(thread_id="thread-root", records=(_model(300, run="run-0"),))
        repeated = await repository.snapshot(thread_id="thread-root")
        assert repeated.recent_runs[0].run_id == "run-0"
        assert repeated.recent_runs[0].totals.model_requests == 2
        assert len(repeated.recent_runs) == 32
        assert repeated.other_runs.model_requests == 268
        assert repeated.combined.model_requests == 301


async def test_startup_automatically_upgrades_populated_previous_revision_and_is_repeatable(tmp_path: Path) -> None:
    path = tmp_path / "metadata.sqlite3"
    migrator = DatabaseMigrator(path)
    migrator._run(lambda config: command.upgrade(config, "9ad1ce20a90f"), write=True)
    engine = create_engine(f"sqlite:///{path}")
    try:
        with engine.begin() as connection:
            connection.execute(
                Table("thread", MetaData(), autoload_with=connection)
                .insert()
                .values(
                    thread_id="thread-existing",
                    title="Keep this",
                    archived=False,
                    metadata_version=1,
                    created_at=_NOW,
                    updated_at=_NOW,
                    initial_state_schema_version="1",
                    initial_state_digest="a" * 64,
                )
            )
    finally:
        engine.dispose()
    for _ in range(2):
        async with open_database(path, StorageSettings(data_root=tmp_path)) as database:
            async with transaction(database.sessions) as session:
                assert await session.scalar(select(ThreadRecord.title)) == "Keep this"
            repository = ThreadUsageRepository(database.sessions)
            await repository.append(thread_id="thread-existing", records=(_model(0),))
            assert (await repository.snapshot(thread_id="thread-existing")).combined.model_requests == 1
    migrator.verify_current()


@pytest.mark.usefixtures("migrated_databases")
async def test_usage_projection_survives_other_writers(tmp_path):
    settings = StorageSettings(data_root=tmp_path)
    async with open_database(tmp_path / "metadata.sqlite3", settings) as database:
        async with transaction(database.sessions) as session:
            session.add(_thread("thread-root"))
        reader = ThreadUsageRepository(database.sessions)
        writer = ThreadUsageRepository(database.sessions)
        await writer.append(thread_id="thread-root", records=(_model(0),))
        first = await reader.snapshot(thread_id="thread-root")
        assert await reader.snapshot(thread_id="thread-root") == first
        await writer.append(thread_id="thread-root", records=(_model(1),))
        assert (await reader.snapshot(thread_id="thread-root")).combined.model_requests == 2
        await writer.append(thread_id="thread-root", records=(_model(0, run="run-new"),))
        current = await reader.snapshot(thread_id="thread-root")
        assert current.combined.model_requests == 3
        assert current == await ThreadUsageRepository(database.sessions).snapshot(thread_id="thread-root")


@pytest.mark.usefixtures("migrated_databases")
async def test_legacy_and_auxiliary_records_reaggregate_without_repricing_or_context_pollution(tmp_path: Path) -> None:
    import json

    from a13n_harness_ui.storage.models import ThreadUsageRecord

    settings = StorageSettings(data_root=tmp_path)
    async with open_database(tmp_path / "metadata.sqlite3", settings) as database:
        legacy = _model(0).model_dump(mode="json")
        for field in (
            "call_id",
            "usage_status",
            "source",
            "tool_id",
            "tool_call_id",
            "pricing_status",
            "cost_source",
            "pricing_revision",
            "pricing_rule_id",
        ):
            legacy.pop(field, None)
        async with transaction(database.sessions) as session:
            session.add(_thread("thread-root"))
            await session.flush()
            session.add(
                ThreadUsageRecord(
                    root_thread_id="thread-root",
                    origin_thread_id="thread-root",
                    record_id=legacy["record_id"],
                    run_id=legacy["run_id"],
                    descendant=False,
                    payload_json=json.dumps(legacy),
                    observed_at=_NOW,
                )
            )
        repository = ThreadUsageRepository(database.sessions)
        assert await repository.latest_root_request(thread_id="thread-root") == ModelUsageRecord.model_validate(legacy)
        primary = _model(1, cost=Decimal("0.1")).model_copy(update={"model_name": "switched-model"})
        media = _model(2, cost=Decimal("0.2")).model_copy(
            update={
                "source": "files.media_understanding",
                "tool_id": "filesystem.view",
                "model_name": "media-model",
            }
        )
        child_media = _model(3, run="run-child", child=True, cost=Decimal("0.3")).model_copy(
            update={
                "source": "files.media_understanding",
                "model_name": "media-model",
            }
        )
        records = (primary, media, child_media, _receipt(cost=None, currency=None))
        await repository.append(thread_id="thread-root", records=records)
        await repository.append(thread_id="thread-root", records=records)
        # Old reports and new terminal reconciliation agree after additive defaults.
        await repository.append(thread_id="thread-root", records=(ModelUsageRecord.model_validate(legacy),))
        view = await repository.snapshot(thread_id="thread-root")
        assert view.combined.model_requests == 4
        assert view.combined.model_cost_usd == Decimal("0.6")
        assert view.combined.unknown_model_costs == 1
        assert view.combined.unknown_provider_costs == 1
        assert dict(view.combined.tokens)["input_tokens"] == 400
        model = next(row for row in view.model_scopes if row.name == "test-provider/media-model")
        assert model.root.model_cost_usd == Decimal("0.2")
        assert model.descendants.model_cost_usd == Decimal("0.3")
        assert model.combined.model_cost_usd == Decimal("0.5")
        assert sum(group.totals.model_requests for group in view.groups) == 4
        assert await repository.latest_root_request(thread_id="thread-root") == primary
        fresh = ThreadUsageRepository(database.sessions)
        assert await fresh.snapshot(thread_id="thread-root") == view
        assert "media-model" in thread_usage_text(view)
        assert "Media understanding · view" in thread_usage_text(view, details=True)


@pytest.mark.usefixtures("migrated_databases")
async def test_auxiliary_group_overflow_preserves_all_scope_totals(tmp_path: Path) -> None:
    settings = StorageSettings(data_root=tmp_path)
    async with open_database(tmp_path / "metadata.sqlite3", settings) as database:
        async with transaction(database.sessions) as session:
            session.add(_thread("thread-root"))
        repository = ThreadUsageRepository(database.sessions)
        records = tuple(
            _model(index, child=index % 2 == 1).model_copy(
                update={
                    "model_name": f"model-{index}",
                    "source": "files.media_understanding",
                    "agent_instance_id": f"agent-{index}",
                }
            )
            for index in range(140)
        )
        for start in range(0, len(records), 128):
            await repository.append(thread_id="thread-root", records=records[start : start + 128])
        view = await repository.snapshot(thread_id="thread-root")
        assert len(view.models) == 32
        assert len(view.model_scopes) == 33
        assert len(view.groups) == 128
        assert view.other_groups is not None and view.other_groups.model_requests == 12
        assert sum(row.root.model_requests for row in view.model_scopes) == 70
        assert sum(row.descendants.model_requests for row in view.model_scopes) == 70
        assert view.combined.model_requests == 140
        assert await repository.latest_root_request(thread_id="thread-root") is None


@pytest.mark.usefixtures("migrated_databases")
@pytest.mark.parametrize("call_id", [None, "call_dispatch"])
async def test_current_usage_identity_survives_transport_live_and_storage(tmp_path, call_id):
    from a13n_harness_ui.live import LiveEvent, model_usage
    from a13n_stream_protocol import HarnessAguiObserver

    record = _model(0).model_copy(update={"call_id": call_id})
    raw = record.model_dump(mode="json")
    report = _report(record)
    extension = report.event.model_copy(
        update={"schema_version": "1", "payload": {**report.event.payload, "records": [raw]}}
    )
    report = replace(report, event=extension)
    transport = HarnessAguiObserver().observe(report)
    assert len(transport) == 1
    wire = transport[0].model_dump(mode="json")
    assert wire["value"]["event"]["schema_version"] == "1"
    assert wire["value"]["event"]["payload"]["records"] == [raw]
    live = LiveEvent(
        epoch="epoch",
        sequence=1,
        run_kind="root",
        root_thread_id="thread-root",
        thread_id="thread-root",
        run_id="run-root",
        event_type="CUSTOM",
        payload=wire,
        payload_omitted=False,
    )
    assert model_usage(live) == (record,)
    settings = StorageSettings(data_root=tmp_path)
    async with open_database(tmp_path / "metadata.sqlite3", settings) as database:
        async with transaction(database.sessions) as session:
            session.add(_thread("thread-root"))
        repository = ThreadUsageRepository(database.sessions)
        await repository.observe(thread_id="thread-root", item=report)
        assert await repository.latest_root_request(thread_id="thread-root") == record


@pytest.mark.usefixtures("migrated_databases")
async def test_usage_without_call_id_survives_transport_live_and_storage(tmp_path):
    from a13n_harness_ui.live import LiveEvent, model_usage
    from a13n_stream_protocol import HarnessAguiObserver

    record = _model(0).model_copy(update={"call_id": None})
    raw = record.model_dump(mode="json")
    raw.pop("call_id")
    report = _report(record)
    extension = report.event.model_copy(
        update={
            "schema_version": "1",
            "payload": {**report.event.payload, "records": [raw]},
        }
    )
    report = replace(report, event=extension)
    assert HarnessAguiObserver().observe(report)
    live = LiveEvent(
        epoch="epoch",
        sequence=1,
        run_kind="root",
        root_thread_id="thread-root",
        thread_id="thread-root",
        run_id="run-root",
        event_type="CUSTOM",
        payload={"value": {"event": extension.model_dump(mode="json")}},
        payload_omitted=False,
    )
    assert model_usage(live) == (record,)
    settings = StorageSettings(data_root=tmp_path)
    async with open_database(tmp_path / "metadata.sqlite3", settings) as database:
        async with transaction(database.sessions) as session:
            session.add(_thread("thread-root"))
        repository = ThreadUsageRepository(database.sessions)
        await repository.observe(thread_id="thread-root", item=report)
        assert await repository.latest_root_request(thread_id="thread-root") == record
        assert (await repository.snapshot(thread_id="thread-root")).combined.model_requests == 1


def _snapshot(*records, sequence=1, usage_id="usage-scope", thread_id="thr_root"):
    first = records[0]
    return UsageSnapshot(
        usage_id=usage_id,
        thread_id=thread_id,
        run_id=first.run_id,
        agent_instance_id=first.agent_instance_id,
        parent_agent_instance_id=first.parent_agent_instance_id,
        delegation_id=first.delegation_id,
        sequence=sequence,
        records=records,
    )


def test_usage_cache_evicts_cold_rows_and_skips_oversized_replacements():
    from a13n_harness_ui.storage.usage import _StoredSnapshot, _UsageRowCache

    def payload(scope, *records, sequence=1):
        snapshot = _snapshot(*records, usage_id=scope, sequence=sequence)
        return _StoredSnapshot(snapshot=snapshot, observed_through=_NOW).model_dump_json()

    first_json, second_json, third_json = (payload(f"scope-{i}", _model(i)) for i in range(3))
    sizing = _UsageRowCache()
    decoded_budget = sum(sizing.decode(i, raw).retained_bytes for i, raw in enumerate((first_json, second_json)))
    cache = _UsageRowCache(max_bytes=decoded_budget)
    first = cache.decode(1, first_json)
    assert first.digest == sha256(first_json.encode()).digest()
    cache.decode(2, second_json)
    assert cache._bytes == decoded_budget
    assert cache.decode(1, first_json) is first
    third = cache.decode(3, third_json)
    assert tuple(cache._rows) == (1, 3)
    assert cache._bytes == first.retained_bytes + third.retained_bytes <= decoded_budget

    # The oversized replacement leaves only the unrelated hot scope resident.
    large = payload("scope-0", *(_model(i) for i in range(25)), sequence=2)
    decoded = cache.decode(1, large)
    assert len(decoded.records) == 25
    assert decoded.retained_bytes > decoded_budget
    assert tuple(cache._rows) == (3,)
    assert cache._bytes == third.retained_bytes
    assert cache.decode(3, third_json) is third


def _ledger_payload(records, *, through=_NOW):
    return json.dumps(
        {
            "kind": "snapshot",
            "observed_through": through.isoformat(),
            "snapshot": {"sequence": 1, "records": [record.model_dump(mode="json") for record in records]},
        }
    )


@pytest.mark.parametrize("seed", [7, 31, 95])
def test_packed_views_match_ordered_ledger_winners(seed) -> None:
    from a13n_harness_ui.storage.usage import _build_usage_snapshot, _latest_root_from_rows, _UsageRowCache
    from a13n_harness_ui.storage.usage_index import unpack_usage_row

    random = Random(seed)
    ids = [f"observation-{index}" for index in range(42)]
    raw_rows = []
    for sequence in range(1, 15):
        records = []
        for index in range(14):
            run = random.choice(["r1", "r2", "r3"])
            key = random.choice(ids)
            if index % 4 == 0:
                currency = random.choice(["EUR", "JPY", None])
                record = _receipt(run=run, currency=currency, cost=Decimal("0.2") if currency else None).model_copy(
                    update={"record_id": key}
                )
            else:
                record = _model(index, run=run).model_copy(
                    update={
                        "record_id": key,
                        "source": random.choice(["agent", "acp", "tool"]),
                        "model_id": random.choice([None, "recipe-a", "recipe-b"]),
                        "usage_status": random.choice(["complete", "partial", "unavailable"]),
                        "request_usage": BoundedRequestUsage(
                            input_tokens=index,
                            output_tokens=index + 1,
                            cache_read_tokens=index % 3,
                            cache_write_tokens=index % 2,
                            input_audio_tokens=index + 2,
                            output_audio_tokens=index + 3,
                            cache_audio_read_tokens=index % 4,
                            cost=random.choice([None, Decimal("0"), Decimal("0.0375")]),
                            details={"cached_read_tokens": 0} if index % 3 == 0 else {},
                        ),
                    }
                )
            records.append(record)
        random.shuffle(records)
        observed = _NOW + timedelta(seconds=random.randrange(60))
        through = observed + timedelta(seconds=random.randrange(30))
        raw_rows.append((sequence, sequence % 3 == 1, _ledger_payload(records, through=through), observed))

    # Reference traversal uses complete typed records, independent of the cache.
    family = {}
    root_only = {}
    winner_rows = []
    for sequence, child, payload, observed in raw_rows:
        _, through, records = unpack_usage_row(payload)
        winners = []
        for record in records:
            if not child:
                root_only.setdefault(record.record_id, record)
            if record.record_id not in family:
                family[record.record_id] = (child, record, observed, through)
                winners.append(record)
        if winners:
            winner_rows.append((sequence, child, _ledger_payload(winners, through=through), observed))

    cache = _UsageRowCache()
    recipes = [("recipe-a", "display-key", "provider:route"), ("recipe-b", None, None)]
    identities = {"display-key": ("Current display name", "provider:route")}
    reference = _build_usage_snapshot("root", winner_rows, recipes, identities, _UsageRowCache(0))
    assert _build_usage_snapshot("root", raw_rows, recipes, identities, cache) == reference
    assert _build_usage_snapshot("root", raw_rows, recipes, identities, cache) == reference
    assert reference.first_observed_at == min(observed for _, _, observed, _ in family.values())
    assert reference.observed_through == max(through for _, _, _, through in family.values())
    assert any(model.display_name == "Current display name" for model in reference.model_scopes)
    changed = _build_usage_snapshot("root", raw_rows, recipes, {"display-key": ("Renamed", "new:route")}, cache)
    assert any(model.display_name == "Renamed" for model in changed.model_scopes)
    assert changed.combined == reference.combined

    for scope, totals in ((False, reference.root), (True, reference.descendants), (None, reference.combined)):
        records = [record for child, record, _, _ in family.values() if scope is None or child == scope]
        models = [record for record in records if isinstance(record, ModelUsageRecord)]
        receipts = [record for record in records if isinstance(record, ProviderUsageRecord)]
        assert (totals.model_requests, totals.provider_receipts) == (len(models), len(receipts))
        assert all(
            count == sum(getattr(record.request_usage, key) for record in models) for key, count in totals.tokens
        )
        assert totals.model_cost_usd == sum(record.request_usage.cost or Decimal(0) for record in models)
        assert totals.unknown_model_costs == sum(record.request_usage.cost is None for record in models)
        assert dict(totals.provider_costs) == {
            currency: sum(record.usage.cost for record in receipts if record.usage.currency == currency)
            for currency in {record.usage.currency for record in receipts} - {None}
        }

    root_rows = [(sequence, payload) for sequence, child, payload, _ in raw_rows if not child]
    for run_id in (None, "r1", "r2", "r3", "absent"):
        candidates = [
            record
            for record in root_only.values()
            if isinstance(record, ModelUsageRecord)
            and record.source == "agent"
            and record.usage_status != "unavailable"
            and (run_id is None or record.run_id == run_id)
        ]
        assert _latest_root_from_rows(root_rows, run_id=run_id, row_cache=cache) == next(
            iter(reversed(candidates)), None
        )


def test_packed_view_retains_currency_reported_name_and_explicit_zero_limits() -> None:
    from a13n_harness_ui.storage.usage import _build_usage_snapshot, _UsageRowCache

    # Pydantic validates currency codes, but the projection must impose its own
    # per-bucket display bound in ledger order, not alphabetical order.
    currencies = [f"X{chr(90 - i // 26)}{chr(90 - i % 26)}" for i in range(34)]
    records = [
        _receipt(cost=Decimal("0"), currency=currency).model_copy(update={"record_id": f"receipt-{i}"})
        for i, currency in enumerate(currencies)
    ]
    for i in range(36):
        details = {"cached_read_tokens": 0} if i % 2 == 0 else {"cached_write_tokens": 0}
        records.append(
            _model(i).model_copy(
                update={
                    "source": "acp",
                    "model_id": "recipe",
                    "model_name": f"reported-{100 - i}",
                    "request_usage": BoundedRequestUsage(cost=Decimal("0"), details=details),
                }
            )
        )
    view = _build_usage_snapshot("root", [(1, False, _ledger_payload(records), _NOW)], [], None, _UsageRowCache())
    assert view.combined.model_cost_usd == 0
    assert view.combined.unknown_model_costs == 0
    assert (view.combined.unknown_cache_reads, view.combined.unknown_cache_writes) == (18, 18)
    assert view.combined.provider_costs == tuple((currency, Decimal(0)) for currency in sorted(currencies[:32]))
    assert view.combined.omitted_currency_receipts == 2
    assert view.groups[0].reported_models == tuple(sorted(f"reported-{100 - i}" for i in range(32)))


@pytest.mark.usefixtures("migrated_databases")
async def test_earlier_scope_can_claim_an_id_and_root_context_ignores_child_winners(tmp_path) -> None:
    async with open_database(tmp_path / "metadata.sqlite3", StorageSettings(data_root=tmp_path)) as database:
        async with transaction(database.sessions) as session:
            session.add(_thread("thr_root"))
            await session.flush()
            session.add(_thread("thr_child", "thr_root"))
        repository = ThreadUsageRepository(database.sessions)
        child = _model(5, child=True, cost=Decimal("1"))
        await repository.save(thread_id="thr_child", snapshot=_snapshot(child, thread_id="thr_child"))
        first = _model(1).model_copy(update={"source": "tool"})
        await repository.save(thread_id="thr_root", snapshot=_snapshot(first, usage_id="early"))
        earlier = _model(4, cost=Decimal("2"))
        visible = _model(5, cost=Decimal("3"))  # Same ID as the descendant; root-only selection still sees it.
        await repository.save(thread_id="thr_root", snapshot=_snapshot(earlier, visible, usage_id="later"))
        assert await repository.latest_root_request(thread_id="thr_root", run_id="run-root") == visible
        before = await repository.snapshot(thread_id="thr_root")
        assert before.combined.model_cost_usd == Decimal("3")  # Descendant owns visible's global ID.
        claimed = earlier.model_copy(update={"request_usage": BoundedRequestUsage(cost=Decimal("4"))})
        await repository.save(thread_id="thr_root", snapshot=_snapshot(first, claimed, usage_id="early", sequence=2))
        after = await repository.snapshot(thread_id="thr_root")
        assert after.combined.model_requests == before.combined.model_requests == 3
        assert after.combined.model_cost_usd == Decimal("5")
        assert await repository.latest_root_request(thread_id="thr_root") == visible


def test_latest_candidate_shadowing_falls_back_before_run_and_source_filtering(monkeypatch) -> None:
    from a13n_harness_ui.storage import usage as usage_module

    zero = _model(1).model_copy(update={"request_usage": BoundedRequestUsage(cost=Decimal("0"))})
    raw_zero = zero.model_dump(mode="json")
    raw_zero.pop("source")
    shadowed = _model(2)
    blocker = _model(0, run="other").model_copy(update={"record_id": shadowed.record_id, "source": "tool"})
    valid = _model(3).model_copy(update={"usage_status": "partial"})
    unavailable = _model(4).model_copy(update={"usage_status": "unavailable"})
    older = json.dumps(raw_zero)
    scope = _ledger_payload([valid, unavailable, shadowed])
    rows = [(1, older), (2, blocker.model_dump_json()), (3, scope)]
    cache = usage_module._UsageRowCache()
    assert usage_module._latest_root_from_rows(rows[:1], run_id=None, row_cache=cache) == zero
    assert usage_module._latest_root_from_rows(rows, run_id="run-root", row_cache=cache) == valid
    decoded = []
    unpack = usage_module.unpack_usage_row

    def observe(payload):
        decoded.append(payload)
        return unpack(payload)

    monkeypatch.setattr(usage_module, "unpack_usage_row", observe)
    assert usage_module._latest_root_from_rows(rows, run_id=None, row_cache=cache) == valid
    assert decoded == [scope]  # On a warm read only the shadowed row needs a canonical replay.
    assert usage_module._latest_root_from_rows(rows, run_id="other", row_cache=cache) is None


@pytest.mark.usefixtures("migrated_databases")
@pytest.mark.parametrize("new_already_cached", [False, True])
async def test_old_same_revision_decode_cannot_displace_new_content(tmp_path, monkeypatch, new_already_cached):
    import threading

    from a13n_harness_ui.storage import usage as usage_module
    from a13n_harness_ui.storage.models import ThreadUsageRecord
    from anyio import Event, create_task_group, fail_after, from_thread
    from sqlalchemy import update

    path = tmp_path / "metadata.sqlite3"
    settings = StorageSettings(data_root=tmp_path)
    older = _model(0)
    newer = older.model_copy(update={"request_usage": BoundedRequestUsage(input_tokens=765)})
    old_payload, new_payload = older.model_dump_json(), newer.model_dump_json()
    entered, released = Event(), threading.Event()
    original = usage_module._pack_usage_row
    first_read = []

    def pause_old(digest, payload):
        if payload == old_payload:
            from_thread.run_sync(entered.set)
            assert released.wait(5)
        return original(digest, payload)

    async with open_database(path, settings) as writer_db, open_database(path, settings) as reader_db:
        writer, reader = ThreadUsageRepository(writer_db.sessions), ThreadUsageRepository(reader_db.sessions)
        async with transaction(writer_db.sessions) as session:
            session.add(_thread("thr_root"))
        await writer.append(thread_id="thr_root", records=(newer if new_already_cached else older,))

        async def overwrite(payload):
            # An earlier App changes the exact JSON without a new ledger/envelope sequence.
            async with transaction(writer_db.sessions) as session:
                await session.execute(update(ThreadUsageRecord).values(payload_json=payload))

        if new_already_cached:
            assert await reader.latest_root_request(thread_id="thr_root") == newer
            await overwrite(old_payload)
        monkeypatch.setattr(usage_module, "_pack_usage_row", pause_old)

        async def read_old():
            first_read.append(await reader.latest_root_request(thread_id="thr_root"))

        async with create_task_group() as tasks:
            tasks.start_soon(read_old)
            try:
                with fail_after(3):
                    await entered.wait()
                    await overwrite(new_payload)
                    assert await reader.latest_root_request(thread_id="thr_root") == newer
                    [new_entry] = reader._row_cache._rows.values()
            finally:
                released.set()
        assert first_read == [older]  # Each read still returns its own pinned content.
        assert next(iter(reader._row_cache._rows.values())) is new_entry
        assert new_entry.value.digest == sha256(new_payload.encode()).digest()
        assert not reader._row_cache._pending
        assert dict((await reader.snapshot(thread_id="thr_root")).root.tokens)["input_tokens"] == 765


@pytest.mark.usefixtures("migrated_databases")
@pytest.mark.parametrize("publish_new_first", [False, True])
async def test_old_pinned_read_reaching_cache_late_does_not_cancel_new_fill(tmp_path, monkeypatch, publish_new_first):
    import threading

    from a13n_harness_ui.storage import usage as usage_module
    from a13n_harness_ui.storage.models import ThreadUsageRecord
    from anyio import Event, create_task_group, fail_after, from_thread
    from sqlalchemy import update

    path = tmp_path / "metadata.sqlite3"
    settings = StorageSettings(data_root=tmp_path)
    old = _model(0)
    new = old.model_copy(update={"request_usage": BoundedRequestUsage(input_tokens=810)})
    old_payload, new_payload = old.model_dump_json(), new.model_dump_json()
    old_pinned, old_done, new_packing = Event(), Event(), Event()
    resume_old, resume_new = threading.Event(), threading.Event()
    answers = {}
    original_latest, original_pack = usage_module._latest_root_from_rows, usage_module._pack_usage_row

    def wait_before_old_cache_access(rows, **kwargs):
        if rows[0][1] == old_payload:
            from_thread.run_sync(old_pinned.set)
            assert resume_old.wait(5)
        return original_latest(rows, **kwargs)

    def pause_new_pack(digest, payload):
        if payload == new_payload:
            from_thread.run_sync(new_packing.set)
            assert resume_new.wait(5)
        return original_pack(digest, payload)

    async with open_database(path, settings) as writer_db, open_database(path, settings) as reader_db:
        writer, reader = ThreadUsageRepository(writer_db.sessions), ThreadUsageRepository(reader_db.sessions)
        async with transaction(writer_db.sessions) as session:
            session.add(_thread("thr_root"))
        await writer.append(thread_id="thr_root", records=(old,))
        assert await reader.latest_root_request(thread_id="thr_root") == old
        monkeypatch.setattr(usage_module, "_latest_root_from_rows", wait_before_old_cache_access)
        monkeypatch.setattr(usage_module, "_pack_usage_row", pause_new_pack)

        async def read(label):
            answers[label] = await reader.latest_root_request(thread_id="thr_root")
            if label == "old":
                old_done.set()

        async with create_task_group() as tasks:
            tasks.start_soon(read, "old")
            try:
                with fail_after(3):
                    await old_pinned.wait()
                    async with transaction(writer_db.sessions) as session:
                        await session.execute(update(ThreadUsageRecord).values(payload_json=new_payload))
                    if publish_new_first:
                        resume_new.set()
                        await read("new")
                        resume_old.set()
                    else:
                        tasks.start_soon(read, "new")
                        await new_packing.wait()
                        resume_old.set()
                        await old_done.wait()  # Old content is still a hit while the new content is being packed.
            finally:
                resume_old.set()
                resume_new.set()
        assert answers == {"old": old, "new": new}
        assert next(iter(reader._row_cache._rows.values())).value.digest == sha256(new_payload.encode()).digest()
        assert not reader._row_cache._pending


@pytest.mark.usefixtures("migrated_databases")
async def test_context_uses_the_latest_metered_root_request(tmp_path):
    first, retry = _model(1), _model(3)

    def failed(index):
        return _model(index).model_copy(
            update={
                "outcome": "failed",
                "response_state": "unavailable",
                "usage_status": "unavailable",
                "request_usage": BoundedRequestUsage(),
            }
        )

    zero = _model(4).model_copy(update={"request_usage": BoundedRequestUsage(cost=Decimal("0"))})
    records = []
    async with open_database(tmp_path / "metadata.sqlite3", StorageSettings(data_root=tmp_path)) as database:
        async with transaction(database.sessions) as session:
            session.add(_thread("thr_root"))
        repository = ThreadUsageRepository(database.sessions)
        for record, expected in ((failed(0), None), (first, first), (failed(2), first), (retry, retry), (zero, zero)):
            records.append(record)
            await repository.save(thread_id="thr_root", snapshot=_snapshot(*records, sequence=len(records)))
            assert await repository.latest_root_request(thread_id="thr_root") == expected
        assert (await repository.snapshot(thread_id="thr_root")).combined.model_requests == len(records)


@pytest.mark.usefixtures("migrated_databases")
async def test_latest_snapshots_replace_in_place_and_are_visible_to_another_engine(tmp_path):
    from a13n_harness import StateError
    from a13n_harness_ui.storage.models import ThreadUsageRecord
    from sqlalchemy import func

    path = tmp_path / "metadata.sqlite3"
    settings = StorageSettings(data_root=tmp_path)
    async with open_database(path, settings) as first_db, open_database(path, settings) as second_db:
        async with transaction(first_db.sessions) as session:
            session.add(_thread("thr_root"))
        writer, reader = ThreadUsageRepository(first_db.sessions), ThreadUsageRepository(second_db.sessions)
        first = _snapshot(_model(0, cost=Decimal("0.1")), _receipt())
        await writer.save(thread_id="thr_root", snapshot=first)
        first_view = await reader.snapshot(thread_id="thr_root")
        assert first_view.combined.model_requests == 1
        first_read = await reader.latest_root_request(thread_id="thr_root")
        assert first_read is not None
        previous_record = ref(first_read)
        del first_read
        updated_record = first.records[0].model_copy(
            update={
                "request_usage": BoundedRequestUsage(input_tokens=300, cost=Decimal("0.3")),
            }
        )
        latest = first.model_copy(update={"sequence": 2, "records": (updated_record, first.records[1])})
        await writer.save(thread_id="thr_root", snapshot=latest)
        await writer.save(thread_id="thr_root", snapshot=first)
        await reader.save(thread_id="thr_root", snapshot=latest)
        latest_view = await reader.snapshot(thread_id="thr_root")
        assert previous_record() is None
        assert latest_view.first_observed_at == first_view.first_observed_at
        assert latest_view.observed_through > first_view.observed_through
        totals = latest_view.combined
        assert totals.model_requests == 1 and dict(totals.tokens)["input_tokens"] == 300
        assert totals.model_cost_usd == Decimal("0.3")
        assert totals.provider_costs == (("EUR", Decimal("0.2")),)
        assert await reader.latest_root_request(thread_id="thr_root") == updated_record
        with pytest.raises(StateError, match="conflicting"):
            await writer.save(thread_id="thr_root", snapshot=latest.model_copy(update={"tool_calls": 1}))
        async with transaction(first_db.sessions) as session:
            assert await session.scalar(select(func.count()).select_from(ThreadUsageRecord)) == 1


@pytest.mark.usefixtures("migrated_databases")
@pytest.mark.parametrize("cancel", [False, True])
async def test_snapshot_preparation_leaves_writers_free_and_cancels_before_admission(tmp_path, monkeypatch, cancel):
    import threading

    from a13n_harness_ui.storage import usage as usage_module
    from a13n_harness_ui.storage.push import PushRepository
    from anyio import CancelScope, Event, create_task_group, fail_after, from_thread

    async with open_database(tmp_path / "metadata.sqlite3", StorageSettings(data_root=tmp_path)) as database:
        async with transaction(database.sessions) as session:
            session.add(_thread("thr_root"))
            session.add(_thread("thr_other"))
        repository = ThreadUsageRepository(database.sessions)
        push = PushRepository(database.sessions)
        key = await push.private_key()
        await repository.save(thread_id="thr_root", snapshot=_snapshot(_model(0)))
        loop_thread = threading.get_ident()
        entered, finished = Event(), Event()
        release = threading.Event()
        original = usage_module._prepare_snapshot_write
        scope = CancelScope()

        def prepare(snapshot, previous_payload):
            # A misplaced inline call fails immediately instead of blocking the test loop.
            assert threading.get_ident() != loop_thread
            assert previous_payload is not None
            from_thread.run_sync(entered.set)
            assert release.wait(5)
            return original(snapshot, previous_payload)

        async def save():
            with scope:
                await repository.save(thread_id="thr_root", snapshot=_snapshot(_model(0), _model(1), sequence=2))
            finished.set()

        monkeypatch.setattr(usage_module, "_prepare_snapshot_write", prepare)
        async with create_task_group() as tasks:
            tasks.start_soon(save)
            try:
                with fail_after(2):
                    await entered.wait()
                    # An unrelated Star must complete before ledger preparation finishes.
                    assert not database.sessions.write_lock.locked()
                    assert await push.private_key() == key
                    async with transaction(database.sessions) as session:
                        other = await session.get(ThreadRecord, "thr_other")
                        assert other is not None
                        other.starred = True
                    if cancel:
                        scope.cancel()
                    assert not finished.is_set()
            finally:
                release.set()
            with fail_after(2):
                await finished.wait()
        assert (await repository.snapshot(thread_id="thr_root")).combined.model_requests == (1 if cancel else 2)
        async with transaction(database.sessions) as session:
            assert (await session.get(ThreadRecord, "thr_other")).starred


@pytest.mark.usefixtures("migrated_databases")
@pytest.mark.parametrize("populated", [False, True])
async def test_prepared_snapshot_rechecks_an_independent_writer_without_losing_usage(tmp_path, monkeypatch, populated):
    import threading

    from a13n_harness_ui.storage import usage as usage_module
    from anyio import Event, create_task_group, fail_after, from_thread

    path = tmp_path / "metadata.sqlite3"
    settings = StorageSettings(data_root=tmp_path)
    async with open_database(path, settings) as first, open_database(path, settings) as second:
        async with transaction(first.sessions) as session:
            session.add(_thread("thr_root"))
        writer, other = ThreadUsageRepository(first.sessions), ThreadUsageRepository(second.sessions)
        if populated:
            await writer.save(thread_id="thr_root", snapshot=_snapshot(_model(0)))
        entered = Event()
        release = threading.Event()
        original = usage_module._prepare_snapshot_write
        preparations = 0

        def prepare(snapshot, previous_payload):
            nonlocal preparations
            if snapshot.sequence == 2:
                preparations += 1
                if preparations == 1:
                    from_thread.run_sync(entered.set)
                    assert release.wait(5)
            return original(snapshot, previous_payload)

        async def save():
            await writer.save(thread_id="thr_root", snapshot=_snapshot(_model(0), _model(1), sequence=2))

        monkeypatch.setattr(usage_module, "_prepare_snapshot_write", prepare)
        async with create_task_group() as tasks:
            tasks.start_soon(save)
            try:
                with fail_after(2):
                    await entered.wait()
                    await other.save(
                        thread_id="thr_root", snapshot=_snapshot(_model(0), _model(1), _model(2), sequence=3)
                    )
            finally:
                release.set()
        assert preparations == 2
        assert (await writer.snapshot(thread_id="thr_root")).combined.model_requests == 3


@pytest.mark.usefixtures("migrated_databases")
async def test_snapshots_and_legacy_receipts_share_one_attribution_without_losing_child_usage(tmp_path):
    settings = StorageSettings(data_root=tmp_path)
    async with open_database(tmp_path / "metadata.sqlite3", settings) as database:
        async with transaction(database.sessions) as session:
            session.add(_thread("thr_root"))
            await session.flush()
            session.add(_thread("thr_child", "thr_root"))
        repository = ThreadUsageRepository(database.sessions)
        await repository.append(thread_id="thr_root", records=(_model(0, run="legacy"), _receipt()))
        await repository.save(thread_id="thr_root", snapshot=_snapshot(_model(0), _receipt()))
        child = _snapshot(_model(0, run="child"), _receipt(run="child"), usage_id="usage-child", thread_id="thr_child")
        await repository.save(thread_id="thr_child", snapshot=child)
        view = await repository.snapshot(thread_id="thr_root")
        assert view.combined.model_requests == 3
        assert view.root.model_requests == 2 and view.descendants.model_requests == 1
        assert view.combined.provider_receipts == 1 and view.root.provider_receipts == 1
        assert view.descendants.provider_receipts == 0
        changed = child.model_copy(
            update={
                "sequence": 2,
                "records": (
                    child.records[0],
                    _receipt(run="child", cost=Decimal("99")),
                ),
            }
        )
        with pytest.raises(Exception, match=r"attribution|receipt"):
            await repository.save(thread_id="thr_child", snapshot=changed)


@pytest.mark.usefixtures("migrated_databases")
async def test_restore_uses_latest_accounting_without_changing_execution_history(tmp_path):
    from a13n_harness import HarnessState
    from a13n_harness.state import AgentContextStateSnapshot, CapabilityState
    from a13n_harness.usage import USAGE_CAPABILITY_ID

    settings = StorageSettings(data_root=tmp_path)
    async with open_database(tmp_path / "metadata.sqlite3", settings) as database:
        async with transaction(database.sessions) as session:
            session.add(_thread("thr_root"))
        repository = ThreadUsageRepository(database.sessions)
        first = _snapshot(_model(0))
        latest = _snapshot(_model(0), _model(1), sequence=2)
        state = HarnessState.new(
            thread_id="thr_root",
            agent_context_state=AgentContextStateSnapshot(
                entries={
                    USAGE_CAPABILITY_ID: CapabilityState(version="1", data=first.model_dump(mode="json")),
                }
            ),
        )
        await repository.save(thread_id="thr_root", snapshot=latest)
        restored = await repository.restore(thread_id="thr_root", state=state)
        assert UsageSnapshot.from_state(restored) == latest
        assert restored.message_history == state.message_history
        assert UsageSnapshot.from_state(state) == first


async def test_shipped_usage_payload_survives_upgrade_and_current_snapshot_updates(tmp_path):
    from a13n_harness_ui.storage.models import ThreadUsageRecord

    path = tmp_path / "metadata.sqlite3"
    migrator = DatabaseMigrator(path)
    migrator._run(lambda config: command.upgrade(config, "11422c5bac45"), write=True)
    # Literal pre-snapshot payload: never normalize it through today's models before storage.
    raw = (
        '{"kind":"model","record_id":"old-fact","run_id":"old-run",'
        '"response_ordinal":0,"agent_instance_id":"old-agent","response_state":"complete",'
        '"response_timestamp":"2026-09-07T00:00:00Z",'
        '"request_usage":{"input_tokens":7,"output_tokens":2,"cost":"0.125"}}'
    )
    engine = create_engine(f"sqlite:///{path}")
    try:
        with engine.begin() as connection:
            connection.execute(
                Table("thread", MetaData(), autoload_with=connection)
                .insert()
                .values(
                    thread_id="thr_root",
                    title="Retain me",
                    archived=False,
                    metadata_version=1,
                    created_at=_NOW,
                    updated_at=_NOW,
                    initial_state_schema_version="1",
                    initial_state_digest="a" * 64,
                )
            )
            connection.execute(
                Table("thread_usage", MetaData(), autoload_with=connection)
                .insert()
                .values(
                    root_thread_id="thr_root",
                    origin_thread_id="thr_root",
                    record_id="old-fact",
                    run_id="old-run",
                    descendant=False,
                    payload_json=raw,
                    observed_at=_NOW,
                )
            )
    finally:
        engine.dispose()
    for _ in range(2):
        async with open_database(path, StorageSettings(data_root=tmp_path)) as database:
            repository = ThreadUsageRepository(database.sessions)
            await repository.save(thread_id="thr_root", snapshot=_snapshot(_model(0, cost=Decimal("0.2"))))
            view = await repository.snapshot(thread_id="thr_root")
            assert view.combined.model_requests == 2
            assert view.combined.model_cost_usd == Decimal("0.325")
            async with transaction(database.sessions) as session:
                assert (
                    await session.scalar(
                        select(ThreadUsageRecord.payload_json).where(
                            ThreadUsageRecord.record_id == "old-fact",
                        )
                    )
                    == raw
                )
                assert await session.scalar(select(ThreadRecord.title)) == "Retain me"


@pytest.mark.usefixtures("migrated_databases")
async def test_projection_pins_one_read_snapshot_during_concurrent_replacement(tmp_path, monkeypatch):
    import asyncio

    path = tmp_path / "metadata.sqlite3"
    settings = StorageSettings(data_root=tmp_path)
    async with open_database(path, settings) as first_db, open_database(path, settings) as second_db:
        async with transaction(first_db.sessions) as session:
            session.add(_thread("thr_root"))
        writer, reader = ThreadUsageRepository(first_db.sessions), ThreadUsageRepository(second_db.sessions)
        await writer.save(thread_id="thr_root", snapshot=_snapshot(_model(0)))
        entered, release = asyncio.Event(), asyncio.Event()
        original = reader._root_id

        async def pause_after_first_read(session, thread_id):
            result = await original(session, thread_id)
            entered.set()
            await release.wait()
            return result

        monkeypatch.setattr(reader, "_root_id", pause_after_first_read)
        pending = asyncio.create_task(reader.snapshot(thread_id="thr_root"))
        await entered.wait()
        try:
            await writer.save(thread_id="thr_root", snapshot=_snapshot(_model(0), _model(1), sequence=2))
            latest = await reader.latest_root_request(thread_id="thr_root")
            assert latest == _model(1)
        finally:
            release.set()
        assert (await pending).combined.model_requests == 1
        assert await reader.latest_root_request(thread_id="thr_root") == latest
        assert (await reader.snapshot(thread_id="thr_root")).combined.model_requests == 2


@pytest.mark.usefixtures("migrated_databases")
async def test_usage_queries_read_saved_envelope_metadata_without_sqlite_json_extraction(tmp_path):
    import json

    settings = StorageSettings(data_root=tmp_path)
    async with open_database(tmp_path / "metadata.sqlite3", settings) as database:
        async with transaction(database.sessions) as session:
            session.add(_thread("thr_root"))
            await session.flush()
            session.add(_thread("thr_child", "thr_root"))
        repository = ThreadUsageRepository(database.sessions)
        root = _snapshot(*(_model(index) for index in range(50)))
        child = _snapshot(
            *(_model(index, run="child", child=True) for index in range(50)),
            usage_id="usage-child",
            thread_id="thr_child",
        )
        await repository.save(thread_id="thr_root", snapshot=root)
        await repository.save(thread_id="thr_child", snapshot=child)
        envelope_reads = 0

        def json_extract(payload, path):
            nonlocal envelope_reads
            if path == "$.observed_through":
                envelope_reads += 1
            value = json.loads(payload)
            for key in path.removeprefix("$.").split("."):
                value = value.get(key) if isinstance(value, dict) else None
            return json.dumps(value) if isinstance(value, (dict, list)) else value

        # Count SQL expression evaluations, not elapsed time or SQL spelling.
        # Sequential repository calls reuse this pool connection.
        async with database.engine.connect() as connection:
            await connection.run_sync(
                lambda conn: conn.connection.dbapi_connection.create_function("json_extract", 2, json_extract)
            )
        assert await repository.latest_root_request(thread_id="thr_root") == root.records[-1]
        view = await repository.snapshot(thread_id="thr_root")
        assert view.combined.model_requests == 100
        assert view.observed_through is not None
        assert envelope_reads == 0  # The validated worker decode reads timestamp and records together.


@pytest.mark.usefixtures("migrated_databases")
async def test_repeated_receipts_do_not_rescan_family_in_write_transaction(tmp_path):
    from sqlalchemy import event

    settings = StorageSettings(data_root=tmp_path)
    async with open_database(tmp_path / "metadata.sqlite3", settings) as database:
        async with transaction(database.sessions) as session:
            session.add(_thread("thr_root"))
        repository = ThreadUsageRepository(database.sessions)
        await repository.save(thread_id="thr_root", snapshot=_snapshot(_model(0), _receipt()))
        statements = []

        def observe(conn, cursor, statement, parameters, context, executemany):
            statements.append(statement)

        event.listen(database.engine.sync_engine, "before_cursor_execute", observe)
        await repository.save(thread_id="thr_root", snapshot=_snapshot(_model(0), _model(1), _receipt(), sequence=2))
        assert not any("json_each" in statement for statement in statements)
        statements.clear()
        new_receipt = _receipt().model_copy(update={"record_id": "usage-second-receipt"})
        await repository.save(
            thread_id="thr_root", snapshot=_snapshot(_model(0), _model(1), _receipt(), new_receipt, sequence=3)
        )
        [receipt_lookup] = [statement for statement in statements if "json_each" in statement]
        assert "usage_fact" in receipt_lookup
        event.remove(database.engine.sync_engine, "before_cursor_execute", observe)
        assert (await repository.snapshot(thread_id="thr_root")).combined.provider_receipts == 2


@pytest.mark.usefixtures("migrated_databases")
@pytest.mark.parametrize("older_write", [True, False])
async def test_receipt_lookup_checks_covered_and_invalidated_scopes(tmp_path, older_write):
    from a13n_harness_ui.storage.models import ThreadUsageRecord
    from a13n_harness_ui.storage.usage import _StoredSnapshot
    from sqlalchemy import update

    async with open_database(tmp_path / "metadata.sqlite3", StorageSettings(data_root=tmp_path)) as db:
        async with transaction(db.sessions) as session:
            session.add(_thread("thr_root"))
            await session.flush()
            session.add(_thread("thr_child", "thr_root"))
        repo = ThreadUsageRepository(db.sessions)
        model, receipt = _model(0), _receipt()
        await repo.save(thread_id="thr_root", snapshot=_snapshot(model))
        revised = _snapshot(model, receipt, sequence=2)
        if older_write:
            async with transaction(db.sessions) as session:
                await session.execute(
                    update(ThreadUsageRecord).values(
                        payload_json=_StoredSnapshot(snapshot=revised, observed_through=_NOW).model_dump_json()
                    )
                )
        else:
            await repo.save(thread_id="thr_root", snapshot=revised)

        before = await repo.snapshot(thread_id="thr_root")  # Warm the packed projection before admission checks.
        child_receipt = _receipt(run="child")

        def child_usage(record):
            return _snapshot(record, usage_id="child-usage", thread_id="thr_child")

        for change in ({"cost": Decimal("1")}, {"measures": (UsageMeasure(unit="requests", quantity=Decimal(2)),)}):
            conflict = child_receipt.model_copy(update={"usage": child_receipt.usage.model_copy(update=change)})
            with pytest.raises(StoreIntegrityError, match="receipt changed"):
                await repo.save(thread_id="thr_child", snapshot=child_usage(conflict))
            assert await repo.snapshot(thread_id="thr_root") == before
        await repo.save(thread_id="thr_child", snapshot=child_usage(child_receipt))
        view = await repo.snapshot(thread_id="thr_root")
        assert view.root.provider_receipts == 1
        assert view.descendants.provider_receipts == 0


@pytest.mark.usefixtures("migrated_databases")
@pytest.mark.parametrize("failure_kind, failures", [("timeout", 1), ("busy", 2), ("locked", 3)])
async def test_reporter_retries_only_transient_failures_with_warning(
    tmp_path, monkeypatch, caplog, failures, failure_kind
):
    import sqlite3

    from a13n_harness_ui.storage import usage as usage_module
    from sqlalchemy.exc import OperationalError

    settings = StorageSettings(data_root=tmp_path)
    async with open_database(tmp_path / "metadata.sqlite3", settings) as database:
        async with transaction(database.sessions) as session:
            session.add(_thread("thr_root"))
        repository = ThreadUsageRepository(database.sessions)
        original = repository.save
        attempts, delays = [], []
        snapshot = _snapshot(_model(0))
        error = TimeoutError("storage deadline")
        if failure_kind != "timeout":
            driver_error = sqlite3.OperationalError("database unavailable")
            driver_error.sqlite_errorcode = sqlite3.SQLITE_BUSY if failure_kind == "busy" else sqlite3.SQLITE_LOCKED
            error = OperationalError("", {}, driver_error)

        async def save(*, thread_id, snapshot, configured):
            attempts.append(snapshot)
            if len(attempts) <= failures:
                raise error
            await original(thread_id=thread_id, snapshot=snapshot)

        async def backoff(delay):
            assert not database.sessions.write_lock.locked()
            delays.append(delay)

        monkeypatch.setattr(repository, "save", save)
        monkeypatch.setattr(usage_module, "sleep", backoff)
        if failures == 3:
            with pytest.raises(type(error)):
                await repository.reporter("thr_root").report(snapshot)
        else:
            await repository.reporter("thr_root").report(snapshot)
        assert attempts == [snapshot] * min(failures + 1, 3)
        assert delays == [0.1, 0.2][: min(failures, 2)]
        warnings = [r for r in caplog.records if r.message == "Usage persistence attempt timed out or was busy"]
        assert len(warnings) == failures
        assert [r.attempt for r in warnings] == list(range(1, failures + 1))
        assert all(r.usage_id == snapshot.usage_id and r.usage_sequence == snapshot.sequence for r in warnings)
        assert warnings[-1].retrying is (failures < 3)
        assert (await repository.snapshot(thread_id="thr_root")).combined.model_requests == int(failures < 3)


@pytest.mark.usefixtures("migrated_databases")
@pytest.mark.parametrize("failure_kind", ["conflict", "disk", "cancelled"])
async def test_reporter_does_not_retry_permanent_errors_or_cancellation(tmp_path, monkeypatch, failure_kind):
    import asyncio
    import sqlite3

    from sqlalchemy.exc import OperationalError

    settings = StorageSettings(data_root=tmp_path)
    async with open_database(tmp_path / "metadata.sqlite3", settings) as database:
        repository = ThreadUsageRepository(database.sessions)
        attempts = []
        error = StoreIntegrityError("conflict", code="usage_record_conflict")
        if failure_kind == "disk":
            driver_error = sqlite3.OperationalError("disk I/O error")
            driver_error.sqlite_errorcode = sqlite3.SQLITE_IOERR
            error = OperationalError("", {}, driver_error)
        elif failure_kind == "cancelled":
            error = asyncio.CancelledError()

        async def save(**kwargs):
            attempts.append(kwargs)
            raise error

        monkeypatch.setattr(repository, "save", save)
        with pytest.raises(type(error)):
            await repository.reporter("thr_root").report(_snapshot(_model(0)))
        assert len(attempts) == 1


@pytest.mark.usefixtures("migrated_databases")
async def test_harness_reporter_waits_for_writer_and_persists_once(tmp_path, caplog, monkeypatch):
    import asyncio

    import anyio
    from a13n_harness.metering import ModelUsageBinding
    from a13n_harness_ui.storage import usage as usage_module

    settings = StorageSettings(data_root=tmp_path)
    async with open_database(tmp_path / "metadata.sqlite3", settings) as database:
        async with transaction(database.sessions) as session:
            session.add(_thread("thr_root"))
        repository = ThreadUsageRepository(database.sessions)
        ledger = ModelUsageBinding.standalone(source="test").ledger
        ledger.reporter = repository.reporter("thr_root")
        ledger._append(
            _model(0).model_copy(
                update={"run_id": ledger.run_id, "agent_instance_id": ledger.instance.agent_instance_id}
            )
        )
        writer_reached = asyncio.Event()
        clock = 0.0

        def observe_transaction(sessions):
            assert anyio.current_effective_deadline() == float("inf")
            writer_reached.set()
            return transaction(sessions)

        monkeypatch.setattr(usage_module, "transaction", observe_transaction)
        monkeypatch.setattr(usage_module, "monotonic", lambda: clock)
        async with asyncio.TaskGroup() as tasks:
            async with database.sessions.write_lock:
                pending = tasks.create_task(ledger._flush(reason="model_request"))
                await asyncio.wait_for(writer_reached.wait(), timeout=5)
                assert not pending.done()
                clock = 5.1
        await ledger._flush(reason="terminal")
        assert not ledger._pending
        assert (await repository.snapshot(thread_id="thr_root")).combined.model_requests == 1
        assert "Usage persistence completed slowly" in caplog.text


@pytest.mark.usefixtures("migrated_databases")
async def test_reporter_retries_commit_with_lost_acknowledgement_without_double_counting(tmp_path, monkeypatch):
    settings = StorageSettings(data_root=tmp_path)
    async with open_database(tmp_path / "metadata.sqlite3", settings) as database:
        async with transaction(database.sessions) as session:
            session.add(_thread("thr_root"))
        repository = ThreadUsageRepository(database.sessions)
        original = repository.save
        attempts = []

        async def save(**kwargs):
            await original(**kwargs)
            attempts.append(kwargs)
            if len(attempts) == 1:
                raise TimeoutError("acknowledgement lost after commit")

        monkeypatch.setattr(repository, "save", save)
        await repository.reporter("thr_root").report(_snapshot(_model(0)))
        assert len(attempts) == 2
        assert (await repository.snapshot(thread_id="thr_root")).combined.model_requests == 1
