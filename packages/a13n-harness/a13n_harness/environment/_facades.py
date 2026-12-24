"""Operation dispatch against one captured mount publication."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncGenerator, Mapping
from contextlib import AsyncExitStack, aclosing, asynccontextmanager
from functools import cached_property
from typing import TYPE_CHECKING, Any

from a13n_harness.environment.commands import (
    BoundProcessHandle,
    CommandRequest,
    PortObservation,
    PortTarget,
    ProcessControlResult,
    ProcessDiscovery,
    ProcessIdentity,
    ProcessInfo,
    ProcessReadOutputResult,
    ProcessSignalResult,
    ProcessStartResult,
    ProcessWriteStdinResult,
    ShellExecResult,
)
from a13n_harness.environment.computer import (
    COMPUTER_INPUT_ACTIONS,
    ComputerActionResult,
    ComputerCall,
    ComputerClick,
    ComputerClipboard,
    ComputerClipboardWriteResult,
    ComputerDescription,
    ComputerDispatchCheck,
    ComputerDrag,
    ComputerInput,
    ComputerMove,
    ComputerObservation,
    ComputerRegion,
    ComputerScreenFrame,
    ComputerScreenshot,
    ComputerScreenStream,
    ComputerScroll,
    ComputerZoom,
    ProviderComputerScreenOperations,
)
from a13n_harness.environment.models import (
    DEFAULT_ENVIRONMENT_OPERATION_TIMEOUT_SECONDS,
    EnvironmentAction,
    EnvironmentError,
    EnvironmentOperationReceipt,
)
from a13n_harness.environment.process_recovery import EnvdProcessState, RecoverableProcessOperations
from a13n_harness.environment.retention import (
    BoundOutputCursor,
    BoundOutputReference,
    EnvironmentOutputPolicy,
    EnvironmentOutputReadResult,
)

from ._mount import (
    _EnteredMount,
    _validate_process_result_identity,
    _validate_provider_artifacts,
)

if TYPE_CHECKING:
    from ._accessibility_facade import _AccessibilityFacade
    from .coordinator import CompositeBoundEnvironment


class _ComputerFacade:
    def __init__(self, environment: CompositeBoundEnvironment) -> None:
        self._environment = environment

    @cached_property
    def accessibility(self) -> _AccessibilityFacade:
        from ._accessibility_facade import _AccessibilityFacade

        return _AccessibilityFacade(self._environment, self)

    @asynccontextmanager
    async def _lease(
        self,
        entered: _EnteredMount,
        action: EnvironmentAction,
        observation: ComputerObservation | None = None,
    ) -> AsyncGenerator[tuple[_EnteredMount, ComputerCall]]:
        call = ComputerCall(action=action, observation=observation)
        async with self._environment._operation_lease(entered, action, "computer") as current:
            async with current.provider.admit_computer(call):
                yield current, call

    async def read_clipboard(self, *, max_bytes: int = 16384, alias: str | None = None) -> ComputerClipboard:
        entered = self._environment._select_entered(alias)
        async with self._lease(entered, EnvironmentAction.COMPUTER_READ_CLIPBOARD) as (entered, call):
            computer = entered.operations.computer
            if computer is None:
                raise EnvironmentError("Computer operations unavailable.", code="environment_unsupported")
            if not 1 <= max_bytes <= 16384:
                raise EnvironmentError("max_bytes must be between 1 and 16384.", code="environment_request_invalid")
            result = await computer.read_clipboard(max_bytes=max_bytes)
            call.result = result
            return result

    async def write_clipboard(
        self,
        text: str,
        *,
        alias: str | None = None,
        expected_execution_id: str | None = None,
        before_dispatch: ComputerDispatchCheck | None = None,
    ) -> ComputerClipboardWriteResult:
        entered = self._environment._select_entered(alias)
        self._check_execution(entered, expected_execution_id)
        async with self._lease(entered, EnvironmentAction.COMPUTER_WRITE_CLIPBOARD) as (entered, call):
            computer = entered.operations.computer
            if computer is None:
                raise EnvironmentError("Computer operations unavailable.", code="environment_unsupported")
            try:
                size = len(text.encode("utf-8"))
            except UnicodeEncodeError:
                size = 16385
            if size > 16384 or "\0" in text:
                raise EnvironmentError(
                    "Clipboard text must contain at most 16384 UTF-8 bytes and no NUL.",
                    code="environment_request_invalid",
                    details={"dispatch_stage": "pre_dispatch"},
                )
            if before_dispatch is not None:
                before_dispatch()
            result = await computer.write_clipboard(text)
            _validate_provider_artifacts(entered, result.receipt)
            call.result = result
            if result.receipt.outcome != "succeeded" or result.effect != "executed" or not result.cleanup_complete:
                raise EnvironmentError(
                    "Clipboard publication did not complete successfully.",
                    code="environment_operation_failed",
                    retry_hint="reconcile_first",
                    details={
                        "dispatch_stage": "pre_dispatch"
                        if result.effect == "not_executed" and result.cleanup_complete
                        else "dispatched",
                        "effect": result.effect,
                        "cleanup_complete": result.cleanup_complete,
                        "receipt": result.receipt.model_dump(mode="json"),
                        "hint": "Inspect the clipboard before another write; do not automatically replay it.",
                    },
                )
            return result

    async def describe(self, *, alias: str | None = None) -> ComputerDescription:
        entered = self._environment._select_entered(alias)
        async with self._lease(entered, EnvironmentAction.COMPUTER_DESCRIBE) as (entered, call):
            computer = entered.operations.computer
            if computer is None:
                raise EnvironmentError("Computer operations unavailable.", code="environment_unsupported")
            result = await computer.describe()
            call.result = result
            return result

    async def observe(
        self,
        *,
        alias: str | None = None,
        target_id: str | None = None,
        max_dimension: int = 1280,
        expected_execution_id: str | None = None,
    ) -> ComputerScreenshot:
        entered = self._environment._select_entered(alias)
        self._check_execution(entered, expected_execution_id)
        async with self._lease(entered, EnvironmentAction.COMPUTER_OBSERVE) as (entered, call):
            computer = entered.operations.computer
            if computer is None:
                raise EnvironmentError("Computer operations unavailable.", code="environment_unsupported")
            result = await computer.observe(target_id=target_id, max_dimension=max_dimension)
            _validate_provider_artifacts(entered, result.observation)
            call.result = result
            return result

    @asynccontextmanager
    async def open_screen_stream(
        self,
        *,
        alias: str | None = None,
        target_id: str | None = None,
        max_dimension: int = 1280,
        min_interval_ms: int = 1000,
        diff_skip: bool = True,
    ) -> AsyncGenerator[ComputerScreenStream]:
        entered = self._environment._select_entered(alias)
        action = EnvironmentAction.COMPUTER_OBSERVE
        # The operation lease bounds open and admits it through the same guards as observe.
        # The data-plane context outlives that RPC and remains bound to its mount publication.
        async with AsyncExitStack() as stream_context:
            async with self._lease(entered, action) as (entered, _):
                computer = entered.operations.computer
                if not isinstance(computer, ProviderComputerScreenOperations):
                    raise EnvironmentError("Screen streaming unavailable.", code="environment_unsupported")
                stream = await stream_context.enter_async_context(
                    computer.open_screen_stream(
                        target_id=target_id,
                        max_dimension=max_dimension,
                        min_interval_ms=min_interval_ms,
                        diff_skip=diff_skip,
                    )
                )

            async def frames() -> AsyncGenerator[ComputerScreenFrame]:
                async for frame in stream:
                    current = self._environment._current_publication(entered)
                    if (
                        self._environment._select_entered(entered.public.name) is not current
                        or current.public.descriptor.generation != entered.public.descriptor.generation
                    ):
                        raise EnvironmentError("Screen stream mount changed.", code="environment_stale_mount")
                    self._environment.require_action(entered.mount_id, action)
                    yield frame

            async with aclosing(frames()) as checked:
                yield ComputerScreenStream(
                    stream.target_id, checked, entered.provider.execution_id, entered.public.descriptor.generation
                )

    async def zoom(
        self,
        observation: ComputerObservation,
        region: ComputerRegion,
        *,
        max_dimension: int = 1280,
        alias: str | None = None,
    ) -> ComputerZoom:
        entered = self._for_observation(observation, EnvironmentAction.COMPUTER_ZOOM, alias)
        async with self._lease(entered, EnvironmentAction.COMPUTER_ZOOM, observation) as (entered, call):
            computer = entered.operations.computer
            if computer is None:
                raise EnvironmentError("Computer operations unavailable.", code="environment_unsupported")
            region.validate_bounds(observation.width, observation.height)
            if not 256 <= max_dimension <= 2048:
                raise EnvironmentError("Invalid image dimension.", code="environment_request_invalid")
            result = await computer.zoom(observation, region, max_dimension=max_dimension)
            call.result = result
            return result

    def _for_observation(
        self,
        observation: ComputerObservation,
        action: EnvironmentAction,
        alias: str | None,
    ) -> _EnteredMount:
        entered = self._environment.require_action(
            self._environment._entered_for_execution(observation.execution_id).mount_id, action
        )
        if (
            alias is not None
            and self._environment._select_entered(alias).provider.execution_id != observation.execution_id
        ):
            raise EnvironmentError("Observation belongs to another mount.", code="environment_stale_mount")
        if observation.observed_generation != entered.public.descriptor.generation:
            raise EnvironmentError("Computer observation is stale.", code="environment_stale_mount")
        return entered

    @staticmethod
    def _check_execution(entered: _EnteredMount, expected_execution_id: str | None) -> None:
        if expected_execution_id is not None and expected_execution_id != entered.provider.execution_id:
            raise EnvironmentError("Desktop mount incarnation changed.", code="environment_stale_mount")

    async def execute(
        self,
        request: ComputerInput,
        *,
        alias: str | None = None,
        expected_execution_id: str | None = None,
        before_dispatch: ComputerDispatchCheck | None = None,
    ) -> ComputerActionResult:
        action = COMPUTER_INPUT_ACTIONS[request.kind]
        observation = None
        if isinstance(request, ComputerClick | ComputerMove | ComputerDrag | ComputerScroll):
            observation = request.observation
            entered = self._for_observation(observation, action, alias)
        else:
            entered = self._environment._select_entered(alias)
        self._check_execution(entered, expected_execution_id)
        async with self._lease(entered, action, observation) as (entered, call):
            computer = entered.operations.computer
            if computer is None:
                raise EnvironmentError("Computer operations unavailable.", code="environment_unsupported")
            if isinstance(request, ComputerScroll) and request.unit == "steps":
                if max(abs(request.delta_x), abs(request.delta_y)) > 100:
                    raise EnvironmentError("Scroll delta exceeds 100 steps", code="environment_request_invalid")
            if before_dispatch is not None:
                before_dispatch()
            result = await computer.execute(request)
            _validate_provider_artifacts(entered, result.receipt)
            call.result = result
            return result


class _OutputFacade:
    def __init__(self, environment: CompositeBoundEnvironment) -> None:
        self._environment = environment

    async def read(
        self,
        reference: BoundOutputReference,
        **kwargs: Any,
    ) -> EnvironmentOutputReadResult:
        async with self._prepare(reference, EnvironmentAction.OUTPUT_READ) as entered:
            outputs = entered.operations.outputs
            if outputs is None:
                raise EnvironmentError("Output operation facet is unavailable.", code="environment_unsupported")
            result = await outputs.read(reference, **kwargs)
            _validate_provider_artifacts(entered, result)
            return result

    async def release(
        self,
        *,
        reference: BoundOutputReference | None = None,
        cursor: BoundOutputCursor | None = None,
    ) -> EnvironmentOperationReceipt:
        selected = reference if reference is not None else cursor
        if selected is None:
            raise EnvironmentError("Output release requires a selector.", code="environment_request_invalid")
        async with self._prepare(selected, EnvironmentAction.OUTPUT_RELEASE) as entered:
            outputs = entered.operations.outputs
            if outputs is None:
                raise EnvironmentError("Output operation facet is unavailable.", code="environment_unsupported")
            result = await outputs.release(reference=reference, cursor=cursor)
            _validate_provider_artifacts(entered, result)
            return result

    @asynccontextmanager
    async def _prepare(
        self,
        selected: BoundOutputReference | BoundOutputCursor,
        action: EnvironmentAction,
    ) -> AsyncGenerator[_EnteredMount]:
        entered = self._environment.require_action(
            self._environment._entered_for_execution(selected.execution_id).mount_id, action
        )
        if selected.observed_generation != entered.public.descriptor.generation:
            raise EnvironmentError("Output selector is stale.", code="environment_stale_mount")
        async with self._environment._operation_lease(
            entered,
            action,
            "outputs",
            allow_retired=True,
        ) as entered:
            if entered.operations.outputs is None:
                raise EnvironmentError("Output operation facet is unavailable.", code="environment_unsupported")
            yield entered


class _ShellFacade:
    def __init__(self, environment: CompositeBoundEnvironment) -> None:
        self._environment = environment

    async def exec(self, request: CommandRequest, *, alias: str | None = None) -> ShellExecResult:
        return await self.exec_captured(request, alias=alias)

    async def exec_captured(
        self,
        request: CommandRequest,
        *,
        alias: str | None = None,
        expected_mount_id: str | None = None,
    ) -> ShellExecResult:
        """Dispatch bounded foreground execution under one exact mount-incarnation lease."""
        entered, mount_path = self._environment._route_command(request, alias=alias)
        if expected_mount_id is not None and entered.mount_id != expected_mount_id:
            raise EnvironmentError("Shell mount changed before dispatch.", code="environment_stale_mount")
        async with self._environment._operation_lease(
            entered,
            EnvironmentAction.SHELL_EXEC,
            "shell",
            timeout_seconds=request.limits.wall_time_seconds,
        ) as entered:
            shell = entered.operations.shell
            if shell is None:
                raise EnvironmentError("Shell operation facet is unavailable.", code="environment_unsupported")
            provider_request = self._environment._prepare_command(request, entered, mount_path)
            result = await shell.exec(provider_request)
            _validate_provider_artifacts(entered, result)
            if any(capture.reference is not None for capture in (result.output.stdout, result.output.stderr)):
                raise EnvironmentError(
                    "Captured shell execution returned retained resources.", code="environment_provider_failure"
                )
            return result


class _ProcessFacade:
    def __init__(
        self,
        environment: CompositeBoundEnvironment,
        *,
        retained_handle: BoundProcessHandle | None = None,
        authorized_actions: frozenset[EnvironmentAction] = frozenset(),
    ) -> None:
        self._environment = environment
        self._retained_handle = retained_handle
        self._authorized_actions = authorized_actions

    async def list(self, *, alias: str | None = None, limit: int = 50) -> ProcessDiscovery:
        entered = self._environment._select_entered(alias)
        async with self._environment._operation_lease(
            entered,
            EnvironmentAction.PROCESS_LIST,
            "processes",
        ) as entered:
            processes = entered.operations.processes
            if processes is None:
                raise EnvironmentError("Process operation facet is unavailable.", code="environment_unsupported")
            result = await processes.list(limit=limit)
            _validate_provider_artifacts(entered, result)
            if len(result.processes) > limit:
                raise EnvironmentError("Process listing exceeded its limit.", code="environment_provider_failure")
            # Discovery references do not pin a mount or attach output streams.
            return result

    async def start(
        self,
        request: CommandRequest,
        *,
        alias: str | None = None,
        required_actions: frozenset[EnvironmentAction] = frozenset({EnvironmentAction.PROCESS_START}),
        expected_mount_id: str | None = None,
    ) -> ProcessStartResult:
        entered, mount_path = self._environment._route_command(request, alias=alias)
        if expected_mount_id is not None and entered.mount_id != expected_mount_id:
            raise EnvironmentError("Process mount changed before dispatch.", code="environment_stale_mount")
        for action in required_actions:
            selected = self._environment.require_action(entered.mount_id, action)
            if selected is not entered:
                raise EnvironmentError("Process mount changed before dispatch.", code="environment_stale_mount")
        async with self._environment._operation_lease(
            entered,
            EnvironmentAction.PROCESS_START,
            "processes",
            timeout_seconds=request.limits.wall_time_seconds,
        ) as entered:
            # Readiness may republish a narrower descriptor. Validate the whole
            # compound background contract before creating a native process.
            for action in required_actions:
                self._environment.require_action(entered.mount_id, action)
            processes = entered.operations.processes
            if processes is None:
                raise EnvironmentError("Process operation facet is unavailable.", code="environment_unsupported")
            provider_request = self._environment._prepare_command(request, entered, mount_path)
            result = await processes.start(provider_request)
            if not isinstance(result, ProcessStartResult):
                raise EnvironmentError(
                    "Process provider returned an invalid start result.",
                    code="environment_provider_failure",
                )
            _validate_provider_artifacts(entered, result)
            self._environment._track_process_handle(result.process.handle, added=True)
            return result

    async def rebind(
        self,
        identity: ProcessIdentity,
        *,
        output_policy: EnvironmentOutputPolicy,
    ) -> ProcessInfo:
        entered = self._environment._entered_for_process_identity(identity)
        async with self._environment._operation_lease(
            entered,
            EnvironmentAction.PROCESS_INSPECT,
            "processes",
        ) as entered:
            if entered.public.descriptor.generation != identity.generation:
                raise EnvironmentError(
                    "The process belongs to another Environment generation.",
                    code="environment_process_generation_mismatch",
                )
            processes = entered.operations.processes
            if processes is None:
                raise EnvironmentError("Process operation facet is unavailable.", code="environment_unsupported")
            result = await processes.rebind(identity, output_policy=output_policy)
            _validate_provider_artifacts(entered, result)
            if result.handle.identity != identity:
                raise EnvironmentError(
                    "Environment provider retargeted a restored process identity.",
                    code="environment_provider_failure",
                )
            self._environment._track_process_handle(result.handle, added=True)
            return result

    async def recover(self, state: EnvdProcessState, *, alias: str) -> ProcessInfo:
        entered = self._environment._select_entered(alias)
        async with self._environment._operation_lease(
            entered, EnvironmentAction.PROCESS_INSPECT, "processes"
        ) as entered:
            processes = entered.operations.processes
            if not isinstance(processes, RecoverableProcessOperations):
                raise EnvironmentError("Provider cannot recover process supervision.", code="environment_unsupported")
            result = await processes.recover(state)
            _validate_provider_artifacts(entered, result)
            self._environment._track_process_handle(result.handle, added=True)
            return result

    def detach(self, handle: BoundProcessHandle) -> None:
        entered = self._environment._entered_for_handle(handle)
        processes = entered.operations.processes
        if not isinstance(processes, RecoverableProcessOperations):
            raise EnvironmentError("Provider cannot detach process supervision.", code="environment_unsupported")
        processes.detach(handle)
        self._environment._track_process_handle(handle, added=False)

    async def inspect(self, handle: BoundProcessHandle) -> ProcessInfo:
        return await self._call(handle, EnvironmentAction.PROCESS_INSPECT, "inspect")

    async def read_output(self, handle: BoundProcessHandle, **kwargs: Any) -> ProcessReadOutputResult:
        return await self._call(handle, EnvironmentAction.PROCESS_READ_OUTPUT, "read_output", **kwargs)

    async def write_stdin(self, handle: BoundProcessHandle, data: bytes, **kwargs: Any) -> ProcessWriteStdinResult:
        if kwargs.get("close_after_write") is True:
            if self._retained_handle is not None:
                self._require_retained_action(handle, EnvironmentAction.PROCESS_CLOSE_STDIN)
            else:
                self._environment.require_action(
                    self._environment._entered_for_handle(handle).mount_id, EnvironmentAction.PROCESS_CLOSE_STDIN
                )
        return await self._call(handle, EnvironmentAction.PROCESS_WRITE_STDIN, "write_stdin", data, **kwargs)

    async def close_stdin(self, handle: BoundProcessHandle) -> EnvironmentOperationReceipt:
        return await self._call(handle, EnvironmentAction.PROCESS_CLOSE_STDIN, "close_stdin")

    async def signal(self, handle: BoundProcessHandle, signal: str) -> ProcessSignalResult:
        return await self._call(handle, EnvironmentAction.PROCESS_SIGNAL, "signal", signal)

    async def wait(self, handle: BoundProcessHandle, **kwargs: Any) -> ProcessInfo:
        timeout = kwargs.get("timeout_seconds")
        return await self._call(
            handle,
            EnvironmentAction.PROCESS_WAIT,
            "wait",
            timeout_seconds=timeout if isinstance(timeout, int | float) else None,
            semantic_kwargs=kwargs,
        )

    async def kill(self, handle: BoundProcessHandle) -> ProcessControlResult:
        return await self._call(handle, EnvironmentAction.PROCESS_KILL, "kill")

    async def release(self, handle: BoundProcessHandle) -> EnvironmentOperationReceipt:
        result = await self._call(handle, EnvironmentAction.PROCESS_RELEASE, "release")
        self._environment._track_process_handle(handle, added=False)
        return result

    async def cleanup(self, handle: BoundProcessHandle) -> None:
        if self._retained_handle is not None:
            self._require_retained_action(handle, EnvironmentAction.PROCESS_RELEASE)
        entered = self._environment._entered_for_handle(handle)
        async with self._environment._mount_slot(entered, allow_retired=True):
            try:
                async with asyncio.timeout(DEFAULT_ENVIRONMENT_OPERATION_TIMEOUT_SECONDS):
                    self._environment.require_action(entered.mount_id, EnvironmentAction.PROCESS_RELEASE)
                    async with entered.provider.admit(EnvironmentAction.PROCESS_RELEASE):
                        await entered.provider.cleanup_process(handle)
            except EnvironmentError as error:
                if error.code == "environment_not_found":
                    self._environment._track_process_handle(handle, added=False)
                raise
            except TimeoutError as error:
                raise EnvironmentError("Process observation cleanup timed out", code="environment_timeout") from error
            self._environment._track_process_handle(handle, added=False)

    async def _call(
        self,
        handle: BoundProcessHandle,
        action: EnvironmentAction,
        method: str,
        *args: Any,
        timeout_seconds: float | None = None,
        semantic_kwargs: Mapping[str, Any] | None = None,
        **kwargs: Any,
    ) -> Any:
        entered = self._environment._entered_for_handle(handle)
        if self._retained_handle is not None:
            self._require_retained_action(handle, action)
            return await self._dispatch(entered, handle, method, args, semantic_kwargs or kwargs)
        async with self._environment._operation_lease(
            entered,
            action,
            "processes",
            timeout_seconds=timeout_seconds,
            allow_retired=True,
        ) as entered:
            return await self._dispatch(entered, handle, method, args, semantic_kwargs or kwargs)

    def _require_retained_action(self, handle: BoundProcessHandle, action: EnvironmentAction) -> None:
        if handle != self._retained_handle or action not in self._authorized_actions:
            raise EnvironmentError("Process control is outside its active lease.", code="environment_denied")

    async def _dispatch(
        self,
        entered: _EnteredMount,
        handle: BoundProcessHandle,
        method: str,
        args: tuple[Any, ...],
        kwargs: Mapping[str, Any],
    ) -> Any:
        processes = entered.operations.processes
        if processes is None:
            raise EnvironmentError("Process operation facet is unavailable.", code="environment_unsupported")
        call = getattr(processes, method)
        try:
            result = await call(handle, *args, **dict(kwargs))
        except EnvironmentError as exc:
            if exc.code == "environment_not_found":
                self._environment._track_process_handle(handle, added=False)
            raise
        _validate_provider_artifacts(entered, result)
        _validate_process_result_identity(handle, result)
        return result


class _PortFacade:
    def __init__(self, environment: CompositeBoundEnvironment) -> None:
        self._environment = environment

    async def inspect(self, target: PortTarget, *, alias: str | None = None) -> PortObservation:
        return await self._call(target, EnvironmentAction.PORT_INSPECT, "inspect", alias=alias)

    async def wait(self, target: PortTarget, *, alias: str | None = None, **kwargs: Any) -> PortObservation:
        timeout = kwargs.get("timeout_seconds")
        return await self._call(
            target,
            EnvironmentAction.PORT_WAIT,
            "wait",
            alias=alias,
            timeout_seconds=timeout if isinstance(timeout, int | float) else None,
            kwargs=kwargs,
        )

    async def _call(
        self,
        target: PortTarget,
        action: EnvironmentAction,
        method: str,
        *,
        alias: str | None,
        timeout_seconds: float | None = None,
        kwargs: Mapping[str, Any] | None = None,
    ) -> Any:
        entered = self._environment._select_entered(alias)
        async with self._environment._operation_lease(
            entered,
            action,
            "ports",
            timeout_seconds=timeout_seconds,
        ) as entered:
            ports = entered.operations.ports
            if ports is None:
                raise EnvironmentError("Port operation facet is unavailable.", code="environment_unsupported")
            call = getattr(ports, method)
            result = await call(target, **dict(kwargs or {}))
            _validate_provider_artifacts(entered, result)
            return result
