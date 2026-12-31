"""Bounded foreground shell and file helpers over each provider's native exec."""

import base64
import itertools
import json
from collections.abc import AsyncIterator, Awaitable, Callable, Mapping
from importlib.resources import files
from typing import BinaryIO, Protocol

from pydantic import JsonValue, TypeAdapter

from a13n_harness.environment.commands import (
    CommandRequest,
    ProcessOutputSnapshot,
    ProcessStatus,
    ShellCommand,
    ShellExecResult,
    unsupported_command_option,
)
from a13n_harness.environment.models import EnvironmentError, EnvironmentOperationReceipt
from a13n_harness.environment.retention import EnvironmentOutputCapture
from a13n_harness.environment.variables import with_defaults
from a13n_harness.providers.environment._guest_commands import collect_range, file_helper_source
from a13n_harness.providers.environment.native.configuration import CommandConfiguration

# Native exec returns the bounded stdout of one helper, with no retry after dispatch.
type Execute = Callable[[list[str], float], Awaitable[str]]
_OBJECT = TypeAdapter(dict[str, JsonValue])
_TEXT = TypeAdapter(str)
_INTEGER = TypeAdapter(int)
_BOOLEAN = TypeAdapter(bool)
_PRODUCED = TypeAdapter(tuple[int, int])


class FileTransfer(Protocol):
    def read_stream(self, path: str) -> AsyncIterator[bytes]: ...
    async def write_stream(self, path: str, source: BinaryIO, *, mode: int) -> None: ...


class NativeCommands:
    def __init__(
        self,
        execute: Execute,
        configuration: CommandConfiguration,
        generation: str,
        execution_id: str,
        *,
        transfer: FileTransfer | None = None,
    ):
        self.transfer = transfer
        self.execute = execute
        self.configuration = configuration
        self.generation = generation
        self.execution_id = execution_id
        self.closed = False
        self._counter = itertools.count(1)
        self._files = file_helper_source()
        self._shell = files("a13n_harness.providers.environment").joinpath("_guest", "command.py").read_text()

    async def helper(self, source: str, arguments: Mapping[str, object]) -> dict[str, JsonValue]:
        if self.closed:
            raise EnvironmentError("Native operations are closed.", code="environment_closed")
        result = await self.execute(
            [self.configuration.python, "-I", "-c", source, json.dumps(arguments)],
            self.configuration.request_timeout_seconds + 10,
        )
        try:
            value = _OBJECT.validate_json(result)
        except ValueError:
            raise EnvironmentError("Invalid native helper response.", code="environment_provider_failure") from None
        if isinstance(error := value.get("error"), str):
            raise EnvironmentError("Native file operation failed.", code=error)
        return value

    async def files(
        self, action: str, arguments: dict[str, JsonValue], *, mutation: bool = False
    ) -> dict[str, JsonValue]:
        del mutation
        configuration = self.configuration.model_dump(mode="json")
        if action == "read_text":
            # Leave room for base64 and page metadata under the 24 MiB command output ceiling.
            configuration["max_file_bytes"] = min(self.configuration.max_file_bytes, 16 * 1024 * 1024)
        return await self.helper(
            self._files, {"configuration": configuration, "action": action, "arguments": arguments}
        )

    def require_transfer(self) -> FileTransfer:
        if self.closed:
            raise EnvironmentError("Native operations are closed.", code="environment_closed")
        if self.transfer is None:
            raise EnvironmentError("Native file transport is unavailable.", code="environment_unsupported")
        return self.transfer

    async def read_stream(self, path: str) -> AsyncIterator[bytes]:
        from a13n_harness.environment._streams import closing_stream

        async with closing_stream(self.require_transfer().read_stream(path)) as stream:
            async for chunk in stream:
                yield chunk

    async def read_range(self, path: str, offset: int, length: int) -> bytes:
        value = await self.files("resolve", {"path": path, "regular_file": True})
        native = _TEXT.validate_python(value["path"])
        return await collect_range(self.read_stream(native), offset, length)

    async def write_stream(self, path: str, source: BinaryIO) -> None:
        transfer = self.require_transfer()
        # Preserve the guest-created candidate's permissions when an upload API
        # replaces its inode. Never publish a candidate owned by another user.
        before = await self.helper(
            "import json,os,stat,sys; p=json.loads(sys.argv[1])['path']; s=os.lstat(p); "
            "assert stat.S_ISREG(s.st_mode) and s.st_uid==os.geteuid(); "
            "print(json.dumps({'mode':stat.S_IMODE(s.st_mode),'uid':s.st_uid}))",
            {"path": path},
        )
        mode = _INTEGER.validate_python(before["mode"])
        await transfer.write_stream(path, source, mode=mode)
        await self.helper(
            "import json,os,stat,sys; r=json.loads(sys.argv[1]); s=os.lstat(r['path']); "
            "assert stat.S_ISREG(s.st_mode) and s.st_uid==r['uid']; "
            "os.chmod(r['path'],r['mode']); print('{}')",
            {"path": path, "mode": mode, "uid": before["uid"]},
        )

    def receipt(self) -> EnvironmentOperationReceipt:
        return EnvironmentOperationReceipt(
            execution_id=self.execution_id,
            observed_generation=self.generation,
            operation_id=f"operation-{next(self._counter)}",
            stage="completed",
            outcome="succeeded",
        )

    async def exec(self, request: CommandRequest) -> ShellExecResult:
        request = with_defaults(request, self.configuration.environment)
        config = self.configuration
        request.limits.require_supported("wall_time_seconds")
        request.require_configured_network()
        if request.initial_stdin is not None:
            raise unsupported_command_option("initial_stdin", "Use an environment that accepts initial command input.")
        if request.keep_stdin_open:
            raise unsupported_command_option("keep_stdin_open", "Use an environment with interactive stdin.")
        if request.output_policy.overflow == "retain":
            raise unsupported_command_option(
                "output_policy.overflow", "Use an environment that supports retained output."
            )
        command = request.command
        if isinstance(command, ShellCommand):
            command.require_default_profile()
            argv = [config.shell, "-lc" if command.login else "-c", command.script]
        else:
            argv = [command.executable, *command.arguments]
        cwd = (await self.files("resolve", {"path": request.cwd or config.root}))["path"]
        timeout = min(
            request.limits.wall_time_seconds or config.request_timeout_seconds, config.request_timeout_seconds
        )
        limit = min(
            request.output_policy.max_inline_bytes, request.output_policy.max_output_bytes, config.max_output_bytes
        )
        value = await self.helper(
            self._shell,
            {
                "argv": argv,
                "cwd": cwd,
                "env": dict(request.environment.set),
                "unset": list(request.environment.unset),
                "timeout": timeout,
                "limit": limit,
            },
        )
        try:
            stdout = base64.b64decode(str(value["stdout"]), validate=True)
            stderr = base64.b64decode(str(value["stderr"]), validate=True)
            produced = _PRODUCED.validate_python(value["produced"])
            exit_code = _INTEGER.validate_python(value["exit_code"])
            timed_out = _BOOLEAN.validate_python(value["timed_out"])
        except (ValueError, KeyError):
            raise EnvironmentError("Invalid command response.", code="environment_provider_failure") from None
        if request.output_policy.overflow == "fail" and any(n > limit for n in produced):
            raise EnvironmentError("Command output exceeded its bound.", code="environment_output_limit")
        captures = tuple(
            _capture(data, count, complete=not timed_out)
            for data, count in zip((stdout, stderr), produced, strict=True)
        )
        status = ProcessStatus(
            phase="timed_out" if timed_out else "exited",
            exit_code=exit_code,
            termination_reason="timeout" if timed_out else "exit",
            cleanup="complete" if value.get("cleanup") == "complete" else "failed",
        )
        receipt = self.receipt()
        if timed_out:
            receipt = receipt.model_copy(update={"outcome": "timed_out"})
        return ShellExecResult(
            status=status, output=ProcessOutputSnapshot(stdout=captures[0], stderr=captures[1]), receipt=receipt
        )


def _capture(data: bytes, produced: int, *, complete: bool) -> EnvironmentOutputCapture:
    truncated = produced > len(data)
    return EnvironmentOutputCapture(
        kind="truncated" if truncated else "inline" if data else "empty",
        coverage="complete" if complete else "partial",
        observation_closed=True,
        producer_complete=complete,
        content_complete=complete and not truncated,
        produced_bytes=produced if complete else None,
        captured_bytes=len(data),
        dropped_bytes=produced - len(data) if complete else None,
        inline=data,
        available_end=len(data),
    )
