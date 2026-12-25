"""Private Run-local process observation controller over the entered Environment."""

from __future__ import annotations

import asyncio
import hashlib
import re
import secrets
from collections import OrderedDict
from collections.abc import AsyncGenerator, Awaitable, Callable
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from time import monotonic
from typing import Literal, cast

from pydantic import JsonValue
from pydantic_ai import RunContext
from pydantic_ai.exceptions import ToolFailed

from a13n_harness.context import AgentContext
from a13n_harness.environment.commands import (
    BoundProcessHandle,
    CommandRequest,
    ProcessInfo,
    ProcessOutputSnapshot,
    ProcessReadOutputResult,
    ProcessStatus,
    ProcessStreamRead,
)
from a13n_harness.environment.errors import SESSION_GENERATION_CHANGED, SESSION_GENERATION_LOST_MESSAGE
from a13n_harness.environment.models import EnvironmentAction, EnvironmentError, EnvironmentInvocationError
from a13n_harness.environment.process_recovery import EnvdProcessState, ShellExecutionState, process_checkpoint
from a13n_harness.environment.providers import BoundEnvironment, BoundProcessOperations
from a13n_harness.environment.retention import EnvironmentOutputCapture, EnvironmentOutputPolicy
from a13n_harness.events import emit_capability_event
from a13n_harness.tool_execution import (
    _OWNED_TOOL_EXECUTION,
    ToolExecutionLost,
    ToolExecutionRuntime,
    execution_cleanup,
)

from .events import ShellStatusEvent
from .output import disclose_text_paths
from .shell_control import ShellControl, ShellTarget
from .shell_observation import (
    ShellObservation,
    ShellStream,
    _stream_text_bytes,
)
from .shell_observation import (
    _fit_stream_prefixes as _fit_stream_prefixes,
)
from .shell_observation import (
    _process_observation as _project_observation,
)
from .shell_observation import (
    _project_status as _project_status,
)
from .shell_output import SHELL_OUTPUT_BYTES, offload_stream
from .shell_results import (
    ProcessInfoSuccess,
    ProcessInputSuccess,
    ProcessListSuccess,
    ProcessObservationSuccess,
    ProcessSignalSuccess,
    ProcessSummaryProjection,
    ShellExecSuccess,
)

_MAX_MODEL_OUTPUT_BYTES = 1024 * 1024
_DEFAULT_INLINE_BYTES = 64 * 1024
_MAX_REFERENCE_ENTRIES = 100_000
_REFERENCE_PATTERN = re.compile(r"^process-([0-9a-f]{4})-([1-9][0-9]*)$")


def _retain_shell_output(request: CommandRequest) -> CommandRequest:
    """Install model-facing Shell's capture budget; direct Environment calls keep their own policy."""
    # Keep the live readable prefix: providers may publish retained output only
    # after exit. Final file paging has its own smaller read budget.
    return request.model_copy(
        update={
            "output_policy": EnvironmentOutputPolicy(
                max_inline_bytes=_MAX_MODEL_OUTPUT_BYTES,
                max_output_bytes=SHELL_OUTPUT_BYTES,
                overflow="retain",
            )
        }
    )


_TERMINAL_PHASES = frozenset({"exited", "signaled", "timed_out", "cancelled", "failed"})
_OWNED_OBSERVATION_WAIT_SECONDS = 1.0
_OBSERVATION_RETRY_BASE_SECONDS = 0.1
_WATCH_POLL_INTERVAL_SECONDS = 1.0
_PROCESS_OBSERVATION_ACTIONS = frozenset(
    {
        EnvironmentAction.SHELL_EXEC,
        EnvironmentAction.PROCESS_START,
        EnvironmentAction.PROCESS_INSPECT,
        EnvironmentAction.PROCESS_READ_OUTPUT,
        EnvironmentAction.PROCESS_WAIT,
        EnvironmentAction.PROCESS_RELEASE,
    }
)


async def recover_shell(
    environment: BoundEnvironment,
    state: ShellExecutionState,
    *,
    runtime: ToolExecutionRuntime,
    execution_id: str,
) -> ShellExecSuccess:
    """Supervise a claimed native execution in a Host-reconstructed Environment.

    The Host retains the entered Environment until this operation settles. This
    entry point only resolves the original process; it cannot start a command.
    """
    controller = _ProcessController(environment)
    try:
        return await controller.recover_owned(state, runtime=runtime, execution_id=execution_id)
    finally:
        with execution_cleanup():
            await _await_cleanup_shielded(controller.close())


@dataclass(slots=True)
class _ProcessEntry:
    process_id: str
    alias: str
    handle: BoundProcessHandle
    latest: ProcessInfo
    stdin_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    signal_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    watcher: asyncio.Task[None] | None = None
    model_visible: asyncio.Event = field(default_factory=asyncio.Event)
    discovered: bool = False
    completion_observed: bool = False
    notification_lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    last_emitted_status: tuple[int, str, int | None] | None = None


def _observation_failed_after_start(error: EnvironmentError) -> EnvironmentInvocationError:
    # The nested read can fail before its own dispatch after the command already started.
    return EnvironmentInvocationError(
        "The started process could not be observed.",
        code=error.code,
        retry_hint="reconcile_first",
        details={
            "dispatch_stage": "dispatched",
            "reason": "process_observation_failed",
            "hint": "Check the original process and its effects before repeating the command.",
        },
    )


class _OwnedProcess:
    """One runtime-owned process control surface, closed before its lease releases."""

    def __init__(self, controller: _ProcessController, process_id: str, execution_id: str) -> None:
        self.controller = controller
        self.process_id = process_id
        self.execution_id = execution_id
        self.resource_id = controller.resource_id(process_id)
        self.identity = controller._entry(process_id).handle.identity
        mount = next(
            mount
            for mount in controller._environment.snapshot.mounts
            if mount.name == controller._entry(process_id).alias
        )
        self.mount_name = mount.name
        self.backing_identity = mount.descriptor.backing_identity
        self._condition = asyncio.Condition()
        self._readers = 0
        self._closed = False

    async def call(self, request: dict[str, JsonValue]) -> dict[str, JsonValue]:
        control = ShellControl.model_validate(request)
        async with self._condition:
            if self._closed:
                raise EnvironmentInvocationError(
                    "Shell execution has settled. Use tool_execution_result for its retained result.",
                    code="environment_reference_stale",
                    details={"field": "process_id", "hint": "Read the retained result with tool_execution_result."},
                )
            self._readers += 1
        try:
            if control.operation == "describe":
                return ShellTarget(
                    resource_id=self.resource_id,
                    mount_name=self.mount_name,
                    identity=self.identity,
                    backing_identity=self.backing_identity,
                ).model_dump(mode="json")
            async with self.controller._environment.retained_process_dispatch(
                self.controller._entry(self.process_id).handle,
                actions=control.actions,
            ) as processes:
                return await self.controller.control(self.process_id, control, processes=processes)
        finally:
            async with self._condition:
                self._readers -= 1
                self._condition.notify_all()

    async def close(self, *, detach: bool = False) -> None:
        async with self._condition:
            self._closed = True
            await self._condition.wait_for(lambda: self._readers == 0)
        entry = self.controller._entry(self.process_id)
        if detach:
            self.controller._environment.processes.detach(entry.handle)
            self.controller._entries.pop(self.process_id, None)
        else:
            await self.controller._retire(entry)


class _ProcessController:
    """Own process references and observations for one logical Harness Run."""

    def __init__(
        self,
        environment: BoundEnvironment,
        *,
        execution_guard: Callable[[], None] | None = None,
    ) -> None:
        if not isinstance(environment, BoundEnvironment):
            raise TypeError("environment must be a BoundEnvironment")
        self._environment = environment
        self._execution_guard = execution_guard
        self._incarnation = secrets.token_hex(2)
        self._entries: OrderedDict[str, _ProcessEntry] = OrderedDict()
        self._next_sequence = 1
        self._admission_lock = asyncio.Lock()
        self._context: AgentContext | None = None
        self._native_context: RunContext[AgentContext] | None = None
        self._active_attempt = 0
        self._closed = False
        self._close_task: asyncio.Task[None] | None = None

    @asynccontextmanager
    async def active_run(self, ctx: RunContext[AgentContext]) -> AsyncGenerator[None]:
        """Attach the current native attempt only for best-effort readiness."""
        if self._context is None:
            self._context = ctx.deps
        elif self._context is not ctx.deps:
            raise RuntimeError("Run process controller cannot cross logical Runs")
        self._active_attempt += 1
        self._native_context = ctx
        try:
            yield
        finally:
            self._native_context = None

    async def _emit_status(self, entry: _ProcessEntry, *, callback: bool = False, deduplicate: bool = False) -> None:
        ctx = self._native_context
        if ctx is None:
            return
        phase, exit_code = entry.latest.status.phase, entry.latest.status.exit_code
        status = (self._active_attempt, phase, exit_code)
        if deduplicate and not callback and entry.last_emitted_status == status:
            return
        await emit_capability_event(
            ctx,
            ShellStatusEvent(process_id=entry.process_id, phase=phase, exit_code=exit_code, callback=callback),
        )
        if not callback:
            entry.last_emitted_status = status

    def resource_id(self, process_id: str) -> str:
        """Resolve a model selector to a private provider process identity."""
        handle = self._entry(process_id).handle
        identity = f"{handle.execution_id}:{handle.identity.model_dump_json()}"
        return "process-" + hashlib.sha256(identity.encode()).hexdigest()[:24]

    async def start(
        self,
        request: CommandRequest,
        *,
        alias: str,
        yield_time_seconds: float,
        context: AgentContext | None = None,
        expected_mount_id: str | None = None,
    ) -> ShellExecSuccess:
        self._guard_execution()
        request = _retain_shell_output(request)
        admission = asyncio.create_task(self._admit(request, alias=alias, expected_mount_id=expected_mount_id))
        cancellation: asyncio.CancelledError | None = None
        # Provider admission must settle before cancellation can return a usable
        # reference. Never replay a start whose outcome is still unknown.
        while not admission.done():
            try:
                await asyncio.shield(admission)
            except asyncio.CancelledError as exc:
                cancellation = exc
        entry = admission.result()
        if cancellation is not None and _OWNED_TOOL_EXECUTION.get():
            raise cancellation
        try:
            try:
                if cancellation is None:
                    await self._emit_status(entry)
                observation = await self._observe(
                    entry,
                    stdout_offset=0,
                    stderr_offset=0,
                    wait_seconds=yield_time_seconds if cancellation is None else 0,
                )
            except asyncio.CancelledError:
                if _OWNED_TOOL_EXECUTION.get():
                    raise
                observation = await self._observe(entry, stdout_offset=0, stderr_offset=0, wait_seconds=0)
        except EnvironmentError as exc:
            raise _observation_failed_after_start(exc) from exc
        if (
            _is_final(observation[0])
            and observation[1].stdout.capture.observation_closed
            and observation[1].stderr.capture.observation_closed
        ):
            try:
                result = await self._final_result(entry, observation, context=context)
            finally:
                try:
                    await _await_cleanup_shielded(self._retire(entry))
                except asyncio.CancelledError:
                    if _OWNED_TOOL_EXECUTION.get():
                        raise
            return result
        entry.model_visible.set()
        return _shell_exec_result(entry.alias, entry.process_id, observation)

    async def run_owned(
        self,
        request: CommandRequest,
        *,
        alias: str,
        expected_mount_id: str,
        runtime: ToolExecutionRuntime,
        execution_id: str,
        context: AgentContext | None = None,
    ) -> ShellExecSuccess:
        """Keep the admitted command and observation alive until final capture."""
        self._guard_execution()
        request = _retain_shell_output(request)

        async def checkpoint(state: EnvdProcessState) -> None:
            await runtime.checkpoint_shell(ShellExecutionState(mount_name=alias, process=state))

        with process_checkpoint(checkpoint):
            admission = asyncio.create_task(
                self._admit(request, alias=alias, expected_mount_id=expected_mount_id, watch=False)
            )
        cancelled = False
        while not admission.done():
            try:
                await asyncio.shield(admission)
            except asyncio.CancelledError:
                cancelled = True
            except EnvironmentError:
                break
        try:
            entry = admission.result()
        except EnvironmentError as exc:
            if exc.code == "environment_unknown_outcome" or (
                exc.details.get("dispatch_stage") != "pre_dispatch"
                and exc.code in {"environment_unavailable", "environment_timeout"}
            ):
                runtime.suspend_shell(execution_id)
            raise
        return await self._supervise_owned(
            entry, runtime=runtime, execution_id=execution_id, cancelled=cancelled, context=context
        )

    async def recover_owned(
        self, state: ShellExecutionState, *, runtime: ToolExecutionRuntime, execution_id: str
    ) -> ShellExecSuccess:
        """Observe the original native job; this path cannot submit a command."""
        self._guard_execution()
        recovery = asyncio.create_task(self._environment.processes.recover(state.process, alias=state.mount_name))
        cancelled = False
        while not recovery.done():
            try:
                await asyncio.shield(recovery)
            except asyncio.CancelledError:
                cancelled = True
            except EnvironmentError:
                break
        try:
            process = recovery.result()
        except EnvironmentError as exc:
            if exc.code == SESSION_GENERATION_CHANGED:
                raise ToolExecutionLost(SESSION_GENERATION_LOST_MESSAGE) from exc
            if exc.code in {"environment_unavailable", "environment_timeout", "environment_busy"}:
                runtime.suspend_shell(execution_id)
            raise ToolExecutionLost("The original Shell process is unavailable; do not replay its command.") from exc
        entry = _ProcessEntry(
            alias=state.mount_name, process_id=self._reserve_reference(), handle=process.handle, latest=process
        )
        self._entries[entry.process_id] = entry
        try:
            await runtime.checkpoint_shell(
                state.model_copy(
                    update={"process": state.process.model_copy(update={"identity": process.handle.identity})}
                )
            )
        except BaseException:
            self._environment.processes.detach(entry.handle)
            self._entries.pop(entry.process_id)
            raise
        return await self._supervise_owned(entry, runtime=runtime, execution_id=execution_id, cancelled=cancelled)

    async def _supervise_owned(
        self,
        entry: _ProcessEntry,
        *,
        runtime: ToolExecutionRuntime,
        execution_id: str,
        cancelled: bool = False,
        context: AgentContext | None = None,
    ) -> ShellExecSuccess:
        resource = _OwnedProcess(self, entry.process_id, execution_id)
        runtime.attach_resource(resource)
        try:
            if cancelled or runtime.cancellation_requested(execution_id):
                raise asyncio.CancelledError
            stdout_offset = stderr_offset = 0
            while True:
                observation = await self._observe_owned(
                    entry,
                    stdout_offset=stdout_offset,
                    stderr_offset=stderr_offset,
                    wait_seconds=_OWNED_OBSERVATION_WAIT_SECONDS,
                    max_inline_bytes=64 * 1024,
                )
                stdout = ShellStream.from_read(observation[1].stdout, requested_offset=stdout_offset)
                stderr = ShellStream.from_read(observation[1].stderr, requested_offset=stderr_offset)
                stdout_offset = stdout.start_offset + len(stdout.data)
                stderr_offset = stderr.start_offset + len(stderr.data)
                runtime.observe_resource(
                    ShellObservation(
                        target=ShellTarget(
                            resource_id=resource.resource_id,
                            mount_name=resource.mount_name,
                            identity=resource.identity,
                            backing_identity=resource.backing_identity,
                        ),
                        status=observation[0].status,
                        stdin_open=observation[0].stdin_open,
                        stdout=stdout,
                        stderr=stderr,
                    )
                )
                info, output = observation
                if info.status.phase == "missing" or (
                    info.status.phase == "unknown"
                    and output.stdout.capture.observation_closed
                    and output.stderr.capture.observation_closed
                ):
                    raise ToolExecutionLost(
                        "Shell process observation was lost; command outcome is unknown. Do not replay it."
                    )
                if (
                    _is_final(info)
                    and output.stdout.capture.observation_closed
                    and output.stderr.capture.observation_closed
                ):
                    native_result = await self._final_result(entry, observation, context=context)
                    result = cast(
                        ShellExecSuccess,
                        await disclose_text_paths(
                            context if context is not None else runtime,
                            cast(dict[str, JsonValue], native_result),
                            text_paths=(("stdout", "text"), ("stderr", "text")),
                            content_complete=(
                                native_result["stdout"]["content_complete"]
                                and native_result["stderr"]["content_complete"]
                            ),
                            noun="command result",
                            preserve_tail=True,
                        ),
                    )
                    await runtime.publish_shell_result(result)
                    return result
                if _is_final(info):
                    # Native exit can precede output producer closure.
                    await asyncio.sleep(0.05)
        except EnvironmentError as exc:
            if exc.code in {"environment_unavailable", "environment_timeout"}:
                runtime.suspend_shell(execution_id)
            raise _observation_failed_after_start(exc) from exc
        except asyncio.CancelledError:
            if runtime.yielding(execution_id):
                raise
            try:
                with execution_cleanup():
                    # Environment operations own their deadlines. A shorter Shell
                    # timer can interrupt the provider's TERM grace before KILL
                    # and output cleanup, falsely reporting failed cancellation.
                    await self._cancel_owned(entry)
            except (EnvironmentError, TimeoutError) as exc:
                raise ToolFailed(
                    "Shell cancellation could not confirm process termination; inspect the native target."
                ) from exc
            raise
        finally:
            with execution_cleanup():
                await _await_cleanup_shielded(resource.close(detach=runtime.preserving_shell(execution_id)))

    async def _final_result(
        self,
        entry: _ProcessEntry,
        fallback: tuple[ProcessInfo, ProcessReadOutputResult],
        *,
        context: AgentContext | None,
    ) -> ShellExecSuccess:
        try:
            final = await self._observe_owned(
                entry,
                stdout_offset=0,
                stderr_offset=0,
                wait_seconds=0,
                max_inline_bytes=_DEFAULT_INLINE_BYTES,
                final_capture=True,
            )
        except EnvironmentError:
            result = _shell_exec_result(entry.alias, None, fallback)
            for stream in (result["stdout"], result["stderr"]):
                stream["content_complete"] = False
                stream["offload"] = {
                    "file": None,
                    "bytes": 0,
                    "content_complete": False,
                    "reason": "read_failed",
                    "hint": "Final output could not be read. The command was not replayed.",
                }
            return result
        # Preserve complete small results for ordinary disclosure. Incomplete
        # pages use a bounded preview plus streamed files, not duplicate artifacts.
        result = _shell_exec_result(entry.alias, None, final, bound_output=False)
        if all(
            stream["content_complete"]
            and stream["start_offset"] == 0
            and stream["next_offset"] >= stream["available_end"]
            for stream in (result["stdout"], result["stderr"])
        ):
            return result
        result = _shell_exec_result(entry.alias, None, final)
        for name in ("stdout", "stderr"):
            initial = final[1].stdout if name == "stdout" else final[1].stderr
            projection = result["stdout"] if name == "stdout" else result["stderr"]
            projection["content_complete"] = (
                projection["content_complete"]
                and projection["start_offset"] == 0
                and projection["next_offset"] >= initial.capture.available_end
            )
            if projection["content_complete"]:
                continue

            async def read_page(offset: int, name: str = name) -> ProcessStreamRead:
                observed = await self._observe_owned(
                    entry,
                    stdout_offset=offset if name == "stdout" else final[1].stdout.capture.available_end,
                    stderr_offset=offset if name == "stderr" else final[1].stderr.capture.available_end,
                    wait_seconds=0,
                    max_inline_bytes=_DEFAULT_INLINE_BYTES,
                    final_capture=True,
                )
                return observed[1].stdout if name == "stdout" else observed[1].stderr

            projection["offload"] = await offload_stream(context, initial, read_page)
        return result

    async def _observe_owned(
        self,
        entry: _ProcessEntry,
        *,
        stdout_offset: int,
        stderr_offset: int,
        wait_seconds: float,
        max_inline_bytes: int,
        final_capture: bool = False,
    ) -> tuple[ProcessInfo, ProcessReadOutputResult]:
        # Retry only read-only transport observations, keeping the original handle
        # and offsets. Cancellation interrupts backoff and follows native cleanup.
        retries = 0
        while True:
            try:
                return await self._observe(
                    entry,
                    stdout_offset=stdout_offset,
                    stderr_offset=stderr_offset,
                    wait_seconds=wait_seconds,
                    max_inline_bytes=max_inline_bytes,
                    final_capture=final_capture,
                    deduplicate_status=True,
                )
            except EnvironmentError as exc:
                if exc.code not in {"environment_unavailable", "environment_timeout"} or retries == 3:
                    raise
                await asyncio.sleep(_OBSERVATION_RETRY_BASE_SECONDS * 2**retries)
                retries += 1

    async def _cancel_owned(self, entry: _ProcessEntry) -> None:
        if not _is_final(entry.latest):
            killed = await self._environment.processes.kill(entry.handle)
            self._adopt_info(entry, killed.process)
            inspected = await self._environment.processes.wait(
                entry.handle, condition="initial_terminal", timeout_seconds=5
            )
            self._adopt_info(entry, inspected)
            if not _is_final(entry.latest):
                raise ToolFailed("Shell cancellation could not confirm process termination.")

    async def _admit(
        self, request: CommandRequest, *, alias: str, expected_mount_id: str | None, watch: bool = True
    ) -> _ProcessEntry:
        async with self._admission_lock:
            self._assert_open()
            process_id = self._reserve_reference()
            started = await self._environment.processes.start(
                request,
                alias=alias,
                required_actions=_PROCESS_OBSERVATION_ACTIONS,
                expected_mount_id=expected_mount_id,
            )
            entry = _ProcessEntry(
                alias=alias, process_id=process_id, handle=started.process.handle, latest=started.process
            )
            try:
                if watch:
                    entry.watcher = asyncio.create_task(self._watch(entry), name=f"{process_id}-completion")
                self._entries[process_id] = entry
            except BaseException:
                await _await_cleanup_shielded(self._release_observation(entry))
                raise
            return entry

    async def control(
        self,
        process_id: str,
        control: ShellControl,
        *,
        processes: BoundProcessOperations | None = None,
        alias: str | None = None,
    ) -> dict[str, JsonValue]:
        match control.operation:
            case "inspect":
                result = await self.info(process_id, alias=alias, limit=1, processes=processes)
            case "wait":
                result = await self.wait(
                    process_id,
                    stdout_offset=control.stdout_offset,
                    stderr_offset=control.stderr_offset,
                    timeout_seconds=control.timeout_seconds,
                    processes=processes,
                )
            case "input":
                result = await self.write_input(
                    process_id,
                    control.data,
                    close_stdin=control.close_stdin,
                    processes=processes,
                )
            case "signal":
                result = await self.signal(process_id, control.signal, processes=processes)
            case _:
                raise EnvironmentInvocationError("Invalid process control.", code="environment_request_invalid")
        return cast(dict[str, JsonValue], result)

    async def wait(
        self,
        process_id: str,
        *,
        stdout_offset: int,
        stderr_offset: int,
        timeout_seconds: float,
        processes: BoundProcessOperations | None = None,
    ) -> ProcessObservationSuccess:
        self._guard_execution()
        entry = self._entry(process_id)
        observation = await self._observe(
            entry,
            stdout_offset=stdout_offset,
            stderr_offset=stderr_offset,
            wait_seconds=timeout_seconds,
            processes=processes,
        )
        result = _process_observation(
            entry.process_id,
            observation,
            stdout_offset=stdout_offset,
            stderr_offset=stderr_offset,
        )
        if _is_final(observation[0]) and all(
            page["observation_closed"] and page["next_offset"] == page["available_end"]
            for page in (result["stdout"], result["stderr"])
        ):
            async with entry.notification_lock:
                entry.completion_observed = True
                if self._context is not None:
                    await self._context._steering.discard_notifications(
                        source="background_process", references=(entry.process_id,)
                    )
        return result

    async def info(
        self,
        process_id: str | None,
        *,
        alias: str | None,
        limit: int,
        processes: BoundProcessOperations | None = None,
    ) -> ProcessInfoSuccess | ProcessListSuccess:
        self._guard_execution()
        processes = processes or self._environment.processes
        if process_id is not None:
            entry = self._entry(process_id)
            if alias is not None:
                execution_id, _ = self._environment._mount_execution(alias)
                if alias != entry.alias or execution_id != entry.handle.execution_id:
                    raise EnvironmentInvocationError(
                        "Process reference conflicts with alias.", code="environment_request_invalid"
                    )
            inspected = await processes.inspect(entry.handle)
            self._adopt_info(entry, inspected)
            return {
                "ok": True,
                "process_id": process_id,
                "status": _project_status(entry.latest.status),
                "stdin_open": entry.latest.stdin_open,
            }
        async with self._admission_lock:
            self._assert_open()
            _, mount = self._environment._select_command_mount(alias=alias)
            result = await self._environment.processes.list(alias=mount.name, limit=limit)
            items: list[ProcessSummaryProjection] = []
            for info in result.processes:
                entry = next((item for item in self._entries.values() if item.handle == info.handle), None)
                if entry is None:
                    ref = self._reserve_reference()
                    entry = _ProcessEntry(
                        alias=mount.name, process_id=ref, handle=info.handle, latest=info, discovered=True
                    )
                    entry.model_visible.set()
                    self._entries[ref] = entry
                else:
                    self._adopt_info(entry, info)
                items.append(
                    {
                        "process_id": entry.process_id,
                        "status": _project_status(entry.latest.status),
                        "stdin_open": entry.latest.stdin_open,
                    }
                )
            return {"ok": True, "processes": items, "has_more": result.has_more}

    async def write_input(
        self,
        process_id: str,
        data: str,
        *,
        close_stdin: bool,
        processes: BoundProcessOperations | None = None,
    ) -> ProcessInputSuccess:
        self._guard_execution()
        processes = processes or self._environment.processes
        entry = self._entry(process_id)
        async with entry.stdin_lock:
            self._require_live(entry)
            baseline = entry.latest
            encoded = data.encode("utf-8")
            accepted_bytes = 0
            stdin_open = entry.latest.stdin_open
            if encoded:
                result = await processes.write_stdin(
                    entry.handle,
                    encoded,
                    close_after_write=close_stdin,
                )
                accepted_bytes = result.accepted_bytes
                stdin_open = result.stdin_open
            elif close_stdin:
                await processes.close_stdin(entry.handle)
                stdin_open = False
            if stdin_open is False and entry.latest.stdin_open is not False:
                entry.latest = entry.latest.model_copy(update={"stdin_open": False})
            try:
                inspected = await processes.inspect(entry.handle)
            except EnvironmentError:
                # A later observation failure cannot erase accepted input or invite replay.
                inspected = baseline.model_copy(
                    update={"status": ProcessStatus(phase="unknown"), "stdin_open": stdin_open}
                )
            self._adopt_info(entry, inspected)
        return {
            "ok": True,
            "process_id": process_id,
            "accepted_bytes": accepted_bytes,
            "stdin_open": entry.latest.stdin_open,
            "status": _project_status(entry.latest.status),
        }

    async def signal(
        self,
        process_id: str,
        signal: Literal["interrupt", "terminate", "kill"],
        *,
        processes: BoundProcessOperations | None = None,
    ) -> ProcessSignalSuccess:
        self._guard_execution()
        processes = processes or self._environment.processes
        entry = self._entry(process_id)
        async with entry.signal_lock:
            self._require_live(entry)
            if signal == "kill":
                result = await processes.kill(entry.handle)
                self._adopt_info(entry, result.process)
                accepted = True
            else:
                result = await processes.signal(entry.handle, signal)
                self._adopt_info(entry, result.process)
                accepted = result.accepted
        return {
            "ok": True,
            "process_id": process_id,
            "accepted": accepted,
            "stdin_open": entry.latest.stdin_open,
            "status": _project_status(entry.latest.status),
        }

    async def _observe(
        self,
        entry: _ProcessEntry,
        *,
        stdout_offset: int,
        stderr_offset: int,
        wait_seconds: float,
        max_inline_bytes: int = _DEFAULT_INLINE_BYTES,
        processes: BoundProcessOperations | None = None,
        final_capture: bool = False,
        deduplicate_status: bool = False,
    ) -> tuple[ProcessInfo, ProcessReadOutputResult]:
        processes = processes or self._environment.processes
        deadline = monotonic() + wait_seconds
        if wait_seconds > 0:
            try:
                waited = await processes.wait(
                    entry.handle,
                    condition="initial_terminal",
                    timeout_seconds=wait_seconds,
                )
                self._adopt_info(entry, waited)
            except EnvironmentError as exc:
                if exc.code != "environment_timeout":
                    raise
        output = await processes.read_output(
            entry.handle,
            stdout_start_offset=stdout_offset,
            stderr_start_offset=stderr_offset,
            wait_seconds=max(0, deadline - monotonic()) if _is_final(entry.latest) else 0,
            policy=EnvironmentOutputPolicy(
                max_inline_bytes=(
                    _DEFAULT_INLINE_BYTES
                    if final_capture
                    else _MAX_MODEL_OUTPUT_BYTES
                    if _is_final(entry.latest)
                    else max_inline_bytes
                ),
                max_output_bytes=SHELL_OUTPUT_BYTES if final_capture else _MAX_MODEL_OUTPUT_BYTES,
                overflow="truncate",
            ),
        )
        self._validate_output(
            entry,
            output,
            stdout_offset=stdout_offset,
            stderr_offset=stderr_offset,
        )
        if not final_capture:
            output = await self._complete_leading_character(entry, processes, output)
        observed = output.process.model_copy(
            update={
                "output": ProcessOutputSnapshot(
                    stdout=output.stdout.capture,
                    stderr=output.stderr.capture,
                )
            }
        )
        self._adopt_info(entry, observed)
        await self._emit_status(entry, deduplicate=deduplicate_status)
        return entry.latest, output

    async def _complete_leading_character(
        self, entry: _ProcessEntry, processes: BoundProcessOperations, output: ProcessReadOutputResult
    ) -> ProcessReadOutputResult:
        # Most pages already make progress. A native provider can cap a page at
        # fewer than four bytes, so fetch up to three more when the entire page
        # is an unfinished first character and its continuation already exists.
        for _ in range(3):
            pending: dict[str, int] = {}
            for name, stream in (("stdout", output.stdout), ("stderr", output.stderr)):
                if stream.chunks and not _stream_text_bytes(stream):
                    last = stream.chunks[-1]
                    end = last.start_offset + len(last.data)
                    if end < stream.capture.available_end:
                        pending[name] = end
            if not pending:
                break
            stdout_offset = pending.get("stdout", output.stdout.capture.available_end)
            stderr_offset = pending.get("stderr", output.stderr.capture.available_end)
            extra = await processes.read_output(
                entry.handle,
                stdout_start_offset=stdout_offset,
                stderr_start_offset=stderr_offset,
                policy=EnvironmentOutputPolicy(
                    max_inline_bytes=1, max_output_bytes=_MAX_MODEL_OUTPUT_BYTES, overflow="truncate"
                ),
            )
            self._validate_output(entry, extra, stdout_offset=stdout_offset, stderr_offset=stderr_offset)
            streams: dict[str, ProcessStreamRead] = {}
            for name, before, after in (
                ("stdout", output.stdout, extra.stdout),
                ("stderr", output.stderr, extra.stderr),
            ):
                if name in pending and after.chunks and after.chunks[0].start_offset == pending[name]:
                    streams[name] = after.model_copy(update={"chunks": (*before.chunks, *after.chunks)})
            if not streams:
                break
            output = output.model_copy(update={"process": extra.process, **streams})
        return output

    async def _watch(self, entry: _ProcessEntry) -> None:
        try:
            while not _is_final(entry.latest):
                await asyncio.sleep(_WATCH_POLL_INTERVAL_SECONDS)
                inspected = await self._environment.processes.inspect(entry.handle)
                self._adopt_info(entry, inspected)
                if inspected.status.phase == "missing":
                    return
            await entry.model_visible.wait()
            if self._entries.get(entry.process_id) is not entry or self._closed:
                return
            await self._emit_status(entry, callback=True)
            async with entry.notification_lock:
                if self._context is not None and not entry.completion_observed:
                    await self._context._steering.notify(
                        f"Background process {entry.process_id} has exited. Call shell_wait for available output.",
                        source="background_process",
                        references=(entry.process_id,),
                    )
        except asyncio.CancelledError:
            raise
        except Exception:
            # Readiness is advisory; only explicit wait/output requests may reconnect.
            return

    async def _retire(self, entry: _ProcessEntry) -> None:
        watcher = entry.watcher
        if watcher is not None and watcher is not asyncio.current_task() and not watcher.done():
            watcher.cancel()
            await asyncio.gather(watcher, return_exceptions=True)
        await self._release_owned_resources(entry)
        if self._entries.get(entry.process_id) is entry:
            self._entries.pop(entry.process_id, None)

    async def close(self) -> None:
        async with self._admission_lock:
            if self._close_task is None:
                self._closed = True
                self._close_task = asyncio.create_task(
                    self._close_owned(),
                    name=f"run-processes-{self._incarnation}-close",
                )
            close_task = self._close_task
        await _await_cleanup_shielded(close_task)

    async def _close_owned(self) -> None:
        entries = tuple(self._entries.values())
        failures: list[BaseException] = []
        for entry in entries:
            try:
                await self._release_observation(entry, teardown=True)
            except BaseException as exc:
                failures.append(exc)
            finally:
                if self._entries.get(entry.process_id) is entry:
                    self._entries.pop(entry.process_id, None)
        if failures:
            raise BaseExceptionGroup("Run-local process observation cleanup failed", failures)

    async def _release_observation(self, entry: _ProcessEntry, *, teardown: bool = False) -> None:
        watcher = entry.watcher
        if watcher is not None and watcher is not asyncio.current_task() and not watcher.done():
            watcher.cancel()
            await asyncio.gather(watcher, return_exceptions=True)
        await self._release_owned_resources(entry, teardown=teardown)

    async def _release_owned_resources(self, entry: _ProcessEntry, *, teardown: bool = False) -> None:
        try:
            if teardown:
                await self._environment.processes.cleanup(entry.handle)
            else:
                await self._environment.processes.release(entry.handle)
        except EnvironmentError as exc:
            if exc.code in {"environment_denied", "environment_stale_mount"} and entry.discovered:
                # Discovery itself creates no output attachment. Provider scope close
                # owns lazy observations without release authority or after retirement.
                return
            if exc.code != "environment_not_found":
                raise

    def _adopt_info(
        self,
        entry: _ProcessEntry,
        info: ProcessInfo,
    ) -> None:
        if info.handle != entry.handle:
            raise EnvironmentInvocationError(
                "The process provider returned a mismatched handle.",
                code="environment_provider_failure",
            )
        if entry.latest.status.phase in _TERMINAL_PHASES and info.status.phase not in _TERMINAL_PHASES:
            return
        if entry.latest.stdin_open is False and info.stdin_open is not False:
            info = info.model_copy(update={"stdin_open": False})
        if entry.latest.status.cleanup == "complete" and info.status.cleanup != "complete":
            info = info.model_copy(update={"status": entry.latest.status})
        entry.latest = info

    def _validate_output(
        self,
        entry: _ProcessEntry,
        output: ProcessReadOutputResult,
        *,
        stdout_offset: int,
        stderr_offset: int,
    ) -> None:
        if output.process.handle != entry.handle:
            raise EnvironmentInvocationError(
                "The process provider returned output for another handle.",
                code="environment_provider_failure",
            )
        _validate_stream(output.stdout, requested_offset=stdout_offset)
        _validate_stream(output.stderr, requested_offset=stderr_offset)
        if sum(len(chunk.data) for chunk in (*output.stdout.chunks, *output.stderr.chunks)) > (
            2 * _MAX_MODEL_OUTPUT_BYTES
        ):
            raise EnvironmentInvocationError(
                "The process provider exceeded Harness output bounds.",
                code="environment_provider_failure",
            )

    def _reserve_reference(self) -> str:
        if len(self._entries) >= _MAX_REFERENCE_ENTRIES:
            raise EnvironmentInvocationError(
                "The Run process reference limit has been reached.",
                code="environment_limit_exceeded",
                details={
                    "reason": "process_reference_limit",
                    "hint": "Inspect existing processes in this Run before starting another.",
                },
            )
        process_id = f"process-{self._incarnation}-{self._next_sequence}"
        self._next_sequence += 1
        return process_id

    def _entry(self, process_id: str) -> _ProcessEntry:
        self._assert_open()
        match = _REFERENCE_PATTERN.fullmatch(process_id)
        entry = self._entries.get(process_id) if match and match.group(1) == self._incarnation else None
        if entry is None:
            raise EnvironmentInvocationError(
                "The process reference is unknown in this Run.",
                code="environment_not_found",
                details={
                    "field": "process_id",
                    "reason": "unknown_reference",
                    "hint": "Use a process_id returned by shell_exec in this Run.",
                },
            )
        return entry

    @staticmethod
    def _require_live(entry: _ProcessEntry) -> None:
        if entry.latest.status.phase in _TERMINAL_PHASES:
            raise EnvironmentError(
                "The process is no longer running.",
                code="environment_conflict",
            )

    def _assert_open(self) -> None:
        if self._closed:
            raise EnvironmentError(
                "The Run process controller is closed.",
                code="environment_unavailable",
            )

    def _guard_execution(self) -> None:
        if self._execution_guard is not None:
            self._execution_guard()


def _validate_capture(capture: EnvironmentOutputCapture) -> None:
    if not (0 <= capture.available_start <= capture.available_end) or (
        capture.produced_bytes is not None and capture.available_end > capture.produced_bytes
    ):
        raise EnvironmentInvocationError(
            "The process provider returned an invalid retained-output range.",
            code="environment_provider_failure",
        )
    if capture.produced_bytes is not None and capture.captured_bytes > capture.produced_bytes:
        raise EnvironmentInvocationError(
            "The process provider returned invalid captured-output metadata.",
            code="environment_provider_failure",
        )


def _validate_stream(stream: ProcessStreamRead, *, requested_offset: int) -> None:
    capture = stream.capture
    _validate_capture(capture)
    if requested_offset > capture.available_end:
        raise EnvironmentError(
            "The requested output offset is beyond the retained range.",
            code="environment_cursor_invalid",
        )
    expected = max(requested_offset, capture.available_start)
    for chunk in stream.chunks:
        if chunk.start_offset != expected:
            raise EnvironmentInvocationError(
                "The process provider returned a non-contiguous output page.",
                code="environment_provider_failure",
            )
        expected += len(chunk.data)
        if expected > capture.available_end:
            raise EnvironmentInvocationError(
                "The process provider returned output outside its retained range.",
                code="environment_provider_failure",
            )


def _process_observation(
    process_id: str,
    observation: tuple[ProcessInfo, ProcessReadOutputResult],
    *,
    stdout_offset: int,
    stderr_offset: int,
    bound_output: bool = True,
    redact_output: bool = True,
) -> ProcessObservationSuccess:
    info, output = observation
    return _project_observation(
        process_id,
        info.status,
        info.stdin_open,
        output.stdout,
        output.stderr,
        stdout_offset=stdout_offset,
        stderr_offset=stderr_offset,
        bound_output=bound_output,
        redact_output=redact_output,
    )


def _shell_exec_result(
    alias: str,
    process_id: str | None,
    observation: tuple[ProcessInfo, ProcessReadOutputResult],
    *,
    bound_output: bool = True,
) -> ShellExecSuccess:
    projected = _process_observation(
        process_id or "",
        observation,
        stdout_offset=0,
        stderr_offset=0,
        bound_output=bound_output,
        # Resumable pages must fit the redacted text before committing their cursor.
        redact_output=process_id is not None,
    )
    result: ShellExecSuccess = {
        "alias": alias,
        "ok": True,
        "status": projected["status"],
        "stdin_open": projected["stdin_open"],
        "stdout": projected["stdout"],
        "stderr": projected["stderr"],
    }
    if process_id is not None:
        result["process_id"] = process_id
    return result


def _is_final(info: ProcessInfo) -> bool:
    return info.status.phase in _TERMINAL_PHASES


async def _await_cleanup_shielded(awaitable: Awaitable[object]) -> None:
    task = asyncio.ensure_future(awaitable)
    cancellation: asyncio.CancelledError | None = None
    while not task.done():
        try:
            await asyncio.shield(task)
        except asyncio.CancelledError as exc:
            if cancellation is None:
                cancellation = exc
    cleanup_error = task.exception()
    if cancellation is not None:
        if cleanup_error is not None:
            cancellation.add_note(f"Cleanup also failed with {type(cleanup_error).__name__}.")
        raise cancellation from cleanup_error
    if cleanup_error is not None:
        raise cleanup_error


__all__ = ["_PROCESS_OBSERVATION_ACTIONS", "_ProcessController", "_fit_stream_prefixes", "_project_status"]
