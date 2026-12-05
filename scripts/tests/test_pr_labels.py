from __future__ import annotations

import atexit
import functools
import json
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[2]
WORKFLOW = ROOT / ".github/workflows/pr-labels.yml"

_NODE_WORKER_SCRIPT = r"""
import readline from 'node:readline';
const rl = readline.createInterface({input: process.stdin, crlfDelay: Infinity});
const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;
for await (const line of rl) {
  if (!line) continue;
  const req = JSON.parse(line);
  try {
    if (req.kind === 'labels') {
      const calls = [];
      const notices = [];
      const context = {repo: {owner: 'owner', repo: 'repo'}, payload: {pull_request: req.pr}};
      const github = {rest: {issues: {addLabels: async args => calls.push(args)}}};
      const core = {notice: message => notices.push(message)};
      await new AsyncFunction('context', 'github', 'core', req.script)(context, github, core);
      process.stdout.write(JSON.stringify({ok: true, value: {calls, notices}}) + '\n');
    } else if (req.kind === 'compat') {
      const calls = [];
      const context = {repo: {owner: 'owner', repo: 'repo'}, payload: {pull_request: {number: 42}}};
      const github = {
        paginate: async method => method === 'files' ? req.files : req.comments,
        rest: {
          pulls: {listFiles: 'files'},
          issues: {
            listComments: 'comments',
            createComment: async args => calls.push({action: 'create', ...args}),
            updateComment: async args => calls.push({action: 'update', ...args}),
          },
        },
      };
      await new AsyncFunction('context', 'github', req.script)(context, github);
      process.stdout.write(JSON.stringify({ok: true, value: calls}) + '\n');
    }
  } catch (err) {
    process.stdout.write(JSON.stringify({ok: false, error: String(err && err.stack || err)}) + '\n');
  }
}
"""

_NODE_WORKER: subprocess.Popen[str] | None = None


def _run_node(payload: dict) -> object:
    global _NODE_WORKER
    if _NODE_WORKER is None or _NODE_WORKER.poll() is not None:
        _NODE_WORKER = subprocess.Popen(
            ["node", "--input-type=module", "-e", _NODE_WORKER_SCRIPT],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
    assert _NODE_WORKER.stdin is not None and _NODE_WORKER.stdout is not None
    _NODE_WORKER.stdin.write(json.dumps(payload) + "\n")
    _NODE_WORKER.stdin.flush()
    line = _NODE_WORKER.stdout.readline()
    if not line:
        stderr = _NODE_WORKER.stderr.read() if _NODE_WORKER.stderr else ""
        raise RuntimeError(f"node worker exited unexpectedly: {stderr}")
    response = json.loads(line)
    if not response["ok"]:
        raise RuntimeError(response["error"])
    return response["value"]


def _close_node_worker() -> None:
    global _NODE_WORKER
    if _NODE_WORKER is not None:
        try:
            if _NODE_WORKER.stdin:
                _NODE_WORKER.stdin.close()
            _NODE_WORKER.wait(timeout=5)
        except Exception:
            _NODE_WORKER.kill()
        _NODE_WORKER = None


atexit.register(_close_node_worker)


@functools.lru_cache(maxsize=1)
def _workflow() -> dict:
    return yaml.load(WORKFLOW.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)


@pytest.mark.parametrize(
    ("title", "body", "existing", "expected", "suggested_scope"),
    [
        *[
            (f"feat(a13n-{scope})!: simplify interfaces", "", ["bug"], ["breaking-change"], scope)
            for scope in ("harness", "stream-protocol", "harness-ui", "service", "envd", "logging")
        ],
        ("feat(a13n-unknown): add support", "", [], ["enhancement"], None),
        ("feat(a13n-harness-ui${process.exit}): add support", "", [], ["enhancement"], None),
        ("feat(ui): add previews", "", [], ["enhancement"], None),
        ("perf(runtime): reduce allocations", "", [], ["enhancement"], None),
        ("fix(envd): retain errors", "", [], ["bug"], None),
        ("revert(ui): restore defaults", "", [], ["bug"], None),
        ("docs: explain setup", "", [], ["documentation"], None),
        ("chore(ci): update runners", "", [], ["chore"], None),
        ("refactor(runtime): simplify calls", "", [], ["chore"], None),
        ("test(runtime): cover recovery", "", [], ["chore"], None),
        ("ci: adjust jobs", "", [], ["chore"], None),
        ("build: update tooling", "", [], ["chore"], None),
        ("style: format sources", "", [], ["chore"], None),
        ("feat(api)!: remove old fields", "", [], ["enhancement", "breaking-change"], None),
        (
            "fix(api): update defaults",
            "Details\n\nBREAKING CHANGE: migrate config",
            [],
            ["bug", "breaking-change"],
            None,
        ),
        ("fix(api): update defaults", "BREAKING-CHANGE: migrate config", [], ["bug", "breaking-change"], None),
        ("feat(api)!: update defaults", "", ["bug", "help wanted"], ["breaking-change"], None),
        ("feat(api)!: update defaults", "", ["bug", "breaking-change"], [], None),
        ("feat(ui): add previews", "", ["enhancement"], [], None),
        ("feat(ui): add previews", "", ["chore"], [], None),
        ("fix(ui): correct layout", "", ["help wanted"], ["bug"], None),
        ("Update UI", "", [], [], None),
        ("constructor: not a recognized type", "", [], [], None),
        ("feat(ui): ${process.exit(1)}", "", [], ["enhancement"], None),
    ],
)
def test_auto_labels_preserve_manual_choices_and_treat_pr_text_as_data(
    title, body, existing, expected, suggested_scope
):
    script = _workflow()["jobs"]["labels"]["steps"][0]["with"]["script"]
    output = _run_node(
        {
            "kind": "labels",
            "script": script,
            "pr": {"number": 42, "title": title, "body": body, "labels": [{"name": label} for label in existing]},
        }
    )
    assert isinstance(output, dict)
    assert output["calls"] == (
        [{"owner": "owner", "repo": "repo", "issue_number": 42, "labels": expected}] if expected else []
    )
    if suggested_scope:
        assert output["notices"] == [
            f"Use ({suggested_scope}) instead of (a13n-{suggested_scope}) in the PR title. "
            "See Canonical Scopes in CONTRIBUTING.md."
        ]
    elif title in ("Update UI", "constructor: not a recognized type"):
        assert len(output["notices"]) == 1
        assert output["notices"][0].startswith("No type inferred")
    else:
        assert output["notices"] == []


def test_auto_labels_run_only_on_open_and_ready_without_executing_pr_code():
    workflow = _workflow()
    assert workflow["on"] == {
        "pull_request_target": {"types": ["opened", "synchronize", "reopened", "ready_for_review"]}
    }
    assert workflow["jobs"]["labels"]["if"] == (
        "github.event.action == 'opened' || github.event.action == 'ready_for_review'"
    )
    assert workflow["permissions"] == {"pull-requests": "write"}
    steps = workflow["jobs"]["labels"]["steps"]
    assert len(steps) == 1
    assert steps[0]["uses"] == "actions/github-script@v8"
    assert "${{" not in steps[0]["with"]["script"]


@pytest.mark.parametrize("status", ["added", "modified", "removed", "renamed"])
def test_compatibility_notice_handles_baseline_changes_and_renames(status):
    prefix = "packages/a13n-harness/tests/fixtures/compatibility/"
    file = {"filename": prefix + "agent.json", "status": status}
    if status == "renamed":
        file.update(filename="elsewhere/agent.json", previous_filename=prefix + "agent.json")
    calls = _compatibility_notice([file])
    assert len(calls) == 1
    assert calls[0]["action"] == "create"
    assert "human review requested" in calls[0]["body"]
    assert "explicit human agreement" in calls[0]["body"]
    assert "1 changed files" in calls[0]["body"]


def _compatibility_notice(files, comments=()):
    script = _workflow()["jobs"]["compatibility-review"]["steps"][0]["with"]["script"]
    return _run_node({"kind": "compat", "script": script, "files": files, "comments": list(comments)})


def test_compatibility_notice_is_idempotent_and_never_edits_human_comments():
    files = [{"filename": "packages/a13n-harness/tests/fixtures/compatibility/agent.json", "status": "modified"}]
    body = _compatibility_notice(files)[0]["body"]
    human = {"id": 7, "user": {"login": "human"}, "body": body}
    assert _compatibility_notice(files, [human])[0]["action"] == "create"
    previous = {"id": 8, "user": {"login": "github-actions[bot]"}, "body": body}
    assert _compatibility_notice(files, [previous]) == []
    changed = _compatibility_notice(files * 2, [human, previous])
    assert changed[0]["action"] == "update"
    assert changed[0]["comment_id"] == 8
    cleared = _compatibility_notice([], [previous])
    assert "No Harness compatibility baseline changes remain" in cleared[0]["body"]
    assert _compatibility_notice([], [human]) == []
    assert _compatibility_notice([{"filename": "README.md", "status": "modified"}]) == []


def test_compatibility_notice_never_evaluates_or_echoes_untrusted_filenames():
    files = [
        {
            "filename": "packages/a13n-harness/tests/fixtures/compatibility/`@everyone${process.exit(1)}",
            "status": "added",
        }
    ]
    body = _compatibility_notice(files)[0]["body"]
    assert "@everyone" not in body
    assert "process.exit" not in body
    job = _workflow()["jobs"]["compatibility-review"]
    assert job["concurrency"]["cancel-in-progress"] == "false"
    assert len(job["steps"]) == 1
    assert job["steps"][0]["uses"] == "actions/github-script@v8"
    assert "${{" not in job["steps"][0]["with"]["script"]


def test_release_jobs_can_read_labels_without_changing_publish_graphs():
    workflows = list((ROOT / ".github/workflows").glob("release-a13n-*.yml"))
    from scripts.release_version import COMPONENTS

    assert {path.stem.removeprefix("release-") for path in workflows} == set(COMPONENTS)
    for path in workflows:
        workflow = yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
        assert set(workflow["on"]) == {"push"}
        release = workflow["jobs"]["create-release"]
        assert release["permissions"]["pull-requests"] == "read"
        checkout = next(step for step in release["steps"] if step.get("uses", "").startswith("actions/checkout@"))
        assert checkout["with"]["fetch-depth"] == "0"
        assert "preflight" not in workflow["jobs"]


def test_all_pr_ci_entry_jobs_skip_drafts_and_listen_for_readiness():
    for path in (ROOT / ".github/workflows").glob("*.yml"):
        workflow = yaml.load(path.read_text(encoding="utf-8"), Loader=yaml.BaseLoader)
        events = workflow["on"]
        if "pull_request" not in events:
            continue
        assert "ready_for_review" in events["pull_request"]["types"], path.name
        for name, job in workflow["jobs"].items():
            # Ordinary dependent jobs inherit their entry job's skip. Aggregate
            # jobs using always() need their own guard to avoid waking a runner.
            condition = job.get("if", "")
            if not job.get("needs") or "always()" in condition:
                assert "github.event_name != 'pull_request'" in condition, (path.name, name)
                assert "github.event.pull_request.draft == false" in condition, (path.name, name)
