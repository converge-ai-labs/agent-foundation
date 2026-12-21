"""Select Windows UI tests, batch full runs on main, and track failures."""

from __future__ import annotations

import argparse
import json
import os
import subprocess
import sys
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

UI_TESTS = Path("packages/a13n-harness-ui/tests")
UI_SOURCE = Path("packages/a13n-harness-ui/a13n_harness_ui")
WORKFLOW = Path(".github/workflows/ci-a13n-harness-ui.yml")
CORE_PR_TESTS = (
    "test_entrypoint.py",
    "test_acp.py::test_acp_stdio_wire",
    "test_acp_transport.py::test_windows_stdio_pipe_transport",
    "test_acp_execution.py::test_acp_host_inputs_and_inbox_links[files]",
    "test_acp_execution.py::test_acp_attachments_embedded_context_image_fallback_and_multimodal_steering",
    "test_app_plugins.py::test_app_asset_rejects_symlink_outside_root",
    "test_app_plugins.py::test_app_id_segments_and_reserved_name",
    "test_chat_titles.py::test_async_first_title_and_explicit_regeneration",
    "test_chat_titles.py::test_chat_title_instructions_yaml_serialization",
    "test_external_editor.py",
    "test_thread_files.py",
    "test_checkpoint_pruning.py",
    "test_storage_maintenance.py",
    "test_checkpoint_retention.py",
    "test_continuation_objects.py",
    "test_host_files.py",
    "test_host_git.py",
    "test_configuration_mutation.py",
    "test_composition.py::test_full_control_shell_inherits_host_path_and_custom_variables",
    "test_projectless_threads.py::test_scratch_cwd_and_selected_configuration_file_mount",
    "test_cli_interactions.py::test_inline_decision_keys_preserve_preexisting_draft",
    "test_configuration.py::test_loads_multi_file_resources_and_canonical_markdown_set",
    "test_configuration.py::test_rejects_symlinked_canonical_directory",
)
GRAPH_LIMIT = 20
BATCH_COMMITS = 5
BATCH_AGE = timedelta(hours=6)
TRACKER_EVENTS = {"push", "schedule"}
FULL_EVENTS = TRACKER_EVENTS | {"workflow_dispatch"}
WINDOWS_JOBS = {"UI Windows (1)", "UI Windows (2)"}
FULL_STEP = "Test full UI suite on Windows"
ADMISSION_STEP = "Admit full Windows tests"
TRACKER_MARKER = "<!-- a13n-ui-windows-full-tracker -->"
TRACKER_ASSIGNEE = "Wh1isper"


def changed_pr_paths(root: Path, base_sha: str) -> list[Path]:
    # HEAD is the PR merge checkout. Disable rename detection to get the destination
    # as an addition and the old path as a deletion, then check existence in HEAD.
    changed = subprocess.check_output(
        ["git", "diff", "--name-only", "--no-renames", "-z", base_sha, "HEAD", "--", str(UI_SOURCE), str(UI_TESTS)],
        cwd=root,
    )
    return [Path(os.fsdecode(path)) for path in changed.split(b"\0") if path]


def deduplicate_targets(targets: Iterable[str]) -> list[str]:
    unique = dict.fromkeys(targets)
    return [target for target in unique if "::" not in target or target.split("::", 1)[0] not in unique]


def select_pr_targets(root: Path, changed: Iterable[Path]) -> list[str]:
    from scripts.verify import PythonGraph, is_test_file

    def existing_ui_test(path: Path) -> bool:
        return path.is_relative_to(UI_TESTS) and is_test_file(path) and (root / path).is_file()

    changed = set(changed)
    core = [
        (UI_TESTS / target).as_posix()
        for target in CORE_PR_TESTS
        if (root / UI_TESTS / target.split("::", 1)[0]).is_file()
    ]
    direct = {path.as_posix() for path in changed if existing_ui_test(path)}
    sources = [root / path for path in changed if path.is_relative_to(UI_SOURCE) and path.suffix == ".py"]
    extra: set[str] = set()
    if sources:
        extra = (
            {
                path.as_posix()
                for affected in PythonGraph(root).affected_tests(sources)
                if existing_ui_test(path := affected.relative_to(root))
            }
            - direct
            - set(core)
        )
        if len(extra) > GRAPH_LIMIT:
            print(
                f"Skipping import-graph expansion: {len(extra)} extra UI test files exceeds the {GRAPH_LIMIT}-file cap."
            )
            extra.clear()
    targets = deduplicate_targets([*core, *sorted(direct | extra)])
    print(
        f"Selected {len(targets)} Windows targets ({len(direct)} changed files; {len(extra)} extra import-graph files)."
    )
    return targets


@dataclass(frozen=True)
class FullRun:
    sha: str
    completed_at: datetime
    failed: bool
    run_id: int


def windows_run_state(
    jobs: list[dict[str, Any]], run: dict[str, Any], *, tracking: bool = False
) -> tuple[bool, FullRun | None]:
    shards = [job for job in jobs if job["name"] in WINDOWS_JOBS and job["conclusion"] != "skipped"]
    # The push admission marker covers the gap before GitHub creates its matrix.
    # On main, scheduled and manual runs already have unconditional admission.
    if run["status"] != "completed" and (
        any(job["status"] != "completed" for job in shards)
        or (
            len(shards) < len(WINDOWS_JOBS)
            and (
                run["event"] != "push"
                or any(
                    step["name"] == ADMISSION_STEP and step["conclusion"] == "success"
                    for job in jobs
                    if job["name"] == "Detect UI changes"
                    for step in job["steps"]
                )
            )
        )
    ):
        return True, None
    if len(shards) != len(WINDOWS_JOBS) or any(job["status"] != "completed" for job in shards):
        return False, None
    ran_tests = any(
        step["name"] == FULL_STEP and step["conclusion"] in {"success", "failure"}
        for job in shards
        for step in job["steps"]
    )
    conclusions = {job["conclusion"] for job in shards}
    # For batching, only a run that reached the test phase provides a baseline.
    # The issue also tracks selected runs that failed during setup on both shards.
    if (not ran_tests and not tracking) or not conclusions <= {"success", "failure", "timed_out"}:
        return False, None
    return False, FullRun(
        run["head_sha"],
        max(datetime.fromisoformat(job["completed_at"]) for job in shards),
        conclusions != {"success"},
        run["id"],
    )


def windows_jobs(api: Callable[..., Any], run: dict[str, Any]) -> list[dict[str, Any]]:
    endpoint = f"actions/runs/{run['id']}/jobs"
    jobs = api(f"{endpoint}?filter=latest&per_page=100")["jobs"]
    if run["run_attempt"] > 1 and not WINDOWS_JOBS <= {job["name"] for job in jobs}:
        # GitHub can rerun only failed jobs; reuse an earlier shard if it was not rerun.
        all_jobs = api(f"{endpoint}?filter=all&per_page=100", paginate=True)
        newest = {job["name"]: job for job in jobs}
        for job in sorted((job for page in all_jobs for job in page["jobs"]), key=lambda job: -job["run_attempt"]):
            if job["name"] in WINDOWS_JOBS or job["name"] == "Detect UI changes":
                newest.setdefault(job["name"], job)
        return list(newest.values())
    return jobs


def windows_history(
    api: Callable[..., Any], current_run_id: int, *, now: datetime, tracking_since: FullRun | None = None
) -> tuple[bool, FullRun | None]:
    # Runs are listed by creation, not rerun time. GitHub allows reruns for 30 days.
    since = (now - timedelta(days=31)).date()
    pages = api(f"actions/workflows/{WORKFLOW.name}/runs?branch=main&created=%3E%3D{since}&per_page=100", paginate=True)
    recent = [run for page in pages for run in page["workflow_runs"]]
    latest = tracking_since
    events = TRACKER_EVENTS if tracking_since is not None else FULL_EVENTS
    for run in sorted(recent, key=lambda run: run["updated_at"], reverse=True):
        if run["id"] == current_run_id or run["event"] not in events:
            continue
        if run["status"] == "completed" and datetime.fromisoformat(run["updated_at"]) < (
            latest.completed_at if latest is not None else now - BATCH_AGE
        ):
            # A workflow that predates the baseline cannot supersede it. In the
            # batch gate, any completed suite older than six hours already admits.
            continue
        in_progress, completed = windows_run_state(windows_jobs(api, run), run, tracking=tracking_since is not None)
        if in_progress and tracking_since is None:
            return True, None
        if completed is not None and (
            latest is None or (completed.completed_at, completed.run_id) > (latest.completed_at, latest.run_id)
        ):
            latest = completed
    return False, latest


def is_latest_tracker_run(
    api: Callable[..., Any], *, run_id: int, event: str, sha: str, attempt: int, now: datetime
) -> bool:
    run = {"id": run_id, "event": event, "head_sha": sha, "status": "in_progress", "run_attempt": attempt}
    _, current = windows_run_state(windows_jobs(api, run), run, tracking=True)
    if current is None:
        raise RuntimeError(f"Could not read the completed Windows jobs for workflow run {run_id}")
    _, latest = windows_history(api, run_id, now=now, tracking_since=current)
    return latest == current


def ui_commits_since(root: Path, sha: str) -> int | None:
    known = subprocess.run(["git", "cat-file", "-e", f"{sha}^{{commit}}"], cwd=root, capture_output=True)
    if known.returncode != 0:
        return None
    reachable = subprocess.run(["git", "merge-base", "--is-ancestor", sha, "HEAD"], cwd=root, check=False)
    if reachable.returncode == 1:
        return None
    reachable.check_returncode()

    import yaml

    # Read the same positive globs dorny/paths-filter uses. Git's glob pathspecs
    # preserve the distinction between `*.py` (one directory) and `/**` (recursive).
    workflow = yaml.safe_load((root / WORKFLOW).read_text(encoding="utf-8"))
    filters = next(
        step["with"]["filters"] for step in workflow["jobs"]["changes"]["steps"] if step.get("id") == "filter"
    )
    patterns: list[str] = yaml.safe_load(filters)["tests"]
    commits = subprocess.check_output(
        [
            "git",
            "rev-list",
            "--first-parent",
            f"--max-count={BATCH_COMMITS}",
            f"{sha}..HEAD",
            "--",
            *(f":(top,glob){pattern}" for pattern in patterns),
        ],
        cwd=root,
        text=True,
    )
    return len(commits.splitlines())


def batch_decision(
    *, active: bool, latest: FullRun | None, now: datetime, count_commits: Callable[[str], int | None]
) -> tuple[bool, str]:
    if active:
        return False, "another main full Windows run is active"
    if latest is None:
        return True, "no recent completed full Windows run"
    if latest.failed:
        return True, "the latest full Windows run failed"
    if now - latest.completed_at >= BATCH_AGE:
        return True, "at least six hours since the latest full Windows run"
    count = count_commits(latest.sha)
    if count is None:
        return True, "the previous full Windows SHA is not an ancestor"
    if count >= BATCH_COMMITS:
        return True, f"at least {BATCH_COMMITS} UI test input commits since the latest full Windows run"
    return False, f"only {count} UI test input commits and less than six hours since the latest full Windows run"


def gh_api(endpoint: str, *, payload: dict[str, Any] | None = None, method: str = "GET", paginate: bool = False) -> Any:
    command = ["gh", "api", "--method", method, f"repos/{os.environ['GITHUB_REPOSITORY']}/{endpoint}"]
    if paginate:
        command.extend(["--paginate", "--slurp"])
    if payload is not None:
        command.extend(["--input", "-"])
    response = subprocess.run(
        command,
        input=json.dumps(payload) if payload is not None else None,
        check=True,
        stdout=subprocess.PIPE,
        encoding="utf-8",
    )
    return json.loads(response.stdout)


def sync_tracker(api: Callable[..., Any], *, failed: bool, run_url: str, sha: str, event: str, now: datetime) -> None:
    pages = api("issues?state=open&per_page=100", paginate=True)
    issue = next(
        (
            issue
            for page in pages
            for issue in page
            if "pull_request" not in issue
            and issue["user"]["login"] == "github-actions[bot]"
            and TRACKER_MARKER in (issue["body"] or "")
        ),
        None,
    )
    if failed:
        body = (
            f"{TRACKER_MARKER}\n\n"
            "### Component\n\nCI, release, or repository tooling\n\n"
            "### Initial checks\n\n- [x] Looked for an open tracker before filing.\n"
            "- [x] Observed the failure on `main`.\n\n"
            "### Actual and expected behavior\n\n"
            "The full Harness UI Windows test job failed on `main`. Both shards should pass. "
            f"@{TRACKER_ASSIGNEE}, please triage the failing shard in the linked run.\n\n"
            f"### Reproduction\n\nSee the [latest failing run]({run_url}) and its Windows test logs.\n\n"
            f"### Environment\n\n- Runner: `windows-2025`\n- Commit: `{sha}`\n"
            f"- Trigger: `{event}`\n- Detected at: {now.isoformat(timespec='seconds')}\n"
        )
        if issue is None:
            api(
                "issues",
                method="POST",
                payload={
                    "title": "[Bug]: Full Harness UI Windows suite failed",
                    "body": body,
                    "labels": ["bug"],
                    "assignees": [TRACKER_ASSIGNEE],
                },
            )
        else:
            assignees = [user["login"] for user in issue["assignees"]]
            payload: dict[str, Any] = {"body": body}
            if TRACKER_ASSIGNEE.casefold() not in {login.casefold() for login in assignees}:
                payload["assignees"] = [*assignees, TRACKER_ASSIGNEE]
            api(f"issues/{issue['number']}", method="PATCH", payload=payload)
    elif issue is not None:
        endpoint = f"issues/{issue['number']}"
        api(
            f"{endpoint}/comments",
            method="POST",
            payload={"body": f"Both Windows shards passed in [this run]({run_url}) at `{sha}`. Closing the tracker."},
        )
        api(endpoint, method="PATCH", payload={"state": "closed", "state_reason": "completed"})


def output(name: str, value: str) -> None:
    with Path(os.environ["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as stream:
        print(f"{name}={value}", file=stream)


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("select-pr", "test-pr", "batch", "tracker"))
    command = parser.parse_args().command
    root = Path.cwd()
    if command == "select-pr":
        targets = select_pr_targets(root, changed_pr_paths(root, os.environ["PR_BASE_SHA"]))
        if not targets:
            raise SystemExit("No Windows PR test targets exist in this checkout")
        output("targets", json.dumps(targets))
    elif command == "test-pr":
        targets = json.loads(os.environ["UI_WINDOWS_SELECTION"])
        return subprocess.call(
            [
                sys.executable,
                "-m",
                "pytest",
                "-n",
                "4",
                "--dist",
                "loadgroup",
                "--durations=20",
                "--junitxml=test-results/ui-native.xml",
                *targets,
            ]
        )
    elif command == "batch":
        now = datetime.now(UTC)
        active, latest = windows_history(gh_api, int(os.environ["GITHUB_RUN_ID"]), now=now)
        run, reason = batch_decision(
            active=active, latest=latest, now=now, count_commits=lambda sha: ui_commits_since(root, sha)
        )
        print(f"Full Windows batch: {reason}.")
        output("run_full", str(run).lower())
    else:
        run_url = f"{os.environ['GITHUB_SERVER_URL']}/{os.environ['GITHUB_REPOSITORY']}/actions/runs/{os.environ['GITHUB_RUN_ID']}"
        sha = os.environ["GITHUB_SHA"]
        event = os.environ["GITHUB_EVENT_NAME"]
        now = datetime.now(UTC)
        run_id = int(os.environ["GITHUB_RUN_ID"])
        if is_latest_tracker_run(
            gh_api, run_id=run_id, event=event, sha=sha, attempt=int(os.environ["GITHUB_RUN_ATTEMPT"]), now=now
        ):
            sync_tracker(
                gh_api,
                failed=os.environ["UI_WINDOWS_RESULT"] == "failure",
                run_url=run_url,
                sha=sha,
                event=event,
                now=now,
            )
        else:
            print("Skipping tracker update: a newer full Windows verdict is available.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
