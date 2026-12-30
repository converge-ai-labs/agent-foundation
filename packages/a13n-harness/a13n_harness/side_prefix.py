"""A detached view of a complete primary model dispatch boundary."""

from collections.abc import Callable, Sequence
from copy import deepcopy
from dataclasses import dataclass, replace
from typing import Any, cast

from pydantic_ai.messages import ModelMessage, ModelResponse, ToolCallPart
from pydantic_ai.models import Model, ModelRequestParameters
from pydantic_ai.settings import ModelSettings, merge_model_settings

# Cache affinity is independent of provider-owned conversation state.
_SESSION_BODY_FIELDS = {"conversation", "conversation_id", "previous_response_id", "container"}


@dataclass(frozen=True, slots=True)
class PrefixSnapshot:
    model: Model | None
    model_id: str | None
    messages: tuple[ModelMessage, ...]
    settings: ModelSettings
    parameters: ModelRequestParameters
    run_id: str

    @classmethod
    def capture(
        cls,
        model: Model,
        model_id: str | None,
        messages: Sequence[ModelMessage],
        settings: ModelSettings | None,
        parameters: ModelRequestParameters,
        run_id: str,
    ) -> "PrefixSnapshot | None":
        if not messages or (isinstance(tail := messages[-1], ModelResponse) and tail.state == "suspended"):
            return None
        # Tool metadata belongs to the live toolset, can contain callbacks with
        # active resources, and is not part of the provider's tool declaration.
        detached_parameters = replace(
            parameters,
            function_tools=[replace(tool, metadata=None) for tool in parameters.function_tools],
            output_tools=[replace(tool, metadata=None) for tool in parameters.output_tools],
        )
        return cls(
            model,
            model_id,
            deepcopy(tuple(messages)),
            deepcopy(merge_model_settings(model.settings, settings) or {}),
            deepcopy(detached_parameters),
            run_id,
        )

    def with_reply(self, reply: ModelResponse) -> "PrefixSnapshot":
        if reply.state != "complete" or any(isinstance(part, ToolCallPart) for part in reply.parts):
            return self
        return replace(self, messages=(*self.messages, deepcopy(reply)))

    def detached_settings(self) -> ModelSettings:
        settings: dict[str, Any] = deepcopy(dict(self.settings))
        # Explicit values also shadow defaults supplied by the resolved model.
        settings.update(openai_conversation_id=None, openai_previous_response_id=None, anthropic_container=False)
        if settings.get("openai_transport") == "websocket":
            settings["openai_transport"] = "http"
        if isinstance(body := settings.get("extra_body"), dict) and body.keys() & _SESSION_BODY_FIELDS:
            settings["extra_body"] = {key: value for key, value in body.items() if key not in _SESSION_BODY_FIELDS}
        return cast(ModelSettings, settings)


PrefixObserver = Callable[[PrefixSnapshot], None]
