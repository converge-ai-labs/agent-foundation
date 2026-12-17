"""Notify SDKs for consumed contract inputs, not unrelated source revisions."""

import json
import os
import subprocess
from pathlib import Path

import yaml

ROOT = Path(__file__).resolve().parents[2]
WORKFLOW = ROOT / ".github/workflows/notify-service-contract.yml"


def workflow() -> dict:
    return yaml.safe_load(WORKFLOW.read_text())


def test_notification_payload_uses_service_identity_and_no_sdk_execution(tmp_path: Path) -> None:
    gh = tmp_path / "gh"
    gh.write_text('#!/bin/sh\nprintf "%s\\n" "$@" > "$ARGUMENTS"\ncat > "$PAYLOAD"\n')
    gh.chmod(0o755)
    sha = "a" * 40
    step = workflow()["jobs"]["notify"]["steps"][-1]
    subprocess.run(
        ["bash", "-euo", "pipefail", "-c", step["run"]],
        check=True,
        env={
            **os.environ,
            "PATH": f"{tmp_path}:{os.environ['PATH']}",
            "SOURCE_SHA": sha,
            "GITHUB_SHA": "b" * 40,
            "TARGET_REPOSITORY": "a13n-sdk-rust",
            "ARGUMENTS": str(tmp_path / "args"),
            "PAYLOAD": str(tmp_path / "payload"),
        },
    )
    assert (tmp_path / "args").read_text().splitlines() == [
        "api",
        "--method",
        "POST",
        "repos/converge-ai-labs/a13n-sdk-rust/dispatches",
        "--input",
        "-",
    ]
    assert json.loads((tmp_path / "payload").read_text()) == {
        "event_type": "service-contract-updated",
        "client_payload": {"repository": "converge-ai-labs/agent-foundation", "commit": sha},
    }


def test_source_validation_accepts_only_full_main_line_commits(tmp_path: Path) -> None:
    def git(*arguments: str) -> str:
        return subprocess.check_output(["git", "-C", str(tmp_path), *arguments], text=True).strip()

    git("init", "-b", "main")
    git("config", "user.name", "Test")
    git("config", "user.email", "test@example.invalid")
    git("commit", "--allow-empty", "-m", "Main")
    main = git("rev-parse", "HEAD")
    git("update-ref", "refs/remotes/origin/main", main)
    git("switch", "-c", "unmerged")
    git("commit", "--allow-empty", "-m", "Unmerged")
    unmerged = git("rev-parse", "HEAD")
    step = next(step for step in workflow()["jobs"]["notify"]["steps"] if step.get("id") == "source")
    for sha, success in [
        (main, True),
        (unmerged, False),
        (main[:12], False),
        ("main", False),
        ("$(echo unsafe)", False),
    ]:
        result = subprocess.run(
            ["bash", "-euo", "pipefail", "-c", step["run"]],
            cwd=tmp_path,
            env={**os.environ, "SOURCE_SHA": sha, "GITHUB_OUTPUT": str(tmp_path / "output")},
            capture_output=True,
            text=True,
        )
        assert (result.returncode == 0) is success, result.stderr
    assert (tmp_path / "output").read_text() == f"sha={main}\n"
