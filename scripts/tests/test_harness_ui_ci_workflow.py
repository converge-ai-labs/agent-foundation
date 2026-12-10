from __future__ import annotations

import ast
import json
import shlex
import subprocess
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[2]
WORKFLOW = ROOT / ".github/workflows/ci-a13n-harness-ui.yml"
CONSOLE = WORKFLOW.with_name("ci-a13n-console.yml")


@pytest.mark.parametrize(
    ("component", "selected", "result"),
    [
        ("CHECKS", True, "success"),
        ("TESTS", True, "failure"),
        ("WEBUI", True, "skipped"),
        ("WEBUI", True, "failure"),
        ("WEBUI", True, "cancelled"),
        ("DISTRIBUTION", False, "skipped"),
        ("WEBUI_CHECKS", False, "skipped"),
        ("WEBUI_CHECKS", True, "skipped"),
        ("WEBUI_CHECKS", True, "failure"),
        ("TESTS", False, "success"),
    ],
)
def test_linux_gate_requires_exact_selected_results(component: str, selected: bool, result: str) -> None:
    jobs = yaml.safe_load(WORKFLOW.read_text())["jobs"]
    gate_job = jobs["linux"]
    assert "github.event_name != 'schedule'" not in gate_job["if"]
    gate = gate_job["steps"][0]
    env = {"CHANGES_RESULT": "success"}
    for name in ("CHECKS", "TESTS", "WEBUI", "WEBUI_CHECKS", "DISTRIBUTION"):
        env[f"{name}_RESULT"] = "success"
        env[f"{name}_SELECTED"] = "true"
        job = jobs[name.lower().replace("_", "-")]
        assert gate["env"][f"{name}_SELECTED"] == "${{ " + job["if"] + " }}"
        assert gate["env"][f"{name}_RESULT"] == "${{ needs." + name.lower().replace("_", "-") + ".result }}"
    env[f"{component}_RESULT"] = result
    env[f"{component}_SELECTED"] = str(selected).lower()
    completed = subprocess.run(["bash", "-e", "-c", gate["run"]], env=env, check=False)
    assert (completed.returncode == 0) == (result == ("success" if selected else "skipped"))


@pytest.mark.parametrize("result", ["failure", ""])
def test_linux_gate_rejects_failed_classification(result: str) -> None:
    gate = yaml.safe_load(WORKFLOW.read_text())["jobs"]["linux"]["steps"][0]
    assert gate["env"]["CHANGES_RESULT"] == "${{ needs.changes.result }}"
    completed = subprocess.run(["bash", "-e", "-c", gate["run"]], env={"CHANGES_RESULT": result}, check=False)
    assert completed.returncode != 0


@pytest.mark.parametrize(
    "path,expected",
    [
        ("frontend/apps/a13n-console/src/app.tsx", set()),
        ("proto/a13n-service/openapi.json", set()),
        ("frontend/apps/a13n-harness-ui/src/app.tsx", {"webui_unit", "assets"}),
        ("frontend/apps/a13n-harness-ui/src/app.test.tsx", {"webui_unit"}),
        ("frontend/apps/a13n-harness-ui/tests/setup.ts", {"webui_unit"}),
        ("frontend/packages/a13n-ui/src/components/button.tsx", {"webui_unit", "assets"}),
        ("frontend/pnpm-lock.yaml", {"webui_unit", "build_inputs"}),
        (".github/ui-test-durations.json", {"tests"}),
        ("packages/a13n-harness-ui/tests/test_cli_interactions.py", {"tests"}),
        ("packages/a13n-harness/tests/providers_environment/test_direct_local.py", set()),
        ("packages/a13n-harness/tests/conftest.py", set()),
        ("packages/a13n-harness-ui/a13n_harness_ui/cli.py", {"tests"}),
        ("packages/a13n-harness-ui/a13n_harness_ui/webui.py", {"tests", "webui_contract", "packaging"}),
        ("packages/a13n-harness-ui/a13n_harness_ui/host_git.py", {"tests", "webui_contract"}),
        ("packages/a13n-harness-ui/a13n_harness_ui/shared_drafts.py", {"tests", "webui_contract"}),
        ("packages/a13n-harness-ui/a13n_harness_ui/app.py", {"tests", "webui_contract"}),
        ("packages/a13n-harness-ui/README.md", {"packaging"}),
        ("packages/a13n-harness-ui/hatch_build.py", {"tests", "packaging"}),
        ("packages/a13n-harness/a13n_harness/types.py", {"tests"}),
        ("packages/a13n-harness/a13n_harness/toolsets/prompts/guidance/test.md", {"tests", "packaging"}),
        ("uv.lock", {"tests", "webui_contract", "packaging"}),
        ("packages/a13n-service/pyproject.toml", set()),
        ("docs/a13n-harness-ui/configuration.md", {"packaging"}),
        ("scripts/export-a13n-harness-ui-openapi.py", {"webui_contract"}),
        (
            ".github/workflows/ci-a13n-harness-ui.yml",
            {"tests", "webui_unit", "webui_contract", "build_inputs", "packaging"},
        ),
    ],
)
def test_ui_ci_selects_only_affected_inputs(path: str, expected: set[str]) -> None:
    workflow = yaml.safe_load(WORKFLOW.read_text())
    steps = {step.get("id"): step for step in workflow["jobs"]["changes"]["steps"]}
    filters = yaml.safe_load(steps["filter"]["with"]["filters"])
    changed = Path(path)
    actual = {
        name
        for name, patterns in filters.items()
        if any(isinstance(p, str) and changed.full_match(p) for p in patterns)
    }
    assets = steps["assets"]["with"]
    assert assets["predicate-quantifier"] == "every"
    for patterns in yaml.safe_load(assets["filters"]).values():
        if all(changed.full_match(p.removeprefix("!")) != p.startswith("!") for p in patterns):
            actual.add("assets")
    assert actual == expected
    for event in ("pull_request", "push"):
        assert any(changed.full_match(p) for p in workflow[True][event]["paths"]) == bool(expected)


def test_deleted_runtime_paths_rebuild_the_distribution() -> None:
    job = yaml.safe_load(WORKFLOW.read_text())["jobs"]["changes"]
    step = next(step for step in job["steps"] if step.get("id") == "filter")
    filters = yaml.safe_load(step["with"]["filters"])["packaging"]
    cli = Path("packages/a13n-harness-ui/a13n_harness_ui/cli.py")
    assert any(isinstance(rule, dict) and cli.full_match(rule["deleted"]) for rule in filters)


def test_builds_use_changed_inputs_on_prs_and_independent_main_pushes() -> None:
    workflow = yaml.safe_load(WORKFLOW.read_text())
    jobs = workflow["jobs"]
    assert workflow[True]["push"] == {"branches": ["main"], "paths": workflow[True]["pull_request"]["paths"]}
    steps = {step.get("id"): step for step in jobs["changes"]["steps"]}
    assert steps["assets"]["if"] == f"({steps['filter']['if']}) && steps.filter.outputs.webui_unit == 'true'"
    for filename in (WORKFLOW, CONSOLE, WORKFLOW.with_name("ci.yml")):
        concurrency = yaml.safe_load(filename.read_text())["concurrency"]
        assert concurrency["cancel-in-progress"] is True
        assert "github.event_name == 'push' && github.run_id" in concurrency["group"]
    outputs = jobs["changes"]["outputs"]
    assert "steps.filter.outputs.webui_unit == 'true'" in outputs["webui_contract"]
    for job, bit in (("distribution", "packaging"), ("windows-webui-build", "windows_build")):
        assert jobs[job]["if"] == f"needs.changes.outputs.{bit} == 'true'"
        reasons = {
            "github.event_name == 'schedule'",
            "github.event_name == 'workflow_dispatch'",
            "steps.assets.outputs.webui == 'true'",
            "steps.assets.outputs.shared == 'true'",
            "steps.filter.outputs.build_inputs == 'true'",
        }
        if bit == "packaging":
            reasons.add("steps.filter.outputs.packaging == 'true'")
        assert set(outputs[bit].removeprefix("${{ ").removesuffix(" }}").split(" || ")) == reasons


@pytest.mark.parametrize(
    ("selected", "result", "passes"),
    [("true", "success", True), ("true", "skipped", False), ("true", "failure", False), ("false", "skipped", True)],
)
def test_windows_gate_accounts_for_the_independent_build(selected: str, result: str, passes: bool) -> None:
    jobs = yaml.safe_load(WORKFLOW.read_text())["jobs"]
    gate = jobs["windows-result"]["steps"][0]
    assert gate["env"]["BUILD_RESULT"] == "${{ needs.windows-webui-build.result }}"
    assert gate["env"]["BUILD_SELECTED"] == "${{ needs.changes.outputs.windows_build }}"
    env = {
        "CHANGES_RESULT": "success",
        "TESTS_RESULT": "skipped",
        "TESTS_SELECTED": "false",
        "BUILD_SELECTED": selected,
        "BUILD_RESULT": result,
    }
    assert (subprocess.run(["bash", "-e", "-c", gate["run"]], env=env, check=False).returncode == 0) == passes


def test_windows_native_selection_exists_and_full_suite_is_retained() -> None:
    steps = yaml.safe_load(WORKFLOW.read_text())["jobs"]["windows"]["steps"]
    by_name = {step["name"]: step for step in steps}
    native = by_name["Test Windows native UI integration"]
    assert native["if"] == "github.event_name == 'pull_request'"
    assert "-n 4 --dist loadgroup" in native["run"]
    selections = [arg for arg in shlex.split(native["run"]) if arg.startswith("packages/")]
    assert selections
    for selection in selections:
        path, _, node = selection.partition("::")
        source = ROOT / path
        assert source.is_file(), selection
        if node:
            node = node.partition("[")[0]
            names = {
                item.name
                for item in ast.parse(source.read_text()).body
                if isinstance(item, (ast.FunctionDef, ast.AsyncFunctionDef))
            }
            assert node in names, selection
    assert "packages/a13n-harness-ui/tests/test_entrypoint.py" in selections
    assert "packages/a13n-harness-ui/tests/test_thread_files.py" in selections
    assert "packages/a13n-harness-ui/tests/test_host_files.py" in selections
    assert "packages/a13n-harness-ui/tests/test_host_git.py" in selections
    assert "packages/a13n-harness-ui/tests/test_configuration_mutation.py" in selections
    assert (
        "packages/a13n-harness-ui/tests/test_acp_execution.py::test_acp_host_inputs_and_inbox_links[files]"
        in selections
    )
    assert (
        "packages/a13n-harness-ui/tests/test_chat_titles.py::test_async_first_title_and_explicit_regeneration"
        in selections
    )
    assert (
        "packages/a13n-harness-ui/tests/test_chat_titles.py::test_chat_title_instructions_yaml_serialization"
        in selections
    )
    full = by_name["Test full UI suite on Windows"]
    assert full["if"] == "github.event_name == 'schedule' || github.event_name == 'workflow_dispatch'"
    assert shlex.split(full["run"])[-1] == "packages/a13n-harness-ui/tests"
    assert "Test native command lifecycle" not in by_name


def test_python_checks_run_beside_the_test_shards_and_remain_required() -> None:
    jobs = yaml.safe_load(WORKFLOW.read_text())["jobs"]
    checks = jobs["checks"]
    assert checks["needs"] == jobs["tests"]["needs"] == "changes"
    assert checks["if"] == jobs["tests"]["if"]
    assert "checks" in jobs["linux"]["needs"]
    steps = {step["name"]: step for step in checks["steps"]}
    assert "if" not in steps["Type-check UI"]
    drift = steps["Verify OpenAPI for Python-only changes"]
    assert drift["if"] == "needs.changes.outputs.webui_contract != 'true'"
    assert "scripts/export-a13n-harness-ui-openapi.py" in drift["run"]
    assert "diff -u frontend/apps/a13n-harness-ui/src/openapi.json" in drift["run"]
    assert "Test native command lifecycle" not in steps


def test_linux_python_matrix_runs_every_duration_balanced_shard() -> None:
    jobs = yaml.safe_load(WORKFLOW.read_text())["jobs"]
    tests = jobs["tests"]
    strategy = tests["strategy"]
    shards = strategy["matrix"]["shard"]
    assert len(shards) > 1
    assert shards == list(range(1, len(shards) + 1))
    assert "tests" in jobs["linux"]["needs"]
    assert strategy["fail-fast"] is False
    test = next(step for step in tests["steps"] if step["name"] == "Test UI")
    assert f"--shard ${{{{ matrix.shard }}}} {len(shards)} --durations .github/ui-test-durations.json" in test["run"]
    assert test["run"].endswith("packages/a13n-harness-ui/tests")


def test_webui_matrix_requires_all_unit_shards_and_the_protocol_project() -> None:
    jobs = yaml.safe_load(WORKFLOW.read_text())["jobs"]
    webui = jobs["webui"]
    assert "webui" in jobs["linux"]["needs"]
    assert webui["needs"] == jobs["distribution"]["needs"] == "changes"
    assert webui["if"] == "needs.changes.outputs.webui_contract == 'true'"
    matrix = webui["strategy"]["matrix"]["include"]
    assert "needs.changes.outputs.webui_unit == 'true'" in matrix
    full, protocol = [json.loads(part) for part in matrix.split("'") if part.startswith("[")]
    assert protocol == [{"project": "protocol"}]
    assert full == [{"project": "unit", "shard": shard} for shard in ("1/3", "2/3", "3/3")] + protocol
    steps = {step["name"]: step for step in webui["steps"]}
    for name in (
        "Set up Python",
        "Set up uv",
        "Synchronize UI test environment",
        "Prepare bundled configuration Skill",
    ):
        assert steps[name]["if"] == "matrix.project == 'protocol'"
    assert "--project=${{ matrix.project }}" in steps["Test WebUI"]["run"]
    assert "matrix.shard && format('--shard={0}', matrix.shard)" in steps["Test WebUI"]["run"]
    assert "strategy.job-index" in steps["Retain WebUI test reports"]["with"]["name"]


@pytest.mark.parametrize(
    "path,selected",
    [
        ("frontend/apps/a13n-console/src/app.tsx", True),
        ("frontend/packages/a13n-ui/src/button.tsx", True),
        ("frontend/pnpm-lock.yaml", True),
        ("proto/a13n-service/openapi.json", True),
        ("frontend/apps/a13n-harness-ui/src/app.tsx", False),
        ("packages/a13n-harness/a13n_harness/types.py", False),
    ],
)
def test_console_ci_inputs(path: str, selected: bool) -> None:
    triggers = yaml.safe_load(CONSOLE.read_text())[True]
    for event in ("pull_request", "push"):
        assert any(Path(path).full_match(p) for p in triggers[event]["paths"]) == selected


def test_frontend_matrix_shards_console_and_tests_shared_packages_once() -> None:
    jobs = yaml.safe_load(CONSOLE.read_text())["jobs"]
    frontend = jobs["frontend"]
    gate = jobs["console"]
    assert gate["needs"] == "frontend" and "always()" in gate["if"]
    assert gate["steps"][0]["env"]["RESULT"] == "${{ needs.frontend.result }}"
    assert gate["steps"][0]["run"] == 'test "$RESULT" = success'
    assert frontend["strategy"]["fail-fast"] is False
    assert frontend["strategy"]["matrix"]["include"] == [
        {"phase": "checks"},
        {"phase": "tests", "shard": "1/3"},
        {"phase": "tests", "shard": "2/3"},
        {"phase": "tests", "shard": "3/3"},
    ]
    steps = {step["name"]: step for step in frontend["steps"]}
    for name in ("Check frontend workspace", "Build frontend workspace"):
        assert steps[name]["if"] == "matrix.phase == 'checks'"
    shared = steps["Test shared frontend"]
    assert shared["if"] == "matrix.phase == 'tests' && matrix.shard == '3/3'"
    assert [part for part in shlex.split(shared["run"]) if part.startswith("!")] == [
        "!a13n-console",
        "!a13n-harness-ui-webui",
        "!a13n-docs",
        "!a13n-site",
    ]
    assert "-r run test" in shared["run"]
    console = steps["Test Console"]
    assert console["if"] == "matrix.phase == 'tests'"
    assert "--filter a13n-console run test --shard=${{ matrix.shard }}" in console["run"]
    reports = steps["Retain frontend test reports"]
    assert reports["if"] == "always() && matrix.phase == 'tests'"
    assert "strategy.job-index" in reports["with"]["name"]


def test_frontend_and_webui_checks_run_independently_and_check_disjoint_formatting_inputs() -> None:
    jobs = yaml.safe_load(WORKFLOW.read_text())["jobs"]
    console = yaml.safe_load(CONSOLE.read_text())["jobs"]["frontend"]
    frontend = next(step for step in console["steps"] if step["name"] == "Check frontend workspace")
    webui_job, distribution = jobs["webui-checks"], jobs["distribution"]
    assert webui_job["needs"] == distribution["needs"] == "changes"
    assert webui_job["if"] == "needs.changes.outputs.webui_contract == 'true'"
    assert {"webui-checks", "distribution"} <= set(jobs["linux"]["needs"])
    assert all(step["name"] != "Check WebUI" for step in distribution["steps"])
    webui = next(step for step in webui_job["steps"] if step["name"] == "Check WebUI")
    assert "--filter a13n-harness-ui-webui run check" in webui["run"]
    setup = {
        step.get("uses", "").split("@", 1)[0]: step for step in webui_job["steps"][: webui_job["steps"].index(webui)]
    }
    assert setup["actions/setup-python"]["with"]["python-version"] == "3.13"
    assert "astral-sh/setup-uv" in setup
    scripts = json.loads((ROOT / "frontend/apps/a13n-harness-ui/package.json").read_text())["scripts"]
    assert scripts["check"] == "pnpm run typecheck && pnpm run generate:check"
    assert scripts["typecheck"] == "tsc --noEmit"

    def formatting_inputs(step: dict) -> list[str]:
        commands = [shlex.split(line) for line in step["run"].splitlines()]
        prefix = ["pnpm", "--dir", "frontend", "exec", "prettier", "--check"]
        (command,) = [command for command in commands if command[: len(prefix)] == prefix]
        return command[len(prefix) :]

    assert set(formatting_inputs(frontend)) == {
        "package.json",
        "pnpm-workspace.yaml",
        "tsconfig.base.json",
        "apps/a13n-console",
        "packages",
        "apps/a13n-docs",
        "apps/a13n-site",
    }
    assert formatting_inputs(webui) == ["apps/a13n-harness-ui"]
