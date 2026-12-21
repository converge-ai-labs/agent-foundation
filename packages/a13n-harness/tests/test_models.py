from __future__ import annotations

import json
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from copy import copy, deepcopy
from dataclasses import dataclass
from typing import Any, cast

import a13n_harness.builder as builder_module
import pytest
from a13n_harness import (
    AbstractHarnessPlugin,
    AgentContext,
    AgentDefinition,
    DefinitionError,
    HarnessBuilder,
    HarnessModelCharacteristics,
    HarnessState,
    ModelResolutionError,
    RunBindings,
    SubagentDefinition,
)
from a13n_harness import AgentSpec as HarnessAgentSpec
from a13n_harness.capabilities import CompactionCapability, CompactionPolicy
from a13n_harness.capability_types import CapabilityTypeCatalog, CapabilityTypeRegistration
from a13n_harness.model_affinity import derive_model_affinity_id
from a13n_harness.models import (
    MODEL_REQUEST_OPENAI_PROMPT_CACHE_KEY_ENABLED_ENV,
    SelfHealingModel,
    SelfHealingModelCapability,
)
from a13n_harness.models.self_healing import is_input_item_limit_error
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.capabilities import (
    AbstractCapability,
    CapabilityOrdering,
    CombinedCapability,
    ResolveModelId,
    WrapModelRequestHandler,
)
from pydantic_ai.exceptions import (
    ModelAPIError,
    ModelContextWindowExceededError,
    ModelHTTPError,
    ModelRequestRejectedError,
)
from pydantic_ai.messages import (
    BinaryContent,
    ModelMessage,
    ModelRequest,
    ModelResponse,
    TextContent,
    TextPart,
    ThinkingPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)
from pydantic_ai.models import (
    Model,
    ModelRequestContext,
    ModelRequestParameters,
    ModelResolutionContext,
    StreamedResponse,
)
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.providers import Provider
from pydantic_ai.settings import ModelSettings
from pydantic_ai.tools import RunContext
from pydantic_ai.usage import RequestUsage

pytestmark = pytest.mark.anyio


class _ModelProfileObserver(AbstractCapability[AgentContext]):
    id = "test.model-profile-observer"

    def __init__(self, observed: list[tuple[int | None, float | None, bool]]) -> None:
        self._observed = observed

    async def before_model_request(
        self,
        ctx: RunContext[AgentContext],
        request_context: ModelRequestContext,
    ) -> ModelRequestContext:
        assert isinstance(ctx.model, Model)
        profile = ctx.model.profile
        self._observed.append(
            (
                profile.get("context_window"),
                ctx.context_window_used,
                profile.get("supports_json_object_output", False),
            )
        )
        return request_context


class RecordingModelResolver:
    def __init__(self, model: Model) -> None:
        self.model = model
        self.calls: list[tuple[str, str, str]] = []

    async def __call__(
        self,
        context: ModelResolutionContext,
        model_id: str,
    ) -> Model:
        self.calls.append((context.deps.run_id, context.deps.thread_id, model_id))
        return self.model


@pytest.mark.parametrize("model_source", ["definition", "resolver", "inference"])
async def test_harness_context_window_is_shared_through_native_model_profile(
    model_source: str,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    observed: list[tuple[int | None, float | None, bool]] = []

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del messages, info
        yield "done"

    model = FunctionModel(
        stream_function=stream,
        profile={"context_window": 1_000, "supports_json_object_output": True},
    )
    if model_source == "inference":
        monkeypatch.setattr(builder_module, "infer_model", lambda *args, **kwargs: model)
    spec = HarnessAgentSpec(
        model=None if model_source == "definition" else "logical:primary",
        model_characteristics=HarnessModelCharacteristics(context_window_tokens=2_000),
    )
    executable = HarnessBuilder().build(
        spec,
        output_type=str,
        model=model if model_source == "definition" else None,
        capabilities=(_ModelProfileObserver(observed),),
    )
    previous = HarnessState.new(
        message_history=(
            ModelRequest(parts=[UserPromptPart("previous")]),
            ModelResponse(
                parts=[TextPart("previous response")],
                usage=RequestUsage(input_tokens=1_200, output_tokens=100),
            ),
        )
    )
    bindings = RunBindings.embedded(
        model_resolver=RecordingModelResolver(model) if model_source == "resolver" else None,
    )

    result = await executable.run("continue", previous_state=previous, bindings=bindings)

    assert result.output_or_raise() == "done"
    assert observed == [(2_000, 0.65, True)]


async def test_logical_model_is_resolved_from_an_async_function() -> None:
    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del messages, info
        yield "resolved"

    model = FunctionModel(stream_function=stream)
    calls: list[tuple[str, str, str]] = []

    async def resolve_model(context: ModelResolutionContext, model_id: str) -> Model:
        calls.append((context.deps.run_id, context.deps.thread_id, model_id))
        return model

    executable = HarnessBuilder().build(
        AgentSpec(model="logical:primary"),
        output_type=str,
    )

    result = await executable.run(
        "hello",
        bindings=RunBindings.embedded(model_resolver=resolve_model),
    )

    assert result.output_or_raise() == "resolved"
    assert result.state is not None
    assert calls == [
        (result.run_id, result.state.thread_id, "logical:primary"),
    ]


async def test_model_resolver_observes_state_owned_identity_across_continuation_and_fork() -> None:
    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del messages, info
        yield "resolved"

    binding = RecordingModelResolver(FunctionModel(stream_function=stream))
    executable = HarnessBuilder().build(
        AgentSpec(model="logical:primary"),
        output_type=str,
    )
    previous = HarnessState.new(thread_id="thr_hostroot")

    first = await executable.run(
        "first",
        bindings=RunBindings.embedded(model_resolver=binding),
        previous_state=previous,
    )
    second = await executable.run(
        "second",
        bindings=RunBindings.embedded(model_resolver=binding),
        previous_state=previous,
    )
    forked_state = previous.fork(thread_id="thr_hostfork")
    forked = await executable.run(
        "forked",
        bindings=RunBindings.embedded(model_resolver=binding),
        previous_state=forked_state,
    )

    assert first.state is not None
    assert second.state is not None
    assert forked.state is not None
    assert first.state.thread_id == previous.thread_id
    assert second.state.thread_id == previous.thread_id
    assert forked.state.thread_id != previous.thread_id
    assert [call[1] for call in binding.calls] == [
        previous.thread_id,
        previous.thread_id,
        forked.state.thread_id,
    ]


async def test_agent_model_settings_reach_the_resolved_model_unchanged() -> None:
    seen: list[ModelSettings | None] = []

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del messages
        seen.append(info.model_settings)
        yield "configured"

    binding = RecordingModelResolver(FunctionModel(stream_function=stream))
    settings = ModelSettings(temperature=0.25)
    executable = HarnessBuilder().build(
        AgentSpec(model="logical:primary", model_settings=settings),
        output_type=str,
    )

    previous = HarnessState.new(thread_id="thr_hostroot")
    result = await executable.run(
        "hello",
        bindings=RunBindings.embedded(model_resolver=binding),
        previous_state=previous,
    )

    assert result.output_or_raise() == "configured"
    assert result.state is not None
    assert result.state.thread_id == "thr_hostroot"
    assert seen == [
        ModelSettings(
            temperature=0.25,
        )
    ]
    assert settings == ModelSettings(temperature=0.25)


async def test_builder_uses_harness_model_inference_recursively(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del messages, info
        yield "inferred"

    model = FunctionModel(stream_function=stream)
    observed: list[tuple[str, object]] = []

    def gateway_provider_factory(gateway_name: str, provider_name: str) -> Provider[Any]:
        del gateway_name, provider_name
        return cast(Provider[Any], object())

    def harness_infer_model(
        model_id: Model | str,
        *,
        gateway_provider_factory: object = None,
    ) -> Model:
        assert isinstance(model_id, str)
        observed.append((model_id, gateway_provider_factory))
        return model

    monkeypatch.setattr(builder_module, "infer_model", harness_infer_model)
    child = AgentDefinition(
        agent=AgentSpec(model="company@openai:gpt-5"),
        output_type=str,
    )
    executable = HarnessBuilder(gateway_provider_factory=gateway_provider_factory).build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(lambda messages, info: "parent"),
        subagents=(
            SubagentDefinition(
                name="child",
                description="Child",
                agent=child,
            ),
        ),
    )

    result = await executable.subagents["child"].executable.run(
        "hello",
        bindings=RunBindings.embedded(),
    )

    assert result.output_or_raise() == "inferred"
    assert observed == [("company@openai:gpt-5", gateway_provider_factory)]


async def test_automatic_request_affinity_runs_inside_other_innermost_request_wrappers() -> None:
    seen: list[ModelSettings | None] = []

    class ReplacingSettingsCapability(AbstractCapability[AgentContext]):
        def get_ordering(self) -> CapabilityOrdering:
            return CapabilityOrdering(position="innermost")

        async def wrap_model_request(
            self,
            ctx: RunContext[AgentContext],
            *,
            request_context: ModelRequestContext,
            handler: WrapModelRequestHandler,
        ) -> ModelResponse:
            del ctx
            updated = copy(request_context)
            updated.model_settings = ModelSettings(extra_headers={"X-Other": "other"})
            return await handler(updated)

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del messages
        seen.append(info.model_settings)
        yield "configured"

    executable = HarnessBuilder(session_affinity_header="x-session-id").build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream, model_name="gpt-5"),
        capabilities=(ReplacingSettingsCapability(),),
    )

    result = await executable.run("hello", bindings=RunBindings.embedded())

    assert result.output_or_raise() == "configured"
    assert result.state is not None
    assert seen == [
        ModelSettings(
            openai_prompt_cache_key=derive_model_affinity_id(result.state.thread_id),
            extra_headers={
                "X-Other": "other",
                "x-session-id": derive_model_affinity_id(result.state.thread_id),
            },
        )
    ]


@pytest.mark.parametrize(
    ("expect_session_header", "expect_prompt_cache_key"),
    [
        (False, True),
        (True, False),
    ],
)
async def test_model_request_patches_can_be_disabled_independently_at_builder_creation(
    monkeypatch: pytest.MonkeyPatch,
    expect_session_header: bool,
    expect_prompt_cache_key: bool,
) -> None:
    seen: list[ModelSettings | None] = []

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del messages
        seen.append(info.model_settings)
        yield "configured"

    monkeypatch.setenv(MODEL_REQUEST_OPENAI_PROMPT_CACHE_KEY_ENABLED_ENV, str(expect_prompt_cache_key))
    builder = HarnessBuilder(session_affinity_header="x-session-id" if expect_session_header else None)
    monkeypatch.setenv(MODEL_REQUEST_OPENAI_PROMPT_CACHE_KEY_ENABLED_ENV, str(not expect_prompt_cache_key))
    executable = builder.build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream, model_name="gpt-5"),
    )

    result = await executable.run("hello", bindings=RunBindings.embedded())

    assert result.state is not None
    expected = ModelSettings()
    if expect_session_header:
        expected["extra_headers"] = {"x-session-id": derive_model_affinity_id(result.state.thread_id)}
    if expect_prompt_cache_key:
        expected["openai_prompt_cache_key"] = derive_model_affinity_id(result.state.thread_id)
    assert seen == [expected]


# The cache-policy parser rejects padded and unknown values.
@pytest.mark.parametrize(
    ("environment_name", "value"),
    [
        (MODEL_REQUEST_OPENAI_PROMPT_CACHE_KEY_ENABLED_ENV, " true"),
        (MODEL_REQUEST_OPENAI_PROMPT_CACHE_KEY_ENABLED_ENV, "enabled"),
    ],
)
def test_model_request_patch_environment_rejects_invalid_values(
    monkeypatch: pytest.MonkeyPatch,
    environment_name: str,
    value: str,
) -> None:
    monkeypatch.setenv(environment_name, value)

    with pytest.raises(DefinitionError) as exc_info:
        HarnessBuilder()

    assert exc_info.value.code == "model_request_patch_environment_invalid"
    assert exc_info.value.details == {"name": environment_name}


async def test_concrete_model_bypasses_the_run_resolver() -> None:
    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del messages, info
        yield "concrete"

    concrete = FunctionModel(stream_function=stream)
    binding = RecordingModelResolver(concrete)
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=concrete,
    )

    result = await executable.run(
        "hello",
        bindings=RunBindings.embedded(model_resolver=binding),
    )

    assert result.output_or_raise() == "concrete"
    assert binding.calls == []


def test_string_and_concrete_model_sources_are_mutually_exclusive() -> None:
    concrete = FunctionModel(lambda messages, info: "unused")

    with pytest.raises(DefinitionError) as exc_info:
        AgentDefinition(
            agent=AgentSpec(model="logical:primary"),
            output_type=str,
            model=concrete,
        )

    assert exc_info.value.code == "model_selection_conflict"


class InvalidModelResolver:
    async def __call__(
        self,
        context: ModelResolutionContext,
        model_id: str,
    ) -> Model:
        del context, model_id
        return Any  # type: ignore[return-value]


async def test_invalid_model_resolver_result_fails_with_a_typed_error() -> None:
    executable = HarnessBuilder().build(
        AgentSpec(model="logical:primary"),
        output_type=str,
    )

    with pytest.raises(ModelResolutionError) as exc_info:
        await executable.run(
            "hello",
            bindings=RunBindings.embedded(model_resolver=InvalidModelResolver()),
        )

    assert exc_info.value.code == "model_resolution_invalid"


class FailingModel(Model):
    def __init__(self, error: Exception | None) -> None:
        super().__init__()
        self.error = error
        self.calls = 0

    @property
    def model_name(self) -> str:
        return "failing"

    @property
    def system(self) -> str:
        return "test"

    async def request(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
    ) -> ModelResponse:
        del model_settings, model_request_parameters
        self.calls += 1
        if self.calls == 1 and self.error is not None:
            raise self.error
        return ModelResponse(parts=[TextPart(content="ok")])

    @asynccontextmanager
    async def request_stream(
        self,
        messages: list[ModelMessage],
        model_settings: ModelSettings | None,
        model_request_parameters: ModelRequestParameters,
        run_context=None,
    ) -> AsyncGenerator[StreamedResponse]:
        del messages, model_settings, model_request_parameters, run_context
        raise NotImplementedError
        yield  # pragma: no cover


def _stale_reasoning_history() -> list[ModelMessage]:
    return [
        ModelRequest(parts=[UserPromptPart(content="hello")]),
        ModelResponse(parts=[ThinkingPart(content="reasoning", id="rs_old"), TextPart(content="answer")]),
    ]


@pytest.mark.parametrize(
    ("model_name", "body"),
    [
        ("gateway", {"code": 5005, "message": "input: Maximum of 1000 items allowed in input"}),
        ("reasoning-provider", {"message": "input: Maximum of 1000 items allowed in input"}),
        ("reasoning-provider", {"message": "Too many request items"}),
        ("rs_model-not-found", {"message": "Unsupported request items"}),
        ("gateway", {"code": 5008, "message": "Image item not found"}),
    ],
)
async def test_self_healing_preserves_reasoning_for_unrelated_rejections(model_name, body) -> None:
    error = ModelHTTPError(400, model_name, body)
    history = _stale_reasoning_history()
    original = deepcopy(history)
    calls = 0

    async def reject(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        nonlocal calls
        calls += 1
        assert messages == original
        raise error

    model = SelfHealingModel(FunctionModel(reject))
    with pytest.raises(ModelHTTPError) as failed:
        await model.request(history, None, ModelRequestParameters())
    assert failed.value is error
    assert calls == 1
    assert history == original


@pytest.mark.parametrize(
    "message",
    [
        "Item 'rs_old' of type 'reasoning' was provided without its required following item.",
        "Item with id 'rs_old' of type 'reasoning' was not found.",
    ],
)
async def test_self_healing_retries_explicit_reasoning_item_errors(message: str) -> None:
    attempts: list[bool] = []

    async def respond(messages: list[ModelMessage], info: AgentInfo) -> ModelResponse:
        attempts.append(any(isinstance(part, ThinkingPart) for message in messages for part in message.parts))
        if attempts[-1]:
            raise ModelHTTPError(400, "test", {"message": message})
        return ModelResponse(parts=[TextPart("recovered")])

    model = SelfHealingModel(FunctionModel(respond))
    response = await model.request(_stale_reasoning_history(), None, ModelRequestParameters())
    assert attempts == [True, False]
    assert [part.content for part in response.parts if isinstance(part, TextPart)] == ["recovered"]


@pytest.mark.parametrize(
    ("error", "matches"),
    [
        (ModelHTTPError(400, "test", {"error": {"message": "Too many items in 'input'"}}), True),
        (ModelHTTPError(400, "test", {"error": {"param": "input", "code": "array_above_max_length"}}), True),
        (ModelHTTPError(400, "test", {"param": "input", "message": "Array is too long"}), True),
        (ModelAPIError("test", 'HTTP 400: too many items in "input"'), True),
        (
            ModelAPIError(
                "test",
                "Bad request",
                body={"upstream_status": 400, "upstream_error": '{"param": "input", "code": "array_above_max_length"}'},
            ),
            True,
        ),
        (ModelAPIError("test", "Too many items in 'input'"), False),
        (ModelHTTPError(422, "test", {"upstream_status": 400, "message": "Too many items in 'input'"}), False),
        (ModelHTTPError(400, "test", "Too many items in 'input'", in_stream=True), False),
        (ModelRequestRejectedError("test", "HTTP 400: too many items in input", in_stream=True), False),
        (ModelHTTPError(400, "test", "Too many items in input.content"), False),
        (ModelHTTPError(400, "test", "Too many items in 'input'.content"), False),
        (ModelHTTPError(400, "test", "input[4].content: Maximum of 1000 items allowed in input"), False),
        (ModelHTTPError(400, "test", {"param": "input[4].content", "code": "array_above_max_length"}), False),
        (ModelHTTPError(400, "test", {"param": "tools", "message": "Maximum of 128 items allowed"}), False),
        (ModelHTTPError(400, "test", "Maximum of 128 items allowed in tools"), False),
        (ModelHTTPError(400, "test", {"param": "input", "message": "Maximum of 1000 tokens allowed in input"}), False),
        (ModelContextWindowExceededError("test", "HTTP 400: too many items in input"), False),
        (
            ModelHTTPError(
                400, "test", {"param": "input", "error": {"param": "tools", "code": "array_above_max_length"}}
            ),
            False,
        ),
        (
            ModelHTTPError(
                400, "test", {"error": [{"param": "input"}, {"code": "array_above_max_length", "param": "tools"}]}
            ),
            False,
        ),
        (
            ModelAPIError(
                "test",
                "wrapped error",
                body={
                    "error": [
                        {"status_code": 400, "param": "tools", "code": "array_above_max_length"},
                        {"status_code": 422, "param": "input", "code": "array_above_max_length"},
                    ]
                },
            ),
            False,
        ),
        (
            ModelHTTPError(
                400,
                "test",
                {
                    "error": [
                        {"status_code": 400, "param": "tools", "code": "array_above_max_length"},
                        {"status_code": 422, "param": "input", "message": "Too many items in input"},
                    ]
                },
            ),
            False,
        ),
        (
            ModelHTTPError(
                400,
                "test",
                {
                    "message": json.dumps(
                        [
                            {"param": "input", "message": "Unsupported item"},
                            {"param": "tools", "message": "Too many items in input"},
                        ]
                    )
                },
            ),
            False,
        ),
        (
            ModelHTTPError(
                400,
                "test",
                {"message": json.dumps({"param": "input", "code": "array_above_max_length"})},
            ),
            True,
        ),
        (ModelHTTPError(400, "test", {"code": 5005, "message": "Unsupported input item"}), False),
    ],
)
def test_input_item_limit_requires_explicit_top_level_http_400(error: Exception, matches: bool) -> None:
    assert is_input_item_limit_error(error) is matches


def _recovering_function_model() -> tuple[FunctionModel, list[int]]:
    calls: list[int] = []

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del messages, info
        calls.append(len(calls) + 1)
        if len(calls) == 1:
            raise ModelHTTPError(
                status_code=404,
                model_name="failing",
                body={"code": 5008, "message": "Item with id 'rs_old' not found."},
            )
        yield "recovered"

    return FunctionModel(stream_function=stream), calls


async def test_self_healing_can_be_disabled_explicitly() -> None:
    model, calls = _recovering_function_model()
    executable = HarnessBuilder(self_healing_enabled=False).build(
        AgentSpec(),
        output_type=str,
        model=model,
    )

    result = await executable.run(
        "continue",
        bindings=RunBindings.embedded(),
        previous_state=HarnessState.new(message_history=_stale_reasoning_history()),
    )

    assert result.status == "failed"
    assert calls == [1]


@pytest.mark.parametrize("explicit", [False, True])
async def test_self_healing_wraps_a_concrete_model(explicit: bool) -> None:
    model, calls = _recovering_function_model()
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=model,
        capabilities=(SelfHealingModelCapability(),) if explicit else (),
    )

    result = await executable.run(
        "continue",
        bindings=RunBindings.embedded(),
        previous_state=HarnessState.new(message_history=_stale_reasoning_history()),
    )

    assert result.output_or_raise() == "recovered"
    assert calls == [1, 2]
    assert result.usage.requests == 2
    assert len(result.usage_records) == 2


@pytest.mark.parametrize("enabled", [False, True])
async def test_self_healing_wraps_a_run_resolved_model(enabled: bool) -> None:
    model, calls = _recovering_function_model()
    binding = RecordingModelResolver(model)
    executable = HarnessBuilder(self_healing_enabled=enabled).build(
        AgentSpec(model="logical:primary"),
        output_type=str,
    )

    result = await executable.run(
        "continue",
        bindings=RunBindings.embedded(model_resolver=binding),
        previous_state=HarnessState.new(message_history=_stale_reasoning_history()),
    )

    assert result.status == ("completed" if enabled else "failed")
    assert calls == ([1, 2] if enabled else [1])
    assert len(binding.calls) == 1


@pytest.mark.parametrize("enabled", [False, True])
async def test_self_healing_wraps_a_natively_inferred_model(
    monkeypatch: pytest.MonkeyPatch,
    enabled: bool,
) -> None:
    model, calls = _recovering_function_model()

    def infer_model(selection: object, provider_factory: object = None) -> Model:
        del provider_factory
        assert selection == "native:test"
        return model

    monkeypatch.setattr("a13n_harness.models.inference._pydantic_infer_model", infer_model)
    executable = HarnessBuilder(self_healing_enabled=enabled).build(
        AgentSpec(model="native:test"),
        output_type=str,
    )

    result = await executable.run(
        "continue",
        bindings=RunBindings.embedded(),
        previous_state=HarnessState.new(message_history=_stale_reasoning_history()),
    )

    assert result.status == ("completed" if enabled else "failed")
    assert calls == ([1, 2] if enabled else [1])


@dataclass
class _NoRepairCapability(SelfHealingModelCapability):
    def __post_init__(self) -> None:
        super().__init__(rules=())


class _SelfHealingPlugin(AbstractHarnessPlugin):
    plugin_id = "custom-self-healing"

    def __init__(self, capability: SelfHealingModelCapability) -> None:
        self.capability = capability

    def get_capabilities(self):
        return (self.capability,)


async def test_explicit_self_healing_rules_take_precedence() -> None:
    catalog = CapabilityTypeCatalog((CapabilityTypeRegistration("_NoRepairCapability", _NoRepairCapability),))
    for source, enabled in (
        ("definition", True),
        ("combined", True),
        ("declarative", True),
        ("plugin", True),
        ("definition", False),
    ):
        model, calls = _recovering_function_model()
        authored = SelfHealingModelCapability(rules=())
        spec = AgentSpec(
            capabilities=[{"name": "_NoRepairCapability", "arguments": None}] if source == "declarative" else [],
        )
        executable = HarnessBuilder(self_healing_enabled=enabled, capability_type_catalog=catalog).build(
            AgentDefinition(
                agent=spec,
                output_type=str,
                model=model,
                capabilities=(authored,)
                if source == "definition"
                else (CombinedCapability([authored]),)
                if source == "combined"
                else (),
                plugins=(_SelfHealingPlugin(authored),) if source == "plugin" else (),
            )
        )
        leaves: list[AbstractCapability[AgentContext]] = []
        executable._agent.root_capability.apply(leaves.append)
        healing = [capability for capability in leaves if isinstance(capability, SelfHealingModelCapability)]
        assert len(healing) == 1
        assert healing[0].rules == ()
        result = await executable.run(
            "continue",
            bindings=RunBindings.embedded(),
            previous_state=HarnessState.new(message_history=_stale_reasoning_history()),
        )
        assert result.status == "failed"
        assert calls == [1]


async def test_explicit_self_healing_still_works_with_automatic_installation_disabled() -> None:
    model, calls = _recovering_function_model()
    executable = HarnessBuilder(self_healing_enabled=False).build(
        AgentSpec(), output_type=str, model=model, capabilities=(SelfHealingModelCapability(),)
    )
    result = await executable.run(
        "continue",
        previous_state=HarnessState.new(message_history=_stale_reasoning_history()),
    )
    assert result.output_or_raise() == "recovered"
    assert calls == [1, 2]


async def test_default_self_healing_preserves_an_already_wrapped_model() -> None:
    for model_source in ("concrete", "resolver"):
        for context_window in (None, 2_000):
            model, calls = _recovering_function_model()
            wrapped = SelfHealingModel(model, rules=())
            observed: list[tuple[int | None, float | None, bool]] = []
            executable = HarnessBuilder().build(
                HarnessAgentSpec(
                    model="logical:primary" if model_source == "resolver" else None,
                    model_characteristics=HarnessModelCharacteristics(context_window_tokens=context_window),
                ),
                output_type=str,
                model=wrapped if model_source == "concrete" else None,
                capabilities=(_ModelProfileObserver(observed),),
            )
            result = await executable.run(
                "continue",
                bindings=RunBindings.embedded(
                    model_resolver=RecordingModelResolver(wrapped) if model_source == "resolver" else None,
                ),
                previous_state=HarnessState.new(message_history=_stale_reasoning_history()),
            )
            assert result.status == "failed"
            assert calls == [1]
            assert observed[0][0] == context_window


async def test_default_self_healing_does_not_generalize_or_repeat_recovery() -> None:
    for exact_match in (False, True):
        calls: list[int] = []

        async def stream(
            messages: list[ModelMessage], info: AgentInfo, *, calls=calls, exact_match=exact_match
        ) -> AsyncIterator[str]:
            del messages, info
            calls.append(1)
            raise ModelHTTPError(
                status_code=404 if exact_match else 503,
                model_name="failing",
                body={"code": 5008, "message": "Item with id 'rs_old' not found."} if exact_match else "unavailable",
            )
            yield "unreachable"

        executable = HarnessBuilder().build(AgentSpec(), output_type=str, model=FunctionModel(stream_function=stream))
        result = await executable.run(
            "continue",
            previous_state=HarnessState.new(message_history=_stale_reasoning_history()),
        )
        assert result.status == "failed"
        assert len(calls) == (2 if exact_match else 1)


def test_self_healing_selection_applies_to_inline_child_definitions_and_validates_flag() -> None:
    for enabled in (False, True):
        executable = HarnessBuilder(self_healing_enabled=enabled).build(
            AgentSpec(),
            output_type=str,
            model=_recovering_function_model()[0],
            subagents=(
                SubagentDefinition(
                    name="child",
                    description="child",
                    agent=AgentDefinition(
                        agent=AgentSpec(),
                        output_type=str,
                        model=_recovering_function_model()[0],
                    ),
                ),
            ),
        )
        child = executable.subagents["child"].executable
        leaves: list[AbstractCapability[AgentContext]] = []
        child._agent.root_capability.apply(leaves.append)
        assert sum(isinstance(capability, SelfHealingModelCapability) for capability in leaves) == int(enabled)

    for invalid in (None, 0, 1, "false"):
        with pytest.raises(TypeError, match="self_healing_enabled must be a boolean"):
            HarnessBuilder(self_healing_enabled=invalid)


async def test_self_healing_default_is_shared_with_compaction_requests() -> None:
    for enabled in (False, True):
        calls: list[str] = []

        async def stream(messages: list[ModelMessage], info: AgentInfo, *, calls=calls) -> AsyncIterator[str]:
            del info
            is_compaction = any(
                isinstance(part, UserPromptPart) and isinstance(part.content, str) and "compact" in part.content.lower()
                for message in messages
                for part in message.parts
            )
            calls.append("compaction" if is_compaction else "primary")
            if len(calls) == 1:
                raise ModelHTTPError(
                    status_code=404,
                    model_name="failing",
                    body={"code": 5008, "message": "Item with id 'rs_old' not found."},
                )
            yield "summary" if is_compaction else "done"

        history = _stale_reasoning_history()
        history[-1].usage = RequestUsage(input_tokens=2100)
        executable = HarnessBuilder(self_healing_enabled=enabled).build(
            AgentSpec(),
            output_type=str,
            model=FunctionModel(stream_function=stream),
            capabilities=(CompactionCapability(CompactionPolicy(trigger_tokens=2000)),),
        )
        result = await executable.run("continue", previous_state=HarnessState.new(message_history=history))
        assert result.output_or_raise() == "done"
        # Compaction failure is best-effort; only the enabled path repairs and replays the nested request.
        assert calls == (["compaction", "compaction", "primary"] if enabled else ["compaction", "primary"])
        assert result.usage.requests == (3 if enabled else 2)


async def test_self_healing_retries_once_after_an_exact_history_repair() -> None:
    wrapped = FailingModel(
        ModelHTTPError(
            status_code=404,
            model_name="failing",
            body={"code": 5008, "message": "Item with id 'rs_old' not found."},
        )
    )
    model = SelfHealingModel(wrapped)
    history = _stale_reasoning_history()

    response = await model.request(history, None, ModelRequestParameters())

    assert response.parts == [TextPart(content="ok")]
    assert wrapped.calls == 2
    assert all(not isinstance(part, ThinkingPart) for message in history for part in message.parts)


async def test_self_healing_recovers_anthropic_thinking_signature_failures() -> None:
    for message in (
        "messages.1.content.0: thinking block has an invalid signature",
        "messages.1.content.0: `thinking` block signature is invalid",
        "messages.1.content.0: redacted_thinking block has an invalid signature",
    ):
        wrapped = FailingModel(
            ModelHTTPError(
                status_code=400,
                model_name="claude-fable-5-1",
                body={"error": {"message": message}},
            )
        )
        model = SelfHealingModel(wrapped)
        history = _stale_reasoning_history()

        response = await model.request(history, None, ModelRequestParameters())

        assert response.parts == [TextPart(content="ok")]
        assert wrapped.calls == 2
        assert all(not isinstance(part, ThinkingPart) for message in history for part in message.parts)


async def test_self_healing_clears_provider_native_ids_without_breaking_tool_pairing() -> None:
    error = ModelHTTPError(
        status_code=400,
        model_name="failing",
        body={
            "message": "Invalid 'input[12].id': 'msg_old'. Expected an ID that begins with 'fc'.",
        },
    )
    wrapped = FailingModel(error)
    model = SelfHealingModel(wrapped)
    call = ToolCallPart(
        tool_name="search",
        args={"query": "x"},
        tool_call_id="call-1",
        id="msg_old",
        provider_name="old-provider",
    )
    result = ToolReturnPart(tool_name="search", tool_call_id="call-1", content="found")
    history: list[ModelMessage] = [
        ModelResponse(
            parts=[ThinkingPart(content="reasoning", id="rs_old"), TextPart(content="answer"), call],
            provider_name="old-provider",
            provider_response_id="response-1",
            canonical_system="old-provider",
        ),
        ModelRequest(parts=[result]),
    ]

    await model.request(history, None, ModelRequestParameters())

    assert wrapped.calls == 2
    assert call.id is None
    assert call.provider_name is None
    assert call.tool_call_id == result.tool_call_id == "call-1"
    assert isinstance(history[0], ModelResponse)
    assert history[0].provider_response_id is None
    assert history[0].canonical_system is None
    assert all(not isinstance(part, ThinkingPart) for message in history for part in message.parts)


async def test_self_healing_replaces_inline_images_after_oversized_payload_rejection() -> None:
    error = ModelHTTPError(
        status_code=413,
        model_name="failing",
        body={"message": "payload too large"},
    )
    wrapped = FailingModel(error)
    model = SelfHealingModel(wrapped)
    history: list[ModelMessage] = [
        ModelRequest(
            parts=[
                ToolReturnPart(
                    tool_name="view",
                    tool_call_id="view-1",
                    content=[BinaryContent(data=b"image", media_type="image/png")],
                )
            ]
        )
    ]

    await model.request(history, None, ModelRequestParameters())

    assert wrapped.calls == 2
    tool_result = history[0].parts[0]
    assert isinstance(tool_result, ToolReturnPart)
    assert isinstance(tool_result.content[0], str)
    assert "image was removed" in tool_result.content[0]


async def test_image_recovery_marks_synthetic_user_content_as_hidden() -> None:
    for sequence in (False, True):
        wrapped = FailingModel(ModelHTTPError(status_code=413, model_name="failing", body="payload too large"))
        image = BinaryContent(data=b"image", media_type="image/png")
        part = UserPromptPart(content=["Actual user text", image] if sequence else [image])
        history: list[ModelMessage] = [ModelRequest(parts=[part])]

        await SelfHealingModel(wrapped).request(history, None, ModelRequestParameters())

        assert wrapped.calls == 2
        assert isinstance(part.content, list)
        reminder = part.content[-1]
        assert isinstance(reminder, TextContent)
        assert "image was removed" in reminder.content
        assert "View it again if you still need it." in reminder.content
        assert "smaller" not in reminder.content
        assert reminder.metadata == {"display": False, "source_id": "a13n.model.self-healing"}
        if sequence:
            assert part.content[0] == "Actual user text"


async def test_self_healing_propagates_unmatched_disabled_and_noop_failures_without_retry() -> None:
    image = BinaryContent(data=b"image", media_type="image/png")
    cases = (
        (
            ModelHTTPError(status_code=400, model_name="failing", body={"message": "request signature is invalid"}),
            None,
            _stale_reasoning_history(),
        ),
        (
            ModelHTTPError(
                status_code=404,
                model_name="failing",
                body={"code": 5008, "message": "Item with id 'rs_old' not found."},
            ),
            (),
            _stale_reasoning_history(),
        ),
        (
            ModelHTTPError(status_code=429, model_name="failing", body={"message": "rate limited"}),
            None,
            _stale_reasoning_history(),
        ),
        (
            ModelHTTPError(status_code=429, model_name="failing", body={"message": "quota exceeds account limit"}),
            None,
            [ModelRequest(parts=[ToolReturnPart(tool_name="view", tool_call_id="view-1", content=[image])])],
        ),
        (
            ModelHTTPError(
                status_code=400, model_name="failing", body={"message": "failed_precondition: billing is disabled"}
            ),
            None,
            [ModelRequest(parts=[ToolReturnPart(tool_name="view", tool_call_id="view-1", content=[image])])],
        ),
        (
            ModelHTTPError(
                status_code=404,
                model_name="failing",
                body={"code": 5008, "message": "Item with id 'rs_old' not found."},
            ),
            None,
            [ModelRequest(parts=[UserPromptPart(content="hello")])],
        ),
    )
    for error, rules, history in cases:
        wrapped = FailingModel(error)
        model = SelfHealingModel(wrapped) if rules is None else SelfHealingModel(wrapped, rules=rules)
        with pytest.raises(ModelHTTPError) as exc_info:
            await model.request(history, None, ModelRequestParameters())
        assert exc_info.value is error
        assert wrapped.calls == 1
        if isinstance(history[0], ModelRequest) and isinstance(history[0].parts[0], ToolReturnPart):
            assert history[0].parts[0].content == [image]


async def test_definition_cannot_add_a_second_model_resolver() -> None:
    async def resolver(context: ModelResolutionContext, model_id: str) -> None:
        del context, model_id
        return None

    with pytest.raises(DefinitionError) as exc_info:
        HarnessBuilder().build(
            AgentSpec(),
            output_type=str,
            model=FunctionModel(lambda messages, info: "unused"),
            capabilities=(ResolveModelId(resolver),),
        )

    assert exc_info.value.code == "capability_scope_invalid"


async def test_self_healing_retries_stream_establishment_once() -> None:
    calls = 0

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        nonlocal calls
        calls += 1
        if calls == 1:
            raise ModelHTTPError(
                status_code=404,
                model_name="failing",
                body={"code": 5008, "message": "Item with id 'rs_old' not found."},
            )
        yield "recovered"

    model = SelfHealingModel(FunctionModel(stream_function=stream))
    history = _stale_reasoning_history()

    async with model.request_stream(history, None, ModelRequestParameters()):
        pass

    assert calls == 2
    assert all(not isinstance(part, ThinkingPart) for message in history for part in message.parts)


async def test_run_model_resolver_retains_definition_error():
    from a13n_harness.errors import DefinitionError

    async def resolver(_context, _model_id):
        raise DefinitionError("The selected route cannot accept a media profile.", code="media_profile_unsupported")

    executable = HarnessBuilder().build(AgentSpec(model="logical:primary"), output_type=str)
    with pytest.raises(DefinitionError) as caught:
        await executable.run("hello", bindings=RunBindings.embedded(model_resolver=resolver))
    assert caught.value.code == "media_profile_unsupported"
