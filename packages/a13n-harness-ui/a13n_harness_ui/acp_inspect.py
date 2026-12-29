"""Bounded read-only views shared by ACP inspection requests and slash commands."""

from __future__ import annotations

import json
from collections.abc import Sequence
from typing import Any, Literal

from acp import RequestError
from acp.schema import AvailableCommand, AvailableCommandInput, TextContentBlock, UnstructuredCommandInput
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from a13n_harness_ui.app import HarnessUiApp
from a13n_harness_ui.environment_bindings import EnvironmentSelectionPatch
from a13n_harness_ui.interactive.usage import UsageScope, subscription_text, thread_usage_text
from a13n_harness_ui.model_accounts.subscriptions import SubscriptionCatalog
from a13n_harness_ui.model_thinking import describe_thinking
from a13n_harness_ui.saved_output_models import SavedOutputTarget, SavedToolOutputTarget
from a13n_harness_ui.session_mcp import SessionMcpServer
from a13n_harness_ui.storage.usage import ThreadUsageView, UsageTotals
from a13n_harness_ui.surfaces import ChildExecutionView, ContextUsageView, TranscriptEntry, TranscriptPage

type Section = Literal[
    "status", "context", "usage", "work", "config", "inventory", "subagents", "executions", "subscription"
]


class _Read(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)


class _TranscriptRead(_Read):
    cursor: str | None = Field(None, max_length=4096)
    limit: int = Field(10, ge=1, le=20)
    continuation_id: str | None = Field(None, alias="continuationId", pattern=r"^(?:initial:)?[0-9a-f]{64}$")


class _SavedOutputRead(_Read):
    target: SavedOutputTarget | SavedToolOutputTarget
    offset: int = Field(0, ge=0)
    limit: int = Field(16 * 1024, ge=1, le=32 * 1024)


class _ChildOutputRead(_Read):
    execution_id: str = Field(alias="executionId", min_length=1, max_length=80)
    cursor: str | None = Field(None, max_length=4096)
    limit: int = Field(1, ge=1, le=4)


class _InspectRequest(_Read):
    session_id: str = Field(alias="sessionId", min_length=1, max_length=128)
    sections: list[Section] = Field(default_factory=list, max_length=8)
    transcript: _TranscriptRead | None = None
    saved_output: _SavedOutputRead | None = Field(None, alias="savedOutput")
    child_output: _ChildOutputRead | None = Field(None, alias="childOutput")


_COMMANDS: dict[str, tuple[Section, str, str | None]] = {
    "status": ("status", "Show the Thread and active Run status", None),
    "context": ("context", "Show current context window usage", None),
    "usage": ("usage", "Show observed Thread usage and cost", "[all|root|subagents|details|subscription]"),
    "tools": ("inventory", "Show available models, Skills and tool configuration", None),
    "work": ("work", "Show tasks, notes and child work", None),
    "subagents": ("subagents", "List or inspect child executions", "[execution-id]"),
    "executions": (
        "executions",
        "List, cancel, or answer pending tool executions",
        "[offset|cancel id|answer id JSON]",
    ),
    "config": ("config", "Show effective and captured configuration", None),
    "ps": ("executions", "Show retained process and tool executions", None),
    "clear": ("status", "Clear model context without deleting history", None),
    "goal": ("status", "Start, inspect or cancel a Goal", "[start objective|status|cancel]"),
    "btw": ("status", "Ask a read-only side question", "question"),
    "compact": ("context", "Compact the current native conversation context", "[instruction]"),
}


def available_commands() -> list[AvailableCommand]:
    return [
        AvailableCommand(
            name=name,
            description=description,
            input=AvailableCommandInput(UnstructuredCommandInput(hint=hint)) if hint is not None else None,
        )
        for name, (_, description, hint) in _COMMANDS.items()
    ]


def slash_command(prompt: Sequence[object]) -> tuple[str, list[str]] | None:
    if len(prompt) == 1 and isinstance(block := prompt[0], TextContentBlock):
        tokens = block.text.lstrip().split(maxsplit=1)
        if tokens and tokens[0].startswith("/") and (name := tokens[0][1:]) in _COMMANDS:
            return name, tokens[1].split() if len(tokens) == 2 else []
    return None


def context_data(view: ContextUsageView, *, breakdown: bool) -> dict[str, Any]:
    return {
        "recordId": view.record_id,
        "latestRequestTokens": view.latest_request_tokens,
        "contextWindow": view.context_window,
        "inputTokens": view.input_tokens,
        "outputTokens": view.output_tokens,
        "inputAudioTokens": view.input_audio_tokens,
        "modelId": view.model_id,
        "thinkingSummary": view.thinking_summary,
        **(
            {"contextBreakdown": view.context_breakdown.model_dump(mode="json") if view.context_breakdown else None}
            if breakdown
            else {}
        ),
    }


def totals_data(totals: UsageTotals) -> dict[str, Any]:
    tokens = dict(totals.tokens)
    denominator = tokens.get("input_tokens", 0) + tokens.get("output_tokens", 0)
    priced = totals.model_requests > totals.unknown_model_costs
    read = tokens.get("cache_read_tokens", 0)
    return {
        "modelRequests": totals.model_requests,
        "providerReceipts": totals.provider_receipts,
        "tokens": tokens,
        "cacheReadTokens": read,
        "cacheWriteTokens": tokens.get("cache_write_tokens", 0),
        "cacheHitRate": read / denominator if denominator and not totals.unknown_cache_reads else None,
        "unknownCacheReads": totals.unknown_cache_reads,
        "unknownCacheWrites": totals.unknown_cache_writes,
        "modelCostUsd": str(totals.model_cost_usd) if priced else None,
        "costPartial": priced and totals.unknown_model_costs > 0,
        "unknownModelCosts": totals.unknown_model_costs,
        "providerCosts": {currency: str(cost) for currency, cost in totals.provider_costs},
        "unknownProviderCosts": totals.unknown_provider_costs,
        "omittedCurrencyReceipts": totals.omitted_currency_receipts,
    }


def usage_data(view: ThreadUsageView, *, details: bool = False) -> dict[str, Any]:
    return {
        "firstObservedAt": view.first_observed_at.isoformat() if view.first_observed_at else None,
        "observedThrough": view.observed_through.isoformat() if view.observed_through else None,
        "root": totals_data(view.root),
        "descendants": totals_data(view.descendants),
        "combined": totals_data(view.combined),
        **(
            {
                "models": [
                    {
                        "name": model.name,
                        "root": totals_data(model.root),
                        "descendants": totals_data(model.descendants),
                        "combined": totals_data(model.combined),
                    }
                    for model in view.model_scopes
                ],
                "groups": [
                    {
                        "model": group.model,
                        "agentInstanceId": group.agent_instance_id,
                        "descendant": group.descendant,
                        "source": group.source,
                        "usage": totals_data(group.totals),
                    }
                    for group in view.groups
                ],
                "recentRuns": [
                    {
                        "runId": run.run_id,
                        "agentInstanceId": run.agent_instance_id,
                        "descendant": run.descendant,
                        "usage": totals_data(run.totals),
                    }
                    for run in view.recent_runs
                ],
                "otherModels": totals_data(view.other_models),
                "otherRuns": totals_data(view.other_runs),
                "otherGroups": totals_data(view.other_groups) if view.other_groups is not None else None,
            }
            if details
            else {}
        ),
    }


def _transcript_data(page: TranscriptPage) -> dict[str, Any]:
    return {
        "continuationId": page.continuation_id,
        "completionVersion": page.completion_version,
        "entries": [_entry_data(entry) for entry in page.entries],
        "total": page.total,
        "nextCursor": page.next_cursor,
        "newerCursor": page.newer_cursor,
    }


def _entry_data(entry: TranscriptEntry) -> dict[str, Any]:
    parts = []
    for part in entry.parts:
        if part.kind in {"system", "thinking"} or (part.metadata.model_extra or {}).get("a13n.acp.scope") is not None:
            continue
        if len(parts) == 24:
            break
        text = part.text[:2048] if part.kind in {"assistant", "user"} and part.text is not None else None
        parts.append(
            {
                "kind": part.kind,
                "displayId": part.display_id,
                "toolName": part.tool_name,
                "toolId": part.tool_call_id,
                "outcome": part.outcome,
                "durationMs": part.duration_ms,
                "text": text,
                "truncated": part.text_truncated or (text is not None and text != part.text),
            }
        )
    return {
        "position": entry.position,
        "messageKind": entry.message_kind,
        "timestamp": entry.timestamp.isoformat() if entry.timestamp else None,
        "parts": parts,
        "partsOmitted": len(entry.parts) - len(parts),
    }


def _child_data(child: ChildExecutionView) -> dict[str, Any]:
    data = child.model_dump(mode="json", exclude={"failure", "activity", "mcp_apps", "available_actions"})
    if child.failure is not None:
        data["failure"] = {"code": child.failure.code}
    if (activity := child.activity) is not None:
        data["activity"] = activity.model_dump(
            mode="json",
            exclude={
                "active_tool_calls": {"__all__": {"arguments", "result"}},
                "recent_tool_calls": {"__all__": {"arguments", "result"}},
            },
        )
    return data


class AcpInspection:
    def __init__(
        self,
        app: HarnessUiApp,
        session_id: str,
        *,
        environment: EnvironmentSelectionPatch,
        servers: tuple[SessionMcpServer, ...],
        omitted_servers: list[dict[str, Any]],
        tool_exclusions: dict[str, str] | None,
    ) -> None:
        self.app = app
        self.session_id = session_id
        self.environment = environment
        self.servers = servers
        self.omitted_servers = omitted_servers
        self.tool_exclusions = tool_exclusions

    async def inventory(self) -> dict[str, Any]:
        app, session_id = self.app, self.session_id
        source = await app.current_configuration()
        inspection = await app.inspect_thread_configuration(session_id)
        config = inspection.next_run.configuration
        models = []
        if source is not None:
            for model_id, model in source.models.items():
                thinking = describe_thinking(model.route, model.settings)
                models.append(
                    {
                        "id": model_id,
                        "name": model.name,
                        "defaultEffort": thinking.default_summary,
                        "efforts": [
                            {"id": option.command, "name": option.label}
                            for option in thinking.options
                            if option.disabled_reason is None
                        ],
                    }
                )
        skills = await app.skill_catalog(thread_id=session_id, environment=self.environment)
        captured = inspection.captured
        return {
            "defaultModel": inspection.next_model_id,
            "models": models,
            "skills": [{"name": skill.name, "description": skill.description} for skill in skills.items]
            if skills
            else [],
            "mcpServers": [{"name": name, "source": "configuration"} for name in config.mcp_server_ids]
            + [{"name": entry.name, "source": "session"} for entry in self.servers],
            "omittedMcpServers": self.omitted_servers,
            "capturedTools": list(captured.tools) if captured is not None and captured.tools is not None else None,
            **(
                {"omittedTools": [{"name": name, "reason": reason} for name, reason in sorted(hidden.items())]}
                if (hidden := self.tool_exclusions) is not None
                else {}
            ),
        }

    async def inspect(self, params: dict[str, Any]) -> dict[str, Any]:
        try:
            request = _InspectRequest.model_validate(params)
        except ValidationError as exc:
            raise RequestError.invalid_params({"message": "Invalid inspection section, target or pagination."}) from exc
        if not (request.sections or request.transcript or request.saved_output or request.child_output):
            raise RequestError.invalid_params({"message": "Choose at least one inspection section or target."})
        app, session_id = self.app, self.session_id
        response: dict[str, Any] = {
            section: await self._section(section) for section in dict.fromkeys(request.sections)
        }
        if (transcript := request.transcript) is not None:
            response["transcript"] = _transcript_data(
                await app.get_thread_transcript(
                    thread_id=session_id,
                    expected_continuation_id=transcript.continuation_id,
                    cursor=transcript.cursor,
                    limit=transcript.limit,
                )
            )
        if (output := request.saved_output) is not None:
            if isinstance(output.target, SavedToolOutputTarget):
                saved = await app.read_saved_tool_output(
                    session_id, output.target, offset=output.offset, limit=output.limit
                )
            else:
                saved = await app.read_saved_output(session_id, output.target, offset=output.offset, limit=output.limit)
            response["savedOutput"] = saved.model_dump(mode="json")
        if (child := request.child_output) is not None:
            response["childOutput"] = (
                await app.saved_child_outputs(
                    session_id,
                    child.execution_id,
                    cursor=child.cursor,
                    limit=child.limit,
                )
            ).model_dump(mode="json")
        return response

    async def command(self, name: str, args: list[str]) -> tuple[dict[str, Any], str]:
        section, description, hint = _COMMANDS[name]
        if len(args) > (1 if hint is not None else 0):
            raise RequestError.invalid_params({"message": f"Usage: /{name}" + (f" {hint}" if hint else "")})
        arg = args[0] if args else None
        if name == "usage":
            if arg == "subscription":
                catalog = await self.app.subscriptions()
                return self._subscriptions(catalog), subscription_text(catalog)
            scope: UsageScope = "all"
            if arg in {"root", "subagents"}:
                scope = "root" if arg == "root" else "subagents"
            elif arg not in {None, "all", "details"}:
                raise RequestError.invalid_params({"message": f"Usage: /{name} {hint}"})
            view = await self.app.thread_usage(thread_id=self.session_id)
            return usage_data(view, details=arg == "details"), thread_usage_text(
                view, scope=scope, details=arg == "details"
            )
        offset = 0
        if name == "executions" and arg is not None:
            if not arg.isascii() or not arg.isdecimal() or len(arg) > 6:
                raise RequestError.invalid_params({"message": f"Usage: /{name} {hint}"})
            offset = int(arg)
        if name == "subagents" and arg is not None and len(arg) > 80:
            raise RequestError.invalid_params({"message": f"Usage: /{name} {hint}"})
        data = await self._section(section, execution_id=arg if name == "subagents" else None, offset=offset)
        return data, _command_text(name, description, data)

    @staticmethod
    def _subscriptions(catalog: SubscriptionCatalog) -> dict[str, Any]:
        return {
            "accounts": [
                {
                    "name": view.account.name,
                    "provider": view.account.provider,
                    "enabled": view.account.enabled,
                    "availability": view.authentication.availability,
                    "quota": view.usage.usage.model_dump(mode="json") if view.usage.usage is not None else None,
                }
                for view in catalog.accounts
            ]
        }

    async def _section(self, section: Section, *, execution_id: str | None = None, offset: int = 0) -> dict[str, Any]:
        app, session_id = self.app, self.session_id
        match section:
            case "subscription":
                return self._subscriptions(await app.subscriptions())
            case "status":
                detail = await app.get_thread(session_id)
                active = await app.active_root_operation(session_id)
                return {
                    "threadId": session_id,
                    "title": detail.thread.title,
                    "updatedAt": detail.thread.updated_at.isoformat(),
                    "continuationId": detail.continuation_id,
                    "activeRun": {
                        "receiptId": active.receipt.receipt_id,
                        "runId": active.run_id,
                        "status": active.status.value,
                    }
                    if active
                    else None,
                    "model": detail.model_display.model_dump(mode="json") if detail.model_display else None,
                }
            case "context":
                return context_data(await app.context_usage(session_id), breakdown=True)
            case "usage":
                return usage_data(await app.thread_usage(thread_id=session_id), details=True)
            case "work":
                return (await app.thread_work(thread_id=session_id, include=("tasks", "notes"))).model_dump(mode="json")
            case "config":
                config = (await app.inspect_thread_configuration(session_id)).model_dump(mode="json")
                config["session_environment"] = self.environment.model_dump(mode="json", exclude_unset=True)
                return config
            case "inventory":
                return await self.inventory()
            case "subagents":
                children = await app.query_child_executions(parent_thread_id=session_id, execution_id=execution_id)
                return {
                    "executions": [_child_data(child) for child in children.executions],
                    "total": children.total,
                    "nextCursor": children.next_cursor,
                }
            case "executions":
                executions = await app.tool_executions(session_id, offset=offset, limit=20)
                return {
                    "executions": [execution.model_dump(mode="json") for execution in executions],
                    "offset": offset,
                    "nextOffset": offset + 20 if len(executions) == 20 else None,
                }


def _command_text(name: str, description: str, data: dict[str, Any]) -> str:
    # Use the shared views even for commands without a dedicated text formatter.
    # Indented Markdown blocks cannot be closed by text supplied by a tool or Skill.
    if name == "context" and data["latestRequestTokens"] is not None:
        used, size = data["latestRequestTokens"], data["contextWindow"]
        headline = f"{used:,} tokens observed" + (f" / {size:,} context window" if size is not None else "")
    elif name in {"executions", "subagents"}:
        headline = f"{len(data['executions'])} executions on this page"
    else:
        headline = description
    display = json.dumps(data, indent=2, ensure_ascii=False)
    return f"### /{name}\n\n{headline}\n\n" + "\n".join(f"    {line}" for line in display.splitlines())
