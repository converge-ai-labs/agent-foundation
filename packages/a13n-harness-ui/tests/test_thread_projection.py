from __future__ import annotations

from typing import Literal
from unittest.mock import AsyncMock, Mock

import pytest
from a13n_harness_ui.composition import CompositionAcceptanceService
from a13n_harness_ui.root_run import RootRunCoordinator
from a13n_harness_ui.storage import LocalStore
from a13n_harness_ui.subagent_operator import HarnessUiSubagentOperator
from a13n_harness_ui.surfaces import TranscriptEntry, TranscriptPart
from a13n_harness_ui.terminal_projection import TerminalProjectionService
from a13n_harness_ui.thread_projection import ThreadProjectionService
from a13n_harness_ui.thread_service import ThreadService
from a13n_harness_ui.transcript_entries import _request_parts
from pydantic_ai.messages import RetryPromptPart, ToolReturnPart


@pytest.mark.parametrize(
    ("outcome", "content"),
    [
        pytest.param("success", "x" * (128 * 1024), id="success-large-text"),
        ("failed", "plain result"),
        ("denied", {"ok": False}),
        ("interrupted", None),
        ("retried", "try again"),
        ("skipped", "Tool not executed because a final result was reached."),
    ],
)
def test_saved_tool_result_preserves_native_outcome(
    outcome: Literal["success", "failed", "denied", "interrupted", "retried", "skipped"], content: object
) -> None:
    (part,) = _request_parts(
        ToolReturnPart(tool_name="view", tool_call_id="call-one", content=content, outcome=outcome)
    )
    assert part.kind == ("retry" if outcome == "retried" else "tool_result")
    assert part.tool_call_id == "call-one"
    assert part.outcome == outcome
    assert TranscriptPart.model_validate_json(part.model_dump_json()).outcome == outcome


def test_retry_remains_distinct_and_older_projection_accepts_missing_outcome() -> None:
    (part,) = _request_parts(RetryPromptPart(content="Invalid input", tool_name="edit", tool_call_id="call-one"))
    assert part.kind == "retry"
    assert part.text == "Invalid input"
    assert part.outcome is None
    assert TranscriptPart.model_validate({"kind": "tool_result", "value": "old"}).outcome is None


@pytest.mark.anyio
@pytest.mark.parametrize("length", [4097, 128 * 1024])
async def test_retained_review_accepts_transcript_text_and_preserves_truncation(length: int) -> None:
    (part,) = _request_parts(RetryPromptPart(tool_name="view", tool_call_id="call-one", content="审" * length))
    threads = Mock(spec=ThreadProjectionService)
    threads.transcript_entry = AsyncMock(
        return_value=TranscriptEntry(position=0, message_kind="request", parts=(part,))
    )
    projections = TerminalProjectionService(
        store=Mock(spec=LocalStore),
        configurations=Mock(spec=CompositionAcceptanceService),
        threads=threads,
        thread_links=None,
        thread_service=Mock(spec=ThreadService),
        root_runs=Mock(spec=RootRunCoordinator),
        children=Mock(spec=HarnessUiSubagentOperator),
        configuration_path=None,
        environments=None,
        resolver=None,
    )
    review = await projections.retained_review(
        thread_id="thread-one", expected_continuation_id="a" * 64, position=0, tool_call_id="call-one"
    )
    assert review.summary == part.text
    assert review.value == part.value
    assert review.truncated is part.text_truncated
    assert review.omitted is part.value_omitted


def test_owned_context_summaries_are_not_authored_user_messages() -> None:
    from a13n_harness_ui.transcript_entries import message_entry
    from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, UserPromptPart

    # Existing saved handoffs are recognized by producer metadata, never headings.
    entry = message_entry(
        0,
        ModelRequest(
            parts=[UserPromptPart("# Context Summary\n\n**Saved context**"), UserPromptPart("Internal restoration")],
            metadata={"a13n.context": "handoff"},
        ),
    )
    assert entry.parts[0].metadata.model_extra["a13n.context"] == "handoff"
    assert not entry.parts[1].metadata.display
    compact = message_entry(1, ModelResponse(parts=[TextPart("**Compacted**")], metadata={"keep": "compact"}))
    assert compact.parts[0].metadata.model_extra["a13n.context"] == "compaction"
    authored = message_entry(2, ModelRequest(parts=[UserPromptPart("# Context Summary\n\nMy own words")]))
    assert authored.parts[0].metadata.display
    assert not authored.parts[0].metadata.model_extra


def test_tool_attachment_visibility_survives_history_roundtrip_without_hiding_user_media() -> None:
    from a13n_harness.content import ContentItem, ContentMetadata, annotate_prompt
    from a13n_harness_ui.transcript_entries import message_entry
    from pydantic_ai.messages import BinaryContent, ModelMessagesTypeAdapter, ModelRequest, UserPromptPart

    image = BinaryContent(data=b"\x89PNG", media_type="image/png")
    messages = ModelMessagesTypeAdapter.validate_json(
        ModelMessagesTypeAdapter.dump_json(
            [
                annotate_prompt(
                    ModelRequest(
                        parts=[
                            ToolReturnPart(tool_name="view", tool_call_id="call-image", content="Image attached."),
                            UserPromptPart([image]),
                            # Even in a mixed request, genuine user/steering media stays visible.
                            UserPromptPart([image]),
                        ]
                    ),
                    1,
                    [ContentItem(image, ContentMetadata(display=False))],
                )
            ]
        )
    )
    entry = message_entry(0, messages[0])
    tool, attachment, authored = entry.parts
    assert tool.kind == "tool_result"
    assert tool.value == "Image attached."
    assert attachment.kind == "media"
    assert not attachment.metadata.display
    assert authored.kind == "media"
    assert authored.metadata.display


@pytest.mark.parametrize("kind", ["initial", "continuation", "display", "cleared"])
def test_inspection_reuses_native_history_and_preserves_display_context_split(kind, monkeypatch) -> None:
    from datetime import UTC, datetime

    import a13n_harness.state as state_module
    from a13n_harness import HarnessState
    from a13n_harness_ui.display_history import DisplayHistory, DisplayHistoryCollector
    from a13n_harness_ui.storage import Continuation, ObjectKind, ObjectRef, StoredThreadInitialState
    from a13n_harness_ui.storage.contracts import AgentResourceSource, Thread, ThreadConfiguration
    from a13n_harness_ui.storage.display import DisplayArchive
    from a13n_harness_ui.thread_projection import ThreadInspection, build_thread_inspection
    from pydantic_ai.messages import ModelRequest, ModelResponse, TextPart, UserPromptPart
    from pydantic_ai.usage import RequestUsage

    now = datetime.now(UTC)
    messages = (
        ModelRequest(parts=[UserPromptPart("Saved input")]),
        ModelResponse(parts=[TextPart("Saved answer")], usage=RequestUsage(input_tokens=7, output_tokens=3)),
    )
    state = HarnessState.new(thread_id="thread_one", message_history=messages if kind != "cleared" else ())
    display = None
    if kind in {"display", "cleared"}:
        display = DisplayHistoryCollector(messages).capture(messages, completed=True)
        if kind == "cleared":
            display = DisplayHistoryCollector((), DisplayHistory(items=display.items)).capture()
    composition = ObjectRef(object_kind=ObjectKind.run_composition, object_schema_version="1", logical_digest="a" * 64)
    initial = ObjectRef(object_kind=ObjectKind.thread_initial_state, object_schema_version="1", logical_digest="b" * 64)
    continuation = ObjectRef(object_kind=ObjectKind.continuation, object_schema_version="1", logical_digest="c" * 64)
    thread = Thread(
        thread_id="thread_one",
        created_at=now,
        updated_at=now,
        metadata_version=1,
        configuration=ThreadConfiguration(
            version=1, agent_source=AgentResourceSource(id="agent-one"), environment_profile_id="environment-native"
        ),
        initial_state=initial,
        continuation=None if kind == "initial" else continuation,
    )
    stored = (
        StoredThreadInitialState(harness_state=state, created_at=now)
        if kind == "initial"
        else Continuation(
            harness_release="test",
            run_composition=composition,
            harness_state=state,
            created_at=now,
            display=DisplayArchive(tail=display) if display is not None else None,
        )
    )
    decode = Mock(wraps=state_module.decode_messages)
    monkeypatch.setattr(state_module, "decode_messages", decode)
    inspection = build_thread_inspection(thread, stored)
    # Compact display does not decode another native history. Context and
    # token metadata reuse one native decode even with a saved presentation.
    assert decode.call_count == 1
    metadata = ThreadInspection.model_validate_json(inspection.metadata_json)
    assert metadata.context_empty is (kind == "cleared")
    assert metadata.latest_request_tokens == (None if kind == "cleared" else 10)
    entries = [TranscriptEntry.model_validate_json(value) for value in inspection.entries]
    assert [part.text for entry in entries for part in entry.parts] == ["Saved input", "Saved answer"]


def test_saved_tool_media_retains_order_and_never_reveals_supplements() -> None:
    from pydantic_ai.messages import ImageUrl

    (part,) = _request_parts(
        ToolReturnPart(
            tool_name="view",
            tool_call_id="media-call",
            content=[
                ["before", ImageUrl("https://example.com/public.png"), "after"],
                ImageUrl("https://example.com/private.png"),
            ],
            metadata={"a13n.tool-content": {"result_index": 0, "items": [{"display": False}]}},
        )
    )
    restored = TranscriptPart.model_validate_json(part.model_dump_json())
    assert restored.content_parts is not None
    assert [item["type"] for item in restored.content_parts] == ["text", "image", "text"]
    assert restored.content_parts[1]["source"]["value"] == "https://example.com/public.png"
    assert "private.png" not in restored.model_dump_json()


@pytest.mark.anyio
async def test_background_input_reads_latest_matching_tool_call() -> None:
    from types import SimpleNamespace

    thread = SimpleNamespace(thread_id="thread-one")
    header = SimpleNamespace(source_id="source-one")
    call = TranscriptEntry(
        position=6,
        message_kind="response",
        parts=(
            TranscriptPart(
                kind="tool_call", tool_call_id="reused", value={"command": "pnpm test --watch"}, value_omitted=True
            ),
        ),
    )
    store = Mock(spec=LocalStore)
    store.inspections = Mock()
    store.inspections.matching_entries = AsyncMock(return_value=(call.model_dump_json(),))
    projection = object.__new__(ThreadProjectionService)
    projection._store = store
    projection._required_thread = AsyncMock(return_value=thread)
    projection._inspection_header = AsyncMock(return_value=(thread, header))
    value, truncated = await projection.tool_execution_input("thread-one", "reused")
    assert value == '{"command": "pnpm test --watch"}' and truncated
    store.inspections.matching_entries.assert_awaited_once_with("thread-one", "source-one", "reused")


@pytest.mark.parametrize("truncated", [False, True])
def test_saved_reply_citations_keep_sources_when_anchor_exceeds_visible_text(truncated):
    from a13n_harness_ui.conversation import TRANSCRIPT_PREFIX_LIMIT
    from a13n_harness_ui.transcript_entries import _response_part
    from pydantic_ai.messages import Citation, ContentCitationAnchor, TextPart, WebCitationSource

    end = TRANSCRIPT_PREFIX_LIMIT + 2
    text = "🙂" * (end + 100 if truncated else end)
    source = WebCitationSource("https://example.com/spec", title="Spec")
    part = _response_part(
        TextPart(text, citations=[Citation([source], anchor=ContentCitationAnchor(start=end - 2, end=end))])
    )
    assert part.text_truncated is truncated
    assert part.text.startswith("🙂")
    [citation] = part.citations
    assert citation.sources[0].url == source.url
    if truncated:
        assert citation.anchor is None
    else:
        assert citation.anchor.end == end
    assert TranscriptPart.model_validate_json(part.model_dump_json()) == part


def test_saved_issue_1959_reply_keeps_unresolved_text_without_fabricated_sources():
    from a13n_harness_ui.transcript_entries import _response_part
    from pydantic_ai.messages import TextPart

    answer = "Answer\ue200cite\ue202turn0view0\ue201"
    part = _response_part(TextPart(answer))
    assert part.text == answer and part.citations == ()


def test_saved_acp_option_display_and_codex_subscription_projection() -> None:
    from a13n_harness_ui.acp_sessions import AcpSessionState
    from a13n_harness_ui.configuration.models import (
        ApiKeyAuthentication,
        CodexSubscriptionAuthentication,
        ModelResource,
    )
    from a13n_harness_ui.terminal_projection import _model_subscription_summary
    from a13n_harness_ui.thread_projection import _saved_acp_option_display

    labeled = AcpSessionState(
        digest="d",
        thread_id="t",
        options={"engine": "custom-m", "effort": "max"},
        option_labels={"engine": "Custom Engine", "effort": "Maximum"},
        display_option_ids={"model": "engine", "thinking": "effort"},
    )
    assert _saved_acp_option_display(labeled) == ("Custom Engine", "custom-m", "Maximum")

    legacy = AcpSessionState(
        digest="d",
        thread_id="t",
        options={"model": "a", "reasoning_effort": "high"},
    )
    assert _saved_acp_option_display(legacy) == ("a", "a", "high")

    api_model = ModelResource(
        schema_version="1",
        kind="model",
        id="model-api",
        name="API",
        route="openai-codex:gpt-5.4",
        authentication=ApiKeyAuthentication(kind="api_key", env="OPENAI_API_KEY"),
    )
    default_codex = ModelResource(
        schema_version="1",
        kind="model",
        id="model-codex-default",
        name="Codex Default",
        route="openai-codex:gpt-5.4",
        authentication=CodexSubscriptionAuthentication(kind="codex_subscription"),
    )
    grouped_codex = ModelResource(
        schema_version="1",
        kind="model",
        id="model-codex-work",
        name="Codex Work",
        route="openai-codex:gpt-5.4",
        authentication=CodexSubscriptionAuthentication(kind="codex_subscription", group="codex-work"),
    )
    assert _model_subscription_summary(api_model) is None
    assert _model_subscription_summary(default_codex) is not None
    assert _model_subscription_summary(default_codex).model_dump() == {
        "provider": "codex",
        "group_id": "codex-default",
    }
    assert _model_subscription_summary(grouped_codex) is not None
    assert _model_subscription_summary(grouped_codex).model_dump() == {
        "provider": "codex",
        "group_id": "codex-work",
    }
