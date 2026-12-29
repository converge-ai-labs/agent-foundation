"""Public executable entry points over the shared Run lifecycle."""

from __future__ import annotations

from collections.abc import Mapping
from typing import TYPE_CHECKING, Any, Literal, overload

from pydantic import TypeAdapter
from pydantic_ai import Agent
from pydantic_ai.realtime import AudioRetention, RealtimeModel, RealtimeModelSettings
from pydantic_ai.tools import DeferredToolRequests
from pydantic_ai.usage import RunUsage, UsageLimits

from a13n_harness._run_stream import HarnessRunStream as HarnessRunStream
from a13n_harness._run_stream import _usage_limits_from_spec
from a13n_harness.compaction import CompactionResult
from a13n_harness.context import AgentContext, RunBindings, SubagentCollection
from a13n_harness.environment.sources import EnvironmentEntry
from a13n_harness.errors import RunError
from a13n_harness.events import HarnessRunResultEvent
from a13n_harness.input import RunInputFactory, RunInputValue
from a13n_harness.live import HarnessLiveStream, LiveWebRTC
from a13n_harness.live_desktop import LiveDesktopConfig
from a13n_harness.models.binding import RunModelResolver
from a13n_harness.observation import _ObservationRuntime
from a13n_harness.plugins import AbstractHarnessPlugin, PluginActivation
from a13n_harness.pricing import AbstractModelCostCapability
from a13n_harness.recovery import ToolRecoveryMode
from a13n_harness.result import HarnessRunResult
from a13n_harness.state import HarnessState
from a13n_harness.tools.deferred import DeferredToolResume

if TYPE_CHECKING:
    from a13n_harness.builder import AgentDefinition


class ExecutableAgent[OutputT]:
    """Reusable code-built Agent that creates one fresh context per invocation."""

    def __init__(
        self,
        *,
        definition: AgentDefinition[OutputT],
        agent: Agent[AgentContext, OutputT | DeferredToolRequests],
        system_prompt: tuple[str, ...],
        output_adapter: TypeAdapter[Any],
        plugins: tuple[AbstractHarnessPlugin, ...],
        plugin_activation: PluginActivation,
        subagents: SubagentCollection,
        definition_reserved_capability_ids: frozenset[str],
        model_inference: RunModelResolver,
        observation: _ObservationRuntime,
        model_cost: AbstractModelCostCapability,
    ) -> None:
        self.definition = definition
        self.subagents = subagents
        self._agent = agent
        self._model_cost = model_cost
        self._system_prompt = system_prompt
        self._output_adapter = output_adapter
        self._plugins = plugins
        self.plugin_activation = plugin_activation
        self._definition_reserved_capability_ids = definition_reserved_capability_ids
        self._model_inference = model_inference
        self._observation = observation

    async def compact(
        self,
        *,
        previous_state: HarnessState,
        instruction: str | None = None,
        environment: EnvironmentEntry | None = None,
        environments: Mapping[str, EnvironmentEntry] | None = None,
        default_environment: str | None = None,
        bindings: RunBindings | None = None,
        resume_usage: bool = False,
        usage: RunUsage | None = None,
        usage_limits: UsageLimits | None = None,
    ) -> HarnessRunResult[str]:
        """Compact a quiescent checkpoint, returning a summary and resumable state.

        Built-in constraints and the caller's instruction are appended at the tail.
        When instruction is None, default compaction guidance is used instead.
        The Agent must support text output with its existing tool configuration.
        A completed result can be saved immediately; runtime restoration occurs
        automatically on the next ordinary Run. Hosts publish only completed
        results and retain the original checkpoint on failure or cancellation.
        Scheduling, fenced publication, and save-failure notifications are Host-owned.
        """
        async with self.stream_compact(
            previous_state=previous_state,
            instruction=instruction,
            environment=environment,
            environments=environments,
            default_environment=default_environment,
            bindings=bindings,
            resume_usage=resume_usage,
            usage=usage,
            usage_limits=usage_limits,
        ) as stream:
            async for item in stream:
                if isinstance(item, HarnessRunResultEvent):
                    return item.result
        raise RunError("Compaction ended without a terminal result.", code="run_result_missing")

    def stream_compact(
        self,
        *,
        previous_state: HarnessState,
        instruction: str | None = None,
        environment: EnvironmentEntry | None = None,
        environments: Mapping[str, EnvironmentEntry] | None = None,
        default_environment: str | None = None,
        bindings: RunBindings | None = None,
        resume_usage: bool = False,
        usage: RunUsage | None = None,
        usage_limits: UsageLimits | None = None,
    ) -> HarnessRunStream[str]:
        """Stream explicit compaction lifecycle events and the resulting checkpoint."""
        from a13n_harness._compaction_run import _CompactionRunStream

        return _CompactionRunStream(
            executable=self,
            previous_state=previous_state,
            instruction=instruction,
            environment=environment,
            environments=environments,
            default_environment=default_environment,
            bindings=bindings,
            resume_usage=resume_usage,
            usage=usage,
            usage_limits=usage_limits,
        )

    def definition_usage_limits(self) -> UsageLimits:
        """Return a detached definition baseline, independent of per-Run overrides."""
        return _usage_limits_from_spec(self.definition.agent)

    @overload
    async def run(
        self,
        input: RunInputValue | None = None,
        *,
        input_factory: RunInputFactory | None = None,
        environment: EnvironmentEntry,
        environments: None = None,
        default_environment: None = None,
        bindings: RunBindings | None = None,
        previous_state: HarnessState | None = None,
        compaction_result: CompactionResult | None = None,
        resume_usage: bool = False,
        tool_recovery: ToolRecoveryMode = "declared",
        deferred_resume: DeferredToolResume | None = None,
        usage: RunUsage | None = None,
        usage_limits: UsageLimits | None = None,
    ) -> HarnessRunResult[OutputT]: ...

    @overload
    async def run(
        self,
        input: RunInputValue | None = None,
        *,
        input_factory: RunInputFactory | None = None,
        environment: None = None,
        environments: Mapping[str, EnvironmentEntry],
        default_environment: str | None = None,
        bindings: RunBindings | None = None,
        previous_state: HarnessState | None = None,
        compaction_result: CompactionResult | None = None,
        resume_usage: bool = False,
        tool_recovery: ToolRecoveryMode = "declared",
        deferred_resume: DeferredToolResume | None = None,
        usage: RunUsage | None = None,
        usage_limits: UsageLimits | None = None,
    ) -> HarnessRunResult[OutputT]: ...

    @overload
    async def run(
        self,
        input: RunInputValue | None = None,
        *,
        input_factory: RunInputFactory | None = None,
        environment: None = None,
        environments: None = None,
        default_environment: None = None,
        bindings: RunBindings | None = None,
        previous_state: HarnessState | None = None,
        compaction_result: CompactionResult | None = None,
        resume_usage: bool = False,
        tool_recovery: ToolRecoveryMode = "declared",
        deferred_resume: DeferredToolResume | None = None,
        usage: RunUsage | None = None,
        usage_limits: UsageLimits | None = None,
    ) -> HarnessRunResult[OutputT]: ...

    async def run(
        self,
        input: RunInputValue | None = None,
        *,
        input_factory: RunInputFactory | None = None,
        environment: EnvironmentEntry | None = None,
        environments: Mapping[str, EnvironmentEntry] | None = None,
        default_environment: str | None = None,
        bindings: RunBindings | None = None,
        previous_state: HarnessState | None = None,
        compaction_result: CompactionResult | None = None,
        resume_usage: bool = False,
        tool_recovery: ToolRecoveryMode = "declared",
        deferred_resume: DeferredToolResume | None = None,
        usage: RunUsage | None = None,
        usage_limits: UsageLimits | None = None,
    ) -> HarnessRunResult[OutputT]:
        """Consume the canonical stream and return its sole terminal result."""
        async with HarnessRunStream(
            executable=self,
            input=input,
            input_factory=input_factory,
            environment=environment,
            environments=environments,
            default_environment=default_environment,
            bindings=bindings,
            previous_state=previous_state,
            compaction_result=compaction_result,
            resume_usage=resume_usage,
            tool_recovery=tool_recovery,
            deferred_resume=deferred_resume,
            usage=usage,
            usage_limits=usage_limits,
        ) as stream:
            async for item in stream:
                if isinstance(item, HarnessRunResultEvent):
                    break
        if stream.result is not None:
            if stream.post_run is not None:
                await stream.post_run.run()
            return stream.result
        raise RunError("The run ended without a terminal result.", code="run_result_missing")

    @overload
    def stream(
        self,
        input: RunInputValue | None = None,
        *,
        input_factory: RunInputFactory | None = None,
        environment: EnvironmentEntry,
        environments: None = None,
        default_environment: None = None,
        bindings: RunBindings | None = None,
        previous_state: HarnessState | None = None,
        compaction_result: CompactionResult | None = None,
        resume_usage: bool = False,
        tool_recovery: ToolRecoveryMode = "declared",
        deferred_resume: DeferredToolResume | None = None,
        usage: RunUsage | None = None,
        usage_limits: UsageLimits | None = None,
    ) -> HarnessRunStream[OutputT]: ...

    @overload
    def stream(
        self,
        input: RunInputValue | None = None,
        *,
        input_factory: RunInputFactory | None = None,
        environment: None = None,
        environments: Mapping[str, EnvironmentEntry],
        default_environment: str | None = None,
        bindings: RunBindings | None = None,
        previous_state: HarnessState | None = None,
        compaction_result: CompactionResult | None = None,
        resume_usage: bool = False,
        tool_recovery: ToolRecoveryMode = "declared",
        deferred_resume: DeferredToolResume | None = None,
        usage: RunUsage | None = None,
        usage_limits: UsageLimits | None = None,
    ) -> HarnessRunStream[OutputT]: ...

    @overload
    def stream(
        self,
        input: RunInputValue | None = None,
        *,
        input_factory: RunInputFactory | None = None,
        environment: None = None,
        environments: None = None,
        default_environment: None = None,
        bindings: RunBindings | None = None,
        previous_state: HarnessState | None = None,
        compaction_result: CompactionResult | None = None,
        resume_usage: bool = False,
        tool_recovery: ToolRecoveryMode = "declared",
        deferred_resume: DeferredToolResume | None = None,
        usage: RunUsage | None = None,
        usage_limits: UsageLimits | None = None,
    ) -> HarnessRunStream[OutputT]: ...

    def stream(
        self,
        input: RunInputValue | None = None,
        *,
        input_factory: RunInputFactory | None = None,
        environment: EnvironmentEntry | None = None,
        environments: Mapping[str, EnvironmentEntry] | None = None,
        default_environment: str | None = None,
        bindings: RunBindings | None = None,
        previous_state: HarnessState | None = None,
        compaction_result: CompactionResult | None = None,
        resume_usage: bool = False,
        tool_recovery: ToolRecoveryMode = "declared",
        deferred_resume: DeferredToolResume | None = None,
        usage: RunUsage | None = None,
        usage_limits: UsageLimits | None = None,
    ) -> HarnessRunStream[OutputT]:
        """Create a lazy, single-entry canonical Harness stream."""
        return HarnessRunStream(
            executable=self,
            input=input,
            input_factory=input_factory,
            environment=environment,
            environments=environments,
            default_environment=default_environment,
            bindings=bindings,
            previous_state=previous_state,
            compaction_result=compaction_result,
            resume_usage=resume_usage,
            tool_recovery=tool_recovery,
            deferred_resume=deferred_resume,
            usage=usage,
            usage_limits=usage_limits,
        )

    def live(
        self,
        *,
        model: RealtimeModel,
        model_settings: RealtimeModelSettings | None = None,
        environment: EnvironmentEntry | None = None,
        environments: Mapping[str, EnvironmentEntry] | None = None,
        default_environment: str | None = None,
        bindings: RunBindings | None = None,
        previous_state: HarnessState | None = None,
        compaction_result: CompactionResult | None = None,
        audio_retention: AudioRetention = "transcript_only",
        retain_images_max: int | Literal["auto"] | None = "auto",
        desktop: LiveDesktopConfig | None = None,
        memory_context_bytes: int = 32768,
        webrtc: LiveWebRTC | None = None,
        usage: RunUsage | None = None,
        usage_limits: UsageLimits | None = None,
    ) -> HarnessLiveStream:
        """Create one duplex Live Run; realtime output is speech/text, not OutputT."""
        return HarnessLiveStream(
            executable=self,
            model=model,
            model_settings=model_settings,
            environment=environment,
            environments=environments,
            default_environment=default_environment,
            bindings=bindings,
            previous_state=previous_state,
            compaction_result=compaction_result,
            audio_retention=audio_retention,
            retain_images_max=retain_images_max,
            desktop=desktop,
            memory_context_bytes=memory_context_bytes,
            webrtc=webrtc,
            usage=usage,
            usage_limits=usage_limits,
        )
