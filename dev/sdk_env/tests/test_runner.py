import argparse
import json
import signal
import subprocess
import sys
from pathlib import Path
from unittest.mock import Mock

import pytest

from dev.sdk_env import __main__ as runner


def test_project_and_compose_ignore_ambient_configuration(monkeypatch):
    monkeypatch.setenv("COMPOSE_PROJECT_NAME", "existing-dev-project")
    monkeypatch.setenv("COMPOSE_FILE", "wrong.yaml")
    monkeypatch.setenv("A13N_API_KEY", "not-the-fixture-key")
    monkeypatch.setenv("A13N_SERVICE_URL", "https://wrong.example.com")
    monkeypatch.setenv("UNRELATED_SDK_INPUT", "preserve-me")
    first = runner.Stack(runner.new_project(), runner.DEFAULT_IMAGE, runner.clean_env())
    second = runner.Stack(runner.new_project(), runner.DEFAULT_IMAGE, runner.clean_env())
    assert first.project != second.project
    assert first.project.startswith("a13n-sdk-")
    assert first.command[2:] == ["--env-file", "/dev/null", "-f", str(runner.COMPOSE), "-p", first.project]
    assert "COMPOSE_PROJECT_NAME" not in first.env and "COMPOSE_FILE" not in first.env
    assert "A13N_API_KEY" not in first.env and "A13N_SERVICE_URL" not in first.env
    assert first.env["SDK_ENV_IMAGE"] == runner.DEFAULT_IMAGE
    assert first.env["UNRELATED_SDK_INPUT"] == "preserve-me"


def test_redaction_projects_only_known_safe_fields():
    stamp = "2026-12-01T00:00:00+00:00"
    row = {
        "timestamp": stamp,
        "level": "ERROR",
        "logger": "a13n_service.runs.credentials-can-show-up-here",
        "message": "Request finished",
        "exception": "unexpected secret",
        "status": 403,
        "request": {"Authorization": "Bearer example", "Cookie": "private", "body": "prompt", "password": "secret"},
    }
    unknown = {**row, "message": "echo body: a secret", "logger": "secret"}
    raw = b"unstructured password\n" + b"\n".join(json.dumps(record).encode() for record in (row, unknown))
    assert runner.redacted_tail(raw) == [
        {"timestamp": stamp, "component": "a13n_service", "level": "ERROR", "event": "Request finished", "status": 403},
        {"timestamp": stamp, "component": "runtime", "level": "ERROR"},
    ]


@pytest.mark.parametrize(
    ("case", "code"), [("ok", 0), ("child-fail", 42), ("startup-fail", 1), ("sigint", 130), ("sigterm", 143)]
)
@pytest.mark.parametrize("image", [None, "example.com/service:custom"])
def test_cleanup_is_project_scoped_on_every_exit(monkeypatch, tmp_path, case, code, image):
    project = "a13n-sdk-owned-for-test"
    docker: list[list[str]] = []
    selected_image = image or runner.DEFAULT_IMAGE
    sdk_env = {"A13N_API_KEY": "only-for-child", "A13N_WORKSPACE": "test-workspace"}
    monkeypatch.setattr(runner, "new_project", lambda: project)
    monkeypatch.setattr(runner, "wait_ready", lambda _client: None)
    monkeypatch.setattr(runner, "Client", Mock())
    monkeypatch.setattr(runner, "provision", lambda *_: sdk_env.copy())

    def process(args, **kwargs):
        if args[0] == "git":
            return 0, b"test-sha\n"
        if args[0] == "docker":
            assert args[7] == project
            assert kwargs["env"]["SDK_ENV_IMAGE"] == selected_image
            docker.append(args[8:])
            match args[8]:
                case "up" if case == "startup-fail":
                    return 4, b"should not print"
                case "port":
                    return 0, b"127.0.0.1:51234\n"
                case "exec" if "bootstrap" in args:
                    assert kwargs["data"].strip().decode() not in args
                    return 0, b'{"organization_id":"tenant"}'
            return 0, b""
        assert args == ["sdk"]
        assert kwargs["env"]["A13N_API_KEY"] == "only-for-child"
        assert kwargs["env"]["A13N_SERVICE_URL"] == "https://127.0.0.1:51234"
        assert "A13N_LOGIN_CREDENTIALS_FILE" not in kwargs["env"]
        if case in {"sigint", "sigterm"}:
            raise runner.Interrupted(signal.SIGINT if case == "sigint" else signal.SIGTERM)
        return (42 if case == "child-fail" else 0), b""

    monkeypatch.setattr(runner, "process", process)
    stage = argparse.Namespace(
        source_ref=None, image=image, profile=None, cwd=None, timeout=5, diagnostics=tmp_path / "logs"
    )
    # Exercise run() without changing pytest's own signal handlers.
    monkeypatch.setattr(runner, "ignore_signals", lambda: None)
    assert runner.run(stage, ["sdk"], tmp_path) == code
    assert docker[-1] == ["down", "--volumes", "--remove-orphans", "--timeout", "20"]
    record = json.loads((stage.diagnostics / project / "run.json").read_text())
    assert record["stage_outcomes"]["cleanup"] == "ok"
    assert record["service_ref"] == selected_image
    assert "only-for-child" not in json.dumps(record)


def test_subprocess_timeout_reaps_child(tmp_path, monkeypatch):
    import os
    import time

    pid_path = tmp_path / "pid"
    if os.name == "posix":
        command = ["/bin/sh", "-c", 'printf "%s" "$$" > "$1"; exec sleep 60', "sh", str(pid_path)]
    else:
        program = (
            "import os, pathlib, sys, time; pathlib.Path(sys.argv[1]).write_text(str(os.getpid())); time.sleep(60)"
        )
        command = [sys.executable, "-c", program, str(pid_path)]

    real_popen = subprocess.Popen

    def synchronized_popen(*args, **kwargs):
        child = real_popen(*args, **kwargs)
        deadline = time.monotonic() + 5.0
        while time.monotonic() < deadline:
            if pid_path.exists() and pid_path.read_text().strip().isdigit():
                break
            time.sleep(0.005)
        return child

    monkeypatch.setattr(runner.subprocess, "Popen", synchronized_popen)
    with pytest.raises(subprocess.TimeoutExpired):
        runner.process(command, timeout=0.05)
    pid = pid_path.read_text().strip()
    assert pid.isdigit()
    assert not Path(f"/proc/{pid}").exists()


def test_image_and_source_are_mutually_exclusive():
    with pytest.raises(SystemExit) as error:
        runner.main(["run", "--image", "image", "--source-ref", "commit", "--", "sdk"])
    assert error.value.code == 2
