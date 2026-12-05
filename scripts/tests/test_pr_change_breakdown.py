from __future__ import annotations

import atexit
import json
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[2]
MODULE = ROOT / ".github/scripts/pr-change-breakdown.cjs"
RULES = ROOT / ".github/scripts/pr-change-rules.cjs"
PR = {
    "number": 42,
    "state": "open",
    "html_url": "https://github.com/owner/repo/pull/42",
    "head": {"sha": "a" * 40},
    "base": {"sha": "b" * 40},
}

_NODE_WORKER_SCRIPT = r"""
const readline = require('node:readline');
const rl = readline.createInterface({input: process.stdin, crlfDelay: Infinity});
const AsyncFunction = Object.getPrototypeOf(async function () {}).constructor;
(async () => {
  for await (const line of rl) {
    if (!line) continue;
    const req = JSON.parse(line);
    try {
      const fn = new AsyncFunction('input', 'require', req.script);
      const value = await fn(req.data, require);
      process.stdout.write(JSON.stringify({ok: true, value}) + '\n');
    } catch (err) {
      process.stdout.write(JSON.stringify({ok: false, error: String(err && err.stack || err)}) + '\n');
    }
  }
})();
"""

_NODE_WORKER: subprocess.Popen[str] | None = None


def _get_node_worker() -> subprocess.Popen[str]:
    global _NODE_WORKER
    if _NODE_WORKER is None or _NODE_WORKER.poll() is not None:
        _NODE_WORKER = subprocess.Popen(
            ["node", "-e", _NODE_WORKER_SCRIPT],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
            cwd=ROOT,
        )
    return _NODE_WORKER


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


def node(script, data):
    worker = _get_node_worker()
    assert worker.stdin is not None and worker.stdout is not None
    worker.stdin.write(json.dumps({"script": script, "data": data}) + "\n")
    worker.stdin.flush()
    line = worker.stdout.readline()
    if not line:
        stderr = worker.stderr.read() if worker.stderr else ""
        raise RuntimeError(f"node worker exited unexpectedly: {stderr}")
    response = json.loads(line)
    if not response["ok"]:
        raise RuntimeError(response["error"])
    return response["value"]


@pytest.mark.parametrize(
    ("path", "category"),
    [
        ("packages/a13n-harness/a13n_harness/agent.py", "Core libraries & services"),
        ("packages/a13n-harness/tests/fixtures/compatibility/agent.json", "Tests & fixtures"),
        ("packages/a13n-service/tests/test_migrations.py", "Tests & fixtures"),
        ("packages/a13n-service/a13n_service/migrations/env.py", "Protocols & migrations"),
        ("frontend/apps/a13n-harness-ui/src/app.test.tsx", "Tests & fixtures"),
        ("frontend/apps/a13n-console/src/app.tsx", "UI & presentation"),
        ("frontend/apps/a13n-site/blog/markdown.ts", "UI & presentation"),
        ("frontend/apps/a13n-console/src/service-client/schema.ts", "Generated files"),
        ("packages/a13n-envd-client/a13n_envd_client/eip/v1/models.py", "Generated files"),
        ("crates/a13n-envd/src/process.rs", "Core libraries & services"),
        ("crates/a13n-envd/protocol/eip/v1/testdata/golden.json", "Tests & fixtures"),
        ("proto/a13n-envd/eip/v1/common.proto", "Protocols & migrations"),
        ("proto/a13n-service/README.md", "Documentation"),
        ("spec/a13n-harness/01-design.md", "Specifications"),
        ("deploy/docker/images/a13n-service/Dockerfile", "Build, CI & deployment"),
        ("scripts/tests/test_verify.py", "Tests & fixtures"),
        ("e2e/service/scripted.py", "Tests & fixtures"),
        ("scripts/verify.py", "Developer tools & examples"),
        ("examples/demo/main.py", "Developer tools & examples"),
        ("examples/demo/README.md", "Documentation"),
        ("frontend/apps/a13n-site/posts/hello-world/cover.svg", "Documentation"),
        ("packages/a13n-harness/pyproject.toml", "Dependencies & lockfiles"),
        ("release-dependencies.toml", "Dependencies & lockfiles"),
        ("frontend/pnpm-lock.yaml", "Dependencies & lockfiles"),
        ("crates/a13n-envd/build_support/mod.rs", "Build, CI & deployment"),
        ("frontend/apps/a13n-console/tsconfig.json", "Build, CI & deployment"),
        ("frontend/packages/a13n-ui/dev/showcase.tsx", "Developer tools & examples"),
        ("frontend/packages/a13n-ui/LICENSE.coss", "Documentation"),
        ("packages/a13n-harness-ui/a13n_harness_ui/interactive/rendering.py", "UI & presentation"),
        ("packages/a13n-harness-ui/a13n_harness_ui/terminal.py", "UI & presentation"),
        ("packages/a13n-harness-ui/a13n_harness_ui/thread_service.py", "Core libraries & services"),
        ("packages/a13n-harness-ui/tests/interactive/test_rendering.py", "Tests & fixtures"),
        ("frontend/apps/a13n-harness-ui/src/api.generated.ts", "Generated files"),
        ("some-new-surface/file.xyz", "Unclassified"),
    ],
)
def test_classification_precedence(path, category):
    assert (
        node(
            "return require(input.module).classify(input.path);",
            {"module": str(RULES), "path": path},
        )
        == category
    )


@pytest.mark.parametrize(
    ("path", "name"),
    [
        ("deploy/docker/images/a13n-service/Dockerfile", "a13n-service"),
        ("deploy/kubernetes/helm/a13n-service/values.yaml", "a13n-service"),
        ("deploy/kubernetes/README.md", "Repository"),
        ("e2e/service/stack.py", "a13n-service"),
    ],
)
def test_paths_belong_to_their_component(path, name):
    assert (
        node(
            "return require(input.module).component(input.path);",
            {"module": str(RULES), "path": path},
        )
        == name
    )


def file(path, **overrides):
    return {"filename": path, "status": "modified", "additions": 10, "deletions": 2, **overrides}


def render(files, **overrides):
    return node(
        "return require(input.module).report(input.pr, input.files);",
        {"module": str(MODULE), "pr": {**PR, "changed_files": len(files), **overrides}, "files": files},
    )


def test_totals_components_renames_deletions_and_nontext_changes():
    body = render(
        [
            file("packages/a13n-harness/a13n_harness/agent.py"),
            file("frontend/apps/a13n-harness-ui/src/app.tsx"),
            file("docs/new.md", previous_filename="old.md", status="renamed", additions=0, deletions=0),
            file("docs/old.md", status="removed", additions=0, deletions=4),
            file("asset.png", additions=0, deletions=0),
        ]
    )
    assert "5 files · +20 / -8" in body
    assert "> [!IMPORTANT]" in body
    assert "**Core libraries & services · 1 file · +10 / -2**" in body
    assert "**43% of all changed lines**" in body
    assert "UI & presentation: **1 file · +10 / -2**" in body
    assert "| **Total** | **5** | **+20** | **-8** |" in body
    assert "| **🟣 Core libraries &#38; services** | **1** | **+10** | **-2** |" in body
    assert "| 🔷 UI &#38; presentation | 1 | +10 | -2 |" in body
    assert "| a13n-harness | 1 | +10 | -2 |" in body
    assert "| a13n-harness-ui | 1 | +10 | -2 |" in body
    assert "old.md &#8594; docs/new.md" in body
    assert "| removed | +0 | -4 |" in body
    assert "no textual delta" in body
    assert "/files#diff-" in body


def test_incomplete_and_oversized_reports_preserve_honest_totals():
    assert "Incomplete report" in render([file("README.md")], changed_files=3001)
    body = render([file(f"docs/{'long' * 100}-{i}.md") for i in range(3000)])
    assert len(body) < 60000
    assert "3000 files · +30000 / -6000" in body
    assert "file links omitted" in body
    assert body.count("<details>") == body.count("</details>")
    assert "Incomplete report" not in body


def test_untrusted_paths_cannot_inject_markup_or_mentions():
    body = render([file("docs/<details>[@everyone](https://evil)`\n${process.exit(1)}.md")])
    assert "@everyone" not in body
    assert "https://evil" not in body
    assert "${process.exit(1)}" not in body
    assert body.count("<details>") == 1


def publish(files, comments=(), current=None):
    return node(
        """
const calls = [];
let reads = 0;
const github = {
  paginate: async method => method === 'files' ? input.files : input.comments,
  rest: {
    pulls: {listFiles: 'files', get: async () => ({data: reads++ ? input.current : input.pr})},
    issues: {
      listComments: 'comments',
      createComment: async args => calls.push({action: 'create', ...args}),
      updateComment: async args => calls.push({action: 'update', ...args}),
    },
  },
};
await require(input.module).publish({github,
  context: {repo: {owner: 'owner', repo: 'repo'}, payload: {pull_request: input.pr}},
  core: {notice: () => {}},
});
return calls;
""",
        {
            "module": str(MODULE),
            "files": files,
            "comments": comments,
            "pr": {**PR, "changed_files": len(files)},
            "current": current or PR,
        },
    )


def test_publish_updates_one_bot_comment_and_leaves_human_content_alone():
    files = [file("README.md")]
    created = publish(files)[0]
    assert created["action"] == "create"
    human = {"id": 1, "user": {"login": "human"}, "body": created["body"]}
    assert publish(files, [human])[0]["action"] == "create"
    bot = {"id": 2, "user": {"login": "github-actions[bot]"}, "body": created["body"]}
    assert publish(files, [bot]) == []
    updated = publish([file("README.md", additions=20)], [human, bot])[0]
    assert updated["action"] == "update"
    assert updated["comment_id"] == 2
    assert "1 file · +20 / -2" in updated["body"]
    assert "0 files · +0 / -0" in publish([], [bot])[0]["body"]


@pytest.mark.parametrize("change", [{"head": {"sha": "new"}}, {"base": {"sha": "new"}}, {"state": "closed"}])
def test_revision_change_during_collection_does_not_publish(change):
    assert publish([file("README.md")], current={**PR, **change}) == []


def test_workflow_loads_only_trusted_default_branch_code_and_ci_runs_tests():
    workflow = yaml.load((ROOT / ".github/workflows/pr-change-breakdown.yml").read_text(), Loader=yaml.BaseLoader)
    assert set(workflow["on"]) == {"pull_request_target"}
    assert set(workflow["on"]["pull_request_target"]["types"]) == {
        "opened",
        "synchronize",
        "reopened",
        "ready_for_review",
        "edited",
    }
    assert workflow["permissions"] == {"contents": "read", "pull-requests": "write"}
    assert workflow["concurrency"]["cancel-in-progress"] == "false"
    steps = workflow["jobs"]["breakdown"]["steps"]
    assert len(steps) == 2
    assert steps[0]["uses"] == "actions/checkout@v6"
    assert steps[0]["with"]["ref"] == "${{ github.sha }}"
    assert "repository" not in steps[0]["with"]
    assert steps[0]["with"]["persist-credentials"] == "false"
    assert steps[0]["with"]["sparse-checkout-cone-mode"] == "false"
    assert steps[1]["uses"] == "actions/github-script@v8"
    assert "${{" not in steps[1]["with"]["script"]
    ci = yaml.load((ROOT / ".github/workflows/ci-automation.yml").read_text(), Loader=yaml.BaseLoader)
    for event in ("push", "pull_request"):
        assert "scripts/tests/test_pr_change_breakdown.py" in ci["on"][event]["paths"]
    test_step = next(
        step for step in ci["jobs"]["release-tooling"]["steps"] if step.get("name") == "Test release tooling"
    )
    assert "scripts/tests/test_pr_change_breakdown.py" in test_step["run"]


def _fi_blob(data: bytes) -> bytes:
    return f"data {len(data)}\n".encode() + data + b"\n"


@pytest.fixture(scope="module")
def _sparse_checkout_results(
    request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory
) -> dict[str, tuple[Path, str, str, str, dict[Path, bytes]]]:
    module_path = Path(__file__).resolve()
    branches = [
        item.callspec.params["base_branch"]
        for item in request.session.items
        if Path(item.path).resolve() == module_path
        and item.originalname == "test_sparse_checkout_uses_one_trusted_revision_for_all_dependencies"
    ]
    if not branches:
        return {}
    workflow = yaml.load((ROOT / ".github/workflows/pr-change-breakdown.yml").read_text(), Loader=yaml.BaseLoader)
    checkout = workflow["jobs"]["breakdown"]["steps"][0]["with"]
    manifest = Path("proto/a13n-envd/eip/v1/artifacts/generated-files.json")
    dependencies = [MODULE.relative_to(ROOT), RULES.relative_to(ROOT), manifest]
    trusted_files = {
        path: (
            json.dumps({"files": ["trusted/generated.bin"]}).encode("utf-8")
            if path == manifest
            else (ROOT / path).read_bytes()
        )
        for path in dependencies
    }
    untrusted_files = {
        path: (b"throw new Error('PR head code must not run');\n" if path.suffix == ".cjs" else b'{"files": []}')
        for path in dependencies
    }
    root = tmp_path_factory.mktemp("pr-sparse-checkout")
    source = root / "source.git"
    subprocess.run(["git", "init", "--quiet", "--bare", str(source)], check=True)
    stream = [
        b"commit refs/heads/main\nmark :1\ncommitter Workflow test <workflow@example.test> 1700000000 +0000\n",
        _fi_blob(b"Trusted default-branch automation"),
    ]
    for path, content in trusted_files.items():
        stream.extend([f"M 100644 inline {path.as_posix()}\n".encode(), _fi_blob(content)])
    stream.extend(
        [
            b"commit refs/heads/template/app-plugin\nmark :2\n"
            b"committer Workflow test <workflow@example.test> 1700000001 +0000\n",
            _fi_blob(b"Independent template base"),
            b"M 100644 inline README.md\n",
            _fi_blob(b"Template without repository automation\n"),
            b"commit refs/heads/pr-main\nmark :3\ncommitter Workflow test <workflow@example.test> 1700000002 +0000\n",
            _fi_blob(b"Untrusted PR changes"),
            b"from :1\n",
        ]
    )
    for path, content in untrusted_files.items():
        stream.extend([f"M 100644 inline {path.as_posix()}\n".encode(), _fi_blob(content)])
    stream.extend(
        [
            b"commit refs/heads/pr-template\nmark :4\n"
            b"committer Workflow test <workflow@example.test> 1700000003 +0000\n",
            _fi_blob(b"Untrusted PR changes"),
            b"from :2\n",
        ]
    )
    for path, content in untrusted_files.items():
        stream.extend([f"M 100644 inline {path.as_posix()}\n".encode(), _fi_blob(content)])
    subprocess.run(["git", "fast-import", "--quiet"], cwd=source, input=b"".join(stream), check=True)
    shas = subprocess.check_output(
        [
            "git",
            "rev-parse",
            "refs/heads/main",
            "refs/heads/template/app-plugin",
            "refs/heads/pr-main",
            "refs/heads/pr-template",
        ],
        cwd=source,
        text=True,
    ).splitlines()
    trusted_sha, template_base_sha, pr_main_sha, pr_template_sha = shas
    sparse_patterns = checkout["sparse-checkout"].splitlines()

    def _checkout_case(idx: int, base_branch: str):
        base_sha = trusted_sha if base_branch == "main" else template_base_sha
        head_sha = pr_main_sha if base_branch == "main" else pr_template_sha
        event_refs = {
            "${{ github.sha }}": trusted_sha,
            "${{ github.event.pull_request.base.sha }}": base_sha,
            "${{ github.event.pull_request.head.sha }}": head_sha,
        }
        destination = root / f"checkout-{idx}"
        subprocess.run(["git", "clone", "-q", "--no-checkout", str(source), str(destination)], check=True)
        subprocess.run(["git", "sparse-checkout", "set", "--no-cone", *sparse_patterns], cwd=destination, check=True)
        subprocess.run(["git", "checkout", "-q", "--detach", event_refs[checkout["ref"]]], cwd=destination, check=True)
        actual_head = subprocess.check_output(["git", "rev-parse", "HEAD"], cwd=destination, text=True).strip()
        assert actual_head == trusted_sha
        return destination, trusted_sha, base_sha, head_sha, trusted_files

    with ThreadPoolExecutor(max_workers=len(branches)) as pool:
        futures = {branch: pool.submit(_checkout_case, i, branch) for i, branch in enumerate(branches)}
        return {branch: future.result() for branch, future in futures.items()}


@pytest.mark.parametrize("base_branch", ["main", "template/app-plugin"])
def test_sparse_checkout_uses_one_trusted_revision_for_all_dependencies(_sparse_checkout_results, base_branch):
    destination, _trusted_sha, base_sha, head_sha, trusted_files = _sparse_checkout_results[base_branch]
    for path, content in trusted_files.items():
        assert (destination / path).read_bytes() == content
    body = node(
        "return require(input.module).report(input.pr, input.files);",
        {
            "module": str(destination / MODULE.relative_to(ROOT)),
            "pr": {**PR, "head": {"sha": head_sha}, "base": {"sha": base_sha}, "changed_files": 1},
            "files": [file("trusted/generated.bin")],
        },
    )
    assert "Generated files" in body
    assert "1 file · +10 / -2" in body
    assert f"Head: `{head_sha}` · Base: `{base_sha}`" in body


def test_no_core_and_zero_text_delta_do_not_imply_runtime_changes():
    docs = render([file("README.md")])
    assert "> [!NOTE]" in docs
    assert "No core library or service files changed" in docs
    assert "Review focus:" not in docs
    assert "### Changes by component" not in docs
    ui = render([file("frontend/apps/a13n-console/src/app.tsx", additions=0, deletions=0)])
    assert "No textual delta" in ui
    assert "%" not in ui
    empty = render([])
    assert "NaN" not in empty and "Infinity" not in empty
    assert "| **Total** | **0** | **+0** | **-0** |" in empty


def test_incomplete_report_scopes_percentages_and_absence_to_returned_files():
    body = render([file("README.md")], changed_files=3001)
    assert "> [!WARNING]" in body
    assert "No core library or service files in the returned files" in body
    assert "0% of returned changed lines" in body
    assert "**Returned changes:" in body
    assert "| **Total**" not in body


def test_many_components_and_hostile_names_keep_report_bounded():
    files = [file(f"packages/a13n-{'x' * 100}-{i}/src/main.py") for i in range(3000)]
    body = render(files)
    assert len(body) < 60000
    assert "component rows omitted" in body
    assert "**3000** | **+30000** | **-6000**" in body
    assert body.count("<details>") == body.count("</details>")
    hostile = render([file("packages/a13n-<script>@everyone/src/main.py")])
    assert "<script>" not in hostile and "@everyone" not in hostile
