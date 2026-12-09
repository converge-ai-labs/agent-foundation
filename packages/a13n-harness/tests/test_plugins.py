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
    StateError,
)
from a13n_harness._run_stream import HarnessRunStream
from a13n_harness.environment import EnvironmentError, EnvironmentMount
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


async def test_prestart_cancellation_respects_middleware_state_omission() -> None:
    candidates: list[HarnessRunResult[Any]] = []

    class OmitStatePlugin(AbstractHarnessPlugin):
        @property
        def plugin_id(self) -> str:
            return "omit-state"

        async def wrap_run(self, exchange: PluginRunExchange, call_next: PluginRunNext[Any]) -> HarnessRunResult[Any]:
            result = await call_next(exchange)
            candidates.append(result)
            return result.replace(state=None)

    executable = HarnessBuilder().build(AgentSpec(), output_type=str, model=_model([]), plugins=(OmitStatePlugin(),))
    async with executable.stream("cancel before model work") as stream:
        stream.cancel()
        async for _ in stream:
            pass
    assert len(candidates) == 1
    assert candidates[0].state is not None
    assert stream.result is not None and stream.result.state is None
    with pytest.raises(StateError, match="No complete shutdown checkpoint"):
        await stream.export_state()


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


@pytest.mark.parametrize("replace_inner", [False, True])
async def test_plugins_reuse_the_accepted_result_across_passthrough_boundaries(
    monkeypatch: pytest.MonkeyPatch, replace_inner: bool
) -> None:
    passed_through: list[HarnessRunResult[Any]] = []
    validated_candidates: list[HarnessRunResult[Any]] = []
    copied_candidates: list[HarnessRunResult[Any]] = []
    validate = HarnessRunStream._validate_result_candidate
    copy = HarnessRunResult.replace

    def record_validation(self, candidate):
        validated_candidates.append(candidate)
        return validate(self, candidate)

    def record_copy(self, **changes):
        copied_candidates.append(self)
        return copy(self, **changes)

    monkeypatch.setattr(HarnessRunStream, "_validate_result_candidate", record_validation)
    monkeypatch.setattr(HarnessRunResult, "replace", record_copy)

    class PassthroughPlugin(AbstractHarnessPlugin):
        def __init__(self, plugin_id: str) -> None:
            self._plugin_id = plugin_id

        @property
        def plugin_id(self) -> str:
            return self._plugin_id

        async def wrap_run(self, exchange: PluginRunExchange, call_next: PluginRunNext[Any]) -> HarnessRunResult[Any]:
            result = await call_next(exchange)
            result.usage.details["plugin_local"] = 123
            passed_through.append(result)
            return result

    wrappers = (PassthroughPlugin("outer"), PassthroughPlugin("inner"))
    plugins = (*wrappers, ReplaceResultPlugin()) if replace_inner else wrappers
    executable = HarnessBuilder().build(AgentSpec(), output_type=str, model=_model([]), plugins=plugins)
    result = await executable.run("hello")

    assert len(passed_through) == 2 and passed_through[0] is passed_through[1]
    assert "plugin_local" not in result.usage.details
    assert result.output == ("output|inner" if replace_inner else "output")
    # Native acceptance and terminal attribution each validate/copy independently.
    # The explicit replacement adds one copy to create it and one to validate it.
    assert len(validated_candidates) == (3 if replace_inner else 2)
    assert len(copied_candidates) == (6 if replace_inner else 4)


@pytest.mark.parametrize("outer", [InvalidOutputPlugin(), RaiseAfterResultPlugin()])
async def test_outer_failure_retains_the_valid_replacement_from_the_inner_plugin_boundary(
    outer: AbstractHarnessPlugin,
) -> None:
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=_model([]),
        plugins=(outer, ReplaceResultPlugin()),
    )

    with pytest.raises(RunCleanupError) as exc_info:
        await executable.run("hello", bindings=RunBindings.embedded())

    assert exc_info.value.outcome is not None
    assert exc_info.value.outcome.output == "output|inner"


class EmitDuringBindingPlugin(AbstractHarnessPlugin):
    @property
    def plugin_id(self) -> str:
        return "emit-during-binding"

    async def for_run(self, context: AgentContext) -> EmitDuringBindingPlugin:
        for index in range(65):
            await context.events.emit(HarnessExtensionEvent(kind="diagnostic", payload={"index": index}))
        return self


async def test_pre_start_event_overflow_fails_without_waiting_for_a_consumer() -> None:
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=_model([]),
        plugins=(EmitDuringBindingPlugin(),),
    )

    with pytest.raises(RunError) as exc_info:
        await asyncio.wait_for(
            executable.run("hello", bindings=RunBindings.embedded()),
            timeout=1,
        )

    assert exc_info.value.code == "event_buffer_full"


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


async def test_normal_cleanup_stays_in_the_task_that_entered_the_plugin_iterator() -> None:
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=_model([]),
        plugins=(TaskAffineCleanupPlugin(),),
    )

    async with executable.stream("hello", bindings=RunBindings.embedded()) as stream:
        first = await stream.__anext__()
        assert isinstance(first, HarnessEvent)
        # The reserved start precedes middleware entry; consume a body event.
        await stream.__anext__()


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


async def test_terminal_cleanup_exits_environment_scope_in_its_entering_task() -> None:
    environment = TaskAffineEnvironment()
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=_model([]),
    )

    result = await executable.run("hello", bindings=RunBindings.embedded(environment=environment))

    assert result.output_or_raise() == "output"
    assert environment.closed.is_set()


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


async def test_environment_owner_failure_interrupts_the_logical_run() -> None:
    environment = FailingLifecycleEnvironment()
    model_started = asyncio.Event()

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del messages, info
        model_started.set()
        await asyncio.Event().wait()
        yield "unreachable"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
    )
    run_task = asyncio.create_task(executable.run("hello", bindings=RunBindings.embedded(environment=environment)))
    await model_started.wait()
    environment.fail.set()

    with pytest.raises(BaseExceptionGroup) as exc_info:
        await asyncio.wait_for(run_task, timeout=2)

    assert exc_info.value.subgroup(RuntimeError) is not None
    assert "environment lifecycle failed" in repr(exc_info.value)


async def test_model_stream_stays_in_one_owner_task() -> None:
    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del messages, info
        owner_task = asyncio.current_task()
        try:
            yield "output"
        finally:
            assert asyncio.current_task() is owner_task

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
    )

    result = await executable.run("hello", bindings=RunBindings.embedded())

    assert result.output_or_raise() == "output"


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


async def test_cancellation_during_terminal_pump_cleanup_stays_primary() -> None:
    cleanup_started = asyncio.Event()
    release_cleanup = asyncio.Event()
    plugin = CleanupTrackingPlugin(
        "terminal-cleanup",
        [],
        started=cleanup_started,
        release=release_cleanup,
    )
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=_model([]),
        plugins=(plugin,),
    )

    run_task = asyncio.create_task(executable.run("hello", bindings=RunBindings.embedded()))
    await asyncio.wait_for(cleanup_started.wait(), timeout=2)
    run_task.cancel()
    release_cleanup.set()

    with pytest.raises(asyncio.CancelledError):
        await run_task


async def test_repeated_cancellation_while_draining_queue_reader_still_stops_response_pump() -> None:
    model_started = asyncio.Event()
    model_closed = asyncio.Event()

    async def model_stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del messages, info
        try:
            model_started.set()
            await asyncio.Event().wait()
            yield "unreachable"
        finally:
            model_closed.set()

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=model_stream),
    )
    stream = executable.stream("hello", bindings=RunBindings.embedded())

    async def consume() -> None:
        async with stream:
            async for _ in stream:
                pass

    consumer = asyncio.create_task(consume())
    await asyncio.wait_for(model_started.wait(), timeout=2)
    async with asyncio.timeout(2):
        while True:
            reader = stream._event_next_task
            if reader is not None and not reader.done() and stream._emitter.empty():
                break
            await asyncio.sleep(0)
    pump = stream._execution_task
    assert reader is not None
    assert pump is not None
    # Inject another cancellation exactly while cleanup is draining its queue reader.
    reader.add_done_callback(lambda _: consumer.cancel())
    consumer.cancel()
    try:
        with pytest.raises(asyncio.CancelledError):
            await asyncio.wait_for(consumer, timeout=2)
        assert pump.done()
        assert model_closed.is_set()
        assert stream._execution_task is None
    finally:
        if not pump.done():
            pump.cancel()
        await asyncio.gather(pump, return_exceptions=True)


async def test_early_close_installs_mount_mutation_fence_before_plugin_cleanup() -> None:
    cleanup_started = asyncio.Event()
    release_cleanup = asyncio.Event()
    plugin = CleanupTrackingPlugin(
        "early-close-cleanup",
        [],
        started=cleanup_started,
        release=release_cleanup,
    )
    environment = create_empty_environment_runtime()
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=_model([]),
        plugins=(plugin,),
    )
    stream = executable.stream("hello", bindings=RunBindings.embedded(environment=environment))
    await stream.__aenter__()
    first = await stream.__anext__()
    assert isinstance(first, HarnessEvent)
    # Establish middleware entry before testing its cleanup.
    await stream.__anext__()

    close_task = asyncio.create_task(stream.__aexit__(None, None, None))
    await asyncio.wait_for(cleanup_started.wait(), timeout=2)
    with pytest.raises(EnvironmentError) as exc_info:
        await environment.set_default(None)
    assert exc_info.value.code == "run_not_active"
    release_cleanup.set()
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


async def test_repeated_external_cancellation_attempts_remaining_cleanup_and_stays_primary() -> None:
    log: list[str] = []
    cleanup_started = asyncio.Event()
    release_cleanup = asyncio.Event()
    inner = CleanupTrackingPlugin(
        "cleanup-inner",
        log,
        started=cleanup_started,
        release=release_cleanup,
    )
    outer = CleanupTrackingPlugin(
        "cleanup-outer",
        log,
        ordering=PluginOrdering(wraps=("cleanup-inner",)),
    )
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=_model([]),
        plugins=(inner, outer),
    )
    stream = executable.stream(
        "hello",
        bindings=RunBindings.embedded(environment=FailingTrackingEnvironment(log)),
    )
    await stream.__aenter__()
    first = await stream.__anext__()
    assert isinstance(first, HarnessEvent)
    # Establish middleware entry before testing its cleanup.
    await stream.__anext__()

    close_task = asyncio.create_task(stream.__aexit__(None, None, None))
    await asyncio.wait_for(cleanup_started.wait(), timeout=2)
    close_task.cancel()
    release_cleanup.set()

    with pytest.raises(asyncio.CancelledError) as exc_info:
        await close_task

    assert log == [
        "start:cleanup-inner",
        "start:cleanup-outer",
        "done:cleanup-outer",
        "environment",
    ]
    assert any("environment cleanup failed" in note for note in (exc_info.value.__notes__ or []))


def test_plugin_ordering_rejects_invalid_position() -> None:
    with pytest.raises(ValueError, match="position"):
        PluginOrdering(position=cast(Any, "middle"))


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


@pytest.mark.parametrize("phase", ["before", "after", "short_circuit"])
async def test_plugin_burst_events_are_observed_and_delivered_once(phase: str) -> None:
    observed: list[HarnessEvent] = []

    class BurstPlugin(AbstractHarnessPlugin):
        @property
        def plugin_id(self) -> str:
            return "burst"

        async def wrap_run(self, exchange: PluginRunExchange, call_next: PluginRunNext[Any]) -> HarnessRunResult[Any]:
            result = await call_next(exchange) if phase == "after" else None
            for index in range(130):
                await exchange.context.events.emit(HarnessExtensionEvent(kind="diagnostic", payload={"index": index}))
            if phase == "before":
                return await call_next(exchange)
            if result is not None:
                return result
            return HarnessRunResult(
                thread_id=exchange.context.thread_id,
                run_id=exchange.context.run_id,
                status="completed",
                output="cached",
                state=await exchange.export_current_state(),
                usage=RunUsageSummary(),
            )

    executable = HarnessBuilder().build(AgentSpec(), output_type=str, model=_model([]), plugins=(BurstPlugin(),))
    async with asyncio.timeout(3):
        async with executable.stream(
            "hello", bindings=RunBindings.embedded(producer_observer=observed.append)
        ) as stream:
            items = [item async for item in stream]

    def indices(events):
        return [
            item.event.payload["index"]
            for item in events
            if isinstance(item, HarnessEvent)
            and isinstance(item.event, HarnessExtensionEvent)
            and item.event.kind == "diagnostic"
        ]

    assert indices(observed) == indices(items) == list(range(130))
    assert [item.sequence for item in items] == list(range(len(items)))
    assert isinstance(items[-1], HarnessRunResultEvent)


async def test_plugin_emission_keeps_backpressure_and_early_close_wakes_producer() -> None:
    blocked = asyncio.Event()
    closed = asyncio.Event()
    accepted: list[int] = []

    class BurstPlugin(AbstractHarnessPlugin):
        @property
        def plugin_id(self) -> str:
            return "burst"

        async def wrap_run(self, exchange: PluginRunExchange, call_next: PluginRunNext[Any]) -> HarnessRunResult[Any]:
            try:
                for index in range(130):
                    if index == 64:
                        blocked.set()
                    await exchange.context.events.emit(
                        HarnessExtensionEvent(kind="diagnostic", payload={"index": index})
                    )
                    accepted.append(index)
                return await call_next(exchange)
            finally:
                closed.set()

    executable = HarnessBuilder().build(AgentSpec(), output_type=str, model=_model([]), plugins=(BurstPlugin(),))
    async with asyncio.timeout(3):
        async with executable.stream("hello") as stream:
            await stream.__anext__()  # Start execution, but do not consume its events.
            await blocked.wait()
            assert accepted == list(range(64))
    assert closed.is_set()


async def test_plugin_continuation_is_one_shot() -> None:
    class TwicePlugin(AbstractHarnessPlugin):
        @property
        def plugin_id(self) -> str:
            return "twice"

        async def wrap_run(self, exchange: PluginRunExchange, call_next: PluginRunNext[Any]) -> HarnessRunResult[Any]:
            result = await call_next(exchange)
            with pytest.raises(PluginError) as error:
                await call_next(exchange)
            assert error.value.code == "plugin_next_reused"
            return result

    executable = HarnessBuilder().build(AgentSpec(), output_type=str, model=_model([]), plugins=(TwicePlugin(),))
    assert (await executable.run("hello")).output == "output"


@pytest.mark.parametrize("invalid", [False, True])
async def test_plugin_emissions_are_revalidated_before_producer_observation(invalid: bool) -> None:
    observed: list[HarnessEvent] = []

    class EmitPlugin(AbstractHarnessPlugin):
        @property
        def plugin_id(self) -> str:
            return "emit"

        async def wrap_run(self, exchange: PluginRunExchange, call_next: PluginRunNext[Any]) -> HarnessRunResult[Any]:
            event = HarnessExtensionEvent(kind="diagnostic", payload={})
            payload = {"value": float("inf")} if invalid else {"token": "plain-secret"}
            await exchange.context.events.emit(event.model_copy(update={"payload": payload}))
            return await call_next(exchange)

    executable = HarnessBuilder().build(AgentSpec(), output_type=str, model=_model([]), plugins=(EmitPlugin(),))
    if invalid:
        with pytest.raises(RunError) as error:
            await executable.run("hello", bindings=RunBindings.embedded(producer_observer=observed.append))
        assert error.value.code == "event_invalid"
    else:
        await executable.run("hello", bindings=RunBindings.embedded(producer_observer=observed.append))
    diagnostics = [
        item.event
        for item in observed
        if isinstance(item.event, HarnessExtensionEvent) and item.event.kind == "diagnostic"
    ]
    assert [event.payload for event in diagnostics] == ([] if invalid else [{"token": "[REDACTED]"}])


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
