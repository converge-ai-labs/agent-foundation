"""Detached descriptions of file inputs the serving model cannot read."""

from __future__ import annotations

from copy import copy
from dataclasses import dataclass, replace
from hashlib import sha256
from typing import Any
from xml.sax.saxutils import escape

from pydantic import ValidationError
from pydantic_ai import BinaryContent, RunContext
from pydantic_ai.capabilities import AbstractCapability, CapabilityOrdering, CombinedCapability, ModelFallback
from pydantic_ai.messages import ModelMessage, ModelRequest, ToolReturnPart, UserPromptPart
from pydantic_ai.models import ModelRequestContext

from a13n_harness.capabilities.context import CompactionCapability, is_compaction_summary
from a13n_harness.capabilities.video_url import VideoUrlCapability
from a13n_harness.context import AgentContext
from a13n_harness.errors import DefinitionError
from a13n_harness.filters.image import ImageFilterCapability
from a13n_harness.media_profile import explicitly_unsupported, model_profile
from a13n_harness.media_types import NativeInputMediaKind, is_text_media_type
from a13n_harness.model_context import ModelContextCoordinatorCapability
from a13n_harness.spec import FileUnderstandingPolicy
from a13n_harness.toolsets._media import describe_media
from a13n_harness.toolsets.file_media import (
    MediaUnderstandingError,
    MediaUnderstandingRequest,
    media_model_identity,
    media_source_byte_limit,
    native_media_kind,
)
from a13n_harness.usage import UsageCapability

FILE_UNDERSTANDING_CAPABILITY_ID = "a13n.file-understanding"
_MAX_TEXT_BYTES = 64 * 1024
_OMITTED = "[File content omitted: the request reached its file understanding limit.]"
_UNAVAILABLE = "[File content unavailable: no compatible reader could describe this attachment.]"
_TOO_LARGE = "[File content omitted: the attachment exceeds the reader's byte limit.]"


type _FileKey = tuple[bytes, str, NativeInputMediaKind]


@dataclass(init=False)
class FileUnderstandingCapability(AbstractCapability[AgentContext]):
    """Project bounded descriptions without writing them to canonical history."""

    id = FILE_UNDERSTANDING_CAPABILITY_ID

    def __init__(self, policy: FileUnderstandingPolicy) -> None:
        self.policy = policy
        self._cache: dict[_FileKey, str] = {}

    async def for_run(self, ctx: RunContext[AgentContext]) -> AbstractCapability[AgentContext]:
        if ctx.realtime:
            return CombinedCapability([])
        existing = ctx.deps._run_capability(FILE_UNDERSTANDING_CAPABILITY_ID)
        if existing is not None:
            if not isinstance(existing, FileUnderstandingCapability):
                raise DefinitionError(
                    "File understanding has an incompatible run replacement.", code="capability_type_mismatch"
                )
            return existing
        replacement = FileUnderstandingCapability(self.policy)
        ctx.deps._record_run_capability(FILE_UNDERSTANDING_CAPABILITY_ID, replacement)
        return replacement

    def get_ordering(self) -> CapabilityOrdering:
        from a13n_harness.models.capability import SelfHealingModelCapability

        return CapabilityOrdering(
            position="innermost",
            wrapped_by=(
                ModelFallback,
                ModelContextCoordinatorCapability,
                CompactionCapability,
                VideoUrlCapability,
                ImageFilterCapability,
            ),
            wraps=(SelfHealingModelCapability, UsageCapability),
        )

    async def prepare_model_request(
        self, ctx: RunContext[AgentContext], request_context: ModelRequestContext
    ) -> ModelRequestContext:
        if is_compaction_summary(ctx):
            return request_context
        profile = model_profile(request_context.model)
        if profile is None:
            return request_context

        # Prefer recent attachments when older history would use up the request budget.
        projected = list(request_context.messages)
        changed = False
        descriptions: dict[_FileKey, str | None] = {}
        remaining = self.policy.max_output_chars
        for message_index in range(len(projected) - 1, -1, -1):
            message = projected[message_index]
            if not isinstance(message, ModelRequest):
                continue
            parts = list(message.parts)
            part_changed = False
            for index, part in enumerate(parts):
                if not isinstance(part, UserPromptPart) and type(part) is not ToolReturnPart:
                    continue
                content = part.content
                items = content if isinstance(content, (list, tuple)) else (content,)
                replacements: list[Any] = []
                for item in items:
                    replacement = item
                    if isinstance(item, BinaryContent):
                        media_type = item.media_type
                        is_pdf = media_type.partition(";")[0].strip().casefold() == "application/pdf"
                        if is_pdf and explicitly_unsupported(profile, "document", media_type):
                            media_type = "application/pdf"
                        if is_text_media_type(media_type):
                            if explicitly_unsupported(profile, "document", media_type):
                                replacement = _inline_text(item.data)
                        elif (kind := native_media_kind(media_type)) is not None and explicitly_unsupported(
                            profile, kind, media_type
                        ):
                            if len(item.data) > media_source_byte_limit(kind):
                                replacement = _TOO_LARGE
                            elif remaining <= 0:
                                replacement = _OMITTED
                            else:
                                key = sha256(item.data).digest(), media_type, kind
                                if key not in descriptions and len(descriptions) < self.policy.max_files_per_request:
                                    descriptions[key] = await self._describe(ctx, key, item, request_context)
                                if key not in descriptions:
                                    replacement = _OMITTED
                                elif (description := descriptions[key]) is None:
                                    replacement = _UNAVAILABLE
                                else:
                                    text = description[:remaining]
                                    remaining -= len(text)
                                    replacement = _untrusted("description", text)
                    replacements.append(replacement)
                if any(item is not replacement for item, replacement in zip(items, replacements, strict=True)):
                    # One-for-one replacement keeps prompt annotations and tool provenance in their original slots.
                    parts[index] = replace(
                        part,
                        content=tuple(replacements)
                        if isinstance(content, tuple)
                        else replacements
                        if isinstance(content, list)
                        else replacements[0],
                    )
                    part_changed = True
            if part_changed:
                projected[message_index] = replace(message, parts=parts)
                changed = True
        if not changed:
            return request_context
        # Recovery may assign fields on the provider-bound message and part envelopes.
        messages: list[ModelMessage] = [
            replace(message, parts=[copy(part) for part in message.parts]) for message in projected
        ]
        return replace(request_context, messages=messages)

    async def _describe(
        self, ctx: RunContext[AgentContext], key: _FileKey, item: BinaryContent, request_context: ModelRequestContext
    ) -> str | None:
        if key in self._cache:
            return self._cache[key]
        _, media_type, kind = key
        model = request_context.model
        try:
            request = MediaUnderstandingRequest(
                kind=kind,
                media_type=media_type,
                source_name=f"attached {kind}",
                source_bytes=item.data,
                serving_model=media_model_identity(model),
            )
            result = await describe_media(ctx, request, usage_source=FILE_UNDERSTANDING_CAPABILITY_ID)
        except (MediaUnderstandingError, ValidationError):
            return None
        text = escape(result.text[: self.policy.max_output_chars])[: self.policy.max_output_chars]
        self._cache[key] = text
        return text


def _untrusted(kind: str, text: str) -> str:
    return f'<untrusted-file-content kind="{kind}">\n{text}\n</untrusted-file-content>'


def _inline_text(data: bytes) -> str:
    text = data[:_MAX_TEXT_BYTES].decode("utf-8", errors="replace").replace("\x00", "\ufffd")
    text = escape(text).encode("utf-8")[:_MAX_TEXT_BYTES].decode("utf-8", errors="ignore")
    return _untrusted("text", text)
