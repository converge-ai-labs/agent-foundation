"""Semantic stream presentation with bounded per-message display state."""

from __future__ import annotations

import json
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from pathlib import Path
from typing import TYPE_CHECKING, Any, Literal

from a13n_harness_ui.background_input import ACTIVITY_SOURCES
from a13n_harness_ui.control_markers import (
    format_tui_goal_marker,
    is_quiet_completion_tool,
    remap_citations,
    strip_control_markers_with_ranges,
)
from a13n_harness_ui.question_receipts import (
    AsyncQuestionReceipt,
    format_tui_question_receipt,
    question_receipts_from_metadata,
)
from a13n_harness_ui.skill_input import retained_skill_spans

from .citations import cited_text
from .context_activity import ContextActivity
from .input_display import composer_piece
from .panels import capability_panel, shell_outcome, shell_result_preview, tool_arguments, tool_preview, tool_result
from .peer_display import peer_observation_text, peer_tool_text
from .terminal_text import terminal_text
from .tool_rows import (
    CONTEXT_TOOLS,
    ToolActivityGroup,
    ToolActivityMember,
    activity_kind,
    arguments_object,
    execution_result_row,
    failure_reason,
    semantic_tool_row,
    subagent_result_row,
)
from .transcript import Transcript

if TYPE_CHECKING:
    from a13n_harness.usage import BoundedRequestUsage
    from a13n_stream_protocol.display import Item, ItemPatch, StreamPosition

    from a13n_harness_ui.goal import GoalView
    from a13n_harness_ui.model_accounts.models import MainAccountSelection
    from a13n_harness_ui.storage.usage import UsageTotals
    from a13n_harness_ui.surfaces import NotePage, PeerSessionCost, StructuredQuestionRequestView

    from .local_shell import LocalShellEvent


def skill_ranges(text: str, metadata: Any, prefix: int = 0) -> tuple[tuple[int, int], ...]:
    namespace = (metadata.model_extra or {}).get("harness_ui", {})
    return tuple(
        (prefix + len(terminal_text(text[: span["start"]])), prefix + len(terminal_text(text[: span["end"]])))
        for span in retained_skill_spans(text, namespace)
    )


def _elapsed_text(elapsed: float) -> str:
    hours, remainder = divmod(max(0, round(elapsed)), 3600)
    minutes, seconds = divmod(remainder, 60)
    if hours:
        return f"{hours}h {minutes:02d}m {seconds:02d}s"
    if minutes:
        return f"{minutes}m {seconds:02d}s"
    return f"{seconds}s"


@dataclass(slots=True)
class Status:
    theme: Literal["auto", "dark", "light"] = "auto"
    theme_explicit: bool = False
    state: str = "starting"
    execution_status: str | None = None
    goal: GoalView | None = None
    main_account: MainAccountSelection | None = None
    agent: str = "not configured"
    model: str = "not configured"
    thinking: str = "default"
    service_tier: str | None = None
    fast: str = "default"
    fast_description: str = "Provider default"
    reasoning_mode: str = "default"
    reasoning_mode_description: str = "Provider default"
    environment: str = "not selected"
    directory: Path | None = None
    context_window: int | None = None
    context_tokens: int | None = None
    peer_cost: PeerSessionCost | None = None
    peer_tier: str | None = None
    mode: str = "concise"
    mode_explicit: bool = False
    show_status: bool = True
    max_tool_result_lines: int = 5
    max_tool_argument_chars: int = 8192
    started: float | None = None
    elapsed: float = 0
    session_id: str | None = None
    usage: BoundedRequestUsage | None = None
    requests: int = 0
    unknown_costs: int = 0
    unknown_cache_reads: int = 0
    unknown_cache_writes: int = 0
    notices: list[str] = field(default_factory=list)

    def reset_usage(self) -> None:
        self.usage = None
        self.requests = 0
        self.unknown_costs = 0
        self.unknown_cache_reads = 0
        self.unknown_cache_writes = 0

    def restore_usage(self, totals: UsageTotals) -> None:
        """Replace the toolbar totals with the committed Thread usage projection."""
        from a13n_harness.usage import BoundedRequestUsage

        self.reset_usage()
        self.requests = totals.model_requests
        self.unknown_costs = totals.unknown_model_costs
        self.unknown_cache_reads = totals.unknown_cache_reads
        self.unknown_cache_writes = totals.unknown_cache_writes
        if self.requests:
            self.usage = BoundedRequestUsage.model_validate({**dict(totals.tokens), "cost": totals.model_cost_usd})

    @property
    def cache_rate(self) -> float | None:
        if self.usage is None or self.unknown_cache_reads:
            return None
        total = self.usage.input_tokens + self.usage.output_tokens
        return 100 * self.usage.cache_read_tokens / total if total else None

    @property
    def cache_read_text(self) -> str:
        return "unknown" if self.usage is None or self.unknown_cache_reads else f"{self.usage.cache_read_tokens:,}"

    @property
    def cache_write_text(self) -> str:
        return "unknown" if self.usage is None or self.unknown_cache_writes else f"{self.usage.cache_write_tokens:,}"

    @property
    def peer_cost_text(self) -> str:
        return (
            f"{self.peer_cost.amount:.8g} {terminal_text(self.peer_cost.currency)}"
            if self.peer_cost is not None
            else ""
        )

    @property
    def cache_rate_text(self) -> str:
        return "--" if self.cache_rate is None else f"{self.cache_rate:.1f}%"

    @property
    def total_tokens(self) -> int | None:
        return None if self.usage is None else self.usage.input_tokens + self.usage.output_tokens

    @property
    def service_tier_text(self) -> str:
        return "Fast (priority)" if self.service_tier == "priority" else self.service_tier or "provider default"

    @property
    def fast_label(self) -> str:
        return "Provider default" if self.fast == "default" else self.fast.capitalize()

    @property
    def reasoning_mode_label(self) -> str:
        return "Provider default" if self.reasoning_mode == "default" else self.reasoning_mode.capitalize()

    @property
    def idle_state(self) -> str:
        if self.execution_status == "failed":
            return "error"
        if self.execution_status in {"unknown", "preparing", "running"}:
            return "outcome unknown"
        return "ready"

    def line(self, width: int | None = None) -> str:
        return "".join(text for _, text in self.fragments(width))

    def fragments(self, width: int | None = None) -> list[tuple[str, str]]:
        elapsed = time.monotonic() - self.started if self.started is not None else self.elapsed
        from prompt_toolkit.utils import get_cwidth

        context = "--" if self.context_tokens is None else f"{self.context_tokens:,}"
        if self.context_tokens is not None and self.context_window:
            context += f" ({100 * self.context_tokens / self.context_window:.0f}%)"
        if peer_cost := self.peer_cost_text:
            cost = f"Peer cost {peer_cost}"
        elif self.usage is None or self.usage.cost is None or self.requests == self.unknown_costs:
            cost = "cost --"
        else:
            cost = f"${self.usage.cost:.4f}{'+' if self.unknown_costs else ''}"
        compact = width is not None and width < 60
        total = self.total_tokens
        token_count = "--"
        if total is not None:
            token_count = (
                f"{total / 1_000_000_000:.1f}B"
                if total >= 1_000_000_000
                else f"{total / 1_000_000:.1f}M"
                if total >= 1_000_000
                else f"{total / 1_000:.1f}K"
                if total >= 1000
                else str(total)
            )
        state = self.state.capitalize()
        speed_label = "Ultrafast" if self.fast == "ultrafast" else "Fast" if self.fast == "on" else None
        if compact and speed_label is not None:
            state += f" {speed_label}"
        if compact and self.reasoning_mode == "pro":
            state += " Pro"
        goal = self.goal
        goal_label = None
        if goal is not None:
            phase = goal.status.replace("_", " ")
            audit = " · restore audit pending" if goal.needs_restore_audit and goal.active else ""
            goal_label = f"Goal {phase} {goal.iteration}/{goal.max_iterations}{audit}"
        fields = [
            state,
            *((goal_label,) if goal_label is not None else ()),
            *((f"MAIN {self.main_account.account_name}",) if self.main_account else ()),
            *((speed_label,) if not compact and speed_label is not None else ()),
            *(("Pro",) if not compact and self.reasoning_mode == "pro" else ()),
            f"{'tok' if compact else 'tokens'} {token_count}",
            f"ctx {context}",
            f"cache {self.cache_rate_text}",
            cost,
            f"{'think' if compact else 'Thinking'} {self.thinking}",
            *((f"Mode {self.reasoning_mode_label}",) if self.reasoning_mode != "pro" else ()),
            self.model.split(":")[-1],
            _elapsed_text(elapsed),
        ]
        while width is not None and get_cwidth(" · ".join(fields)) + 2 > width and len(fields) > 1:
            fields.pop()
        state_style = (
            "class:status-bar.ready"
            if self.state == "ready"
            else "class:status-bar.warning"
            if self.state == "waiting for you"
            else "class:status-bar.error"
            if self.state in {"error", "outcome unknown"}
            else "class:status-bar.working"
        )
        fragments = [
            ("", " "),
            (state_style, terminal_text(fields[0])),
            ("", terminal_text((" · " + " · ".join(fields[1:]) if len(fields) > 1 else "") + " ")),
        ]
        if width is None:
            return fragments
        clipped: list[tuple[str, str]] = []
        remaining = max(0, width)
        for style, text in fragments:
            while get_cwidth(text) > remaining and text:
                text = text[:-1]
            clipped.append((style, text))
            remaining -= get_cwidth(text)
        return clipped


@dataclass(slots=True)
class _ToolPreview:
    name: str
    started: float
    arguments: str = ""
    parts: list[str] | None = None
    size: int = 0
    truncated: bool = False
    block_id: int | None = None
    summary: str = ""
    shell_reference: str = ""
    edit_applied: bool = False
    native_result_seen: bool = False
    protocol_result_seen: bool = False
    semantic: str = ""
    read_path: str | None = None
    group: ToolActivityGroup | None = None
    member: ToolActivityMember | None = None


@dataclass(slots=True)
class _QuestionResult:
    block_id: int | None = None
    native_seen: bool = False
    protocol_seen: bool = False


@dataclass(slots=True)
class _QuestionReceipt:
    request: StructuredQuestionRequestView
    arguments: str
    block_id: int | None = None
    attempts: dict[str, _QuestionResult] = field(default_factory=dict)


@dataclass(slots=True)
class _ShellObservation:
    command: str = ""
    completion_seen: bool = False
    phase: str = "unknown"
    exit_code: int | None = None
    background: bool = False


class StreamRenderer:
    """Keep only a bounded pending batch and bounded per-tool argument tails.

    The App owns durable history. This adapter retains bounded semantic blocks
    and a bounded drain buffer for observation/testing, not execution authority.
    """

    def __init__(self, status: Status, *, limit: int | None = None) -> None:
        from a13n_stream_protocol import CustomEventAssembler

        from .tasks import TaskPanel

        self.status = status
        self.transcript = Transcript()
        self.tasks = TaskPanel()
        self._notes: NotePage | None = None
        self._local_inputs: dict[str, int] = {}
        self._composer_inputs: dict[tuple[str, str], tuple[int, set[int]]] = {}
        self._messages: dict[tuple[str, str, str], int] = {}
        self._limit = limit
        self._pending: list[str] = []
        self._size = 0
        self._tools: dict[tuple[str, str], _ToolPreview] = {}
        self._shell_processes: dict[tuple[str, str], _ShellObservation] = {}
        self._shell_observations_omitted = False
        self.assistant_seen = False
        self.gap = False
        self.boundary = False
        self._line_open = False
        self._local_output: dict[str, int] = {}
        self._custom_events = CustomEventAssembler()
        self._display_position: tuple[str, StreamPosition] | None = None
        self._display_items: dict[str, dict[str, Item]] = {}
        self._display_staged: list[Item] = []
        self._activity: ToolActivityGroup | None = None
        self._context: dict[tuple[str, str], ContextActivity] = {}
        self._write_notices: dict[tuple[str, str, str], None] = {}
        # Root deferred call IDs survive a fresh response Run. Other tools and
        # child executions keep their ordinary Run-local correlation.
        self._questions: dict[str, _QuestionReceipt] = {}
        self._async_receipts: dict[str, int] = {}
        self._quiet_tool_calls: set[tuple[str, str]] = set()

    @property
    def gap(self) -> bool:
        return self._gap or self.display_gap

    @gap.setter
    def gap(self, value: bool) -> None:
        self._gap = value
        if not value:
            self.display_gap = False

    def begin_display_snapshot(self) -> None:
        """Start a fresh baseline, keeping item identities and pending child frames."""
        self._display_staged.clear()

    def end_live_observation(self) -> None:
        """Release patch bases after the subscription's final drain or detach."""
        self._display_items.clear()
        self._display_staged.clear()
        self._display_position = None
        self.end_process_observations()

    def register_questions(self, request: StructuredQuestionRequestView) -> None:
        """Retain a typed root request, not a local answer or acceptance receipt.

        The shell calls this when activating a pending question (including one
        restored without live tool events). Registration never emits Answered.
        """
        if request.tool_name != "ask_user_question" or request.request_id in self._questions:
            return
        arguments = json.dumps(
            {"questions": [question.model_dump(mode="json") for question in request.questions]}, ensure_ascii=False
        )
        self._questions[request.request_id] = _QuestionReceipt(request, arguments)
        self._trim_questions()

    def _trim_questions(self) -> None:
        while (
            len(self._questions) > 128
            or sum(len(item.arguments.encode("utf-8")) for item in self._questions.values()) > self.transcript.max_bytes
        ):
            self._questions.pop(next(iter(self._questions)))

    def _register_question_arguments(self, call_id: str, preview: _ToolPreview) -> None:
        """Recognize replayed calls only by the public tool name and request schema."""
        from a13n_harness.capabilities import AskUserQuestionRequest
        from pydantic import ValidationError

        from a13n_harness_ui.surfaces import QuestionView, StructuredQuestionRequestView

        if preview.truncated:
            return
        try:
            request = AskUserQuestionRequest.model_validate_json(preview.arguments)
            view = StructuredQuestionRequestView(
                request_id=call_id,
                tool_name=preview.name,
                questions=tuple(QuestionView.model_validate(question.model_dump()) for question in request.questions),
            )
        except ValidationError:
            return
        self.register_questions(view)
        receipt = self._questions.get(call_id)
        if receipt is not None:
            receipt.block_id = receipt.block_id or preview.block_id
            receipt.arguments = preview.arguments
            self._trim_questions()

    def _question_result(self, receipt: _QuestionReceipt, text: str, native_state: str | None, run_id: str) -> None:
        """Deduplicate observations within one response attempt, not all future retries."""
        from a13n_harness.toolsets.interaction import validate_user_question_result

        attempt = receipt.attempts.get(run_id)
        if attempt is None:
            attempt = _QuestionResult(receipt.block_id if not receipt.attempts else None)
            receipt.attempts[run_id] = attempt
            while len(receipt.attempts) > 16:
                receipt.attempts.pop(next(iter(receipt.attempts)))
        native = native_state is not None
        if (native and attempt.native_seen) or (not native and attempt.protocol_seen):
            return
        already_seen = attempt.native_seen or attempt.protocol_seen
        # A native failure cannot be overwritten by a later success projection.
        update_preview = native or not attempt.native_seen
        attempt.native_seen |= native
        attempt.protocol_seen |= not native
        try:
            value = json.loads(text)
        except ValueError:
            value = None
        content = value.get("content") if native and isinstance(value, dict) else value
        state = native_state or "returned"
        if native and (
            not isinstance(value, dict)
            or value.get("part_kind") != "tool-return"
            or value.get("outcome", "success") != "success"
        ):
            state = native_state if native_state != "returned" else "unavailable"
        answers: dict[str, object] | None = None
        if state == "returned":
            try:
                answers = validate_user_question_result(json.loads(receipt.arguments), content)
            except ValueError:
                state = "unavailable"
        lines = []
        for question in receipt.request.questions:
            if lines:
                lines.append("")
            answer: object = None
            answer_text = "Result unavailable; Ctrl+O details"
            if answers is not None:
                values = answers["answers"]
                answer = values.get(question.question, answers.get("response")) if isinstance(values, dict) else None
                answer_text = ", ".join(str(item) for item in answer) if isinstance(answer, list) else str(answer)
            elif state != "unavailable":
                answer_text = content if isinstance(content, str) else failure_reason(text, state)
            title = "Answered" if answers is not None else "Not answered"
            lines.extend((f"{title} · {question.header}", question.question))
            selected = answer if isinstance(answer, list) else [answer]
            for option in question.options:
                marker = "[x]" if option.label in selected else "[ ]"
                lines.append(f"  {marker} {option.label}")
            # A free-text answer is not necessarily one of the offered labels.
            if answers is None or any(value not in {option.label for option in question.options} for value in selected):
                lines.append(f"→ {answer_text}")
        brief = terminal_text("\n".join(lines))
        detail = terminal_text(f"{'Native result' if native else 'Tool result'}\n{text}\n")
        block_id = attempt.block_id
        if not already_seen or block_id not in self.transcript.blocks:
            body = (
                terminal_text(
                    f"ask_user_question | {state}\nArguments | {receipt.request.request_id}\n{receipt.arguments}\n"
                )
                + detail
            )
            if block_id is None or not self.transcript.replace(block_id, body, kind="question_receipt"):
                block_id = self.transcript.append(body, kind="question_receipt")
            attempt.block_id = block_id
        else:
            self.transcript.extend(block_id, "\n" + detail)
        if update_preview:
            self.transcript.preview(block_id, brief, 64, limit=self.transcript.block_bytes)
        self.transcript.blocks[block_id].concise_hidden = False
        if not already_seen:
            self.finish()
            self.append(brief + "\n", display=False)

    def render_async_question_receipts(self, receipts: Sequence[AsyncQuestionReceipt]) -> None:
        """Render owner-only async question Q&A receipts once per execution ID."""
        for receipt in receipts:
            existing = self._async_receipts.get(receipt.execution_id)
            if existing is not None and existing in self.transcript.blocks:
                continue
            concise, detail = format_tui_question_receipt(receipt)
            brief = terminal_text(concise)
            body = terminal_text(detail)
            self._activity = None
            self.finish()
            block_id = self.transcript.append(body, kind="question_receipt")
            self.transcript.preview(block_id, brief, 64, limit=self.transcript.block_bytes)
            self.transcript.blocks[block_id].concise_hidden = False
            self._async_receipts[receipt.execution_id] = block_id
            while len(self._async_receipts) > 128:
                self._async_receipts.pop(next(iter(self._async_receipts)))
            self.append(brief + "\n", display=False)

    def _shell_observation(self, run_id: str, process_id: str) -> _ShellObservation:
        key = (run_id, process_id)
        observation = self._shell_processes.setdefault(key, _ShellObservation())
        while len(self._shell_processes) > 128:
            self._shell_processes.pop(next(iter(self._shell_processes)))
            self._shell_observations_omitted = True
        return observation

    def _shell_command(self, name: str, arguments: str, run_id: str) -> str:
        """Resolve only explicit launch arguments or a same-Run retained handle."""
        try:
            value = json.loads(arguments)
        except ValueError:
            return ""
        if not isinstance(value, dict):
            return ""
        if name in {"shell_exec", "shell_start"}:
            command = value.get("command")
            return " ".join(command.split())[:500] if isinstance(command, str) else ""
        process_id = value.get(
            "execution_id" if name in {"tool_execution_result", "tool_execution_wait"} else "process_id"
        )
        if isinstance(process_id, str):
            observation = self._shell_processes.get((run_id, process_id))
            return observation.command if observation else ""
        return ""

    def _observe_shell_result(self, text: str, command: str, run_id: str, *, reference: str = "") -> None:
        try:
            result = json.loads(text)
        except ValueError:
            return
        if not isinstance(result, dict):
            return
        observed_reference = reference or result.get("process_id")
        if result.get("type") == "tool_execution_receipt" and result.get("tool_name") == "shell_exec":
            observed_reference = result.get("execution_id")
        if not isinstance(observed_reference, str):
            return
        observation = self._shell_observation(run_id, observed_reference)
        if command:
            observation.command = " ".join(command.split())[:500]
        status = result.get("status")
        phase = status.get("phase") if isinstance(status, dict) else None
        if isinstance(phase, str):
            if phase == "running":
                # A returned running handle is background work, unlike an
                # in-flight foreground invocation's routine status event.
                observation.background = True
            if phase == "running" and observation.phase in {"exited", "signaled", "timed_out", "cancelled", "failed"}:
                # A completion event can overtake delivery of the tool's earlier
                # running snapshot. Do not resurrect the completed process.
                return
            observation.phase = phase
            if isinstance(status, dict) and type(status.get("exit_code")) is int:
                observation.exit_code = status["exit_code"]
            if phase in {"exited", "signaled", "timed_out", "cancelled", "failed"}:
                observation.completion_seen = True

    def clear_process_observations(self) -> None:
        self._shell_processes.clear()
        self._shell_observations_omitted = False

    def end_process_observations(self, run_id: str | None = None) -> None:
        for (observed_run, _), observation in self._shell_processes.items():
            if (run_id is None or observed_run == run_id) and observation.phase == "running":
                observation.phase = "unavailable"

    @property
    def background_hint(self) -> str:
        running = sum(item.background and item.phase == "running" for item in self._shell_processes.values())
        uncertain = self.gap or self._shell_observations_omitted
        if not running and not uncertain:
            return ""
        return f"Background {running}{'+' if uncertain else ''} observed · /ps"

    def process_details(self) -> str:
        lines = ["Background processes · last observed"]
        processes = [(key, value) for key, value in self._shell_processes.items() if value.background]
        for (run_id, process_id), item in processes[-16:]:
            phase = f"failed (exit {item.exit_code})" if item.phase == "exited" and item.exit_code else item.phase
            lines.append(f"{process_id} · {phase} · {item.command or 'command unavailable'} · Run {run_id}")
        if not processes:
            lines.append("No background processes observed.")
        if len(processes) > 16 or self._shell_observations_omitted:
            lines.append("Older observations omitted · showing up to 16.")
        if self.gap:
            lines.append("Live output incomplete · status may be stale.")
        if processes:
            lines.append("Ctrl+O · tool output")
        return terminal_text("\n".join(lines))

    def _shell_notification(self, event: Mapping[str, object], run_id: str, child_label: str = "") -> None:
        process_id = event.get("process_id")
        if event.get("callback") is not True or not isinstance(process_id, str):
            return
        phase = event.get("phase")
        if not isinstance(phase, str) or phase not in {"exited", "signaled", "timed_out", "cancelled", "failed"}:
            return
        observation = self._shell_observation(run_id, process_id)
        if observation.completion_seen:
            return
        observation.completion_seen = True
        outcome = shell_outcome(event) or "finished"
        label = observation.command or "background command"
        brief = f"{label} · {outcome}" + (f" · {child_label}" if child_label else "")
        self.finish()
        # Keep diagnostic identity and status available on expansion, not as a
        # second process lifecycle panel in the default conversation view.
        body = brief + "\n" + json.dumps(dict(event), ensure_ascii=False, indent=2)
        block = self.transcript.append(terminal_text(body), collapsed_lines=1, kind="tool")
        self.transcript.preview(block, terminal_text(brief), 1)
        self.append(brief + "\n", display=False)

    @property
    def note_count(self) -> int | None:
        return None if self._notes is None else self._notes.total

    def restore_notes(self, page: NotePage, *, force: bool = False) -> None:
        previous = self._notes
        self._notes = page
        if not force and (
            (previous is None and not page.total)
            or (previous is not None and previous.notes == page.notes and previous.omitted == page.omitted)
        ):
            return
        lines = [f"Notes · {page.total} saved"]
        for note in page.notes:
            lines.extend((f"{note.key}", note.value, ""))
        if page.omitted:
            lines.append(
                f"[{page.omitted} notes omitted: 256-note / 256 KiB display budget. Saved values are unchanged.]"
            )
        source = "\n".join(lines).rstrip() + "\n"
        block = self.transcript.append(terminal_text(source), kind="notes")
        if not force:
            brief = lines[0]
            if page.omitted:
                brief += f" · {page.omitted} omitted"
            brief += " · Ctrl+O details"
            if page.notes:
                brief += " · " + ", ".join(" ".join(note.key.split()) for note in page.notes)
            self.transcript.preview(block, terminal_text(brief[:960]))
        self.append(source, display=False)

    def local_input(self, source_id: str, text: str, skills: tuple[tuple[int, int], ...] = ()) -> None:
        self.finish()
        ranges = tuple((2 + len(terminal_text(text[:a])), 2 + len(terminal_text(text[:b]))) for a, b in skills)
        self._local_inputs[source_id] = self.transcript.append("> " + terminal_text(text), kind="user", skills=ranges)
        while len(self._local_inputs) > 128:
            self._local_inputs.pop(next(iter(self._local_inputs)))

    @property
    def limit(self) -> int:
        return self._limit or self.status.max_tool_argument_chars

    def append(
        self,
        text: str,
        *,
        display: bool = True,
        markdown: bool = False,
        collapsed_lines: int | None = None,
        collapsed_chars: int | None = None,
        kind: str = "text",
        skills: tuple[tuple[int, int], ...] = (),
    ) -> None:
        safe = terminal_text(text)
        if display and safe:
            self.transcript.append(
                safe,
                markdown=markdown,
                collapsed_lines=collapsed_lines,
                collapsed_chars=collapsed_chars,
                kind=kind,
                skills=skills,
            )
        self._pending.append(safe)
        self._size += len(safe)
        if self._size > 256 * 1024:
            self._pending = ["".join(self._pending)[-256 * 1024 :]]
            self._size = len(self._pending[0])
        if safe:
            self._line_open = not safe.endswith("\n")

    @property
    def should_flush(self) -> bool:
        return self.boundary or self._size >= self.limit

    def drain(self) -> str:
        result = "".join(self._pending)
        self._pending.clear()
        self._size = 0
        self.boundary = False
        return result

    def finish(self) -> None:
        if self._line_open:
            self.append("\n", display=False)
        self.boundary = True

    def local_shell(self, event: LocalShellEvent) -> None:
        """Render host-operation events without fabricating an agent Run or message."""
        if event.kind == "started":
            self.finish()
            self._local_output.clear()
            self.append(f"[Local shell · running]\n$ {event.command}\n", kind="shell")
        elif event.kind == "output":
            stream = event.stream or "stdout"
            text = terminal_text(event.text)
            block = self._local_output.get(stream)
            if block is None or not self.transcript.extend(block, text):
                self._local_output[stream] = self.transcript.append(
                    f"{stream}\n{text}",
                    kind="shell",
                    streaming=True,
                )
            self.append(text, display=False)
        else:
            for block in self._local_output.values():
                self.transcript.complete(block)
            self._local_output.clear()
            self.finish()
            code = f" · exit {event.exit_code}" if event.exit_code is not None else ""
            self.append(f"[Local shell · {event.phase}{code} · {event.elapsed:.1f}s]\n", kind="shell")
            if event.truncated:
                self.append("[Output display limit reached; remaining output was drained and discarded.]\n")
            self.boundary = True

    def _peer_block(self, key: tuple[str, str], text: str, *, kind: str = "notice") -> None:
        safe = terminal_text(text)
        block = self.transcript.semantic_blocks.get(key)
        if block is not None and self.transcript.replace(block, safe):
            return
        if safe:
            self.finish()
            self.transcript.append(safe, kind=kind, collapsed_lines=5, semantic_key=key)

    def _display_rows(self, items: Sequence[Item], *, run_id: str) -> None:
        baseline = self._display_items.setdefault(run_id, {})
        for item in items:
            key = (run_id, item.id)
            before = baseline.get(item.id)
            if before == item:
                continue
            baseline[item.id] = item
            content = item.content
            scope = content.get("subagentRunId")
            child = isinstance(scope, str)
            identity = scope if child else run_id
            metadata = content.get("metadata")
            if not child and (receipts := question_receipts_from_metadata(metadata)):
                self.render_async_question_receipts(receipts)
                continue
            if isinstance(metadata, dict) and metadata.get("display") is False:
                continue
            if child and self.status.mode != "detailed":
                continue
            if item.kind == "observation":
                name, value = content.get("name"), content.get("value")
                if name == "a13n.acp.usage" and not child and isinstance(value, dict):
                    if value.get("cleared") is True:
                        self.status.context_tokens = self.status.context_window = None
                    elif type(used := value.get("used")) is int and type(size := value.get("size")) is int and size > 0:
                        self.status.context_tokens, self.status.context_window = used, size
                    if isinstance(cost := value.get("cost"), dict):
                        from a13n_harness_ui.surfaces import PeerSessionCost

                        self.status.peer_cost = PeerSessionCost.model_validate(cost)
                    continue
                if (text := peer_observation_text(name, value)) is not None:
                    self._peer_block(key, text)
                    continue
                event: dict[str, Any] = dict(content)
                event.setdefault("type", "CUSTOM")
                self.ingest(str(event["type"]), event, run_id=identity, child=child)
            elif item.kind == "tool_call":
                call_id = content.get("toolCallId")
                if content.get("provider"):
                    call_id = f"native:{content['provider']}:{call_id}"
                peer = bool(content.get("acpPeerTool"))
                raw_tool_name = content.get("toolCallName")
                if not child and is_quiet_completion_tool(
                    raw_tool_name if isinstance(raw_tool_name, str) else None,
                    content.get("acp"),
                    content.get("arguments"),
                    acp_peer=peer,
                ):
                    if call_id is not None:
                        self._quiet_tool_calls.add((identity, terminal_text(str(call_id))))
                    continue
                common = {
                    "toolCallId": call_id,
                    "toolCallName": content.get("toolCallName"),
                    "acpPeerTool": peer,
                }
                # Deferred responses can arrive in a new Run with only a result.
                # Do not invent a running invocation or an unknown-name preview.
                if before is None and (item.state == "in_progress" or "arguments" in content):
                    self.ingest("TOOL_CALL_START", common, run_id=identity, child=child)
                if (acp := content.get("acp")) and (before is None or before.content.get("acp") != acp):
                    self._peer_block((run_id, f"{item.id}:peer"), peer_tool_text(acp), kind="tool")
                args = str(content.get("arguments", ""))
                old_args = str(before.content.get("arguments", "")) if before is not None else ""
                before_name = before.content.get("toolCallName") if before is not None else None
                preview = self._tools.get((identity, str(call_id)))
                renamed = peer and preview is not None and before_name != common["toolCallName"]
                if renamed and preview is not None and isinstance(tool_name := common["toolCallName"], str):
                    preview.name = tool_name[:60]
                changed = args != old_args
                already_complete = before is not None and bool(before.content.get("arguments_complete"))
                if (
                    preview is not None
                    and (changed or renamed)
                    and peer
                    and (already_complete or not args.startswith(old_args))
                ):
                    preview.arguments = ""
                    preview.parts = None
                    preview.size = 0
                    preview.truncated = False
                    old_args = ""
                if changed or renamed:
                    self.ingest(
                        "TOOL_CALL_ARGS", {**common, "delta": args[len(old_args) :]}, run_id=identity, child=child
                    )
                if content.get("arguments_complete") and (not already_complete or (peer and (changed or renamed))):
                    self.ingest("TOOL_CALL_END", {**common, "acpPeerTool": peer}, run_id=identity, child=child)
                edit = content.get("applied_edit")
                if isinstance(edit, dict) and (before is None or before.content.get("applied_edit") != edit):
                    self.ingest(
                        "CUSTOM",
                        {
                            "name": "a13n.filesystem.edit_applied",
                            "value": {
                                "event": {
                                    **edit,
                                    "tool_call_id": call_id,
                                }
                            },
                        },
                        run_id=identity,
                        child=child,
                    )
                if item.state in {"completed", "failed"} and (
                    before is None or before.content != content or before.state != item.state
                ):
                    result = content.get(
                        "value", content.get("result", content.get("result_parts", content.get("failure")))
                    )
                    if "value" not in content and item.state == "completed":
                        # Protocol results are already serialized presentation content.
                        # Wrapping them as native content changes the answer's shape
                        # and incorrectly consumes the native-result deduplication slot.
                        self.ingest("TOOL_CALL_RESULT", {**common, "content": result}, run_id=identity, child=child)
                        continue
                    self.ingest(
                        "CUSTOM",
                        {
                            "name": "a13n.pydantic_ai.function_tool_result",
                            "value": {
                                "event": {
                                    "part": {
                                        "tool_call_id": common["toolCallId"],
                                        "tool_name": common["toolCallName"],
                                        "part_kind": "retry-prompt" if content.get("retry") else "tool-return",
                                        "outcome": content.get("outcome")
                                        or ("failed" if item.state == "failed" else "success"),
                                        "content": result,
                                    }
                                }
                            },
                        },
                        run_id=identity,
                        child=child,
                    )
            else:
                from a13n_stream_protocol.messages import ContentMetadata

                meta = ContentMetadata.from_native(metadata)
                if content.get("role") == "user" and not child and meta.source_id in self._local_inputs:
                    continue
                text = str(content.get("text", ""))
                media = content.get("input_media")
                if content.get("role") == "user" and composer_piece(meta) is not None:
                    if before is None:
                        self.ingest(
                            "CUSTOM",
                            {
                                "name": (
                                    "a13n.input.media"
                                    if media is not None
                                    else f"a13n.input.{content.get('input_source', 'user')}"
                                ),
                                "metadata": metadata,
                                "value": {"event": {"role": "user", "content": media if media is not None else text}},
                            },
                            run_id=identity,
                            child=child,
                        )
                    continue
                if media is not None:
                    piece = composer_piece(meta)
                    text = f"[{piece[1]}]" if piece and piece[1] else "[attachment]"
                kind = (
                    "thinking"
                    if item.kind == "reasoning_message"
                    else "user"
                    if content.get("role") == "user"
                    else "text"
                )
                activity = kind == "user" and (meta.model_extra or {}).get("a13n.steering-source") in ACTIVITY_SOURCES
                if activity:
                    kind = "tool"
                if activity:
                    prefix = "Activity · "
                elif child:
                    prefix = f"Subagent {identity} · "
                elif kind == "user":
                    prefix = "> "
                else:
                    prefix = ""
                citations = content.get("citations")
                goal_marker = None
                if kind == "text" and not child:
                    cleaned, goal_marker, removed_ranges = strip_control_markers_with_ranges(
                        text, streaming=item.state == "in_progress"
                    )
                    adjusted_citations = remap_citations(
                        citations if isinstance(citations, list) else None, removed_ranges, len(cleaned)
                    )
                    body = cited_text(cleaned, adjusted_citations)
                else:
                    body = (
                        cited_text(text, citations if isinstance(citations, list) else None) if kind == "text" else text
                    )
                rendered = terminal_text(prefix + body)
                ranges = skill_ranges(text, meta, len(terminal_text(prefix))) if kind == "user" else ()
                if kind != "text" or child or rendered or key in self.transcript.semantic_blocks:
                    block = self.transcript.semantic_blocks.get(key)
                    if block is None or not self.transcript.replace(block, rendered, skills=ranges):
                        block = self.transcript.append(
                            rendered,
                            kind=kind,
                            markdown=kind != "user",
                            streaming=item.state == "in_progress",
                            skills=ranges,
                            semantic_key=key,
                        )
                    if item.state != "in_progress":
                        self.transcript.complete(block)
                marker_key = (run_id, f"{item.id}:goal_marker")
                if goal_marker is not None:
                    self._peer_block(marker_key, format_tui_goal_marker(goal_marker))
                elif marker_key in self.transcript.semantic_blocks:
                    self._peer_block(marker_key, "")
                if kind == "text" and not child and (rendered or goal_marker is not None):
                    self.assistant_seen = True
                self.append(
                    text[len(str(before.content.get("text", ""))) if before is not None else 0 :], display=False
                )

    def ingest(
        self,
        event_type: str,
        payload: Mapping[str, object] | None,
        *,
        child: bool = False,
        run_id: str = "root",
        execution_id: str | None = None,
        display_position: StreamPosition | None = None,
        item: ItemPatch | None = None,
    ) -> None:
        from a13n_stream_protocol import AUTHORED_INPUT_EVENT_NAMES, ContentMetadata
        from a13n_stream_protocol.display import Item, StreamPosition, apply_item_patch

        if display_position is not None and not child:
            held = self._display_position
            if held is not None and held[0] == run_id:
                previous = held[1]
                if display_position.attempt == previous.attempt and display_position.sequence <= previous.sequence:
                    return
                if display_position.attempt != previous.attempt or display_position.sequence != previous.sequence + 1:
                    self.display_gap = True
                    return
            elif display_position.sequence != 1:
                self.display_gap = True
                return
            self._display_position = (run_id, display_position)
        if item is not None and not child:
            try:
                changed = apply_item_patch(self._display_items.get(run_id, {}), item)
            except ValueError:
                self.display_gap = True
                return
            self._display_rows(sorted(changed, key=lambda row: row.ordinal), run_id=run_id)
            return
        if display_position is not None and not child:
            return
        if payload is None:
            self.gap = True
            return
        if event_type == "CUSTOM":
            payload = self._custom_events.accept(payload)
            if self._custom_events.gap:
                self.gap = True
            if payload is None:
                return
        if event_type == "CUSTOM" and payload.get("name") == "a13n.display.reset":
            self.begin_display_snapshot()
            self.display_gap = True
            return
        if event_type == "CUSTOM" and payload.get("name") == "a13n.display.snapshot":
            value = payload.get("value")
            if not isinstance(value, dict) or not isinstance(value.get("items"), list):
                self.gap = True
                return
            self._display_staged.extend(Item.model_validate(row) for row in value["items"])
            if value.get("position") is None:
                return
            self._display_position = (run_id, StreamPosition.model_validate(value["position"]))
            self._display_rows(self._display_staged, run_id=run_id)
            # Reconcile against the prior cut first, then replace it with the
            # authoritative snapshot so discarded items cannot linger as bases.
            self._display_items[run_id] = {row.id: row for row in self._display_staged}
            self._display_staged.clear()
            self.display_gap = False
            return
        inline_child = payload.get("subagentRunId")
        if isinstance(inline_child, str):
            child, run_id = True, inline_child
        input_value = payload.get("value")
        input_source = input_value.get("event") if isinstance(input_value, dict) else None
        role = (
            input_source.get("role")
            if event_type == "CUSTOM" and isinstance(input_source, dict)
            else payload.get("role")
        )
        metadata = ContentMetadata.from_native(payload.get("metadata"))
        if not child and (receipts := question_receipts_from_metadata(metadata)):
            self.render_async_question_receipts(receipts)
            return
        if not metadata.display:
            return
        piece = composer_piece(metadata)
        if piece is not None and role == "user":
            assert metadata.source_id is not None
            if (not child and metadata.source_id in self._local_inputs) or (child and self.status.mode != "detailed"):
                return
            index, label = piece
            key = (run_id, metadata.source_id)
            state = self._composer_inputs.get(key)
            if state is not None and index in state[1]:
                return
            media = event_type == "CUSTOM" and payload.get("name") == "a13n.input.media"
            input_text = event_type == "CUSTOM" and payload.get("name") in AUTHORED_INPUT_EVENT_NAMES
            if event_type == "TEXT_MESSAGE_CONTENT" or media or input_text:
                value = payload.get("value")
                source = value.get("event") if isinstance(value, dict) else None
                content = source.get("content") if input_text and isinstance(source, dict) else payload.get("delta")
                text = f"[{label}]" if label else str(content or "")
                if not text:
                    return
                self.finish()
                ranges = () if label else skill_ranges(text, metadata)
                if state is None or not self.transcript.extend(state[0], terminal_text(text), skills=ranges):
                    prefix = f"> Subagent {terminal_text(execution_id or run_id)} · " if child else "> "
                    state = (
                        self.transcript.append(
                            prefix + terminal_text(text),
                            kind="user",
                            skills=tuple((a + len(prefix), b + len(prefix)) for a, b in ranges),
                        ),
                        set(),
                    )
                    self._composer_inputs[key] = state
                    while len(self._composer_inputs) > 128:
                        self._composer_inputs.pop(next(iter(self._composer_inputs)))
                if label or media or input_text:
                    state[1].add(index)
                if input_text or media:
                    self.transcript.complete(state[0])
                self.append(text, display=False)
            elif event_type == "TEXT_MESSAGE_END" and state is not None:
                state[1].add(index)
                self.transcript.complete(state[0])
            return
        native_state = None
        native_content: object = None
        if event_type == "CUSTOM" and payload.get("name") == "a13n.pydantic_ai.function_tool_result":
            value = payload.get("value")
            event = value.get("event") if isinstance(value, dict) else None
            part = event.get("part") if isinstance(event, dict) else None
            fields = part if isinstance(part, dict) else {}
            native_state = "returned"
            native_content = fields.get("content")
            if fields.get("part_kind") == "retry-prompt" or fields.get("outcome") == "retried":
                native_state = "retry"
            elif fields.get("outcome") in ("failed", "denied"):
                native_state = str(fields["outcome"])
            # Native retries and unsuccessful returns have no TOOL_CALL_RESULT
            # projection. Reuse its correlated block and detail retention here.
            event_type = "TOOL_CALL_RESULT"
            payload = {
                "toolCallId": fields.get("tool_call_id", "unknown"),
                "toolCallName": fields.get("tool_name") or "tool",
                "content": json.dumps(part, ensure_ascii=False),
            }
        detailed = self.status.mode == "detailed"
        delta = payload.get("delta") or payload.get("content") or ""
        text = delta if isinstance(delta, str) else json.dumps(delta, ensure_ascii=False)
        thinking = event_type.startswith("REASONING_MESSAGE")
        message = event_type.startswith("TEXT_MESSAGE")
        user = message and payload.get("role") == "user"
        notification = user and (metadata.model_extra or {}).get("a13n.steering-source") in ACTIVITY_SOURCES
        if user and not child and metadata.source_id in self._local_inputs:
            # Correlate explicit authored input identity, never equal text. Keep
            # the identity across repeated model boundaries of this operation.
            return
        assistant = message and not user
        identity = terminal_text(execution_id or run_id)
        if thinking or message:
            self._activity = None
            if not user and not child and self.status.state != "cancelling":
                self.status.state = "thinking" if thinking else "responding"
            if child and not detailed:
                return
            key = (
                run_id,
                str(payload.get("messageId", "default")),
                "thinking" if thinking else "user" if user else "assistant",
            )
            if event_type.endswith("START"):
                self.finish()
                self._messages.pop(key, None)
            elif event_type.endswith("END"):
                block_id = self._messages.pop(key, None)
                if block_id is not None:
                    self.transcript.complete(block_id)
                self.finish()
            elif text:
                block_id = self._messages.get(key)
                ranges = skill_ranges(text, metadata) if user else ()
                if block_id is None or not self.transcript.extend(block_id, terminal_text(text), skills=ranges):
                    label = (
                        "Activity · "
                        if notification
                        else (f"**Subagent · {identity}**\n\n" if child else "") + ("> " if user else "")
                    )
                    self._messages[key] = self.transcript.append(
                        label + terminal_text(text),
                        markdown=not user,
                        streaming=True,
                        kind="tool" if notification else "thinking" if thinking else "user" if user else "text",
                        skills=tuple((a + len(label), b + len(label)) for a, b in ranges),
                    )
                    if len(self._messages) > 128:
                        self._messages.pop(next(iter(self._messages)))
                self.append(text, display=False)
                if assistant and not child:
                    self.assistant_seen = True
            return
        if event_type.startswith("TOOL_CALL"):
            raw_call_id = str(payload.get("toolCallId", "unknown"))
            call_id = terminal_text(raw_call_id)
            key = (run_id, call_id)
            raw_tool_name = payload.get("toolCallName")
            tool_name = raw_tool_name if isinstance(raw_tool_name, str) else None
            if not child and (
                key in self._quiet_tool_calls
                or (not payload.get("acpPeerTool") and is_quiet_completion_tool(tool_name))
            ):
                self._quiet_tool_calls.add(key)
                return
            receipt = (
                self._questions.get(raw_call_id)
                if not child and payload.get("toolCallName") in (None, "ask_user_question")
                else None
            )
            if event_type.endswith("RESULT") and receipt is not None:
                self._question_result(receipt, text, native_state, run_id)
                for tool_key in tuple(self._tools):
                    if tool_key[1] == call_id and self._tools[tool_key].name == "ask_user_question":
                        self._tools.pop(tool_key)
                if self.status.state != "cancelling":
                    self.status.state = "working"
                self.boundary = True
                return
            preview = self._tools.get(key)
            label = f"{identity} / {call_id}" if child else call_id
            if event_type.endswith("START"):
                if self._activity is not None and self._activity.members:
                    if next(reversed(self.transcript.blocks), None) != self._activity.members[-1].block_id:
                        self._activity = None
                preview = _ToolPreview(str(payload.get("toolCallName") or "tool")[:60], time.monotonic())
                preview.semantic, preview.read_path = semantic_tool_row(preview.name, "", self.status.directory)
                group_kind = activity_kind(preview.name)
                if group_kind is None:
                    self._activity = None
                self._tools[key] = preview
                if not child and self.status.state != "cancelling":
                    self.status.state = preview.name
                if (not child or detailed) and (preview.name != "ask_user_question" or detailed):
                    self.finish()
                    header = f"{preview.name} | running" + (f" | {identity}" if child else "")
                    shell = preview.name.startswith("shell")
                    preview.block_id = self.transcript.append(
                        header + "\n", collapsed_lines=None if shell else 1, kind="command" if shell else "tool"
                    )
                    # START announces the tool before its arguments arrive.
                    brief = f"Call {preview.name} …"
                    if preview.name in {"edit", "multi_edit"}:
                        brief = header
                    self.transcript.preview(preview.block_id, brief)
                    if preview.name in CONTEXT_TOOLS or preview.name == "ask_user_question":
                        self.transcript.blocks[preview.block_id].concise_hidden = True
                    elif group_kind is not None:
                        group_identity = (run_id, execution_id if child else None)
                        if (
                            self._activity is None
                            or self._activity.identity != group_identity
                            or self._activity.kind != group_kind
                            or len(self._activity.members) >= 16
                        ):
                            self._activity = ToolActivityGroup(group_identity, kind=group_kind)
                        preview.group = self._activity
                        preview.member = ToolActivityMember(preview.block_id, brief)
                        preview.group.members.append(preview.member)
                        preview.group.refresh(self.transcript)
                    self.append(header + "\n", display=False)
            elif event_type.endswith(("ARGS", "CHUNK")):
                if preview is None:
                    preview = self._tools[key] = _ToolPreview("tool", time.monotonic())
                # Arguments are retained separately from the collapsed preview.
                # Coalesce chunks at END instead of copying growing JSON per token.
                if preview.parts is None:
                    preview.parts = []
                available = max(
                    0, (self._limit or self.transcript.max_bytes) - sum(item.size for item in self._tools.values())
                )
                if available and text:
                    preview.parts.append(text[:available])
                preview.size += min(len(text), available)
                preview.truncated |= len(text) > available
            elif event_type.endswith("RESULT"):
                name = preview.name if preview else str(payload.get("toolCallName") or "tool")[:60]
                if preview is not None and name in {"delegate", "steer_subagent"}:
                    if (native_state is not None and preview.native_result_seen) or (
                        native_state is None and preview.protocol_result_seen
                    ):
                        return
                result_text = (
                    (
                        native_content
                        if isinstance(native_content, str)
                        else json.dumps(native_content, ensure_ascii=False)
                    )
                    if native_state is not None
                    else text
                )
                retrieved_shell = bool(
                    preview
                    and preview.shell_reference
                    and isinstance(arguments_object(result_text).get("status"), dict)
                )
                if name.startswith("shell") or retrieved_shell:
                    command = preview.summary if preview else ""
                    self._observe_shell_result(
                        result_text,
                        command if name in {"shell_exec", "shell_start"} else "",
                        run_id,
                        reference=preview.shell_reference if retrieved_shell and preview else "",
                    )
                if not child or detailed:
                    elapsed = f" | {time.monotonic() - preview.started:.1f}s" if preview else ""
                    state = tool_result("shell_exec" if retrieved_shell else name, result_text).partition("\n")[0]
                    if native_state is not None and native_state != "returned":
                        state = native_state
                    # Interpret the value, retaining the native envelope in details.
                    output = tool_result(name, text).partition("\n")[2]
                    result = f"{state}\n{output}"
                    header = f"{name} | {state}" + (f" | {identity}" if child else "")
                    summary = preview.summary if preview else ""
                    brief = header + (f" | {' '.join(summary.split())}" if summary else "") + elapsed
                    shell_preview = None
                    if (name in {"shell_exec", "shell_start", "shell_wait"} or retrieved_shell) and native_state in {
                        None,
                        "returned",
                    }:
                        shell_preview = shell_result_preview(result_text, summary, separator=" · ")
                    if shell_preview is not None:
                        brief = f"{name} | {shell_preview}"
                        if child:
                            brief += f" | {identity}"
                    failed = state.startswith("failed") or state in {"retry", "denied"}
                    if name not in {"edit", "multi_edit"} and not state.startswith("execution handed off"):
                        semantic = (
                            preview.semantic if preview else semantic_tool_row(name, "", self.status.directory)[0]
                        )
                        if shell_preview is not None:
                            brief = (
                                preview.semantic + " · " if retrieved_shell and preview else "Run "
                            ) + shell_preview
                        elif failed:
                            brief = f"{semantic.split(' ', 1)[0]} {state}: {failure_reason(result_text, state)} — {semantic}"
                        else:
                            brief = (
                                execution_result_row(name, semantic, result_text)
                                or subagent_result_row(name, semantic, text)
                                or semantic
                            )
                            if name in {"note_write", "note_delete"} and state in {
                                "created",
                                "updated",
                                "deleted",
                                "already absent",
                            }:
                                brief += f" · {state}"
                        if child:
                            brief += f" · {identity}"
                    arguments = preview.arguments if preview else ""
                    body = (
                        header
                        + elapsed
                        + "\n"
                        + (f"Arguments | {label}\n{arguments}\n" if arguments else "")
                        + result
                        + "\n"
                    )
                    block_id = preview.block_id if preview is not None else None
                    applied_retained = (
                        preview is not None
                        and preview.edit_applied
                        and block_id is not None
                        and self.transcript.extend(block_id, terminal_text(f"\nTool result · {label}\n{result}\n"))
                    )
                    if (
                        applied_retained
                        and block_id is not None
                        and (state.startswith("failed") or state in {"retry", "denied"})
                    ):
                        block = self.transcript.blocks[block_id]
                        self.transcript.preview(
                            block_id,
                            (block.preview or "Edit applied") + f"\nTool result | {state}",
                            54,
                            limit=self.transcript.block_bytes,
                        )
                    if not applied_retained:
                        kind = "command" if name.startswith("shell") else "tool"
                        retained_result = (
                            preview is not None
                            and (preview.native_result_seen or preview.protocol_result_seen)
                            and block_id is not None
                            and self.transcript.extend(block_id, terminal_text(f"\nAdditional tool result\n{result}\n"))
                        )
                        if not retained_result:
                            if block_id is None or not self.transcript.replace(
                                block_id, terminal_text(body), kind=kind
                            ):
                                block_id = self.transcript.append(terminal_text(body), collapsed_lines=1, kind=kind)
                        assert block_id is not None
                        if not (
                            retained_result
                            and preview is not None
                            and preview.native_result_seen
                            and native_state is None
                        ):
                            self.transcript.preview(block_id, terminal_text(brief), 1)
                        if preview is not None:
                            preview.block_id = block_id
                        if name in CONTEXT_TOOLS:
                            self.transcript.blocks[block_id].concise_hidden = not failed
                        elif name == "ask_user_question":
                            self.transcript.blocks[block_id].concise_hidden = False
                        if preview is not None and preview.group is not None and preview.member is not None:
                            preview.member.block_id = block_id
                            preview.member.brief = terminal_text(brief)
                            preview.member.active = False
                            preview.member.failed = failed
                            preview.group.refresh(self.transcript)
                    self.append(header + elapsed + "\n", display=False)
                if preview is not None:
                    # Native and protocol results describe the same invocation.
                    # Retain bounded correlation and semantics after releasing arguments.
                    preview.native_result_seen |= native_state is not None
                    preview.protocol_result_seen |= native_state is None
                    # Recency follows completion, not the start of a long call,
                    # so its paired result can still update this same row.
                    self._tools.pop(key)
                    self._tools[key] = preview
                    preview.arguments = ""
                    preview.parts = None
                    preview.size = 0
                if not child and self.status.state != "cancelling":
                    self.status.state = "working"
                self.boundary = True
            elif event_type.endswith("END"):
                # END completes argument generation, not tool execution.
                if preview:
                    preview.arguments = "".join(preview.parts or ())
                    preview.parts = None
                    if preview.name == "ask_user_question" and not child and not payload.get("acpPeerTool"):
                        self._register_question_arguments(raw_call_id, preview)
                    preview.semantic, preview.read_path = semantic_tool_row(
                        preview.name, preview.arguments, self.status.directory
                    )
                    preview.summary = tool_preview(
                        preview.arguments, name=preview.name, directory=self.status.directory
                    )
                    if preview.name in {"tool_execution_result", "tool_execution_wait"}:
                        command = self._shell_command(preview.name, preview.arguments, run_id)
                        if command:
                            preview.summary = command
                            value = json.loads(preview.arguments)
                            preview.shell_reference = value["execution_id"]
                    if preview.name.startswith("shell"):
                        preview.summary = self._shell_command(preview.name, preview.arguments, run_id)
                        if preview.name in {"shell_info", "shell_input", "shell_signal"} and preview.summary:
                            preview.semantic += f" · {preview.summary}"
                    if preview.name in {"edit", "multi_edit", "summarize", "compact"}:
                        preview.arguments = ""
                    elif preview.arguments:
                        preview.arguments = tool_arguments(preview.name, preview.arguments)
                        if preview.truncated:
                            preview.arguments += "\n[Arguments exceed display budget; /history reads retained content]"
                    preview.size = len(preview.arguments)
                    if preview.block_id is not None and preview.arguments:
                        header = f"{preview.name} | running" + (f" | {identity}" if child else "")
                        self.transcript.replace(preview.block_id, terminal_text(header + "\n" + preview.arguments))
                        brief = header + (f" | {preview.summary}" if preview.summary else "")
                        if preview.name.startswith("shell"):
                            state = "waiting" if preview.name == "shell_wait" else "running"
                            brief = f"{preview.name} | {state} | {preview.summary or 'command unavailable'}"
                            if child:
                                brief += f" | {identity}"
                        if preview.name not in {"edit", "multi_edit"}:
                            brief = preview.semantic + " …"
                            if preview.name == "shell_wait":
                                brief = "Run waiting · " + (preview.summary or "command unavailable")
                        self.transcript.preview(preview.block_id, terminal_text(brief), 1)
                        if preview.group is not None and preview.member is not None:
                            preview.member.brief = terminal_text(brief)
                            preview.member.read_path = preview.read_path
                            preview.group.refresh(self.transcript)
                self.boundary = True
            # Active rows need their identity until a result replaces them.
            # Their count is bounded by transcript retention; completed, hidden,
            # and evicted rows share the small recent-correlation cache.
            expendable = [
                key
                for key, tool in self._tools.items()
                if tool.block_id not in self.transcript.blocks or tool.native_result_seen or tool.protocol_result_seen
            ]
            for key in expendable[:-128]:
                self._tools.pop(key)
            return
        if event_type in {"RUN_FINISHED", "RUN_ERROR"}:
            self._activity = None
            self.end_process_observations(run_id)
        if event_type == "RUN_FINISHED":
            outcome = payload.get("outcome")
            if isinstance(outcome, dict) and outcome.get("type") in {"cancelled", "interrupt"}:
                interrupts = outcome.get("interrupts")
                if (
                    outcome["type"] == "interrupt"
                    and not child
                    and not detailed
                    and isinstance(interrupts, list)
                    and interrupts
                    and all(
                        isinstance(interrupt, dict)
                        and isinstance(interrupt.get("id"), str)
                        and interrupt["id"] in self._questions
                        for interrupt in interrupts
                    )
                ):
                    # The Question Card owns waiting; its result receipt owns the
                    # history. A permanent suspension notice contradicts both.
                    return
                self.append(
                    "Execution cancelled.\n"
                    if outcome["type"] == "cancelled"
                    else "Execution suspended: a response is needed.\n"
                )
        if event_type == "RUN_ERROR":
            self.finish()
            self.append(f"Error: {payload.get('message', payload.get('code', 'run failed'))}\n")
        elif event_type == "CUSTOM":
            value = payload.get("value")
            if isinstance(value, dict):
                event = value.get("event")
                if not isinstance(event, dict):
                    return
                name = payload.get("name")
                if name == "a13n.harness.recovery":
                    recovery = event.get("payload")
                    if isinstance(recovery, dict) and recovery.get("type") == "model_retry_scheduled":
                        if not child or detailed:
                            self.finish()
                            label = f" · {identity}" if child else ""
                            notice = (
                                "Output token limit reached; continuing…"
                                if recovery.get("reason") == "output_token_limit"
                                else "Retrying model request…"
                            )
                            self.append(f"[System{label}] {notice}\n", kind="notice")
                    elif isinstance(recovery, dict) and recovery.get("type") == "context_recovery":
                        self.finish()
                        label = f" · {terminal_text(identity)}" if child else ""
                        warning = terminal_text(str(recovery.get("warning", "Context recovery")))
                        outcome = terminal_text(str(recovery.get("outcome", "unknown")))
                        self.append(f"[Warning{label}] {warning} Outcome: {outcome}.\n", kind="notice")
                    return
                if name in AUTHORED_INPUT_EVENT_NAMES:
                    content = event.get("content")
                    if isinstance(content, str) and (not child or detailed):
                        self.finish()
                        prefix = f"> Subagent {terminal_text(identity)} · " if child else "> "
                        block_id = self.transcript.append(prefix + terminal_text(content), kind="user")
                        self.transcript.complete(block_id)
                        self.append(content, display=False)
                    return
                if name in {
                    "a13n.input.context",
                    "a13n.input.recovery",
                    "a13n.input.async_subagent",
                    "a13n.input.background_process",
                    "a13n.input.envd_session",
                    "a13n.input.parent_agent",
                    "a13n.input.tool_execution",
                }:
                    return
                if name == "a13n.input.media":
                    if event.get("source") not in {"user", "steering"}:
                        return
                    media = event.get("content")
                    if isinstance(media, dict) and (not child or detailed):
                        label = str(media.get("media_type") or media.get("kind") or "media")
                        if isinstance(media.get("size_bytes"), int):
                            label += f" · {media['size_bytes']:,} bytes"
                        reference = media.get("url") or media.get("file_id")
                        if isinstance(reference, str):
                            label += f" · {reference}"
                        self.finish()
                        self.append(f"> [{label}]\n", kind="user")
                    return
                if name == "a13n.shell.status":
                    process_id, phase = event.get("process_id"), event.get("phase")
                    if isinstance(process_id, str) and isinstance(phase, str):
                        observation = self._shell_observation(run_id, process_id)
                        observation.phase = phase
                        if type(event.get("exit_code")) is int:
                            observation.exit_code = event["exit_code"]
                    if not child or detailed:
                        self._shell_notification(event, run_id, identity if child else "")
                    # Recognized routine statuses are intentionally quiet, not
                    # unknown capability events to render as raw JSON.
                    return
                mutation = event.get("payload")
                context_content = name in {"a13n.context.compaction_summary", "a13n.context.handoff_summary"}
                context_kind = str(mutation.get("type", "")) if isinstance(mutation, dict) else ""
                if context_content or (
                    name == "a13n.harness.context" and context_kind.startswith(("compaction_", "handoff_"))
                ):
                    self._activity = None
                    if not child or detailed:
                        observation = event if context_content else mutation
                        assert isinstance(observation, dict)
                        operation_id = observation.get("operation_id")
                        if isinstance(operation_id, str):
                            context_key = (run_id, operation_id)
                            activity = self._context.get(context_key)
                            if activity is None or activity.block_id not in self.transcript.blocks:
                                block_id = self.transcript.append("", kind="tool")
                                details_id = self.transcript.append("", kind="tool")
                                self.transcript.blocks[details_id].concise_hidden = True
                                title = (
                                    "Compact"
                                    if (
                                        context_kind.startswith("compaction_")
                                        or name == "a13n.context.compaction_summary"
                                    )
                                    else "Summary"
                                )
                                activity = self._context[context_key] = ContextActivity(title, block_id, details_id)
                            activity.update(
                                self.transcript, str(name) if context_content else context_kind, observation
                            )
                            # All rendered native content crosses the same terminal-text boundary.
                            for block_id in (activity.block_id, activity.details_id):
                                block = self.transcript.blocks.get(block_id)
                                if block is not None:
                                    self.transcript.replace(block_id, terminal_text(block.source))
                            while len(self._context) > 64:
                                self._context.pop(next(iter(self._context)))
                    return
                if (
                    name == "a13n.harness.tool"
                    and isinstance(mutation, dict)
                    and mutation.get("type") == "tool_extra"
                    and mutation.get("name") == "filesystem.changed"
                    and mutation.get("tool_id") == "filesystem.write"
                ):
                    if not child or detailed:
                        value = mutation.get("value")
                        changes = value.get("changes") if isinstance(value, dict) else None
                        if isinstance(changes, list):
                            for change in changes:
                                if (
                                    not isinstance(change, dict)
                                    or change.get("action") != "written"
                                    or not isinstance(change.get("path"), str)
                                ):
                                    continue
                                notice_key = (run_id, str(mutation.get("tool_call_id")), change["path"])
                                if notice_key not in self._write_notices:
                                    self._write_notices[notice_key] = None
                                    notice = terminal_text("Modified: " + " ".join(change["path"].split()))
                                    block_id = self.transcript.append(notice, kind="tool")
                                    self.transcript.preview(block_id, notice)
                            while len(self._write_notices) > 128:
                                self._write_notices.pop(next(iter(self._write_notices)))
                    return
                panel = capability_panel(name, event, directory=self.status.directory)
                if panel is not None:
                    if not child or detailed:
                        self.finish()
                        source = terminal_text(f"{panel.title}\n{panel.body}\n")
                        edit = (
                            self._tools.get((run_id, str(event.get("tool_call_id"))))
                            if name == "a13n.filesystem.edit_applied"
                            else None
                        )
                        block_id = edit.block_id if edit is not None else None
                        if block_id is None or not self.transcript.replace(block_id, source, kind=panel.kind):
                            block_id = self.transcript.append(source, kind=panel.kind)
                        if edit is not None:
                            edit.block_id = block_id
                            edit.edit_applied = True
                        if panel.kind == "edit":
                            lines = panel.body.splitlines()
                            preview_body = "\n".join(lines[:100])
                            if len(lines) > 100:
                                preview_body += f"\n… {len(lines) - 100} more diff lines · Ctrl+O details"
                            self.transcript.preview(
                                block_id,
                                terminal_text(f"{panel.title}\n{preview_body}"),
                                104,
                                limit=self.transcript.block_bytes,
                            )
                        elif panel.kind == "tool":
                            self.transcript.preview(block_id, terminal_text(panel.title))
                        self.append(source, display=False)
                    return
                if event.get("event_kind") == "capability":
                    # Only explicitly handled capabilities produce conversation content.
                    return
                mutation = event.get("payload")
                if isinstance(mutation, dict):
                    kind = str(mutation.get("type", ""))
                    if kind == "task_changed" and not child:
                        self.tasks.ingest(mutation)
                if name == "a13n.pydantic_ai.enqueued_messages" and event.get("event_kind") == "enqueued_messages":
                    # Typed input observations own applied input. Acceptance is a local
                    # notification; queue/delivery facts must not echo it again.
                    return
