"""Run an outbound ACP turn inside the regular Harness Run middleware lifecycle."""

from __future__ import annotations

import asyncio
import json
import os
from base64 import b64encode
from collections.abc import Awaitable, Callable, Coroutine, Sequence
from contextlib import AsyncExitStack
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from functools import partial
from hashlib import sha256
from pathlib import Path
from typing import Any, Literal
from uuid import uuid4
from xml.sax.saxutils import escape, quoteattr

from a13n_harness.acp import (
    AcpChannel,
    AcpError,
    AcpRunBinding,
    AcpSessionRuntime,
    AcpSessionSetup,
    AcpUpdate,
    PromptBlock,
    SteeringOutcome,
    acp_host_tool_turn_id,
)
from a13n_harness.acp.profile import PROFILE, PROFILE_VERSION
from a13n_harness.audio_input import AudioInputPolicy
from a13n_harness.capabilities import AsyncUserInteractionCapability
from a13n_harness.capabilities.codeact import CODEACT_CATALOG_SOURCE
from a13n_harness.capabilities.context import restored_history_summary
from a13n_harness.capabilities.skills import BoundSkillCatalog, SkillManager
from a13n_harness.content import ContentItem, content_items, input_request, request_input_content
from a13n_harness.context import AgentContext
from a13n_harness.environment.commands import ArgvCommand, CommandRequest
from a13n_harness.environment.dynamic import (
    DynamicEnvironmentCapability,
    DynamicEnvironmentConfiguration,
    tool_environment,
)
from a13n_harness.environment.providers import BoundEnvironment
from a13n_harness.events import input_events
from a13n_harness.input import RunInputValue
from a13n_harness.media_types import base64_encoded_bytes, normalize_audio_media_type
from a13n_harness.model_context import ModelContextBlock, ModelContextHistory, ModelContextPlacement
from a13n_harness.plugins import AbstractHarnessPlugin, PluginRunExchange, PluginRunNext
from a13n_harness.pricing import PricingCatalog
from a13n_harness.result import HarnessRunResult
from a13n_harness.state import HarnessState
from a13n_harness.tools.identity import TOOL_IDENTITY_KEY, ToolIdentity
from a13n_harness.tools.permission_gate import check_permission
from a13n_harness.tools.permissions import ToolPermissionsCapability
from a13n_harness.toolsets.interaction import AskUserQuestionRequest, UserQuestion
from a13n_harness.usage import BoundedRequestUsage, ModelUsageRecord
from a13n_logging import get_logger
from a13n_stream_protocol.acp import AcpRunStream
from acp import RequestError, schema
from anyio import CancelScope, Event, create_task_group, current_time, move_on_after, to_thread
from anyio.abc import TaskGroup
from packaging.version import InvalidVersion, Version
from pydantic import BaseModel, ConfigDict, ValidationError
from pydantic_ai import BinaryContent, RunContext, TextContent
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.exceptions import ApprovalRequired, ToolFailed
from pydantic_ai.messages import (
    CapabilityEvent,
    ModelMessage,
    ModelMessagesTypeAdapter,
    ModelRequest,
    ModelResponse,
    TextPart,
    ToolReturnPart,
)
from pydantic_ai.tools import DeferredToolRequests, DeferredToolResults, ToolApproved, ToolDefinition, ToolDenied
from pydantic_ai.toolsets import AbstractToolset, FunctionToolset
from pydantic_ai.usage import RunUsage

from a13n_harness_ui.acp_inputs import AcpInputs
from a13n_harness_ui.acp_peer_display import PeerToolDisplay, peer_cost, profile_enabled, usage_coverage
from a13n_harness_ui.acp_sessions import (
    ACP_RPC_SECONDS,
    AcpModelDiscovery,
    AcpSessions,
    AcpSessionState,
    acp_commands,
    acp_current_model_id,
    acp_display_option_ids,
    acp_model_needs_discovery,
    acp_option_labels,
    acp_options,
    acp_options_scope,
    acp_session_deadline,
    apply_acp_options,
    require_acp_model,
    unbound_model_key,
)
from a13n_harness_ui.acp_usage import estimate_acp_usage
from a13n_harness_ui.background_input import PROMPT_COMPLETION_SOURCES, TOOL_COMPLETION_SOURCE, completion_input_ids
from a13n_harness_ui.configuration.models import AcpAgentPreset, AcpAgentResource
from a13n_harness_ui.control_markers import (
    FINISH_SILENTLY_MARKER,
    is_quiet_completion_marker,
    is_quiet_completion_prefix,
)
from a13n_harness_ui.conversation import assistant_excerpt_text, input_excerpt
from a13n_harness_ui.environment_paths import BUILTIN_SKILLS_SOURCE_ID, acp_skill_host_path
from a13n_harness_ui.errors import HarnessUiError
from a13n_harness_ui.goal import GoalCapability, GoalContinuation, GoalState
from a13n_harness_ui.latency import report_dispatch
from a13n_harness_ui.mcp_runtime.inputs import Inputs
from a13n_harness_ui.restart import GracefulRestart
from a13n_harness_ui.schedules.capability import ScheduleCapability
from a13n_harness_ui.skill_input import format_skill_selection
from a13n_harness_ui.surfaces import ThreadRole
from a13n_harness_ui.thread_files import ThreadAttachment, read_retained_attachment

# This adapter release ships Claude Code 2.1.333 with native project AGENTS.md discovery.
_CLAUDE_NATIVE_AGENTS_MD = Version("0.115.0")
_MAX_AGENTS_MD_BYTES = 32 * 1024
_MAX_EMBEDDED_ATTACHMENT_BYTES = 64 * 1024
# Leave space for the prompt, context, and JSON-RPC envelope in the 16 MiB ACP frame.
_RETAINED_AUDIO_PROMPT_BYTES = AudioInputPolicy().max_audio_bytes
_STEER_CANCEL_GRACE_SECONDS = 5.0
_NATIVE_STEER_SETTLEMENT_SECONDS = 5.0
_EXCLUDED_ACP_CONTEXT_SOURCES = frozenset({"a13n.environment", "a13n.environment-mounts"})
_HOST_TOOLS_SOURCE = "a13n.acp.host_tools"
_TOOL_EXECUTION_GUIDANCE_SOURCE = "a13n.acp.tool_execution"
_TOOL_EXECUTION_CONTROLS = frozenset(
    {"tool_execution_info", "tool_execution_wait", "tool_execution_result", "tool_execution_cancel"}
)
_CODEACT_RUNNERS = ("run_code", "run_program")
_INBOX_REMINDER_SOURCE = "a13n-harness-ui.inbox-reminder"
_INPUT_SURFACE_SOURCE = "a13n-harness-ui.input-surface"
_SKILLS_SELECTION_SOURCE = "a13n-harness-ui.skills"
_RESTART_PROMPT = (
    "The host application restarted and interrupted the previous turn. Inspect the current workspace and "
    "environment state and any retained outputs before retrying external operations with side effects. "
    "Continue completing the previous request."
)


class _AcpRestartState(AcpSessionState):
    # Retain exact wire content only if the Host paused before dispatch. A
    # cancelled prompt already belongs to the peer's resumed conversation.
    pending_prompt: tuple[PromptBlock, ...] | None = None
    pending_goal_plan: GoalContinuation | None = None
    pending_user_input: bool = False
    first_prompt_pending: bool = False


def _is_readable_regular_file(path: Path) -> bool:
    try:
        return path.is_file() and os.access(path, os.R_OK)
    except OSError:
        return False


def _read_bounded_utf8(path: Path, max_bytes: int) -> str | None:
    try:
        with path.open("rb") as stream:
            raw = stream.read(max_bytes + 1)
    except OSError:
        return None
    truncated = len(raw) > max_bytes
    text = raw[:max_bytes].decode("utf-8", errors="ignore").strip()
    if not text:
        return None
    if truncated:
        text += "\n\n[Truncated at 32 KiB; read the file on disk for the remainder.]"
    return text


def _claude_owns_project_instructions(agent_info: schema.Implementation | None) -> bool:
    """Delegate project instruction discovery to the official Claude adapter from 0.115.0 onward."""
    if agent_info is None or agent_info.name != "@agentclientprotocol/claude-agent-acp":
        return False
    try:
        return Version(agent_info.version) >= _CLAUDE_NATIVE_AGENTS_MD
    except InvalidVersion:
        return False


def workspace_agents_instructions(
    preset: AcpAgentPreset,
    cwd: str,
    additional_directories: tuple[str, ...],
    agent_info: schema.Implementation | None = None,
) -> tuple[str, ...]:
    """Resolve preset-aware workspace AGENTS.md instructions for an ACP session."""
    sections: list[str] = []
    cwd_agents = Path(cwd) / "AGENTS.md"
    if _is_readable_regular_file(cwd_agents):
        if preset == "gemini_cli" or (preset == "claude_code" and not _claude_owns_project_instructions(agent_info)):
            content = _read_bounded_utf8(cwd_agents, _MAX_AGENTS_MD_BYTES)
            if content is not None:
                sections.append(
                    f"# AGENTS.md instructions ({cwd_agents})\n\n<INSTRUCTIONS>\n{content}\n</INSTRUCTIONS>"
                )
        elif preset == "custom":
            sections.append(
                f"Project instructions are available in {cwd_agents}; read it if your runtime has not already loaded it."
            )
    extra_agents = [
        str(candidate)
        for directory in additional_directories
        if _is_readable_regular_file(candidate := Path(directory) / "AGENTS.md")
    ]
    if extra_agents:
        sections.append("Additional project root AGENTS.md files: " + ", ".join(extra_agents) + ".")
    return tuple(sections)


def _format_acp_skills_index(
    catalog: BoundSkillCatalog | None, preset: AcpAgentPreset, primary_alias: str
) -> str | None:
    # agy acp discovers these two roots itself. Composer still uses the full catalog.
    native_sources = (
        {"a13n-harness-ui:user-skills", f"a13n-harness-ui:project:{primary_alias}"}
        if preset == "antigravity"
        else set()
    )
    items = tuple(
        item
        for item in (catalog.items if catalog is not None else ())
        if item.source_id not in native_sources
        and not (item.name == "harness-ui-operations" and item.source_id == BUILTIN_SKILLS_SOURCE_ID)
    )
    if not items:
        return None
    lines = [
        '<available-skills source="harness-ui">',
        "The following Harness UI Skills are available for this session. When a skill directly applies, "
        "read its SKILL.md in full from the listed Host path before following its workflow.",
    ]
    for item in items:
        host_path = acp_skill_host_path(item.alias, item.path).rstrip("/") + "/SKILL.md"
        summary = " ".join(item.description.split())
        lines.append(
            f"<skill name={quoteattr(item.name)} source={quoteattr(item.source_id)} "
            f"path={quoteattr(host_path)}>{escape(summary)}</skill>"
        )
    lines.append("</available-skills>")
    return "\n".join(lines)


def _exposes_quiet_completion(role: ThreadRole, *, devices: bool) -> bool:
    return role != "ordinary" or devices


def _host_framing(
    available_tools: frozenset[str],
    *,
    role: ThreadRole = "ordinary",
    devices: bool = False,
    inbound: bool = False,
) -> str:
    surface = (
        "ACP client connection, Thread and Project"
        if inbound
        else "WebUI or TUI, Thread, Project and Coordinator collaboration"
    )
    hints = [
        f"You are an external ACP agent running inside a13n Harness UI. The Host owns the {surface}, "
        "the harness-host MCP server, and Harness UI Skills. "
        "Follow Harness UI runtime context and response-surface guidance over conflicting standalone CLI assumptions "
        "about terminal output, local artifacts, slash commands, or question tools.",
        "Host tool names in these instructions and runtime blocks refer to harness-host MCP tools. "
        "Call each by its exact declared name in your tool catalog.",
        "Always give a concise user-facing reply to a direct user message. Report the outcome, current status, "
        "dispatched work, or blockers, even after calling create_worker, send_thread_message, or post_to_inbox.",
        "Use your runtime's wait or result mechanism for your own background commands, timers, or subagents. "
        "If your runtime ends the turn to wait, give a brief status line and report the final result when it completes.",
    ]
    if devices:
        hints.append(
            "Your built-in tools and ACP file and terminal callbacks run locally. Use harness-host file and shell "
            "tools only for attached remote Devices. Set alias and use paths on that Device; "
            "omit the selector only for a listed default_mount. Inside commands use target-native paths. "
            "Read local output spill files with your built-in tools. run_program selects its source separately "
            "from the full Run by alias; tools inside the program retain the Device view."
        )
    if runners := [name for name in _CODEACT_RUNNERS if name in available_tools]:
        hints.append(
            f"Use harness-host {' or '.join(runners)} to run restricted Python. Batch tools listed in the CodeAct "
            "catalog, such as multi-step browser workflows, or manage explicit state with store, load and forget. "
            "In Python, call the listed functions by their Python names with keyword arguments. "
            "Continue to use your built-in tools for local files and shell commands."
        )
    if "ask_user_question_async" in available_tools:
        hints.append("Use harness-host ask_user_question_async for structured choices the user can answer later.")
    if "ask_user_question" in available_tools:
        hints.append(
            "Use harness-host ask_user_question for structured choices or confirmations within the active prompt."
        )
    if "post_to_inbox" in available_tools:
        hints.append("Use harness-host post_to_inbox for cross-chat alerts about results, milestones, or decisions.")
    if _exposes_quiet_completion(role, devices=devices):
        hints.append(
            f"Use {FINISH_SILENTLY_MARKER} on its own line only for an automatic or non-user wake that needs no "
            "user-facing reply, outside Goal mode and with no pending input. Examples include a Host lifecycle "
            "notice, a tool-completion wake, a scheduled check with nothing new to report, or a managed worker "
            "turn already reported via send_thread_message. Never use the marker for a direct user message or as "
            "a placeholder while waiting on your own background commands, timers, or subagents."
        )
    return "## Harness UI Host\n\n" + " ".join(hints)


class _QuietMarkerBuffer:
    """Buffer only the short leading prefix of a standalone [FINISH_SILENTLY] segment."""

    _MAX_CHUNKS = 32

    def __init__(self) -> None:
        self._chunks: list[schema.AgentMessageChunk] = []
        self._text = ""
        self._message_id: str | None = None
        self._active = True

    def reset(self) -> None:
        self._chunks.clear()
        self._text = ""
        self._message_id = None
        self._active = True

    def _flush(self) -> list[schema.AgentMessageChunk]:
        flushed = list(self._chunks)
        self._chunks.clear()
        self._text = ""
        return flushed

    def accept(
        self, chunk: schema.AgentMessageChunk, *, steering_in_flight: bool = False
    ) -> list[schema.AgentMessageChunk]:
        if not isinstance(chunk.content, schema.TextContentBlock):
            self._active = False
            return [*self._flush(), chunk]
        if not chunk.content.text and isinstance((chunk.field_meta or {}).get(PROFILE), dict):
            if self._chunks and chunk.message_id == self._message_id:
                self._chunks.append(chunk)
                if len(self._chunks) >= self._MAX_CHUNKS:
                    self._active = False
                    return self._flush()
                return []
            return [chunk]
        emitted: list[schema.AgentMessageChunk] = []
        if self._chunks and chunk.message_id != self._message_id:
            if not is_quiet_completion_marker(self._text):
                emitted.extend(self._flush())
            else:
                self._chunks.clear()
                self._text = ""
            self._active = True
            self._message_id = chunk.message_id
        elif not self._active and chunk.message_id != self._message_id:
            self._active = True
            self._message_id = chunk.message_id
        if not self._active:
            return [*emitted, chunk]
        if not self._chunks:
            self._message_id = chunk.message_id
        previous_was_marker = bool(self._chunks) and is_quiet_completion_marker(self._text)
        candidate = self._text + chunk.content.text
        if len(self._chunks) + 1 < self._MAX_CHUNKS and is_quiet_completion_prefix(candidate):
            self._chunks.append(chunk)
            self._text = candidate
            return emitted
        self._active = False
        if steering_in_flight and previous_was_marker:
            self._chunks.clear()
            self._text = ""
            emitted.append(chunk)
        else:
            self._chunks.append(chunk)
            emitted.extend(self._flush())
        return emitted

    def consume_on_non_text(self) -> list[schema.AgentMessageChunk]:
        flushed = [] if is_quiet_completion_marker(self._text) else self._flush()
        self.reset()
        return flushed

    def finish_prompt(self) -> tuple[bool, list[schema.AgentMessageChunk]]:
        """Report whether the final segment was consumed as a quiet marker."""
        if self._chunks and is_quiet_completion_marker(self._text):
            self.reset()
            return True, []
        flushed = self._flush()
        self.reset()
        return False, flushed


def _merge_delivered_context(
    existing: tuple[tuple[str, str | None, str], ...],
    blocks: Sequence[ModelContextBlock],
) -> tuple[tuple[str, str | None, str], ...]:
    if not blocks:
        return existing
    entries: dict[tuple[str, str | None], str] = {(source_id, key): digest for source_id, key, digest in existing}
    for block in blocks:
        entries[(block.source_id, block.key)] = block.content_hash
    return tuple((source_id, key, digest) for (source_id, key), digest in entries.items())


def _read_small_utf8_file(path: Path, max_bytes: int) -> str | None:
    try:
        if path.is_symlink() or not path.is_file():
            return None
        with path.open("rb") as stream:
            raw = stream.read(max_bytes + 1)
    except OSError:
        return None
    if len(raw) > max_bytes or b"\x00" in raw:
        return None
    try:
        return raw.decode("utf-8")
    except UnicodeDecodeError:
        return None


def _message_key(message: ModelMessage) -> str:
    return sha256(ModelMessagesTypeAdapter.dump_json([message])).hexdigest()


def acp_session_covers_history(session: AcpSessionState, history: Sequence[ModelMessage]) -> bool:
    return bool(session.prompted and history and session.synced_message_key == _message_key(history[-1]))


def _prior_conversation(history: Sequence[ModelMessage], session: AcpSessionState) -> tuple[str, ...]:
    synced = min(session.synced_messages, len(history))
    if synced and _message_key(history[synced - 1]) != session.synced_message_key:
        # Compaction can relocate or replace the saved prefix boundary.
        synced = next(
            (
                index + 1
                for index in range(len(history) - 1, -1, -1)
                if _message_key(history[index]) == session.synced_message_key
            ),
            0,
        )
    return visible_conversation_context(history[synced:])


def visible_conversation_context(history: Sequence[ModelMessage]) -> tuple[str, ...]:
    lines: list[str] = []
    remaining = 8000
    summary = restored_history_summary(history)
    for message in reversed(history[-64:]):
        if isinstance(message, ModelRequest):
            if (message.metadata or {}).get("a13n.context") in {"handoff", "compaction"}:
                continue
            text = input_excerpt(request_input_content(message), include_long_text_preview=False)
            tools = [part.tool_name for part in message.parts if isinstance(part, ToolReturnPart)]
            line = f"User: {text}" if text else ""
            if tools:
                # Tool payloads can include credentials or non-display data. Keep names, not raw results.
                line += ("\n" if line else "") + "Tools returned: " + ", ".join(dict.fromkeys(tools))
        else:
            text = "\n".join(part.content for part in message.parts if isinstance(part, TextPart))
            line = f"Assistant: {text}" if text else ""
        if line:
            line = escape(line[: min(1800, remaining)])[:remaining]
            lines.append(line)
            remaining -= len(line) + 1
            if remaining <= 0:
                break
    if summary and remaining > 0:
        lines.append("Earlier conversation: " + escape(summary[: min(1800, remaining)])[:remaining])
    if not lines:
        return ()
    body = "\n".join(reversed(lines))
    return (f"<prior-thread-conversation>\n{body}\n</prior-thread-conversation>",)


_NAMESPACE = "a13n.acp"
_SHELL = ToolDefinition(
    name="shell_exec",
    description="Execute a command requested by an external ACP Agent.",
    metadata={TOOL_IDENTITY_KEY: ToolIdentity("environment.shell_exec", "review")},
)


class _ExecutePermissionInput(BaseModel):
    model_config = ConfigDict(strict=True, extra="forbid")

    command: str
    args: list[str] = []
    cwd: str | None = None
    alias: str | None = None
    env: dict[str, str] = {}


def _device_tool_kind(name: str) -> schema.ToolKind:
    if name.startswith("shell_"):
        return "execute"
    if name in {"write", "edit", "multi_edit"}:
        return "edit"
    if name in {"view", "file_info"}:
        return "read"
    if name in {"glob", "grep"}:
        return "search"
    if name == "move":
        return "move"
    if name == "delete":
        return "delete"
    return "other"


def _device_targets(name: str, arguments: dict[str, Any], default: str | None) -> tuple[str, ...]:
    def label(alias: str | None, path: str | None) -> str:
        target = alias if alias is not None else default
        return f"{target or '(no alias)'}: {path or '.'}"[:256]

    if name == "copy":
        pairs = arguments.get("pairs", [])
        targets = [
            f"{role}: {label(pair.get(role + '_alias'), pair.get(role))}"[:256]
            for pair in pairs[:16]
            for role in ("src", "dst")
        ]
        if len(pairs) > 16:
            targets.append(f"+{len(pairs) - 16} more pairs")
        return tuple(targets)
    if arguments.get("process_id"):
        return (f"Process: {arguments['process_id']}"[:256],)
    path = next((arguments[key] for key in ("file_path", "path", "root", "cwd") if arguments.get(key)), None)
    return (label(arguments.get("alias"), path),)


@dataclass
class _DeviceApprovals(AbstractCapability[AgentContext]):
    interactions: AcpInputs | None
    aliases: frozenset[str]

    async def handle_deferred_tool_calls(
        self, ctx: RunContext[AgentContext], *, requests: DeferredToolRequests
    ) -> DeferredToolResults | None:
        results = DeferredToolResults()
        for call in requests.approvals:
            definition = ctx.tools.get(call.tool_name)
            identity = (definition.metadata or {}).get(TOOL_IDENTITY_KEY) if definition else None
            if not isinstance(identity, ToolIdentity) or not identity.tool_id.startswith(
                ("environment.", "filesystem.")
            ):
                continue
            arguments = call.args_as_dict()
            approved = False
            if self.interactions is not None and not ctx.deps.unattended:
                default = tool_environment(ctx.deps).snapshot.default_mount
                targets = _device_targets(call.tool_name, arguments, default if default in self.aliases else None)
                try:
                    selected = await self.interactions.permission(
                        schema.ToolCallUpdate(
                            tool_call_id=call.tool_call_id,
                            kind=_device_tool_kind(call.tool_name),
                            name=call.tool_name,
                            title=f"Allow remote Device tool {call.tool_name}?",
                            raw_input=arguments,
                        ),
                        (
                            schema.PermissionOption(option_id="allow", name="Allow once", kind="allow_once"),
                            schema.PermissionOption(option_id="reject", name="Reject", kind="reject_once"),
                        ),
                        targets=targets,
                    )
                    self.interactions.require_active()
                except HarnessUiError as exc:
                    results.approvals[call.tool_call_id] = ToolDenied(str(exc))
                    continue
                approved = selected == "allow"
            results.approvals[call.tool_call_id] = ToolApproved() if approved else ToolDenied("Device tool denied.")
        return results if results.approvals else None


def _bind_shell_review(
    binding: AcpRunBinding,
    context: RunContext[AgentContext],
    interactions: AcpInputs | None,
    local_environment: BoundEnvironment,
) -> None:
    async def review(
        tool_call_id: str, command: ArgvCommand, cwd: str | None, environment: dict[str, str], alias: str
    ) -> bool | None:
        arguments = {
            "command": [command.executable, *command.arguments],
            "cwd": cwd,
            "environment": environment,
            "alias": alias,
        }
        try:
            await check_permission(
                replace(context, tool_call_id=tool_call_id, tool_name=_SHELL.name),
                _SHELL,
                arguments,
                environment=local_environment,
            )
        except ApprovalRequired:
            return None
        except ToolFailed:
            return False
        return True

    def summary(command: ArgvCommand, cwd: str | None, environment: dict[str, str]) -> str:
        return (
            f"Allow this command?\n\n{[command.executable, *command.arguments]!r}"
            f"\n\nWorking directory: {cwd or 'default'}"
            f"\nEnvironment overrides: {', '.join(sorted(environment)) or 'none'}"
        )

    async def terminal(request: CommandRequest, alias: str) -> bool:
        assert isinstance(request.command, ArgvCommand)
        environment = dict(request.environment.set)
        tool_call_id = f"call-{uuid4().hex}"
        decision = await review(tool_call_id, request.command, request.cwd, environment, alias)
        if decision is not None:
            return decision
        message = summary(request.command, request.cwd, environment)
        if interactions is None or len(message) > 8192:
            return False
        selected = await interactions.permission(
            schema.ToolCallUpdate(
                tool_call_id=tool_call_id,
                kind="execute",
                name="shell_exec",
                raw_input={
                    "command": request.command.executable,
                    "args": list(request.command.arguments),
                    "alias": alias,
                    "cwd": request.cwd,
                    "env": environment,
                },
            ),
            (
                schema.PermissionOption(option_id="allow", name="Allow once", kind="allow_once"),
                schema.PermissionOption(option_id="reject", name="Reject", kind="reject_once"),
            ),
            targets=(alias,),
        )
        return selected == "allow"

    async def permission(call: schema.ToolCallUpdate, options: tuple[schema.PermissionOption, ...]) -> str | None:
        if len({option.option_id for option in options}) != len(options):
            return None
        try:
            raw = _ExecutePermissionInput.model_validate(call.raw_input)
            command = ArgvCommand(executable=raw.command, arguments=tuple(raw.args))
            if binding.resolve_local_path is None:
                return None
            ref = binding.resolve_local_path(raw.cwd, "terminal")
            if raw.alias is not None and raw.alias != ref.alias:
                return None
        except ValueError:
            return None
        decision = await review(call.tool_call_id, command, ref.path, raw.env, ref.alias)
        message = summary(command, ref.path, raw.env)
        if decision is False or interactions is None or len(message) > 8192:
            return None
        # A reviewed execute request can authorize this invocation only.
        options = tuple(
            option.model_copy(update={"name": "Allow once" if option.kind == "allow_once" else "Reject"})
            for option in options
            if option.kind in {"allow_once", "reject_once"}
        )
        reviewed_call = call.model_copy(
            update={
                "kind": "execute",
                "raw_input": {
                    "command": raw.command,
                    "args": raw.args,
                    "alias": ref.alias,
                    "cwd": ref.path,
                    "env": raw.env,
                },
            }
        )
        return await interactions.permission(reviewed_call, options, targets=(ref.alias,))

    binding.review_command = terminal
    binding.review_permission_command = permission


@dataclass(kw_only=True)
class AcpDisplayEvent(CapabilityEvent, namespace="a13n.acp", name="display", dispatch="immediate"):
    events: tuple[dict[str, Any], ...]


class _RetainedAudioBlock(schema.AudioContentBlock):
    """A negotiated block with a path reference already present in the prompt."""


def _bound_merged_audio(blocks: list[PromptBlock]) -> list[PromptBlock]:
    remaining = _RETAINED_AUDIO_PROMPT_BYTES - sum(
        len(block.data)
        for block in blocks
        if isinstance(block, (schema.ImageContentBlock, schema.AudioContentBlock))
        and not isinstance(block, _RetainedAudioBlock)
    )
    bounded: list[PromptBlock] = []
    for block in blocks:
        if isinstance(block, _RetainedAudioBlock):
            if len(block.data) > remaining:
                continue
            remaining -= len(block.data)
        bounded.append(block)
    return bounded


@dataclass(frozen=True)
class _AcpSteer:
    value: RunInputValue
    blocks: list[PromptBlock]
    retained: list[ContentItem]


@dataclass
class _AcpPromptAttempt:
    """One outbound transport offer, with fresh evidence for each dispatch."""

    started_at: datetime | None = None
    model: str | None = None
    may_have_run: bool = False
    goal: GoalState | None = None
    goal_audit_epoch: int = 0
    context_blocks: tuple[ModelContextBlock, ...] = ()
    context_confirmations: list[Callable[[], None]] = field(default_factory=list)

    @property
    def dispatched(self) -> bool:
        return self.started_at is not None


@dataclass(frozen=True)
class _AcpPromptSettlement:
    response: schema.PromptResponse
    suspended_for_restart: bool


@dataclass
class _AcpPromptTurn:
    """State retained across the initial prompt and any steering or Goal prompts."""

    session: AcpSessionState
    persisted_session: AcpSessionState
    prompt: Sequence[PromptBlock]
    prior_conversation: tuple[str, ...]
    pending_user_input: bool
    first_prompt_pending: bool
    prompt_settled: bool = False
    may_have_run: bool = False
    native_accepted: bool = False
    restart_paused: bool = False
    pending_prompt: tuple[PromptBlock, ...] | None = None
    pending_goal_plan: GoalContinuation | None = None

    def pause_before_dispatch(self, prompt: Sequence[PromptBlock] | None, goal_plan: GoalContinuation | None) -> None:
        self.restart_paused = True
        self.pending_prompt = tuple(prompt) if prompt is not None else None
        self.pending_goal_plan = goal_plan if prompt is not None else None

    def runtime_state_changed(self) -> bool:
        def runtime_state(session: AcpSessionState) -> tuple:
            return (
                session.context_window,
                session.peer_reported_session_cost,
                session.peer_usage_coverage,
                session.delivered_context,
            )

        return runtime_state(self.session) != runtime_state(self.persisted_session)


type _DeferredInputDisplay = tuple[RunInputValue, Literal["user", "steering"], str, bool]


@dataclass
class _AcpPromptDisplay:
    """Keep peer updates behind the displayed inputs that prompted them."""

    context: AgentContext
    input_ready: Event | None = None
    deferred: list[_DeferredInputDisplay] = field(default_factory=list)
    deferred_done: Event | None = None

    async def wait_for_input(self) -> None:
        while self.input_ready is not None and not self.input_ready.is_set():
            await self.input_ready.wait()

    async def wait_for_deferred(self) -> None:
        while self.deferred_done is not None and not self.deferred_done.is_set():
            await self.deferred_done.wait()

    async def flush_deferred(self, *, include_completions: bool) -> None:
        await self.wait_for_deferred()
        if not self.deferred:
            return
        queued = self.deferred[:]
        self.deferred.clear()
        done = self.deferred_done = Event()
        try:
            for value, source, input_id, is_completion in queued:
                if is_completion and not include_completions:
                    continue
                for event in input_events(value, source=source, input_id=input_id):
                    await self.context.events.emit(event)
        finally:
            done.set()


@dataclass
class AcpTurn(AbstractHarnessPlugin):
    """One admitted Run; the session owner keeps connections separate from Run policy."""

    sessions: AcpSessions
    resource: AcpAgentResource
    digest: str
    setup: AcpSessionSetup
    policy_digest: str | None = field(default=None, kw_only=True)
    scratch: bool = field(default=False, kw_only=True)
    primary_alias: str = field(default="thread-files", kw_only=True)
    device_aliases: frozenset[str] = field(default=frozenset(), kw_only=True)
    role: ThreadRole = field(default="ordinary", kw_only=True)
    scheduled: bool = field(default=False, kw_only=True)
    inbound: bool = field(default=False, kw_only=True)
    emit: Callable[[dict[str, Any]], None] | None = None
    capabilities: Sequence[AbstractCapability[AgentContext]] = ()
    toolsets: Sequence[AbstractToolset[AgentContext]] = ()
    inputs: Inputs | None = None
    interaction_timeout_seconds: float | None = None
    ask_user_question_mode: Literal["async", "sync"] | None = "async"
    thread_files: Path | None = None
    shell_review: Callable[[str], Awaitable[ToolPermissionsCapability]] | None = None
    channel: AcpChannel | None = None
    bind_environment: Callable[[AgentContext], AcpRunBinding] = lambda _: AcpRunBinding()
    goal: GoalCapability | None = None
    skill_manager: SkillManager | None = None
    on_skill_catalog: Callable[[BoundSkillCatalog], None] | None = None
    runtime: AcpSessionRuntime | None = None
    saved: AcpSessionState | None = None
    persist: Callable[[AcpSessionState], Awaitable[None]] | None = None
    update_title: Callable[[str], Awaitable[None]] | None = None
    update_commands: Callable[[], None] | None = None
    pending_prompt_dispatch: Callable[[bool], Awaitable[None]] | None = None
    pending_prompt_incorporated: bool = field(init=False, default=False)
    mark_completion_uncertain: Callable[[tuple[str, ...]], Awaitable[None]] | None = None
    restore_completion_unoffered: Callable[[tuple[str, ...]], Awaitable[None]] | None = None
    prewarm: bool = False
    restart: GracefulRestart | None = None
    resume_from_restart: bool = False
    on_ready: Callable[[], Coroutine[Any, Any, None]] | None = None
    pricing_catalog: PricingCatalog | None = None
    failed_state: HarnessState | None = field(init=False, default=None)
    silent_exit: bool = field(init=False, default=False)
    visible_reply: str = field(init=False, default="")
    _stop_requested: bool = False
    _accepting_steer: bool = False
    _pending_steers: list[_AcpSteer] = field(default_factory=list)
    _steer_cancel: Event | None = None
    _record_steer: Callable[[_AcpSteer], Awaitable[None]] | None = None
    _native_steers: dict[CancelScope, Event] = field(default_factory=dict)

    @property
    def plugin_id(self) -> str:
        return _NAMESPACE

    @property
    def current_model_id(self) -> str | None:
        return acp_current_model_id(self.runtime) if self.runtime is not None else None

    def _retained_host_path(self, metadata: dict[str, Any] | None) -> Path | None:
        if (
            self.thread_files is None
            or not isinstance(metadata, dict)
            or metadata.get("mount") != "thread-files"
            or not isinstance(path := metadata.get("path"), str)
        ):
            return None
        return self.thread_files / path

    def _skill_selection_text(self, item: ContentItem, fallback: str) -> str:
        namespace = (item.metadata.model_extra or {}).get("harness_ui")
        selected = namespace.get("selected_skills") if isinstance(namespace, dict) else None
        if not isinstance(selected, list) or not selected:
            return fallback
        entries: list[tuple[str, str, str, str]] = []
        for entry in selected:
            if (
                isinstance(entry, dict)
                and isinstance(name := entry.get("name"), str)
                and isinstance(source_id := entry.get("source_id"), str)
                and isinstance(alias := entry.get("alias"), str)
                and isinstance(logical_path := entry.get("logical_path"), str)
            ):
                entries.append((name, source_id, alias, logical_path))
        return format_skill_selection(entries, host_paths=True) if entries else fallback

    def _attachment_blocks(
        self,
        item: ContentItem,
        *,
        prompt_capabilities: schema.PromptCapabilities,
        text_only: bool,
        audio_bytes: int,
        inline_audio_paths: set[Path],
    ) -> list[PromptBlock]:
        value = item.value
        assert isinstance(value, TextContent)
        namespace = (item.metadata.model_extra or {}).get("harness_ui")
        if not isinstance(namespace, dict) or namespace.get("mount") != "thread-files":
            return [schema.TextContentBlock(text=value.content)]
        if namespace.get("captured_source_text") or namespace.get("goal_reference"):
            return [schema.TextContentBlock(text=value.content)]
        path = namespace.get("path")
        if not isinstance(path, str):
            return [schema.TextContentBlock(text=value.content)]
        host_path = self._retained_host_path(namespace)
        resolved_path = host_path.as_posix() if host_path is not None else path
        attachment = namespace.get("attachment")
        attachment_dict = attachment if isinstance(attachment, dict) else {}
        raw_name = attachment_dict.get("name")
        att_name = raw_name if isinstance(raw_name, str) else Path(path).name
        raw_media_type = attachment_dict.get("media_type")
        media_type = raw_media_type if isinstance(raw_media_type, str) else "application/octet-stream"
        raw_size = attachment_dict.get("size")
        size = raw_size if isinstance(raw_size, int) else None
        source = attachment_dict.get("source")
        if namespace.get("long_text"):
            characters = namespace.get("characters")
            char_label = f" ({characters} characters)" if isinstance(characters, int) else ""
            text = (
                f"The user's submitted text{char_label} is saved in a retained input file.\n"
                f"File: {resolved_path}\n"
                "Read this file to understand the user's request before answering. "
                "Read further sections as needed; no part of the original text is included inline."
            )
            blocks: list[PromptBlock] = [schema.TextContentBlock(text=text)]
            if not text_only and host_path is not None:
                blocks.append(
                    schema.ResourceContentBlock(uri=host_path.as_uri(), name=att_name, mime_type="text/plain")
                )
            return blocks
        composer = namespace.get("composer")
        label = composer.get("label") if isinstance(composer, dict) and isinstance(composer.get("label"), str) else None
        display_name = f"{label} ({att_name!r})" if label else repr(att_name)
        source_description = f" Selected Host source: {json.dumps(source)}." if source is not None else ""
        header = f"Attachment {display_name} ({media_type}): {resolved_path}.{source_description}"
        blocks = [schema.TextContentBlock(text=header)]
        if text_only or host_path is None or media_type.startswith("image/"):
            return blocks
        audio_type = normalize_audio_media_type(media_type)
        if audio_type.startswith("audio/"):
            if (
                prompt_capabilities.audio
                and self.thread_files is not None
                and host_path not in inline_audio_paths
                and audio_bytes >= 4
            ):
                try:
                    retained = ThreadAttachment.model_validate(attachment_dict)
                except ValidationError:
                    return blocks
                if path == retained.relative_path:
                    data = read_retained_attachment(self.thread_files, retained, max_bytes=(audio_bytes // 4) * 3)
                    if data is not None:
                        inline_audio_paths.add(host_path)
                        blocks.append(_RetainedAudioBlock(data=b64encode(data).decode("ascii"), mime_type=audio_type))
            return blocks
        if (
            prompt_capabilities.embedded_context
            and source is None
            and (size is None or size <= _MAX_EMBEDDED_ATTACHMENT_BYTES)
        ):
            embedded = _read_small_utf8_file(host_path, _MAX_EMBEDDED_ATTACHMENT_BYTES)
            if embedded is not None:
                blocks.append(
                    schema.EmbeddedResourceContentBlock(
                        resource=schema.TextResourceContents(
                            uri=host_path.as_uri(), mime_type=media_type, text=embedded
                        )
                    )
                )
                return blocks
        if host_path.is_file():
            blocks.append(schema.ResourceContentBlock(uri=host_path.as_uri(), name=att_name, mime_type=media_type))
        return blocks

    def build_prompt_blocks(
        self,
        value: RunInputValue | None,
        *,
        prompt_capabilities: schema.PromptCapabilities,
        text_only: bool = False,
    ) -> tuple[list[PromptBlock], list[ContentItem]]:
        blocks: list[PromptBlock] = []
        retained: list[ContentItem] = []
        items = content_items(value) if value is not None else []
        # Reserve space for pre-existing native blocks before admitting retained audio.
        audio_bytes = _RETAINED_AUDIO_PROMPT_BYTES
        inline_audio_paths: set[Path] = set()
        if not text_only and prompt_capabilities.audio:
            for item in items:
                part = item.value
                if item.metadata.source_id == _INPUT_SURFACE_SOURCE or not isinstance(part, BinaryContent):
                    continue
                if part.is_audio or (part.is_image and prompt_capabilities.image):
                    audio_bytes -= base64_encoded_bytes(len(part.data))
                if part.is_audio:
                    namespace = (item.metadata.model_extra or {}).get("harness_ui")
                    host_path = self._retained_host_path(namespace if isinstance(namespace, dict) else None)
                    if host_path is not None and audio_bytes >= 0:
                        inline_audio_paths.add(host_path)
        for item in items:
            if item.metadata.display or item.metadata.source_id in {_INPUT_SURFACE_SOURCE, TOOL_COMPLETION_SOURCE}:
                retained.append(item)
            if item.metadata.source_id == _INPUT_SURFACE_SOURCE:
                continue
            part = item.value
            if isinstance(part, str):
                blocks.append(schema.TextContentBlock(text=part))
            elif isinstance(part, TextContent):
                if item.metadata.source_id == _SKILLS_SELECTION_SOURCE:
                    blocks.append(schema.TextContentBlock(text=self._skill_selection_text(item, part.content)))
                else:
                    attachment_blocks = self._attachment_blocks(
                        item,
                        prompt_capabilities=prompt_capabilities,
                        text_only=text_only,
                        audio_bytes=audio_bytes,
                        inline_audio_paths=inline_audio_paths,
                    )
                    if isinstance(last := attachment_blocks[-1], schema.AudioContentBlock):
                        audio_bytes -= len(last.data)
                    blocks.extend(attachment_blocks)
            elif isinstance(part, BinaryContent):
                namespace = (item.metadata.model_extra or {}).get("harness_ui")
                host_path = self._retained_host_path(namespace if isinstance(namespace, dict) else None)
                if not text_only and part.is_image and prompt_capabilities.image:
                    blocks.append(
                        schema.ImageContentBlock(data=b64encode(part.data).decode("ascii"), mime_type=part.media_type)
                    )
                elif (
                    not text_only
                    and part.is_audio
                    and prompt_capabilities.audio
                    and (host_path is None or host_path in inline_audio_paths)
                ):
                    cls = _RetainedAudioBlock if host_path is not None else schema.AudioContentBlock
                    blocks.append(cls(data=b64encode(part.data).decode("ascii"), mime_type=part.media_type))
                elif host_path is not None:
                    attachment = namespace.get("attachment") if isinstance(namespace, dict) else None
                    raw_name = attachment.get("name") if isinstance(attachment, dict) else None
                    att_name = raw_name if isinstance(raw_name, str) else host_path.name
                    kind = "Image" if part.is_image else "Audio" if part.is_audio else "Binary"
                    blocks.append(
                        schema.TextContentBlock(
                            text=(
                                f"{kind} attachment {att_name!r} ({part.media_type}) is saved on disk at {host_path.as_posix()}. "
                                "Inspect it from disk because this session does not accept inline media blocks."
                            )
                        )
                    )
                    if not text_only and not part.is_audio:
                        blocks.append(
                            schema.ResourceContentBlock(
                                uri=host_path.as_uri(), name=att_name, mime_type=part.media_type
                            )
                        )
                else:
                    raise AcpError("acp_input_unsupported", "The external Agent cannot accept this attachment.")
            else:
                raise AcpError("acp_input_unsupported", "The external Agent cannot accept this attachment.")
        return blocks, retained

    @property
    def accepting_steer(self) -> bool:
        return self._accepting_steer

    @property
    def can_steer_native(self) -> bool:
        runtime = self.runtime
        return (
            self.accepting_steer
            and runtime is not None
            and runtime.supports_steering
            and self._steer_cancel is not None
        )

    async def steer(
        self,
        value: RunInputValue,
        *,
        immediate: bool = True,
        allow_acp_queue: bool = True,
        before_remote_offer: Callable[[], Awaitable[None]] | None = None,
        restore_unoffered: Callable[[], Awaitable[None]] | None = None,
    ) -> SteeringOutcome:
        runtime = self.runtime
        if runtime is None or not self.accepting_steer:
            return "not_delivered"
        capabilities = runtime.capabilities.prompt_capabilities or schema.PromptCapabilities()
        if self.can_steer_native:
            generation = self._steer_cancel
            try:
                blocks, retained = await to_thread.run_sync(
                    partial(
                        self.build_prompt_blocks,
                        value,
                        prompt_capabilities=capabilities,
                        text_only=not runtime.supports_multimodal_steering,
                    )
                )
            except AcpError as exc:
                if exc.code != "acp_input_unsupported":
                    raise
            else:
                if self.runtime is runtime and self._steer_cancel is generation and self.can_steer_native:
                    delivery: SteeringOutcome = "unknown"
                    scope = CancelScope()
                    finished = self._native_steers[scope] = Event()
                    # The peer can stream a response to injected input before acknowledging it.
                    self.silent_exit = False
                    try:
                        with scope:
                            if before_remote_offer is not None:
                                await before_remote_offer()
                            try:
                                delivery = await runtime.steer(blocks)
                            except Exception:
                                # An exception after offering the wire request cannot establish non-delivery.
                                get_logger(__name__).warning("ACP steering outcome is unknown", exc_info=True)
                        if delivery == "accepted" and self._record_steer is not None:
                            try:
                                await self._record_steer(_AcpSteer(value, blocks, retained))
                            except Exception:
                                if allow_acp_queue:
                                    raise
                                get_logger(__name__).warning("Could not record accepted ACP steering", exc_info=True)
                    finally:
                        self._native_steers.pop(scope)
                        finished.set()
                    if delivery in {"accepted", "unknown"}:
                        return delivery
                    if restore_unoffered is not None:
                        await restore_unoffered()
        if not allow_acp_queue or self.runtime is not runtime or not self.accepting_steer:
            return "not_delivered"
        blocks, retained = await to_thread.run_sync(
            partial(self.build_prompt_blocks, value, prompt_capabilities=capabilities)
        )
        if not blocks or self.runtime is not runtime or not self.accepting_steer:
            return "not_delivered"
        self._pending_steers.append(_AcpSteer(value, blocks, retained))
        if immediate and self._steer_cancel is not None:
            self._steer_cancel.set()
        return "accepted"

    def request_stop(self) -> None:
        self._stop_requested = True
        self._accepting_steer = False
        self._pending_steers.clear()

    async def stop(self) -> bool:
        self.request_stop()
        if self.runtime is None:
            return False
        await self.runtime.cancel()
        return True

    async def _run_prompt(
        self,
        runtime: AcpSessionRuntime,
        dispatch: Callable[[TaskGroup, Event], Coroutine[Any, Any, schema.PromptResponse]],
        *,
        restart: GracefulRestart | None,
        thread_id: str,
    ) -> _AcpPromptSettlement:
        steer_cancel = Event()
        settled = Event()
        cancel_intent = False
        response: schema.PromptResponse | None = None
        prompt_error: Exception | None = None
        cancel_error: Exception | None = None
        async with create_task_group() as group:
            prompt_task = asyncio.create_task(dispatch(group, steer_cancel))

            async def watch(event: Event, *, steering: bool) -> None:
                nonlocal cancel_intent, cancel_error
                await event.wait()
                restarting = restart is not None and restart.requested and restart.can_pause(thread_id)
                if settled.is_set() or cancel_intent or self._stop_requested or (not steering and not restarting):
                    return
                cancel_intent = True
                try:
                    # Join the send even if the prompt settles while the notification is in flight.
                    with move_on_after(_STEER_CANCEL_GRACE_SECONDS, shield=True) as grace:
                        sent = await runtime.cancel()
                        grace.shield = False
                        if steering and sent:
                            await settled.wait()
                    if grace.cancel_called:
                        if steering:
                            raise AcpError(
                                "acp_steer_cancel_timeout",
                                "The external Agent did not finish the interrupted prompt; your instruction was not sent.",
                            )
                        raise AcpError(
                            "acp_restart_cancel_timeout", "Could not interrupt the external Agent for restart."
                        )
                except Exception as exc:
                    cancel_error = exc
                    # Inject cancellation once so runtime prompt cleanup can await transport shutdown.
                    prompt_task.cancel()

            group.start_soon(lambda: watch(steer_cancel, steering=True))
            if restart is not None:
                pause_requested = restart.pause_requested
                group.start_soon(lambda: watch(pause_requested, steering=False))
            try:
                response = await prompt_task
            except asyncio.CancelledError:
                if cancel_error is None:
                    raise
            except Exception as exc:
                prompt_error = exc
            finally:
                self._steer_cancel = None
                settled.set()
                group.cancel_scope.cancel()
        # A peer can acknowledge an injection after the prompt result. Let that
        # acknowledgement reach the transcript before this prompt's terminal cut.
        native_steers = tuple(self._native_steers.items())
        deadline = current_time() + _NATIVE_STEER_SETTLEMENT_SECONDS
        for scope, _ in native_steers:
            scope.deadline = deadline
        for _, finished in native_steers:
            await finished.wait()
        if cancel_error is not None:
            raise cancel_error
        if (
            isinstance(prompt_error, RequestError)
            and prompt_error.code == RequestError.request_cancelled().code
            and cancel_intent
        ):
            response = schema.PromptResponse(stop_reason="cancelled")
        elif prompt_error is not None:
            raise prompt_error
        assert response is not None
        restarting = restart is not None and restart.requested and restart.can_pause(thread_id)
        return _AcpPromptSettlement(
            response=response,
            suspended_for_restart=cancel_intent and restarting and response.stop_reason == "cancelled",
        )

    async def _record_usage(
        self,
        context: AgentContext,
        runtime: AcpSessionRuntime,
        response: schema.PromptResponse,
        *,
        request_started_at: datetime,
        selected_model: str | None,
    ) -> None:
        usage = response.usage
        assert usage is not None
        ledger = context.usage_attribution
        thought = usage.thought_tokens or 0
        output_tokens = usage.output_tokens
        if usage.input_tokens + output_tokens + thought <= usage.total_tokens:
            output_tokens += thought
        input_tokens = max(usage.input_tokens, usage.total_tokens - output_tokens)
        # Preserve the optional ACP counter alongside the normalized usage counters.
        details = {"thoughts_tokens": thought} if thought else {}
        if usage.cached_read_tokens is not None:
            details["cached_read_tokens"] = usage.cached_read_tokens
        if usage.cached_write_tokens is not None:
            details["cached_write_tokens"] = usage.cached_write_tokens
        record_id = f"model-{uuid4().hex}"
        record = ModelUsageRecord(
            record_id=record_id,
            run_id=ledger.run_id,
            response_ordinal=ledger.next_model_ordinal(),
            call_id=record_id,
            agent_instance_id=ledger.instance.agent_instance_id,
            parent_agent_instance_id=ledger.instance.parent_agent_instance_id,
            delegation_id=ledger.instance.delegation_id,
            source="acp",
            model_name=selected_model or acp_current_model_id(runtime),
            provider_name=self.resource.name,
            request_started_at=request_started_at,
            response_state="incomplete" if response.stop_reason == "cancelled" else "complete",
            outcome="cancelled" if response.stop_reason == "cancelled" else "completed",
            response_timestamp=datetime.now(UTC),
            request_usage=BoundedRequestUsage(
                input_tokens=input_tokens,
                output_tokens=output_tokens,
                details=details,
                cache_read_tokens=usage.cached_read_tokens or 0,
                cache_write_tokens=usage.cached_write_tokens or 0,
            ),
        )
        record = estimate_acp_usage(record, catalog=self.pricing_catalog, preset=self.resource.preset)
        refusal = ledger.finish(record_id, record)
        await ledger._flush(reason="model_request", trigger_record_id=record_id)
        if refusal is not None:
            raise refusal

    @property
    def workspace(self) -> str | None:
        return None if self.scratch else self.setup.cwd

    def _notify_commands(self) -> None:
        if self.update_commands is not None:
            try:
                self.update_commands()
            except Exception:
                get_logger(__name__).warning("Could not publish ACP command hint", exc_info=True)

    async def wrap_run(
        self, exchange: PluginRunExchange, call_next: PluginRunNext[Any]
    ) -> HarnessRunResult[str | None]:
        context = exchange.context
        restart = self.restart if not self.prewarm else None
        resuming = self.resume_from_restart and exchange.input.value is None
        if exchange.input.value is None and not self.prewarm and not resuming:
            raise AcpError("acp_input_required", "An external ACP turn requires a prompt.")
        previous = await exchange.export_current_state()
        restart_state = None
        if resuming:
            restart_state = await context.state.read(_NAMESPACE, _AcpRestartState, version="1")
            if (
                restart is None
                or restart_state is None
                or restart_state.digest != self.digest
                or restart_state.thread_id not in {None, context.thread_id}
                or not restart_state.session_id
                or not restart_state.prompted
            ):
                raise AcpError("acp_restart_session_missing", "The restart checkpoint has no matching ACP session.")
        if restart_state is not None:
            saved = restart_state
        else:
            legacy = await context.state.read(_NAMESPACE, AcpSessionState, version="1")
            saved = self.saved if self.saved is not None and self.saved.digest == self.digest else None
            if self.saved is not None and self.saved.session_id is None:
                if self.saved.digest == acp_options_scope(self.resource, self.workspace):
                    saved = self.saved
                elif saved is None and not self.prewarm:
                    raise AcpError(
                        "acp_option_invalid", "The ACP Agent or workspace changed. Select its options again."
                    )
            if (
                saved is None
                and legacy is not None
                and legacy.digest == self.digest
                and legacy.thread_id in {None, context.thread_id}
            ):
                saved = legacy
        saved_id = saved.session_id if saved is not None else None
        pending: list[dict[str, Any]] = []
        transcript = AcpRunStream(context.thread_id, context.run_id, self.emit or pending.append)

        async def publish() -> None:
            if pending:
                events = tuple(
                    event for event in pending if event["type"] not in {"RUN_STARTED", "RUN_FINISHED", "RUN_ERROR"}
                )
                pending.clear()
                if events:
                    await context.events.emit(AcpDisplayEvent(events=events))

        skill_catalog = None
        if self.skill_manager is not None:
            skill_catalog = await self.skill_manager.scan_environment(environment=context.environment)
        if not self.prewarm and self.on_skill_catalog is not None:
            self.on_skill_catalog(skill_catalog or BoundSkillCatalog(items=()))

        discovery = AcpModelDiscovery(context.thread_id, context.run_id)
        history = previous.message_history

        async def prepare_peer(resources: AsyncExitStack) -> Callable[[], Awaitable[HarnessRunResult[str | None]]]:
            resident, refresh_tools = await resources.enter_async_context(
                self.sessions.lease(
                    thread_id=context.thread_id,
                    digest=self.digest,
                    resource=self.resource,
                    cwd=self.setup.cwd,
                    scratch=self.scratch,
                    saved_session_id=saved_id,
                    saved_prompted=saved is not None and saved.prompted,
                    saved_explicit_options=saved.explicit_options if saved is not None else frozenset(),
                    discovery=discovery,
                    channel=self.channel,
                    interactive=self.inputs is not None and not context.unattended,
                    schedule_tools=self.channel is not None
                    and any(isinstance(capability, ScheduleCapability) for capability in self.capabilities),
                )
            )

            def project_prompt(capabilities: schema.PromptCapabilities | None):
                value = exchange.input.value
                items = content_items(value) if value is not None else []
                attached = [item for item in items if item.metadata.source_id in PROMPT_COMPLETION_SOURCES]
                # A mixed human prompt owns its replay. Pending receipts join only
                # the first offer and are retained only when the peer saw them.
                if not attached or len(attached) == len(items):
                    attached = []
                else:
                    value = [item for item in items if item.metadata.source_id not in PROMPT_COMPLETION_SOURCES]
                capabilities = capabilities or schema.PromptCapabilities()
                blocks, retained = self.build_prompt_blocks(value, prompt_capabilities=capabilities)
                completion_blocks, _ = self.build_prompt_blocks(attached, prompt_capabilities=capabilities)
                return blocks, retained, completion_blocks, attached

            runtime, bridge = resident.runtime, resident.host_tools
            prompt_capabilities = runtime.capabilities.prompt_capabilities
            with discovery.outside_peer_budget():
                blocks, retained_user_items, completion_blocks, attached_completions = await to_thread.run_sync(
                    project_prompt, prompt_capabilities, abandon_on_cancel=True
                )
                user_message = (
                    replace(input_request(retained_user_items), run_id=context.run_id)
                    if exchange.input.value is not None
                    else None
                )
                completion_input = bool(retained_user_items) and all(
                    item.metadata.source_id == TOOL_COMPLETION_SOURCE for item in retained_user_items
                )
                messages = (
                    [*history, user_message] if user_message is not None and not completion_input else list(history)
                )
                # The external agent runs its own model loop. This RunContext only
                # binds Host capabilities and never invokes a native model.
                run_context = RunContext(
                    deps=context,
                    model=None,  # ty: ignore[invalid-argument-type]
                    usage=RunUsage(),
                    run_id=context.run_id,
                    messages=messages,
                )
                capabilities = self.capabilities
                if self.shell_review is not None and not self.prewarm:
                    capabilities = (*capabilities, await self.shell_review(context.thread_id))
                # The peer discovers its catalog at session open, which can happen during
                # prewarm. Only a dispatched prompt binds the catalog for execution.
                toolsets = self.toolsets
                binding = AcpRunBinding() if self.prewarm else self.bind_environment(context)
                interactions = None
                if self.inputs is not None and not context.unattended:

                    def require_active() -> None:
                        revoked = binding.prompt_revocation
                        if runtime.client.binding is not binding or (revoked is not None and revoked.is_set()):
                            raise HarnessUiError("The ACP prompt is unavailable.", code="mcp_input_stale")

                    interactions = AcpInputs(
                        self.inputs,
                        context.thread_id,
                        self.resource.id,
                        require_active,
                        context.run_id,
                        server_name=self.resource.name,
                        timeout_seconds=self.interaction_timeout_seconds,
                        prompt_revocation=lambda: binding.prompt_revocation,
                    )
                    binding.permission = interactions.permission
                    binding.elicitation = interactions.elicitation
                    if self.ask_user_question_mode == "sync":
                        questions_toolset: FunctionToolset[AgentContext] = FunctionToolset()

                        @questions_toolset.tool
                        async def ask_user_question(
                            ctx: RunContext[AgentContext], questions: tuple[UserQuestion, ...]
                        ) -> dict[str, Any]:
                            """Ask the user one to four structured questions while this prompt is active."""
                            request = AskUserQuestionRequest(questions=questions)
                            anchor = ctx.tool_call_id if acp_host_tool_turn_id(ctx.tool_call_id) is None else None
                            try:
                                result = await interactions.request(request, anchor)
                            except HarnessUiError as exc:
                                if exc.code == "mcp_input_stale":
                                    raise RequestError.invalid_request({"code": "acp_run_inactive"}) from exc
                                raise ToolFailed(str(exc)) from exc
                            if result.action == "accept" and result.content is not None:
                                return result.content
                            return {"action": result.action}

                        toolsets = (*toolsets, questions_toolset)
                if self.ask_user_question_mode == "async" and not context.unattended:
                    capabilities = (*capabilities, AsyncUserInteractionCapability())
                if self.device_aliases:
                    capabilities = (
                        *capabilities,
                        DynamicEnvironmentCapability(
                            DynamicEnvironmentConfiguration(computer_enabled=False), mounts=self.device_aliases
                        ),
                        _DeviceApprovals(interactions, self.device_aliases),
                    )
                scope = await resources.enter_async_context(
                    bridge.prepare(run_context, capabilities=capabilities, toolsets=toolsets)
                )
                if self.shell_review is not None and not self.prewarm:
                    local_environment = binding.environment
                    if local_environment is None:
                        local_environment = context.environment
                        if self.device_aliases:
                            snapshot = local_environment.snapshot
                            local = frozenset(m.name for m in snapshot.mounts) - self.device_aliases
                            local_environment = local_environment.select_mounts(
                                local, default_mount=snapshot.default_mount if snapshot.default_mount in local else None
                            )
                    _bind_shell_review(binding, scope.context, interactions, local_environment)
                tool_names = await scope.tool_names()

            resident = await refresh_tools(tool_names, self.policy_digest)
            runtime = resident.runtime
            peer = runtime.capabilities
            opened_fresh_session = False
            resume_instructions: tuple[str, ...] = ()
            opening_session = runtime.session_id is None
            if opening_session:
                recovering = saved.session_id if saved is not None and saved.prompted else None
                opened_fresh_session = recovering is None
                with discovery.outside_peer_budget():
                    if peer.prompt_capabilities != prompt_capabilities:
                        # Only wire blocks depend on peer capabilities; the saved input is unchanged.
                        blocks, _, completion_blocks, _ = await to_thread.run_sync(
                            project_prompt, peer.prompt_capabilities, abandon_on_cancel=True
                        )
                    workspace_guidance = await to_thread.run_sync(
                        workspace_agents_instructions,
                        self.resource.preset,
                        self.setup.cwd,
                        self.setup.additional_directories,
                        runtime.initialization.agent_info,
                        abandon_on_cancel=True,
                    )
                    skills_index = _format_acp_skills_index(skill_catalog, self.resource.preset, self.primary_alias)
                    session_instructions = (
                        _host_framing(
                            tool_names, role=self.role, devices=bool(self.device_aliases), inbound=self.inbound
                        ),
                        *self.setup.instructions,
                        *workspace_guidance,
                        *(await scope.instructions()),
                        *((skills_index,) if skills_index is not None else ()),
                    )
                if restart_state is not None and restart_state.first_prompt_pending:
                    # Some peers receive setup guidance only with the first
                    # prompt. That prompt was never sent on the old connection.
                    resume_instructions = session_instructions
                discovery.branch = "new" if opened_fresh_session else "recovery"
                async with acp_session_deadline(enabled=self.channel is None, timeout=discovery.remaining()):
                    await runtime.open_session(
                        AcpSessionSetup(
                            cwd=self.setup.cwd,
                            instructions=session_instructions,
                            mcp_servers=self.setup.mcp_servers,
                            additional_directories=self.setup.additional_directories,
                        ),
                        saved_session_id=recovering,
                        discovery=scope,
                    )
                # Record the setup catalog, not the catalog of a later bound prompt.
                resident.advertised_tools = bridge.advertised_tool_names
                resident.policy_digest = self.policy_digest
            else:
                discovery.branch = "resident"

            # Catalog wait owns its deadline so a missing selector remains retryable.
            await discovery.require_catalog(
                runtime,
                self.resource.preset,
                channel=self.channel,
                saved_prompted=saved is not None and saved.prompted,
                probe_optional=opening_session,
            )
            require_catalog = partial(
                discovery.require_catalog,
                runtime,
                self.resource.preset,
                channel=self.channel,
                saved_prompted=saved is not None and saved.prompted,
                required=any(option.is_model for option in acp_options(runtime)),
            )
            if opening_session:
                strict = saved.explicit_options if saved is not None and not self.prewarm else frozenset()
                if opened_fresh_session and (saved is None or not saved.prompted):
                    await apply_acp_options(
                        runtime,
                        defaults=self.resource.default_options,
                        overrides=saved.options if saved is not None else {},
                        strict=strict,
                        discovery=discovery,
                        require_catalog=require_catalog,
                    )
                elif saved is not None:
                    if resuming:
                        strict |= frozenset(key for key, value in saved.options.items() if value != "")
                    if self.channel is None:
                        await apply_acp_options(
                            runtime,
                            defaults={},
                            overrides=saved.options,
                            strict=strict,
                            discovery=discovery,
                            require_catalog=require_catalog,
                        )
                    else:
                        async with acp_session_deadline(timeout=min(ACP_RPC_SECONDS, discovery.remaining())):
                            await runtime.restore_options(saved.options, strict=strict)
            elif not self.prewarm and saved is not None:
                # Replay choices that prewarm could not apply, plus explicit first-turn selections.
                keys = resident.unrestored_options | saved.explicit_options
                if unbound_model_key(saved, runtime) is not None:
                    keys = frozenset(saved.options)
                if keys:
                    await apply_acp_options(
                        runtime,
                        defaults={},
                        overrides={key: value for key, value in saved.options.items() if key in keys},
                        strict=saved.explicit_options,
                        discovery=discovery,
                        require_catalog=require_catalog,
                    )
                resident.unrestored_options = frozenset()
            await require_catalog()
            if not self.prewarm:
                require_acp_model(runtime, self.resource.preset, discovery, "options")

            async def run_with_catalog() -> HarnessRunResult[str | None]:
                nonlocal restart
                if not self.prewarm:
                    resident.settled = False
                session = peer.session_capabilities
                if (
                    restart is not None
                    and not resuming
                    and not (peer.load_session or (session and session.resume is not None))
                ):
                    restart.finished(context.thread_id)
                    restart = None
                session_id = runtime.session_id
                assert session_id is not None
                commands = acp_commands(runtime)
                resolved_options = acp_options(runtime)
                options = {option.id: option.value for option in resolved_options}
                option_labels = acp_option_labels(resolved_options)
                display_option_ids = acp_display_option_ids(resolved_options)
                if self.prewarm and saved is not None:
                    # Keep unconfirmed explicit choices for strict validation on the first turn.
                    resident.unrestored_options = frozenset(saved.options.keys() - options.keys()) | frozenset(
                        key
                        for key in saved.explicit_options & saved.options.keys()
                        if options.get(key) != saved.options[key]
                    )
                    if (
                        acp_model_needs_discovery(resolved_options, self.resource.preset)
                        and (model_key := unbound_model_key(saved, runtime)) is not None
                    ):
                        resident.unrestored_options |= {model_key}
                    options.update({key: saved.options[key] for key in resident.unrestored_options})
                    for key in resident.unrestored_options:
                        option_labels.pop(key, None)
                        if key in saved.option_labels:
                            option_labels[key] = saved.option_labels[key]
                    for role, saved_key in saved.display_option_ids.items():
                        if saved_key in resident.unrestored_options:
                            display_option_ids[role] = saved_key
                initial_context_window = (
                    runtime.client.context_window
                    if runtime.client.context_window_version > 0 or runtime.client.context_window is not None
                    else (saved.context_window if saved else None)
                )
                active = AcpSessionState(
                    digest=self.digest,
                    options_scope=acp_options_scope(self.resource, self.workspace),
                    thread_id=context.thread_id,
                    session_id=session_id,
                    prompted=saved is not None and saved.prompted,
                    commands=commands if commands is not None else (saved.commands if saved else ()),
                    explicit_options=frozenset(
                        key
                        for key in saved.explicit_options
                        if key in saved.options and options.get(key) == saved.options[key]
                    )
                    if saved is not None
                    else frozenset(),
                    synced_messages=saved.synced_messages if saved and saved.prompted else 0,
                    synced_message_key=saved.synced_message_key if saved and saved.prompted else None,
                    delivered_context=(
                        saved.delivered_context
                        if saved is not None and saved.prompted and not opened_fresh_session
                        else ()
                    ),
                    context_window=initial_context_window,
                    peer_reported_session_cost=peer_cost(runtime)
                    or (
                        saved.peer_reported_session_cost
                        if saved and saved.session_id == session_id and not opened_fresh_session
                        else None
                    ),
                    peer_usage_coverage=resident.usage_coverage
                    or (
                        saved.peer_usage_coverage
                        if saved and saved.session_id == session_id and not opened_fresh_session
                        else None
                    ),
                    options=options,
                    option_labels=option_labels,
                    display_option_ids=display_option_ids,
                )
                if self.persist is not None and active != saved:
                    await self.persist(active)
                if opening_session and commands and saved is not None and commands == saved.commands:
                    # A cold command read was empty until the peer opened. Restoring
                    # the same catalog makes it visible without changing durable state.
                    self._notify_commands()
                resident.usage_coverage = active.peer_usage_coverage

                if self.prewarm:
                    if self.persist is not None and not active.prompted:
                        resident.settled = True
                    return HarnessRunResult(
                        thread_id=context.thread_id,
                        run_id=context.run_id,
                        status="completed",
                        output=None,
                        state=previous,
                        usage=context.usage_attribution.summary(),
                        _messages=previous.message_history,
                        _new_message_index=len(previous.message_history),
                    )
                if resuming:
                    assert restart is not None
                    # Validate the external session and its options before the
                    # batch is consumed. No session/prompt can cross this gate.
                    await restart.checkpoint(context.thread_id, previous)
                if opened_fresh_session or not active.prompted:
                    await scope.reset_prompt_memory()
                binding.host_tools = scope

                pending_user_input = restart_state is not None and restart_state.pending_user_input
                turn = _AcpPromptTurn(
                    session=active,
                    persisted_session=active,
                    prompt=restart_state.pending_prompt or () if restart_state is not None else blocks,
                    prior_conversation=_prior_conversation(history[:-1] if pending_user_input else history, active),
                    pending_user_input=pending_user_input or (user_message is not None and not completion_input),
                    first_prompt_pending=not active.prompted
                    or (restart_state is not None and restart_state.first_prompt_pending),
                )
                display = _AcpPromptDisplay(context)

                async def apply_compaction() -> bool:
                    if not runtime.pending_context_reset:
                        return False
                    await scope.reset_prompt_memory()
                    turn.session = turn.session.model_copy(update={"delivered_context": ()})
                    runtime.acknowledge_context_reset()
                    return True

                root_tools = PeerToolDisplay()
                negotiated_profile = profile_enabled(runtime)
                quiet_buffer = _QuietMarkerBuffer()
                goal_candidate_valid = False

                def project_reply_chunks(chunks: Sequence[schema.AgentMessageChunk]) -> None:
                    nonlocal goal_candidate_valid
                    for chunk in chunks:
                        root_tools.update(transcript, chunk)
                        if isinstance(chunk.content, schema.TextContentBlock) and chunk.content.text:
                            goal_candidate_valid = True

                def observe_coverage(payload: object) -> bool:
                    coverage = usage_coverage(payload, turn.session.peer_usage_coverage)
                    if coverage == turn.session.peer_usage_coverage or coverage is None:
                        return False
                    turn.session = turn.session.model_copy(update={"peer_usage_coverage": coverage})
                    resident.usage_coverage = coverage
                    transcript.usage_metadata(coverage.model_dump(mode="json"))
                    return True

                async def observe_extension(method: str, params: dict[str, Any]) -> None:
                    if (
                        method != "a13n/usage_report"
                        or type(params.get("version")) is not int
                        or params["version"] != PROFILE_VERSION
                    ):
                        return
                    await display.wait_for_input()
                    await display.wait_for_deferred()
                    if observe_coverage(params):
                        await publish()

                async def observe(update: AcpUpdate) -> None:
                    nonlocal goal_candidate_valid
                    await display.wait_for_input()
                    if (
                        runtime.prompt_offered
                        and runtime.prompt_showed_progress
                        and not runtime.prompt_rejected_before_progress
                    ):
                        await display.flush_deferred(include_completions=True)
                    else:
                        await display.wait_for_deferred()
                    if isinstance(update, schema.AgentMessageChunk):
                        chunks = quiet_buffer.accept(update, steering_in_flight=bool(self._native_steers))
                        project_reply_chunks(chunks)
                        if chunks:
                            await publish()
                        return
                    if transcript.closes_text_segment(update):
                        project_reply_chunks(quiet_buffer.consume_on_non_text())
                        goal_candidate_valid = False
                    if isinstance(update, schema.SessionUpdateCompactionUpdate) and update.status == "completed":
                        turn.session = turn.session.model_copy(update={"context_window": None})
                        if turn.session.peer_usage_coverage is not None:
                            observe_coverage({"context": {"contextBreakdown": None}})
                    elif isinstance(update, schema.UsageUpdate):
                        turn.session = turn.session.model_copy(
                            update={
                                "context_window": (update.used, update.size)
                                if update.size > 0
                                else turn.session.context_window,
                                "peer_reported_session_cost": peer_cost(runtime)
                                or turn.session.peer_reported_session_cost,
                            }
                        )
                        if negotiated_profile:
                            observe_coverage((update.field_meta or {}).get(PROFILE))
                    root_tools.update(transcript, update)
                    if (
                        isinstance(update, schema.SessionInfoUpdate)
                        and runtime.client.session_title
                        and self.update_title
                    ):
                        try:
                            await self.update_title(runtime.client.session_title)
                        except Exception:
                            get_logger(__name__).warning("Could not publish ACP title", exc_info=True)
                    if isinstance(update, schema.AvailableCommandsUpdate):
                        # Publish commands with the live Session view. Durable Session
                        # state is selected at the existing prompt boundaries.
                        turn.session = turn.session.model_copy(update={"commands": acp_commands(runtime)})
                        self._notify_commands()
                    await publish()

                child_transcripts: dict[str, AcpRunStream] = {}
                child_tools: dict[str, PeerToolDisplay] = {}

                async def observe_child(session_id: str, update: AcpUpdate) -> None:
                    await display.wait_for_input()
                    await display.wait_for_deferred()
                    if (child_transcript := child_transcripts.get(session_id)) is None:
                        child_transcript = child_transcripts[session_id] = AcpRunStream(
                            context.thread_id,
                            context.run_id,
                            self.emit or pending.append,
                            child_session_id=session_id,
                        )
                        child_tools[session_id] = PeerToolDisplay()
                    child_tools[session_id].update(child_transcript, update)
                    await publish()

                resident.observe_extension = observe_extension
                binding.on_update = observe
                binding.on_child_update = observe_child
                if exchange.input.value is not None and not completion_input:
                    for event in input_events(exchange.input.value, source="user", input_id=context.run_id):
                        await context.events.emit(event)
                transcript.start()
                await publish()

                def retain_steer(steer: _AcpSteer) -> None:
                    if steer.retained:
                        messages.append(replace(input_request(steer.retained), run_id=context.run_id))

                async def publish_steer(steer: _AcpSteer) -> None:
                    for event in input_events(steer.value, source="steering", input_id=f"input_{uuid4().hex}"):
                        await context.events.emit(event)

                async def record_steer(steer: _AcpSteer) -> None:
                    nonlocal goal_candidate_valid
                    turn.native_accepted = True
                    self.silent_exit = False
                    project_reply_chunks(quiet_buffer.consume_on_non_text())
                    record_reply()
                    transcript.split_reply()
                    goal_candidate_valid = False
                    retain_steer(steer)
                    await display.wait_for_input()
                    ready = display.input_ready = Event()
                    try:
                        await publish()
                        await publish_steer(steer)
                    finally:
                        ready.set()

                async def publish_batch(steers: list[_AcpSteer], ready: Event) -> None:
                    try:
                        for steer in steers:
                            await publish_steer(steer)
                    finally:
                        ready.set()

                def record_reply() -> None:
                    if transcript.last_text:
                        messages.append(
                            ModelResponse(parts=[TextPart(content=transcript.last_text)], run_id=context.run_id)
                        )

                def pause_before_prompt(
                    prompt: Sequence[PromptBlock] | None, goal_plan: GoalContinuation | None = None
                ) -> bool:
                    if self._stop_requested or restart is None or not restart.requested:
                        return False
                    if self.pending_prompt_dispatch is not None and not self.pending_prompt_incorporated:
                        # A browser Send without peer confirmation belongs to the pending prompt, not a restart handoff.
                        return False
                    if not restart.can_pause(context.thread_id):
                        return False
                    if goal_plan is not None and goal_plan.audit_epoch is not None and self.goal is not None:
                        # The new Run starts its in-memory epoch at zero; keep superseded audits superseded.
                        goal_plan = replace(goal_plan, audit_epoch=goal_plan.audit_epoch - self.goal.audit_epoch)
                    turn.pause_before_dispatch(prompt, goal_plan)
                    return True

                marked_pending_dispatch = False

                def discard_unconfirmed_input() -> None:
                    if self.pending_prompt_dispatch is not None and not self.pending_prompt_incorporated:
                        if (
                            user_message is not None
                            and len(messages) > len(history)
                            and messages[len(history)] is user_message
                        ):
                            del messages[len(history)]

                async def project_context(
                    ids: tuple[str, ...],
                    attempt: _AcpPromptAttempt,
                    history: ModelContextHistory,
                ) -> tuple[tuple[ModelContextBlock, ...], tuple[str, ...], tuple[str, ...]]:
                    attempt.context_confirmations.clear()
                    raw_blocks = await scope.prompt_context_blocks(
                        history=history,
                        completion_ids=ids,
                        defer_confirmation=attempt.context_confirmations.append,
                        exclude_sources=("a13n.environment",) if self.device_aliases else _EXCLUDED_ACP_CONTEXT_SOURCES,
                    )
                    context_blocks = tuple(block for block in raw_blocks if block.source_id != _INBOX_REMINDER_SOURCE)
                    # Inbox reminders belong to each input, outside the tracked preamble.
                    epilogue = tuple(block.content for block in raw_blocks if block.source_id == _INBOX_REMINDER_SOURCE)
                    if not tool_names.intersection(_CODEACT_RUNNERS) and history.has_identity(
                        CODEACT_CATALOG_SOURCE, None
                    ):
                        catalog_tombstone = ModelContextBlock(
                            source_id=CODEACT_CATALOG_SOURCE,
                            context_group="runtime_state",
                            placement=ModelContextPlacement.REQUEST_EPILOGUE,
                            content="CodeAct is unavailable for this turn. Do not use the previous CodeAct catalog.",
                        )
                        if not history.matches_latest(catalog_tombstone):
                            context_blocks = (*context_blocks, catalog_tombstone)
                    withheld = sorted(bridge.advertised_tool_names - tool_names)
                    if withheld or history.has_identity(_HOST_TOOLS_SOURCE, None):
                        host_tools_block = ModelContextBlock(
                            source_id=_HOST_TOOLS_SOURCE,
                            placement=ModelContextPlacement.REQUEST_EPILOGUE,
                            content=(
                                f"Host tools unavailable under this turn's authority or mode: {', '.join(withheld)}. "
                                "Do not call these tools."
                                if withheld
                                else "All host tools advertised on the current connection are available again."
                            ),
                        )
                        if not history.matches_latest(host_tools_block):
                            context_blocks = (*context_blocks, host_tools_block)
                    if _TOOL_EXECUTION_CONTROLS.issubset(tool_names) or history.has_identity(
                        _TOOL_EXECUTION_GUIDANCE_SOURCE, None
                    ):
                        has_controls = _TOOL_EXECUTION_CONTROLS.issubset(tool_names)
                        guidance = (
                            "A harness-host tool_execution_receipt means the Host owns the background execution. "
                            "It is separate from peer-native background tasks. Use harness-host tool_execution_info "
                            "to inspect, tool_execution_wait to wait, tool_execution_result to fetch the retained "
                            "payload, and tool_execution_cancel to request cancellation. Completion messages usually "
                            "carry only the execution ID and status; fetch the payload with tool_execution_result. "
                            "Stopping the prompt does not cancel background work."
                            if has_controls
                            else "The harness-host tool execution controls are unavailable for this turn."
                        )
                        if has_controls and tool_names.intersection(_CODEACT_RUNNERS):
                            guidance += (
                                " Use CodeAct store/load for state shared across Runs. Python variables and browser "
                                "references do not carry across Runs."
                            )
                        guidance_block = ModelContextBlock(
                            source_id=_TOOL_EXECUTION_GUIDANCE_SOURCE,
                            placement=ModelContextPlacement.REQUEST_EPILOGUE,
                            content=guidance,
                        )
                        if not history.matches_latest(guidance_block):
                            context_blocks = (*context_blocks, guidance_block)
                    hidden = (*(block.content for block in context_blocks), *turn.prior_conversation)
                    if resuming and (not turn.prompt_settled or turn.first_prompt_pending):
                        hidden = (*resume_instructions, *hidden, _RESTART_PROMPT)
                    return context_blocks, hidden, epilogue

                async def dispatch(
                    group: TaskGroup,
                    steer_cancel: Event,
                    *,
                    attempt: _AcpPromptAttempt,
                    prompt: Sequence[PromptBlock],
                    continuing: bool,
                    goal_plan: GoalContinuation | None,
                ) -> schema.PromptResponse:
                    nonlocal goal_candidate_valid, marked_pending_dispatch
                    automatic_input = completion_input and not continuing

                    def snapshot_steers() -> tuple[_AcpSteer, ...]:
                        return tuple(self._pending_steers) if continuing else ()

                    def fenced() -> bool:
                        return self._stop_requested or pause_before_prompt(
                            None if self._pending_steers or automatic_input else prompt, goal_plan
                        )

                    def is_completion(steer: _AcpSteer) -> bool:
                        return any(item.metadata.source_id == TOOL_COMPLETION_SOURCE for item in steer.retained)

                    if fenced():
                        return schema.PromptResponse(stop_reason="cancelled")
                    blocks = prompt
                    completion_requests: list[tuple[int, list[ContentItem]]] = []
                    if continuing:
                        self.silent_exit = False
                        quiet_buffer.reset()
                        record_reply()
                        transcript.reset_reply()
                        goal_candidate_valid = False
                    if automatic_input:
                        completion_requests.append((len(messages), retained_user_items))
                    elif not continuing and attached_completions:
                        blocks = [*blocks, *completion_blocks]
                        completion_requests.append((len(messages), attached_completions))
                    base_completion_ids = completion_input_ids(
                        item for _, items in completion_requests for item in items
                    )
                    ids = base_completion_ids
                    marked_ids: set[str] = set()
                    try:
                        while True:
                            steers = snapshot_steers()
                            ids = tuple(
                                dict.fromkeys(
                                    (
                                        *base_completion_ids,
                                        *completion_input_ids(
                                            item for steer in steers if is_completion(steer) for item in steer.retained
                                        ),
                                    )
                                )
                            )
                            history = ModelContextHistory(turn.session.delivered_context)
                            attempt.context_blocks, hidden, epilogue = await project_context(ids, attempt, history)
                            if fenced():
                                return schema.PromptResponse(stop_reason="cancelled")
                            if snapshot_steers() != steers:
                                continue
                            newly_offered = tuple(key for key in ids if key not in marked_ids)
                            if newly_offered and self.mark_completion_uncertain is not None:
                                # Fence the remote offer before it can outlive this process or checkpoint.
                                with CancelScope(shield=True):
                                    await self.mark_completion_uncertain(newly_offered)
                                marked_ids.update(newly_offered)
                                if fenced():
                                    return schema.PromptResponse(stop_reason="cancelled")
                            if self.pending_prompt_dispatch is not None and not marked_pending_dispatch:
                                with CancelScope(shield=True):
                                    await self.pending_prompt_dispatch(True)
                                marked_pending_dispatch = True
                                if fenced():
                                    return schema.PromptResponse(stop_reason="cancelled")
                            if snapshot_steers() == steers:
                                break

                        wake = None
                        if self.scheduled and not continuing:
                            wake = "an automatic scheduled Run"
                        elif automatic_input and not _exposes_quiet_completion(
                            self.role, devices=bool(self.device_aliases)
                        ):
                            wake = "an automatic Host tool-completion wake"
                        if wake is not None:
                            # This hint applies to one prompt, outside tracked session context.
                            hidden = (
                                *hidden,
                                f"This prompt is {wake}. If it needs no user-facing reply and there is no pending input, "
                                f"you may end this prompt with only {FINISH_SILENTLY_MARKER} on its own line outside Goal mode.",
                            )

                        # No await between accepting the batch and opening the prompt. Until here an
                        # immediate steer joins the next batch rather than cancelling an unopened prompt.
                        leading_steers: list[_AcpSteer] = []
                        tail_display: list[_DeferredInputDisplay] = []
                        hold_display = automatic_input and exchange.input.value is not None
                        if hold_display and exchange.input.value is not None:
                            tail_display.append((exchange.input.value, "user", context.run_id, True))
                        if steers:
                            self._pending_steers.clear()
                            blocks = _bound_merged_audio([block for steer in steers for block in steer.blocks])
                            for steer in steers:
                                completion = is_completion(steer)
                                if completion:
                                    completion_requests.append((len(messages), steer.retained))
                                    hold_display = True
                                else:
                                    retain_steer(steer)
                                if hold_display:
                                    tail_display.append((steer.value, "steering", f"input_{uuid4().hex}", completion))
                                else:
                                    leading_steers.append(steer)
                        if tail_display:
                            display.deferred.extend(tail_display)
                        if leading_steers:
                            display.input_ready = Event()
                            group.start_soon(publish_batch, leading_steers, display.input_ready)
                        if not continuing:
                            self._accepting_steer = True
                            if self.on_ready is not None:
                                group.start_soon(self.on_ready)
                        attempt.model = acp_current_model_id(runtime)
                        attempt.started_at = datetime.now(UTC)
                        if self.goal is not None:
                            attempt.goal = self.goal.offered_goal()
                            attempt.goal_audit_epoch = self.goal.audit_epoch
                            goal_blocks = self.goal.request_blocks(
                                history, attempt.goal, fresh_session=turn.first_prompt_pending
                            )
                            attempt.context_blocks = (*attempt.context_blocks, *goal_blocks)
                            hidden = (*hidden, *(block.content for block in goal_blocks))
                            if (
                                goal_plan is not None
                                and not steers
                                and (attempt.goal is None or goal_plan.revision != attempt.goal.revision)
                            ):
                                blocks = [schema.TextContentBlock(text="Continue with the revised Goal.")]
                                goal_plan = None
                        report_dispatch(context.thread_id, "acp")
                        self._steer_cancel = steer_cancel
                        return await runtime.prompt(blocks, binding=binding, context=hidden, epilogue=epilogue)
                    finally:
                        offered = (
                            attempt.dispatched
                            and runtime.prompt_offered
                            and not runtime.prompt_rejected_before_progress
                        )
                        incorporated = offered and runtime.prompt_showed_progress
                        attempt.may_have_run = offered
                        if self.goal is not None and offered and not steers and goal_plan is not None:
                            self.goal.commit_continuation(goal_plan)
                        if self.pending_prompt_dispatch is not None and not continuing:
                            self.pending_prompt_incorporated |= offered and runtime.prompt_context_observed
                            if marked_pending_dispatch and not offered:
                                # The offer never left or the peer explicitly rejected it before any progress.
                                with CancelScope(shield=True):
                                    await self.pending_prompt_dispatch(False)
                                marked_pending_dispatch = False
                        # Insert at the original input positions, before any native steer received in flight.
                        for index, items in reversed(completion_requests):
                            retained = (
                                items
                                if incorporated
                                else [
                                    item for item in items if item.metadata.source_id not in PROMPT_COMPLETION_SOURCES
                                ]
                            )
                            if retained:
                                messages.insert(index, replace(input_request(retained), run_id=context.run_id))
                        if not offered and ids and self.restore_completion_unoffered is not None:
                            with CancelScope(shield=True):
                                await self.restore_completion_unoffered(ids)
                        await display.wait_for_input()
                        display.input_ready = None
                        with CancelScope(shield=True):
                            await display.flush_deferred(include_completions=incorporated)

                async def prompt_until_settled() -> schema.PromptResponse:
                    self.runtime = runtime
                    self._record_steer = record_steer
                    steering_next = False
                    goal_plan = restart_state.pending_goal_plan if restart_state is not None else None

                    while True:
                        recovery_prompt = (
                            None if steering_next or (completion_input and not turn.prompt_settled) else turn.prompt
                        )
                        if self._stop_requested or pause_before_prompt(recovery_prompt, goal_plan):
                            self._accepting_steer = False
                            return schema.PromptResponse(stop_reason="cancelled")
                        if steering_next and self.goal is not None:
                            await self.goal.before_reply(run_context)
                        if await apply_compaction() and self.goal is not None:
                            await self.goal.observe_restore(run_context, "acp_compaction")
                        if self._stop_requested or pause_before_prompt(recovery_prompt, goal_plan):
                            self._accepting_steer = False
                            return schema.PromptResponse(stop_reason="cancelled")
                        # A catalog update during a turn can also unbind the model.
                        require_acp_model(runtime, self.resource.preset, discovery, "dispatch")
                        first = not turn.session.prompted
                        explicit = turn.session.explicit_options
                        if first or explicit:
                            # Persist before dispatch so an interruption with unknown outcome still recovers.
                            turn.session = turn.session.model_copy(
                                update={"prompted": True, "explicit_options": frozenset()}
                            )
                            if self.persist is not None:
                                await self.persist(turn.session)
                                turn.persisted_session = turn.session
                        if turn.prompt_settled:
                            transcript.settle_prompt()
                            await publish()
                        attempt = _AcpPromptAttempt()

                        try:
                            settlement = await self._run_prompt(
                                runtime,
                                partial(
                                    dispatch,
                                    attempt=attempt,
                                    prompt=turn.prompt,
                                    continuing=turn.prompt_settled,
                                    goal_plan=goal_plan,
                                ),
                                restart=restart,
                                thread_id=context.thread_id,
                            )
                        except Exception:
                            if first and not attempt.may_have_run:
                                turn.session = turn.session.model_copy(
                                    update={"prompted": False, "explicit_options": explicit}
                                )
                                if self.persist is not None:
                                    await self.persist(turn.session)
                                    turn.persisted_session = turn.session
                            raise
                        finally:
                            turn.may_have_run |= attempt.may_have_run
                            compacted = await apply_compaction()
                        response = settlement.response
                        if not attempt.dispatched:
                            self._accepting_steer = False
                            return response
                        turn.restart_paused = settlement.suspended_for_restart and (
                            self.pending_prompt_dispatch is None or self.pending_prompt_incorporated
                        )
                        turn.prompt_settled = True
                        turn.pending_user_input = False
                        if runtime.prompt_context_observed:
                            for confirm in attempt.context_confirmations:
                                confirm()
                            if self.goal is not None:
                                self.goal.confirm_reply(attempt.goal, attempt.goal_audit_epoch)
                            turn.first_prompt_pending = False
                            turn.prior_conversation = ()
                            if not compacted:
                                turn.session = turn.session.model_copy(
                                    update={
                                        "delivered_context": _merge_delivered_context(
                                            turn.session.delivered_context, attempt.context_blocks
                                        )
                                    }
                                )
                            if self.goal is not None:
                                await self.goal.save_progress(run_context)
                        if response.usage is not None:
                            assert attempt.started_at is not None
                            await self._record_usage(
                                context,
                                runtime,
                                response,
                                request_started_at=attempt.started_at,
                                selected_model=attempt.model,
                            )
                            if self.goal is not None:
                                await self.goal.save_progress(run_context)
                        if compacted and self.goal is not None:
                            await self.goal.observe_restore(run_context, "acp_compaction")
                        goal_active = self.goal is not None and self.goal.goal is not None and self.goal.goal.active
                        allow_silent = (
                            not goal_active
                            and not self._stop_requested
                            and not turn.restart_paused
                            and not self._pending_steers
                            and not self._native_steers
                            and response.stop_reason != "cancelled"
                        )
                        consumed_quiet, flushed = quiet_buffer.finish_prompt()
                        project_reply_chunks(flushed)
                        if flushed:
                            await publish()
                        self.silent_exit = consumed_quiet and allow_silent
                        continuation: list[GoalContinuation] = []
                        if (
                            not self._stop_requested
                            and not turn.restart_paused
                            and not self._pending_steers
                            and response.stop_reason != "cancelled"
                            and self.goal is not None
                        ):
                            reply = transcript.last_text if goal_candidate_valid and not consumed_quiet else ""
                            await self.goal.after_reply(run_context, reply, continuation.append)
                        if self._stop_requested or turn.restart_paused:
                            self._accepting_steer = False
                            return schema.PromptResponse(stop_reason="cancelled")
                        steering_next = bool(self._pending_steers)
                        goal_plan = None
                        if steering_next:
                            continue
                        goal_plan = (
                            continuation[0] if continuation else self.goal.revision_retry() if self.goal else None
                        )
                        if goal_plan is None or response.stop_reason == "cancelled":
                            self._accepting_steer = False
                            return response
                        turn.prompt = [schema.TextContentBlock(text=goal_plan.prompt)]

                persisted_final = False
                try:
                    try:
                        response = (
                            await prompt_until_settled()
                            if self.goal is None
                            else await self.goal.wrap_run(run_context, handler=prompt_until_settled)
                        )
                    except BaseException as exc:
                        for chunk in quiet_buffer.consume_on_non_text():
                            root_tools.update(transcript, chunk)
                        transcript.finish(error="External ACP turn did not complete.")
                        await publish()
                        if isinstance(exc, Exception) and (turn.may_have_run or turn.native_accepted):
                            # Preserve dispatched input and settled replies even when the
                            # next prompt fails and the session lease is retired.
                            record_reply()
                            discard_unconfirmed_input()
                            try:
                                self.failed_state = await context.export_state(messages)
                            except Exception as export_error:
                                exc.add_note(f"Could not capture the ACP conversation: {type(export_error).__name__}")
                        raise
                    finally:
                        self._accepting_steer = False
                        self._record_steer = None
                        self._pending_steers.clear()
                        self.runtime = None
                    commands = acp_commands(runtime)
                    final_options = acp_options(runtime)
                    updates: dict[str, Any] = {"commands": commands} if commands is not None else {}
                    if not acp_model_needs_discovery(final_options, self.resource.preset):
                        updates.update(
                            options={option.id: option.value for option in final_options},
                            option_labels=acp_option_labels(final_options),
                            display_option_ids=acp_display_option_ids(final_options),
                        )
                    turn.session = turn.session.model_copy(update=updates)
                    transcript.finish()
                    await publish()
                    cancelled = response.stop_reason == "cancelled"
                    output = None if self.silent_exit else (transcript.last_text or None)
                    if self.silent_exit:
                        self.visible_reply = assistant_excerpt_text(transcript.final_text)
                    record_reply()
                    discard_unconfirmed_input()
                    if turn.prompt_settled and messages:
                        turn.session = turn.session.model_copy(
                            update={
                                "synced_messages": len(messages),
                                "synced_message_key": _message_key(messages[-1]),
                            }
                        )
                    if turn.restart_paused:
                        turn.session = turn.session.model_copy(update={"prompted": True})
                    if self.persist is not None:
                        await self.persist(turn.session)
                        turn.persisted_session = turn.session
                    persisted_final = True
                    checkpoint_session = (
                        _AcpRestartState(
                            **turn.session.model_dump(),
                            pending_prompt=turn.pending_prompt,
                            pending_goal_plan=turn.pending_goal_plan,
                            pending_user_input=turn.pending_user_input,
                            first_prompt_pending=turn.first_prompt_pending,
                        )
                        if turn.restart_paused
                        else turn.session
                    )
                    await context.state.write(_NAMESPACE, checkpoint_session, version="1")
                    if turn.restart_paused and self.goal is not None:
                        await self.goal.save_progress(run_context)
                    state = await context.export_state(messages)
                    if (
                        turn.restart_paused
                        and restart is not None
                        and not self._stop_requested
                        and restart.can_pause(context.thread_id)
                    ):
                        await restart.checkpoint(context.thread_id, state)
                finally:
                    if not persisted_final and self.persist is not None and turn.runtime_state_changed():
                        try:
                            with CancelScope(shield=True):
                                await self.persist(turn.session)
                                turn.persisted_session = turn.session
                        except Exception:
                            pass
                resident.settled = self.persist is not None and not cancelled and not turn.restart_paused
                return HarnessRunResult(
                    thread_id=context.thread_id,
                    run_id=context.run_id,
                    status="cancelled" if cancelled else "completed",
                    output=None if cancelled else output,
                    state=state,
                    usage=context.usage_attribution.summary(),
                    _messages=tuple(messages),
                    _new_message_index=len(history),
                )

            return (
                partial(scope.wrap_run, run_with_catalog)
                if self.device_aliases and not self.prewarm
                else run_with_catalog
            )

        async with AsyncExitStack() as resources:
            run = await discovery.open(resources, prepare_peer)
            return await run()
