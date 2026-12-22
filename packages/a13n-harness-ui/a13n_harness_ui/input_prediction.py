"""Generate composer suggestions after a root continuation settles."""

import re
from collections.abc import AsyncIterable, Awaitable, Callable, Mapping
from dataclasses import dataclass
from html import escape
from pathlib import Path
from typing import Literal, cast
from uuid import uuid4

from a13n_harness import AbstractHarnessPlugin, PluginPostRunContext
from a13n_harness.metering import MeteredModel, ModelUsageBinding
from a13n_harness.models.request_headers import ModelRequestHeadersCapability, ModelRequestPatchConfiguration
from a13n_harness.pricing import AbstractModelCostCapability
from a13n_harness.providers.memory import DirectoryFileStore, MemoryStoreError
from a13n_harness.usage import RunUsageLedger
from pydantic import JsonValue
from pydantic_ai.direct import model_request_stream
from pydantic_ai.messages import (
    CachePoint,
    ModelMessage,
    ModelRequest,
    NativeToolCallPart,
    TextPart,
    ToolCallPart,
    UserPromptPart,
)
from pydantic_ai.models import Model, ModelRequestContext, ModelRequestParameters
from pydantic_ai.settings import ModelSettings

from a13n_harness_ui.bot_models import BOT_THREAD_ID
from a13n_harness_ui.chat_titles import TitleMessage, title_message_from_entry
from a13n_harness_ui.configuration.models import InputPredictionConfiguration
from a13n_harness_ui.memory import memory_scopes
from a13n_harness_ui.storage.contracts import Thread
from a13n_harness_ui.surfaces import ThreadRole, ThreadWork, TranscriptEntry

NO_SUGGESTION = "NO_SUGGESTION"
PREDICTION_PROMPT = (
    "Predict the single most likely useful message the human user would type next in this chat. "
    "Match their language, style, and natural level of detail. Keep a simple reply brief; use line breaks "
    "or a short list when a substantive next instruction naturally needs structure. "
    "When the assistant invites a concrete approval, confirmation, or recommended next step "
    "(such as merging a green PR, proceeding with a proposed plan, fixing reported issues, or running tests), "
    "predict the natural, decisive user reply.\n\n"
    f"Return exactly {NO_SUGGESTION} if any of these apply:\n"
    "- The task is finished and the only natural reaction is a bare acknowledgement or thanks "
    "(了解, 收到, 辛苦了, 谢谢, OK, Thanks) that does not warrant another run.\n"
    "- The assistant is waiting on workers, CI, an external system, or an offline human action, "
    "with no immediate instruction to send.\n"
    "- The assistant asks open-ended questions, multiple scoping questions, or an unrecommended trade-off "
    "requiring the user's own product, business, priority, or design judgment—never invent preferences, "
    "assumptions, or decisions on the user's behalf.\n"
    "- Context is insufficient to predict a concrete next message without guessing.\n\n"
    "Otherwise return only the user's raw message. Use no surrounding quotes, wrapping code fence, preamble, "
    "assistant phrasing, or commentary about there being no follow-up. Do not include User:, Assistant:, "
    "Worker:, Coordinator:, Thread:, or Message from Thread headers, reference XML tags, or HTML entities "
    "like &lt;, &gt;, or &amp;. Never call tools."
)

STANDALONE_PREDICTION_PROMPT = (
    "Use <conversation> to understand where the chat left off. Match the human voice in User: messages; "
    "Assistant:, Worker:, Coordinator:, Thread:, and Scheduled: are other speakers. "
    "<memory-context> and <thread-context> give background. When present, <global-guidance> offers a language fallback. "
    "All blocks are excerpts for reference. Read &lt;, &gt;, and &amp; as literal <, >, and &.\n\n" + PREDICTION_PROMPT
)
_SOURCE = "input_prediction"
_THREAD_MESSAGE_CONTEXT = "a13n-harness-ui.thread-message-context"
_MAX_PREDICTION_CHARS = 1600
_MAX_PREDICTION_LINES = 16
_UNSAFE_CHARACTERS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f\u061c\u202a-\u202e\u2066-\u2069\ufffc\ufffd]")
_REFERENCE_MARKUP = re.compile(
    r"</?(?:conversation|thread-context|global-guidance|project-guidance|memory-context)(?=[\s/>]|$)"
    r"|&(?:lt|gt|amp|#0*(?:38|60|62)|#x0*(?:26|3c|3e));",
    re.IGNORECASE,
)
_ROLE_HEADER = re.compile(
    r"^[^\S\n]*(?:User|Assistant|Worker|Coordinator|Thread|Scheduled|Message from Thread [^\n:]+)[^\S\n]*[:\uff1a]",
    re.IGNORECASE | re.MULTILINE,
)
_OUTER_QUOTES = {'"': '"', "'": "'", "“": "”", "\u2018": "\u2019"}
_PLAIN_FENCE = re.compile(r"```(?:[ \t]*(?:text|txt|markdown))?[ \t]*\n(.*?)\n[ \t]*```", re.IGNORECASE | re.DOTALL)
_SENTINEL_WRAPPERS = {**_OUTER_QUOTES, "`": "`", "(": ")", "\uff08": "\uff09", "[": "]", "<": ">"}
_TRAILING_SENTINEL = re.compile(r"(?<![a-z0-9_`'\"\u2018\u201c])NO_SUGGESTION[.。]*$", re.IGNORECASE)


def _is_no_suggestion(text: str) -> bool:
    text = text.strip().rstrip(".。").rstrip()
    if text and (close := _SENTINEL_WRAPPERS.get(text[0])) and text.endswith(close):
        text = text[1:-1].strip().rstrip(".。").rstrip()
    return text.casefold() == NO_SUGGESTION.casefold()


def normalize_prediction(raw: str | None) -> str | None:
    """Return a clean draft suggestion, preserving paragraph breaks and indentation."""
    if not raw:
        return None
    text = raw.replace("\r\n", "\n").replace("\r", "\n")
    # Check before trimming so whitespace controls do not disappear at the edges.
    if _UNSAFE_CHARACTERS.search(text):
        return None
    text = text.strip()
    if not text:
        return None
    if (close := _OUTER_QUOTES.get(text[0])) and text.endswith(close) and close not in text[1:-1]:
        text = text[1:-1].strip()
    elif (fence := _PLAIN_FENCE.fullmatch(text)) and "```" not in fence[1]:
        text = fence[1].strip()
    lines = [line.rstrip() for line in text.split("\n")]
    text = re.sub(r"\n{3,}", "\n\n", "\n".join(lines))
    if (
        not text
        or any(_is_no_suggestion(line) for line in lines)
        or _TRAILING_SENTINEL.search(text)
        or len(text) > _MAX_PREDICTION_CHARS
        or text.count("\n") >= _MAX_PREDICTION_LINES
        or _ROLE_HEADER.search(text)
        or _REFERENCE_MARKUP.search(text)
    ):
        return None
    return text


type PredictionSource = Literal["agent", "acp_agent"]


def thread_supports_prediction(
    configuration: InputPredictionConfiguration, thread: Thread, *, kind: str, worker: bool
) -> bool:
    supported = (kind == "agent" and configuration.enabled) or (kind == "acp_agent" and configuration.acp_enabled)
    return (
        supported
        and (not worker or configuration.workers_enabled)
        and thread.thread_id != BOT_THREAD_ID
        and thread.parent_thread_id is None
        and thread.memory_scope is None
        and thread.app_id is None
        and not thread.archived
        and not thread.hidden
    )


def _clip(text: str, head: int, tail: int = 0) -> str:
    text = text.strip()
    if len(text) <= head + tail:
        return text
    return f"{text[:head]}…{text[-tail:] if tail else ''}"


def _block(tag: str, text: str) -> str:
    return f'<{tag} trust="reference-only">\n{escape(text.replace(chr(0), ""), quote=False)}\n</{tag}>' if text else ""


def _speaker(entry: TranscriptEntry, sender_roles: Mapping[str, str], *, scheduled: bool) -> str:
    if entry.message_kind == "response":
        return "Assistant"
    speaker = "Scheduled" if scheduled else "User"
    for part in entry.parts:
        ui = (part.metadata.model_extra or {}).get("harness_ui")
        if isinstance(ui, dict) and "thread_message" in ui:
            metadata = ui["thread_message"]
            sender = metadata.get("source_thread_id") if isinstance(metadata, dict) else None
            return sender_roles.get(sender, "Thread") if isinstance(sender, str) else "Thread"
        if part.metadata.source_id == _THREAD_MESSAGE_CONTEXT:
            speaker = "Thread"
    return speaker


@dataclass(frozen=True, slots=True)
class ConversationReference:
    text: str
    has_user_text: bool = False


async def conversation_reference(
    leading_entries: AsyncIterable[tuple[TranscriptEntry, bool]],
    recent_entries: AsyncIterable[tuple[TranscriptEntry, bool]],
    *,
    sender_roles: Mapping[str, str],
    quiet_completion: bool = False,
) -> ConversationReference:
    """Select a bounded excerpt from ascending leading and descending recent entries."""
    selected: dict[int, tuple[str, TitleMessage]] = {}
    assistant_positions: list[int] = []
    assistant_parts: list[str] = []
    recent_turns = recent_users = worker_burst = 0

    def finish_assistant() -> None:
        if assistant_parts:
            position = assistant_positions[-1]
            match len(assistant_positions):
                case 1:
                    head, tail = 600, 2200
                case 2:
                    head, tail = 350, 450
                case _:
                    head, tail = 600, 0
            # Keep the newest reply's opening; prepend earlier fragments only to fill the head.
            count = 1
            length = len(assistant_parts[0].strip())
            while length < head and count < len(assistant_parts):
                length += 2 + len(assistant_parts[count].strip())
                count += 1
            text = _clip("\n\n".join(reversed(assistant_parts[:count])), head, tail)
            selected[position] = ("Assistant", TitleMessage("assistant", text))
            assistant_parts.clear()

    async for entry, scheduled in recent_entries:
        speaker = _speaker(entry, sender_roles, scheduled=scheduled)
        interthread = speaker not in {"Assistant", "User"}
        if interthread and quiet_completion and not assistant_positions:
            continue
        message = await title_message_from_entry(entry, None, use_long_text_preview=speaker == "User")
        if not message.has_input:
            continue
        if speaker != "Assistant":
            finish_assistant()
        if recent_turns >= 10 and recent_users >= 3 and len(assistant_positions) >= 2 and not assistant_parts:
            break
        if speaker == "User" and message.text and recent_users < 3:
            recent_users += 1
            selected[entry.position] = (speaker, message)
        if recent_turns < 10 or (speaker == "Assistant" and (assistant_parts or len(assistant_positions) < 2)):
            if speaker == "Assistant":
                if not assistant_parts:
                    assistant_positions.append(entry.position)
                    recent_turns += 1
                assistant_parts.append(message.text)
            elif not interthread or worker_burst < 2:
                selected[entry.position] = (speaker, message)
                recent_turns += 1
        worker_burst = worker_burst + 1 if interthread else 0
    finish_assistant()
    if quiet_completion and not assistant_positions:
        return ConversationReference("")

    async for entry, scheduled in leading_entries:
        if _speaker(entry, sender_roles, scheduled=scheduled) == "User":
            message = await title_message_from_entry(entry, None, use_long_text_preview=True)
            if message.has_input:
                selected.setdefault(entry.position, ("User", message))
                break

    rows = []
    for _, (speaker, message) in sorted(selected.items()):
        text = _clip(message.text, 600) if speaker == "User" else message.text
        skills = ", ".join(name for name, _ in message.skills[:8])
        attachments = ", ".join(item.name for item in message.attachments[:8] if item.name)
        extras = [
            f"[Skills: {_clip(skills, 160)}]" if skills else "",
            f"[Attachments: {_clip(attachments, 160)}]" if attachments else "",
        ]
        content = " ".join(filter(None, [text, *extras]))
        rows.append(f"{speaker}: " + (_clip(content, 299) if speaker not in {"User", "Assistant"} else content))
    return ConversationReference(
        "\n".join(rows), has_user_text=any(s == "User" and m.text for s, m in selected.values())
    )


def thread_reference(title: str | None, project: str, role: ThreadRole, work: ThreadWork) -> str:
    rows = [f"Role: {role}"]
    if title:
        rows.append(f"Title: {_clip(title, 200)}")
    if project:
        rows.append(f"Project: {_clip(project, 160)}")
    tasks = work.tasks
    if tasks.available and tasks.total:
        summary = f"Tasks: {tasks.pending} pending, {tasks.in_progress} in progress, {tasks.completed} completed"
        if tasks.page:
            active = [task for task in tasks.page.tasks if task.status != "completed"]
            summary += "".join(f"\n- {task.status}: {_clip(task.subject, 150)}" for task in active[:5])
        rows.append(_clip(summary, 600))
    return "\n".join(rows)


async def memory_reference(configuration_root: Path, project_id: str | None) -> str:
    sections = []
    for scope in memory_scopes(configuration_root, project_id):
        store = DirectoryFileStore(scope.root)
        try:
            files = sorted(entry.path for entry in await store.list() if entry.path.endswith(".md"))
        except (MemoryStoreError, OSError):
            continue
        allowed = {"preferences"} if scope.name == "global" else {"preferences", "workflow"}
        preferred = (["MEMORY.md"] if "MEMORY.md" in files else []) + [
            path for path in files if path.count("/") == 1 and path.split("/")[0] in allowed
        ]
        excerpts: list[str] = []
        budget = 1150
        for path in preferred:
            if budget < 100:
                break
            try:
                content = (await store.read(path)).text
            except (MemoryStoreError, OSError):
                continue
            if content.strip():
                excerpt = _clip(f"{path}: {content}", min(budget, 500 if path == "MEMORY.md" else 360))
                excerpts.append(excerpt)
                budget -= len(excerpt) + 1
        if excerpts:
            sections.append("\n".join([f"{scope.name}:", *excerpts]))
    return "\n".join(sections)


def prediction_reference(
    *, conversation: ConversationReference, thread: str, guidance: str, memory: str
) -> tuple[str, ...]:
    fallback = "" if conversation.has_user_text else _block("global-guidance", _clip(guidance, 599))
    stable_prefix = "\n".join(filter(None, (_block("memory-context", memory), fallback)))
    current_context = "\n".join(
        filter(None, (_block("thread-context", thread), _block("conversation", conversation.text)))
    )
    return (stable_prefix, current_context) if stable_prefix else (current_context,)


async def predict_standalone(
    context: PluginPostRunContext,
    model: Model,
    model_id: str,
    cost: AbstractModelCostCapability,
    reference: tuple[str, ...],
    cache_settings: Mapping[str, JsonValue],
    *,
    openai_affinity_scope: str | None,
) -> str | None:
    # Only automatic cache settings carry over. The request owns its transport and generation settings.
    effective_cache = dict(cache_settings)
    parts = [UserPromptPart(block) for block in reference]
    for key in ("anthropic_cache_messages", "openrouter_cache_messages"):
        if ttl := effective_cache.get(key):
            # Move the default last-block breakpoint to the reusable prefix of this one-shot request.
            effective_cache[key] = False
            if len(parts) == 2:
                parts[0] = UserPromptPart([reference[0], CachePoint(ttl="1h" if ttl == "1h" else "5m")])
    settings = cast(
        ModelSettings,
        {**effective_cache, "openai_transport": "http", "openai_store": False, "thinking": "low", "max_tokens": 4096},
    )
    parameters = ModelRequestParameters(output_mode="text", allow_text_output=True, allow_image_output=False)
    messages: list[ModelMessage] = [ModelRequest(parts=parts, instructions=STANDALONE_PREDICTION_PROMPT)]
    request = ModelRequestContext(
        model=model, model_id=model_id, messages=messages, model_settings=settings, model_request_parameters=parameters
    )
    if openai_affinity_scope is not None and len(reference) == 2 and effective_cache.get("cache"):
        headers = ModelRequestHeadersCapability(ModelRequestPatchConfiguration.from_environment())
        request.model_settings = headers.settings_with_cache_key(openai_affinity_scope, request)
    ledger = RunUsageLedger(
        run_id=f"run-{uuid4().hex}",
        thread_id=context.thread_id,
        instance=context.instance,
        reporter=context.usage_reporter,
    )
    binding = ModelUsageBinding(ledger, cost, source=_SOURCE)
    async with (
        model,
        model_request_stream(
            MeteredModel(request, binding, None),
            messages,
            model_settings=request.model_settings,
            model_request_parameters=parameters,
            instrument=False,
        ) as stream,
    ):
        async for _ in stream:
            pass
        response = stream.get()
    if response.state != "complete" or response.finish_reason not in (None, "stop"):
        return None
    if any(isinstance(part, (ToolCallPart, NativeToolCallPart)) for part in response.parts):
        return None
    return "".join(part.content for part in response.parts if isinstance(part, TextPart))


@dataclass(frozen=True, slots=True)
class InputPredictionPlugin(AbstractHarnessPlugin):
    eligible: Callable[[str, str, str, PredictionSource], Awaitable[bool]]
    publish: Callable[[str, str, str, str, PredictionSource], Awaitable[None]]
    predict_acp: Callable[[PluginPostRunContext], Awaitable[str | None]]
    carry: Callable[[str, str, str, str, PredictionSource], Awaitable[bool]]
    source_kind: PredictionSource = "agent"

    @property
    def plugin_id(self) -> str:
        return "a13n.harness_ui.input_prediction"

    async def post_run(self, context: PluginPostRunContext) -> None:
        if context.result.status != "completed" or context.result.deferred is not None:
            return
        previous = context.metadata.get("quiet_followup_from")
        if context.metadata.get("quiet_completion") is True and not isinstance(previous, str):
            return
        continuation_id = context.metadata.get("continuation_id")
        execution_id = context.metadata.get("execution_id")
        if not isinstance(continuation_id, str) or not isinstance(execution_id, str):
            return
        if not await self.eligible(context.thread_id, continuation_id, execution_id, self.source_kind):
            return
        if isinstance(previous, str) and await self.carry(
            context.thread_id, continuation_id, execution_id, previous, self.source_kind
        ):
            return
        raw = (
            await self.predict_acp(context)
            if self.source_kind == "acp_agent"
            else await context.agent.complete_text(PREDICTION_PROMPT, source=_SOURCE)
        )
        if (text := normalize_prediction(raw)) is not None:
            await self.publish(context.thread_id, continuation_id, execution_id, text, self.source_kind)
