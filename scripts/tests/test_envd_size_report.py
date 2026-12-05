from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[2]
REPORTER = ROOT / ".github/scripts/envd-size-comment.cjs"
SIZE_WORKFLOW = "./.github/workflows/ci-envd-size-build.yml"
pytestmark = pytest.mark.skipif(shutil.which("node") is None, reason="Node.js required")
REPORT = dict(
    target="x86_64-unknown-linux-gnu",
    variant="default",
    binary_bytes=12,
    archive_bytes=7,
    binary_budget=32,
    archive_budget=16,
    microsandbox_copies=None,
)


def _size_builds():
    producer = yaml.safe_load((ROOT / ".github/workflows/ci-a13n-envd.yml").read_text())
    for job in producer["jobs"].values():
        if job.get("uses") != SIZE_WORKFLOW:
            continue
        if "strategy" in job:
            for row in job["strategy"]["matrix"]["include"]:
                yield row["target"], row["envd-variant"], row["cache-key"]
        else:
            inputs = job["with"]
            yield inputs["target"], inputs["variant"], inputs["cache_key"]


def test_reporter_uses_trusted_code_and_completed_run_artifacts():
    workflow = yaml.safe_load((ROOT / ".github/workflows/envd-size-report.yml").read_text())
    assert workflow["permissions"]["pull-requests"] == "write"
    steps = workflow["jobs"]["comment"]["steps"]
    assert steps[0]["with"]["ref"] == "${{ github.workflow_sha }}"
    assert steps[0]["with"]["persist-credentials"] is False
    assert steps[1]["with"]["run-id"] == "${{ github.event.workflow_run.id }}"
    assert "workflow_run" in workflow[True]
    assert steps[1]["with"]["pattern"] == "envd-size-*-attempt-${{ github.event.workflow_run.run_attempt }}"
    producer = yaml.safe_load((ROOT / SIZE_WORKFLOW.removeprefix("./")).read_text())
    (upload,) = [
        step
        for step in producer["jobs"]["build"]["steps"]
        if step.get("with", {}).get("path") == "test-results/size/report.json"
    ]
    assert upload["uses"].startswith("actions/upload-artifact@") and upload["if"] == "always()"
    assert upload["with"]["name"] == "envd-size-${{ inputs.cache_key }}-attempt-${{ github.run_attempt }}"
    builds = list(_size_builds())
    assert (
        len({key for _, _, key in builds})
        == len({(target, variant) for target, variant, _ in builds})
        == len(builds)
        == 9
    )


@pytest.mark.parametrize(
    "scenario",
    [
        "create",
        "update",
        "fork",
        "wrong_repository",
        "stale",
        "moved",
        "newer",
        "empty",
        "invalid",
        "rerun",
        "old_attempt",
    ],
)
def test_reporter_posts_only_for_current_head_and_upserts(tmp_path, scenario):
    directory = tmp_path / "envd-size-test-attempt-1"
    directory.mkdir()
    if scenario == "rerun":
        current = tmp_path / "envd-size-test-attempt-2"
        current.mkdir()
        (current / "report.json").write_text(json.dumps(REPORT | {"binary_bytes": 33}))
    if scenario != "empty":
        (directory / "report.json").write_text(
            json.dumps(REPORT | ({"target": "<untrusted>"} if scenario == "invalid" else {}))
        )
    program = r"""
const {post, render} = require(process.argv[1]);
const scenario = process.argv[2];
const run = {id: 10, run_attempt: 1, event: 'pull_request', head_sha: 'abc123', head_repository: {id: 20}};
const context = {repo: {owner: 'owner', repo: 'repo'}, payload: {workflow_run: run}};
// A fork head belongs to a different repository than the base, but still matches
// the completed run's head_repository. A mismatched repository must be ignored.
if (scenario === 'fork') run.head_repository.id = 999;
if (['rerun', 'old_attempt'].includes(scenario)) run.run_attempt = 2;
const head = {sha: scenario === 'stale' ? 'previous' : 'abc123',
    repo: {id: scenario === 'wrong_repository' ? 888 : run.head_repository.id}};
const calls = [];
const previous = ['update', 'newer'].includes(scenario) ? [{id: 42, user: {login: 'github-actions[bot]'},
    body: render([], {...run, id: scenario === 'newer' ? 11 : 9}, context.repo)}] : [];
const github = {rest: {pulls: {list: 'pulls', get: async () => ({data: {head: {sha: scenario === 'moved' ? 'changed' : 'abc123'}}})},
    issues: {listComments: 'comments', createComment: async args => calls.push(['create', args]), updateComment: async args => calls.push(['update', args])}},
    paginate: async method => method === 'pulls' ? [{number: 7, head}] : previous};
post({github, context, core: {info() {}}, directory: process.cwd()})
  .then(() => console.log(JSON.stringify({calls})))
  .catch(error => console.log(JSON.stringify({error: error.message, calls})));
"""
    result = subprocess.run(
        ["node", "-e", program, str(REPORTER), scenario], cwd=tmp_path, text=True, capture_output=True, check=True
    )
    data = json.loads(result.stdout)
    if scenario in {"create", "update", "fork", "rerun"}:
        assert len(data["calls"]) == 1
        operation, args = data["calls"][0]
        assert operation == ("create" if scenario in {"fork", "rerun"} else scenario)
        assert "| Linux x86_64 | Default |" in args["body"]
        if scenario == "rerun":
            assert "**1 of 1 reported builds failed.**" in args["body"]
        else:
            assert "**1 build within budget.**" in args["body"]
        assert "<summary>Budgets and build details</summary>" in args["body"]
        expected_builds = len(list(_size_builds()))
        assert f"1/{expected_builds} build reports available for this attempt" in args["body"]
        if scenario == "rerun":
            assert "(attempt 2)" in args["body"]
            assert "earlier attempts are not remeasured" in args["body"]
    else:
        assert data["calls"] == []
        if scenario == "invalid":
            assert data["error"] == "Invalid build identity"


@pytest.mark.parametrize("copies", [0, 1, 7])
@pytest.mark.parametrize("asset, label", [("microsandbox_copies", "runtime"), ("guest_worker_copies", "guest worker")])
def test_report_render_shows_vm_duplication_failure(copies, asset, label):
    report = REPORT | {"variant": "vm", "microsandbox_copies": 1, asset: copies}
    program = "console.log(require(process.argv[1]).render([JSON.parse(process.argv[2])], {id: 1, head_sha: 'abc', run_attempt: 1}, {owner: 'o', repo: 'r'}))"
    result = subprocess.run(
        ["node", "-e", program, str(REPORTER), json.dumps(report)], capture_output=True, text=True, check=True
    )
    assert ("**FAIL**" in result.stdout) is (copies != 1)
    assert (f"{copies} {label} copies (expected 1)" in result.stdout) is (copies != 1)


def test_report_render_distinguishes_slim_from_ordinary():
    reports = [REPORT, REPORT | {"variant": "slim"}]
    program = "console.log(require(process.argv[1]).render(JSON.parse(process.argv[2]), {id: 1, head_sha: 'abc', run_attempt: 1}, {owner: 'o', repo: 'r'}))"
    result = subprocess.run(
        ["node", "-e", program, str(REPORTER), json.dumps(reports)], capture_output=True, text=True, check=True
    )
    assert "| Default |" in result.stdout
    assert "| Slim |" in result.stdout


@pytest.mark.parametrize("missing", [0, 1])
def test_report_render_counts_every_size_build(missing):
    reports = [
        REPORT | {"target": target, "variant": variant, "microsandbox_copies": 1, "guest_worker_copies": 1}
        for target, variant, _ in _size_builds()
    ]
    program = "console.log(require(process.argv[1]).render(JSON.parse(process.argv[2]), {id: 1, head_sha: 'abc', run_attempt: 1}, {owner: 'o', repo: 'r'}))"
    result = subprocess.run(
        ["node", "-e", program, str(REPORTER), json.dumps(reports[missing:])],
        capture_output=True,
        text=True,
        check=True,
    )
    assert f"**{len(reports) - missing} builds within budget.**" in result.stdout
    if missing:
        assert f"{len(reports) - missing}/{len(reports)} build reports available" in result.stdout
    else:
        assert "build reports available" not in result.stdout
