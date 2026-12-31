"""Exercise outbound ACP turn execution, state transitions, usage, and recovery."""

from __future__ import annotations

import asyncio
import json
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import AsyncMock, Mock

import pytest
from a13n_harness import HarnessBuilder
from a13n_harness.acp import (
    AcpSessionRuntime,
    AcpSessionSetup,
    acp_host_tool_turn_id,
)
from a13n_harness.context import AgentContext
from a13n_harness.pricing import (
    ModelPriceRule,
    ModelPricingEntry,
    PriceComponent,
    PriceTier,
    PricingCatalog,
    PricingConstraint,
)
from a13n_harness.usage import BoundedRequestUsage, ModelUsageRecord
from a13n_harness_ui import acp_execution
from a13n_harness_ui.acp_execution import AcpTurn, _host_framing
from a13n_harness_ui.acp_sessions import (
    AcpOptionChange,
    AcpSessions,
    AcpSessionState,
)
from a13n_harness_ui.acp_usage import estimate_acp_usage
from a13n_harness_ui.errors import HarnessUiError
from a13n_harness_ui.mcp_runtime.inputs import Inputs, McpInputResponse
from a13n_harness_ui.surfaces import ThreadRole
from acp import schema
from pydantic_ai import RunContext
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.toolsets import FunctionToolset

from .acp_execution_support import _PEER, _resource, _ui_peer_config
from .acp_test_support import FramePeer, script_local_peer

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]

_PRICE_START = datetime(2026, 6, 1, tzinfo=UTC)


def _pricing_catalog() -> PricingCatalog:
    def entry(
        provider: str, model: str, rate: int, *, bounded: bool = False, extra: tuple[PriceComponent, ...] = ()
    ) -> ModelPricingEntry:
        base = ModelPriceRule(
            rule_id=f"{provider}-base",
            max_input_tokens=100_000 if bounded else None,
            prices=(
                PriceComponent(
                    price_key="input_mtok",
                    price=Decimal(rate),
                    tiers=(PriceTier(start=100_000, price=Decimal(50)),) if bounded else (),
                ),
                PriceComponent(price_key="output_mtok", price=Decimal(8 if rate else 0)),
                PriceComponent(price_key="cache_read_mtok", price=Decimal(1 if rate else 0)),
                PriceComponent(price_key="cache_write_mtok", price=Decimal(3 if rate else 0)),
                *extra,
            ),
        )
        rules = (base,)
        if bounded:
            rules += (
                base.model_copy(
                    update={
                        "rule_id": "new-base",
                        "constraint": PricingConstraint(kind="start_date", start_date=date(2026, 6, 1)),
                        "prices": (base.prices[0].model_copy(update={"price": Decimal(4)}), *base.prices[1:]),
                    }
                ),
            )
        return ModelPricingEntry(provider=provider, model=model, source="test", source_revision="1", rules=rules)

    entries = (
        entry("openai", "fixture", 2, bounded=True),
        entry("anthropic", "fixture", 6),
        entry("google", "gemini-4-neon", 5),
        entry("anthropic", "claude-opus-5-5", 6),
        entry("google", "claude-opus-5-5", 99),
        entry("openai", "zero", 0),
        entry(
            "openai",
            "reasoning-fee",
            2,
            extra=(
                PriceComponent(price_key="output_reasoning_mtok", price=Decimal(3)),
                PriceComponent(price_key="requests_kcount", price=Decimal(12)),
            ),
        ),
    )

    # Catalog provider inference is delegated to its matching snapshot; fix these matches for the test.
    def find_model(model: str, _api, provider, _url):
        models = {
            "gemini-4-neon": ("google", "gemini-4-neon"),
            "claude-opus-5-5": ("anthropic", "claude-opus-5-5"),
            "a": ("openai", "fixture"),
        }
        match = models.get(model)
        if match is None or provider not in (None, match[0]):
            raise LookupError(model)
        return SimpleNamespace(id=match[0]), SimpleNamespace(id=match[1])

    return PricingCatalog(
        {item.key: item for item in entries}, source_snapshot=SimpleNamespace(find_provider_model=find_model)
    )


@pytest.mark.parametrize(
    ("role", "devices", "quiet_marker"),
    [("ordinary", False, False), ("coordinator", False, True), ("worker", False, True), ("ordinary", True, True)],
)
def test_acp_host_framing_scopes_quiet_completion(role: ThreadRole, devices: bool, quiet_marker: bool) -> None:
    framing = _host_framing(frozenset(), role=role, devices=devices)

    assert "Always give a concise user-facing reply to a direct user message" in framing
    assert "create_worker, send_thread_message, or post_to_inbox" in framing
    assert "give a brief status line and report the final result" in framing
    assert ("[FINISH_SILENTLY]" in framing) is quiet_marker
    if quiet_marker:
        assert "only for an automatic or non-user wake" in framing
        assert "Never use the marker for a direct user message or as a placeholder" in framing
        assert "own background commands, timers, or subagents" in framing


@pytest.mark.real_acp_transport
async def test_acp_turn_runs_in_harness_and_reuses_session(tmp_path: Path) -> None:
    sessions = AcpSessions()
    toolset: FunctionToolset[AgentContext] = FunctionToolset()
    seen: list[tuple[str, str]] = []

    @toolset.tool
    async def identify(ctx: RunContext[AgentContext]) -> str:
        assert ctx.tool_call_id is not None
        seen.append((ctx.deps.run_id, ctx.tool_call_id))
        return ctx.tool_call_id

    events: list[dict[str, Any]] = []
    changed = asyncio.Event()

    async def notify(_: str) -> None:
        changed.set()

    inputs = Inputs(notify)

    def turn() -> AcpTurn:
        return AcpTurn(
            sessions,
            _resource("questions", "host-framing"),
            "digest",
            AcpSessionSetup(cwd=str(tmp_path), instructions=("guide",)),
            events.append,
            toolsets=(toolset,),
            inputs=inputs,
            ask_user_question_mode="sync",
        )

    def executable(plugin: AcpTurn):
        return HarnessBuilder().build(AgentSpec(), output_type=str, plugins=(plugin,))

    try:
        first = await executable(turn()).run("hello")
        assert first.status == "completed"
        assert first.output is not None and first.output.endswith("done:hello")
        assert first.state is not None
        assert first.state.agent_context_state.get("a13n.acp") is not None
        assert len(first.new_messages()) == 2
        assert "HIDDEN ECHO" not in str(first.all_messages())
        assert [call for _, call in seen[:2]] == ["one", "exact"]
        fallback_ids = {call for _, call in seen[2:]}
        assert len(seen) == 4 and len(fallback_ids) == 2
        assert {acp_host_tool_turn_id(call) for call in fallback_ids} == {first.run_id}
        assert len([event for event in events if event["type"] == "TOOL_CALL_START"]) == 3

        plugin = turn()
        async with asyncio.TaskGroup() as group:
            running = group.create_task(executable(plugin).run("wait", previous_state=first.state))
            async with asyncio.timeout(10):
                await changed.wait()
            (request,) = inputs.requests({first.thread_id})
            assert request.run_id is not None and request.run_id != first.run_id
            assert request.tool_call_id == "permission"
            assert request.mode == "permission"
            assert request.source == "acp"
            assert request.server_name == "Fixture"
            assert request.permission is not None
            assert [option.option_id for option in request.permission.options] == ["allow"]
            assert request.state == "pending"
            assert await plugin.steer("Keep going") == "accepted"
            await inputs.respond(
                {first.thread_id}, request.request_id, McpInputResponse(action="accept", content={"option": "allow"})
            )
        second = running.result()
        assert second.status == "completed" and second.output == "allowed"
        assert len(second.all_messages()) == 5
        assert "Keep going" in str(second.all_messages()[-2])

        for prompt, anchor in (("questions", "question"), ("questions fallback", None)):
            changed.clear()
            async with asyncio.TaskGroup() as group:
                running = group.create_task(executable(turn()).run(prompt, previous_state=second.state))
                async with asyncio.timeout(10):
                    await changed.wait()
                (request,) = [view for view in inputs.requests({first.thread_id}) if view.state == "pending"]
                assert request.mode == "question" and request.tool_call_id == anchor
                assert request.questions[0].options[0].label == "JSON"
                with pytest.raises(HarnessUiError, match="does not answer"):
                    await inputs.respond(
                        {first.thread_id},
                        request.request_id,
                        McpInputResponse(action="accept", content={"answers": {"unknown": "JSON"}}),
                    )
                await inputs.respond(
                    {first.thread_id},
                    request.request_id,
                    McpInputResponse(action="accept", content={"answers": {"Which format?": "JSON"}}),
                )
            assert running.result().output == "JSON"
        assert [event["toolCallId"] for event in events if event["type"] == "TOOL_CALL_START"].count("question") == 1
    finally:
        await inputs.close()
        await sessions.close()


@pytest.mark.parametrize("compacted", [False, True])
async def test_acp_goal_audit_and_first_turn_stop(tmp_path: Path, monkeypatch, compacted: bool) -> None:
    from a13n_harness_ui.goal import GoalCapability, GoalView, saved_goal

    sessions = AcpSessions()
    resource = _resource().model_copy(update={"args": (str(_PEER), "ui")})
    setup = AcpSessionSetup(cwd=str(tmp_path))
    contexts = []
    real_prompt = AcpSessionRuntime.prompt
    clock = datetime(2026, 5, 31, 23, 59, tzinfo=UTC)
    selected = "openai:fixture"
    catalog = _pricing_catalog()

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return clock.astimezone(tz)

    async def track_prompt(self, content, *, binding, context=(), epilogue=()):
        nonlocal clock, selected
        contexts.append("\n".join(context))
        if len(contexts) == 1:
            # The first prompt starts before the date boundary and returns after it.
            clock = _PRICE_START
        elif len(contexts) == 2:
            selected = "anthropic:fixture"
        response = await real_prompt(self, content, binding=binding, context=context, epilogue=epilogue)
        if len(contexts) <= 2:
            return response.model_copy(
                update={"usage": schema.Usage(input_tokens=1_000_000, output_tokens=0, total_tokens=1_000_000)}
            )
        return response

    monkeypatch.setattr(AcpSessionRuntime, "prompt", track_prompt)
    monkeypatch.setattr(acp_execution, "datetime", Clock)
    monkeypatch.setattr(acp_execution, "acp_current_model_id", lambda _runtime: selected)
    ready = asyncio.Event()

    def observe(event: dict[str, Any]) -> None:
        if event.get("delta") == "partial reply":
            ready.set()

    def turn(**kwargs: Any) -> AcpTurn:
        return AcpTurn(sessions, resource, "digest", setup, observe, pricing_catalog=catalog, **kwargs)

    def executable(plugin: AcpTurn):
        return HarnessBuilder().build(AgentSpec(), output_type=str | None, plugins=(plugin,))

    try:
        result = await executable(turn(goal=GoalCapability(GoalView(objective="Verify the work")))).run(
            "goal" if compacted else "goal-no-marker"
        )
        assert result.status == "completed"
        assert result.output == "Audit complete.\n[GOAL_COMPLETE]"
        assert result.state is not None
        goal = saved_goal(result.state)
        assert goal is not None and goal.status == "verified" and goal.iteration == 1
        assert "acp_compaction" not in str(result.all_messages())
        assert len(contexts) == 2
        assert "Goal mode is active" in contexts[0]
        assert ("Goal mode is active" in contexts[1]) is compacted
        records = [record for record in result.usage_records if isinstance(record, ModelUsageRecord)]
        assert [(r.model_name, r.request_started_at, r.pricing_rule_id, r.request_usage.cost) for r in records] == [
            ("openai:fixture", datetime(2026, 5, 31, 23, 59, tzinfo=UTC), "openai-base", Decimal(2)),
            ("openai:fixture", _PRICE_START, "new-base", Decimal(4)),
        ]
        assert records[0].response_timestamp == _PRICE_START

        plugin = turn()
        async with asyncio.TaskGroup() as group:
            pending = group.create_task(executable(plugin).run("cancel-me"))
            async with asyncio.timeout(10):
                await ready.wait()
            assert await plugin.stop()
        stopped = pending.result()
        assert stopped.status == "cancelled"
        assert stopped.state is not None and stopped.state.agent_context_state.get("a13n.acp") is not None
        assert "partial reply" in str(stopped.state.message_history)
        assert stopped.usage_records == ()
        followup = await executable(turn()).run("again", previous_state=stopped.state)
        assert followup.output == "done:again"
    finally:
        await sessions.close()


@pytest.mark.parametrize(
    ("current_value", "model_name", "input_tokens", "output_tokens"),
    [(" model-a ", "model-a", 8, 2), (" model-a ", "model-a", 13, 5), (True, None, 8, 2)],
)
async def test_acp_usage_includes_cache_and_thinking_without_double_counting(
    input_tokens, output_tokens, current_value, model_name
):
    ledger = SimpleNamespace(
        run_id="run-test",
        instance=SimpleNamespace(agent_instance_id="agent-test", parent_agent_instance_id=None, delegation_id=None),
        next_model_ordinal=lambda: 1,
        finish=Mock(return_value=None),
        _flush=AsyncMock(),
    )
    turn = AcpTurn(
        resource=_resource(), sessions=AcpSessions(), setup=AcpSessionSetup(cwd="/workspace"), digest="fixture"
    )
    await turn._record_usage(
        SimpleNamespace(usage_attribution=ledger),
        SimpleNamespace(config_options=(SimpleNamespace(id="model", category=None, current_value=current_value),)),
        schema.PromptResponse(
            stop_reason="end_turn",
            usage=schema.Usage(
                total_tokens=18,
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                cached_read_tokens=5,
                cached_write_tokens=3,
                thought_tokens=3,
            ),
        ),
        request_started_at=_PRICE_START,
        selected_model=None,
    )
    record = ledger.finish.call_args.args[1]
    assert record.model_name == model_name
    assert record.request_started_at == _PRICE_START
    assert record.pricing_status == "not_reached"
    usage = record.request_usage
    assert (usage.input_tokens, usage.output_tokens, usage.cache_read_tokens) == (13, 5, 5)
    assert usage.cache_write_tokens == 3
    assert usage.details == {"thoughts_tokens": 3, "cached_read_tokens": 5, "cached_write_tokens": 3}
    ledger._flush.assert_awaited_once()


@pytest.mark.parametrize(
    ("preset", "model", "read", "write", "reason", "rule", "amount"),
    [
        ("codex", "fixture", 0, 0, "end_turn", "new-base", "5.6"),
        ("claude_code", "fixture", None, None, "end_turn", "anthropic-base", "7.6"),
        ("codex", " anthropic:fixture ", 2_000_000, 500_000, "cancelled", "anthropic-base", "2.6"),
        ("custom", "openai:fixture", 750_000, 750_000, "end_turn", "new-base", "3.1"),
        ("antigravity", "gemini-4-neon", 0, 0, "end_turn", "google-base", "6.6"),
        ("antigravity", "claude-opus-5-5", 0, 0, "end_turn", "anthropic-base", "7.6"),
        ("codex", "claude-opus-5-5", 0, 0, "end_turn", "anthropic-base", "7.6"),
        ("codex", "zero", 0, 0, "end_turn", "openai-base", "0"),
        ("claude_code", "sonnet", None, None, "end_turn", None, None),
    ],
)
async def test_acp_pricing_persists_base_rate_and_raw_usage(preset, model, read, write, reason, rule, amount):
    ledger = SimpleNamespace(
        run_id="run-test",
        instance=SimpleNamespace(agent_instance_id="agent-test", parent_agent_instance_id=None, delegation_id=None),
        next_model_ordinal=lambda: 1,
        finish=Mock(return_value=None),
        _flush=AsyncMock(),
    )
    catalog = _pricing_catalog()
    resource = _resource().model_copy(update={"preset": preset})
    turn = AcpTurn(AcpSessions(), resource, "fixture", AcpSessionSetup(cwd="/workspace"), pricing_catalog=catalog)
    await turn._record_usage(
        SimpleNamespace(usage_attribution=ledger),
        SimpleNamespace(config_options=(SimpleNamespace(id="model", category=None, current_value="unpriced-after"),)),
        schema.PromptResponse(
            stop_reason=reason,
            usage=schema.Usage(
                total_tokens=1_200_000,
                input_tokens=1_000_000,
                output_tokens=200_000,
                cached_read_tokens=read,
                cached_write_tokens=write,
            ),
        ),
        request_started_at=_PRICE_START,
        selected_model=model,
    )
    record_id, record = ledger.finish.call_args.args
    assert (record.model_name, record.provider_name, record.source) == (model, resource.name, "acp")
    assert record.outcome == ("cancelled" if reason == "cancelled" else "completed")
    assert record.pricing_revision == catalog.revision
    assert record.pricing_rule_id == rule
    assert record.pricing_status == ("applied" if rule else "declined")
    assert record.cost_source == ("catalog" if rule else "unknown")
    assert record.request_usage == BoundedRequestUsage(
        input_tokens=1_000_000,
        output_tokens=200_000,
        cache_read_tokens=read or 0,
        cache_write_tokens=write or 0,
        details={
            key: value
            for key, value in {"cached_read_tokens": read, "cached_write_tokens": write}.items()
            if value is not None
        },
        cost=Decimal(amount) if amount is not None else None,
    )
    base_rule = catalog["openai:fixture"].rules[0]
    assert base_rule.max_input_tokens == 100_000 and base_rule.prices[0].tiers
    ledger._flush.assert_awaited_once_with(reason="model_request", trigger_record_id=record_id)


@pytest.mark.parametrize("failure", ["resolve", "quote", "decline"])
async def test_acp_pricing_failure_does_not_skip_ledger_flush(monkeypatch, failure):
    ledger = SimpleNamespace(
        run_id="run-test",
        instance=SimpleNamespace(agent_instance_id="agent-test", parent_agent_instance_id=None, delegation_id=None),
        next_model_ordinal=lambda: 1,
        finish=Mock(return_value=None),
        _flush=AsyncMock(),
    )
    catalog = _pricing_catalog()
    if failure == "resolve":
        monkeypatch.setattr(catalog, "resolve", Mock(side_effect=ValueError("invalid catalog")))
    else:
        monkeypatch.setattr(
            ModelPricingEntry,
            "quote",
            Mock(side_effect=ValueError("invalid quote")) if failure == "quote" else Mock(return_value=None),
        )
    turn = AcpTurn(AcpSessions(), _resource(), "fixture", AcpSessionSetup(cwd="/workspace"), pricing_catalog=catalog)
    await turn._record_usage(
        SimpleNamespace(usage_attribution=ledger),
        SimpleNamespace(),
        schema.PromptResponse(
            stop_reason="end_turn", usage=schema.Usage(total_tokens=100, input_tokens=100, output_tokens=0)
        ),
        request_started_at=_PRICE_START,
        selected_model="openai:fixture",
    )
    record_id, record = ledger.finish.call_args.args
    assert record.pricing_status == ("declined" if failure == "decline" else "failed")
    assert record.pricing_revision == catalog.revision
    assert record.pricing_rule_id is None and record.request_usage.cost is None and record.cost_source == "unknown"
    ledger._flush.assert_awaited_once_with(reason="model_request", trigger_record_id=record_id)


@pytest.mark.parametrize(
    ("model", "usage_status", "input_tokens"),
    [(None, "complete", 1), ("openai:fixture", "unavailable", 1), ("openai:fixture", "complete", 0)],
)
def test_acp_pricing_is_not_reached_without_attributable_usage(model, usage_status, input_tokens):
    record = ModelUsageRecord(
        record_id="model-test",
        run_id="run-test",
        response_ordinal=1,
        agent_instance_id="agent-test",
        response_state="complete",
        response_timestamp=_PRICE_START,
        model_name=model,
        usage_status=usage_status,
        request_usage=BoundedRequestUsage(input_tokens=input_tokens, details={"cached_read_tokens": 0}),
    )
    assert estimate_acp_usage(record, catalog=_pricing_catalog(), preset="custom") == record


@pytest.mark.parametrize("model", ["openai:zero", "openai:reasoning-fee"])
def test_acp_pricing_skips_cache_only_usage_clamped_to_zero(model):
    record = ModelUsageRecord(
        record_id="model-test",
        run_id="run-test",
        response_ordinal=1,
        agent_instance_id="agent-test",
        response_state="complete",
        response_timestamp=_PRICE_START,
        model_name=model,
        request_usage=BoundedRequestUsage(cache_read_tokens=1, details={"cached_read_tokens": 1}),
    )
    estimate = estimate_acp_usage(record, catalog=_pricing_catalog(), preset="custom")
    assert estimate == record
    assert estimate.pricing_status == "not_reached" and estimate.request_usage.cost is None


@pytest.mark.parametrize(("thought_tokens", "cost"), [(900, "0.0175"), (1500, "0.017")])
def test_acp_pricing_clamps_reasoning_to_output_and_includes_one_request_fee(thought_tokens, cost):
    usage = BoundedRequestUsage(input_tokens=1000, output_tokens=1000, details={"thoughts_tokens": thought_tokens})
    record = ModelUsageRecord(
        record_id="model-test",
        run_id="run-test",
        response_ordinal=1,
        agent_instance_id="agent-test",
        response_state="complete",
        response_timestamp=_PRICE_START,
        model_name="openai:reasoning-fee",
        request_usage=usage,
    )
    estimate = estimate_acp_usage(record, catalog=_pricing_catalog(), preset="custom")
    assert estimate.pricing_status == "applied"
    assert estimate.request_usage == usage.model_copy(update={"cost": Decimal(cost)})


async def test_acp_first_prompt_recovery_distinguishes_rejection_from_progress_or_unknown_outcome(
    tmp_path: Path,
) -> None:
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
    from a13n_harness_ui.surfaces import RootOperationStatus

    config = _ui_peer_config(tmp_path, "unique-session", "null-model")
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"))
    async with open_harness_ui_app(settings, configuration_path=config) as app:
        for message, resumable in (
            ("reject-prompt", False),
            ("fail-after-progress", True),
            ("fail-after-accept", True),
            ("fail-after-tool", True),
            ("disconnect-prompt", True),
        ):
            thread_id = (await app.create_thread()).thread_id
            changed = await app.acp_options(thread_id, AcpOptionChange(id="model", value="b"))
            assert changed[-1].value == "b"
            receipt = await app.submit_thread(thread_id=thread_id, prompt=message)
            assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.failed
            stored = await app._store.threads.acp_state(thread_id)
            assert stored is not None
            failed = AcpSessionState.model_validate_json(stored)
            assert failed.prompted is resumable
            assert failed.explicit_options == (set() if resumable else {"model"})
            assert failed.options["model"] == "b"

            assert (await app.acp_options(thread_id))[-1].value == "b"
            stored = await app._store.threads.acp_state(thread_id)
            assert stored is not None
            assert AcpSessionState.model_validate_json(stored) == failed
            receipt = await app.submit_thread(thread_id=thread_id, prompt="try again")
            assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
            recovered = AcpSessionState.model_validate_json(await app._store.threads.acp_state(thread_id))
            assert (recovered.session_id == failed.session_id) is resumable


@pytest.mark.parametrize("edit_active", [False, True], ids=["idle-edit", "active-edit"])
async def test_acp_thread_fork_branch_and_bidirectional_agent_switching(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, edit_active: bool
) -> None:
    import json

    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.model_runtime import HarnessUiModelResolver
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
    from a13n_harness_ui.storage import ThreadConfigurationMutation, ThreadConfigurationPatch
    from a13n_harness_ui.storage.contracts import AcpAgentSource, AgentResourceSource
    from a13n_harness_ui.surfaces import BranchRequest, MessageEditSelection, RootOperationStatus
    from a13n_harness_ui.thread_files import AttachmentUpload, ComposerInput
    from pydantic_ai.messages import ModelMessagesTypeAdapter
    from pydantic_ai.models.function import FunctionModel

    from .test_app import _write_configuration

    native_seen: list[str] = []

    async def resolve_native(_self: HarnessUiModelResolver, _context: object, _model_id: str) -> FunctionModel:
        async def stream(messages: list[object], _info: object):
            native_seen.append(ModelMessagesTypeAdapter.dump_json(messages).decode())
            yield "native reply on fork"

        return FunctionModel(stream_function=stream)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve_native)

    root = _write_configuration(tmp_path)
    root.write_text('schema_version: "1"\ndefaults:\n  project: project-main\n  agent: acp-fixture\n', encoding="utf-8")
    acp_dir = tmp_path / "acp_agents"
    acp_dir.mkdir()
    (acp_dir / "fixture.yaml").write_text(
        json.dumps(
            _resource()
            .model_copy(
                update={
                    "args": (str(_PEER), "ui", "unique-session", "null-model"),
                    "default_options": {"model": "a"},
                }
            )
            .model_dump(mode="json", exclude_none=True)
        ),
        encoding="utf-8",
    )

    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=root, instrumentation=None) as app:
        source = await app.create_thread(title="ACP chat")
        changed = await app.acp_options(source.thread_id, AcpOptionChange(id="mode", value="plan"))
        assert changed[0].value == "plan"

        uploaded = await app.stage_thread_attachment(
            thread_id=source.thread_id,
            upload=AttachmentUpload("context.txt", b"turn-one-attachment", "text/plain"),
        )
        first = await app.submit_thread(
            thread_id=source.thread_id,
            prompt="echo-prior:turn-one",
            attachment_ids=(uploaded.attachment_id,),
        )
        assert (await app.wait_root_operation(first.receipt_id)).status is RootOperationStatus.completed
        source_reply_one = (await app.get_thread(source.thread_id)).thread.excerpt.latest_reply
        assert source_reply_one is not None and ";mode=plan;prior=none" in source_reply_one
        source_session = source_reply_one.split(";", 1)[0].removeprefix("session=")

        second = await app.submit_thread(thread_id=source.thread_id, prompt="echo-prior:turn-two")
        assert (await app.wait_root_operation(second.receipt_id)).status is RootOperationStatus.completed

        # 1. Full fork retains ACP options/commands, opens a distinct ACP session, and injects prior turns once.
        forked = await app.fork_thread(source.thread_id)
        assert forked.title == "ACP chat (2)"
        assert [cmd.name for cmd in await app.acp_commands(forked.thread_id)] == ["plan"]
        assert (await app.acp_options(forked.thread_id))[0].value == "plan"

        fork_run = await app.submit_thread(thread_id=forked.thread_id, prompt="echo-prior:fork-turn")
        assert (await app.wait_root_operation(fork_run.receipt_id)).status is RootOperationStatus.completed
        fork_reply = (await app.get_thread(forked.thread_id)).thread.excerpt.latest_reply
        assert fork_reply is not None
        fork_session = fork_reply.split(";", 1)[0].removeprefix("session=")
        assert fork_session != source_session
        assert ";mode=plan;" in fork_reply
        assert "echo-prior:turn-one" in fork_reply and "echo-prior:turn-two" in fork_reply

        fork_next = await app.submit_thread(thread_id=forked.thread_id, prompt="echo-prior:fork-next")
        assert (await app.wait_root_operation(fork_next.receipt_id)).status is RootOperationStatus.completed
        assert (
            f"session={fork_session};mode=plan;prior=none"
            == (await app.get_thread(forked.thread_id)).thread.excerpt.latest_reply
        )

        # Source Thread continues on its own original session without interference from the fork.
        source_next = await app.submit_thread(thread_id=source.thread_id, prompt="echo-prior:source-next")
        assert (await app.wait_root_operation(source_next.receipt_id)).status is RootOperationStatus.completed
        assert (
            f"session={source_session};mode=plan;prior=none"
            == (await app.get_thread(source.thread_id)).thread.excerpt.latest_reply
        )

        # 2. Reply branching and in-place editing crop the native history independently.
        transcript = await app.get_thread_transcript(thread_id=source.thread_id)
        points = await app.branch_points(source.thread_id)
        turn_one_id = transcript.turns[0].turn_id
        turn_two_id = transcript.turns[1].turn_id
        assert points.points[turn_one_id].branch and points.points[turn_one_id].edit
        assert points.points[turn_two_id].branch and points.points[turn_two_id].edit

        branched = await app.branch_thread(
            source.thread_id,
            BranchRequest(turn_key=turn_one_id, expected_continuation_id=points.source, side="after"),
        )
        assert (await app._thread_files.read(branched.thread_id, uploaded.attachment_id))[1] == b"turn-one-attachment"
        branch_run = await app.submit_thread(thread_id=branched.thread_id, prompt="echo-prior:after-turn-one")
        assert (await app.wait_root_operation(branch_run.receipt_id)).status is RootOperationStatus.completed
        branch_reply = (await app.get_thread(branched.thread_id)).thread.excerpt.latest_reply
        assert branch_reply is not None
        assert ";mode=plan;" in branch_reply
        assert "echo-prior:turn-one" in branch_reply and "echo-prior:turn-two" not in branch_reply

        active_run = None
        if edit_active:
            active_run = await app.submit_thread(thread_id=source.thread_id, prompt="cancel-me")
            async with asyncio.timeout(5):
                while (await app.get_root_operation(active_run.receipt_id)).status is RootOperationStatus.preparing:
                    await asyncio.sleep(0.01)
            points = await app.branch_points(source.thread_id)
            assert points.edit_source == active_run.receipt_id
        edit_run = await app.edit_thread_message(
            thread_id=source.thread_id,
            selection=MessageEditSelection(turn_key=turn_two_id, expected_source=points.edit_source),
            prompt=ComposerInput(parts=("echo-prior:edited-turn-two",)),
        )
        assert edit_run.receipt.thread_id == source.thread_id
        if active_run is not None:
            assert (await app.wait_root_operation(active_run.receipt_id)).status is RootOperationStatus.cancelled
        assert (await app.wait_root_operation(edit_run.receipt.receipt_id)).status is RootOperationStatus.completed
        edited = await app.get_thread(source.thread_id)
        edit_reply = edited.thread.excerpt.latest_reply
        assert edit_reply is not None and edited.thread.title == "ACP chat"
        assert not edit_reply.startswith(f"session={source_session};") and ";mode=plan;" in edit_reply
        assert "echo-prior:turn-one" in edit_reply and "echo-prior:turn-two" not in edit_reply
        assert "cancel-me" not in edit_reply
        assert [cmd.name for cmd in await app.acp_commands(source.thread_id)] == ["plan"]

        # 3. Bidirectional Agent switching across forks (ACP -> fork -> Native -> fork -> ACP).
        acp_to_native = await app.fork_thread(forked.thread_id)
        switched_native = await app.update_thread_configuration(
            thread_id=acp_to_native.thread_id,
            mutation=ThreadConfigurationMutation(
                expected_version=acp_to_native.configuration.version,
                patch=ThreadConfigurationPatch(
                    agent_source=AgentResourceSource(id="agent-assistant"),
                    default_model_id="model-primary",
                ),
            ),
        )
        assert switched_native.configuration.agent_source.kind == "agent"
        native_run = await app.submit_thread(thread_id=acp_to_native.thread_id, prompt="continue natively")
        assert (await app.wait_root_operation(native_run.receipt_id)).status is RootOperationStatus.completed
        assert "echo-prior:fork-turn" in native_seen[-1]

        native_to_acp = await app.fork_thread(acp_to_native.thread_id)
        switched_acp = await app.update_thread_configuration(
            thread_id=native_to_acp.thread_id,
            mutation=ThreadConfigurationMutation(
                expected_version=native_to_acp.configuration.version,
                patch=ThreadConfigurationPatch(agent_source=AcpAgentSource(id="acp-fixture")),
            ),
        )
        assert switched_acp.configuration.agent_source.kind == "acp_agent"
        back_to_acp = await app.submit_thread(thread_id=native_to_acp.thread_id, prompt="echo-prior:back-on-acp")
        assert (await app.wait_root_operation(back_to_acp.receipt_id)).status is RootOperationStatus.completed
        back_reply = (await app.get_thread(native_to_acp.thread_id)).thread.excerpt.latest_reply
        assert back_reply is not None and "native reply on fork" in back_reply


async def test_acp_peer_updates_preserve_order_when_title_save_fails(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
    from a13n_harness_ui.surfaces import RootOperationStatus
    from acp import schema

    # Optional title persistence may fail without losing ordered remote updates.
    root = tmp_path / "a13n-harness-ui.yaml"
    root.write_text('schema_version: "1"\ndefaults:\n  project: project-main\n  agent: acp-fixture\n', encoding="utf-8")
    projects = tmp_path / "projects"
    projects.mkdir()
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    (projects / "main.yaml").write_text(
        f'schema_version: "1"\nkind: project\nid: project-main\nname: Main\nroots:\n  - path: {workspace}\n',
        encoding="utf-8",
    )
    acp_dir = tmp_path / "acp_agents"
    acp_dir.mkdir()
    (acp_dir / "fixture.yaml").write_text(
        json.dumps(
            _resource()
            .model_copy(
                update={
                    "args": (str(_PEER), "ui", "unique-session", "null-model"),
                    "default_options": {"model": "a"},
                }
            )
            .model_dump(mode="json", exclude_none=True)
        ),
        encoding="utf-8",
    )
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=root, instrumentation=None) as app:
        ordered_thread = await app.create_thread()
        title_entered = asyncio.Event()
        release_title = asyncio.Event()

        async def unavailable_title(tid: str, title: str) -> bool:
            assert tid == ordered_thread.thread_id and title == "Peer title"
            title_entered.set()
            await release_title.wait()
            raise OSError("title update unavailable")

        async def two_chunk_prompt(self, prompt, *, binding, context=(), epilogue=()):
            self.client.available_commands = [schema.AvailableCommand(name="cmd-slow", description="slow")]
            await binding.on_update(
                schema.AvailableCommandsUpdate(
                    session_update="available_commands_update",
                    available_commands=self.client.available_commands,
                )
            )
            assert [command.name for command in await app.acp_commands(ordered_thread.thread_id)] == ["cmd-slow"]
            self.client.session_title = "Peer title"
            t0 = asyncio.create_task(
                binding.on_update(schema.SessionInfoUpdate(session_update="session_info_update", title="Peer title"))
            )
            t1 = asyncio.create_task(
                binding.on_update(
                    schema.AgentMessageChunk(
                        session_update="agent_message_chunk", content=schema.TextContentBlock(text="A")
                    )
                )
            )
            await title_entered.wait()
            t2 = asyncio.create_task(
                binding.on_update(
                    schema.AgentMessageChunk(
                        session_update="agent_message_chunk", content=schema.TextContentBlock(text="B")
                    )
                )
            )
            await asyncio.sleep(0)
            release_title.set()
            await asyncio.gather(t0, t1, t2)
            return schema.PromptResponse(stop_reason="end_turn")

        monkeypatch.setattr(app._store.threads, "set_acp_title", unavailable_title)
        monkeypatch.setattr(AcpSessionRuntime, "prompt", two_chunk_prompt)
        ordered = await app.submit_thread(thread_id=ordered_thread.thread_id, prompt="order check")
        assert (await app.wait_root_operation(ordered.receipt_id)).status is RootOperationStatus.completed
        assert (await app.get_thread(ordered_thread.thread_id)).thread.excerpt.latest_reply == "AB"

        saved = await app._store.threads.acp_state(ordered_thread.thread_id)
        assert saved is not None and '"cmd-slow"' in saved


@pytest.mark.parametrize("refresh_on_model_change", [False, True])
async def test_acp_prewarm_and_model_switch_context_window_authority(
    tmp_path: Path, refresh_on_model_change: bool
) -> None:
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings

    flags = ("null-model", "usage-on-open") + (("usage-on-model-change",) if refresh_on_model_change else ())
    config = _ui_peer_config(tmp_path, *flags)
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=config, instrumentation=None) as app:
        thread = await app.create_thread()
        await app.acp_options(thread.thread_id)
        assert (await app.get_thread(thread.thread_id)).continuation_id is None
        # Read-only discovery neither binds a Thread session nor publishes its usage.
        usage = await app.context_usage(thread.thread_id)
        assert (usage.latest_request_tokens, usage.context_window) == (None, None)

        await app.acp_options(thread.thread_id, AcpOptionChange(id="model", value="a"))
        expected = (5, 2000) if refresh_on_model_change else (None, None)
        usage = await app.context_usage(thread.thread_id)
        assert (usage.latest_request_tokens, usage.context_window) == expected
        raw = await app._store.threads.acp_state(thread.thread_id)
        assert raw is not None
        assert AcpSessionState.model_validate_json(raw).context_window == (
            expected if refresh_on_model_change else None
        )


@pytest.mark.parametrize(
    ("prompt", "expected"),
    [
        ("quiet-background-completion", None),
        ("quiet-background-followup", "The background command finished."),
        ("quiet-background-duplicate-start", None),
        ("quiet-background-empty-thought", None),
    ],
)
async def test_acp_background_tool_completion_preserves_quiet_marker(tmp_path: Path, prompt: str, expected: str | None):
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
    from a13n_harness_ui.surfaces import RootOperationStatus

    config = _ui_peer_config(tmp_path)
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with asyncio.timeout(30), open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
        thread = await app.create_thread()
        async with app.live_events(root_thread_id=thread.thread_id) as live:
            receipt = await app.submit_thread(thread_id=thread.thread_id, prompt=prompt)
            deltas = []
            while True:
                event = await live.receive()
                if event.event_type == "TEXT_MESSAGE_CONTENT":
                    deltas.append((event.payload or {}).get("delta"))
                if event.event_type in {"RUN_FINISHED", "RUN_ERROR"}:
                    break
            outcome = await app.wait_root_operation(receipt.receipt_id)

        assert outcome.status is RootOperationStatus.completed, outcome.failure
        assert outcome.outcome is not None
        assert outcome.outcome.execution.output == expected
        detail = (await app.get_thread(thread.thread_id)).thread
        assert detail.unread is (expected is not None)
        assert (detail.completion is not None) is (expected is not None)
        expected_text = [expected] if expected is not None else []
        assert deltas == expected_text
        saved = await app.get_thread_transcript(thread_id=thread.thread_id)
        assert [
            part.text for entry in saved.entries for part in entry.parts if part.kind == "assistant"
        ] == expected_text


@pytest.mark.parametrize(
    ("prompt", "expected_iteration", "expected_reply"),
    [
        ("goal-complete-then-tool", 1, "Verified requested result."),
        ("goal-blocked-then-tool", 1, "Verified requested result."),
        ("goal-complete-then-quiet", 1, "Verified requested result."),
        ("goal-blocked-then-quiet", 1, "Verified requested result."),
        ("goal-background-progress", 0, "Initial result."),
    ],
)
async def test_acp_goal_checks_only_the_final_reply_segment(
    tmp_path: Path, prompt: str, expected_iteration: int, expected_reply: str
) -> None:
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
    from a13n_harness_ui.surfaces import RootOperationStatus

    config = _ui_peer_config(tmp_path, "quiet-steer")
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with asyncio.timeout(30), open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
        thread = await app.create_thread()
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt=prompt, mode="goal")
        outcome = await app.wait_root_operation(receipt.receipt_id)
        assert outcome.status is RootOperationStatus.completed, outcome.failure
        assert outcome.goal is not None and outcome.goal.status == "verified"
        assert outcome.goal.iteration == expected_iteration
        assert outcome.outcome is not None
        assert outcome.outcome.execution.output == f"{expected_reply}\n[GOAL_COMPLETE]"


async def test_acp_finish_silently_does_not_hide_followup_work(tmp_path: Path) -> None:
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
    from a13n_harness_ui.surfaces import RootOperationStatus

    gate = tmp_path / "release-peer"
    config = _ui_peer_config(tmp_path, "quiet-steer")
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with asyncio.timeout(30), open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
        for followup in ("steering", "peer_tool", "bracket_text", "goal", "queued"):
            if followup == "queued":
                _ui_peer_config(tmp_path, "no-steering", f"steer-gate={gate}")
                await app.reload_configuration()
            thread = await app.create_thread()
            async with app.live_events(root_thread_id=thread.thread_id) as live:
                prompt = {
                    "steering": "quiet-wait-steer",
                    "queued": "quiet-wait-steer",
                    "peer_tool": "quiet-then-peer-tool",
                    "bracket_text": "quiet-bracket-text",
                    "goal": "quiet-goal",
                }[followup]
                if followup == "goal":
                    receipt = await app.submit_thread(thread_id=thread.thread_id, prompt=prompt, mode="goal")
                else:
                    receipt = await app.submit_thread(thread_id=thread.thread_id, prompt=prompt)
                text_deltas = []
                while True:
                    event = await live.receive()
                    payload = event.payload or {}
                    if event.event_type == "TEXT_MESSAGE_CONTENT":
                        text_deltas.append(payload.get("delta"))
                    if (
                        followup in {"steering", "queued"}
                        and payload.get("toolCallId") == "peer-quiet-ready"
                        and event.event_type == "TOOL_CALL_RESULT"
                    ):
                        offer = await app.steer_root_operation(
                            receipt_id=receipt.receipt_id,
                            message="A new request",
                            allow_acp_interrupt=False,
                        )
                        assert offer.accepted
                        if followup == "queued":
                            gate.touch()
                    if event.event_type in {"RUN_FINISHED", "RUN_ERROR"}:
                        break
                outcome = await app.wait_root_operation(receipt.receipt_id)
            assert outcome.status is RootOperationStatus.completed, outcome.failure
            assert outcome.outcome is not None
            assert (await app.get_thread(thread.thread_id)).thread.unread
            saved = await app.get_thread_transcript(thread_id=thread.thread_id)
            parts = [part for entry in saved.entries for part in entry.parts]
            if followup == "steering":
                assert text_deltas == [
                    "Answered before acknowledgement: A new request",
                    "The steered request is complete.",
                ]
                assert outcome.outcome.execution.output == text_deltas[-1]
                assert [part.text for part in parts if part.kind == "assistant"] == text_deltas
            elif followup == "queued":
                assert text_deltas == ["done:A new request"]
                assert outcome.outcome.execution.output == text_deltas[0]
                assert [part.text for part in parts if part.kind == "assistant"] == text_deltas
            elif followup == "bracket_text":
                assert "".join(text_deltas) == "[Note] Regular bracketed reply."
                assert outcome.outcome.execution.output == "[Note] Regular bracketed reply."
                assert [part.text for part in parts if part.kind == "assistant"] == ["[Note] Regular bracketed reply."]
            elif followup == "peer_tool":
                assert text_deltas == ["Peer tool produced a new result."]
                assert outcome.outcome.execution.output == text_deltas[0]
                peer_call = next(part for part in parts if part.tool_call_id == "peer-finish")
                assert peer_call.tool_name == "finish_silently"
                assert not peer_call.metadata.model_dump()["acp"].get("hostTool")
            else:
                assert text_deltas == ["Verified requested result.\n[GOAL_COMPLETE]"]
                assert outcome.goal is not None and outcome.goal.status == "verified"
                assert not any("[FINISH_SILENTLY]" in (part.text or "") for part in parts if part.kind == "assistant")


@pytest.mark.parametrize("restore", [False, True])
async def test_acp_steering_during_goal_decision_supersedes_the_generated_prompt(tmp_path, monkeypatch, restore):
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.goal import GoalCapability
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
    from a13n_harness_ui.surfaces import RootOperationStatus

    entered, release = asyncio.Event(), asyncio.Event()
    after_reply = GoalCapability.after_reply

    async def pause_decision(self, ctx, output, continue_with):
        await after_reply(self, ctx, output, continue_with)
        if not entered.is_set():
            entered.set()
            await release.wait()

    monkeypatch.setattr(GoalCapability, "after_reply", pause_decision)
    monkeypatch.setattr(AgentContext, "elapsed_seconds", property(lambda _: 600.0 if entered.is_set() else 5.0))
    journal = tmp_path / "wire.jsonl"
    config = _ui_peer_config(tmp_path, "no-steering", f"steer-journal={journal}")
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with asyncio.timeout(20), open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
        thread = await app.create_thread()
        receipt = await app.submit_thread(
            thread_id=thread.thread_id, prompt="goal" if restore else "hello", mode="goal"
        )
        await entered.wait()
        offer = await app.steer_root_operation(receipt_id=receipt.receipt_id, message="finish-steering-goal")
        assert offer.accepted
        release.set()
        outcome = await app.wait_root_operation(receipt.receipt_id)
        assert outcome.status is RootOperationStatus.completed, outcome.failure
        assert outcome.goal is not None and outcome.goal.status == "verified"
        assert outcome.goal.iteration == int(restore)
        assert not outcome.goal.needs_restore_audit
    frames = [json.loads(line) for line in journal.read_text(encoding="utf-8").splitlines()]
    prompts = [frame for frame in frames if frame["kind"] == "session/prompt"]
    assert len(prompts) == 2 + int(restore)
    first, continuation = [frame["prompt"] for frame in prompts[:2]]
    if restore:
        audit = prompts[2]["prompt"]
        assert any("<goal-post-restore-audit>" in part.get("text", "") for part in audit)
        assert not any("<goal-post-restore-audit>" in part.get("text", "") for part in continuation)
    assert first[-1]["text"].startswith("<inbox-reminder>Before ending a turn")
    assert continuation[-2] == {"type": "text", "text": "finish-steering-goal\n\n"}
    assert continuation[-1]["text"].startswith(
        "<inbox-reminder>This Run has worked for at least 10 minutes without an Inbox item."
    )
    assert not any(frame["kind"] == "session/cancel" for frame in frames)


async def test_acp_goal_edit_during_old_marker_requires_delivery_before_verification(tmp_path, monkeypatch):
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.goal import GoalCapability
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings

    offered, release = asyncio.Event(), asyncio.Event()
    after_reply = GoalCapability.after_reply

    async def gate_old_marker(self, ctx, output, continue_with):
        if not offered.is_set():
            assert "[GOAL_COMPLETE]" in output
            offered.set()
            await release.wait()
        await after_reply(self, ctx, output, continue_with)

    monkeypatch.setattr(GoalCapability, "after_reply", gate_old_marker)
    journal = tmp_path / "wire.jsonl"
    config = _ui_peer_config(tmp_path, "no-steering", f"steer-journal={journal}")
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with asyncio.timeout(15), open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
        thread = await app.create_thread()
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="finish-steering-goal", mode="goal")
        await offered.wait()
        operation = await app.get_root_operation(receipt.receipt_id)
        assert operation.goal is not None and operation.goal.goal_id is not None
        await app.edit_thread_goal(
            thread_id=thread.thread_id,
            objective="Inspect the revised output.",
            expected_revision=1,
            expected_goal_id=operation.goal.goal_id,
        )
        release.set()
        result = await app.wait_root_operation(receipt.receipt_id)
        assert result.goal is not None and result.goal.status == "verified"
        assert result.goal.revision == result.goal.delivered_revision == 2
        assert result.goal.iteration == 0
    prompts = [
        frame["prompt"]
        for line in journal.read_text().splitlines()
        if (frame := json.loads(line))["kind"] == "session/prompt"
    ]
    assert len(prompts) == 2
    assert any('<goal-updated from="1" to="2">' in part.get("text", "") for part in prompts[1])


async def test_peer_child_and_notice_in_live_reconnect_saved_and_guest_projections(tmp_path, monkeypatch):
    import json

    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
    from a13n_harness_ui.sharing import GuestToolEvents, guest_transcript

    prompt_ids = []
    config = _ui_peer_config(tmp_path, "peer-rich-test")
    args = (str(_PEER), "ui", "use-http", "peer-rich-test")

    def notify(update_type, *, session="peer-root", **fields):
        return {
            "jsonrpc": "2.0",
            "method": "session/update",
            "params": {
                "sessionId": session,
                "update": {"sessionUpdate": update_type, **fields},
            },
        }

    def reply(frame):
        method = frame["method"]
        frame_id = frame.get("id")
        if frame_id is None:
            return []
        if method == "initialize":
            caps = frame["params"]["clientCapabilities"]
            assert caps["plan"] == {} and caps["session"]["notices"] == {} and caps["subagents"] == {}
            result = {"protocolVersion": 1}
        elif method == "session/new":
            result = {"sessionId": "peer-root"}
        else:
            assert method == "session/prompt", method
            prompt_ids.append(frame_id)
            return [
                notify("notice", severity="warning", title="Peer warning", description="Owner notice"),
                notify(
                    "subagent_update",
                    sessionId="peer-child",
                    title="Review helper",
                    description="Review the patch",
                    state={"state": "running"},
                ),
                notify(
                    "tool_call",
                    toolCallId="same",
                    name="delegate",
                    title="Delegate",
                    status="completed",
                    content=[{"type": "session", "sessionId": "peer-child"}],
                ),
                notify(
                    "tool_call",
                    session="peer-child",
                    toolCallId="same",
                    name="child_scan",
                    title="Scan",
                    status="completed",
                    rawInput={"token": "private-argument"},
                    rawOutput="Private tool result",
                ),
                notify(
                    "session_message",
                    session="peer-child",
                    messageId="msg",
                    content=[{"type": "text", "text": "Child message"}],
                ),
                notify(
                    "session_message_chunk",
                    session="peer-child",
                    messageId="msg",
                    content={"type": "text", "text": " with suffix"},
                ),
                notify(
                    "subagent_update",
                    sessionId="peer-child",
                    description=None,
                    state={"state": "idle", "stopReason": "end_turn"},
                ),
                notify("agent_message_chunk", messageId="reply", content={"type": "text", "text": "Root reply"}),
                notify(
                    "agent_message_chunk",
                    messageId="reply",
                    content={"type": "text", "text": ""},
                    _meta={
                        "dev.a13n.harness-ui": {
                            "citations": [{"sources": [{"kind": "web", "url": "https://example.test/canonical"}]}],
                            "replace": True,
                        }
                    },
                ),
                {
                    "jsonrpc": "2.0",
                    "method": "_a13n/event",
                    "params": {
                        "version": 2,
                        "event": "citations",
                        "data": {
                            "messageId": "reply",
                            "citations": [{"sources": [{"kind": "web", "url": "https://example.test/legacy"}]}],
                            "replace": True,
                        },
                    },
                },
            ]
        return [{"jsonrpc": "2.0", "id": frame_id, "result": result}]

    peer = FramePeer(reply)
    script_local_peer(monkeypatch, args, lambda: peer)
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=config, instrumentation=None) as app:
        thread = await app.create_thread()
        async with app.watch_thread(root_thread_id=thread.thread_id) as watch:
            receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Review")
            live = []
            async with asyncio.timeout(12):
                while not any("Root reply" in repr(event.item) for event in live):
                    live.append(await watch.events.receive())
            assert "Owner notice" in repr(live)
            assert "with suffix" in repr(live)
            assert "Root reply" in repr(live)
            async with (
                app.watch_thread(root_thread_id=thread.thread_id) as reconnect,
                app.watch_thread(root_thread_id=thread.thread_id, guest=True) as guest,
            ):
                assert reconnect.root_stream is not None and guest.root_stream is not None
                snapshot = json.dumps(
                    [frame.model_dump(mode="json") for batch in reconnect.root_stream.batches() for frame in batch]
                )
                assert "Owner notice" in snapshot
                assert "Child message with suffix" in snapshot
                assert "Review helper" in snapshot and "peer-child" in snapshot
                assert "child_scan" in snapshot and "delegate" in snapshot
                projection = GuestToolEvents()
                guest_live = [projection.event(event.run_id, event) for event in live]
                guest_snapshot = repr(list(guest.root_stream.batches()))
                for private in (
                    "Owner notice",
                    "peer-child",
                    "Child message",
                    "Private tool result",
                    "private-argument",
                ):
                    assert private not in repr(guest_live)
                    assert private not in guest_snapshot
                assert "Root reply" in guest_snapshot
            await peer.incoming.put({"jsonrpc": "2.0", "id": prompt_ids[0], "result": {"stopReason": "end_turn"}})
            assert (await app.wait_root_operation(receipt.receipt_id)).status == "completed"
        page = await app.get_thread_transcript(thread_id=thread.thread_id)
        assert page.turns[-1].output_preview == "Root reply"
        retained = page.model_dump_json()
        assert retained.count("https://example.test/canonical") == 1
        assert "https://example.test/legacy" not in retained
        assert "Child message with suffix" in retained and "Owner notice" in retained
        assert "peer-child" in retained and "child_scan" in retained
        visible = guest_transcript(page).model_dump_json()
        assert "Root reply" in visible
        assert not any(
            value in visible for value in ("Child message", "Owner notice", "peer-child", "private-argument")
        )


async def test_acp_compaction_negotiation_projection_goal_semantics_and_context_invalidation(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.display_projection import original_window_text
    from a13n_harness_ui.goal import GoalCapability, GoalView, saved_goal
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
    from a13n_harness_ui.storage.display import read_display_windows
    from a13n_harness_ui.surfaces import RootOperationStatus

    # Non-completed compaction statuses must NOT trigger Goal restore audit.
    sessions = AcpSessions()
    try:
        turn = AcpTurn(
            sessions,
            _resource().model_copy(update={"args": (str(_PEER), "ui", "require-compaction-cap")}),
            "digest",
            AcpSessionSetup(cwd=str(tmp_path)),
            lambda _: None,
            goal=GoalCapability(GoalView(objective="Verify the work")),
        )
        executable = HarnessBuilder().build(AgentSpec(), output_type=str | None, plugins=(turn,))
        goal_result = await executable.run("goal-failed-compaction")
        assert goal_result.status == "completed"
        assert goal_result.output == "\n[GOAL_COMPLETE]"
        goal = saved_goal(goal_result.state)
        assert goal is not None and goal.status == "verified" and goal.iteration == 0
    finally:
        await sessions.close()

    # Full App flow: capability negotiation, transcript projection, live resident invalidation,
    # summary-less completed compaction, cancelled compaction, and persistence on failed turn.
    config = _ui_peer_config(tmp_path, "require-compaction-cap", "option-defaults")
    catalog = _pricing_catalog()
    monkeypatch.setattr("a13n_harness_ui.root_execution.get_current_pricing_catalog", lambda: catalog)
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=config, instrumentation=None) as app:
        thread = await app.create_thread()

        # Seed prior occupancy first.
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="observe")
        assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
        usage = await app.context_usage(thread.thread_id)
        assert (usage.latest_request_tokens, usage.context_window) == (24, 1000)
        assert usage.peer_reported_session_cost is None
        ledger_before = (await app.thread_usage(thread_id=thread.thread_id)).combined
        assert ledger_before.model_requests == 1 and ledger_before.unknown_model_costs == 0
        assert ledger_before.model_cost_usd > 0

        # Completed compaction without a newer usage_update invalidates stale occupancy and projects cleanly.
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="compact-live")
        assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
        usage = await app.context_usage(thread.thread_id)
        assert (usage.latest_request_tokens, usage.context_window) == (None, None)

        transcript = await app.get_thread_transcript(thread_id=thread.thread_id)
        assert transcript.turns[-1].output_preview == "Done after compact."
        previews = await app.get_thread_input_previews(thread_id=thread.thread_id)
        assert previews.turns[-1].turn_id == transcript.turns[-1].turn_id
        assert previews.turns[-1].output_preview == "Done after compact."
        assert usage.peer_reported_session_cost is not None
        assert usage.peer_reported_session_cost.model_dump() == {"amount": 2.5, "currency": "credits"}
        assert (await app.thread_usage(thread_id=thread.thread_id)).combined == ledger_before
        compaction_entry, compaction_index, compaction_part = next(
            (entry, idx, part)
            for entry in transcript.entries
            for idx, part in enumerate(entry.parts)
            if (part.metadata.model_extra or {}).get("operation_id") == "c-1"
        )
        extra = compaction_part.metadata.model_extra or {}
        assert compaction_part.text == "Part 1. Part 2."
        assert extra["a13n.context"] == "compaction"
        assert extra["a13n.context.state"] == "completed"
        assert extra["a13n.acp.observation"] == "a13n.acp.compaction"
        # original_window_text must not expose compaction summary as an ordinary assistant reply.
        stored_thread = await app._store.threads.get(thread.thread_id)
        assert stored_thread is not None and stored_thread.continuation is not None
        continuation = await app._store.read_continuation(
            thread.thread_id, stored_thread.continuation, include_display=True
        )
        assert continuation.display is not None
        windows = await read_display_windows(app._store.objects, continuation.display)
        assert original_window_text(windows, compaction_entry.position, compaction_index) is None

        # Summary-less completed compaction followed by newer usage_update refreshes occupancy.
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="compact-then-usage")
        assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
        usage = await app.context_usage(thread.thread_id)
        assert (usage.latest_request_tokens, usage.context_window) == (150, 1000)
        transcript = await app.get_thread_transcript(thread_id=thread.thread_id)
        c2 = next(
            part
            for entry in transcript.entries
            for part in entry.parts
            if (part.metadata.model_extra or {}).get("operation_id") == "c-2"
        )
        assert c2.text == ""
        assert (c2.metadata.model_extra or {})["a13n.context.state"] == "completed"

        # Cancelled compaction preserves existing context occupancy and projects cancelled state.
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="compact-cancelled")
        assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
        usage = await app.context_usage(thread.thread_id)
        assert (usage.latest_request_tokens, usage.context_window) == (150, 1000)
        transcript = await app.get_thread_transcript(thread_id=thread.thread_id)
        c_cancel = next(
            part
            for entry in transcript.entries
            for part in entry.parts
            if (part.metadata.model_extra or {}).get("operation_id") == "c-cancel"
        )
        assert (c_cancel.metadata.model_extra or {})["a13n.context.state"] == "cancelled"

        # Failed turn retains latest observed occupancy in DB via shielded finally persistence.
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="usage-then-fail")
        assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.failed
        # Session was retired on failure, so context_usage reads persisted DB state.
        usage = await app.context_usage(thread.thread_id)
        assert (usage.latest_request_tokens, usage.context_window) == (420, 1000)
        assert usage.peer_reported_session_cost is not None and usage.peer_reported_session_cost.amount == 3.5

        detail = await app.get_thread(thread.thread_id)
        await app.clear_thread_context(thread_id=thread.thread_id, expected_continuation_id=detail.continuation_id)
        assert (await app.context_usage(thread.thread_id)).peer_reported_session_cost is None
