"""Terminal form drafts for live MCP input, independent of deferred decisions."""

from __future__ import annotations

import json
import time
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from a13n_harness.mcp_inputs import McpInputResponse, validate_field

from a13n_harness_ui.mcp_runtime.inputs import McpInputRequestView
from a13n_harness_ui.surfaces import McpInputDeadlineView

from .selection import resolve_choice


@dataclass
class McpInteraction:
    request: McpInputRequestView
    content: dict[str, Any] = field(default_factory=dict)
    position: int = 0
    extending: bool = False
    last_extend: float = float("-inf")
    _deadline: float = field(init=False)
    _extend_interval: float = field(init=False)

    def __post_init__(self) -> None:
        self._sample_deadline()
        self._extend_interval = min(30.0, self.remaining / 2)
        self.last_extend = time.monotonic()

    def _sample_deadline(self) -> None:
        remaining = self.request.expires_at - (self.request.server_time or datetime.now(UTC))
        self._deadline = time.monotonic() + remaining.total_seconds()

    @property
    def remaining(self) -> float:
        return max(0, self._deadline - time.monotonic())

    @property
    def can_extend(self) -> bool:
        return self.request.can_extend and self.remaining > 0

    def begin_extend(self, *, manual: bool) -> bool:
        now = time.monotonic()
        if not self.can_extend or self.extending or (not manual and now - self.last_extend < self._extend_interval):
            return False
        self.extending = True
        self.last_extend = now
        return True

    def update_deadline(self, view: McpInputRequestView | McpInputDeadlineView) -> None:
        if view.request_id != self.request.request_id or view.expires_at <= self.request.expires_at:
            return
        self.request = self.request.model_copy(
            update={"expires_at": view.expires_at, "server_time": view.server_time, "can_extend": view.can_extend}
        )
        self._sample_deadline()

    @property
    def fields(self) -> tuple[tuple[str, dict[str, Any]], ...]:
        properties = (self.request.schema_ or {}).get("properties", {})
        if not isinstance(properties, dict):
            return ()
        return tuple((name, value) for name, value in properties.items() if isinstance(value, dict))

    @property
    def required(self) -> tuple[str, ...]:
        required = (self.request.schema_ or {}).get("required", [])
        return tuple(item for item in required if isinstance(item, str)) if isinstance(required, list) else ()

    def prompt(self) -> str:
        if self.request.mode == "permission" and self.request.permission is not None:
            detail = self.request.permission
            source = self.request.server_name or self.request.server_id
            lines = [f"Permission requested ({source})"]
            if self.request.message:
                lines.append(self.request.message)
            if detail.command:
                lines.append(f"Command: {detail.command}")
            if detail.cwd:
                lines.append(f"Working directory: {detail.cwd}")
            if detail.targets:
                lines.append("Targets: " + ", ".join(detail.targets))
            if detail.locations:
                lines.append("Locations: " + ", ".join(detail.locations))
            if detail.environment_keys:
                lines.append("Environment variables: " + ", ".join(detail.environment_keys))
            lines.append("\n".join(f"{index}. {option.name}" for index, option in enumerate(detail.options, 1)))
            lines.append("Choose a number or option name; or decline / cancel.")
            return "\n".join(lines)
        if self.request.mode == "question":
            question = self.request.questions[self.position]
            options = "\n".join(
                f"{index}. {option.label}\n   {option.description}" for index, option in enumerate(question.options, 1)
            )
            return (
                f"{question.header} · {self.position + 1}/{len(self.request.questions)}\n"
                f"{question.question}\n{options}\nChoose a number or type your own answer; or decline / cancel."
            )
        if self.request.mode == "url":
            return f"External destination ({self.request.url_host}): {self.request.url}\nAfter completing the action, type accept; or decline / cancel."
        if self.position >= len(self.fields):
            return f"Confirm response: {json.dumps(self.content, ensure_ascii=False)}\nType accept, decline, or cancel."
        name, schema = self.fields[self.position]
        required = name in self.required
        return (
            f"{schema.get('title', name)} ({schema.get('type')}{'; required' if required else '; optional, type skip to omit'}): "
            f"{schema.get('description', '')}\n"
            f"{json.dumps(schema, ensure_ascii=False)}\n"
            "Enter a value (text for strings; JSON for other types), or decline / cancel."
        )

    def answer(self, text: str) -> McpInputResponse | None:
        if text.strip() in ("decline", "cancel"):
            return McpInputResponse(action="decline" if text.strip() == "decline" else "cancel")
        if self.request.mode == "permission" and self.request.permission is not None:
            options = self.request.permission.options
            stripped = text.strip()
            if stripped.isdecimal():
                index = int(stripped) - 1
                if not 0 <= index < len(options):
                    raise ValueError(f"Choose a permission option from 1 to {len(options)}.")
                option = options[index]
            else:
                matches = [option for option in options if stripped in (option.option_id, option.name)]
                if len(matches) > 1:
                    raise ValueError("Ambiguous permission option. Use its displayed number.")
                if not matches:
                    raise ValueError("Unknown permission option. Use a displayed number, name, or option ID.")
                option = matches[0]
            return McpInputResponse(action="accept", content={"option": option.option_id})
        if self.request.mode == "question":
            question = self.request.questions[self.position]
            answer = resolve_choice(
                text, tuple(option.label for option in question.options), multiple=question.multi_select
            )
            self.content[question.question] = list(answer) if isinstance(answer, tuple) else answer
            if self.position + 1 == len(self.request.questions):
                return McpInputResponse(action="accept", content={"answers": self.content})
            self.position += 1
            return None
        if self.request.mode == "url" or self.position >= len(self.fields):
            if text.strip() != "accept":
                raise ValueError("Type accept, decline, or cancel.")
            return McpInputResponse(action="accept", content=self.content if self.request.mode == "form" else None)
        name, schema = self.fields[self.position]
        required = self.required
        if text.strip() == "skip":
            if name in required:
                raise ValueError("This field is required.")
        else:
            if schema.get("type") == "string":
                value = text
            else:
                try:
                    value = json.loads(text)
                except ValueError as exc:
                    raise ValueError("Enter a JSON number, boolean, or enum array.") from exc
            validate_field(schema, value)
            self.content[name] = value
        self.position += 1
        return None
