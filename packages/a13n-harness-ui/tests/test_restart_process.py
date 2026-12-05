from __future__ import annotations

import json
import os
import signal
import socket
from contextlib import contextmanager
from pathlib import Path

import httpx
import pytest

from .app_test_support import _write_configuration

# Real OS child process code forked from the shared single-threaded POSIX zygote
# (each child has its own PID, address space, SQLite handles, and asyncio loop)
# so SIGTERM/SIGKILL restart recovery tests real OS process termination without
# paying cold Python import cost.
_CHILD_CODE = r"""
import asyncio
import json
import os
import socket
import sys
from contextlib import asynccontextmanager
from pathlib import Path

from a13n_harness_ui.app import HarnessUiApp, open_harness_ui_app
from a13n_harness_ui.model_runtime import HarnessUiModelResolver
from a13n_harness_ui.root_run import RootRunCoordinator
from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
from a13n_harness_ui.storage import database as _db_mod, objects as _obj_mod
from a13n_harness_ui.webui import WebUIServer, run
from a13n_harness.codeact.state import CodeActStateOwner
from anyio import sleep_forever
from pydantic_ai.messages import ToolReturnPart, UserPromptPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from sqlalchemy import event as _sa_event

async def _idle(self):
    await sleep_forever()

HarnessUiApp._prune_storage_periodically = _idle
HarnessUiApp._maintain_read_models = _idle
_obj_mod._iter_canonical_json = lambda value, *, sort_keys=True: iter((_obj_mod._canonical_json(value, sort_keys=sort_keys),))
_obj_mod.ImmutableObjectStore._verify_stage_stream = lambda self, path, *, expected_size, digests: True
_orig_create_engine = _db_mod._create_engine
def _fast_create_engine(path, settings):
    engine = _orig_create_engine(path, settings)
    @_sa_event.listens_for(engine.sync_engine, "connect")
    def _pragmas(conn, _rec):
        cur = conn.cursor()
        try:
            cur.execute("PRAGMA synchronous=OFF")
            cur.execute("PRAGMA temp_store=MEMORY")
        finally:
            cur.close()
    return engine
_db_mod._create_engine = _fast_create_engine
class _NoopMigrator:
    def __init__(self, path, *, busy_timeout_seconds=5.0): pass
    def upgrade(self): pass
    def verify_current(self): pass
_db_mod.DatabaseMigrator = _NoopMigrator
_db_mod._run_protected = lambda path, op: None

_orig_handle_exit = WebUIServer.handle_exit
def _fast_handle_exit(self, sig, frame):
    _orig_handle_exit(self, sig, frame)
    ev = getattr(self, "_fast_exit_event", None)
    if ev is not None:
        ev.set()
WebUIServer.handle_exit = _fast_handle_exit
async def _fast_main_loop(self):
    ev = asyncio.Event()
    self._fast_exit_event = ev
    if not self.should_exit:
        await ev.wait()
WebUIServer.main_loop = _fast_main_loop

root_str, mode, port_str, listen_fd_str, events_fd_str = sys.argv[1:6]
os.environ["HOME"] = root_str
os.environ["USERPROFILE"] = root_str

root = Path(root_str)
port = int(port_str)
events = socket.socket(fileno=int(events_fd_str))

def announce(event):
    events.sendall(event.encode() + b"\n")

inherited_sock = socket.socket(fileno=int(listen_fd_str))
inherited_sock.listen(128)
inherited_sock.set_inheritable(True)
orig_serve = WebUIServer.serve
async def serve_inherited(self, sockets=None):
    return await orig_serve(self, sockets=[inherited_sock])
WebUIServer.serve = serve_inherited

startup = WebUIServer.startup
async def trigger_ready(self, sockets=None):
    await startup(self, sockets)
    if self.started:
        announce("ready")
WebUIServer.startup = trigger_ready

publish = RootRunCoordinator._publish_change
async def publish_change(self, operation, **kwargs):
    await publish(self, operation, **kwargs)
    if operation.done.is_set() and operation.status.value == "completed":
        announce("settled")
RootRunCoordinator._publish_change = publish_change

owner = None
original_store = CodeActStateOwner.store
async def store(self, key, value, config):
    with (root / "effects.jsonl").open("a") as log:
        log.write(json.dumps({"key": key}) + "\n")
    if key == "uncertain-effect":
        announce("uncertain")
        await asyncio.Event().wait()
    await original_store(self, key, value, config)
CodeActStateOwner.store = store

async def stream(messages, info):
    if any(isinstance(p, UserPromptPart) and "Start an uncertain tool" in str(p.content) for m in messages for p in m.parts):
        yield {0: DeltaToolCall(name="store", tool_call_id="uncertain-once", json_args='{"key":"uncertain-effect","value":1}')}
        return
    returned = [p for m in messages for p in m.parts if isinstance(p, ToolReturnPart)]
    with (root / "requests.jsonl").open("a") as log:
        log.write(json.dumps({"returns": len(returned)}) + "\n")
    if not returned:
        announce("started")
        if mode == "graceful":
            await owner._restart.pause_requested.wait()
        yield {0: DeltaToolCall(name="store", tool_call_id="effect-once", json_args='{"key":"saved-effect","value":1}')}
    else:
        assert len([p for p in returned if p.tool_call_id == "effect-once"]) == 1
        if mode == "safe" and not (root / "allow-completion").exists():
            announce("checkpoint")
            await asyncio.Event().wait()
        yield "Continued after restart"

async def resolve(self, context, model_id):
    return FunctionModel(stream_function=stream)
HarnessUiModelResolver.__call__ = resolve

settings = HarnessUiSettings(
    storage=StorageSettings(data_root=root / "data"),
    pricing_auto_update=False,
    shutdown_timeout_seconds=0.25,
)
@asynccontextmanager
async def app():
    global owner
    async with open_harness_ui_app(
        settings, configuration_path=root / "a13n-harness-ui.yaml", host_mode="webui", instrumentation=None
    ) as opened:
        owner = opened
        yield opened

try:
    asyncio.run(run(app, port=port, api_key="restart-test-key"))
except KeyboardInterrupt:
    pass
"""


@contextmanager
def listener(root: Path, posix_zygote, *, mode: str = "graceful", shutdown_signal: int = signal.SIGTERM):
    reader, writer = socket.socketpair()
    with reader, writer, socket.socket() as sock:
        reader.settimeout(60)
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        log_path = root / f"server-{port}.log"
        log_fd = os.open(str(log_path), os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o644)
        try:
            pid = posix_zygote.spawn(
                _CHILD_CODE,
                argv=["-c", str(root), mode, str(port), "0", "0"],
                stdout_fd=log_fd,
                stderr_fd=log_fd,
                extra_fds=(sock.fileno(), writer.fileno()),
                extra_fd_argv=[(4, 0), (5, 1)],
            )
        finally:
            os.close(log_fd)

        writer.close()
        sock.close()
        reaped = False
        try:
            with (
                reader.makefile(encoding="utf-8") as events,
                httpx.Client(
                    base_url=f"http://127.0.0.1:{port}",
                    headers={"Authorization": "Bearer restart-test-key"},
                    trust_env=False,
                    timeout=10,
                ) as api,
            ):
                observed: set[str] = set()

                def wait_for(*expected: str) -> None:
                    remaining = set(expected) - observed
                    try:
                        while remaining:
                            event = events.readline().strip()
                            assert event, f"Child closed while awaiting {remaining}:\n{log_path.read_text()}"
                            observed.add(event)
                            remaining.discard(event)
                    except TimeoutError as error:
                        raise AssertionError(f"Waiting for {remaining}:\n{log_path.read_text()}") from error

                wait_for("ready")
                assert api.get("/readyz").status_code == 200
                yield api, wait_for
            os.kill(pid, shutdown_signal)
            rc = posix_zygote.wait(pid, timeout=12)
            reaped = True
            output = log_path.read_text() if log_path.exists() else ""
            assert rc in (0, -shutdown_signal), output
            assert "Traceback" not in output, output
        finally:
            if not reaped:
                posix_zygote.kill(pid, signal.SIGKILL)
                try:
                    posix_zygote.wait(pid, timeout=5)
                except Exception:
                    pass


@pytest.mark.xdist_group("harness-ui-posix-zygote")
@pytest.mark.skipif(os.name != "posix", reason="POSIX SIGTERM")
def test_sigterm_restarts_task_once_in_the_next_process(tmp_path, migrated_database_template, posix_zygote):
    _write_configuration(tmp_path)
    (tmp_path / "data").mkdir(parents=True, exist_ok=True)
    (tmp_path / "data" / "metadata.sqlite3").write_bytes(migrated_database_template)
    with listener(tmp_path, posix_zygote) as (api, wait_for):
        response = api.post("/api/threads", json={})
        assert response.status_code == 200, response.text
        thread_id = response.json()["thread_id"]
        response = api.post(f"/api/threads/{thread_id}/submit", json={"parts": ["Continue my work"]})
        assert response.status_code == 200, response.text
        wait_for("started")
        # No prepare request, release file, or browser replay. The context sends
        # SIGTERM and waits for the real server's entire lifespan shutdown.
    with listener(tmp_path, posix_zygote) as (api, wait_for):
        wait_for("settled")
        history = api.get(f"/api/threads/{thread_id}/transcript")
        assert history.status_code == 200 and "Continued after restart" in history.text
    requests = [json.loads(line) for line in (tmp_path / "requests.jsonl").read_text().splitlines()]
    assert [request["returns"] for request in requests] == [0, 1]


@pytest.mark.xdist_group("harness-ui-posix-zygote")
@pytest.mark.skipif(os.name != "posix", reason="POSIX SIGKILL")
def test_sigkill_recovers_saved_tool_results_without_replaying_uncertain_tools(
    tmp_path, migrated_database_template, posix_zygote
):
    _write_configuration(tmp_path)
    (tmp_path / "data").mkdir(parents=True, exist_ok=True)
    (tmp_path / "data" / "metadata.sqlite3").write_bytes(migrated_database_template)
    with listener(tmp_path, posix_zygote, mode="safe", shutdown_signal=signal.SIGKILL) as (api, wait_for):
        for prompt in ("Finish once", "Start an uncertain tool"):
            created = api.post("/api/threads", json={})
            assert created.status_code == 200, created.text
            thread_id = created.json()["thread_id"]
            response = api.post(f"/api/threads/{thread_id}/submit", json={"parts": [prompt]})
            assert response.status_code == 200, response.text
        wait_for("checkpoint", "uncertain")
    (tmp_path / "allow-completion").touch()
    with listener(tmp_path, posix_zygote, mode="safe") as (_, wait_for):
        wait_for("settled")
    requests = [json.loads(line)["returns"] for line in (tmp_path / "requests.jsonl").read_text().splitlines()]
    assert requests == [0, 1, 1]
    effects = [json.loads(line)["key"] for line in (tmp_path / "effects.jsonl").read_text().splitlines()]
    assert sorted(effects) == ["saved-effect", "uncertain-effect"]
