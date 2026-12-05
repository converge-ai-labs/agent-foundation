"""Persistent isolated POSIX Python child for running shipped guest helpers fast in tests."""

from __future__ import annotations

import asyncio
import atexit
import json
import subprocess
import sys
import threading

_WORKER_SCRIPT = """
import contextlib, io, json, os, sys

umask = int(sys.argv[1])
if umask >= 0:
    os.umask(umask)

real_in = sys.stdin
real_out = sys.stdout
compiled = {}

for line in real_in:
    req = json.loads(line)
    source = req["source"]
    argv = req["argv"]
    code = compiled.get(source)
    if code is None:
        code = compile(source, "<guest-helper>", "exec")
        compiled[source] = code
    out = io.StringIO()
    err = io.StringIO()
    rc = 0
    saved_argv = sys.argv
    sys.argv = argv
    try:
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            exec(code, {"__name__": "__main__"})
    except SystemExit as exc:
        if exc.code is None:
            rc = 0
        elif isinstance(exc.code, int):
            rc = exc.code
        else:
            err.write(str(exc.code))
            rc = 1
    except BaseException:
        import traceback
        traceback.print_exc(file=err)
        rc = 1
    finally:
        sys.argv = saved_argv
    real_out.write(json.dumps({"rc": rc, "stdout": out.getvalue(), "stderr": err.getvalue()}) + "\\n")
    real_out.flush()
"""


class _PersistentGuestWorker:
    def __init__(self, umask: int | None) -> None:
        self._umask = -1 if umask is None else umask
        self._lock = threading.Lock()
        self._proc: subprocess.Popen[str] | None = None
        atexit.register(self.close)

    def _ensure_started(self) -> subprocess.Popen[str]:
        if self._proc is None or self._proc.poll() is not None:
            self._proc = subprocess.Popen(
                [sys.executable, "-I", "-c", _WORKER_SCRIPT, str(self._umask)],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                text=True,
                encoding="utf-8",
            )
        return self._proc

    def run_sync(self, source: str, argv: list[str]) -> tuple[int, str, str]:
        with self._lock:
            proc = self._ensure_started()
            assert proc.stdin is not None and proc.stdout is not None
            proc.stdin.write(json.dumps({"source": source, "argv": argv}) + "\n")
            proc.stdin.flush()
            line = proc.stdout.readline()
            if not line:
                err = proc.stderr.read() if proc.stderr is not None else ""
                self.close()
                raise RuntimeError(f"Guest worker exited unexpectedly: {err}")
            reply = json.loads(line)
            return int(reply["rc"]), str(reply["stdout"]), str(reply["stderr"])

    def close(self) -> None:
        proc = self._proc
        self._proc = None
        if proc is not None and proc.poll() is None:
            try:
                if proc.stdin is not None:
                    proc.stdin.close()
                proc.terminate()
                proc.wait(timeout=2)
            except Exception:
                proc.kill()


_WORKERS: dict[int | None, _PersistentGuestWorker] = {}
_WORKERS_LOCK = threading.Lock()


def _worker_for(umask: int | None) -> _PersistentGuestWorker:
    with _WORKERS_LOCK:
        worker = _WORKERS.get(umask)
        if worker is None:
            worker = _PersistentGuestWorker(umask)
            _WORKERS[umask] = worker
        return worker


async def run_guest_helper(argv: list[str], timeout: float, *, umask: int | None = None) -> str:
    """Execute `[sys.executable, '-I', '-c', source, *args]` in a persistent isolated POSIX child."""
    if len(argv) >= 4 and argv[0] == sys.executable and argv[1] == "-I" and argv[2] == "-c":
        source = argv[3]
        helper_argv = ["-c", *argv[4:]]
        worker = _worker_for(umask)
        rc, stdout, stderr = await asyncio.wait_for(
            asyncio.to_thread(worker.run_sync, source, helper_argv),
            timeout,
        )
        assert rc == 0, stderr
        return stdout
    kwargs: dict[str, object] = {"stdout": asyncio.subprocess.PIPE, "stderr": asyncio.subprocess.PIPE}
    if umask is not None:
        kwargs["umask"] = umask
    process = await asyncio.create_subprocess_exec(*argv, **kwargs)  # type: ignore[arg-type]
    stdout_b, stderr_b = await asyncio.wait_for(process.communicate(), timeout)
    assert process.returncode == 0, stderr_b.decode()
    return stdout_b.decode()
