"""Thread scope selection, accounting presentation, and the actual terminal render path."""

from __future__ import annotations

import asyncio
from dataclasses import replace
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from a13n_harness.usage import BoundedRequestUsage, ModelUsageRecord
from a13n_harness_ui.cli import CliRequest
from a13n_harness_ui.interactive.backend import SessionBackend
from a13n_harness_ui.interactive.rendering import Status
from a13n_harness_ui.interactive.shell import CliShell
from a13n_harness_ui.interactive.transcript import Transcript
from a13n_harness_ui.interactive.usage import thread_usage_text
from a13n_harness_ui.settings import StorageSettings
from a13n_harness_ui.storage.database import open_database, transaction
from a13n_harness_ui.storage.models import ThreadRecord
from a13n_harness_ui.storage.usage import (
    ModelUsageGroup,
    ModelUsageView,
    ThreadUsageRepository,
    ThreadUsageView,
    UsageTotals,
)
from a13n_harness_ui.surfaces import AgentSourceView, PeerSessionCost
from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput
from prompt_toolkit.utils import get_cwidth


def _totals(requests=0, input=0, output=0, cache=0, cost="0", unknown=0) -> UsageTotals:
    return UsageTotals(
        model_requests=requests,
        provider_receipts=0,
        tokens=(
            ("input_tokens", input),
            ("output_tokens", output),
            ("cache_read_tokens", cache),
            ("cache_write_tokens", 0),
        ),
        model_cost_usd=Decimal(cost),
        unknown_model_costs=unknown,
        provider_costs=(),
        unknown_provider_costs=0,
        omitted_currency_receipts=0,
    )


def _view() -> ThreadUsageView:
    root = _totals(2, 1000, 200, 600, "0.125", 1)
    child = _totals(1, 300, 50, 200, "0.25")
    combined = _totals(3, 1300, 250, 800, "0.375", 1)
    now = datetime(2026, 10, 11, tzinfo=UTC)
    return ThreadUsageView(
        thread_id="thread-selected",
        first_observed_at=now,
        observed_through=now,
        root=root,
        descendants=child,
        combined=combined,
        models=(("provider/primary", root), ("provider/worker", child)),
        other_models=_totals(),
        recent_runs=(),
        other_runs=_totals(),
        model_scopes=(
            ModelUsageView("provider/primary", root, _totals(), root),
            ModelUsageView("provider/worker", _totals(), child, child),
        ),
    )


@pytest.mark.anyio
@pytest.mark.usefixtures("migrated_databases")
async def test_acp_cache_coverage_survives_ledger_projection_and_toolbar_reset(tmp_path: Path) -> None:
    now = datetime.now(UTC)
    record = ModelUsageRecord(
        record_id="model-legacy",
        run_id="run-acp",
        response_ordinal=1,
        agent_instance_id="agent-acp",
        response_state="complete",
        response_timestamp=now,
        request_usage=BoundedRequestUsage(input_tokens=100, output_tokens=20, cache_read_tokens=60),
        source="acp",
    )
    explicit_zero = record.request_usage.model_copy(
        update={"cache_read_tokens": 0, "details": {"cached_read_tokens": 0, "cached_write_tokens": 0}}
    )
    status = Status()
    async with open_database(tmp_path / "metadata.sqlite3", StorageSettings(data_root=tmp_path)) as database:
        async with transaction(database.sessions) as session:
            session.add_all(
                ThreadRecord(
                    thread_id=thread_id,
                    created_at=now,
                    updated_at=now,
                    initial_state_schema_version="1",
                    initial_state_digest="a" * 64,
                )
                for thread_id in ("legacy", "reported", "empty")
            )
        ledger = ThreadUsageRepository(database.sessions)
        for _ in range(2):
            await ledger.append(thread_id="legacy", records=(record,))
        view = await ledger.snapshot(thread_id="legacy")
        status.restore_usage(view.combined)
        assert status.requests == 1
        assert status.cache_rate_text == "50.0%"
        assert "Cache read 60 (50.0%) · Cache write unknown" in thread_usage_text(view)

        await ledger.append(thread_id="reported", records=(record.model_copy(update={"request_usage": explicit_zero}),))
        view = await ledger.snapshot(thread_id="reported")
        status.restore_usage(view.combined)
        assert status.requests == 1
        assert status.cache_rate_text == "0.0%"
        assert "Cache read 0 (0.0%) · Cache write 0" in thread_usage_text(view)

        omitted = explicit_zero.model_copy(update={"details": {"cached_write_tokens": 0}})
        await ledger.append(
            thread_id="reported",
            records=(record.model_copy(update={"record_id": "model-omitted", "request_usage": omitted}),),
        )
        view = await ledger.snapshot(thread_id="reported")
        status.restore_usage(view.combined)
        assert status.requests == 2
        assert "cache --" in status.line(100)
        assert "Cache read unknown · Cache write 0" in thread_usage_text(view)

        view = await ledger.snapshot(thread_id="empty")
        status.restore_usage(view.combined)
        assert status.requests == 0 and status.usage is None
        assert "No recorded usage yet" in thread_usage_text(view)


def test_usage_reports_scoped_acp_cache_coverage_and_attribution():
    view = _view()
    omitted_cache = replace(_totals(1, 100, 20), unknown_cache_reads=1, unknown_cache_writes=1)
    reported_cache = _totals(1, 100, 20)
    text = thread_usage_text(
        replace(
            view,
            combined=omitted_cache,
            groups=(
                ModelUsageGroup("peer-omitted", "agent-omitted", False, "acp", omitted_cache),
                ModelUsageGroup("peer-reported", "agent-reported", False, "acp", reported_cache),
            ),
        ),
        details=True,
    )
    assert "Cache read unknown · Cache write unknown" in text
    assert "Cache read 0 (0.0%) · Cache write 0" in text
    assert text.count("External ACP agent") == 2


def _render(transcript: Transcript, width: int) -> str:
    transcript.render(width)
    lines = ["".join(part[1] for part in row) for row in transcript.rows]
    assert all(get_cwidth(line) <= width for line in lines)
    return "\n".join(lines)


@pytest.mark.anyio
@pytest.mark.parametrize("model", ["openai-chatgpt:example"])
@pytest.mark.parametrize(
    "command,scope,total,cost,excluded",
    [
        ("/usage", "All", "1,550", "$0.3750+", None),
        ("/usage details", "All", "1,550", "$0.375+", None),
        ("/usage root", "Root", "1,200", "$0.1250+", "provider/worker"),
        ("/usage subagents", "Subagents", "350", "$0.2500", "provider/primary"),
        ("/usage all", "All", None, None, None),
    ],
)
async def test_usage_reads_selected_thread_while_busy_without_subscription_or_model_calls(
    model, command, scope, total, cost, excluded
):
    with create_pipe_input(), create_app_session(output=DummyOutput()):
        status = Status(model=model, peer_cost=PeerSessionCost(amount=0, currency="credits [test]"))
        shell = CliShell(CliRequest(), status=status)
        view = _view() if total is not None else replace(_view(), first_observed_at=None)
        app = SimpleNamespace(thread_usage=AsyncMock(return_value=view), codex_usage=AsyncMock())
        shell.backend = SimpleNamespace(thread_id="thread-selected", app=app)
        shell.job = asyncio.create_task(asyncio.Event().wait())
        shell.composer.text = "keep this draft"
        try:
            assert shell.busy
            invocation = shell.registry.parse(command, busy=True)
            assert invocation is not None
            await shell.command(invocation)
            app.thread_usage.assert_awaited_once_with(thread_id="thread-selected")
            app.codex_usage.assert_not_awaited()
            block = next(iter(shell.renderer.transcript.blocks.values()))
            assert block.kind == "info" and block.markdown
            text = _render(shell.renderer.transcript, 100)
            assert f"Thread usage · {scope}" in text
            if total is None:
                assert "No recorded usage yet" in text
            else:
                assert f"{total} tokens" in text and cost in text
            peer = "Peer-reported session cost: 0 credits [test]"
            if scope == "Subagents":
                assert peer not in text
            else:
                assert peer in next(line for line in text.splitlines()[1:] if line.strip(" │"))
                assert text.index(peer) < text.index("Recorded so far")
            if excluded:
                assert excluded not in text
            assert ("Recent Runs" in text) == (command == "/usage details")
            assert shell.composer.text == "keep this draft"
            assert shell.menu_handler is None and shell.pending_codex_reset is None
        finally:
            shell.job.cancel()
            await asyncio.gather(shell.job, return_exceptions=True)
            shell.renderer.transcript.close()


def test_terminal_status_shows_one_cost_and_restores_host_total_when_peer_cost_clears():
    status = Status()
    status.restore_usage(_view().combined)
    assert "$0.3750+" in "".join(text for _, text in status.fragments())
    status.peer_cost = PeerSessionCost(amount=0, currency="credits")
    text = "".join(fragment for _, fragment in status.fragments())
    assert "Peer cost 0 credits" in text and "$0.3750+" not in text
    status.peer_cost = None
    text = "".join(fragment for _, fragment in status.fragments())
    assert "$0.3750+" in text and "Peer cost" not in text


@pytest.mark.anyio
async def test_switching_terminal_agent_releases_the_previous_peer_cost(tmp_path, monkeypatch):
    source = AgentSourceView(kind="acp_agent", id="acp-peer")
    thread = SimpleNamespace(configuration=SimpleNamespace(agent_source=source, version=1))
    configuration = SimpleNamespace(
        acp_agents={source.id: SimpleNamespace(id=source.id, name="Peer")},
        agents={"native": SimpleNamespace(id="native", name="Native", model="model")},
    )
    app = SimpleNamespace(
        current_configuration=AsyncMock(return_value=configuration),
        get_thread=AsyncMock(return_value=SimpleNamespace(thread=thread)),
        update_thread_configuration=AsyncMock(),
    )
    status = Status(peer_cost=PeerSessionCost(amount=2, currency="credits"))
    status.restore_usage(_view().combined)
    backend = SessionBackend(app, CliRequest(thread_id="thread-selected"), tmp_path, status)
    monkeypatch.setattr(backend, "refresh", AsyncMock())

    await backend.agents(source.id)
    assert status.peer_cost is not None
    await backend.agents("native")
    assert status.peer_cost is None
    assert "$0.3750+" in "".join(text for _, text in status.fragments())


def test_legacy_scope_attribution_is_not_borrowed_from_combined_and_other_models_are_not_doubled():
    view = replace(_view(), model_scopes=())
    assert "provider/primary" in thread_usage_text(view)
    root = thread_usage_text(view, scope="root")
    assert "1,200 tokens" in root
    assert "attribution is unavailable" in root and "provider/worker" not in root
    overflow = replace(view, other_models=view.root)
    assert thread_usage_text(overflow).count("**Other models**") == 1
    overflow = replace(
        overflow, model_scopes=(*_view().model_scopes, ModelUsageView("Other models", view.root, _totals(), view.root))
    )
    assert thread_usage_text(overflow).count("**Other models**") == 1
    assert "Other models" not in thread_usage_text(overflow, scope="subagents")


@pytest.mark.anyio
async def test_failed_usage_read_does_not_substitute_status_totals_or_query_subscription():
    with create_pipe_input(), create_app_session(output=DummyOutput()):
        shell = CliShell(CliRequest(), status=Status(model="openai-codex:example"))
        shell.status.restore_usage(_view().combined)
        app = SimpleNamespace(
            thread_usage=AsyncMock(side_effect=ValueError("Usage unavailable")), codex_usage=AsyncMock()
        )
        shell.backend = SimpleNamespace(thread_id="thread-selected", app=app)
        try:
            with pytest.raises(ValueError, match="Usage unavailable"):
                await shell.command(shell.registry.parse("/usage"))
            assert not shell.renderer.transcript.blocks
            app.codex_usage.assert_not_awaited()
            assert shell.job is None and shell.menu_handler is None and shell.pending_codex_reset is None
        finally:
            shell.renderer.transcript.close()
