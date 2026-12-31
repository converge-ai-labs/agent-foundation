"""Provider-facing compatibility for tool-based structured output."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from dataclasses import dataclass, replace
from typing import Any

from pydantic_ai import ModelMessage, ModelResponse, ModelSettings, RunContext
from pydantic_ai.capabilities import CapabilityOrdering
from pydantic_ai.models import ModelRequestContext, ModelRequestParameters, StreamedResponse
from pydantic_ai.models.wrapper import WrapperModel
from pydantic_ai.usage import RequestUsage

from a13n_harness._graph_only import GraphOnlyCapability
from a13n_harness.context import AgentContext

STRUCTURED_OUTPUT_AUTO_TOOL_CHOICE_CAPABILITY_ID = "a13n.model.structured-output-auto-tool-choice"


class StructuredOutputAutoToolChoiceModel(WrapperModel):
    """Make output tools optional to providers while preserving local validation."""

    def _provider_settings(self, model_settings: ModelSettings | None) -> ModelSettings | None:
        if not self.profile.get("supports_text_output", True):
            return model_settings
        return {**(model_settings or {}), "tool_choice": "auto"}

    def _provider_parameters(self, parameters: ModelRequestParameters) -> ModelRequestParameters:
        if not self.profile.get("supports_text_output", True):
            return parameters
        return replace(parameters, allow_text_output=True)

    async def request(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
    ) -> ModelResponse:
        return await self.wrapped.request(
            messages,
            self._provider_settings(model_settings),
            self._provider_parameters(model_request_parameters),
        )

    @asynccontextmanager
    async def request_stream(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
        run_context: RunContext[Any] | None = None,
    ) -> AsyncGenerator[StreamedResponse]:
        async with self.wrapped.request_stream(
            messages,
            self._provider_settings(model_settings),
            self._provider_parameters(model_request_parameters),
            run_context,
        ) as response:
            yield response

    async def count_tokens(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
    ) -> RequestUsage:
        return await self.wrapped.count_tokens(
            messages,
            self._provider_settings(model_settings),
            self._provider_parameters(model_request_parameters),
        )


@dataclass(init=False)
class StructuredOutputAutoToolChoiceCapability(GraphOnlyCapability[AgentContext]):
    """Apply provider-only auto tool choice to tool-only output requests."""

    id = STRUCTURED_OUTPUT_AUTO_TOOL_CHOICE_CAPABILITY_ID

    def get_ordering(self) -> CapabilityOrdering:
        from a13n_harness.models.capability import SelfHealingModelCapability

        # Recovery must surround metering so every repaired replay is admitted
        # and accounted separately, including tool-only output requests.
        return CapabilityOrdering(position="innermost", wraps=[SelfHealingModelCapability])

    async def before_model_request(
        self,
        ctx: RunContext[AgentContext],
        request_context: ModelRequestContext,
    ) -> ModelRequestContext:
        del ctx
        parameters = request_context.model_request_parameters
        # In auto mode Pydantic AI can decode structured text; it does not allow plain text.
        if parameters.output_tools and (parameters.output_mode == "auto" or not parameters.allow_text_output):
            request_context.model = StructuredOutputAutoToolChoiceModel(request_context.model)
        return request_context


__all__ = [
    "STRUCTURED_OUTPUT_AUTO_TOOL_CHOICE_CAPABILITY_ID",
    "StructuredOutputAutoToolChoiceCapability",
    "StructuredOutputAutoToolChoiceModel",
]
