"""Bounded owner-only answer receipts for async structured questions."""

from __future__ import annotations

import json
from collections.abc import Iterable, Mapping, Sequence
from typing import TYPE_CHECKING

from pydantic import BaseModel, ConfigDict, JsonValue, ValidationError

if TYPE_CHECKING:
    from a13n_harness.tool_execution import StoredToolExecution

QUESTION_RECEIPTS_KEY = "question_receipts"
_COMPLETION_SOURCE_ID = "tool_execution.completion"
MAX_RECEIPT_BYTES = 12 * 1024
MAX_TOTAL_RECEIPTS_BYTES = 24 * 1024
_MAX_QUESTION_CHARS = 2_048
_MAX_ANSWER_CHARS = 2_048
_MAX_DESCRIPTION_CHARS = 512
_MAX_RESPONSE_CHARS = 4_096


class AsyncQuestionAnswer(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    label: str
    description: str | None = None


class AsyncQuestionReceiptItem(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    header: str
    question: str
    answers: tuple[AsyncQuestionAnswer, ...] = ()


class AsyncQuestionReceipt(BaseModel):
    model_config = ConfigDict(frozen=True, extra="ignore")

    execution_id: str
    questions: tuple[AsyncQuestionReceiptItem, ...] = ()
    response: str | None = None
    truncated: bool = False


def _truncate_chars(text: str, limit: int) -> tuple[str, bool]:
    if len(text) <= limit:
        return text, False
    if limit <= 1:
        return "…", True
    return text[: limit - 1].rstrip() + "…", True


def _serialize_receipt(receipt: AsyncQuestionReceipt) -> dict[str, JsonValue]:
    questions: list[JsonValue] = []
    for item in receipt.questions:
        answers: list[JsonValue] = []
        for answer in item.answers:
            entry: dict[str, JsonValue] = {"label": answer.label}
            if answer.description:
                entry["description"] = answer.description
            answers.append(entry)
        questions.append(
            {
                "header": item.header,
                "question": item.question,
                "answers": answers,
            }
        )
    payload: dict[str, JsonValue] = {
        "execution_id": receipt.execution_id,
        "questions": questions,
    }
    if receipt.response:
        payload["response"] = receipt.response
    if receipt.truncated:
        payload["truncated"] = True
    return payload


def _json_byte_size(value: object) -> int:
    return len(json.dumps(value, ensure_ascii=False, separators=(",", ":")).encode("utf-8"))


def _shrink_receipt(receipt: AsyncQuestionReceipt, budget: int) -> dict[str, JsonValue]:
    payload = _serialize_receipt(receipt)
    if _json_byte_size(payload) <= budget:
        return payload

    # Drop optional option descriptions first to preserve full questions and answers.
    stripped = AsyncQuestionReceipt(
        execution_id=receipt.execution_id,
        questions=tuple(
            AsyncQuestionReceiptItem(
                header=item.header,
                question=item.question,
                answers=tuple(AsyncQuestionAnswer(label=answer.label) for answer in item.answers),
            )
            for item in receipt.questions
        ),
        response=receipt.response,
        truncated=True,
    )
    payload = _serialize_receipt(stripped)
    if _json_byte_size(payload) <= budget:
        return payload

    # Progressively tighten field lengths until the serialized receipt fits cleanly.
    for text_limit in (512, 256, 128, 64, 32):
        compact_items = []
        for item in stripped.questions:
            question_text, _ = _truncate_chars(item.question, text_limit)
            compact_answers = tuple(
                AsyncQuestionAnswer(label=_truncate_chars(answer.label, text_limit)[0]) for answer in item.answers
            )
            compact_items.append(
                AsyncQuestionReceiptItem(
                    header=_truncate_chars(item.header, min(32, text_limit))[0],
                    question=question_text,
                    answers=compact_answers,
                )
            )
        compact_response = _truncate_chars(stripped.response, text_limit)[0] if stripped.response else None
        candidate = _serialize_receipt(
            AsyncQuestionReceipt(
                execution_id=receipt.execution_id,
                questions=tuple(compact_items),
                response=compact_response,
                truncated=True,
            )
        )
        if _json_byte_size(candidate) <= budget:
            return candidate

    return {
        "execution_id": receipt.execution_id,
        "questions": [],
        "truncated": True,
    }


def build_question_receipt(
    execution: StoredToolExecution, *, max_bytes: int = MAX_RECEIPT_BYTES
) -> dict[str, JsonValue] | None:
    """Build a bounded structured receipt from a succeeded async question execution."""
    from a13n_harness.toolsets.interaction import (
        ASK_USER_QUESTION_KIND,
        AskUserQuestionRequest,
        UserQuestionAnswers,
    )

    record, external = execution.record, execution.external
    if external is None or record.external_kind != ASK_USER_QUESTION_KIND or record.status != "succeeded":
        return None
    try:
        request = AskUserQuestionRequest.model_validate(external.arguments)
        answers = UserQuestionAnswers.model_validate(execution.result)
    except ValidationError:
        return None

    truncated = False
    items: list[AsyncQuestionReceiptItem] = []
    for question in request.questions:
        raw_answer = answers.answers.get(question.question)
        if raw_answer is None:
            continue
        selected_values = (raw_answer,) if isinstance(raw_answer, str) else raw_answer
        option_descriptions = {option.label: option.description for option in question.options}
        question_text, q_trimmed = _truncate_chars(question.question, _MAX_QUESTION_CHARS)
        truncated |= q_trimmed
        rendered_answers: list[AsyncQuestionAnswer] = []
        for value in selected_values:
            label, l_trimmed = _truncate_chars(value, _MAX_ANSWER_CHARS)
            truncated |= l_trimmed
            raw_desc = option_descriptions.get(value)
            description: str | None = None
            if raw_desc:
                description, d_trimmed = _truncate_chars(raw_desc, _MAX_DESCRIPTION_CHARS)
                truncated |= d_trimmed
            rendered_answers.append(AsyncQuestionAnswer(label=label, description=description))
        items.append(
            AsyncQuestionReceiptItem(
                header=question.header,
                question=question_text,
                answers=tuple(rendered_answers),
            )
        )

    response_text: str | None = None
    if answers.response:
        response_text, r_trimmed = _truncate_chars(answers.response, _MAX_RESPONSE_CHARS)
        truncated |= r_trimmed

    if not items and not response_text:
        return None

    receipt = AsyncQuestionReceipt(
        execution_id=record.execution_id,
        questions=tuple(items),
        response=response_text,
        truncated=truncated,
    )
    return _shrink_receipt(receipt, max_bytes)


def bound_question_receipts(
    executions: Iterable[StoredToolExecution], *, max_total_bytes: int = MAX_TOTAL_RECEIPTS_BYTES
) -> tuple[dict[str, JsonValue], ...]:
    """Collect bounded receipts for one coalesced completion batch."""
    from a13n_harness.toolsets.interaction import ASK_USER_QUESTION_KIND

    eligible = [
        execution
        for execution in executions
        if execution.external is not None
        and execution.record.external_kind == ASK_USER_QUESTION_KIND
        and execution.record.status == "succeeded"
    ]
    if not eligible:
        return ()
    per_receipt = min(MAX_RECEIPT_BYTES, max(512, max_total_bytes // len(eligible)))
    receipts: list[dict[str, JsonValue]] = []
    used = 2  # JSON array brackets
    for execution in eligible:
        remaining = max_total_bytes - used - (1 if receipts else 0)
        if remaining < 256:
            break
        receipt = build_question_receipt(execution, max_bytes=min(per_receipt, remaining))
        if receipt is None:
            continue
        size = _json_byte_size(receipt) + (1 if receipts else 0)
        if used + size > max_total_bytes:
            continue
        used += size
        receipts.append(receipt)
    return tuple(receipts)


def question_receipts_from_metadata(metadata: object) -> tuple[AsyncQuestionReceipt, ...]:
    """Extract validated async question receipts from completion metadata only."""
    raw: Mapping[str, object] | None = None
    source_id: object = None
    if isinstance(metadata, Mapping):
        raw = metadata
        source_id = metadata.get("source_id")
    elif isinstance(metadata, BaseModel):
        dumped = metadata.model_dump(mode="python")
        source_id = dumped.get("source_id")
        if isinstance(metadata.model_extra, Mapping):
            raw = metadata.model_extra
    if raw is None or source_id != _COMPLETION_SOURCE_ID:
        return ()
    harness_ui = raw.get("harness_ui")
    if not isinstance(harness_ui, Mapping):
        return ()
    entries = harness_ui.get(QUESTION_RECEIPTS_KEY)
    if not isinstance(entries, Sequence) or isinstance(entries, (str, bytes)):
        return ()
    receipts: list[AsyncQuestionReceipt] = []
    seen: set[str] = set()
    for entry in entries:
        if not isinstance(entry, Mapping):
            continue
        try:
            receipt = AsyncQuestionReceipt.model_validate(entry)
        except ValidationError:
            continue
        if not receipt.execution_id or receipt.execution_id in seen:
            continue
        if not receipt.questions and not receipt.response and not receipt.truncated:
            continue
        seen.add(receipt.execution_id)
        receipts.append(receipt)
    return tuple(receipts)


def format_tui_question_receipt(receipt: AsyncQuestionReceipt) -> tuple[str, str]:
    """Format one async question receipt into (concise_preview, detailed_body) for TUI."""
    concise_lines: list[str] = []
    detail_lines: list[str] = [f"ask_user_question_async | answered | {receipt.execution_id}"]

    for item in receipt.questions:
        if concise_lines:
            concise_lines.append("")
        detail_lines.append("")
        concise_lines.append(f"Answered · {item.header}")
        concise_lines.append(item.question)
        detail_lines.append(f"{item.header}: {item.question}")
        for answer in item.answers:
            concise_lines.append(f"→ {answer.label}")
            detail_lines.append(f"  → {answer.label}")
            if answer.description:
                detail_lines.append(f"    {answer.description}")

    if receipt.response:
        if concise_lines:
            concise_lines.append("")
        detail_lines.append("")
        concise_lines.append("Answered · Response")
        concise_lines.append(f"→ {receipt.response}")
        detail_lines.append(f"Response: {receipt.response}")

    if not concise_lines:
        concise_lines.append("Answered question")
    if receipt.truncated:
        concise_lines.append("[Shortened for display]")
        detail_lines.append("")
        detail_lines.append("Some answer text was shortened for display.")

    return "\n".join(concise_lines), "\n".join(detail_lines) + "\n"
