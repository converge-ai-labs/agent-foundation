from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import replace
from typing import Any, cast

import pytest
from a13n_harness import (
    AbstractHarnessPlugin,
    AgentContext,
    HarnessBuilder,
    HarnessEvent,
    HarnessExtensionEvent,
    HarnessRunResult,
    HarnessRunResultEvent,
    PluginError,
    PluginOrdering,
    PluginSource,
    RunBindings,
    RunCleanupError,
    RunError,
    SemanticRunInput,
)
from a13n_harness.environment import EnvironmentMount
from a13n_harness.environment.advanced import (
    BoundEnvironment,
    EnvironmentRuntime,
    create_empty_environment_runtime,
)
from a13n_harness.plugins import (
    PluginRunExchange,
    PluginRunNext,
)
from a13n_harness.usage import RunUsageSummary
from pydantic import ValidationError
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import AgentInfo, FunctionModel
from pydantic_ai.tools import RunContext

pytestmark = pytest.mark.anyio


class RecordingCapability(AbstractCapability[AgentContext]):
    def __init__(self, log: list[str]) -> None:
        self.id = "recording-capability"
        self.log = log

    async def before_run(self, ctx: RunContext[AgentContext]) -> None:
        assert ctx.deps.plugins.require("inner", RecordingPlugin).run_bound is True
        self.log.append("capability")


class RecordingPlugin(AbstractHarnessPlugin):
    def __init__(
        self,
        plugin_id: str,
        log: list[str],
        *,
        ordering: PluginOrdering | None = None,
        contribute_capability: bool = False,
        run_bound: bool = False,
    ) -> None:
        self._plugin_id = plugin_id
        self.log = log
        self.ordering = ordering or PluginOrdering()
        self.contribute_capability = contribute_capability
        self.run_bound = run_bound

    @property
    def plugin_id(self) -> str:
        return self._plugin_id

    def get_ordering(self) -> PluginOrdering:
        return self.ordering

    def for_agent(self) -> RecordingPlugin:
        self.log.append(f"agent:{self.plugin_id}")
        return self

    async def for_run(self, context: AgentContext) -> RecordingPlugin:
        self.log.append(f"run:{self.plugin_id}")
        with pytest.raises(PluginError, match="not available"):
            _ = context.plugins.ordered
        return RecordingPlugin(
            self.plugin_id,
            self.log,
            ordering=self.ordering,
            contribute_capability=self.contribute_capability,
            run_bound=True,
        )

    def get_capabilities(self):
        if self.contribute_capability:
            return (RecordingCapability(self.log),)
        return ()

    async def wrap_run(self, exchange: PluginRunExchange, call_next: PluginRunNext[Any]) -> HarnessRunResult[Any]:
        self.log.append(f"enter:{self.plugin_id}")
        try:
            result = await call_next(exchange)
            return (
                result.replace(output=f"{result.output}|{self.plugin_id}") if result.status == "completed" else result
            )
        finally:
            self.log.append(f"exit:{self.plugin_id}")


def _model(log: list[str]) -> FunctionModel:
    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del messages, info
        log.append("model")
        yield "output"

    return FunctionModel(stream_function=stream)


async def test_plugins_bind_order_wrap_and_contribute_capabilities() -> None:
    log: list[str] = []
    inner = RecordingPlugin("inner", log, contribute_capability=True)
    outer = RecordingPlugin("outer", log, ordering=PluginOrdering(wraps=("inner",)))
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=_model(log),
        plugins=(inner, outer),
    )

    result = await executable.run("hello", bindings=RunBindings.embedded())

    assert result.output == "output|inner|outer"
    assert log == [
        "agent:outer",
        "agent:inner",
        "run:outer",
        "run:inner",
        "enter:outer",
        "enter:inner",
        "capability",
        "model",
        "exit:inner",
        "exit:outer",
    ]


class ShortCircuitPlugin(AbstractHarnessPlugin):
    def __init__(self, calls: list[str]) -> None:
        self.calls = calls

    @property
    def plugin_id(self) -> str:
        return "short-circuit"

    async def wrap_run(self, exchange: PluginRunExchange, call_next: PluginRunNext[Any]) -> HarnessRunResult[Any]:
        del call_next
        self.calls.append("short-circuit")
        return HarnessRunResult(
            thread_id=exchange.context.thread_id,
            run_id=exchange.context.run_id,
            status="completed",
            output="cached",
            state=await exchange.export_current_state(),
            usage=RunUsageSummary(),
        )


async def test_plugin_can_short_circuit_without_starting_pydantic() -> None:
    calls: list[str] = []
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=_model(calls),
        plugins=(ShortCircuitPlugin(calls),),
    )

    async with executable.stream("hello", bindings=RunBindings.embedded()) as stream:
        items = [item async for item in stream]
    assert len(items) == 2
    assert isinstance(items[0], HarnessEvent)
    assert isinstance(items[0].event, HarnessExtensionEvent)
    assert items[0].event.payload == {"type": "run_started"}
    assert isinstance(items[1], HarnessRunResultEvent)
    result = items[1].result

    assert result.output == "cached"
    assert calls == ["short-circuit"]
    assert result.all_messages() == ()


class CleanupFailurePlugin(AbstractHarnessPlugin):
    @property
    def plugin_id(self) -> str:
        return "cleanup-failure"

    async def wrap_run(self, exchange: PluginRunExchange, call_next: PluginRunNext[Any]) -> HarnessRunResult[Any]:
        try:
            return await call_next(exchange)
        finally:
            raise RuntimeError("cleanup failed")


async def test_cleanup_failure_withholds_terminal_delivery_and_retains_outcome() -> None:
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=_model([]),
        plugins=(CleanupFailurePlugin(),),
    )

    with pytest.raises(RunCleanupError) as exc_info:
        await executable.run("hello", bindings=RunBindings.embedded())

    assert exc_info.value.outcome is not None
    assert exc_info.value.outcome.status == "completed"
    assert exc_info.value.outcome.output == "output"
    assert len(exc_info.value.causes) == 1
    assert isinstance(exc_info.value.causes[0], RuntimeError)


class InvalidOutputPlugin(AbstractHarnessPlugin):
    @property
    def plugin_id(self) -> str:
        return "invalid-output"

    async def wrap_run(self, exchange: PluginRunExchange, call_next: PluginRunNext[Any]) -> HarnessRunResult[Any]:
        result = await call_next(exchange)
        return result.replace(output=123)


class RaiseAfterResultPlugin(AbstractHarnessPlugin):
    @property
    def plugin_id(self) -> str:
        return "raise-after-result"

    async def wrap_run(self, exchange: PluginRunExchange, call_next: PluginRunNext[Any]) -> HarnessRunResult[Any]:
        await call_next(exchange)
        raise RuntimeError("outer plugin failed")


@pytest.mark.parametrize("plugin", [InvalidOutputPlugin(), RaiseAfterResultPlugin()])
async def test_invalid_or_failed_outer_result_retains_the_last_valid_inner_outcome(
    plugin: AbstractHarnessPlugin,
) -> None:
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=_model([]),
        plugins=(plugin,),
    )

    with pytest.raises(RunCleanupError) as exc_info:
        await executable.run("hello", bindings=RunBindings.embedded())

    assert exc_info.value.outcome is not None
    assert exc_info.value.outcome.status == "completed"
    assert exc_info.value.outcome.output == "output"
    assert len(exc_info.value.causes) == 1


class ReplaceResultPlugin(AbstractHarnessPlugin):
    @property
    def plugin_id(self) -> str:
        return "replace-result"

    async def wrap_run(self, exchange: PluginRunExchange, call_next: PluginRunNext[Any]) -> HarnessRunResult[Any]:
        result = await call_next(exchange)
        return result.replace(output=f"{result.output}|inner")


class EmitDuringBindingPlugin(AbstractHarnessPlugin):
    @property
    def plugin_id(self) -> str:
        return "emit-during-binding"

    async def for_run(self, context: AgentContext) -> EmitDuringBindingPlugin:
        for index in range(65):
            await context.events.emit(HarnessExtensionEvent(kind="diagnostic", payload={"index": index}))
        return self


def test_extension_events_redact_sensitive_content_and_reject_non_finite_numbers() -> None:
    event = HarnessExtensionEvent(
        kind="diagnostic",
        payload={
            "token": "plain-secret",
            "message": "request used Bearer abc.def",
            "nested": {"credential": "raw-value"},
            "input_tokens": 42,
        },
    )

    assert event.payload == {
        "token": "[REDACTED]",
        "message": "request used Bearer [REDACTED]",
        "nested": {"credential": "[REDACTED]"},
        "input_tokens": 42,
    }
    with pytest.raises(ValidationError):
        HarnessExtensionEvent(kind="diagnostic", payload={"value": float("inf")})


class ExchangeReplacementPlugin(AbstractHarnessPlugin):
    def __init__(self, replacement: str) -> None:
        self.replacement = replacement

    @property
    def plugin_id(self) -> str:
        return f"replace-{self.replacement}"

    async def wrap_run(self, exchange: PluginRunExchange, call_next: PluginRunNext[Any]) -> HarnessRunResult[Any]:
        if self.replacement == "context":
            exchange = replace(exchange, context=cast(AgentContext, object()))
        else:
            exchange = replace(exchange, input=SemanticRunInput(value=cast(Any, b"invalid")))
        return await call_next(exchange)


@pytest.mark.parametrize("replacement", ["context", "input"])
async def test_plugin_cannot_replace_trusted_context_or_bypass_input_normalization(replacement: str) -> None:
    model_calls: list[str] = []
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=_model(model_calls),
        plugins=(ExchangeReplacementPlugin(replacement),),
    )

    with pytest.raises(PluginError) as exc_info:
        await executable.run("hello", bindings=RunBindings.embedded())

    assert exc_info.value.code == f"plugin_{replacement}_{'replaced' if replacement == 'context' else 'invalid'}"
    assert model_calls == []


class CleanupTrackingPlugin(AbstractHarnessPlugin):
    def __init__(
        self,
        plugin_id: str,
        log: list[str],
        *,
        ordering: PluginOrdering | None = None,
        started: asyncio.Event | None = None,
        release: asyncio.Event | None = None,
    ) -> None:
        self._plugin_id = plugin_id
        self.log = log
        self.ordering = ordering or PluginOrdering()
        self.started = started
        self.release = release

    @property
    def plugin_id(self) -> str:
        return self._plugin_id

    def get_ordering(self) -> PluginOrdering:
        return self.ordering

    async def wrap_run(self, exchange: PluginRunExchange, call_next: PluginRunNext[Any]) -> HarnessRunResult[Any]:
        try:
            return await call_next(exchange)
        finally:
            self.log.append(f"start:{self.plugin_id}")
            if self.started is not None and self.release is not None:
                self.started.set()
                await self.release.wait()
            self.log.append(f"done:{self.plugin_id}")


class TaskAffineCleanupPlugin(AbstractHarnessPlugin):
    @property
    def plugin_id(self) -> str:
        return "task-affine-cleanup"

    async def wrap_run(self, exchange: PluginRunExchange, call_next: PluginRunNext[Any]) -> HarnessRunResult[Any]:
        owner_task = asyncio.current_task()
        try:
            return await call_next(exchange)
        finally:
            assert asyncio.current_task() is owner_task


class TaskAffineEnvironment(EnvironmentRuntime):
    def __init__(self) -> None:
        self.delegate = create_empty_environment_runtime()
        self.closed = asyncio.Event()

    async def wait_until_active(self) -> None:
        await self.delegate.wait_until_active()

    async def mount(
        self,
        name: str,
        mount: EnvironmentMount,
        *,
        make_default: bool = False,
    ):
        return await self.delegate.mount(name, mount, make_default=make_default)

    async def replace(self, name: str, mount: EnvironmentMount):
        return await self.delegate.replace(name, mount)

    async def unmount(self, name: str):
        return await self.delegate.unmount(name)

    async def set_default(self, name: str | None):
        return await self.delegate.set_default(name)

    async def _activate(self) -> None:
        await self.delegate._activate()

    def _begin_close(self) -> None:
        self.delegate._begin_close()

    @asynccontextmanager
    async def bind(
        self,
        *,
        thread_id: str,
        run_id: str,
        instance,
        host_refs,
    ) -> AsyncGenerator[BoundEnvironment]:
        owner_task = asyncio.current_task()
        async with self.delegate.bind(
            thread_id=thread_id,
            run_id=run_id,
            instance=instance,
            host_refs=host_refs,
        ) as environment:
            try:
                yield environment
            finally:
                assert asyncio.current_task() is owner_task
                self.closed.set()


class FailingLifecycleEnvironment(TaskAffineEnvironment):
    def __init__(self) -> None:
        super().__init__()
        self.fail = asyncio.Event()

    @asynccontextmanager
    async def bind(
        self,
        *,
        thread_id: str,
        run_id: str,
        instance,
        host_refs,
    ) -> AsyncGenerator[BoundEnvironment]:
        async with self.delegate.bind(
            thread_id=thread_id,
            run_id=run_id,
            instance=instance,
            host_refs=host_refs,
        ) as environment:
            async with asyncio.TaskGroup() as tasks:

                async def fail_lifecycle() -> None:
                    await self.fail.wait()
                    raise RuntimeError("environment lifecycle failed")

                tasks.create_task(fail_lifecycle())
                yield environment


class SuppressingCancellationPlugin(AbstractHarnessPlugin):
    def __init__(self, cleanup_started: asyncio.Event) -> None:
        self.cleanup_started = cleanup_started

    @property
    def plugin_id(self) -> str:
        return "suppressing-cancellation"

    async def wrap_run(self, exchange: PluginRunExchange, call_next: PluginRunNext[Any]) -> HarnessRunResult[Any]:
        try:
            return await call_next(exchange)
        finally:
            self.cleanup_started.set()
            try:
                await asyncio.Event().wait()
            except asyncio.CancelledError:
                pass


async def test_cleanup_cannot_suppress_external_cancellation() -> None:
    cleanup_started = asyncio.Event()
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=_model([]),
        plugins=(SuppressingCancellationPlugin(cleanup_started),),
    )
    stream = executable.stream("hello", bindings=RunBindings.embedded())
    await stream.__aenter__()
    first = await stream.__anext__()
    assert isinstance(first, HarnessEvent)
    # Establish middleware entry before testing its cleanup.
    await stream.__anext__()

    close_task = asyncio.create_task(stream.__aexit__(None, None, None))
    await asyncio.wait_for(cleanup_started.wait(), timeout=2)
    close_task.cancel()

    with pytest.raises(asyncio.CancelledError):
        await close_task


class FailingTrackingEnvironment(TaskAffineEnvironment):
    def __init__(self, log: list[str]) -> None:
        super().__init__()
        self.log = log

    @asynccontextmanager
    async def bind(
        self,
        *,
        thread_id: str,
        run_id: str,
        instance,
        host_refs,
    ) -> AsyncGenerator[BoundEnvironment]:
        async with self.delegate.bind(
            thread_id=thread_id,
            run_id=run_id,
            instance=instance,
            host_refs=host_refs,
        ) as environment:
            try:
                yield environment
            finally:
                self.log.append("environment")
                raise RuntimeError("environment cleanup failed")


def test_plugin_ordering_rejects_unknown_references_and_cycles() -> None:
    model = _model([])
    with pytest.raises(PluginError, match="unknown plugin"):
        HarnessBuilder().build(
            AgentSpec(),
            output_type=str,
            model=model,
            plugins=(RecordingPlugin("one", [], ordering=PluginOrdering(wraps=("missing",))),),
        )

    with pytest.raises(PluginError, match="cycle"):
        HarnessBuilder().build(
            AgentSpec(),
            output_type=str,
            model=model,
            plugins=(
                RecordingPlugin("one", [], ordering=PluginOrdering(wraps=("two",))),
                RecordingPlugin("two", [], ordering=PluginOrdering(wraps=("one",))),
            ),
        )


async def test_plugin_cannot_emit_reserved_run_start() -> None:
    observed: list[HarnessEvent] = []

    class EmitPlugin(AbstractHarnessPlugin):
        @property
        def plugin_id(self) -> str:
            return "emit"

        async def wrap_run(self, exchange: PluginRunExchange, call_next: PluginRunNext[Any]) -> HarnessRunResult[Any]:
            await exchange.context.events.emit(HarnessExtensionEvent(kind="lifecycle", payload={"type": "run_started"}))
            return await call_next(exchange)

    executable = HarnessBuilder().build(AgentSpec(), output_type=str, model=_model([]), plugins=(EmitPlugin(),))
    with pytest.raises(RunError) as error:
        await executable.run("hello", bindings=RunBindings.embedded(producer_observer=observed.append))
    assert error.value.code == "event_invalid"
    starts = [
        item
        for item in observed
        if isinstance(item.event, HarnessExtensionEvent)
        and item.event.kind == "lifecycle"
        and item.event.payload.get("type") == "run_started"
    ]
    assert len(starts) == 1


async def test_selection_gates_all_hooks_and_shares_only_run_local_values() -> None:
    from a13n_harness.plugins import PluginActivation

    log: list[str] = []
    contexts: list[AgentContext] = []

    class DisabledPlugin(RecordingPlugin):
        def get_ordering(self) -> PluginOrdering:
            raise AssertionError("Disabled plugin must not participate in composition")

    class PeerPlugin(RecordingPlugin):
        async def for_run(self, context: AgentContext) -> PeerPlugin:
            assert context.plugins.activation == PluginActivation(
                enabled_ids=frozenset({"writer", "reader"}),
                disabled_ids=frozenset({"direct-disabled", "lazy-disabled"}),
            )
            with pytest.raises(PluginError, match="not available"):
                context.plugins.get("writer")
            if self.plugin_id == "writer":
                assert context.plugins.shared.read("example.peer", list) is None
                context.plugins.shared.write("example.peer", [context.run_id])
                contexts.append(context)
            else:
                assert context.plugins.shared.read("example.peer", list) == [context.run_id]
                with pytest.raises(PluginError) as error:
                    context.plugins.shared.read("example.peer", str)
                assert error.value.code == "plugin_shared_state_type_mismatch"
            return self

    def forbidden_factory() -> AbstractHarnessPlugin:
        raise AssertionError("Disabled source must not be constructed")

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=_model(log),
        plugins=(
            PluginSource.from_plugin(DisabledPlugin("direct-disabled", log), enabled=False),
            PluginSource("lazy-disabled", forbidden_factory, enabled=False),
            PeerPlugin("writer", log),
            PeerPlugin("reader", log),
        ),
    )
    first, second = await asyncio.gather(executable.run("first"), executable.run("second"))
    assert first.status == second.status == "completed"
    assert not any("disabled" in entry for entry in log)
    assert len(contexts) == 2
    assert contexts[0].plugins.shared is not contexts[1].plugins.shared
    assert all(context.plugins.get("direct-disabled") is None for context in contexts)
    assert all(context.plugins.require("writer", PeerPlugin).plugin_id == "writer" for context in contexts)
    assert first.state is not None
    assert "example.peer" not in first.state.agent_context_state.entries


def test_enabled_dependency_on_disabled_plugin_fails_before_binding() -> None:
    log: list[str] = []
    with pytest.raises(PluginError) as error:
        HarnessBuilder().build(
            AgentSpec(model="test"),
            output_type=str,
            plugins=(
                RecordingPlugin("dependent", log, ordering=PluginOrdering(requires=("disabled",))),
                PluginSource("disabled", lambda: RecordingPlugin("disabled", log), enabled=False),
            ),
        )
    assert error.value.code == "plugin_order_unknown_reference"
    assert log == []
