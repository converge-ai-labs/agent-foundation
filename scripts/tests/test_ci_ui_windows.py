from __future__ import annotations

import json
import os
import subprocess
import sys
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, call

import pytest

from scripts import ci_ui_windows as ci

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 12, 21, 12, tzinfo=UTC)


def write(root: Path, path: Path, source: str = "") -> Path:
    (root / path).parent.mkdir(parents=True, exist_ok=True)
    (root / path).write_text(source, encoding="utf-8")
    return path


def git(root: Path, *args: str) -> str:
    return subprocess.check_output(["git", *args], cwd=root, text=True).strip()


@pytest.fixture
def repo(tmp_path: Path) -> Path:
    git(tmp_path, "init", "-b", "main", "--quiet")
    git(tmp_path, "config", "user.email", "ci@example.test")
    git(tmp_path, "config", "user.name", "CI Test")
    return tmp_path


def commit(root: Path, message: str) -> str:
    git(root, "add", "--all")
    git(root, "commit", "--quiet", "-m", message)
    return git(root, "rev-parse", "HEAD")


def test_pr_selection_uses_base_and_only_keeps_existing_test_files(repo: Path) -> None:
    dropped = write(repo, ci.UI_TESTS / "test_checkpoint_retention.py")
    changed = write(repo, ci.UI_TESTS / "test_acp.py", "# original")
    core = write(repo, ci.UI_TESTS / "test_acp_transport.py")
    unchanged = write(repo, ci.UI_TESTS / "test_unchanged.py")
    base = commit(repo, "base")
    (repo / dropped).unlink()
    write(repo, changed, "# edited")
    new = write(repo, ci.UI_TESTS / "nested/feature_test.py")
    write(repo, ci.UI_TESTS / "conftest.py")
    write(repo, ci.UI_TESTS / "test_data.json")
    write(repo, ci.UI_SOURCE / "changed.py")
    commit(repo, "PR merge checkout")
    write(repo, unchanged, "# working-tree edit is not part of HEAD")

    # The classification runner has no third-party packages installed.
    output = repo / "output"
    subprocess.run(
        [sys.executable, "-S", "-m", "scripts.ci_ui_windows", "select-pr"],
        cwd=repo,
        env={**os.environ, "PYTHONPATH": str(ROOT), "PR_BASE_SHA": base, "GITHUB_OUTPUT": str(output)},
        check=True,
    )
    assert json.loads(output.read_text(encoding="utf-8").removeprefix("targets=")) == [
        f"{core.as_posix()}::test_windows_stdio_pipe_transport",
        new.as_posix(),
        changed.as_posix(),
    ]


def test_pr_selection_expands_absolute_and_relative_imports(tmp_path: Path) -> None:
    changed = write(tmp_path, ci.UI_SOURCE / "dep.py")
    write(tmp_path, ci.UI_SOURCE / "feature.py", "from . import dep")
    write(tmp_path, ci.UI_TESTS / "helper.py", "import a13n_harness_ui.feature")
    indirect = write(tmp_path, ci.UI_TESTS / "feature_test.py", "from .helper import example")
    direct = write(tmp_path, ci.UI_TESTS / "test_acp.py", "from a13n_harness_ui.dep import example")
    write(tmp_path, Path("packages/a13n-harness/tests/test_other.py"), "from a13n_harness_ui import dep")
    assert ci.select_pr_targets(tmp_path, [changed]) == [indirect.as_posix(), direct.as_posix()]


def test_pr_selection_caps_only_extra_importers(tmp_path: Path, capsys: pytest.CaptureFixture[str]) -> None:
    changed = write(tmp_path, ci.UI_SOURCE / "app.py")
    source = "from a13n_harness_ui import app"
    core = write(tmp_path, ci.UI_TESTS / "test_entrypoint.py", source)
    direct = write(tmp_path, ci.UI_TESTS / "test_edited.py", source)
    for index in range(ci.GRAPH_LIMIT):
        write(tmp_path, ci.UI_TESTS / f"test_importer_{index}.py", source)
    assert len(ci.select_pr_targets(tmp_path, [changed, direct])) == ci.GRAPH_LIMIT + 2
    write(tmp_path, ci.UI_TESTS / "test_over_cap.py", source)
    assert ci.select_pr_targets(tmp_path, [changed, direct]) == [core.as_posix(), direct.as_posix()]
    assert "21 extra UI test files exceed the 20-file cap" in capsys.readouterr().out


@pytest.mark.parametrize(
    ("active", "age", "failed", "commits", "expected"),
    [
        (True, None, False, 5, False),
        (False, None, False, 0, True),
        (False, timedelta(minutes=1), True, 0, True),
        (False, timedelta(hours=6), False, 0, True),
        (False, timedelta(hours=6, seconds=-1), False, 4, False),
        (False, timedelta(minutes=1), False, 5, True),
        (False, timedelta(minutes=1), False, None, True),
    ],
)
def test_batch_thresholds(active, age, failed, commits, expected) -> None:
    latest = ci.FullRun("abc", NOW - age, failed) if age is not None else None
    assert ci.should_run_full(active, latest, NOW, lambda _: commits) is expected


def test_commit_count_uses_explicit_ui_inputs_and_first_parent(repo: Path) -> None:
    write(repo, Path("README.md"))
    base = commit(repo, "base")
    git(repo, "switch", "--quiet", "-c", "feature")
    write(repo, ci.UI_SOURCE / "one.py")
    commit(repo, "first feature commit")
    write(repo, ci.UI_TESTS / "nested/two.txt")
    commit(repo, "second feature commit")
    git(repo, "switch", "--quiet", "main")
    git(repo, "merge", "--quiet", "--no-ff", "feature")
    write(repo, Path("packages/a13n-harness/tests/test_other.py"))
    commit(repo, "downstream tests only")
    write(repo, Path("packages/a13n-harness/a13n_harness/input.py"))
    commit(repo, "shared runtime input")
    write(repo, Path("uv.lock"))
    commit(repo, "workspace lock")
    assert ci.ui_commits_since(repo, base) == 3
    assert ci.ui_commits_since(repo, "f" * 40) is None


def workflow(run_id: int, *, event="push", status="completed") -> dict:
    return {"id": run_id, "event": event, "status": status, "head_sha": f"sha-{run_id}"}


def shard(index: int, conclusion="success", *, status="completed") -> dict:
    return {
        "name": f"UI Windows ({index})",
        "status": status,
        "conclusion": conclusion,
        "completed_at": NOW.isoformat(),
    }


def test_history_skips_current_irrelevant_and_unselected_runs_then_stops_at_first_full_run() -> None:
    api = Mock(
        side_effect=[
            {
                "workflow_runs": [
                    workflow(6),
                    workflow(5, event="pull_request"),
                    workflow(4),
                    workflow(3),
                    workflow(2, event="schedule"),
                ]
            },
            {"jobs": [shard(1, "skipped"), shard(2, "skipped")]},
            {"jobs": [shard(1, "timed_out"), shard(2)]},
        ]
    )
    assert ci.windows_history(api, current_run_id=6) == (False, ci.FullRun("sha-3", NOW, True))
    assert [request.args[0].split("?")[0] for request in api.call_args_list[1:]] == [
        "actions/runs/4/jobs",
        "actions/runs/3/jobs",
    ]
    assert api.call_args_list[0].args[0].endswith("runs?branch=main&per_page=30")


@pytest.mark.parametrize("event", ["push", "schedule", "workflow_dispatch"])
def test_history_stops_for_an_active_full_run(event: str) -> None:
    api = Mock(
        side_effect=[
            {"workflow_runs": [workflow(1, event=event, status="in_progress")]},
            {"jobs": [shard(1, None, status="queued")]},
        ]
    )
    assert ci.windows_history(api, current_run_id=2) == (True, None)
    assert api.call_count == (2 if event == "push" else 1)


def test_history_has_no_baseline_for_an_active_push_without_windows_jobs() -> None:
    api = Mock(side_effect=[{"workflow_runs": [workflow(1, status="in_progress")]}, {"jobs": []}])
    assert ci.windows_history(api, current_run_id=2) == (False, None)


def sync(api, *, failed=True) -> None:
    ci.sync_tracker(
        api, failed=failed, run_url="https://github.test/org/repo/actions/runs/123", sha="abc123", event="push", now=NOW
    )


def tracker(*assignees: str) -> dict:
    return {"number": 42, "body": ci.TRACKER_MARKER, "assignees": [{"login": login} for login in assignees]}


def test_tracker_creates_assigned_issue_on_first_failure() -> None:
    api = Mock(side_effect=[[{"number": 43, "body": "unrelated"}], {}])
    sync(api)
    assert api.call_count == 2
    assert api.call_args.args == ("issues",) and api.call_args.kwargs["method"] == "POST"
    payload = api.call_args.kwargs["payload"]
    assert payload["assignees"] == ["Wh1isper"]
    for expected in (ci.TRACKER_MARKER, "@Wh1isper", "runs/123", "abc123", "`push`", NOW.isoformat()):
        assert expected in payload["body"]


@pytest.mark.parametrize(("assignees", "updated"), [(("other",), ["other", "Wh1isper"]), (("wh1isper",), None)])
def test_tracker_updates_existing_issue_without_a_comment(assignees, updated) -> None:
    api = Mock(side_effect=[[tracker(*assignees)], {}])
    sync(api)
    assert api.call_count == 2
    assert api.call_args.args == ("issues/42",) and api.call_args.kwargs["method"] == "PATCH"
    assert "@Wh1isper" in api.call_args.kwargs["payload"]["body"]
    assert api.call_args.kwargs["payload"].get("assignees") == updated


def test_tracker_comments_and_closes_after_recovery() -> None:
    api = Mock(side_effect=[[tracker("Wh1isper")], {}, {}])
    sync(api, failed=False)
    comment = api.call_args_list[1]
    assert comment.args == ("issues/42/comments",) and comment.kwargs["method"] == "POST"
    assert "runs/123" in comment.kwargs["payload"]["body"] and "abc123" in comment.kwargs["payload"]["body"]
    assert api.call_args_list[2] == call(
        "issues/42", method="PATCH", payload={"state": "closed", "state_reason": "completed"}
    )


def test_tracker_does_not_write_without_an_open_issue_on_success() -> None:
    api = Mock(return_value=[])
    sync(api, failed=False)
    api.assert_called_once_with("issues?state=open&creator=github-actions%5Bbot%5D&per_page=100")
