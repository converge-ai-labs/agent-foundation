"""Select Windows UI tests, batch full runs on main, and track failures."""

from __future__ import annotations

import argparse
import ast
import json
import os
import subprocess
import sys
from collections import defaultdict
from collections.abc import Callable
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

UI_PACKAGE = Path("packages/a13n-harness-ui")
UI_TESTS = UI_PACKAGE / "tests"
UI_SOURCE = UI_PACKAGE / "a13n_harness_ui"
WORKFLOW = ".github/workflows/ci-a13n-harness-ui.yml"
UI_TEST_INPUTS = (
    UI_PACKAGE.as_posix(),
    "packages/a13n-harness/a13n_harness",
    "packages/a13n-stream-protocol/a13n_stream_protocol",
    "packages/a13n-logging/a13n_logging",
    "packages/a13n-envd-client/a13n_envd_client",
    "packages/a13n-harness/pyproject.toml",
    "packages/a13n-stream-protocol/pyproject.toml",
    "packages/a13n-logging/pyproject.toml",
    "packages/a13n-envd-client/pyproject.toml",
    "conftest.py",
    "Makefile",
    "pyproject.toml",
    "uv.lock",
    "scripts/ci_ui_windows.py",
    "scripts/run_python_tests.py",
    ".github/ui-test-durations.json",
    WORKFLOW,
)
CORE_PR_TESTS = (
    "test_entrypoint.py",
    "test_acp.py::test_acp_stdio_wire",
    "test_acp_transport.py::test_windows_stdio_pipe_transport",
    "test_acp_execution_inputs.py::test_acp_host_inputs_and_inbox_links[files]",
    "test_acp_execution_inputs.py::test_acp_attachments_embedded_context_image_fallback_and_multimodal_steering",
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
BACKSTOP_EVENTS = {"schedule", "workflow_dispatch"}
WINDOWS_JOBS = {"UI Windows (1)", "UI Windows (2)"}
TRACKER_MARKER = "<!-- a13n-ui-windows-full-tracker -->"
TRACKER_ASSIGNEE = "Wh1isper"
OPEN_TRACKERS = "issues?state=open&creator=github-actions%5Bbot%5D&per_page=100"


def changed_pr_paths(root: Path, base_sha: str) -> list[Path]:
    # HEAD is the PR merge checkout. Treat a renamed test as a new destination.
    changed = subprocess.check_output(
        ["git", "diff", "--name-only", "--no-renames", "-z", base_sha, "HEAD", "--", str(UI_SOURCE), str(UI_TESTS)],
        cwd=root,
    )
    return [Path(os.fsdecode(path)) for path in changed.split(b"\0") if path]


def module_name(path: Path) -> str:
    parts = path.relative_to(UI_PACKAGE).with_suffix("").parts
    return ".".join(parts[:-1] if path.name == "__init__.py" else parts)


def import_affected(root: Path, changed: set[Path]) -> set[Path]:
    """Walk reverse edges for static imports between UI source and test modules."""
    importers: dict[str, set[Path]] = defaultdict(set)
    for directory in (UI_SOURCE, UI_TESTS):
        for file in (root / directory).rglob("*.py"):
            path = file.relative_to(root)
            package = module_name(path).split(".")
            if path.name != "__init__.py":
                package.pop()
            try:
                tree = ast.parse(file.read_bytes(), filename=str(path))
            except SyntaxError:
                continue  # Lint and pytest report invalid Python; keep selecting the core tests.
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    names = [alias.name for alias in node.names]
                elif isinstance(node, ast.ImportFrom):
                    prefix = package[: max(0, len(package) + 1 - node.level)] if node.level else []
                    base = ".".join([*prefix, node.module or ""]).rstrip(".")
                    names = [base, *(f"{base}.{alias.name}" for alias in node.names)]
                else:
                    continue
                for name in names:
                    while name.partition(".")[0] in {"a13n_harness_ui", "tests"}:
                        importers[name].add(path)
                        name = name.rpartition(".")[0]
    queue = list(changed)
    seen = set(changed)
    while queue:
        for path in importers[module_name(queue.pop())] - seen:
            seen.add(path)
            queue.append(path)
    return seen - changed


def select_pr_targets(root: Path, changed: list[Path]) -> list[str]:
    def ui_test(path: Path) -> bool:
        return (
            path.is_relative_to(UI_TESTS)
            and (path.match("test_*.py") or path.match("*_test.py"))
            and (root / path).is_file()
        )

    core = [
        (UI_TESTS / target).as_posix()
        for target in CORE_PR_TESTS
        if (root / UI_TESTS / target.split("::", 1)[0]).is_file()
    ]
    direct = {path.as_posix() for path in changed if ui_test(path)}
    sources = {path for path in changed if path.is_relative_to(UI_SOURCE) and path.suffix == ".py"}
    affected = import_affected(root, sources) if sources else set()
    extra = {path.as_posix() for path in affected if ui_test(path)} - direct - set(core)
    if len(extra) > GRAPH_LIMIT:
        print(f"Skipping import-graph expansion: {len(extra)} extra UI test files exceed the {GRAPH_LIMIT}-file cap.")
        extra.clear()
    files = direct | extra
    targets = [target for target in core if target.split("::", 1)[0] not in files] + sorted(files)
    print(
        f"Selected {len(targets)} Windows targets ({len(direct)} changed files; {len(extra)} extra import-graph files)."
    )
    return targets


@dataclass(frozen=True)
class FullRun:
    sha: str
    completed_at: datetime
    failed: bool


def windows_history(api: Callable[..., Any], current_run_id: int) -> tuple[bool, FullRun | None]:
    workflow = Path(WORKFLOW).name
    recent = api(f"actions/workflows/{workflow}/runs?branch=main&per_page=30")["workflow_runs"]
    for run in recent:
        if run["id"] == current_run_id or run["event"] not in BACKSTOP_EVENTS | {"push"}:
            continue
        active = run["status"] != "completed"
        if active and run["event"] in BACKSTOP_EVENTS:
            return True, None
        jobs = api(f"actions/runs/{run['id']}/jobs?per_page=100")["jobs"]
        shards = {job["name"]: job for job in jobs if job["name"] in WINDOWS_JOBS}
        if active:
            if any(job["status"] != "completed" for job in shards.values()):
                return True, None
        elif shards.keys() == WINDOWS_JOBS and all(
            job["status"] == "completed" and job["conclusion"] in {"success", "failure", "timed_out"}
            for job in shards.values()
        ):
            finished = max(datetime.fromisoformat(job["completed_at"]) for job in shards.values())
            failed = any(job["conclusion"] != "success" for job in shards.values())
            return False, FullRun(run["head_sha"], finished, failed)
    return False, None


def ui_commits_since(root: Path, sha: str) -> int | None:
    if subprocess.run(["git", "merge-base", "--is-ancestor", sha, "HEAD"], cwd=root, capture_output=True).returncode:
        return None
    commits = subprocess.check_output(
        ["git", "rev-list", "--first-parent", f"--max-count={BATCH_COMMITS}", f"{sha}..HEAD", "--", *UI_TEST_INPUTS],
        cwd=root,
    )
    return len(commits.splitlines())


def should_run_full(active: bool, latest: FullRun | None, now: datetime, count: Callable[[str], int | None]) -> bool:
    if active:
        return False
    if latest is None or latest.failed or now - latest.completed_at >= BATCH_AGE:
        return True
    commits = count(latest.sha)
    return commits is None or commits >= BATCH_COMMITS


def gh_api(endpoint: str, *, payload: dict[str, Any] | None = None, method: str = "GET") -> Any:
    command = ["gh", "api", "--method", method, f"repos/{os.environ['GITHUB_REPOSITORY']}/{endpoint}"]
    if payload is not None:
        command.extend(["--input", "-"])
    data = json.dumps(payload).encode() if payload is not None else None
    return json.loads(subprocess.check_output(command, input=data))


def sync_tracker(api: Callable[..., Any], *, failed: bool, run_url: str, sha: str, event: str, now: datetime) -> None:
    issue = next(
        (item for item in api(OPEN_TRACKERS) if "pull_request" not in item and TRACKER_MARKER in (item["body"] or "")),
        None,
    )
    if failed:
        body = (
            f"{TRACKER_MARKER}\n\n"
            "### Component\n\nCI, release, or repository tooling\n\n"
            "### Initial checks\n\n- [x] Looked for an open tracker before filing.\n- [x] Observed the failure on `main`.\n\n"
            "### Actual and expected behavior\n\nThe full Harness UI Windows suite failed on `main`. Both shards should pass. "
            f"@{TRACKER_ASSIGNEE}, please triage the failing shard in the linked run.\n\n"
            f"### Reproduction\n\nSee the [latest failing run]({run_url}) and its Windows test logs.\n\n"
            f"### Environment\n\n- Runner: `windows-2025`\n- Commit: `{sha}`\n- Trigger: `{event}`\n- Detected at: {now.isoformat(timespec='seconds')}\n"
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


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("command", choices=("select-pr", "test-pr", "batch", "tracker"))
    command = parser.parse_args().command
    root = Path.cwd()
    env = os.environ
    if command == "test-pr":
        targets = json.loads(env["UI_WINDOWS_SELECTION"])
        flags = "-n 4 --dist loadgroup --durations=20 --junitxml=test-results/ui-native.xml".split()
        return subprocess.call([sys.executable, "-m", "pytest", *flags, *targets])
    if command == "tracker":
        url = f"{env['GITHUB_SERVER_URL']}/{env['GITHUB_REPOSITORY']}/actions/runs/{env['GITHUB_RUN_ID']}"
        failed, sha, event = env["UI_WINDOWS_RESULT"] == "failure", env["GITHUB_SHA"], env["GITHUB_EVENT_NAME"]
        sync_tracker(gh_api, failed=failed, run_url=url, sha=sha, event=event, now=datetime.now(UTC))
        return 0
    if command == "select-pr":
        targets = select_pr_targets(root, changed_pr_paths(root, env["PR_BASE_SHA"]))
        if not targets:
            raise SystemExit("No Windows PR test targets exist in this checkout")
        output = f"targets={json.dumps(targets)}"
    else:
        active, latest = windows_history(gh_api, int(env["GITHUB_RUN_ID"]))
        run = should_run_full(active, latest, datetime.now(UTC), lambda sha: ui_commits_since(root, sha))
        print(f"Full Windows batch: {'selected' if run else 'skipped'} (active={active}, latest={latest})")
        output = f"run_full={str(run).lower()}"
    with Path(env["GITHUB_OUTPUT"]).open("a", encoding="utf-8") as stream:
        print(output, file=stream)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
