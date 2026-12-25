"""Narrowly matched provider-history self-healing."""

from __future__ import annotations

import json
import re
from collections.abc import AsyncGenerator, Callable, Iterator, Sequence
from contextlib import AsyncExitStack, asynccontextmanager
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, cast

from pydantic_ai.exceptions import ModelAPIError, ModelContextWindowExceededError, ModelHTTPError
from pydantic_ai.messages import (
    BaseToolCallPart,
    BinaryContent,
    CompactionPart,
    FilePart,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    NativeToolReturnPart,
    TextContent,
    TextPart,
    ThinkingPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models import Model, ModelRequestParameters, StreamedResponse
from pydantic_ai.models.wrapper import WrapperModel
from pydantic_ai.settings import ModelSettings
from pydantic_ai.tools import RunContext

from a13n_harness.content import ContentItem, annotate_prompt, prompt_content
from a13n_harness.filters.image import DuplicateImageReminder, ImageAnchorTag

HistoryRepair = Callable[[list[ModelMessage]], int]
ErrorMatcher = Callable[[Exception], bool]


@dataclass(frozen=True, slots=True)
class ModelRecoveryRule:
    """One exact provider-error matcher and replay-safe history repair."""

    name: str
    matches: ErrorMatcher
    repair: HistoryRepair


class SelfHealingModel(WrapperModel):
    """Retry one request after an exact provider-history repair succeeds."""

    def __init__(
        self,
        wrapped: Model,
        *,
        rules: Sequence[ModelRecoveryRule] | None = None,
    ) -> None:
        super().__init__(wrapped)
        self._rules = DEFAULT_MODEL_RECOVERY_RULES if rules is None else tuple(rules)

    def __copy__(self) -> SelfHealingModel:
        return SelfHealingModel(self.wrapped, rules=self._rules)

    def __deepcopy__(self, memo: dict[int, Any]) -> SelfHealingModel:
        return SelfHealingModel(deepcopy(self.wrapped, memo), rules=self._rules)

    def _repair(self, error: Exception, messages: list[ModelMessage]) -> bool:
        for rule in self._rules:
            if rule.matches(error):
                return rule.repair(messages) > 0
        return False

    async def request(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
    ) -> ModelResponse:
        try:
            return await super().request(messages, model_settings, model_request_parameters)
        except Exception as error:
            if not self._repair(error, messages):
                raise
            return await super().request(messages, model_settings, model_request_parameters)

    @asynccontextmanager
    async def request_stream(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
        run_context: RunContext[object] | None = None,
    ) -> AsyncGenerator[StreamedResponse]:
        # Only stream establishment is replayed. Mid-stream recovery belongs to
        # the ModelAttempt recovery loop because emitted content cannot be taken back.
        async with AsyncExitStack() as stack:
            try:
                stream = await stack.enter_async_context(
                    super().request_stream(messages, model_settings, model_request_parameters, run_context)
                )
            except Exception as error:
                if not self._repair(error, messages):
                    raise
                stream = await stack.enter_async_context(
                    super().request_stream(messages, model_settings, model_request_parameters, run_context)
                )
            yield stream


def strip_thinking_parts(history: list[ModelMessage]) -> int:
    """Remove provider-bound reasoning parts while preserving other content."""
    removed = 0
    for message in history:
        if not isinstance(message, ModelResponse):
            continue
        kept = [part for part in message.parts if not isinstance(part, ThinkingPart)]
        removed += len(message.parts) - len(kept)
        message.parts = kept
    return removed


def strip_provider_native_state(history: list[ModelMessage]) -> int:
    """Remove provider-bound IDs and metadata after a model switch rejection."""
    changed = strip_thinking_parts(history)
    for message in history:
        if not isinstance(message, ModelResponse):
            continue
        response_values = (
            message.provider_name,
            message.provider_url,
            message.provider_details,
            message.provider_response_id,
            message.canonical_system,
        )
        changed += sum(value is not None for value in response_values)
        message.provider_name = None
        message.provider_url = None
        message.provider_details = None
        message.provider_response_id = None
        message.canonical_system = None

        portable_parts = []
        for part in message.parts:
            if isinstance(part, CompactionPart):
                changed += 1
                continue
            if isinstance(part, TextPart | BaseToolCallPart | FilePart):
                changed += sum(value is not None for value in (part.id, part.provider_name, part.provider_details))
                part.id = None
                part.provider_name = None
                part.provider_details = None
            elif isinstance(part, NativeToolReturnPart):
                changed += sum(value is not None for value in (part.provider_name, part.provider_details))
                part.provider_name = None
                part.provider_details = None
            portable_parts.append(part)
        message.parts = portable_parts
    return changed


def _error_text(error: ModelAPIError) -> str:
    values = [error.message or ""]
    if isinstance(error, ModelHTTPError):
        values.extend((str(error.status_code), str(error.body or "")))
    return " ".join(values).lower()


def _body_contains(value: object, *, key: str, expected: str) -> bool:
    if isinstance(value, dict):
        if value.get(key) == expected:
            return True
        return any(_body_contains(item, key=key, expected=expected) for item in value.values())
    if isinstance(value, list):
        return any(_body_contains(item, key=key, expected=expected) for item in value)
    return False


_INVALID_ENCRYPTED_PATTERN = re.compile(r"['\"]upstream_code['\"]\s*:\s*['\"]invalid_encrypted_content['\"]")
_INVALID_PROVIDER_ITEM_ID_PATTERN = re.compile(
    r"invalid\s+['\"]input\[\d+\]\.id['\"]:\s*['\"][^'\"]+['\"]\.\s*"
    r"expected an id that begins with\s+['\"`](?P<prefix>[a-z][a-z0-9_-]*)['\"`]"
)
_INVALID_THINKING_SIGNATURE_PATTERN = re.compile(
    r"\binvalid\s+[`'\"]?signature[`'\"]?\s+in\s+[`'\"]?thinking[`'\"]?\s+block\b"
)
# Preserve the previously supported block-first provider error forms without
# treating unrelated occurrences of "invalid" and "signature" as a rejection.
_INVALID_THINKING_BLOCK_SIGNATURE_PATTERN = re.compile(
    r"\b(?:thinking|redacted_thinking)[`'\"]?\s+block\s+"
    r"(?:has\s+an\s+invalid\s+signature\b|signature\s+is\s+invalid\b)"
)
_ANTHROPIC_INCOMPLETE_THINKING_PATTERN = re.compile(
    r"messages\.\d+\.content\.\d+\.thinking\.thinking:\s*field required\b"
)


def _is_invalid_provider_item_id(error: Exception) -> bool:
    return isinstance(error, ModelAPIError) and _INVALID_PROVIDER_ITEM_ID_PATTERN.search(_error_text(error)) is not None


def _is_anthropic_incomplete_thinking(error: Exception) -> bool:
    return (
        isinstance(error, ModelAPIError)
        and _ANTHROPIC_INCOMPLETE_THINKING_PATTERN.search(_error_text(error)) is not None
    )


def _has_invalid_thinking_signature(value: object) -> bool:
    if isinstance(value, dict):
        return any(_has_invalid_thinking_signature(item) for item in value.values())
    if isinstance(value, list):
        return any(_has_invalid_thinking_signature(item) for item in value)
    if not isinstance(value, str):
        return False
    text = value.lower()
    if (
        _INVALID_THINKING_SIGNATURE_PATTERN.search(text) is not None
        or _INVALID_THINKING_BLOCK_SIGNATURE_PATTERN.search(text) is not None
    ):
        return True
    # Gateways can put serialized upstream JSON inside an error field. Decode
    # it before matching so escaped quotation marks retain their meaning.
    try:
        nested = json.loads(value)
    except ValueError:
        return False
    return _has_invalid_thinking_signature(nested)


def _is_anthropic_invalid_thinking_signature(error: Exception) -> bool:
    return isinstance(error, ModelAPIError) and (
        _has_invalid_thinking_signature(error.message) or _has_invalid_thinking_signature(error.body)
    )


def _is_anthropic_modified_thinking(error: Exception) -> bool:
    if not isinstance(error, ModelAPIError):
        return False
    text = _error_text(error)
    return (
        "thinking" in text
        and "redacted_thinking" in text
        and ("cannot be modified" in text or "must remain as they were" in text)
    )


_INPUT_ITEM_LIMIT_CODES = frozenset(
    {"array_above_max_length", "array_max_length", "too_many_items", "max_items_exceeded"}
)
_INPUT_ITEM_LIMIT_TEXT = re.compile(
    r"\b(?:maximum of \d+ items? allowed in|too many items in)\s+(?:the\s+)?(?:'input'|\"input\"|`input`|input)"
    r"(?![\w\[]|\.\w)"
)
_ITEM_COUNT_TEXT = re.compile(
    r"\b(?:maximum of \d+ items?(?: allowed)?|too many items)[.!]?$"
    r"|\barray (?:is too long|exceeds (?:the )?maximum length)\b"
)
_OTHER_INPUT_SCOPE_TEXT = re.compile(r"\binput[`'\"]?\s*(?:\[|\.\w)|\bcontext (?:window|length)\b|\btools[`'\"]?\s*:")
_WRAPPED_HTTP_STATUS = re.compile(r"\b(?:http\s+|(?:upstream_status|status_code)['\"]?\s*[:=]\s*['\"]?)([1-5]\d\d)\b")
_REASONING_ID = r"\brs_[a-z0-9_-]+\b"
_REASONING_TYPE = r"\s+of type\s+[`'\"]?reasoning[`'\"]?"
_REASONING_ITEM = r"\breasoning[ -]item\b"
_STALE_REASONING_TEXT = re.compile(
    rf"(?:{_REASONING_ID}[`'\"]?(?:{_REASONING_TYPE})?|{_REASONING_ITEM}[`'\"]?)"
    r"(?:\s+(?:is|was))?\s+(?:not found|invalid)\b"
    rf"|\binvalid\s+(?:item\s+(?:with\s+)?id\s+)?[`'\"]?(?:{_REASONING_ID}|{_REASONING_ITEM})"
    rf"|\bitem\s+[`'\"]?{_REASONING_ID}[`'\"]?{_REASONING_TYPE}\s+"
    r"was provided without its required following item\b"
)


def _wrapped_status(record: dict[str, Any], default: int | None = None) -> int | None:
    for field in ("upstream_status", "status_code"):
        value = record.get(field)
        if isinstance(value, int):
            return value
        if isinstance(value, str) and re.fullmatch(r"[1-5]\d\d", value):
            return int(value)
    text = _record_message(record)
    if text.lstrip().startswith(("{", "[")):
        return default
    match = _WRAPPED_HTTP_STATUS.search(text)
    return int(match[1]) if match is not None else default


def _decode_error_json(text: str) -> object:
    if text.lstrip().startswith(("{", "[")):
        try:
            return json.loads(text)
        except ValueError:
            pass
    return None


def _error_records(
    value: object, param: object = None, status: int | None = None
) -> Iterator[tuple[object, int | None, dict[str, Any]]]:
    """Keep a provider's error details together when unwrapping gateway envelopes."""
    if isinstance(value, str):
        if (decoded := _decode_error_json(value)) is not None:
            yield from _error_records(decoded, param, status)
            return
        record = {"message": value}
        yield param, _wrapped_status(record, default=status), record
    elif isinstance(value, dict):
        if param in (None, "input") and value.get("param") is not None:
            param = value["param"]
        message = value.get("message")
        record = value
        if isinstance(message, str):
            message = _decode_error_json(message)
            if message is not None:
                # Match serialized errors in their own records, not as envelope text.
                record = {key: item for key, item in value.items() if key != "message"}
        status = _wrapped_status(record, default=status)
        yield param, status, record
        for field in ("error", "body", "upstream_error", "upstream_body", "detail"):
            yield from _error_records(value.get(field), param, status)
        yield from _error_records(message, param, status)
    elif isinstance(value, list):
        for entry in value:
            yield from _error_records(entry, param, status)


def _provider_error_records(error: ModelAPIError) -> Iterator[tuple[object, int | None, dict[str, Any]]]:
    # ModelHTTPError synthesizes its message from the status, model name, and body.
    if isinstance(error, ModelHTTPError):
        yield from _error_records(error.body, status=error.status_code)
        return
    status = _wrapped_status({"message": error.message})
    yield from _error_records(error.body, status=status)
    body = error.body if isinstance(error.body, dict) else {}
    yield from _error_records(error.message, body.get("param"), _wrapped_status(body, default=status))


def _record_message(record: dict[str, Any]) -> str:
    message = record.get("message")
    return message.lower() if isinstance(message, str) else ""


def is_input_item_limit_error(error: Exception) -> bool:
    """Recognize pre-stream HTTP 400 rejections of the top-level input item count."""
    if not isinstance(error, ModelAPIError) or error.in_stream or isinstance(error, ModelContextWindowExceededError):
        return False
    if isinstance(error, ModelHTTPError) and error.status_code != 400:
        return False

    for param, status, record in _provider_error_records(error):
        if status != 400 or (param is not None and param != "input"):
            continue
        text = _record_message(record)
        if _OTHER_INPUT_SCOPE_TEXT.search(text):
            continue
        code = record.get("code")
        if _INPUT_ITEM_LIMIT_TEXT.search(text) or (
            param == "input"
            and ((isinstance(code, str) and code in _INPUT_ITEM_LIMIT_CODES) or _ITEM_COUNT_TEXT.search(text))
        ):
            return True
    return False


def _is_stale_reasoning(error: Exception) -> bool:
    if not isinstance(error, ModelAPIError) or is_input_item_limit_error(error):
        return False
    if _body_contains(error.body, key="upstream_code", expected="invalid_encrypted_content"):
        return True
    for _, _, record in _provider_error_records(error):
        text = _record_message(record)
        if _INVALID_ENCRYPTED_PATTERN.search(text) or record.get("upstream_code") == "invalid_encrypted_content":
            return True
        if "could not be verified" in text or "could not be decrypted" in text:
            return True
        invalid_id = _INVALID_PROVIDER_ITEM_ID_PATTERN.search(text)
        if invalid_id is not None and invalid_id.group("prefix").startswith("rs"):
            return True
        if _STALE_REASONING_TEXT.search(text):
            return True
    return False


_OVERSIZED_PAYLOAD_MARKERS = (
    "message size exceeds",
    "message size exceeded",
    "message size is greater than",
    "request entity too large",
    "payload too large",
    "request payload size exceeds",
)
_OVERSIZED_IMAGE_REMINDER = (
    "<system-reminder>An image was removed because the request exceeded the "
    "provider's size limit. View it again if you still need it.</system-reminder>"
)

_OVERSIZED_VIDEO_REMINDER = (
    "<system-reminder>A video was removed because the request exceeded the "
    "provider's size limit. Read or view it again if you still need it.</system-reminder>"
)


_OVERSIZED_AUDIO_REMINDER = (
    "<system-reminder>An audio file was removed because the request exceeded the "
    "provider's size limit. Read or view a smaller segment if you still need it.</system-reminder>"
)


def _is_oversized_payload(error: Exception) -> bool:
    if not isinstance(error, ModelAPIError):
        return False
    if isinstance(error, ModelHTTPError) and error.status_code == 413:
        return True
    return any(marker in _error_text(error) for marker in _OVERSIZED_PAYLOAD_MARKERS)


def _oversized_media_reminder(item: BinaryContent | DuplicateImageReminder, *, user_prompt: bool) -> TextContent | str:
    if isinstance(item, DuplicateImageReminder) or item.is_image:
        text = _OVERSIZED_IMAGE_REMINDER
    else:
        text = _OVERSIZED_AUDIO_REMINDER if item.is_audio else _OVERSIZED_VIDEO_REMINDER
    return (
        TextContent(content=text, metadata={"display": False, "source_id": "a13n.model.self-healing"})
        if user_prompt
        else text
    )


def _drop_inline_media(history: list[ModelMessage]) -> int:
    removed = 0
    for message in history:
        if not isinstance(message, ModelRequest):
            continue
        for part_index, part in enumerate(message.parts):
            if isinstance(part, UserPromptPart):
                media_part = part
            elif type(part) is ToolReturnPart:
                media_part = cast(ToolReturnPart, part)
            else:
                continue
            content = media_part.content

            if isinstance(content, DuplicateImageReminder):
                if isinstance(media_part, UserPromptPart):
                    media_part.content = [_oversized_media_reminder(content, user_prompt=True)]
                else:
                    media_part.content = _oversized_media_reminder(content, user_prompt=False)
                continue
            if isinstance(content, BinaryContent):
                if content.media_type.startswith(("image/", "video/", "audio/")):
                    reminder = _oversized_media_reminder(content, user_prompt=isinstance(media_part, UserPromptPart))
                    if isinstance(media_part, UserPromptPart):
                        media_part.content = [reminder]
                    else:
                        media_part.content = reminder
                    removed += 1
                continue
            if isinstance(content, str) or not isinstance(content, Sequence):
                continue
            annotated = prompt_content(message, part_index) if isinstance(media_part, UserPromptPart) else None
            items: list[Any] = []
            annotations: list[ContentItem] = []
            changed = False
            for index, item in enumerate(content):
                if isinstance(item, ImageAnchorTag):
                    changed = True
                    continue
                annotation = annotated[index] if annotated is not None else None
                if isinstance(item, DuplicateImageReminder) or (
                    isinstance(item, BinaryContent) and item.media_type.startswith(("image/", "video/", "audio/"))
                ):
                    if isinstance(item, BinaryContent):
                        removed += 1
                    item = _oversized_media_reminder(item, user_prompt=isinstance(media_part, UserPromptPart))
                    if annotation is not None:
                        annotation = ContentItem(
                            item,
                            annotation.metadata.model_copy(
                                update={"display": False, "source_id": "a13n.model.self-healing"}
                            ),
                        )
                    changed = True
                items.append(item)
                if annotation is not None:
                    annotations.append(annotation)
            if changed:
                media_part.content = tuple(items) if isinstance(content, tuple) else items
                if annotated is not None:
                    message.metadata = annotate_prompt(message, part_index, annotations).metadata
    return removed


DEFAULT_MODEL_RECOVERY_RULES: tuple[ModelRecoveryRule, ...] = (
    ModelRecoveryRule("oversized_payload", _is_oversized_payload, _drop_inline_media),
    ModelRecoveryRule("invalid_provider_item_id", _is_invalid_provider_item_id, strip_provider_native_state),
    ModelRecoveryRule("anthropic_incomplete_thinking", _is_anthropic_incomplete_thinking, strip_thinking_parts),
    ModelRecoveryRule(
        "anthropic_invalid_thinking_signature", _is_anthropic_invalid_thinking_signature, strip_thinking_parts
    ),
    ModelRecoveryRule("anthropic_modified_thinking", _is_anthropic_modified_thinking, strip_thinking_parts),
    ModelRecoveryRule("stale_reasoning", _is_stale_reasoning, strip_thinking_parts),
)

__all__ = ["ModelRecoveryRule", "SelfHealingModel"]
