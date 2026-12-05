from __future__ import annotations

import asyncio
import json
import os
import select
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time
from pathlib import Path

_ZYGOTE_SERVER = r"""
import atexit
import importlib.metadata
import io
import json
import os
import socket
import struct
import sys
import traceback

os.fsync = lambda fd: None
_EPS = importlib.metadata.entry_points()
def _cached_ep(**params):
    return _EPS.select(**params) if params else _EPS
importlib.metadata.entry_points = _cached_ep

from a13n_harness_ui import app_plugins, model_catalog
from a13n_harness_ui.connectors import catalog as _conn_catalog
from a13n_harness_ui.model_providers import catalog as _mp_catalog
app_plugins.entry_points = _cached_ep
_conn_catalog.entry_points = _cached_ep
_mp_catalog.entry_points = _cached_ep

# Pre-import heavy runtime modules once in the clean single-threaded zygote
# so forked OS children inherit the warm module graph without paying cold-import cost.
import anyio
import httpx2
import a13n_harness_ui.acp_server
import a13n_harness_ui.acp_stdio
import a13n_harness_ui.app
import a13n_harness_ui.cli
import a13n_harness_ui.mcp_oauth.service
import a13n_harness_ui.model_accounts.api_keys
import a13n_harness_ui.model_accounts.chatgpt
import a13n_harness_ui.model_accounts.copilot
import a13n_harness_ui.storage.database
import a13n_harness_ui.storage.mcp_oauth
import a13n_harness_ui.webui
import pydantic_ai.models.function
from a13n_harness.pricing import get_default_pricing_catalog

get_default_pricing_catalog()

async def _bundled_models():
    return model_catalog.bundled_models()
model_catalog.fetch_directory = _bundled_models


def _run_child(req, received_fds):
    # Ensure none of the received descriptors collide with 0, 1, 2.
    safe_fds = []
    for fd in received_fds:
        while fd < 3:
            fd = os.dup(fd)
        safe_fds.append(fd)

    fd_iter = iter(safe_fds)
    stdio_modes = req["stdio"]
    stdio_fds = []
    for mode in stdio_modes:
        if mode == "fd":
            stdio_fds.append(next(fd_iter))
        else:
            stdio_fds.append(None)
    extra_fds = list(fd_iter)

    devnull_r = devnull_w = None
    try:
        for target, (mode, src) in enumerate(zip(stdio_modes, stdio_fds, strict=True)):
            if mode == "fd":
                os.dup2(src, target)
                os.close(src)
            elif mode == "devnull":
                if target == 0:
                    devnull_r = os.open(os.devnull, os.O_RDONLY)
                    os.dup2(devnull_r, 0)
                else:
                    if devnull_w is None:
                        devnull_w = os.open(os.devnull, os.O_WRONLY)
                    os.dup2(devnull_w, target)
    finally:
        if devnull_r is not None:
            os.close(devnull_r)
        if devnull_w is not None:
            os.close(devnull_w)

    sys.stdin = io.TextIOWrapper(io.BufferedReader(io.FileIO(0, "rb", closefd=False)), encoding="utf-8", errors="replace")
    sys.stdout = io.TextIOWrapper(io.BufferedWriter(io.FileIO(1, "wb", closefd=False)), encoding="utf-8", errors="replace", line_buffering=True)
    sys.stderr = io.TextIOWrapper(io.BufferedWriter(io.FileIO(2, "wb", closefd=False)), encoding="utf-8", errors="replace", line_buffering=True)

    env = req.get("env")
    if env is not None:
        os.environ.clear()
        os.environ.update(env)
    for env_name, extra_idx in req.get("extra_fd_env", []):
        fd_val = extra_fds[extra_idx]
        os.set_inheritable(fd_val, True)
        os.environ[env_name] = str(fd_val)

    argv = list(req.get("argv", ["-c"]))
    for argv_idx, extra_idx in req.get("extra_fd_argv", []):
        fd_val = extra_fds[extra_idx]
        os.set_inheritable(fd_val, True)
        argv[argv_idx] = str(fd_val)
    sys.argv = argv

    cwd = req.get("cwd")
    if cwd is not None:
        os.chdir(cwd)

    # Reset atexit handlers inherited from the zygote so only child-registered handlers run.
    atexit._clear()

    rc = 0
    try:
        exec(compile(req["code"], "<zygote-child>", "exec"), {"__name__": "__main__"})
    except SystemExit as exc:
        if exc.code is None:
            rc = 0
        elif isinstance(exc.code, int):
            rc = exc.code
        else:
            print(exc.code, file=sys.stderr)
            rc = 1
    except KeyboardInterrupt:
        rc = 130
    except BaseException:
        traceback.print_exc(file=sys.stderr)
        rc = 1
    finally:
        try:
            atexit._run_exitfuncs()
        except BaseException:
            traceback.print_exc(file=sys.stderr)
        for stream in (sys.stdout, sys.stderr):
            try:
                stream.flush()
            except BaseException:
                pass
        os._exit(rc)


def _recv_exact(conn, n):
    buf = bytearray()
    while len(buf) < n:
        chunk = conn.recv(n - len(buf))
        if not chunk:
            return b""
        buf.extend(chunk)
    return bytes(buf)


sock_path = sys.argv[1]
srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
srv.bind(sock_path)
srv.listen(16)
print("ZYGOTE_READY", flush=True)

while True:
    conn, _ = srv.accept()
    with conn:
        try:
            hdr, fds, _flags, _addr = socket.recv_fds(conn, 4, 16)
            if len(hdr) < 4:
                continue
            length = struct.unpack("!I", hdr)[0]
            msg = _recv_exact(conn, length)
            if len(msg) < length:
                for fd in fds:
                    os.close(fd)
                continue
            req = json.loads(msg.decode("utf-8"))
            cmd = req.get("cmd")
            if cmd == "poll":
                pid = req["pid"]
                try:
                    waited_pid, status = os.waitpid(pid, os.WNOHANG)
                    rc = None if waited_pid == 0 else os.waitstatus_to_exitcode(status)
                except ChildProcessError:
                    rc = 0
                conn.sendall(json.dumps({"returncode": rc}).encode("utf-8") + b"\n")
                continue
            if cmd == "wait":
                pid = req["pid"]
                try:
                    _, status = os.waitpid(pid, 0)
                    rc = os.waitstatus_to_exitcode(status)
                except ChildProcessError:
                    rc = 0
                conn.sendall(json.dumps({"returncode": rc}).encode("utf-8") + b"\n")
                continue
            if cmd == "spawn":
                pid = os.fork()
                if pid == 0:
                    srv.close()
                    conn.close()
                    _run_child(req, fds)
                else:
                    for fd in fds:
                        os.close(fd)
                    conn.sendall(json.dumps({"pid": pid}).encode("utf-8") + b"\n")
        except Exception:
            traceback.print_exc(file=sys.stderr)
"""


class PosixZygote:
    """Single-threaded pre-imported POSIX zygote that forks real isolated OS child processes on demand."""

    def __init__(self) -> None:
        self._tmpdir = Path(tempfile.mkdtemp(prefix="harness-ui-zygote-"))
        self.sock_path = self._tmpdir / "z.sock"
        zygote_env = {**os.environ, "OBJC_DISABLE_INITIALIZE_FORK_SAFETY": "YES"}
        self._proc = subprocess.Popen(
            [sys.executable, "-u", "-c", _ZYGOTE_SERVER, str(self.sock_path)],
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            env=zygote_env,
        )
        assert self._proc.stdout is not None
        ready = self._proc.stdout.readline().strip()
        if ready != "ZYGOTE_READY":
            err = self._proc.stderr.read() if self._proc.stderr else ""
            self._proc.kill()
            raise RuntimeError(f"POSIX zygote failed to start: {ready!r}\n{err}")

    def close(self) -> None:
        self._proc.terminate()
        try:
            self._proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            self._proc.kill()
            self._proc.wait(timeout=5)
        if self.sock_path.exists():
            self.sock_path.unlink()
        try:
            self._tmpdir.rmdir()
        except OSError:
            pass

    def spawn(
        self,
        code: str,
        *,
        argv: list[str] | tuple[str, ...] = ("-c",),
        env: dict[str, str] | None = None,
        cwd: str | Path | None = None,
        stdin_fd: int | None = None,
        stdout_fd: int | None = None,
        stderr_fd: int | None = None,
        extra_fds: tuple[int, ...] = (),
        extra_fd_env: list[tuple[str, int]] = (),
        extra_fd_argv: list[tuple[int, int]] = (),
    ) -> int:
        stdio_modes: list[str] = []
        fds_to_send: list[int] = []
        for fd in (stdin_fd, stdout_fd, stderr_fd):
            if fd is None:
                stdio_modes.append("devnull")
            else:
                stdio_modes.append("fd")
                fds_to_send.append(fd)
        fds_to_send.extend(extra_fds)
        req = {
            "cmd": "spawn",
            "code": code,
            "argv": list(argv),
            "env": env,
            "cwd": str(cwd) if cwd is not None else None,
            "stdio": stdio_modes,
            "extra_fd_env": list(extra_fd_env),
            "extra_fd_argv": list(extra_fd_argv),
        }
        payload = json.dumps(req).encode("utf-8")
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as ctl:
            ctl.settimeout(30)
            ctl.connect(str(self.sock_path))
            socket.send_fds(ctl, [struct.pack("!I", len(payload))], fds_to_send)
            ctl.sendall(payload)
            resp = json.loads(ctl.makefile(encoding="utf-8").readline())
            return int(resp["pid"])

    def poll(self, pid: int, *, timeout: float = 5.0) -> int | None:
        payload = json.dumps({"cmd": "poll", "pid": pid}).encode("utf-8")
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as ctl:
            ctl.settimeout(timeout)
            ctl.connect(str(self.sock_path))
            socket.send_fds(ctl, [struct.pack("!I", len(payload))], [])
            ctl.sendall(payload)
            resp = json.loads(ctl.makefile(encoding="utf-8").readline())
            rc = resp["returncode"]
            return None if rc is None else int(rc)

    def wait(self, pid: int, *, timeout: float = 30.0) -> int:
        payload = json.dumps({"cmd": "wait", "pid": pid}).encode("utf-8")
        with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as ctl:
            ctl.settimeout(timeout)
            ctl.connect(str(self.sock_path))
            socket.send_fds(ctl, [struct.pack("!I", len(payload))], [])
            ctl.sendall(payload)
            resp = json.loads(ctl.makefile(encoding="utf-8").readline())
            return int(resp["returncode"])

    async def async_wait(self, pid: int, *, timeout: float = 30.0) -> int:
        return await asyncio.to_thread(self.wait, pid, timeout=timeout)

    def kill(self, pid: int, sig: int = signal.SIGKILL) -> None:
        try:
            os.kill(pid, sig)
        except ProcessLookupError:
            pass

    def run(
        self,
        code: str,
        *,
        argv: list[str] | tuple[str, ...] = ("-c",),
        env: dict[str, str] | None = None,
        cwd: str | Path | None = None,
        timeout: float = 30.0,
    ) -> subprocess.CompletedProcess[bytes]:
        out_r, out_w = os.pipe()
        err_r, err_w = os.pipe()
        pid = None
        try:
            pid = self.spawn(
                code,
                argv=argv,
                env=env,
                cwd=cwd,
                stdout_fd=out_w,
                stderr_fd=err_w,
            )
        finally:
            os.close(out_w)
            os.close(err_w)

        os.set_blocking(out_r, False)
        os.set_blocking(err_r, False)
        stdout_buf = bytearray()
        stderr_buf = bytearray()
        open_fds = {out_r: stdout_buf, err_r: stderr_buf}
        deadline = time.monotonic() + timeout
        try:
            while open_fds:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    self.kill(pid, signal.SIGKILL)
                    raise subprocess.TimeoutExpired(cmd=list(argv), timeout=timeout)
                readable, _, _ = select.select(list(open_fds), [], [], min(remaining, 0.25))
                for fd in readable:
                    chunk = os.read(fd, 65536)
                    if not chunk:
                        os.close(fd)
                        open_fds.pop(fd)
                    else:
                        open_fds[fd].extend(chunk)
        finally:
            for fd in list(open_fds):
                os.close(fd)
        rc = self.wait(pid, timeout=max(1.0, deadline - time.monotonic()))
        return subprocess.CompletedProcess(list(argv), rc, bytes(stdout_buf), bytes(stderr_buf))

    async def async_run(
        self,
        code: str,
        *,
        argv: list[str] | tuple[str, ...] = ("-c",),
        env: dict[str, str] | None = None,
        cwd: str | Path | None = None,
        timeout: float = 30.0,
    ) -> subprocess.CompletedProcess[bytes]:
        return await asyncio.to_thread(self.run, code, argv=argv, env=env, cwd=cwd, timeout=timeout)

    def popen(
        self,
        code: str,
        *,
        argv: list[str] | tuple[str, ...] = ("-c",),
        env: dict[str, str] | None = None,
        cwd: str | Path | None = None,
        merge_stderr: bool = False,
        extra_fds: tuple[int, ...] = (),
        extra_fd_env: list[tuple[str, int]] = (),
        extra_fd_argv: list[tuple[int, int]] = (),
    ) -> ZygoteProcess:
        out_r, out_w = os.pipe()
        err_r = err_w = None
        if merge_stderr:
            err_w = os.dup(out_w)
        else:
            err_r, err_w = os.pipe()
        try:
            pid = self.spawn(
                code,
                argv=argv,
                env=env,
                cwd=cwd,
                stdout_fd=out_w,
                stderr_fd=err_w,
                extra_fds=extra_fds,
                extra_fd_env=extra_fd_env,
                extra_fd_argv=extra_fd_argv,
            )
        finally:
            os.close(out_w)
            if err_w is not None:
                os.close(err_w)
        return ZygoteProcess(self, pid, out_r, err_r)

    async def open_async(
        self,
        code: str,
        *,
        argv: list[str] | tuple[str, ...] = ("-c",),
        env: dict[str, str] | None = None,
        cwd: str | Path | None = None,
        stdin_fd: int | None = None,
        extra_fds: tuple[int, ...] = (),
        extra_fd_env: list[tuple[str, int]] = (),
        extra_fd_argv: list[tuple[int, int]] = (),
        limit: int = 65536,
    ) -> ZygoteAsyncProcess:
        in_r = in_w = None
        if stdin_fd is None:
            in_r, in_w = os.pipe()
        out_r, out_w = os.pipe()
        err_r, err_w = os.pipe()
        try:
            pid = self.spawn(
                code,
                argv=argv,
                env=env,
                cwd=cwd,
                stdin_fd=stdin_fd if stdin_fd is not None else in_r,
                stdout_fd=out_w,
                stderr_fd=err_w,
                extra_fds=extra_fds,
                extra_fd_env=extra_fd_env,
                extra_fd_argv=extra_fd_argv,
            )
        finally:
            if in_r is not None:
                os.close(in_r)
            os.close(out_w)
            os.close(err_w)

        loop = asyncio.get_running_loop()
        stdin_writer: asyncio.StreamWriter | None = None
        if in_w is not None:
            in_file = os.fdopen(in_w, "wb", buffering=0)
            in_proto = asyncio.StreamReaderProtocol(asyncio.StreamReader())
            in_transport, _ = await loop.connect_write_pipe(lambda: in_proto, in_file)
            stdin_writer = asyncio.StreamWriter(in_transport, in_proto, None, loop)

        stdout_reader = asyncio.StreamReader(limit=limit)
        out_file = os.fdopen(out_r, "rb", buffering=0)
        await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(stdout_reader), out_file)

        stderr_reader = asyncio.StreamReader(limit=limit)
        err_file = os.fdopen(err_r, "rb", buffering=0)
        await loop.connect_read_pipe(lambda: asyncio.StreamReaderProtocol(stderr_reader), err_file)

        return ZygoteAsyncProcess(self, pid, stdin_writer, stdout_reader, stderr_reader)


class ZygoteProcess:
    def __init__(self, zygote: PosixZygote, pid: int, out_r: int, err_r: int | None) -> None:
        self._zygote = zygote
        self.pid = pid
        self._out_r: int | None = out_r
        self._err_r: int | None = err_r
        self.returncode: int | None = None

    def send_signal(self, sig: int) -> None:
        self._zygote.kill(self.pid, sig)

    def terminate(self) -> None:
        self._zygote.kill(self.pid, signal.SIGTERM)

    def kill(self) -> None:
        self._zygote.kill(self.pid, signal.SIGKILL)

    def poll(self) -> int | None:
        return self.returncode

    def wait(self, timeout: float = 30.0) -> int:
        if self.returncode is None:
            self.returncode = self._zygote.wait(self.pid, timeout=timeout)
        for attr in ("_out_r", "_err_r"):
            fd = getattr(self, attr)
            if fd is not None:
                os.close(fd)
                setattr(self, attr, None)
        return self.returncode

    def communicate(self, timeout: float = 30.0) -> tuple[str, str]:
        open_fds: dict[int, bytearray] = {}
        out_buf = bytearray()
        err_buf = bytearray()
        if self._out_r is not None:
            os.set_blocking(self._out_r, False)
            open_fds[self._out_r] = out_buf
            self._out_r = None
        if self._err_r is not None:
            os.set_blocking(self._err_r, False)
            open_fds[self._err_r] = err_buf
            self._err_r = None
        deadline = time.monotonic() + timeout
        try:
            while open_fds:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise subprocess.TimeoutExpired(cmd=["zygote-child"], timeout=timeout)
                readable, _, _ = select.select(list(open_fds), [], [], min(remaining, 0.25))
                for fd in readable:
                    chunk = os.read(fd, 65536)
                    if not chunk:
                        os.close(fd)
                        open_fds.pop(fd)
                    else:
                        open_fds[fd].extend(chunk)
        finally:
            for fd in list(open_fds):
                os.close(fd)
        self.wait(timeout=max(1.0, deadline - time.monotonic()))
        return out_buf.decode("utf-8", errors="replace"), err_buf.decode("utf-8", errors="replace")


class ZygoteAsyncProcess:
    def __init__(
        self,
        zygote: PosixZygote,
        pid: int,
        stdin: asyncio.StreamWriter | None,
        stdout: asyncio.StreamReader,
        stderr: asyncio.StreamReader,
    ) -> None:
        self._zygote = zygote
        self.pid = pid
        self.stdin = stdin
        self.stdout = stdout
        self.stderr = stderr
        self.returncode: int | None = None

    def kill(self) -> None:
        self._zygote.kill(self.pid, signal.SIGKILL)

    async def wait(self) -> int:
        if self.returncode is None:
            self.returncode = await self._zygote.async_wait(self.pid)
        return self.returncode

    async def communicate(self) -> tuple[bytes, bytes]:
        if self.stdin is not None and not self.stdin.is_closing():
            self.stdin.close()
        out, err, _ = await asyncio.gather(self.stdout.read(), self.stderr.read(), self.wait())
        return out, err
