from __future__ import annotations

from collections.abc import AsyncIterator
from uuid import UUID

import a13n_harness.builder as builder_module
import pytest
from a13n_harness import (
    AgentDefinition,
    AgentSpec,
    DefinitionError,
    HarnessBuilder,
    HarnessState,
    RunBindings,
    SubagentDefinition,
)
from a13n_harness.model_affinity import derive_model_affinity_id
from a13n_harness.models import (
    MODEL_REQUEST_OPENAI_PROMPT_CACHE_KEY_ENABLED_ENV,
)
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models import Model, ModelResolutionContext
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.models.wrapper import WrapperModel
from pydantic_ai.settings import ModelSettings

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize(
    ("thread_id", "expected"),
    [
        ("thread-example", "c9b5a8bc-0a44-5dc0-836d-6f0af4c8e71d"),
        ("thread a/b\r\n\u4f1a\u8bdd", "3ec0222d-0e01-5754-a45f-c5a2bde6e6de"),
        ("c9b5a8bc-0a44-5dc0-836d-6f0af4c8e71d", "151e4eb1-13ab-5a6b-a7ab-8930dd4cc9d5"),
    ],
)
def test_affinity_id_has_stable_uuid_v5_wire_format(thread_id: str, expected: str) -> None:
    actual = derive_model_affinity_id(thread_id)
    assert actual == expected == derive_model_affinity_id(thread_id)
    assert len(actual) == 36
    assert str(UUID(actual)) == actual
    assert UUID(actual).version == 5
    assert actual != thread_id


@pytest.mark.parametrize(
    ("model_name", "expected"),
    [("openai/gpt-5", True), ("gpt-oss-120b", False)],
)
async def test_cache_key_uses_final_model_name(
    monkeypatch: pytest.MonkeyPatch, model_name: str, expected: bool
) -> None:
    await _assert_cache_key(monkeypatch, model_name, expected, "concrete")


async def _assert_cache_key(monkeypatch: pytest.MonkeyPatch, model_name: str, expected: bool, selection: str) -> None:
    """The model name that decides the cache key is the one the run finally executes."""
    seen: list[ModelSettings | None] = []

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        seen.append(info.model_settings)
        yield "ok"

    model = WrapperModel(FunctionModel(stream_function=stream, model_name=model_name))

    async def resolve(context: ModelResolutionContext, model_id: str) -> Model:
        assert model_id == "logical:primary"
        return model

    def infer(model_id: object, **kwargs: object) -> Model:
        assert model_id == "logical:primary"
        return model

    monkeypatch.setattr(builder_module, "infer_model", infer)
    executable = HarnessBuilder().build(
        AgentSpec(model=None if selection == "concrete" else "logical:primary"),
        model=model if selection == "concrete" else None,
        output_type=str,
    )
    result = await executable.run(
        "hello", bindings=RunBindings.embedded(model_resolver=resolve if selection == "resolved" else None)
    )
    assert result.output_or_raise() == "ok"
    assert result.state is not None
    settings = ModelSettings()
    if expected:
        settings["openai_prompt_cache_key"] = derive_model_affinity_id(result.state.thread_id)
    assert seen == [settings or None]


# Both on merges both patches; both off takes the early return. Mixed values add no branch.
@pytest.mark.parametrize(("session_enabled", "cache_enabled"), [(True, True)])
async def test_builder_overrides_environment_for_parent_and_child(
    monkeypatch: pytest.MonkeyPatch, session_enabled: bool, cache_enabled: bool
) -> None:
    # Explicit values must not even parse the corresponding ambient value.
    monkeypatch.setenv("A13N_HARNESS_MODEL_REQUEST_X_SESSION_ID_ENABLED", "invalid")
    monkeypatch.setenv(MODEL_REQUEST_OPENAI_PROMPT_CACHE_KEY_ENABLED_ENV, "invalid")
    seen: list[ModelSettings | None] = []

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        seen.append(info.model_settings)
        yield "ok"

    model = FunctionModel(stream_function=stream, model_name="gpt-5")
    builder = HarnessBuilder(
        session_affinity_header="x-session-id" if session_enabled else None,
        openai_prompt_cache_key_enabled=cache_enabled,
    )
    monkeypatch.setenv("A13N_HARNESS_MODEL_REQUEST_X_SESSION_ID_ENABLED", str(not session_enabled))
    monkeypatch.setenv(MODEL_REQUEST_OPENAI_PROMPT_CACHE_KEY_ENABLED_ENV, str(not cache_enabled))
    executable = builder.build(
        AgentSpec(),
        model=model,
        output_type=str,
        subagents=(
            SubagentDefinition(
                name="child",
                description="Child",
                agent=AgentDefinition(agent=AgentSpec(), model=model, output_type=str),
            ),
        ),
    )
    for agent in (executable, executable.subagents["child"].executable):
        result = await agent.run("hello", bindings=RunBindings.embedded())
        assert result.output_or_raise() == "ok"
        assert result.state is not None
        expected = ModelSettings()
        if session_enabled:
            expected["extra_headers"] = {"x-session-id": derive_model_affinity_id(result.state.thread_id)}
        if cache_enabled:
            expected["openai_prompt_cache_key"] = derive_model_affinity_id(result.state.thread_id)
        assert seen[-1] == (expected or None)


async def test_gpt_cache_affinity_survives_continuation_and_changes_on_fork() -> None:
    seen: list[ModelSettings | None] = []

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        seen.append(info.model_settings)
        yield "ok"

    def build():
        return HarnessBuilder(session_affinity_header="x-session-id").build(
            AgentSpec(), model=FunctionModel(stream_function=stream, model_name="gpt-5-codex"), output_type=str
        )

    executable = build()
    state = HarnessState.new(thread_id="thr_hostroot")
    first = await executable.run("hello", bindings=RunBindings.embedded(), previous_state=state)
    assert first.state is not None
    restored = HarnessState.model_validate_json(first.state.model_dump_json())
    second = await build().run("continue", bindings=RunBindings.embedded(), previous_state=restored)
    fork = await executable.run("branch", bindings=RunBindings.embedded(), previous_state=first.state.fork())
    assert second.state is not None and fork.state is not None
    assert first.output_or_raise() == second.output_or_raise() == fork.output_or_raise() == "ok"
    assert first.state.thread_id == second.state.thread_id == state.thread_id
    assert fork.state.thread_id != state.thread_id
    assert all(
        settings["extra_headers"]["x-session-id"] == settings["openai_prompt_cache_key"]
        for settings in seen
        if settings
    )
    assert [settings["openai_prompt_cache_key"] for settings in seen if settings] == [
        derive_model_affinity_id(first.state.thread_id),
        derive_model_affinity_id(second.state.thread_id),
        derive_model_affinity_id(fork.state.thread_id),
    ]


@pytest.mark.parametrize("header", ["X-Custom-Affinity"])
async def test_opt_in_affinity_is_thread_scoped_across_continuation_child_and_fork(header) -> None:
    seen = []

    async def stream(messages, info):
        seen.append(dict(info.model_settings or {}))
        yield "ok"

    model = FunctionModel(stream_function=stream, model_name="example-model")
    executable = HarnessBuilder(session_affinity_header=header).build(
        AgentSpec(),
        model=model,
        output_type=str,
        subagents=(
            SubagentDefinition(
                name="child",
                description="Child",
                agent=AgentDefinition(agent=AgentSpec(), model=model, output_type=str),
            ),
        ),
    )
    first = await executable.run("hello", bindings=RunBindings.embedded())
    assert first.state is not None
    restored = HarnessState.model_validate_json(first.state.model_dump_json())
    second = await executable.run("continue", bindings=RunBindings.embedded(), previous_state=restored)
    fork = await executable.run("fork", bindings=RunBindings.embedded(), previous_state=first.state.fork())
    child = await executable.subagents["child"].executable.run("child", bindings=RunBindings.embedded())
    states = [first.state, second.state, fork.state, child.state]
    ids = [state.thread_id for state in states if state is not None]
    assert len(ids) == 4 and ids[0] == ids[1] and len(set(ids)) == 3
    assert seen == [
        ({"extra_headers": {header.lower(): derive_model_affinity_id(thread_id)}} if header else {})
        for thread_id in ids
    ]


@pytest.mark.parametrize("header", ["bad\r\nheader", "a" * 129, "authorization", "Host", 1])
def test_affinity_header_rejects_invalid_or_owned_names(header) -> None:
    with pytest.raises(DefinitionError):
        HarnessBuilder(session_affinity_header=header)
