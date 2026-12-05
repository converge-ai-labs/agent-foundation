"""Fork the shipped POSIX guest helpers from a warm, single-threaded interpreter."""

from __future__ import annotations

import asyncio
import atexit
import json
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from contextlib import suppress

_WORKER_SCRIPT = """
import contextlib, io, json, os, signal, socket, sys, traceback

peer = socket.socket(fileno=int(sys.argv[1]))
compiled = {}


def run(req, code):
    out, err = io.StringIO(), io.StringIO()
    rc = 0
    try:
        os.chdir(req["cwd"])
        os.environ.clear()
        os.environ.update(req["env"])
        if req["umask"] is not None:
            os.umask(req["umask"])
        sys.argv = req["argv"]
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            exec(code, {"__name__": "__main__"})
    except SystemExit as exc:
        if isinstance(exc.code, int):
            rc = exc.code
        elif exc.code is not None:
            err.write(str(exc.code))
            rc = 1
    except BaseException:
        traceback.print_exc(file=err)
        rc = 1
    return rc, out.getvalue(), err.getvalue()


def stop(*_):
    raise SystemExit(0)


signal.signal(signal.SIGTERM, stop)


with peer.makefile("rb") as requests:
    for line in requests:
        req = json.loads(line)
        source = req["source"]
        code = compiled.get(source)
        if code is None:
            code = compiled[source] = compile(source, "<guest-helper>", "exec")
        # Do not exit between the fork and installing the wait cleanup.
        previous_mask = signal.pthread_sigmask(signal.SIG_BLOCK, {signal.SIGTERM})
        pid = os.fork()
        if pid == 0:
            signal.signal(signal.SIGTERM, signal.SIG_DFL)
            signal.pthread_sigmask(signal.SIG_SETMASK, previous_mask)
            try:
                reply = run(req, code)
                peer.sendall(json.dumps(reply).encode() + b"\\n")
            except BaseException:
                traceback.print_exc()
                os._exit(1)
            os._exit(0)
        try:
            signal.pthread_sigmask(signal.SIG_SETMASK, previous_mask)
            _, status = os.waitpid(pid, 0)
        except SystemExit:
            with contextlib.suppress(ChildProcessError):
                if os.waitpid(pid, os.WNOHANG)[0] == 0:
                    with contextlib.suppress(ProcessLookupError):
                        os.kill(pid, signal.SIGKILL)
                    os.waitpid(pid, 0)
            raise
        if status:
            raise SystemExit(os.waitstatus_to_exitcode(status))
"""


class _GuestWorker:
    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[bytes] | None = None
        self._peer: socket.socket | None = None
        atexit.register(self.close)

    def _start(self) -> socket.socket:
        self.close()
        peer, child = socket.socketpair()
        try:
            with child:
                self._proc = subprocess.Popen(
                    [sys.executable, "-I", "-c", _WORKER_SCRIPT, str(child.fileno())],
                    pass_fds=(child.fileno(),),
                    start_new_session=True,
                )
        except BaseException:
            peer.close()
            raise
        self._peer = peer
        return peer

    def run(self, argv: list[str], timeout: float, umask: int | None) -> str:
        deadline = time.monotonic() + timeout
        request = json.dumps(
            {"source": argv[3], "argv": ["-c", *argv[4:]], "cwd": os.getcwd(), "env": dict(os.environ), "umask": umask}
        ).encode()
        if not self._lock.acquire(timeout=max(0, deadline - time.monotonic())):
            raise TimeoutError("Waiting for the guest worker")
        try:
            peer = self._peer or self._start()

            def arm_timeout() -> None:
                remaining = deadline - time.monotonic()
                if remaining <= 0:
                    raise TimeoutError("Guest helper timed out")
                peer.settimeout(remaining)

            arm_timeout()
            peer.sendall(request + b"\n")
            reply = bytearray()
            while not reply.endswith(b"\n"):
                arm_timeout()
                data = peer.recv(65536)
                if not data:
                    raise RuntimeError("Guest worker exited without a reply")
                reply.extend(data)
            rc, stdout, stderr = json.loads(reply)
        except BaseException:
            # A stuck request must not leave a partial reply in the next caller's stream.
            self.close()
            raise
        finally:
            self._lock.release()
        assert rc == 0, stderr
        return stdout

    def close(self) -> None:
        if self._peer is not None:
            self._peer.close()
            self._peer = None
        if self._proc is not None:
            self._proc.terminate()
            try:
                self._proc.wait(timeout=1)
            except subprocess.TimeoutExpired:
                with suppress(ProcessLookupError):
                    os.killpg(self._proc.pid, signal.SIGKILL)
                self._proc.wait()
            self._proc = None


_WORKER = _GuestWorker()


async def run_guest_helper(argv: list[str], timeout: float, *, umask: int | None = None, cold: bool = False) -> str:
    if not cold and os.name == "posix" and argv[:3] == [sys.executable, "-I", "-c"]:
        # Apply the IO deadline in the worker thread so cancellation never leaves it holding the lock indefinitely.
        return await asyncio.to_thread(_WORKER.run, argv, timeout, umask)
    process = await asyncio.create_subprocess_exec(
        *argv,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
        **({"umask": umask} if umask is not None else {}),
    )
    try:
        stdout, stderr = await asyncio.wait_for(process.communicate(), timeout)
    finally:
        if process.returncode is None:
            with suppress(ProcessLookupError):
                process.kill()
            await process.wait()
    assert process.returncode == 0, stderr.decode()
    return stdout.decode()
