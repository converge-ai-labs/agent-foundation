"""Read-only projections for ACP extensions understood by Harness UI."""

from __future__ import annotations

import json
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from a13n_harness._json import redact_bearer
from a13n_harness.acp import AcpSessionRuntime, AcpUpdate
from a13n_harness.acp.profile import PROFILE, PROFILE_VERSION
from a13n_harness.context_breakdown import ContextBreakdown
from a13n_stream_protocol.acp import AcpRunStream
from acp import schema

from a13n_harness_ui.surfaces import PeerSessionCost, PeerUsageCoverage

TERMINAL_PREVIEW_BYTES = 8 * 1024
# The canonical measure_context producer budgets 24 KiB for entries, before the envelope.
_CONTEXT_BREAKDOWN_BYTES = 48 * 1024


def client_metadata() -> dict[str, Any]:
    return {"terminal_output": True, PROFILE: {"version": PROFILE_VERSION, "events": True, "contextBreakdown": True}}


def peer_tier(runtime: AcpSessionRuntime) -> str | None:
    agy = (runtime.session_meta or {}).get("antigravity")
    tier = agy.get("tier") if isinstance(agy, dict) else None
    if isinstance(tier, dict) and isinstance(name := tier.get("name"), str):
        return redact_bearer(" ".join(name.split())[:128]) or None
    return None


def peer_cost(runtime: AcpSessionRuntime) -> PeerSessionCost | None:
    cost = runtime.client.reported_session_cost
    if cost is not None:
        return PeerSessionCost(amount=cost.amount, currency=cost.currency.strip())
    return None


def profile_enabled(runtime: AcpSessionRuntime) -> bool:
    profile = (runtime.initialization.field_meta or {}).get(PROFILE)
    return isinstance(profile, dict) and type(profile.get("version")) is int and profile["version"] == PROFILE_VERSION


def usage_coverage(value: object, previous: PeerUsageCoverage | None) -> PeerUsageCoverage | None:
    if not isinstance(value, dict):
        return previous
    fields: dict[str, Any] = {}
    usage = value.get("usage")
    combined = usage.get("combined") if isinstance(usage, dict) else None
    if isinstance(combined, dict):
        if isinstance(partial := combined.get("costPartial"), bool):
            fields["cost_partial"] = partial
        if type(unknown := combined.get("unknownModelCosts")) is int and unknown >= 0:
            fields["unknown_model_costs"] = unknown
    context = value.get("context")
    if isinstance(context, dict) and "contextBreakdown" in context:
        raw = context["contextBreakdown"]
        fields["context_breakdown"] = None
        if isinstance(raw, dict):
            try:
                if len(json.dumps(raw, ensure_ascii=False).encode()) <= _CONTEXT_BREAKDOWN_BYTES:
                    fields["context_breakdown"] = ContextBreakdown.model_validate(raw)
            except ValueError:
                pass
    if not fields:
        return previous
    return (previous or PeerUsageCoverage()).model_copy(update=fields)


@dataclass(slots=True)
class _TerminalPreview:
    terminal_id: str
    cwd: str | None = None
    text: str = ""
    truncated: bool = False
    exited: bool = False
    exit_code: int | None = None
    signal: str | None = None
    escape: str = ""

    def append(self, data: str) -> None:
        # Track incomplete control sequences across chunks without retaining their payload.
        plain = []
        for char in data:
            if self.escape == "esc":
                self.escape = {
                    "[": "csi",
                    "]": "string",
                    "P": "string",
                    "X": "string",
                    "^": "string",
                    "_": "string",
                }.get(char, "")
                if " " <= char <= "/":
                    self.escape = "intermediate"
            elif self.escape == "csi":
                if "@" <= char <= "~":
                    self.escape = ""
            elif self.escape == "intermediate":
                if "0" <= char <= "~":
                    self.escape = ""
            elif self.escape in {"string", "string-esc"}:
                if char in {"\a", "\x9c"} or (self.escape == "string-esc" and char == "\\"):
                    self.escape = ""
                else:
                    self.escape = "string-esc" if char == "\x1b" else "string"
            elif char == "\x1b":
                self.escape = "esc"
            elif char == "\x9b":
                self.escape = "csi"
            elif char in "\x90\x98\x9d\x9e\x9f":
                self.escape = "string"
            elif char in "\t\n" or (char >= " " and not "\x7f" <= char <= "\x9f"):
                plain.append(char)
        # Bearer masking is best effort on the retained text, not a streaming credential boundary.
        encoded = redact_bearer(self.text + "".join(plain)).encode("utf-8", errors="replace")
        if len(encoded) > TERMINAL_PREVIEW_BYTES:
            self.truncated = True
        self.text = encoded[-TERMINAL_PREVIEW_BYTES:].decode("utf-8", errors="ignore")

    def snapshot(self) -> dict[str, Any]:
        return {
            "text": self.text,
            "cwd": self.cwd,
            "truncated": self.truncated,
            "exited": self.exited,
            "exitCode": self.exit_code,
            "signal": self.signal,
        }


@dataclass(slots=True)
class PeerToolDisplay:
    """One display scope. A terminal ID can only update the tool that introduced it."""

    terminals: dict[str, _TerminalPreview] = field(default_factory=dict)
    owners: dict[str, str] = field(default_factory=dict)

    def update(self, stream: AcpRunStream, update: AcpUpdate) -> None:
        if not isinstance(update, schema.ToolCallStart | schema.ToolCallProgress):
            stream.update(update)
            return
        meta = update.field_meta or {}
        call_id = update.tool_call_id
        details: dict[str, Any] = {}
        name = None
        if isinstance(legacy := meta.get("claudeCode"), dict):
            if isinstance(hint := legacy.get("toolName"), str) and 0 < len(hint) <= 128:
                name = hint
            if (
                stream.child_session_id is None
                and isinstance(parent := legacy.get("parentToolUseId"), str)
                and 0 < len(parent) <= 256
                and parent != call_id
            ):
                details["parentToolUseId"] = parent
        terminal = self.terminals.get(call_id)
        if terminal is None and isinstance(info := meta.get("terminal_info"), dict):
            terminal_id = info.get("terminal_id")
            if isinstance(terminal_id, str) and 0 < len(terminal_id) <= 256 and terminal_id not in self.owners:
                cwd = info.get("cwd")
                terminal = self.terminals[call_id] = _TerminalPreview(
                    terminal_id, redact_bearer(cwd[:1024]) if isinstance(cwd, str) else None
                )
                self.owners[terminal_id] = call_id
        if terminal is not None:
            if (
                not terminal.exited
                and isinstance(output := meta.get("terminal_output"), dict)
                and output.get("terminal_id") == terminal.terminal_id
                and isinstance(data := output.get("data"), str)
            ):
                terminal.append(data)
            if (
                not terminal.exited
                and isinstance(exit_data := meta.get("terminal_exit"), dict)
                and exit_data.get("terminal_id") == terminal.terminal_id
            ):
                code, signal = exit_data.get("exit_code"), exit_data.get("signal")
                terminal.exit_code = code if type(code) is int else None
                terminal.signal = redact_bearer(" ".join(signal.split())[:64]) if isinstance(signal, str) else None
                terminal.exited = True
            details["terminalPreview"] = terminal.snapshot()
        stream.update(update, fallback_tool_name=name, tool_display=details)


type PeerExtensionObserver = Callable[[str, dict[str, Any]], Awaitable[None]]
