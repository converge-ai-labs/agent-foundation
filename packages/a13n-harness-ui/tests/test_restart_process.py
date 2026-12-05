"""Real SIGTERM/SIGKILL -> same-data startup, with local deterministic tools/models."""

from __future__ import annotations

import json
import os
import signal
import socket
from contextlib import contextmanager, suppress
from pathlib import Path

import httpx
import pytest

from ._webui_subprocess import INHERITED_LISTENER
from .app_test_support import _write_configuration

_SERVER = r"""
import asyncio
import json
import sys
from contextlib import asynccontextmanager
from pathlib import Path
from a13n_harness_ui import model_catalog
from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.model_runtime import HarnessUiModelResolver
from a13n_harness_ui.root_run import RootRunCoordinator
from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
from a13n_harness_ui.webui import WebUIServer, run
from a13n_harness.codeact.state import CodeActStateOwner
from pydantic_ai.messages import ToolReturnPart, UserPromptPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

root = Path(sys.argv[1])
mode = sys.argv[3]
events = socket.socket(fileno=int(sys.argv[5]))

def announce(event):
    events.sendall(event.encode() + b'\n')

startup = WebUIServer.startup
async def trigger_ready(self, sockets=None):
    await startup(self, sockets)
    if self.started:
        announce('ready')
WebUIServer.startup = trigger_ready

publish = RootRunCoordinator._publish_change
async def publish_change(self, operation, **kwargs):
    await publish(self, operation, **kwargs)
    if operation.done.is_set() and operation.status.value == 'completed':
        announce('settled')
RootRunCoordinator._publish_change = publish_change
owner = None
original_store = CodeActStateOwner.store
async def store(self, key, value, config):
    with (root / 'effects.jsonl').open('a') as log:
        log.write(json.dumps({'key': key}) + '\n')
    if key == 'uncertain-effect':
        announce('uncertain')
        await asyncio.Event().wait()
    await original_store(self, key, value, config)
CodeActStateOwner.store = store
async def stream(messages, info):
    if any(isinstance(p, UserPromptPart) and 'Start an uncertain tool' in str(p.content) for m in messages for p in m.parts):
        yield {0: DeltaToolCall(name='store', tool_call_id='uncertain-once', json_args='{"key":"uncertain-effect","value":1}')}
        return
    returned = [p for m in messages for p in m.parts if isinstance(p, ToolReturnPart)]
    with (root / 'requests.jsonl').open('a') as log:
        log.write(json.dumps({'returns': len(returned)}) + '\n')
    if not returned:
        announce('started')
        if mode == 'graceful':
            await owner._restart.pause_requested.wait()
        yield {0: DeltaToolCall(name='store', tool_call_id='effect-once', json_args='{"key":"saved-effect","value":1}')}
    else:
        assert len([p for p in returned if p.tool_call_id == 'effect-once']) == 1
        if mode == 'safe' and not (root / 'allow-completion').exists():
            # The model can only begin after RootCheckpoint has joined the
            # durable save and the process-loss boundary has been committed.
            announce('checkpoint')
            await asyncio.Event().wait()
        yield 'Continued after restart'
async def resolve(self, context, model_id):
    return FunctionModel(stream_function=stream)
async def bundled():
    return model_catalog.bundled_models()
model_catalog.fetch_directory = bundled
HarnessUiModelResolver.__call__ = resolve
settings = HarnessUiSettings(storage=StorageSettings(data_root=root / 'data'), pricing_auto_update=False, shutdown_timeout_seconds=10)
@asynccontextmanager
async def app():
    global owner
    async with open_harness_ui_app(settings, configuration_path=root / 'a13n-harness-ui.yaml', host_mode='webui', instrumentation=None) as opened:
        owner = opened
        yield opened
    announce("shutdown")
try:
    asyncio.run(run(app, port=int(sys.argv[4]), api_key='restart-test-key', no_update_check=True))
except KeyboardInterrupt:
    pass
"""


@contextmanager
def listener(root: Path, posix_zygote, *, mode: str = "graceful", shutdown_signal: int = signal.SIGTERM):
    reader, writer = socket.socketpair()
    with reader, writer, socket.socket() as sock:
        reader.settimeout(20)
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        log_path = root / f"server-{port}.log"
        with log_path.open("w", encoding="utf-8") as output_file:
            # Keep warm imports, but give the real server its own POSIX session
            # before installing signal handlers or starting the App lifespan.
            pid = posix_zygote.spawn(
                "import os\nos.setsid()\n" + INHERITED_LISTENER + _SERVER,
                argv=["-c", str(root), "0", mode, str(port), "0"],
                env={**os.environ, "HOME": str(root), "USERPROFILE": str(root)},
                stdout_fd=output_file.fileno(),
                stderr_fd=output_file.fileno(),
                extra_fds=(sock.fileno(), writer.fileno()),
                extra_fd_argv=[(2, 0), (5, 1)],
            )
        writer.close()
        sock.close()
        reaped = False

        def server_logs() -> str:
            return "\n".join(f"{path.name}:\n{path.read_text()}" for path in sorted(root.glob("server-*.log")))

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
                            assert event, f"Child closed while awaiting {remaining}:\n{server_logs()}"
                            observed.add(event)
                            remaining.discard(event)
                    except TimeoutError as error:
                        raise AssertionError(f"Waiting for {remaining}:\n{server_logs()}") from error

                wait_for("ready")
                assert os.getsid(pid) == pid
                assert api.get("/readyz").status_code == 200
                yield api, wait_for
                os.kill(pid, shutdown_signal)
                if shutdown_signal == signal.SIGTERM:
                    wait_for("shutdown")
            rc = posix_zygote.wait(pid, timeout=10)
            reaped = True
            output = log_path.read_text()
            assert rc in (0, -shutdown_signal), output
            assert "Traceback" not in output, output
        finally:
            if not reaped:
                posix_zygote.kill(pid, signal.SIGKILL)
                with suppress(OSError):
                    posix_zygote.wait(pid, timeout=5)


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
    effects = [json.loads(line)["key"] for line in (tmp_path / "effects.jsonl").read_text().splitlines()]
    assert effects == ["saved-effect"]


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
