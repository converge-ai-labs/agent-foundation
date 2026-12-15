"""Per-Agent observation provenance pinned to the model request that produced a call."""

from collections.abc import Sequence
from contextvars import ContextVar
from dataclasses import dataclass, field
from typing import Any

from a13n_harness import AgentContext
from a13n_harness.environment.computer import ComputerCall, ComputerObservation
from a13n_harness.environment.models import ACCESSIBILITY_READ_ACTIONS, EnvironmentAction, EnvironmentError
from pydantic_ai import BinaryContent, RunContext, ToolReturn
from pydantic_ai.capabilities import (
    AbstractCapability,
    CapabilityOrdering,
    ValidatedToolArgs,
    WrapToolExecuteHandler,
    WrapToolValidateHandler,
)
from pydantic_ai.messages import ModelMessage, ModelRequest, ModelResponse, ToolCallPart, ToolReturnPart, UserPromptPart
from pydantic_ai.models import ModelRequestContext
from pydantic_ai.tools import ToolDefinition

READ_ACTIONS = ACCESSIBILITY_READ_ACTIONS | frozenset(
    {
        EnvironmentAction.COMPUTER_DESCRIBE,
        EnvironmentAction.COMPUTER_OBSERVE,
        EnvironmentAction.COMPUTER_ZOOM,
        EnvironmentAction.COMPUTER_READ_CLIPBOARD,
    }
)


type Stamp = tuple[str, int, int]


@dataclass(frozen=True)
class Observation:
    control_id: str
    generation: int
    episode: int
    reference: ComputerObservation

    @property
    def stamp(self) -> Stamp:
        return self.control_id, self.generation, self.episode


@dataclass(frozen=True)
class Invocation:
    agent_instance_id: str
    observations: tuple[Observation, ...]
    owner: "Freshness"
    delivered: frozenset[Stamp] = frozenset()

    def require(self, control_id: str, generation: int, episode: int, call: ComputerCall) -> None:
        if call.action in READ_ACTIONS or episode == 0:
            return
        stamp = (control_id, generation, episode)
        if self.owner.realtime:
            candidates = self.owner.observations.get(self.agent_instance_id, {}).values()
            visible = stamp in self.delivered
        else:
            candidates = self.observations
            visible = any(item.stamp == stamp for item in candidates)
        if not visible or (
            call.observation is not None
            and not any(item.stamp == stamp and item.reference == call.observation for item in candidates)
        ):
            raise EnvironmentError(
                "Observe the desktop after handback, then make a new model decision before sending input. "
                "This call did not execute; old observations and already-running scripts cannot authorize input.",
                code="environment_denied",
                details={
                    "dispatch_stage": "pre_dispatch",
                    "reason": "desktop_observation_required",
                    "hint": "Observe the desktop after handback, then make a new model decision before sending input. "
                    "This call did not execute; old observations and already-running scripts cannot authorize input.",
                },
            )

    def observed(self, observation: Observation, image_identifier: str) -> None:
        # An internal lazy anchor and an explicit screenshot both register geometry here.
        # Only the model request, explicit tool completion, or stream can establish visual delivery.
        self.owner.observations.setdefault(self.agent_instance_id, {})[image_identifier] = observation


current: ContextVar[Invocation | None] = ContextVar("desktop_invocation", default=None)


@dataclass
class Freshness(AbstractCapability[AgentContext]):
    """Installed on every Agent node; recovery intentionally requires a new observation."""

    id = "service.desktop_freshness"
    observations: dict[str, dict[str, Observation]] = field(default_factory=dict)
    calls: dict[tuple[str, str], Invocation] = field(default_factory=dict)
    realtime: bool = False
    streamed: dict[str, Stamp] = field(default_factory=dict)
    returned: dict[str, dict[str, Stamp]] = field(default_factory=dict)

    def frame_delivered(self, stamp: Stamp) -> None:
        self.streamed[stamp[0]] = stamp

    def _observe_result(self, instance: str, result: Any) -> None:
        if not isinstance(result, ToolReturn) or not isinstance(result.content, Sequence):
            return
        candidates = self.observations.get(instance, {})
        for image in result.content:
            if (
                isinstance(image, BinaryContent)
                and image.is_image
                and (observation := candidates.get(image.identifier))
            ):
                self.returned.setdefault(instance, {})[observation.control_id] = observation.stamp

    def get_ordering(self) -> CapabilityOrdering:
        # Owned execution tasks must capture provenance before their admission creates a task.
        return CapabilityOrdering(position="outermost")

    def invocation(self, instance: str, messages: list[ModelMessage]) -> Invocation:
        candidates = self.observations.get(instance, {})
        visible: dict[str, Observation] = {}
        for message in messages:
            if not isinstance(message, ModelRequest):
                continue
            for part in message.parts:
                if not isinstance(part, (ToolReturnPart, UserPromptPart)):
                    continue
                content = part.content
                items = content if isinstance(content, (list, tuple)) else [content]
                for item in items:
                    if isinstance(item, BinaryContent) and item.is_image and item.identifier in candidates:
                        # Exact whole-image identity only: a crop or surviving split segment is insufficient.
                        visible[item.identifier] = candidates[item.identifier]
        return Invocation(instance, tuple(visible.values()), self)

    async def after_model_request(
        self, ctx: RunContext[AgentContext], *, request_context: ModelRequestContext, response: ModelResponse
    ) -> ModelResponse:
        instance = ctx.deps.instance.agent_instance_id
        # This is the finalized request after compaction and image-input policy, not canonical history.
        source = self.invocation(instance, request_context.messages)
        for part in response.parts:
            if isinstance(part, ToolCallPart):
                self.calls[(instance, part.tool_call_id)] = source
        return response

    async def wrap_tool_validate(
        self,
        ctx: RunContext[AgentContext],
        *,
        call: ToolCallPart,
        tool_def: ToolDefinition,
        args: str | dict[str, Any],
        handler: WrapToolValidateHandler,
    ) -> ValidatedToolArgs:
        if self.realtime:
            instance = ctx.deps.instance.agent_instance_id
            outer = current.get()
            if outer is None or outer.agent_instance_id != instance:
                delivered = frozenset((*self.streamed.values(), *self.returned.get(instance, {}).values()))
                self.calls.setdefault((instance, call.tool_call_id), Invocation(instance, (), self, delivered))
        return await handler(args)

    async def wrap_tool_execute(
        self,
        ctx: RunContext[AgentContext],
        *,
        call: ToolCallPart,
        tool_def: ToolDefinition,
        args: ValidatedToolArgs,
        handler: WrapToolExecuteHandler,
    ) -> Any:
        instance = ctx.deps.instance.agent_instance_id
        source = current.get()
        root_call = source is None or source.agent_instance_id != instance
        if root_call:
            # A recovered/deferred call without its original request never inherits the latest permission.
            source = self.calls.get((instance, call.tool_call_id), Invocation(instance, (), self))
        token = current.set(source)
        try:
            result = await handler(args)
            if self.realtime and root_call and tool_def.name == "computer_observe":
                self._observe_result(instance, result)
            return result
        finally:
            current.reset(token)
