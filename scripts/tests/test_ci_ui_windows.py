from __future__ import annotations

import subprocess
from datetime import UTC, datetime, timedelta
from pathlib import Path
from unittest.mock import Mock, call

import pytest

from scripts import ci_ui_windows as ci

ROOT = Path(__file__).resolve().parents[2]
NOW = datetime(2026, 12, 21, 12, tzinfo=UTC)


def write(root: Path, path: Path, text: str = "") -> Path:
    target = root / path
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(text, encoding="utf-8")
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


def test_pr_selection_uses_base_and_keeps_only_existing_tests(repo: Path) -> None:
    dropped = write(repo, ci.UI_TESTS / "test_checkpoint_retention.py")
    acp = write(repo, ci.UI_TESTS / "test_acp.py", "# original")
    core = write(repo, ci.UI_TESTS / "test_acp_transport.py")
    unrelated = write(repo, ci.UI_TESTS / "test_unchanged.py")
    base = commit(repo, "base")
    (repo / dropped).unlink()
    write(repo, acp, "# edited")
    added = write(repo, ci.UI_TESTS / "nested/feature_test.py")
    write(repo, ci.UI_TESTS / "conftest.py")
    write(repo, ci.UI_TESTS / "test_data.json")
    commit(repo, "PR merge checkout")
    write(repo, unrelated, "# ignored working-tree edit")

    paths = ci.changed_pr_paths(repo, base)
    assert dropped in paths
    assert ci.select_pr_targets(repo, paths) == [
        f"{core.as_posix()}::test_windows_stdio_pipe_transport",
        added.as_posix(),
        acp.as_posix(),
    ]


def test_pr_selection_expands_transitive_imports_only_to_ui_tests(tmp_path: Path) -> None:
    changed = write(tmp_path, ci.UI_SOURCE / "dep.py")
    write(tmp_path, ci.UI_SOURCE / "feature.py", "from . import dep")
    importer = write(tmp_path, ci.UI_TESTS / "feature_test.py", "from a13n_harness_ui import feature")
    core = write(tmp_path, ci.UI_TESTS / "test_acp.py", "from a13n_harness_ui import dep")
    write(tmp_path, ci.UI_TESTS / "helper.py", "from a13n_harness_ui import dep")
    write(tmp_path, Path("packages/a13n-harness/tests/test_other.py"), "from a13n_harness_ui import dep")
    assert ci.select_pr_targets(tmp_path, [changed]) == [importer.as_posix(), core.as_posix()]


def test_pr_selection_excludes_core_and_direct_from_cap_and_logs_fallback(tmp_path: Path, capsys) -> None:
    changed = write(tmp_path, ci.UI_SOURCE / "app.py")
    imports = "from a13n_harness_ui import app"
    core = write(tmp_path, ci.UI_TESTS / "test_entrypoint.py", imports)
    direct = write(tmp_path, ci.UI_TESTS / "test_edited.py", imports)
    for index in range(ci.GRAPH_LIMIT):
        write(tmp_path, ci.UI_TESTS / f"test_importer_{index}.py", imports)
    assert len(ci.select_pr_targets(tmp_path, [changed, direct])) == ci.GRAPH_LIMIT + 2
    write(tmp_path, ci.UI_TESTS / "test_one_more_importer.py", imports)
    assert ci.select_pr_targets(tmp_path, [changed, direct]) == [core.as_posix(), direct.as_posix()]
    assert "Skipping import-graph expansion: 21 extra UI test files" in capsys.readouterr().out


def test_deduplication_replaces_nested_nodeids_only_when_whole_file_is_selected() -> None:
    assert ci.deduplicate_targets(["a.py::Case::test_x", "b.py::test_x[files]", "a.py", "b.py::test_x[files]"]) == [
        "b.py::test_x[files]",
        "a.py",
    ]


@pytest.mark.parametrize(
    ("active", "age", "failed", "commits", "expected", "reason"),
    [
        (True, None, False, 5, False, "active"),
        (False, None, False, 0, True, "no recent completed"),
        (False, timedelta(minutes=1), True, 0, True, "failed"),
        (False, timedelta(hours=6), False, 0, True, "six hours"),
        (False, timedelta(hours=6, seconds=-1), False, 4, False, "only 4"),
        (False, timedelta(minutes=1), False, 5, True, "at least 5"),
        (False, timedelta(minutes=1), False, None, True, "not an ancestor"),
    ],
)
def test_batch_thresholds(active, age, failed, commits, expected, reason) -> None:
    latest = ci.FullRun("abc", NOW - age, failed, 1) if age is not None else None
    count = Mock(return_value=commits)
    selected, explanation = ci.batch_decision(active=active, latest=latest, now=NOW, count_commits=count)
    assert selected is expected
    assert reason in explanation
    if reason in {"only 4", "at least 5", "not an ancestor"}:
        count.assert_called_once_with("abc")
    else:
        count.assert_not_called()


def test_commit_count_uses_test_input_filter_and_first_parent(repo: Path) -> None:
    write(repo, ci.WORKFLOW, (ROOT / ci.WORKFLOW).read_text(encoding="utf-8"))
    base = commit(repo, "base")
    git(repo, "switch", "--quiet", "-c", "feature")
    write(repo, ci.UI_SOURCE / "one.py")
    commit(repo, "first feature commit")
    write(repo, ci.UI_TESTS / "nested/two.txt")
    commit(repo, "second feature commit")
    git(repo, "switch", "--quiet", "main")
    git(repo, "merge", "--quiet", "--no-ff", "feature")
    write(repo, Path("packages/a13n-harness/tests/test_downstream.py"))
    write(repo, Path("packages/a13n-harness/other/irrelevant.py"))
    before_ui = commit(repo, "outside UI Python test inputs")
    write(repo, Path("packages/a13n-harness/build.py"))
    commit(repo, "shared build input")
    write(repo, ci.UI_TESTS / "test_added.py")
    commit(repo, "UI test input")

    assert ci.ui_commits_since(repo, base) == 3
    assert ci.ui_commits_since(repo, before_ui) == 2
    assert ci.ui_commits_since(repo, "f" * 40) is None
    git(repo, "switch", "--quiet", "-c", "diverged", base)
    write(repo, Path("diverged.md"))
    diverged = commit(repo, "different branch")
    git(repo, "switch", "--quiet", "main")
    assert ci.ui_commits_since(repo, diverged) is None


def step(name: str = ci.FULL_STEP, conclusion: str = "success") -> dict:
    return {"name": name, "conclusion": conclusion}


def shard(index: int, *, conclusion="success", status="completed", at=NOW, steps=None, attempt=1) -> dict:
    return {
        "name": f"UI Windows ({index})",
        "run_attempt": attempt,
        "status": status,
        "conclusion": conclusion,
        "completed_at": at.isoformat() if status == "completed" else None,
        "steps": [step(conclusion=conclusion)] if steps is None else steps,
    }


def run(run_id: int, *, event="push", status="completed", attempt=1) -> dict:
    return {
        "id": run_id,
        "event": event,
        "status": status,
        "head_sha": f"sha-{run_id}",
        "updated_at": NOW.isoformat(),
        "run_attempt": attempt,
    }


def test_history_checks_windows_shards_and_uses_latest_completion_not_workflow_status() -> None:
    api = Mock(
        side_effect=[
            [
                {"workflow_runs": [run(6), run(5, event="pull_request"), run(4), run(3, event="workflow_dispatch")]},
                {"workflow_runs": [run(2, event="schedule")]},
            ],
            {"jobs": [shard(1, conclusion="skipped"), shard(2, conclusion="skipped")]},
            {"jobs": [shard(1, at=NOW - timedelta(minutes=5)), shard(2, at=NOW - timedelta(minutes=5))]},
            {"jobs": [shard(1, at=NOW - timedelta(minutes=2), conclusion="failure"), shard(2)]},
        ]
    )
    assert ci.windows_history(api, current_run_id=6, now=NOW) == (False, ci.FullRun("sha-2", NOW, True, 2))
    assert [lookup.args[0].split("?")[0] for lookup in api.call_args_list[1:]] == [
        "actions/runs/4/jobs",
        "actions/runs/3/jobs",
        "actions/runs/2/jobs",
    ]


@pytest.mark.parametrize(
    ("event", "jobs"),
    [
        ("push", [shard(1, status="queued", conclusion=None, steps=[])]),
        ("push", [shard(1, status="in_progress", conclusion=None, steps=[])]),
        ("push", [{"name": "Detect UI changes", "steps": [step(ci.ADMISSION_STEP)]}]),
        ("schedule", []),
        ("workflow_dispatch", []),
    ],
)
def test_history_blocks_an_admitted_or_running_full_suite(event: str, jobs: list[dict]) -> None:
    api = Mock(side_effect=[[{"workflow_runs": [run(2), run(1, event=event, status="in_progress")]}], {"jobs": jobs}])
    assert ci.windows_history(api, current_run_id=2, now=NOW) == (True, None)


def test_history_ignores_setup_only_canceled_or_skipped_runs_for_batching() -> None:
    failed_setup = shard(1, conclusion="failure", steps=[step("Synchronize UI test environment", "failure")])
    canceled = shard(2, conclusion="cancelled")
    workflow = run(1)
    assert ci.windows_run_state([failed_setup, canceled], workflow) == (False, None)
    assert ci.windows_run_state([shard(1, conclusion="skipped")], workflow) == (False, None)
    setup_failed_on_both_shards = [failed_setup, {**failed_setup, "name": "UI Windows (2)"}]
    assert ci.windows_run_state(setup_failed_on_both_shards, workflow) == (False, None)
    failure = ci.FullRun("sha-1", NOW, True, 1)
    assert ci.windows_run_state(setup_failed_on_both_shards, workflow, tracking=True) == (False, failure)
    assert ci.windows_run_state([failed_setup, shard(2)], workflow) == (False, failure)


def test_history_includes_untouched_shard_on_failed_job_rerun() -> None:
    retried = shard(1, attempt=2)
    preserved = shard(2, at=NOW - timedelta(minutes=10))
    api = Mock(
        side_effect=[
            [{"workflow_runs": [run(1, event="schedule", attempt=2)]}],
            {"jobs": [retried]},
            [{"jobs": [shard(1, conclusion="failure"), preserved, retried]}],
        ]
    )
    assert ci.windows_history(api, current_run_id=2, now=NOW) == (False, ci.FullRun("sha-1", NOW, False, 1))


def test_tracker_ignores_old_verdict_even_if_its_sync_job_runs_last() -> None:
    old = NOW - timedelta(minutes=1)
    api = Mock(
        side_effect=[
            {"jobs": [shard(1, at=old, conclusion="failure"), shard(2, at=old)]},
            [{"workflow_runs": [run(3, event="workflow_dispatch"), run(2, event="schedule"), run(1)]}],
            {"jobs": [shard(1), shard(2)]},
        ]
    )
    assert not ci.is_latest_tracker_run(api, run_id=1, event="push", sha="sha-1", attempt=1, now=NOW)
    assert api.call_count == 3


def sync(api, *, failed=True) -> None:
    ci.sync_tracker(
        api, failed=failed, run_url="https://github.test/org/repo/actions/runs/123", sha="abc123", event="push", now=NOW
    )


def tracker(*assignees: str, author="github-actions[bot]") -> dict:
    return {
        "number": 42,
        "body": ci.TRACKER_MARKER,
        "user": {"login": author},
        "assignees": [{"login": assignee} for assignee in assignees],
    }


def test_tracker_creates_assigned_issue_on_first_failure() -> None:
    # A marker in an unrelated user's issue does not grant CI ownership of that issue.
    api = Mock(side_effect=[[[tracker(author="other")]], {}])
    sync(api)
    assert api.call_count == 2
    args, kwargs = api.call_args
    assert args == ("issues",) and kwargs["method"] == "POST"
    payload = kwargs["payload"]
    assert payload["assignees"] == ["Wh1isper"]
    for expected in (ci.TRACKER_MARKER, "@Wh1isper", "runs/123", "abc123", "`push`", NOW.isoformat()):
        assert expected in payload["body"]


@pytest.mark.parametrize(
    ("assignees", "updated"), [((), ["Wh1isper"]), (("other",), ["other", "Wh1isper"]), (("wh1isper",), None)]
)
def test_tracker_updates_existing_issue_without_a_comment(assignees, updated) -> None:
    api = Mock(side_effect=[[[], [tracker(*assignees)]], {}])
    sync(api)
    assert api.call_count == 2
    args, kwargs = api.call_args
    assert args == ("issues/42",) and kwargs["method"] == "PATCH"
    assert "@Wh1isper" in kwargs["payload"]["body"]
    assert kwargs["payload"].get("assignees") == updated


def test_tracker_comments_and_closes_after_recovery() -> None:
    api = Mock(side_effect=[[[tracker("Wh1isper")]], {}, {}])
    sync(api, failed=False)
    comment = api.call_args_list[1]
    assert comment.args == ("issues/42/comments",)
    assert comment.kwargs["method"] == "POST"
    assert "runs/123" in comment.kwargs["payload"]["body"] and "abc123" in comment.kwargs["payload"]["body"]
    assert api.call_args_list[2] == call(
        "issues/42", method="PATCH", payload={"state": "closed", "state_reason": "completed"}
    )


def test_tracker_does_not_write_without_an_open_issue_on_success() -> None:
    api = Mock(return_value=[[]])
    sync(api, failed=False)
    api.assert_called_once_with("issues?state=open&per_page=100", paginate=True)
