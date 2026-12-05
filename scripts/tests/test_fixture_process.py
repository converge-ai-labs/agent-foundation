"""Exercise real local HTTP fixtures, listener ownership and process cleanup."""

import socket
import subprocess
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import urlsplit

import httpx2
import pytest
from fastapi.testclient import TestClient

from dev.fixtures import model
from dev.fixtures import process as fixtures

_FIXTURE_MODULES = ("model", "scripted_model", "mem0", "mcp", "oauth", "composio")


@pytest.fixture(autouse=True)
def _fast_readiness_polling(monkeypatch):
    real_sleep = time.sleep
    monkeypatch.setattr(fixtures.time, "sleep", lambda seconds: real_sleep(min(seconds, 0.01)))


@pytest.fixture
def started_processes(monkeypatch):
    processes = []
    popen = subprocess.Popen

    def start(*args, **kwargs):
        child = popen(*args, **kwargs)
        processes.append(child)
        return child

    monkeypatch.setattr(fixtures.subprocess, "Popen", start)
    return processes


def _verify_fixture_module(module: str, base_dir: Path) -> tuple[int, bool, bool, bool]:
    arguments = (
        ("--database", str(base_dir / f"{module} database.sqlite")) if module in {"mcp", "oauth", "composio"} else ()
    )
    with fixtures.fixture_process(f"dev.fixtures.{module}", arguments=arguments) as url:
        with httpx2.Client(trust_env=False, timeout=2) as client:
            status = client.get(url + "/healthz").status_code
        port = urlsplit(url).port
        listening_while_open = False
        with socket.socket() as probe:
            probe.settimeout(0.2)
            listening_while_open = probe.connect_ex(("127.0.0.1", port)) == 0
    # Windows can finish TCP teardown shortly after both owners have closed.
    deadline = time.monotonic() + 5
    closed_after_exit = False
    while time.monotonic() < deadline:
        with socket.socket() as probe:
            probe.settimeout(0.2)
            if probe.connect_ex(("127.0.0.1", port)) != 0:
                closed_after_exit = True
                break
        time.sleep(0.01)
    return status, listening_while_open, closed_after_exit, port is not None


def _verify_body_failure() -> tuple[int, bool]:
    caught: Exception | None = None
    port: int | None = None
    try:
        with fixtures.fixture_process("dev.fixtures.model") as url:
            port = urlsplit(url).port
            raise ValueError("body failed")
    except ValueError as exc:
        caught = exc
    assert caught is not None and "body failed" in str(caught)
    assert port is not None
    deadline = time.monotonic() + 5
    closed = False
    while time.monotonic() < deadline:
        with socket.socket() as probe:
            probe.settimeout(0.2)
            if probe.connect_ex(("127.0.0.1", port)) != 0:
                closed = True
                break
        time.sleep(0.01)
    return int(closed), "body failed" in str(caught)


def _verify_early_exit() -> str:
    try:
        with fixtures.fixture_process("json", arguments=("--invalid-option",)):
            return "unexpectedly-ready"
    except RuntimeError as exc:
        return str(exc)


@pytest.fixture(scope="module")
def _fixture_lifecycle_results(
    request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory
) -> dict[str, object]:
    module_path = Path(__file__).resolve()
    selected = {item.originalname for item in request.session.items if Path(item.path).resolve() == module_path}
    base_dir = tmp_path_factory.mktemp("fixture-lifecycle")
    real_sleep = time.sleep
    original_sleep = fixtures.time.sleep
    fixtures.time.sleep = lambda seconds: real_sleep(min(seconds, 0.01))
    try:
        tasks: dict[str, object] = {}
        with ThreadPoolExecutor(max_workers=len(_FIXTURE_MODULES) + 2) as pool:
            if "test_fixture_serves_owned_listener_and_exits" in selected:
                for mod in _FIXTURE_MODULES:
                    tasks[mod] = pool.submit(_verify_fixture_module, mod, base_dir)
            if "test_fixture_exits_when_context_body_fails" in selected:
                tasks["body_fails"] = pool.submit(_verify_body_failure)
            if "test_fixture_reports_early_exit_and_reaps_child" in selected:
                tasks["early_exit"] = pool.submit(_verify_early_exit)
            return {key: future.result() for key, future in tasks.items()}
    finally:
        fixtures.time.sleep = original_sleep


@pytest.mark.parametrize("module", _FIXTURE_MODULES)
def test_fixture_serves_owned_listener_and_exits(module, _fixture_lifecycle_results):
    status, listening_while_open, closed_after_exit, has_port = _fixture_lifecycle_results[module]
    assert status == 200
    assert has_port
    assert listening_while_open
    assert closed_after_exit, "The fixture listener remained open"


def test_fixture_does_not_reuse_an_occupied_port(started_processes):
    with socket.socket() as owner:
        owner.bind(("127.0.0.1", 0))
        owner.listen()
        with pytest.raises(OSError):
            with fixtures.fixture_process("dev.fixtures.model", port=owner.getsockname()[1]):
                pytest.fail("An occupied port must not be reused")
        assert started_processes == []


def test_fixture_exits_when_context_body_fails(_fixture_lifecycle_results):
    closed, matched = _fixture_lifecycle_results["body_fails"]
    assert matched
    assert closed


def test_fixture_reports_early_exit_and_reaps_child(_fixture_lifecycle_results):
    message = _fixture_lifecycle_results["early_exit"]
    assert "exited during startup" in message


def test_fixture_reaps_child_when_readiness_times_out(monkeypatch, started_processes):
    clock = iter((0, 31))
    monkeypatch.setattr(fixtures, "time", SimpleNamespace(monotonic=lambda: next(clock), sleep=lambda _: None))

    def not_ready(*args, **kwargs):
        raise httpx2.ConnectError("not ready")

    monkeypatch.setattr(fixtures.httpx2.Client, "get", not_ready)
    with pytest.raises(RuntimeError, match="did not become ready"):
        with fixtures.fixture_process("http.server", arguments=("0",)):
            pytest.fail("The unready fixture must not be yielded")
    assert len(started_processes) == 1
    assert started_processes[0].poll() is not None


def test_model_response_uses_utf8_with_a_legacy_default_encoding(monkeypatch):
    read_text = Path.read_text

    def legacy_read(path, encoding=None, errors=None, newline=None):
        return read_text(path, encoding=encoding or "gbk", errors=errors, newline=newline)

    monkeypatch.setattr(Path, "read_text", legacy_read)
    with TestClient(model.app) as client:
        response = client.post(
            "/v1/chat/completions",
            json={"model": "local-scripted", "messages": [{"role": "user", "content": "[long]"}]},
        )
    assert response.status_code == 200
    assert response.json()["choices"][0]["message"]["content"] == read_text(
        Path(model.__file__).with_name("response.md"), encoding="utf-8"
    )
