from __future__ import annotations

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from pathlib import Path
from random import Random
from weakref import ref

import pytest
from a13n_harness import HarnessRunResult, HarnessRunResultEvent
from a13n_harness.errors import RunError, StateError
from a13n_harness.events import HarnessEvent, HarnessExtensionEvent, UsageReportPayload
from a13n_harness.state import AgentContextStateSnapshot, CapabilityState, HarnessState
from a13n_harness.usage import (
    USAGE_CAPABILITY_ID,
    BoundedRequestUsage,
    ModelUsageRecord,
    ProviderUsage,
    ProviderUsageRecord,
    RunUsageSummary,
    UsageDelta,
    UsageDeltaReporter,
    UsageMeasure,
    UsageSnapshot,
)
from a13n_harness_ui.errors import StoreIntegrityError
from a13n_harness_ui.interactive.usage import thread_usage_text
from a13n_harness_ui.settings import StorageSettings
from a13n_harness_ui.storage.database import open_database, short_session, transaction
from a13n_harness_ui.storage.migration import DatabaseMigrator
from a13n_harness_ui.storage.models import ThreadRecord, UsageModelRecord
from a13n_harness_ui.storage.usage import ThreadUsageRepository
from alembic import command
from sqlalchemy import DateTime, MetaData, Table, bindparam, create_engine, select, text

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


def test_legacy_acp_cache_coverage_is_independent_for_reads_and_writes() -> None:
    from a13n_harness_ui.storage.usage import _Aggregation, _summarize_record

    aggregate = _Aggregation()
    record = _model(1).model_copy(update={"source": "acp"})
    aggregate.add(False, _summarize_record(record), 1)
    root = aggregate.view("thread-root", {}).root
    assert dict(root.tokens)["cache_read_tokens"] == 60
    assert (root.unknown_cache_reads, root.unknown_cache_writes) == (0, 1)

    usage = BoundedRequestUsage(input_tokens=100, output_tokens=20, cache_write_tokens=8)
    child = _model(2, child=True).model_copy(update={"source": "acp", "request_usage": usage})
    aggregate.add(True, _summarize_record(child), 2)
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
        repository = ThreadUsageRepository(database.sessions)
        await repository.append(thread_id="thread-root", records=(ModelUsageRecord.model_validate(legacy),))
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


@pytest.mark.usefixtures("migrated_databases")
async def test_delta_reporter_retries_refines_and_restores_a_scope(tmp_path, monkeypatch):
    async with open_database(tmp_path / "metadata.sqlite3", StorageSettings(data_root=tmp_path)) as database:
        async with transaction(database.sessions) as session:
            session.add(_thread("thr_root"))
        repository = ThreadUsageRepository(database.sessions)
        reporter = repository.reporter("thr_root")
        assert isinstance(reporter, UsageDeltaReporter)
        first = _model(0)
        baseline = _snapshot(first)
        delta = UsageDelta(scope=baseline.scope, after_sequence=0, records=(first,))
        save_delta = repository.save_delta
        attempts = 0

        async def lose_first_acknowledgement(**kwargs):
            nonlocal attempts
            attempts += 1
            await save_delta(**kwargs)
            if attempts == 1:
                raise TimeoutError("commit acknowledgement lost")

        with monkeypatch.context() as patch:
            patch.setattr(repository, "save_delta", lose_first_acknowledgement)
            await reporter.report_delta(delta)
        assert attempts == 2
        refined = first.model_copy(update={"request_usage": BoundedRequestUsage(input_tokens=200, output_tokens=20)})
        second = _model(1)
        next_scope = baseline.scope.model_copy(update={"sequence": 3, "tool_calls": 1})
        with pytest.raises(StateError, match="starts after"):
            await reporter.report_delta(UsageDelta(scope=next_scope, after_sequence=2, records=(refined, second)))
        combined = UsageDelta(scope=next_scope, after_sequence=1, records=(refined, second))
        await reporter.report_delta(combined)
        await reporter.report_delta(delta)  # An older compatible observation is a no-op.
        conflicted = first.model_copy(update={"call_id": "call_different"})
        with pytest.raises(RunError, match="changed its attribution"):
            await reporter.report_delta(delta.model_copy(update={"records": (conflicted,)}))
        with pytest.raises(StateError, match="conflicting facts"):
            await reporter.report_delta(combined.model_copy(update={"records": (first, second)}))
        assert await repository.latest_root_request(thread_id="thr_root") == second
        totals = (await repository.snapshot(thread_id="thr_root")).root
        assert totals.model_requests == 2 and dict(totals.tokens)["input_tokens"] == 300
        state = HarnessState.new(
            thread_id="thr_root",
            agent_context_state=AgentContextStateSnapshot(
                entries={USAGE_CAPABILITY_ID: CapabilityState(version="1", data=baseline.model_dump(mode="json"))}
            ),
        )
        restored = await repository.restore(thread_id="thr_root", state=state)
        assert UsageSnapshot.from_state(restored) == UsageSnapshot(**dict(next_scope), records=(refined, second))
        # A full snapshot reconciliation with reordered existing records retains first ordinals and retries idempotently.
        reordered = UsageSnapshot(
            **dict(next_scope.model_copy(update={"sequence": 4})),
            records=(second, refined),
        )
        await repository.save(thread_id="thr_root", snapshot=reordered)
        await repository.save(thread_id="thr_root", snapshot=reordered)
        assert await repository.latest_root_request(thread_id="thr_root") == second
        assert UsageSnapshot.from_state(await repository.restore(thread_id="thr_root", state=state)) == UsageSnapshot(
            **dict(reordered.scope), records=(refined, second)
        )

        # Seeding an empty scope during recovery still indexes configured recipes on the first resumed delta.
        from types import SimpleNamespace

        recipe_record = _model(9, run="run-seeded").model_copy(update={"model_id": "recipe-seeded"})
        seeded = _snapshot(recipe_record, usage_id="usage-seeded", sequence=0).model_copy(update={"records": ()})
        seeded_state = HarnessState.new(
            thread_id="thr_root",
            agent_context_state=AgentContextStateSnapshot(
                entries={USAGE_CAPABILITY_ID: CapabilityState(version="1", data=seeded.model_dump(mode="json"))}
            ),
        )
        await repository.restore(thread_id="thr_root", state=seeded_state)
        configured = {"recipe-seeded": SimpleNamespace(model_id="named-model", route="openai:gpt-5")}
        await repository.reporter("thr_root", configured).report_delta(
            UsageDelta(
                scope=seeded.scope.model_copy(update={"sequence": 1}), after_sequence=0, records=(recipe_record,)
            )
        )
        assert "named-model" in dict((await repository.snapshot(thread_id="thr_root")).models)


def _projected_rows(sequence, descendant, records, observed, through, scopes):
    from a13n_harness_ui.storage.usage import encode_usage_entry
    from a13n_harness_ui.storage.usage_index import StoredScopeHeader

    scope = _snapshot(_model(0)).scope
    header = StoredScopeHeader(scope=scope, observed_through=through, record_count=len(records)).model_dump_json()
    scopes[sequence] = (descendant, observed, header)
    return [
        (
            sequence,
            record.run_id,
            encode_usage_entry(record, ordinal, descendant=descendant)["summary_json"],
        )
        for ordinal, record in enumerate(records)
    ]


def test_usage_snapshot_captures_pricing_only_for_missing_model_names(monkeypatch) -> None:
    from a13n_harness.pricing import PricingCatalog
    from a13n_harness_ui.storage import usage

    catalog = PricingCatalog({})
    captures = 0

    def capture_pricing():
        nonlocal captures
        captures += 1
        return catalog

    monkeypatch.setattr(usage, "get_current_pricing_catalog", capture_pricing)
    models = [
        _model(index).model_copy(update={"model_id": recipe}) for index, recipe in enumerate(("recipe-a", "recipe-b"))
    ]
    scopes = {}
    rows = _projected_rows(1, False, models, _NOW, _NOW, scopes)
    recipes = [("recipe-a", "a", "provider:first"), ("recipe-b", "b", "provider:second")]

    assert usage._build_usage_snapshot("root", (), {}, (), None).combined.model_requests == 0
    configured = usage._build_usage_snapshot(
        "root", rows, scopes, recipes, {"a": ("First", "provider:first"), "b": ("Second", "provider:second")}
    )
    assert {model.display_name for model in configured.model_scopes} == {"First", "Second"}
    assert captures == 0

    removed = usage._build_usage_snapshot("root", rows, scopes, recipes, None)
    assert {model.display_name for model in removed.model_scopes} == {"provider/first", "provider/second"}
    assert captures == 1


@pytest.mark.parametrize("seed", [7, 31, 95])
def test_packed_views_match_ordered_ledger_winners(seed) -> None:
    from a13n_harness_ui.storage.usage import _build_usage_snapshot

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
        raw_rows.append((sequence, sequence % 3 == 1, records, observed, through))

    family = {}
    scopes = {}
    winner_rows = []
    for sequence, child, records, observed, through in raw_rows:
        for record in records:
            if record.record_id not in family:
                family[record.record_id] = (child, record, observed, through)
                winner_rows.extend(_projected_rows(sequence, child, [record], observed, through, scopes))

    recipes = [("recipe-a", "display-key", "provider:route"), ("recipe-b", None, None)]
    identities = {"display-key": ("Current display name", "provider:route")}
    # A scope with no winning contributions must not extend coverage or require decoding.
    scopes[99] = (False, _NOW - timedelta(days=1), "unreadable")
    reference = _build_usage_snapshot("root", winner_rows, scopes, recipes, identities)
    assert reference.first_observed_at == min(observed for _, _, observed, _ in family.values())
    assert reference.observed_through == max(through for _, _, _, through in family.values())
    assert any(model.display_name == "Current display name" for model in reference.model_scopes)
    changed = _build_usage_snapshot("root", winner_rows, scopes, recipes, {"display-key": ("Renamed", "new:route")})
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


@pytest.mark.usefixtures("migrated_databases")
async def test_latest_candidate_shadowing_falls_back_before_run_and_source_filtering(tmp_path) -> None:
    async with open_database(tmp_path / "usage.sqlite3", StorageSettings(data_root=tmp_path)) as database:
        async with transaction(database.sessions) as session:
            session.add(_thread("thr_root"))
        repo = ThreadUsageRepository(database.sessions)
        shadowed = _model(2)
        blocker = _model(0, run="other").model_copy(update={"record_id": shadowed.record_id, "source": "tool"})
        valid = _model(3).model_copy(update={"usage_status": "partial"})
        unavailable = _model(4).model_copy(update={"usage_status": "unavailable"})
        await repo.append(thread_id="thr_root", records=(blocker,))
        await repo.save(thread_id="thr_root", snapshot=_snapshot(valid, unavailable, shadowed))
        assert await repo.latest_root_request(thread_id="thr_root") == valid
        assert await repo.latest_root_request(thread_id="thr_root", run_id="run-root") == valid
        assert await repo.latest_root_request(thread_id="thr_root", run_id="other") is None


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
        original = usage_module._prepare_scope_write
        scope = CancelScope()

        def prepare(scope_header, records, previous_payload, *other):
            # A misplaced inline call fails immediately instead of blocking the test loop.
            assert threading.get_ident() != loop_thread
            assert previous_payload is not None
            from_thread.run_sync(entered.set)
            assert release.wait(5)
            return original(scope_header, records, previous_payload, *other)

        async def save():
            with scope:
                await repository.save(thread_id="thr_root", snapshot=_snapshot(_model(0), _model(1), sequence=2))
            finished.set()

        monkeypatch.setattr(usage_module, "_prepare_scope_write", prepare)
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
        original = usage_module._prepare_scope_write
        preparations = 0

        def prepare(scope_header, records, previous_payload, *other):
            nonlocal preparations
            if scope_header.sequence == 2:
                preparations += 1
                if preparations == 1:
                    from_thread.run_sync(entered.set)
                    assert release.wait(5)
            return original(scope_header, records, previous_payload, *other)

        async def save():
            await writer.save(thread_id="thr_root", snapshot=_snapshot(_model(0), _model(1), sequence=2))

        monkeypatch.setattr(usage_module, "_prepare_scope_write", prepare)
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
    import zstandard
    from a13n_harness_ui.storage.models import (
        ThreadUsageEntryRecord,
        UsageFactRecord,
    )

    path = tmp_path / "metadata.sqlite3"
    migrator = DatabaseMigrator(path)
    migrator._run(lambda config: command.upgrade(config, "c3960e3bebe4"), write=True)
    before = _snapshot(_model(0, cost=Decimal("0.2")), sequence=2)
    old_snapshot = json.dumps(
        {"kind": "snapshot", "snapshot": before.model_dump(mode="json"), "observed_through": _NOW.isoformat()}
    )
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
                text("""
                    INSERT INTO thread (
                        thread_id, title, archived, metadata_version, created_at, updated_at,
                        initial_state_schema_version, initial_state_digest
                    ) VALUES (
                        :thread_id, :title, :archived, :metadata_version, :created_at, :updated_at,
                        :initial_state_schema_version, :initial_state_digest
                    )
                    """).bindparams(
                    bindparam("created_at", type_=DateTime()), bindparam("updated_at", type_=DateTime())
                ),
                dict(
                    thread_id="thr_root",
                    title="Retain me",
                    archived=False,
                    metadata_version=1,
                    created_at=_NOW,
                    updated_at=_NOW,
                    initial_state_schema_version="1",
                    initial_state_digest="a" * 64,
                ),
            )
            connection.execute(
                text("""
                    INSERT INTO thread_usage (
                        root_thread_id, origin_thread_id, record_id, run_id, descendant, payload_json, observed_at
                    ) VALUES (
                        :root_thread_id, :origin_thread_id, :record_id, :run_id, :descendant, :payload_json, :observed_at
                    )
                    """).bindparams(bindparam("observed_at", type_=DateTime())),
                [
                    dict(
                        root_thread_id="thr_root",
                        origin_thread_id="thr_root",
                        record_id=record_id,
                        run_id=run_id,
                        descendant=False,
                        payload_json=payload,
                        observed_at=_NOW,
                    )
                    for record_id, run_id, payload in (
                        ("old-fact", "old-run", raw),
                        (before.usage_id, before.run_id, old_snapshot),
                    )
                ],
            )
            connection.execute(
                text("""
                INSERT INTO thread_inspection
                  (thread_id, source_id, version, message_count, turn_count, metadata_json)
                VALUES ('thr_root', 'v8-source', 8, 1, 0, '{}')
            """)
            )
            connection.execute(
                text("""
                INSERT INTO transcript_entry (thread_id, position, value_json)
                VALUES ('thr_root', 0, '{"parts": []}')
            """)
            )
    finally:
        engine.dispose()
    for _ in range(2):
        async with open_database(path, StorageSettings(data_root=tmp_path)) as database:
            repository = ThreadUsageRepository(database.sessions)
            assert await repository.latest_root_request(thread_id="thr_root") == before.records[0]
            after = before.model_copy(update={"sequence": 3})
            await repository.save(thread_id="thr_root", snapshot=after)
            view = await repository.snapshot(thread_id="thr_root")
            assert view.combined.model_requests == 2
            assert view.combined.model_cost_usd == Decimal("0.325")
            async with transaction(database.sessions) as session:
                assert await session.scalar(
                    select(ThreadUsageEntryRecord.payload_zstd).where(
                        ThreadUsageEntryRecord.record_id == "old-fact",
                    )
                ) == zstandard.ZstdCompressor(level=1).compress(raw.encode())
                assert await session.scalar(select(ThreadRecord.title)) == "Retain me"
                assert set(await session.scalars(select(UsageFactRecord.record_id))) == {
                    "old-fact",
                    before.records[0].record_id,
                }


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

        event.listen(database.writer_engine, "before_cursor_execute", observe)
        await repository.save(thread_id="thr_root", snapshot=_snapshot(_model(0), _model(1), _receipt(), sequence=2))
        assert not any("json_each" in statement for statement in statements)
        statements.clear()
        new_receipt = _receipt().model_copy(update={"record_id": "usage-second-receipt"})
        await repository.save(
            thread_id="thr_root", snapshot=_snapshot(_model(0), _model(1), _receipt(), new_receipt, sequence=3)
        )
        [receipt_lookup] = [statement for statement in statements if "earlier_usage_entry" in statement]
        assert "record_id IN (?)" in receipt_lookup
        assert not any("json_each" in statement for statement in statements)
        event.remove(database.writer_engine, "before_cursor_execute", observe)
        assert (await repository.snapshot(thread_id="thr_root")).combined.provider_receipts == 2


@pytest.mark.usefixtures("migrated_databases")
@pytest.mark.parametrize("older_write", [True, False])
async def test_receipt_lookup_checks_covered_and_invalidated_scopes(tmp_path, older_write):
    from a13n_harness_ui.storage.models import ThreadUsageRecord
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
        await repo.save(thread_id="thr_root", snapshot=revised)
        if older_write:
            async with transaction(db.sessions) as session:
                await session.execute(update(ThreadUsageRecord).values(indexed_through=None))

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
    from threading import Event

    import anyio
    from a13n_harness.metering import ModelUsageBinding
    from a13n_harness_ui.storage import usage as usage_module
    from a13n_harness_ui.storage.database import write_transaction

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

        async def observe_transaction(sessions, apply, **kwargs):
            assert anyio.current_effective_deadline() == float("inf")
            writer_reached.set()
            return await write_transaction(sessions, apply, **kwargs)

        monkeypatch.setattr(usage_module, "write_transaction", observe_transaction)
        monkeypatch.setattr(usage_module, "monotonic", lambda: clock)
        occupied, release = Event(), Event()

        def hold_writer(session):
            occupied.set()
            assert release.wait(5)

        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(write_transaction(database.sessions, hold_writer))
            try:
                assert await asyncio.to_thread(occupied.wait, 5)
                pending = tasks.create_task(ledger._flush(reason="model_request"))
                await asyncio.wait_for(writer_reached.wait(), timeout=5)
                assert not pending.done()
                clock = 5.1
            finally:
                release.set()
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


@pytest.mark.usefixtures("migrated_databases")
async def test_burst_groups_usage_commits_and_skips_indexed_recipes(tmp_path, monkeypatch):
    import asyncio
    from threading import Event

    from a13n_harness_ui.composition.models import ResolvedModelRecipe
    from a13n_harness_ui.configuration.models import ApiKeyAuthentication
    from a13n_harness_ui.model_runtime import model_recipe_id
    from a13n_harness_ui.storage.database import write_transaction
    from sqlalchemy import event

    settings = StorageSettings(data_root=tmp_path)
    async with open_database(tmp_path / "metadata.sqlite3", settings) as database:
        async with transaction(database.sessions) as session:
            session.add(_thread("thr_root"))
        repository = ThreadUsageRepository(database.sessions)
        recipe = ResolvedModelRecipe(
            model_id="model-original",
            route="test:one",
            authentication=ApiKeyAuthentication(kind="api_key", env="FIXTURE"),
        )
        configured = {model_recipe_id(recipe): recipe}
        await repository.save(thread_id="thr_root", snapshot=_snapshot(_model(0)), configured=configured)
        statements = []

        def observe(conn, cursor, statement, parameters, context, executemany):
            statements.append(statement)

        async def save(n, models):
            await repository.save(
                thread_id="thr_root",
                snapshot=_snapshot(_model(n), usage_id=f"scope-burst-{n}"),
                configured=models,
            )

        entered, release = Event(), Event()
        enqueued = asyncio.Event()
        writer = database.sessions._writer
        submit = writer.submit
        grouped = 0

        def observe_submit(apply, *, group):
            nonlocal grouped
            future = submit(apply, group=group)
            if group:
                grouped += 1
                if grouped == 8:
                    enqueued.set()
            return future

        def hold(session):
            entered.set()
            assert release.wait(10)

        monkeypatch.setattr(writer, "submit", observe_submit)
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(write_transaction(database.sessions, hold))
            try:
                assert await asyncio.to_thread(entered.wait, 10)
                event.listen(database.writer_engine, "before_cursor_execute", observe)
                pending = [tasks.create_task(save(n, configured)) for n in range(1, 9)]
                await asyncio.wait_for(enqueued.wait(), 10)
                assert not any(task.done() for task in pending)
            finally:
                release.set()
        assert statements.count("BEGIN IMMEDIATE") == 1
        assert not any(statement.startswith("INSERT INTO usage_model") for statement in statements)
        updated = recipe.model_copy(update={"route": "test:two"})
        await save(9, {**configured, model_recipe_id(updated): updated})
        assert sum(statement.startswith("INSERT INTO usage_model") for statement in statements) == 1
        assert (await repository.snapshot(thread_id="thr_root")).combined.model_requests == 10


@pytest.mark.usefixtures("migrated_databases")
async def test_live_recipe_index_tracks_replacement_and_revert_under_same_id(tmp_path):
    from a13n_harness_ui.composition.models import ResolvedModelRecipe
    from a13n_harness_ui.configuration.models import ApiKeyAuthentication

    settings = StorageSettings(data_root=tmp_path)
    async with open_database(tmp_path / "metadata.sqlite3", settings) as database:
        async with transaction(database.sessions) as session:
            session.add(_thread("thr_root"))
        repository = ThreadUsageRepository(database.sessions)
        original = ResolvedModelRecipe(
            model_id="model-original",
            route="test:one",
            authentication=ApiKeyAuthentication(kind="api_key", env="FIXTURE"),
        )
        replacement = original.model_copy(update={"model_id": "model-new", "route": "test:two"})
        recipe_id = "stable-fixture-recipe"
        snapshot = _snapshot(_model(0))
        for recipe in (original, replacement, original):
            await repository.save(thread_id="thr_root", snapshot=snapshot, configured={recipe_id: recipe})
            async with short_session(database.sessions) as session:
                row = await session.get(UsageModelRecord, recipe_id)
                assert row is not None and (row.model_id, row.route) == (recipe.model_id, recipe.route)
