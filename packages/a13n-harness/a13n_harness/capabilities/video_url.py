"""Default bounded media URL acquisition and request audio and video filtering."""

from __future__ import annotations

from dataclasses import dataclass, replace

from pydantic_ai import RunContext
from pydantic_ai.capabilities import AbstractCapability, CapabilityOrdering, ModelFallback
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models import Model, ModelRequestContext
from pydantic_ai.toolsets import AbstractToolset, DynamicToolset

from a13n_harness.capabilities.context import is_compaction_summary
from a13n_harness.context import AgentContext
from a13n_harness.filters.video_url import project_media_input
from a13n_harness.media_profile import model_profile
from a13n_harness.model_context import ModelContextCoordinatorCapability
from a13n_harness.models.configuration import validate_model_media
from a13n_harness.spec import HarnessModelCharacteristics
from a13n_harness.toolsets.media_url import MediaUrlToolset

VIDEO_URL_CAPABILITY_ID = "a13n.video_url"


@dataclass(init=False)
class VideoUrlCapability(AbstractCapability[AgentContext]):
    """Builder-owned audio and video input support gated by captured model characteristics."""

    id = VIDEO_URL_CAPABILITY_ID

    def __init__(self, *, file_understanding: bool = False) -> None:
        self.file_understanding = file_understanding

    def get_ordering(self) -> CapabilityOrdering:
        return CapabilityOrdering(position="innermost", wrapped_by=(ModelContextCoordinatorCapability, ModelFallback))

    def get_toolset(self) -> AbstractToolset[AgentContext]:
        return DynamicToolset(self._toolset_for_run, per_run_step=False, id="a13n-video-url-tools")

    async def _toolset_for_run(self, ctx: RunContext[AgentContext]) -> AbstractToolset[AgentContext] | None:
        return MediaUrlToolset().get_toolset(ctx)

    def project_for_model(
        self,
        messages: list[ModelMessage],
        model: Model,
        characteristics: HarnessModelCharacteristics | None,
        *,
        allow_file_understanding: bool = False,
    ) -> list[ModelMessage]:
        projected = project_media_input(
            messages, characteristics, profile=model_profile(model), allow_file_understanding=allow_file_understanding
        )
        return messages if projected is None else projected

    async def for_run(self, ctx: RunContext[AgentContext]) -> AbstractCapability[AgentContext]:
        return self if ctx.realtime else _GraphVideoUrl(file_understanding=self.file_understanding)


class _GraphVideoUrl(VideoUrlCapability):
    async def prepare_model_request(
        self,
        ctx: RunContext[AgentContext],
        request_context: ModelRequestContext,
    ) -> ModelRequestContext:
        configuration = ctx.deps.configuration
        if configuration.private_network_access == "deny":
            validate_model_media(request_context.messages, configuration)
        messages = self.project_for_model(
            request_context.messages,
            request_context.model,
            ctx.deps.model_characteristics,
            allow_file_understanding=self.file_understanding and not is_compaction_summary(ctx),
        )
        return request_context if messages is request_context.messages else replace(request_context, messages=messages)


__all__ = ["VideoUrlCapability"]
