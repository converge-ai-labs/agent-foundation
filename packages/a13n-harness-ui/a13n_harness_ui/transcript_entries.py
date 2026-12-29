"""Pure transcript entry and turn projections from native messages."""

from __future__ import annotations

import json

from a13n_harness.content import ContentItem, prompt_content, request_input_content
from a13n_harness.model_context import user_prompt_content
from a13n_harness.tools._output import tool_execution_value
from a13n_stream_protocol import tool_result_content
from a13n_stream_protocol.citations import project_citations
from a13n_stream_protocol.messages import ContentMetadata, project_input_content
from pydantic import JsonValue, TypeAdapter, ValidationError
from pydantic_ai.messages import (
    InstructionBaselinePart,
    InstructionDeltaPart,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    NativeToolCallPart,
    NativeToolReturnPart,
    RetryFeedbackPart,
    RetryPromptPart,
    SystemPromptPart,
    TextPart,
    ThinkingPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)

from a13n_harness_ui.background_input import ACTIVITY_SOURCES, BACKGROUND_NOTICE_SOURCES, thread_message_metadata
from a13n_harness_ui.conversation import (
    TRANSCRIPT_PREFIX_LIMIT,
    TRANSCRIPT_TEXT_LIMIT,
    TRANSCRIPT_TRUNCATION,
    excerpt_text,
    input_excerpt,
)
from a13n_harness_ui.errors import ThreadError
from a13n_harness_ui.mcp_apps.models import app_references
from a13n_harness_ui.surfaces import TranscriptEntry, TranscriptPart, TranscriptTurn
from a13n_harness_ui.tool_evidence import applied_edit, host_locations
from a13n_harness_ui.tool_images import tool_image_unavailable, tool_images

_MAX_JSON_BYTES = 64 * 1024
_JSON_ADAPTER = TypeAdapter(JsonValue)


def additional_input_count(messages: tuple[ModelMessage, ...]) -> int:
    identities: set[tuple[str, str | int]] = set()
    for position, message in enumerate(messages):
        metadata = message.metadata or {}
        if (
            not isinstance(message, ModelRequest)
            or "a13n.steering-run" not in metadata
            or metadata.get("a13n.context")
            or metadata.get("a13n.steering-source") in ACTIVITY_SOURCES
        ):
            continue
        visible = [
            projected[1]
            for item in request_input_content(message)
            if (projected := project_input_content(item)) is not None
            and projected[1].display
            and (projected[1].model_extra or {}).get("a13n.steering-source") not in ACTIVITY_SOURCES
        ]
        if not visible:
            continue
        identity = metadata.get("a13n.steering-input")
        source = next((part.source_id for part in visible if part.source_id), None)
        if isinstance(identity, str):
            identities.add(("input", identity))
        elif source:
            identities.add(("source", source))
        else:
            # Legacy steering has no input identity; each request is one submission.
            identities.add(("request", position))
    return len(identities)


def transcript_inputs(history: tuple[ModelMessage, ...], position_offset: int = 0) -> list[tuple[int, str, str, bool]]:
    inputs: list[tuple[int, str, str, bool]] = []
    for position, message in enumerate(history):
        metadata = message.metadata or {}
        if (
            not isinstance(message, ModelRequest)
            or "a13n.steering-run" in metadata
            or metadata.get("a13n.context")
            or metadata.get("a13n.steering-source") in BACKGROUND_NOTICE_SOURCES
        ):
            continue
        content = request_input_content(message)
        preview = input_excerpt(content)
        if not preview:
            continue
        source = next(
            (
                projected[1].source_id
                for item in content
                if (projected := project_input_content(item)) is not None
                and projected[1].display
                and projected[1].source_id
            ),
            None,
        )
        thread_message = any(thread_message_metadata(item.metadata.model_dump()) for item in content)
        inputs.append(
            (position, source or f"entry:{position_offset + position}", excerpt_text(preview, 512), thread_message)
        )
    return inputs


def transcript_turns(
    history: tuple[ModelMessage, ...],
    completed: tuple[int, ...] = (),
    *,
    position_offset: int = 0,
) -> tuple[TranscriptTurn, ...]:
    """Project input boundaries from retained native metadata, never text matching."""
    inputs = transcript_inputs(history, position_offset)
    turns: list[TranscriptTurn] = []
    completed_set = set(completed)
    for index, (position, identity, preview, thread_message) in enumerate(inputs):
        end = inputs[index + 1][0] if index + 1 < len(inputs) else len(history)
        # Completion is recorded only by successful saved execution. A later
        # resume/checkpoint makes an old result provisional, not a completed turn.
        final_position = end - 1 if end - 1 in completed_set else None
        messages = history[position:end]
        closing = messages[-1]
        # A readable closing response is not proof of successful execution.
        # Legacy histories lack completion markers, but must not lose their answer
        # when execution details are manually collapsed or paged separately.
        output_position = (
            end - 1
            if isinstance(closing, ModelResponse)
            and closing.state == "complete"
            and not (closing.metadata or {}).get("a13n.context")
            and (closing.metadata or {}).get("keep") != "compact"
            and not any(isinstance(part, (ToolCallPart, NativeToolCallPart)) for part in closing.parts)
            and any(isinstance(part, TextPart) and part.content.strip() for part in closing.parts)
            else None
        )
        if final_position is not None:
            output_position = final_position
        output_preview = (
            excerpt_text(" ".join(part.content for part in closing.parts if isinstance(part, TextPart)), 512)
            if output_position is not None
            else None
        )
        turns.append(
            TranscriptTurn(
                turn_id=identity,
                thread_message=thread_message,
                input_position=position,
                end_position=end,
                final_position=final_position,
                output_position=output_position,
                output_preview=output_preview,
                app_positions=tuple(
                    position + offset
                    for offset, message in enumerate(messages)
                    if any(isinstance(part, ToolReturnPart) and app_references(part) for part in message.parts)
                ),
                preview=preview,
                timestamp=history[position].timestamp,
                tool_count=sum(
                    isinstance(part, (ToolCallPart, NativeToolCallPart))
                    for message in messages
                    for part in message.parts
                ),
                steering_count=additional_input_count(messages),
            )
        )
    return tuple(turns)


def message_entry(position: int, message: ModelMessage) -> TranscriptEntry:
    if isinstance(message, ModelRequest):
        parts = tuple(
            part
            for index, source in enumerate(message.parts)
            for part in _request_parts(
                source, prompt_content(message, index) if isinstance(source, UserPromptPart) else None
            )
        )
        if (message.metadata or {}).get("a13n.context") == "handoff":
            # The owned handoff request contains the summary first, followed by
            # internal restoration instructions. Retained user requests are separate.
            summary_seen = False
            projected: list[TranscriptPart] = []
            for part in parts:
                if part.kind == "user" and not summary_seen:
                    projected.append(
                        part.model_copy(
                            update={
                                "metadata": ContentMetadata.from_native(
                                    {
                                        **part.metadata.model_dump(),
                                        "a13n.context": "handoff",
                                    }
                                )
                            }
                        )
                    )
                    summary_seen = True
                else:
                    projected.append(part.model_copy(update={"metadata": ContentMetadata(display=False)}))
            parts = tuple(projected)
        return TranscriptEntry(
            position=position,
            message_kind="request",
            timestamp=message.timestamp,
            parts=parts,
        )
    if isinstance(message, ModelResponse):
        if (message.metadata or {}).get("keep") == "compact":
            return TranscriptEntry(
                position=position,
                message_kind="response",
                timestamp=message.timestamp,
                parts=tuple(
                    _response_part(part).model_copy(
                        update={
                            **(
                                {
                                    "text": part.content,
                                    "text_truncated": False,
                                    "citations": project_citations(part.citations, text_length=len(part.content)),
                                }
                                if isinstance(part, TextPart)
                                else {}
                            ),
                            "metadata": ContentMetadata.from_native(
                                {
                                    "a13n.context": "compaction",
                                    **(
                                        {"operation_id": message.metadata["operation_id"]}
                                        if message.metadata and "operation_id" in message.metadata
                                        else {}
                                    ),
                                }
                            ),
                        }
                    )
                    for part in message.parts
                ),
            )
        return TranscriptEntry(
            position=position,
            message_kind="response",
            timestamp=message.timestamp,
            parts=tuple(_response_part(part) for part in message.parts),
        )
    raise ThreadError("Thread history contains an unsupported message.", code="thread_history_invalid")


def _request_parts(part: object, content_items: list[ContentItem] | None = None) -> tuple[TranscriptPart, ...]:
    if isinstance(part, (InstructionBaselinePart, InstructionDeltaPart)):
        return ()
    if isinstance(part, SystemPromptPart):
        return (TranscriptPart(kind="system", text=_bounded_text(part.content)),)
    if isinstance(part, UserPromptPart):
        return tuple(
            TranscriptPart(
                kind="media" if metadata.media else "user",
                text=content
                if isinstance(content, str) and (metadata.model_extra or {}).get("a13n.context") == "handoff"
                else _bounded_text(content if isinstance(content, str) else json.dumps(content, ensure_ascii=False)),
                metadata=metadata.model_copy(deep=True),
            )
            for item in (content_items if content_items is not None else user_prompt_content(part))
            if (projected := project_input_content(item)) is not None
            for content, metadata in (projected,)
        )
    if isinstance(part, ToolReturnPart):
        execution_value = tool_execution_value(part.content, part.metadata)
        content = tool_result_content(execution_value)
        parts = [item.model_dump(mode="json", by_alias=True) for item in content] if isinstance(content, list) else []
        value, omitted = bounded_json(parts if isinstance(content, list) else execution_value)
        retry_text = (
            (part.content if isinstance(part.content, str) else "Tool input validation failed.")
            if part.outcome == "retried"
            else None
        )
        return (
            TranscriptPart(
                kind="retry" if retry_text is not None else "tool_result",
                text=_bounded_text(retry_text) if retry_text is not None else None,
                text_truncated=retry_text is not None and len(retry_text) > TRANSCRIPT_TEXT_LIMIT,
                tool_name=part.tool_name,
                tool_call_id=part.tool_call_id,
                outcome=part.outcome,
                applied_edit=applied_edit(part),
                host_locations=host_locations(part),
                tool_images=tool_images(part),
                mcp_apps=app_references(part),
                tool_image_unavailable=tool_image_unavailable(part),
                content_parts=tuple(parts) if not omitted else (),
                value=None if isinstance(content, list) else value,
                value_omitted=omitted,
            ),
        )
    if isinstance(part, RetryFeedbackPart):
        text = part.content if isinstance(part.content, str) else "Model output validation failed."
        return (
            TranscriptPart(kind="retry", text=_bounded_text(text), text_truncated=len(text) > TRANSCRIPT_TEXT_LIMIT),
        )
    if isinstance(part, RetryPromptPart):
        text = part.content if isinstance(part.content, str) else "Tool input validation failed."
        return (
            TranscriptPart(
                kind="retry",
                text=_bounded_text(text),
                text_truncated=len(text) > TRANSCRIPT_TEXT_LIMIT,
                tool_name=part.tool_name,
                tool_call_id=part.tool_call_id,
            ),
        )
    return (TranscriptPart(kind="other", text=type(part).__name__),)


def _response_part(part: object) -> TranscriptPart:
    if isinstance(part, TextPart):
        truncated = len(part.content) > TRANSCRIPT_TEXT_LIMIT
        return TranscriptPart(
            kind="assistant",
            text=_bounded_text(part.content),
            text_truncated=truncated,
            citations=project_citations(
                part.citations, text_length=TRANSCRIPT_PREFIX_LIMIT if truncated else len(part.content)
            ),
        )
    if isinstance(part, ThinkingPart):
        return TranscriptPart(kind="thinking", text=_bounded_text(part.content), provider=part.provider_name)
    if isinstance(part, NativeToolReturnPart):
        value, omitted = bounded_json(part.content)
        return TranscriptPart(
            kind="tool_result",
            tool_name=part.tool_name,
            tool_call_id=part.tool_call_id,
            provider=part.provider_name or "provider",
            outcome=part.outcome,
            value=value,
            value_omitted=omitted,
        )
    if isinstance(part, (ToolCallPart, NativeToolCallPart)):
        value, omitted = bounded_json(part.args)
        return TranscriptPart(
            kind="tool_call",
            provider=(part.provider_name or "provider") if isinstance(part, NativeToolCallPart) else None,
            tool_name=part.tool_name,
            tool_call_id=part.tool_call_id,
            value=value,
            value_omitted=omitted,
        )
    return TranscriptPart(kind="other", text=type(part).__name__)


def _bounded_text(value: str) -> str:
    if len(value) <= TRANSCRIPT_TEXT_LIMIT:
        return value
    return value[:TRANSCRIPT_PREFIX_LIMIT] + TRANSCRIPT_TRUNCATION


def bounded_json(value: object) -> tuple[JsonValue | None, bool]:
    try:
        projected = _JSON_ADAPTER.validate_python(value)
        encoded = json.dumps(projected, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    except (TypeError, ValueError, ValidationError):
        return None, True
    if len(encoded) > _MAX_JSON_BYTES:
        return None, True
    return projected, False
