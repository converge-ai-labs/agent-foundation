"""Allowlisted ACP diagnostics; provider and context payloads stay private."""

from __future__ import annotations

from typing import Any

from a13n_stream_protocol.citations import project_citations
from acp.schema import SessionUpdateNotice

from a13n_harness_ui.acp_tools import json_preview, json_size
from a13n_harness_ui.session_mcp import PROFILE

# Keyed by the actual Harness source as well as its typed discriminator.
_FIELDS: dict[tuple[str, str], tuple[str, ...]] = {
    ("lifecycle", "model_request_started"): ("request_id", "request_index", "message_count"),
    ("lifecycle", "model_request_transport"): ("request_id", "request_index", "transport"),
    ("lifecycle", "model_request_completed"): ("request_id", "request_index"),
    ("lifecycle", "model_request_failed"): ("request_id", "request_index", "error_code", "status_code"),
    ("lifecycle", "steering_input_enqueued"): ("enqueue_id", "source", "references", "handoff_requested"),
    ("context", "context_snapshot"): ("request_index", "request_tokens", "trigger_tokens"),
    ("context", "environment_changed"): ("sequence", "kind", "name", "previous_default", "current_default"),
    ("context", "handoff_started"): ("operation_id",),
    ("context", "handoff_prepared"): ("operation_id", "summary_size", "files_count"),
    ("context", "handoff_completed"): ("operation_id",),
    ("context", "handoff_failed"): ("operation_id", "error_code", "failed_phase", "retryable"),
    ("recovery", "model_retry_scheduled"): ("attempt", "max_attempts", "delay_seconds", "reason"),
    ("recovery", "context_recovery"): ("before_chars", "after_chars", "omitted_fragments", "outcome"),
    ("diagnostic", "codeact_execution_started"): ("execution_id", "outer_tool_call_id", "kind", "source_digest"),
    ("diagnostic", "codeact_execution_completed"): (
        "execution_id",
        "status",
        "duration_ms",
        "call_count",
        "cumulative_bytes",
        "error_type",
        "side_effect_uncertain",
    ),
    ("diagnostic", "codeact_tool_call_started"): (
        "execution_id",
        "nested_tool_call_id",
        "ordinal",
        "canonical_tool_name",
        "sandbox_tool_name",
    ),
    ("diagnostic", "codeact_tool_call_completed"): (
        "execution_id",
        "nested_tool_call_id",
        "outcome",
        "duration_ms",
        "value_bytes",
        "error_type",
        "side_effect_uncertain",
    ),
}

_NOTICE: dict[str, tuple[str, str]] = {
    "model_retry_scheduled": ("warning", "Model request retry scheduled"),
    "context_recovery": ("warning", "Recovering the model context"),
    "handoff_started": ("info", "Context handoff started"),
    "handoff_completed": ("info", "Context handoff completed"),
    "handoff_failed": ("warning", "Context handoff failed"),
}


def diagnostic(name: object, payload: dict[str, Any]) -> tuple[str, dict[str, Any]] | None:
    if (
        not isinstance(name, str)
        or not name.startswith("a13n.harness.")
        or not isinstance(kind := payload.get("type"), str)
    ):
        return None
    keys = _FIELDS.get((name.removeprefix("a13n.harness."), kind))
    if keys is None:
        return None
    data, _ = json_preview({key: payload[key] for key in keys if key in payload}, limit=16 * 1024)
    return kind, data if isinstance(data, dict) else {}


def notice(kind: str, data: dict[str, Any]) -> SessionUpdateNotice | None:
    if (presentation := _NOTICE.get(kind)) is None:
        return None
    severity, title = presentation
    description = None
    if kind == "model_retry_scheduled":
        description = f"Attempt {data.get('attempt', '?')} of {data.get('max_attempts', '?')}."
    return SessionUpdateNotice(
        severity=severity, title=title, description=description, field_meta={PROFILE: {"event": kind}}
    )


def citation_data(value: object) -> dict[str, Any] | None:
    if not isinstance(value, dict) or not isinstance(message_id := value.get("message_id"), str):
        return None
    raw = value.get("citations")
    if not isinstance(raw, list):
        return None
    items = []
    for citation in project_citations(raw)[:16]:
        item = citation.model_dump(mode="json")
        if json_size([*items, item]) > 16 * 1024:
            break
        items.append(item)
    if raw and not items:
        return None
    return {"messageId": message_id, "citations": items, "replace": value.get("replace") is True}
