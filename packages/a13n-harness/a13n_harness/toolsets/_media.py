"""Shared native-first dispatch for detached file and URL media."""

from __future__ import annotations

from collections.abc import Callable, Sequence
from typing import Any

from pydantic import ValidationError
from pydantic_ai import BinaryContent, RunContext, ToolReturn
from pydantic_ai.exceptions import UsageLimitExceeded
from pydantic_ai.models import AbstractModel, Model

from a13n_harness.context import AgentContext
from a13n_harness.errors import HarnessError
from a13n_harness.media_profile import explicitly_unsupported, model_profile
from a13n_harness.metering import ModelUsageBinding
from a13n_harness.spec import HarnessModelCharacteristics, ModelCapability
from a13n_harness.usage import ProviderUsage

from ._results import ToolFailure, tool_failure
from .file_media import (
    AgentMediaUnderstandingProvider,
    MediaUnderstandingAvailability,
    MediaUnderstandingError,
    MediaUnderstandingProvider,
    MediaUnderstandingRequest,
    MediaUnderstandingResult,
    NativeInputMediaKind,
    environment_media_kinds,
    media_model_identity,
    media_source_byte_limit,
)


def supports_native_media(characteristics: HarnessModelCharacteristics | None, kind: NativeInputMediaKind) -> bool:
    return characteristics is not None and ModelCapability(f"{kind}_understanding") in characteristics.capabilities


def native_media_accepted(ctx: RunContext[AgentContext], kind: NativeInputMediaKind, media_type: str) -> bool:
    if not supports_native_media(ctx.deps.model_characteristics, kind):
        return False
    # Raster preparation still belongs to the request image filter. Only audio
    # is routed per format before acquisition.
    if kind != "audio" or not isinstance(ctx.model, Model):
        return True
    profile = model_profile(ctx.model)
    return profile is None or not explicitly_unsupported(profile, "audio", media_type)


def audio_source_byte_limit(ctx: RunContext[AgentContext], media_type: str) -> int:
    maximum = media_source_byte_limit("audio")
    characteristics = ctx.deps.model_characteristics
    if characteristics is not None and native_media_accepted(ctx, "audio", media_type):
        return min(maximum, characteristics.audio_input.max_raw_bytes)
    return maximum


def resolve_media_understanding(
    ctx: RunContext[AgentContext], kind: NativeInputMediaKind
) -> MediaUnderstandingProvider | None:
    provider = ctx.deps.file_media_understanding
    return provider if provider is not None else AgentMediaUnderstandingProvider.from_environment(kind=kind)


def available_media_kinds(ctx: RunContext[AgentContext]) -> tuple[NativeInputMediaKind, ...]:
    provider = ctx.deps.file_media_understanding
    fallback = (
        tuple(kind for kind in ("image", "video", "audio") if provider.supports(kind))
        if isinstance(provider, MediaUnderstandingAvailability)
        else environment_media_kinds()
        if provider is None
        else ()
    )
    return tuple(
        kind
        for kind in ("image", "video", "audio")
        if supports_native_media(ctx.deps.model_characteristics, kind) or kind in fallback
    )


async def dispatch_media(
    ctx: RunContext[AgentContext],
    request: MediaUnderstandingRequest,
    *,
    resolve: Callable[[RunContext[AgentContext], NativeInputMediaKind], MediaUnderstandingProvider | None],
    tool_id: str,
    usage_source: str,
    metadata: Any = None,
) -> ToolReturn | ToolFailure:
    if native_media_accepted(ctx, request.kind, request.media_type):
        message = f"The {request.media_type} source {request.source_name} is attached in this tool result."
        if request.instructions:
            message += f"\n\nAnalysis instructions: {request.instructions}"
        return ToolReturn(
            return_value=message,
            metadata=metadata,
            content=[BinaryContent(data=request.source_bytes, media_type=request.media_type)],
        )

    if request.kind == "audio" and isinstance(ctx.model, AbstractModel):
        request = request.model_copy(update={"serving_model": media_model_identity(ctx.model)})
    try:
        result = await describe_media(ctx, request, resolve=resolve, usage_source=usage_source, tool_id=tool_id)
    except MediaUnderstandingError as exc:
        return media_understanding_error(exc.code)
    return ToolReturn(return_value=result.text, metadata=metadata)


async def describe_media(
    ctx: RunContext[AgentContext],
    request: MediaUnderstandingRequest,
    *,
    usage_source: str,
    tool_id: str | None = None,
    resolve: Callable[[RunContext[AgentContext], NativeInputMediaKind], MediaUnderstandingProvider | None] = (
        resolve_media_understanding
    ),
) -> MediaUnderstandingResult:
    """Authorize and meter a detached reader call using the owning Run's usage binding."""

    async def record(receipts: Sequence[ProviderUsage]) -> None:
        for receipt in receipts:
            await ctx.deps.record_provider_usage(
                receipt, source=usage_source, tool_id=tool_id, tool_call_id=ctx.tool_call_id
            )

    try:
        provider = resolve(ctx, request.kind)
        if provider is None:
            raise MediaUnderstandingError("media_understanding_unavailable")
        raw = await provider.understand(
            request,
            usage=ModelUsageBinding.for_context(
                ctx.deps, source=usage_source, tool_id=tool_id, tool_call_id=ctx.tool_call_id
            ),
        )
    except (HarnessError, UsageLimitExceeded):
        raise
    except MediaUnderstandingError as exc:
        await record(exc.usage)
        raise
    except Exception as exc:
        raise MediaUnderstandingError("media_understanding_failed") from exc
    try:
        result = MediaUnderstandingResult.model_validate(raw)
    except ValidationError as exc:
        raise MediaUnderstandingError("media_understanding_response_invalid") from exc
    await record(result.usage)
    return result


def media_understanding_error(code: str) -> ToolFailure:
    return tool_failure(
        code,
        "Media understanding could not complete. Check the configured media model and provider.",
        retry_hint="dependency_change",
    )
