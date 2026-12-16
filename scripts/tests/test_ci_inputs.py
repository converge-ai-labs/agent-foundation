from __future__ import annotations

import functools
import json
import os
import shlex
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path, PurePosixPath

import pytest
import yaml

ROOT = Path(__file__).parents[2]
WORKFLOWS = ROOT / ".github/workflows"


@pytest.fixture(scope="module", autouse=True)
def _failure_report_process(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory):
    """Start the nested pytest failure-report subprocess immediately so it overlaps with earlier tests."""
    module_path = Path(__file__).resolve()
    needed = any(
        isinstance(item, pytest.Function)
        and Path(item.path).resolve() == module_path
        and item.originalname == "test_failure_report_contains_fixture_phase_and_captured_output"
        for item in request.session.items
    )
    if not needed:
        yield None
        return
    work = tmp_path_factory.mktemp("ci-failure-report")
    source = work / "test_failure.py"
    source.write_text(
        "import pytest\n"
        "@pytest.fixture\n"
        "def resource():\n"
        "    print('setup witness')\n"
        "    yield\n"
        "    print('teardown witness')\n"
        "    raise RuntimeError('cleanup failure')\n"
        "def test_failure(resource):\n"
        "    print('call witness')\n"
        "    assert False, 'primary failure'\n"
    )
    report = work / "failure.xml"
    env = {**os.environ, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1", "PYTEST_ADDOPTS": ""}
    process = subprocess.Popen(
        [sys.executable, "-m", "pytest", "-c", str(ROOT / "pyproject.toml"), str(source), f"--junitxml={report}"],
        cwd=work,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        yield process, report
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)


@functools.cache
def _cached_yaml_load(text: str):
    return yaml.safe_load(text)


@pytest.mark.parametrize(
    "path,selected",
    [
        ("packages/a13n-envd-client/a13n_envd_client/requester.py", {"client", "protocol"}),
        ("packages/a13n-envd-client/a13n_envd_client/file_transfer.py", {"client", "protocol"}),
        ("packages/a13n-envd-client/tests/eip/test_device_sessions.py", {"client", "protocol"}),
        ("packages/a13n-harness/a13n_harness/providers/environment/remote_envd/attachment.py", {"protocol"}),
        ("packages/a13n-harness/tests/providers_environment/test_remote_envd_e2e.py", {"protocol"}),
        ("examples/environment-provider/tests/test_stdio.py", {"protocol"}),
        ("crates/a13n-envd/src/transfer.rs", {"daemon", "protocol", "size"}),
        ("crates/a13n-envd/Cargo.toml", {"daemon", "protocol", "size"}),
        ("crates/a13n-envd/build.rs", {"daemon", "protocol", "size"}),
        ("crates/a13n-envd/build_support/mod.rs", {"daemon", "protocol", "size"}),
        ("crates/a13n-envd/protocol/eip/v1/descriptor.pb", {"daemon", "protocol", "size"}),
        ("crates/a13n-envd/protocol/eip/v1/testdata/schema.golden.json", {"daemon", "protocol", "size"}),
        ("crates/a13n-envd/tests/monitoring_linux.py", {"daemon", "protocol"}),
        ("crates/a13n-envd/README.md", {"daemon"}),
        ("crates/a13n-envd/LICENSE", {"daemon"}),
        ("crates/a13n-envd/macos/EnvdApp.swift", {"daemon"}),
        ("scripts/envd_size.py", {"size"}),
        ("deploy/docker/images/sandbox/Dockerfile", set()),
        ("pyproject.toml", {"client", "daemon", "protocol"}),
        ("uv.lock", {"client", "daemon", "protocol"}),
        ("Makefile", {"client", "daemon", "protocol"}),
        ("conftest.py", {"client", "daemon", "protocol"}),
        ("scripts/tests/test_envd_ci_workflow.py", set()),
        ("docs/a13n-service/index.md", set()),
    ],
)
def test_envd_runtime_inputs_select_native_protocol(path: str, selected: set[str]) -> None:
    workflow = _cached_yaml_load((WORKFLOWS / "ci-a13n-envd.yml").read_text())
    classifier = next(step for step in workflow["jobs"]["changes"]["steps"] if step.get("id") == "filter")
    filters = _cached_yaml_load(classifier["with"]["filters"])
    assert {
        name for name, patterns in filters.items() if any(Path(path).full_match(pattern) for pattern in patterns)
    } == selected
    for event in ("pull_request", "push"):
        assert any(Path(path).full_match(pattern) for pattern in workflow[True][event]["paths"]) == bool(selected)


@pytest.mark.parametrize(
    "path,selected",
    [
        ("packages/a13n-envd-client/a13n_envd_client/requester.py", True),
        ("packages/a13n-logging/a13n_logging/__init__.py", True),
        ("packages/a13n-envd-client/pyproject.toml", True),
        ("packages/a13n-logging/pyproject.toml", True),
        ("packages/a13n-harness/tests/test_environment_core.py", True),
        ("conftest.py", True),
        ("packages/a13n-logging/tests/test_logging.py", False),
        ("docs/index.mdx", False),
    ],
)
def test_harness_selects_direct_dependency_inputs(path: str, selected: bool) -> None:
    workflow = _cached_yaml_load((WORKFLOWS / "ci-a13n-harness.yml").read_text())
    for event in ("pull_request", "push"):
        assert any(Path(path).full_match(pattern) for pattern in workflow[True][event]["paths"]) == selected


@pytest.mark.parametrize(
    "workflow_name,dependencies",
    [
        ("ci-a13n-service.yml", ("a13n-harness", "a13n-envd-client", "a13n-stream-protocol")),
        ("ci-examples.yml", ("a13n-harness",)),
        ("ci-a13n-stream-protocol.yml", ("a13n-harness", "a13n-envd-client", "a13n-logging")),
        (
            "ci-a13n-harness-ui.yml",
            ("a13n-harness", "a13n-envd-client", "a13n-stream-protocol", "a13n-logging"),
        ),
        (
            "ci-a13n-service-e2e.yml",
            ("a13n-service", "a13n-harness", "a13n-envd-client", "a13n-stream-protocol", "a13n-logging"),
        ),
    ],
)
def test_consumers_retain_runtime_and_build_inputs_without_repeating_dependency_tests(
    workflow_name: str, dependencies: tuple[str, ...]
) -> None:
    workflow = _cached_yaml_load((WORKFLOWS / workflow_name).read_text())
    for package in dependencies:
        for relative, selected in (
            (f"{package.replace('-', '_')}/nested/module.py", True),
            (f"{package.replace('-', '_')}/resources/schema.json", True),
            ("pyproject.toml", True),
            ("hatch_build.py", True),
            ("conftest.py", True),
            ("README.md", False),
            ("LICENSE", False),
            ("tests/test_unit.py", False),
            ("tests/conftest.py", False),
            ("tests/fixtures/input.json", False),
        ):
            path = Path("packages") / package / relative
            for event in ("pull_request", "push"):
                if "paths" in workflow[True][event]:
                    assert any(path.full_match(pattern) for pattern in workflow[True][event]["paths"]) == selected
            if workflow_name in {"ci-a13n-service.yml", "ci-a13n-harness-ui.yml"}:
                classifier = next(step for step in workflow["jobs"]["changes"]["steps"] if step.get("id") == "filter")
                filters = _cached_yaml_load(classifier["with"]["filters"])
                assert (
                    any(
                        path.full_match(pattern)
                        for patterns in filters.values()
                        for pattern in patterns
                        if isinstance(pattern, str)
                    )
                    == selected
                )
    for event in ("pull_request", "push"):
        if "paths" not in workflow[True][event]:
            continue
        for path in ("pyproject.toml", "uv.lock"):
            assert any(Path(path).full_match(pattern) for pattern in workflow[True][event]["paths"])
        if workflow_name != "ci-examples.yml":
            path = "conftest.py"
            assert any(Path(path).full_match(pattern) for pattern in workflow[True][event]["paths"])


@pytest.mark.parametrize(
    "workflow_name",
    [
        "ci-a13n-console.yml",
        "ci-a13n-envd.yml",
        "ci-a13n-harness.yml",
        "ci-a13n-harness-ui.yml",
        "ci-a13n-service.yml",
        "ci-a13n-service-e2e.yml",
        "ci-a13n-stream-protocol.yml",
        "ci-containers.yml",
        "ci-examples.yml",
    ],
)
def test_routing_tests_do_not_select_product_ci_but_workflow_edits_do(workflow_name: str) -> None:
    workflow = _cached_yaml_load((WORKFLOWS / workflow_name).read_text())
    selections = [
        workflow[True][event]["paths"]
        for event in ("pull_request", "push")
        if event in workflow[True] and "paths" in workflow[True][event]
    ]
    for job in workflow["jobs"].values():
        for step in job.get("steps", []):
            if step.get("uses", "").startswith("dorny/paths-filter@") and step.get("id") not in {
                "frontend-image",
                "assets",
            }:
                selections.extend(
                    [pattern for pattern in rules if isinstance(pattern, str)]
                    for rules in _cached_yaml_load(step["with"]["filters"]).values()
                )
    for patterns in selections:
        for test in (
            "test_ci_inputs.py",
            "test_envd_ci_workflow.py",
            "test_harness_ui_ci_workflow.py",
            "test_image_workflows.py",
            "test_browser_image_workflows.py",
        ):
            assert not any(Path(f"scripts/tests/{test}").full_match(pattern) for pattern in patterns)
        assert any(Path(f".github/workflows/{workflow_name}").full_match(pattern) for pattern in patterns)


def test_tooling_suites_keep_one_ci_owner_and_release_manifest_inputs() -> None:
    owners = {
        "test_ci_inputs.py": "ci.yml",
        "test_envd_ci_workflow.py": "ci.yml",
        "test_image_workflows.py": "ci.yml",
        "test_browser_image_workflows.py": "ci.yml",
        "test_harness_ui_ci_workflow.py": "ci.yml",
        "test_prepare_release_version.py": "ci-automation.yml",
    }
    for test, owner in owners.items():
        executions = []
        for name in ("ci.yml", "ci-automation.yml", "ci-a13n-harness-ui.yml"):
            workflow = _cached_yaml_load((WORKFLOWS / name).read_text())
            for job in workflow["jobs"].values():
                for step in job["steps"]:
                    if f"scripts/tests/{test}" in step.get("run", "").split():
                        executions.append(name)
        assert executions == [owner]
    automation = _cached_yaml_load((WORKFLOWS / "ci-automation.yml").read_text())
    for event in ("pull_request", "push"):
        for path in (
            *ROOT.glob("packages/*/pyproject.toml"),
            ROOT / "pyproject.toml",
            ROOT / "release-dependencies.toml",
            ROOT / "uv.lock",
            ROOT / "Cargo.toml",
            ROOT / "Cargo.lock",
            ROOT / "crates/a13n-envd/Cargo.toml",
            ROOT / "scripts/tests/test_prepare_release_version.py",
            ROOT / "examples/agent-app/pyproject.toml",
            ROOT / "examples/plugins/pyproject.toml",
        ):
            assert any(path.relative_to(ROOT).full_match(pattern) for pattern in automation[True][event]["paths"])
    for workflow_name in (
        "ci-a13n-console.yml",
        "ci-a13n-envd.yml",
        "ci-a13n-harness.yml",
        "ci-a13n-harness-ui.yml",
        "ci-a13n-service.yml",
        "ci-a13n-service-e2e.yml",
        "ci-a13n-stream-protocol.yml",
        "ci-containers.yml",
        "ci-examples.yml",
        "images.yml",
    ):
        workflow = _cached_yaml_load((WORKFLOWS / workflow_name).read_text())
        for event in ("pull_request", "push"):
            if event in workflow[True] and "paths" in workflow[True][event]:
                assert not any(
                    Path("release-dependencies.toml").full_match(pattern) for pattern in workflow[True][event]["paths"]
                ), (workflow_name, event)


@pytest.mark.parametrize(
    "path,selected",
    [
        ("Makefile", True),
        ("packages/a13n-service/a13n_service/app.py", True),
        ("packages/a13n-stream-protocol/a13n_stream_protocol/frames.py", True),
        ("packages/a13n-logging/a13n_logging/__init__.py", True),
        ("packages/a13n-envd-client/a13n_envd_client/requester.py", True),
        ("examples/mcp-apps/package-lock.json", True),
        ("examples/mcp-apps/app.js", True),
    ],
)
def test_examples_ci_selects_build_inputs_and_prepares_node(path: str, selected: bool) -> None:
    workflow = _cached_yaml_load((WORKFLOWS / "ci-examples.yml").read_text())
    for event in ("pull_request", "push"):
        assert any(Path(path).full_match(pattern) for pattern in workflow[True][event]["paths"]) == selected
    steps = workflow["jobs"]["examples"]["steps"]
    node = next(step for step in steps if step.get("uses", "").startswith("actions/setup-node@"))
    gate = next(step for step in steps if step.get("run") == "make -j4 --output-sync=target examples-check-all")
    assert node["with"]["node-version"] == "24"
    assert node["with"]["cache-dependency-path"] == "examples/mcp-apps/package-lock.json"
    assert steps.index(node) < steps.index(gate)


def test_automation_selects_its_test_inputs() -> None:
    workflow = _cached_yaml_load((WORKFLOWS / "ci-automation.yml").read_text())
    for event in ("pull_request", "push"):
        patterns = workflow[True][event]["paths"]
        for path in (
            "deploy/docker/images/sandbox/entrypoint.sh",
            "deploy/docker/images/sandbox/init-skills.sh",
            "scripts/sandbox_smoke.py",
            "scripts/tests/test_sandbox_init.py",
            "e2e/service/deployed_kubernetes.py",
        ):
            assert any(Path(path).full_match(pattern) for pattern in patterns), path
        for path in (
            "scripts/tests/test_ci_inputs.py",
            "scripts/tests/test_envd_ci_workflow.py",
            "scripts/tests/test_install_envd.py",
            "scripts/tests/test_image_workflows.py",
            "scripts/tests/test_browser_image_workflows.py",
        ):
            assert not any(Path(path).full_match(pattern) for pattern in patterns), path
    steps = workflow["jobs"]["release-tooling"]["steps"]
    tests = next(step for step in steps if step.get("name") == "Test release tooling")
    assert "scripts.run_python_tests --workers 3" in tests["run"]
    assert "--junitxml=test-results/automation.xml --durations=20" == tests["env"]["PYTEST_ADDOPTS"]
    upload = next(step for step in steps if step.get("name") == "Retain automation test reports")
    assert upload["if"] == "always()"
    assert upload["with"]["path"] == "test-results/"
    smoke = next(step for step in steps if step.get("name") == "Smoke-test consumers with the published Harness pins")
    assert "uv venv --python 3.13" in smoke["run"]
    assert "uv pip install --no-sources" in smoke["run"]
    assert '"$env_path/bin/$component" --help' in smoke["run"]
    assert "import a13n_harness_ui.webui" in smoke["run"]


_HYGIENE_CASES = [
    ("pull_request", "docs/something.md", "complete", False, False),
    ("pull_request", ".github/workflows/ci.yml", "complete", True, True),
    ("pull_request", ".github/scripts/pr-change-rules.cjs", "complete", True, True),
    ("pull_request", "uv.lock", "complete", True, True),
    ("pull_request", "uv.lock", "renamed-lock", True, True),
    ("pull_request", "examples/plugins/pyproject.toml", "complete", True, True),
    ("pull_request", "packages/a13n-harness/a13n_harness/tools/new.py", "complete", True, False),
    ("pull_request", "packages/a13n-service/tests/test_new.py", "complete", False, False),
    ("pull_request", "docs/something.md", "head-only", True, True),
    ("pull_request", "docs/something.md", "shallow", True, True),
    ("pull_request", "docs/something.md", "wrong-parent", True, True),
    ("pull_request", "docs/something.md", "missing-base", True, True),
    ("push", "docs/something.md", "complete", True, True),
    ("schedule", "docs/something.md", "complete", True, True),
    ("workflow_dispatch", "docs/something.md", "complete", True, True),
]


@pytest.fixture(scope="module")
def hygiene_repos(tmp_path_factory: pytest.TempPathFactory) -> dict[tuple[str, str], tuple[Path, str, str]]:
    """Build every distinct (path, history) commit topology in one git fast-import, then materialize lightweight checkouts."""
    root = tmp_path_factory.mktemp("hygiene-repos")
    bare = root / "all.git"
    subprocess.run(["git", "init", "--quiet", "--bare", str(bare)], check=True)

    distinct_keys: list[tuple[str, str]] = []
    for _event, path, history, _full, _routing in _HYGIENE_CASES:
        key = (path, "complete" if history in {"wrong-parent", "missing-base"} else history)
        if key not in distinct_keys:
            distinct_keys.append(key)

    def _data(text: str) -> str:
        raw = text.encode("utf-8")
        return f"data {len(raw)}\n{text}\n"

    stream: list[str] = [
        "commit refs/heads/base\n",
        "mark :1\n",
        "committer Tests <tests@example.com> 1700000000 +0000\n",
        _data("base"),
        "M 100644 inline uv.lock\n",
        _data("base lock\n"),
    ]
    mark = 2
    branch_marks: dict[tuple[str, str], tuple[str, str]] = {}
    for idx, (path, history) in enumerate(distinct_keys):
        pr_ref = f"refs/heads/pr-{idx}"
        pr_mark = mark
        mark += 1
        stream.extend(
            [
                f"commit {pr_ref}\n",
                f"mark :{pr_mark}\n",
                f"committer Tests <tests@example.com> {1700000000 + pr_mark} +0000\n",
                _data("pr"),
                "from :1\n",
            ]
        )
        if history == "renamed-lock":
            stream.extend(["D uv.lock\n", "M 100644 inline unrelated.txt\n", _data("base lock\n")])
        else:
            stream.extend([f"M 100644 inline {path}\n", _data("PR content\n")])

        if history == "head-only":
            branch_marks[(path, history)] = (pr_ref, pr_ref)
        else:
            merge_ref = f"refs/heads/merge-{idx}"
            merge_mark = mark
            mark += 1
            stream.extend(
                [
                    f"commit {merge_ref}\n",
                    f"mark :{merge_mark}\n",
                    f"committer Tests <tests@example.com> {1700000000 + merge_mark} +0000\n",
                    _data("PR merge"),
                    "from :1\n",
                    f"merge :{pr_mark}\n",
                ]
            )
            if history == "renamed-lock":
                stream.extend(["D uv.lock\n", "M 100644 inline unrelated.txt\n", _data("base lock\n")])
            else:
                stream.extend([f"M 100644 inline {path}\n", _data("PR content\n")])
            branch_marks[(path, history)] = (pr_ref, merge_ref)

    subprocess.run(["git", "fast-import", "--quiet"], cwd=bare, input="".join(stream), text=True, check=True)
    refs_to_resolve = ["refs/heads/base"]
    for key in distinct_keys:
        pr_ref, head_ref = branch_marks[key]
        refs_to_resolve.extend([pr_ref, head_ref])
    shas = subprocess.check_output(["git", "rev-parse", *refs_to_resolve], cwd=bare, text=True).splitlines()
    base_sha = shas[0]

    result: dict[tuple[str, str], tuple[Path, str, str]] = {}
    for idx, key in enumerate(distinct_keys):
        pr_sha = shas[1 + 2 * idx]
        _head_sha = shas[2 + 2 * idx]
        _pr_ref, head_ref = branch_marks[key]
        repo_dir = root / f"case-{idx}"
        if key[1] == "shallow":
            subprocess.run(
                [
                    "git",
                    "clone",
                    "-q",
                    "--depth=1",
                    "--branch",
                    head_ref.removeprefix("refs/heads/"),
                    bare.as_uri(),
                    str(repo_dir),
                ],
                check=True,
            )
        else:
            git_dir = repo_dir / ".git"
            shutil.copytree(bare, git_dir)
            config_path = git_dir / "config"
            config_path.write_text(config_path.read_text().replace("bare = true", "bare = false"))
            (git_dir / "HEAD").write_text(f"ref: {head_ref}\n")
        result[key] = (repo_dir, base_sha, pr_sha)
    return result


_PARALLEL_CI_SHELL_TESTS = frozenset(
    {
        "test_repository_hygiene_full_gate_selection",
        "test_service_selection_rejects_empty_shards",
        "test_service_tests_reject_empty_or_skipped_execution",
        "test_service_gate_requires_detection_and_every_matrix_member",
        "test_service_e2e_gate_requires_support_and_scenarios",
        "test_service_e2e_report_requires_success",
        "test_harness_gate_requires_every_matrix_member",
        "test_deployment_gate_requires_chart_helm_and_every_journey_shard",
        "test_windows_ui_gate_requires_all_full_suite_shards",
    }
)


@pytest.fixture(scope="module")
def _ci_shell_results(
    request: pytest.FixtureRequest,
    tmp_path_factory: pytest.TempPathFactory,
    hygiene_repos: dict[tuple[str, str], tuple[Path, str, str]],
) -> dict[str, object]:
    """Run all selected independent bash-step workflow checks concurrently."""
    module_path = Path(__file__).resolve()
    base_dir = tmp_path_factory.mktemp("ci-inputs-shell-runs")

    ci_wf = _cached_yaml_load((WORKFLOWS / "ci.yml").read_text())
    hygiene_select_run = next(
        step["run"] for step in ci_wf["jobs"]["hygiene"]["steps"] if step.get("id") == "validation"
    )
    service_wf = _cached_yaml_load((WORKFLOWS / "ci-a13n-service.yml").read_text())
    service_skip_run = next(
        step["run"]
        for step in service_wf["jobs"]["validation"]["steps"]
        if step["name"] == "Require Service execution without skips"
    )
    service_gate_run = service_wf["jobs"]["python"]["steps"][0]["run"]
    e2e_wf = _cached_yaml_load((WORKFLOWS / "ci-a13n-service-e2e.yml").read_text())
    e2e_gate_run = e2e_wf["jobs"]["e2e"]["steps"][0]["run"]
    e2e_report_run = next(
        step["run"]
        for step in e2e_wf["jobs"]["scenarios"]["steps"]
        if step.get("name") == "Report collected, executed and skipped journeys"
    )
    harness_gate_run = _cached_yaml_load((WORKFLOWS / "ci-a13n-harness.yml").read_text())["jobs"]["linux"]["steps"][0][
        "run"
    ]
    deploy_gate_run = e2e_wf["jobs"]["deployment"]["steps"][0]["run"]
    windows_gate_run = _cached_yaml_load((WORKFLOWS / "ci-a13n-harness-ui.yml").read_text())["jobs"]["windows-result"][
        "steps"
    ][0]["run"]

    def _run_case(name: str, params: dict, work: Path) -> object:
        if name == "test_repository_hygiene_full_gate_selection":
            event, path, history = params["event"], params["path"], params["history"]
            key = (path, "complete" if history in {"wrong-parent", "missing-base"} else history)
            repo, base, head = hygiene_repos[key]
            if history == "wrong-parent":
                head = base
            if history == "missing-base":
                base = ""
            output = work / "output"
            subprocess.run(
                ["bash", "-e", "-c", hygiene_select_run],
                cwd=repo,
                env={
                    **os.environ,
                    "EVENT_NAME": event,
                    "BASE_SHA": base,
                    "HEAD_SHA": head,
                    "GITHUB_OUTPUT": str(output),
                },
                check=True,
            )
            return output.read_text()

        if name == "test_service_selection_rejects_empty_shards":
            count = params["count"]
            root = work / "packages/a13n-service/tests"
            root.mkdir(parents=True)
            for index in range(count):
                (root / f"test_{index}.py").touch()
            timings = work / ".github/service-test-durations.json"
            timings.parent.mkdir()
            timings.write_text("{}")
            try:
                _service_matrix(service_wf, "true", work, root=work)
            except subprocess.CalledProcessError as exc:
                return exc
            return None

        if name == "test_service_tests_reject_empty_or_skipped_execution":
            reports = work / "test-results"
            reports.mkdir()
            (reports / "service.xml").write_text(f"<testsuites><testsuite>{params['cases']}</testsuite></testsuites>")
            return subprocess.run(["bash", "-e", "-c", service_skip_run], cwd=work, capture_output=True, check=False)

        if name == "test_service_gate_requires_detection_and_every_matrix_member":
            return subprocess.run(
                ["bash", "-e", "-c", service_gate_run],
                env={"CHANGES_RESULT": params["changes"], "VALIDATION_RESULT": params["result"]},
                check=False,
            )

        if name == "test_service_e2e_gate_requires_support_and_scenarios":
            return subprocess.run(
                ["bash", "-e", "-c", e2e_gate_run],
                env={
                    "SUPPORT_RESULT": params["support"],
                    "SCENARIOS_RESULT": params["scenarios"],
                    "DOCKER_RESULT": params["docker"],
                },
                check=False,
            )

        if name == "test_service_e2e_report_requires_success":
            reports = work / "test-results"
            reports.mkdir()
            (reports / "service-e2e.xml").write_text(
                f"<testsuites><testsuite>{params['cases']}</testsuite></testsuites>"
            )
            return subprocess.run(
                ["bash", "-eo", "pipefail", "-c", e2e_report_run],
                cwd=work,
                env={**os.environ, "EXPECTED": "1", "GITHUB_STEP_SUMMARY": str(work / "summary.md")},
                capture_output=True,
                check=False,
            )

        if name == "test_harness_gate_requires_every_matrix_member":
            return subprocess.run(
                ["bash", "-e", "-c", harness_gate_run],
                env={
                    "CHANGES_RESULT": params["changes"],
                    "HARNESS_RESULT": params["harness"],
                    "BROWSER_SELECTED": params["selected"],
                    "BROWSER_RESULT": params["browser"],
                },
                check=False,
            )

        if name == "test_deployment_gate_requires_chart_helm_and_every_journey_shard":
            return subprocess.run(
                ["bash", "-e", "-c", deploy_gate_run],
                env={
                    "CHANGES_RESULT": params["changes"],
                    "HELM_RESULT": params["helm"],
                    "CHECKS_RESULT": params["checks"],
                },
                check=False,
            )

        if name == "test_windows_ui_gate_requires_all_full_suite_shards":
            return subprocess.run(
                ["bash", "-e", "-c", windows_gate_run],
                env={
                    "CHANGES_RESULT": "success",
                    "TESTS_SELECTED": "true",
                    "TESTS_RESULT": params["result"],
                    "BUILD_SELECTED": "false",
                    "BUILD_RESULT": "skipped",
                },
                check=False,
            )

        raise AssertionError(f"Unexpected task: {name}")

    tasks: list[tuple[str, str, dict, Path]] = []
    for idx, item in enumerate(request.session.items):
        if (
            not isinstance(item, pytest.Function)
            or Path(item.path).resolve() != module_path
            or item.originalname not in _PARALLEL_CI_SHELL_TESTS
        ):
            continue
        callspec = getattr(item, "callspec", None)
        params = dict(callspec.params) if callspec is not None else {}
        work = base_dir / f"case-{idx}"
        work.mkdir()
        tasks.append((item.nodeid, item.originalname, params, work))

    if not tasks:
        return {}
    with ThreadPoolExecutor(max_workers=min(12, len(tasks))) as pool:
        futures = {nodeid: pool.submit(_run_case, name, params, work) for nodeid, name, params, work in tasks}
        return {nodeid: future.result() for nodeid, future in futures.items()}


@pytest.mark.parametrize(("event", "path", "history", "full", "routing"), _HYGIENE_CASES)
def test_repository_hygiene_full_gate_selection(
    request: pytest.FixtureRequest,
    _ci_shell_results: dict[str, object],
    event: str,
    path: str,
    history: str,
    full: bool,
    routing: bool,
) -> None:
    workflow = _cached_yaml_load((WORKFLOWS / "ci.yml").read_text())
    assert workflow[True]["schedule"]
    assert _ci_shell_results[request.node.nodeid] == f"routing={str(routing).lower()}\nfull={str(full).lower()}\n"


def test_repository_hygiene_keeps_failure_reports_in_both_tiers() -> None:
    workflow = _cached_yaml_load((WORKFLOWS / "ci.yml").read_text())
    steps = {step["name"]: step for step in workflow["jobs"]["hygiene"]["steps"]}
    for lint, test, gate in (
        ("make lint", "Test CI routing and failure propagation", "steps.validation.outputs.full != 'false'"),
        ("make lint-hygiene", "Test failure propagation", "steps.validation.outputs.full == 'false'"),
    ):
        assert next(step for step in steps.values() if step.get("run") == lint)["if"] == gate
        assert steps[test]["if"] == gate.replace(".full", ".routing")
        assert "--junitxml=test-results/workflows.xml" in steps[test]["run"]
    assert steps["Run repository hygiene checks"]["env"]["LINT_BASE"] == "${{ github.event.pull_request.base.sha }}"
    assert "test_failure_report_contains_fixture_phase_and_captured_output" in steps["Test failure propagation"]["run"]
    assert steps["Retain workflow test reports"]["if"] == "always()"


def test_sandbox_dockerfile_keeps_container_ci_ownership() -> None:
    workflow = _cached_yaml_load((WORKFLOWS / "ci-containers.yml").read_text())
    path = Path("deploy/docker/images/sandbox/Dockerfile")
    assert any(path.full_match(pattern) for pattern in workflow[True]["pull_request"]["paths"])
    classifier = next(step for step in workflow["jobs"]["changes"]["steps"] if step.get("id") == "filter")
    filters = _cached_yaml_load(classifier["with"]["filters"])
    assert {name for name, patterns in filters.items() if any(path.full_match(p) for p in patterns)} == {"sandbox"}


def test_makefile_selects_all_container_commands() -> None:
    workflow = _cached_yaml_load((WORKFLOWS / "ci-containers.yml").read_text())
    path = Path("Makefile")
    assert any(path.full_match(pattern) for pattern in workflow[True]["pull_request"]["paths"])
    classifier = next(step for step in workflow["jobs"]["changes"]["steps"] if step.get("id") == "filter")
    filters = _cached_yaml_load(classifier["with"]["filters"])
    assert all(any(path.full_match(pattern) for pattern in patterns) for patterns in filters.values())


@pytest.mark.parametrize("path", ["docs/a13n-service/mcp.md", "docs/a13n-service/mcp.zh-CN.md"])
def test_bundled_service_docs_select_package_and_image_builds(path: str) -> None:
    for name in ("ci-a13n-service.yml", "ci-containers.yml", "images.yml"):
        workflow = _cached_yaml_load((WORKFLOWS / name).read_text())
        for event in ("pull_request", "push"):
            if event in workflow[True] and "paths" in workflow[True][event]:
                assert any(Path(path).full_match(pattern) for pattern in workflow[True][event]["paths"])
        if name != "ci-a13n-service.yml":
            classifier = next(step for step in workflow["jobs"]["changes"]["steps"] if step.get("id") == "filter")
            filters = _cached_yaml_load(classifier["with"]["filters"])
            assert {key for key, patterns in filters.items() if any(Path(path).full_match(p) for p in patterns)} == {
                "service"
            }


@pytest.mark.parametrize(
    "path,selected",
    [
        ("dev/service/__main__.py", True),
        ("dev/service/tests/test_instance.py", True),
        ("dev/fixtures/model.py", True),
        ("dev/observability/state.py", True),
        ("dev/observability/langfuse.compose.yaml", True),
        ("dev/harness-ui/review.py", False),
        ("dev/harness/.env.example", False),
        ("dev/observation-demo/agent.py", False),
        ("dev/README.md", False),
    ],
)
def test_service_ci_selects_only_its_development_inputs(path: str, selected: bool) -> None:
    workflow = _cached_yaml_load((WORKFLOWS / "ci-a13n-service.yml").read_text())
    classifier = next(step for step in workflow["jobs"]["changes"]["steps"] if step.get("id") == "filter")
    filters = _cached_yaml_load(classifier["with"]["filters"])
    selections = [workflow[True]["pull_request"]["paths"], filters["checks"], filters["tests"]]
    for patterns in selections:
        assert any(Path(path).full_match(pattern) for pattern in patterns) == selected


def _service_matrix(
    workflow: dict,
    tests_changed: str,
    tmp_path: Path,
    *,
    root: Path = ROOT,
    python_versions: str = '["3.13","3.14","3.15"]',
    dev_tools_changed: str = "true",
    checks_changed: str = "true",
    browser_native_changed: str = "false",
) -> list[dict[str, str]]:
    step = next(step for step in workflow["jobs"]["changes"]["steps"] if step.get("id") == "matrix")
    output = tmp_path / "output"
    output.write_text("")
    subprocess.run(
        ["bash", "-c", step["run"]],
        env={
            **os.environ,
            "PYTHONPATH": str(ROOT),
            "TESTS_CHANGED": tests_changed,
            "BROWSER_NATIVE_CHANGED": browser_native_changed,
            "DEV_TOOLS_CHANGED": dev_tools_changed,
            "CHECKS_CHANGED": checks_changed,
            "PYTHON_VERSIONS": python_versions,
            "GITHUB_OUTPUT": str(output),
        },
        cwd=root,
        check=True,
    )
    assert output.read_text().startswith("matrix=")
    return json.loads(output.read_text().removeprefix("matrix="))


def test_service_dev_tools_matrix_tracks_its_inputs(tmp_path):
    workflow = _cached_yaml_load((WORKFLOWS / "ci-a13n-service.yml").read_text())
    steps = workflow["jobs"]["changes"]["steps"]
    inputs = _cached_yaml_load(next(step for step in steps if step.get("id") == "filter")["with"]["filters"])
    for path, selected in (
        ("dev/service/tests/test_cli.py", True),
        ("dev/fixtures/models.py", True),
        ("deploy/monitoring/docker-compose.yml", True),
        ("proto/a13n-service/openapi.json", True),
        ("packages/a13n-service/a13n_service/storage/db.py", True),
        ("uv.lock", True),
        ("packages/a13n-service/tests/test_routes.py", False),
        ("docs/a13n-service/index.mdx", False),
    ):
        assert any(Path(path).full_match(pattern) for pattern in inputs["dev-tools"]) == selected, path
    matrix_step = next(step for step in steps if step.get("id") == "matrix")
    assert matrix_step["env"]["DEV_TOOLS_CHANGED"] == (
        "${{ github.event_name != 'pull_request' || steps.filter.outputs.dev-tools == 'true' }}"
    )
    for flag, expected in (("true", ["checks", "dev-tools"]), ("false", ["checks"])):
        matrix = _service_matrix(workflow, "false", tmp_path, dev_tools_changed=flag)
        assert [row["name"] for row in matrix] == expected


def test_main_push_always_runs_dev_tools_without_running_unrelated_service_checks(tmp_path):
    workflow = _cached_yaml_load((WORKFLOWS / "ci-a13n-service.yml").read_text())
    assert workflow[True]["push"] == {"branches": ["main"]}
    assert "github.event_name == 'push' && github.run_id" in workflow["concurrency"]["group"]
    steps = workflow["jobs"]["changes"]["steps"]
    inputs = _cached_yaml_load(next(step for step in steps if step.get("id") == "filter")["with"]["filters"])
    assert inputs["checks"] == workflow[True]["pull_request"]["paths"]
    matrix_step = next(step for step in steps if step.get("id") == "matrix")
    assert matrix_step["env"]["CHECKS_CHANGED"] == (
        "${{ github.event_name != 'push' || steps.filter.outputs.checks == 'true' }}"
    )
    matrix = _service_matrix(workflow, "false", tmp_path, checks_changed="false")
    assert [row["name"] for row in matrix] == ["dev-tools"]


def test_service_ci_partitions_the_current_suite_without_duplicates(tmp_path: Path) -> None:
    workflow = _cached_yaml_load((WORKFLOWS / "ci-a13n-service.yml").read_text())
    dirs = [tmp_path / f"run-{i}" for i in range(3)]
    for d in dirs:
        d.mkdir()
    with ThreadPoolExecutor(max_workers=3) as pool:
        f_matrix = pool.submit(_service_matrix, workflow, "true", dirs[0])
        f_single = pool.submit(_service_matrix, workflow, "true", dirs[1], python_versions='["3.13"]')
        f_repeat = pool.submit(_service_matrix, workflow, "true", dirs[2])
        matrix, single_version, repeat = f_matrix.result(), f_single.result(), f_repeat.result()
    expected_entries = [("checks", "3.13"), ("dev-tools", "3.13")]
    for version in ("3.13", "3.14", "3.15"):
        expected_entries.extend([("native", version), *((f"tests-{index}", version) for index in range(1, 9))])
    assert [(entry["name"], entry["python_version"]) for entry in matrix] == expected_entries
    assert [(entry["name"], entry["python_version"]) for entry in single_version] == [
        ("checks", "3.13"),
        ("dev-tools", "3.13"),
        ("native", "3.13"),
        *((f"tests-{index}", "3.13") for index in range(1, 9)),
    ]
    assert all(entry["targets"] for entry in single_version if entry["name"].startswith("tests-"))
    targets = [path for entry in single_version[1:] for path in entry["targets"].splitlines()]
    assert targets
    assert len(targets) == len(set(targets))
    root = ROOT / "packages/a13n-service/tests"
    expected = {
        str(path.relative_to(ROOT))
        for path in root.rglob("*.py")
        if (path.name.startswith("test_") or path.name.endswith("_test.py"))
        and path
        not in {
            root / "test_environments_envd.py",
            root / "test_monitoring_collectors_live.py",
            root / "test_monitoring_bundle_live.py",
            root / "test_browser_external_native.py",
            root / "test_browser_native_live.py",
            root / "test_browser_selfhost_live.py",
        }
        and root / "environment_providers" not in path.parents
    }
    assert set(targets) == expected
    assert matrix == repeat


def test_service_native_browser_keeps_required_chromium_coverage() -> None:
    workflow = _cached_yaml_load((WORKFLOWS / "ci-a13n-service.yml").read_text())
    steps = {step["name"]: step for step in workflow["jobs"]["validation"]["steps"]}
    browser_gate = "matrix.task.name == 'native' && needs.changes.outputs.browser_native == 'true'"
    for name in ("Set up Chrome for Testing", "Allow the test browser to create sandbox namespaces"):
        assert steps[name]["if"] == browser_gate
    native = steps["Test native Browser lifecycle and Service assets"]
    assert native["if"] == browser_gate
    assert steps["Test native Environment management drivers"]["if"] == "matrix.task.name == 'native'"
    assert "test_browser_external_native.py" in native["run"]
    assert '--browser-executable="$A13N_TEST_BROWSER_NATIVE_CHROMIUM"' in native["run"]
    assert "not report.findall('.//skipped')" in native["run"]
    shards = steps["Test a13n Service"]
    assert "--browser-executable" not in shards["run"]
    assert "--dist loadgroup --no-loadscope-reorder" in shards["run"]
    assert steps["Check local Service development tools"]["if"] == "matrix.task.name == 'dev-tools'"


@pytest.mark.parametrize(
    "workflow_name,output,witnesses,unrelated",
    [
        (
            "harness",
            "browser",
            [
                "packages/a13n-harness/tests/conftest.py",
                "packages/a13n-harness/tests/test_browser_cdp_native.py",
                "packages/a13n-harness/a13n_harness/toolsets/prompts/guidance/browser.md",
            ],
            "packages/a13n-harness/tests/test_codeact.py",
        ),
        (
            "service",
            "browser_native",
            [
                "packages/a13n-service/tests/conftest.py",
                "packages/a13n-service/tests/environment_providers/desktop_access_rfb.py",
                "packages/a13n-service/tests/test_browser_native_live.py",
                "deploy/docker/images/browser/Dockerfile",
            ],
            "packages/a13n-service/tests/environment_providers/test_configuration.py",
        ),
    ],
)
def test_native_browser_jobs_select_only_browser_inputs(workflow_name, output, witnesses, unrelated):
    workflow = _cached_yaml_load((WORKFLOWS / f"ci-a13n-{workflow_name}.yml").read_text())
    changes = workflow["jobs"]["changes"]
    classifier = next(step for step in changes["steps"] if step.get("id") == "filter")
    assert classifier["if"] == "github.event_name == 'pull_request' || github.event_name == 'push'"
    selector = changes["outputs"][output]
    assert selector == (
        "${{ github.event_name == 'schedule' || github.event_name == 'workflow_dispatch' || "
        f"steps.filter.outputs.{output} == 'true' }}}}"
    )
    patterns = _cached_yaml_load(classifier["with"]["filters"])[output]
    for path in (
        *witnesses,
        "conftest.py",
        "packages/a13n-harness/a13n_harness/capabilities/browser/scope.py",
        "uv.lock",
    ):
        assert any(Path(path).full_match(pattern) for pattern in patterns), path
        assert any(Path(path).full_match(pattern) for pattern in workflow[True]["pull_request"]["paths"]), path
    assert not any(Path(unrelated).full_match(pattern) for pattern in patterns)


def test_service_browser_image_only_adds_the_native_task(tmp_path):
    workflow = _cached_yaml_load((WORKFLOWS / "ci-a13n-service.yml").read_text())
    matrix = _service_matrix(workflow, "false", tmp_path, browser_native_changed="true", python_versions='["3.13"]')
    assert [entry["name"] for entry in matrix] == ["checks", "dev-tools", "native"]


@pytest.fixture(scope="module")
def _ci_stubs(tmp_path_factory: pytest.TempPathFactory) -> Path:
    bin_dir = tmp_path_factory.mktemp("ci-inputs-stubs")
    dispatcher = bin_dir / "_dispatch"
    dispatcher.write_text(
        "#!/bin/sh\n"
        'case "${0##*/}" in\n'
        '  uv) for arg in "$@"; do printf "%s\\037" "$arg"; done ;;\n'
        "  docker)\n"
        '    case "$4" in\n'
        '      *:dev) echo "$INDEX" ;;\n'
        '      "$IMAGE") echo "$CONFIG" ;;\n'
        "      *) exit 1 ;;\n"
        "    esac\n"
        "    ;;\n"
        "esac\n"
    )
    dispatcher.chmod(0o755)
    (bin_dir / "uv").symlink_to(dispatcher)
    (bin_dir / "docker").symlink_to(dispatcher)
    subprocess.run([str(dispatcher)], capture_output=True, check=False)
    return bin_dir


@pytest.fixture(scope="module")
def _service_docs_only_matrix(tmp_path_factory: pytest.TempPathFactory) -> list[dict[str, str]]:
    workflow = _cached_yaml_load((WORKFLOWS / "ci-a13n-service.yml").read_text())
    return _service_matrix(workflow, "false", tmp_path_factory.mktemp("service-docs-matrix"), dev_tools_changed="false")


def test_service_selection_includes_new_nested_files_and_passes_paths_literally(
    tmp_path: Path, _ci_stubs: Path
) -> None:
    workflow = _cached_yaml_load((WORKFLOWS / "ci-a13n-service.yml").read_text())
    root = tmp_path / "packages/a13n-service/tests"
    included = [
        "test_first.py",
        "nested/test_second.py",
        "nested/third_test.py",
        "test_space $(false).py",
        "test_fifth.py",
        "test_sixth.py",
        "test_seventh.py",
        "test_eighth.py",
        "test_ninth.py",
        "test_tenth.py",
    ]
    excluded = [
        "conftest.py",
        "helper.py",
        "test_environments_envd.py",
        "test_monitoring_collectors_live.py",
        "test_monitoring_bundle_live.py",
        "environment_providers/test_native.py",
    ]
    for name in included + excluded:
        path = root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.touch()
    timings = tmp_path / ".github/service-test-durations.json"
    timings.parent.mkdir()
    timings.write_text(json.dumps({"packages/a13n-service/tests/deleted.py": 10000}))
    matrix = _service_matrix(workflow, "true", tmp_path, root=tmp_path, python_versions='["3.13"]')
    targets = [path for entry in matrix[1:] for path in entry["targets"].splitlines()]
    expected = sorted(str((root / name).relative_to(tmp_path)) for name in included)
    assert sorted(targets) == expected

    # Execute the actual workflow command with a fake uv to check shell argument boundaries.
    step = next(step for step in workflow["jobs"]["validation"]["steps"] if step["name"] == "Test a13n Service")
    result = subprocess.run(
        ["bash", "-e", "-c", step["run"]],
        env={**os.environ, "PATH": f"{_ci_stubs}{os.pathsep}{os.environ['PATH']}", "TEST_TARGETS": "\n".join(targets)},
        cwd=tmp_path,
        capture_output=True,
        text=True,
        check=True,
    )
    argv = [part for part in result.stdout.split("\x1f") if part]
    assert argv[-len(targets) :] == targets


@pytest.mark.parametrize("count", [0, 1, 3])
def test_service_selection_rejects_empty_shards(
    request: pytest.FixtureRequest, _ci_shell_results: dict[str, object], count: int
) -> None:
    assert isinstance(_ci_shell_results[request.node.nodeid], subprocess.CalledProcessError)


@pytest.mark.parametrize(
    "path",
    [
        "docs/a13n-service/mcp.md",
        "packages/a13n-service/README.md",
        "packages/a13n-service/LICENSE",
        "packages/a13n-logging/README.md",
        "packages/a13n-logging/LICENSE",
    ],
)
def test_service_documentation_only_changes_skip_database_tests_but_keep_checks(
    _service_docs_only_matrix: list[dict[str, str]], path: str
) -> None:
    workflow = _cached_yaml_load((WORKFLOWS / "ci-a13n-service.yml").read_text())
    classifier = next(step for step in workflow["jobs"]["changes"]["steps"] if step.get("id") == "filter")
    filters = _cached_yaml_load(classifier["with"]["filters"])
    for patterns in (workflow[True]["pull_request"]["paths"], filters["checks"]):
        assert any(Path(path).full_match(pattern) for pattern in patterns)
    assert not any(
        Path(path).full_match(pattern) for selection in ("tests", "dev-tools") for pattern in filters[selection]
    )
    assert [(entry["name"], entry["python_version"]) for entry in _service_docs_only_matrix] == [
        ("checks", "3.13"),
    ]


@pytest.mark.parametrize(
    "path",
    [
        ".github/service-test-durations.json",
        "scripts/run_python_tests.py",
        "packages/a13n-service/pyproject.toml",
        "packages/a13n-service/hatch_build.py",
        "packages/a13n-service/build_docs.py",
        "packages/a13n-service/.importlinter",
        "packages/a13n-service/a13n_service/runs/worker.py",
        "packages/a13n-service/tests/test_runs.py",
        "packages/a13n-logging/pyproject.toml",
        "packages/a13n-logging/a13n_logging/__init__.py",
        "packages/a13n-logging/tests/test_logging.py",
        "uv.lock",
    ],
)
def test_service_retains_runtime_tests_for_code_and_build_inputs(path: str) -> None:
    workflow = _cached_yaml_load((WORKFLOWS / "ci-a13n-service.yml").read_text())
    classifier = next(step for step in workflow["jobs"]["changes"]["steps"] if step.get("id") == "filter")
    filters = _cached_yaml_load(classifier["with"]["filters"])
    assert any(Path(path).full_match(pattern) for pattern in filters["tests"])
    for patterns in (workflow[True]["pull_request"]["paths"], filters["checks"]):
        assert any(Path(path).full_match(pattern) for pattern in patterns)


@pytest.mark.parametrize(
    "cases,accepted", [("", False), ("<testcase/>", True), ("<testcase><skipped/></testcase>", False)]
)
def test_service_tests_reject_empty_or_skipped_execution(
    request: pytest.FixtureRequest, _ci_shell_results: dict[str, object], cases: str, accepted: bool
) -> None:
    result = _ci_shell_results[request.node.nodeid]
    assert isinstance(result, subprocess.CompletedProcess)
    assert (result.returncode == 0) == accepted


@pytest.mark.parametrize("result", ["success", "failure", "cancelled", "skipped"])
@pytest.mark.parametrize("changes", ["success", "failure", "cancelled", "skipped"])
def test_service_gate_requires_detection_and_every_matrix_member(
    request: pytest.FixtureRequest, _ci_shell_results: dict[str, object], changes: str, result: str
) -> None:
    workflow = _cached_yaml_load((WORKFLOWS / "ci-a13n-service.yml").read_text())
    gate = workflow["jobs"]["python"]
    assert "always()" in gate["if"]
    step = gate["steps"][0]
    assert step["env"]["CHANGES_RESULT"] == "${{ needs.changes.result }}"
    assert step["env"]["VALIDATION_RESULT"] == "${{ needs.validation.result }}"
    completed = _ci_shell_results[request.node.nodeid]
    assert isinstance(completed, subprocess.CompletedProcess)
    assert (completed.returncode == 0) == (changes == result == "success")


@pytest.mark.parametrize(
    "path,selected",
    [
        ("e2e/service/conftest.py", True),
        ("e2e/__init__.py", True),
        ("dev/fixtures/scripted_model.py", True),
        ("scripts/tests/test_service_e2e_tooling.py", True),
        ("packages/a13n-service/a13n_service/runs/worker.py", True),
        ("packages/a13n-service/tests/test_runs.py", False),
        ("deploy/docker/images/sandbox/Dockerfile", True),
        ("crates/a13n-envd/src/main.rs", True),
        ("Cargo.toml", True),
        ("Cargo.lock", True),
        (".dockerignore", True),
        ("LICENSE", True),
        ("Makefile", True),
        ("dev/service/console_review.py", False),
        ("docs/index.mdx", False),
    ],
)
def test_service_e2e_owns_automated_scenarios(path: str, selected: bool) -> None:
    workflow = _cached_yaml_load((WORKFLOWS / "ci-a13n-service-e2e.yml").read_text())
    selection = next(step for step in workflow["jobs"]["changes"]["steps"] if step.get("id") == "paths")
    patterns = _cached_yaml_load(selection["with"]["filters"])["service"]
    assert any(Path(path).full_match(pattern) for pattern in patterns) == selected
    if selected:
        for event in ("pull_request", "push"):
            assert any(Path(path).full_match(pattern) for pattern in workflow[True][event]["paths"])


@pytest.mark.parametrize(
    "path,selected",
    [
        ("packages/a13n-harness/a13n_harness/context_breakdown.py", False),
        ("frontend/apps/a13n-harness-ui/src/app.tsx", False),
        ("e2e/service/test_memory.py", False),
        ("deploy/kubernetes/values.yaml", True),
        ("deploy/docker/images/sandbox/Dockerfile", True),
        ("crates/a13n-envd/src/main.rs", True),
        ("packages/a13n-service/a13n_service/providers/environments/kubernetes/management.py", True),
        ("packages/a13n-service/a13n_service/providers/environment/kubernetes.py", True),
        ("packages/a13n-service/a13n_service/providers/environment/recipes/kubernetes.py", True),
        ("packages/a13n-harness/a13n_harness/providers/environment/kubernetes/runtime.py", True),
        ("packages/a13n-service/a13n_service/providers/browser/kubernetes.py", True),
        ("packages/a13n-harness/a13n_harness/capabilities/browser/randr.py", True),
        ("deploy/docker/images/browser/Dockerfile", True),
        ("e2e/service/deployed_browser.py", True),
        ("scripts/tests/test_k8s_local.py", True),
        ("e2e/service/test_kubernetes.py", True),
    ],
)
def test_deployment_checks_are_path_scoped_on_prs_and_main_with_scheduled_backstop(path, selected):
    workflow = _cached_yaml_load((WORKFLOWS / "ci-a13n-service-e2e.yml").read_text())
    assert workflow[True]["schedule"]
    changes = workflow["jobs"]["changes"]
    paths = next(step for step in changes["steps"] if step.get("id") == "paths")
    assert paths["if"] == "github.event_name == 'pull_request' || github.event_name == 'push'"
    patterns = _cached_yaml_load(paths["with"]["filters"])["deploy"]
    assert any(Path(path).full_match(pattern) for pattern in patterns) == selected
    assert changes["outputs"]["deploy"] == (
        "${{ github.event_name == 'schedule' || github.event_name == 'workflow_dispatch' || "
        "steps.paths.outputs.deploy == 'true' || steps.frontend-image.outputs.service == 'true' }}"
    )
    assert changes["outputs"]["service"] == (
        "${{ github.event_name == 'schedule' || github.event_name == 'workflow_dispatch' || "
        "steps.paths.outputs.service == 'true' }}"
    )
    sandbox = next(step for step in changes["steps"] if step.get("id") == "sandbox")
    for token in (
        "github.event_name == 'schedule'",
        "github.event_name == 'workflow_dispatch'",
        "steps.paths.outputs.service == 'true'",
        "steps.paths.outputs.deploy == 'true'",
        "steps.frontend-image.outputs.service == 'true'",
    ):
        assert token in sandbox["if"]
    if selected:
        for event in ("pull_request", "push"):
            assert any(Path(path).full_match(pattern) for pattern in workflow[True][event]["paths"])


@pytest.mark.skipif(sys.platform == "win32", reason="CI image selection runs on Ubuntu")
def test_sandbox_image_reuse_checks_source_and_pins_the_inspected_manifest(tmp_path, _ci_stubs):
    repository = tmp_path / "repo"
    repository.mkdir()

    def git(*args):
        return subprocess.check_output(["git", *args], cwd=repository, text=True).strip()

    git("init", "-q")
    stream = (
        "commit refs/heads/sandbox-base\n"
        "mark :1\n"
        "committer CI <test@example.com> 1700000000 +0000\n"
        "data 16\nsandbox revision\n"
        "M 100644 inline Cargo.lock\n"
        "data 7\ninitial\n"
        "commit refs/heads/ui-change\n"
        "mark :2\n"
        "committer CI <test@example.com> 1700000001 +0000\n"
        "data 19\nunrelated UI change\n"
        "from :1\n"
        "M 100644 inline ui.css\n"
        "data 7\nbody {}\n"
        "commit refs/heads/dep-change\n"
        "mark :3\n"
        "committer CI <test@example.com> 1700000002 +0000\n"
        "data 25\nsandbox dependency change\n"
        "from :2\n"
        "M 100644 inline Cargo.lock\n"
        "data 7\nchanged\n"
        "commit refs/heads/desktop-guest-change\n"
        "committer CI <test@example.com> 1700000003 +0000\n"
        "data 12\ndesktop shim\n"
        "from :1\n"
        "M 100644 inline packages/a13n-service/a13n_service/providers/environment/desktop_guest.py\n"
        "data 7\nchanged\n"
        "commit refs/heads/tests-only\n"
        "committer CI <test@example.com> 1700000004 +0000\n"
        "data 10\ntests only\n"
        "from :1\n"
        "M 100644 inline crates/a13n-envd/tests/desktop.rs\n"
        "data 7\nchanged\n"
    )
    subprocess.run(["git", "fast-import", "--quiet"], cwd=repository, input=stream, text=True, check=True)
    revision = git("rev-parse", "refs/heads/sandbox-base")
    digest = "sha256:" + "1" * 64
    image = f"ghcr.io/converge-ai-labs/a13n-sandbox@{digest}"
    base_env = dict(os.environ, PATH=f"{_ci_stubs}:{os.environ['PATH']}", IMAGE=image)
    index_json = json.dumps({"manifests": [{"platform": {"os": "linux", "architecture": "amd64"}, "digest": digest}]})
    config_json = json.dumps(
        {"config": {"Labels": {"org.opencontainers.image.revision": revision, "ai.a13n.sandbox.variant": "standard"}}}
    )
    cases = [
        ("ui-change", index_json, config_json, f"image={image}"),
        ("dep-change", index_json, config_json, ""),
        ("desktop-guest-change", index_json, config_json, ""),
        ("tests-only", index_json, config_json, f"image={image}"),
        ("sandbox-base", index_json, "{}", ""),
        ("sandbox-base", "{}", "{}", ""),
    ]

    def run_case(idx: int, branch: str, idx_val: str, cfg_val: str) -> str:
        case_repo = tmp_path / f"case-{idx}"
        shutil.copytree(repository, case_repo)
        (case_repo / ".git/HEAD").write_text(f"ref: refs/heads/{branch}\n")
        output = tmp_path / f"output-{idx}"
        output.write_text("")
        subprocess.run(
            ["bash", ROOT / ".github/scripts/ci-sandbox-image.sh"],
            cwd=case_repo,
            env=dict(base_env, INDEX=idx_val, CONFIG=cfg_val, GITHUB_OUTPUT=str(output)),
            check=True,
        )
        return output.read_text().strip()

    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [
            pool.submit(run_case, i, branch, idx_val, cfg_val)
            for i, (branch, idx_val, cfg_val, _exp) in enumerate(cases)
        ]
        results = [future.result() for future in futures]
    for actual, (_branch, _i, _c, expected) in zip(results, cases, strict=True):
        assert actual == expected


def test_docker_journey_consumes_the_source_matched_image_or_successful_same_run_build():
    workflow = _cached_yaml_load((WORKFLOWS / "ci-a13n-service-e2e.yml").read_text())
    jobs = workflow["jobs"]
    assert jobs["scenarios"]["needs"] == "changes"
    assert jobs["sandbox-image"]["needs"] == "sandbox-binary"
    assert "needs.changes.outputs.image == ''" in jobs["sandbox-binary"]["if"]
    assert jobs["docker"]["needs"] == ["changes", "sandbox-image"]
    result = "needs.changes.outputs.image != '' || needs.sandbox-image.result == 'success'"
    assert result in jobs["docker"]["if"]
    checks = jobs["deployment-checks"]
    assert checks["uses"] == "./.github/workflows/ci-deploy.yml"
    assert checks["needs"] == ["changes", "sandbox-image"]
    assert set(checks["with"]) == {"image", "sandbox_ready"} and result in checks["with"]["sandbox_ready"]
    deployment = jobs["deployment-helm"]
    assert deployment["uses"] == "./.github/workflows/ci-deploy-helm.yml"
    assert deployment["needs"] == ["changes", "sandbox-image", "deployment-images"]
    assert result in deployment["with"]["sandbox_ready"]
    assert "needs.deployment-images.result == 'success'" in deployment["with"]["deploy_images_ready"]
    for component in ("service", "browser"):
        assert deployment["with"][f"{component}_image"] == f"${{{{ needs.changes.outputs.{component}_image }}}}"
    steps = jobs["docker"]["steps"]
    load = next(step for step in steps if step.get("uses") == "./.github/actions/load-ci-sandbox")
    assert load["with"]["tag"] == "a13n-sandbox:local"
    run = next(step for step in steps if step.get("run", "").startswith("make service-e2e "))
    assert steps.index(load) < steps.index(run)
    assert "--require-all" in run["run"] and "if" not in run
    assert "--lane docker" in run["run"]
    assert workflow["jobs"]["scenarios"]["strategy"]["fail-fast"] is False
    reports = next(step for step in steps if step.get("uses", "").startswith("actions/upload-artifact@"))
    assert reports["with"]["name"] == "service-e2e-docker-${{ github.run_attempt }}"


@pytest.mark.parametrize(
    "support,scenarios,docker",
    [
        ("success", "success", "success"),
        ("failure", "success", "success"),
        ("success", "cancelled", "success"),
        ("success", "success", "skipped"),
    ],
)
def test_service_e2e_gate_requires_support_and_scenarios(
    request: pytest.FixtureRequest,
    _ci_shell_results: dict[str, object],
    support: str,
    scenarios: str,
    docker: str,
) -> None:
    workflow = _cached_yaml_load((WORKFLOWS / "ci-a13n-service-e2e.yml").read_text())
    gate = workflow["jobs"]["e2e"]
    assert gate["name"] == "Service E2E" and set(gate["needs"]) == {"changes", "support", "scenarios", "docker"}
    assert "always()" in gate["if"] and "needs.changes.result == 'failure'" in gate["if"]
    step = gate["steps"][0]
    assert step["env"] == {
        "SUPPORT_RESULT": "${{ needs.support.result }}",
        "SCENARIOS_RESULT": "${{ needs.scenarios.result }}",
        "DOCKER_RESULT": "${{ needs.docker.result }}",
    }
    result = _ci_shell_results[request.node.nodeid]
    assert isinstance(result, subprocess.CompletedProcess)
    assert (result.returncode == 0) == (support == scenarios == docker == "success")


@pytest.mark.parametrize(
    "cases,accepted",
    [("", False), ("<testcase/>", True), ("<testcase/><testcase/>", False)]
    + [(f"<testcase><{status}/></testcase>", False) for status in ("skipped", "failure", "error")],
)
def test_service_e2e_report_requires_success(
    request: pytest.FixtureRequest, _ci_shell_results: dict[str, object], cases: str, accepted: bool
) -> None:
    workflow = _cached_yaml_load((WORKFLOWS / "ci-a13n-service-e2e.yml").read_text())
    steps = workflow["jobs"]["scenarios"]["steps"]
    step = next(step for step in steps if step.get("name") == "Report collected, executed and skipped journeys")
    # Explicit Bash enables pipefail in Actions, so tee cannot hide a rejected report.
    assert step["shell"] == "bash"
    result = _ci_shell_results[request.node.nodeid]
    assert isinstance(result, subprocess.CompletedProcess)
    assert (result.returncode == 0) == accepted


@pytest.mark.parametrize(
    "workflow_name,job",
    [
        ("ci-a13n-envd.yml", "protocol"),
        ("ci-a13n-envd.yml", "client"),
        ("ci-a13n-envd.yml", "daemon"),
        ("ci-a13n-harness.yml", "harness"),
        ("ci-a13n-service.yml", "validation"),
        ("ci-a13n-service-e2e.yml", "scenarios"),
        ("ci-a13n-stream-protocol.yml", "protocol"),
        ("ci-a13n-harness-ui.yml", "tests"),
        ("ci-a13n-console.yml", "frontend"),
        ("ci-a13n-harness-ui.yml", "distribution"),
        ("ci-a13n-harness-ui.yml", "windows"),
    ],
)
def test_component_jobs_retain_scoped_failure_reports(workflow_name: str, job: str) -> None:
    steps = _cached_yaml_load((WORKFLOWS / workflow_name).read_text())["jobs"][job]["steps"]
    uploads = [step for step in steps if step.get("uses", "").startswith("actions/upload-artifact@")]
    assert uploads
    for upload in uploads:
        assert "always()" in upload["if"]
        assert "test-results" in upload["with"]["path"]
        assert 0 < upload["with"]["retention-days"] <= 14
    commands = "\n".join(str(step.get("run", "")) + str(step.get("env", {})) for step in steps)
    assert any(
        marker in commands
        for marker in ("junitxml", "--reporter=junit", "test-results/native.log", "EIP_TEST_REPORT_DIR")
    )


def test_ui_frontend_retains_junit_reports_for_console_and_shared_packages() -> None:
    jobs = _cached_yaml_load((WORKFLOWS / "ci-a13n-console.yml").read_text())["jobs"]
    steps = {step["name"]: step for step in jobs["frontend"]["steps"]}
    upload = steps["Retain frontend test reports"]
    upload_paths = upload["with"]["path"].splitlines()

    for step, directory in (("Test Console", "apps/a13n-console"), ("Test shared frontend", "packages/a13n-ui")):
        args = shlex.split(steps[step]["run"])
        assert "--reporter=junit" in args
        (output,) = [arg.removeprefix("--outputFile=") for arg in args if arg.startswith("--outputFile=")]
        report = PurePosixPath("frontend", directory, output)
        assert any(report.match(pattern) for pattern in upload_paths)


@pytest.mark.parametrize(
    "changes,harness,selected,browser,accepted",
    [
        ("success", "success", "true", "success", True),
        ("success", "success", "false", "skipped", True),
        ("failure", "success", "false", "skipped", False),
        ("success", "failure", "false", "skipped", False),
        ("success", "success", "true", "skipped", False),
        ("success", "success", "true", "cancelled", False),
        ("success", "success", "true", "failure", False),
    ],
)
def test_harness_gate_requires_every_matrix_member(
    request: pytest.FixtureRequest, _ci_shell_results: dict[str, object], changes, harness, selected, browser, accepted
) -> None:
    workflow = _cached_yaml_load((WORKFLOWS / "ci-a13n-harness.yml").read_text())
    gate = workflow["jobs"]["linux"]
    assert gate["name"] == "a13n Harness (Linux)" and gate["needs"] == ["changes", "harness", "browser"]
    assert "always()" in gate["if"]
    assert gate["steps"][0]["env"]["BROWSER_RESULT"] == "${{ needs.browser.result }}"
    completed = _ci_shell_results[request.node.nodeid]
    assert isinstance(completed, subprocess.CompletedProcess)
    assert (completed.returncode == 0) == accepted


@pytest.mark.parametrize(
    "changes,helm,checks",
    [
        ("success", "success", "success"),
        ("failure", "success", "success"),
        ("success", "cancelled", "success"),
        ("success", "success", "skipped"),
    ],
)
def test_deployment_gate_requires_chart_helm_and_every_journey_shard(
    request: pytest.FixtureRequest, _ci_shell_results: dict[str, object], changes: str, helm: str, checks: str
) -> None:
    workflow = _cached_yaml_load((WORKFLOWS / "ci-a13n-service-e2e.yml").read_text())
    gate = workflow["jobs"]["deployment"]
    assert gate["name"] == "deployment / Helm install and upgrade on kind"
    assert set(gate["needs"]) == {"changes", "deployment-checks", "deployment-helm"} and "always()" in gate["if"]
    assert gate["steps"][0]["env"] == {
        "CHANGES_RESULT": "${{ needs.changes.result }}",
        "HELM_RESULT": "${{ needs.deployment-helm.result }}",
        "CHECKS_RESULT": "${{ needs.deployment-checks.result }}",
    }
    completed = _ci_shell_results[request.node.nodeid]
    assert isinstance(completed, subprocess.CompletedProcess)
    assert (completed.returncode == 0) == (changes == helm == checks == "success")


def test_cluster_jobs_resolve_the_same_sandbox_and_only_helm_needs_checkout_images():
    for name, file in (("helm", "ci-deploy-helm.yml"), ("journeys", "ci-deploy.yml")):
        job = _cached_yaml_load((WORKFLOWS / file).read_text())["jobs"][name]
        steps = job["steps"]
        assert steps[0]["run"] == "exit 1" and "!inputs.sandbox_ready" in steps[0]["if"]
        assert ("!inputs.deploy_images_ready" in steps[0]["if"]) == (name == "helm")
        prep = next(step for step in steps if step.get("run", "").endswith(f"prepare-deployment-ci.sh {name}"))
        assert prep["env"]["SANDBOX_DIGEST"] == "${{ inputs.image }}"
        assert (set(prep["env"]) >= {"SERVICE_DIGEST", "BROWSER_DIGEST"}) == (name == "helm")
        downloads = [step for step in steps if step.get("uses", "").startswith("actions/download-artifact@")]
        assert {step["with"]["name"] for step in downloads} == (
            {"ci-sandbox-image", "ci-deploy-a13n-service", "ci-deploy-browser"}
            if name == "helm"
            else {"ci-sandbox-image"}
        )
        assert all(steps.index(step) < steps.index(prep) for step in downloads)
        assert job["env"]["K8S_SANDBOX_IMAGE" if name == "helm" else "SANDBOX_IMAGE"] == "a13n-sandbox:ci"


def test_harness_keeps_full_discovery_and_native_browser_coverage() -> None:
    workflow = _cached_yaml_load((WORKFLOWS / "ci-a13n-harness.yml").read_text())
    job = workflow["jobs"]["harness"]
    assert job["strategy"]["fail-fast"] is False
    steps = job["steps"]
    unit = next(step for step in steps if step.get("name") == "Test a13n Harness")
    assert unit["if"] == "matrix.name == 'tests' || matrix.name == 'Windows'"
    assert "scripts/run_python_tests.py" in unit["run"]
    assert "--workers 4 packages/a13n-harness/tests" in unit["run"]
    assert unit["env"]["PYTEST_ADDOPTS"] == "-q --junitxml=test-results/harness.xml --durations=30 -r a"
    native = workflow["jobs"]["browser"]
    assert native["if"] == "needs.changes.outputs.browser == 'true'"
    assert native["strategy"]["matrix"]["python-version"] == job["strategy"]["matrix"]["python-version"]
    browser = next(step for step in native["steps"] if step.get("name") == "Test native Chromium browser workflows")
    assert "test_browser_cdp_native.py" in browser["run"]
    assert "--browser-executable=" in browser["run"]
    assert 'report.findall(".//testcase") and not report.findall(".//skipped")' in browser["run"]


def test_failure_report_contains_fixture_phase_and_captured_output(_failure_report_process) -> None:
    assert _failure_report_process is not None
    process, report = _failure_report_process
    stdout, stderr = process.communicate(timeout=30)
    assert process.returncode == 1, stdout + stderr
    suite = ET.parse(report).getroot().find("testsuite")
    assert suite is not None
    assert suite.get("failures") == "1" and suite.get("errors") == "1"
    contents = report.read_text()
    for witness in ("setup witness", "call witness", "teardown witness", "primary failure", "cleanup failure"):
        assert witness in contents


@pytest.mark.parametrize("result", ["success", "failure", "cancelled", "skipped"])
def test_windows_ui_gate_requires_all_full_suite_shards(
    request: pytest.FixtureRequest, _ci_shell_results: dict[str, object], result
):
    workflow = _cached_yaml_load((WORKFLOWS / "ci-a13n-harness-ui.yml").read_text())
    windows = workflow["jobs"]["windows"]
    assert windows["strategy"]["fail-fast"] is False
    assert "'[1]' || '[1,2]'" in windows["strategy"]["matrix"]["shard"]
    full = next(step for step in windows["steps"] if step["name"] == "Test full UI suite on Windows")
    assert "--shard ${{ matrix.shard }} 2" in full["run"]
    assert "packages/a13n-harness-ui/tests" in full["run"]
    assert "--workers 4" in full["run"]
    gate = workflow["jobs"]["windows-result"]
    assert gate["name"] == "UI (Windows)" and "always()" in gate["if"]
    assert gate["needs"] == ["changes", "windows", "windows-webui-build"]
    completed = _ci_shell_results[request.node.nodeid]
    assert isinstance(completed, subprocess.CompletedProcess)
    assert (completed.returncode == 0) == (result == "success")


@pytest.mark.parametrize(
    "filename,job_name,version_expr",
    [
        ("ci-a13n-harness.yml", "harness", "${{ matrix.python-version }}"),
        ("ci-a13n-harness-ui.yml", "tests", "${{ matrix.python-version }}"),
        ("ci-a13n-service.yml", "validation", "${{ matrix.task.python_version }}"),
        ("ci-a13n-stream-protocol.yml", "protocol", "${{ matrix.python-version }}"),
        ("ci-a13n-envd.yml", "client", "${{ matrix.python-version }}"),
        ("ci-examples.yml", "examples", "${{ matrix.python-version }}"),
    ],
)
def test_python_component_ci_tiers_interpreters_with_daily_schedule(
    filename: str,
    job_name: str,
    version_expr: str,
) -> None:
    workflow = _cached_yaml_load((WORKFLOWS / filename).read_text())
    assert workflow[True]["schedule"], filename
    assert "${{ github.event_name }}" in workflow["concurrency"]["group"], filename
    job = workflow["jobs"][job_name]
    canonical = '["3.13"]'
    full = '["3.13","3.14","3.15"]'
    full_matrix = "(github.event_name == 'schedule' || github.event_name == 'workflow_dispatch')"
    tiered_expr = f"{full_matrix} && '{full}' || '{canonical}'"
    if filename == "ci-a13n-service.yml":
        matrix_step = next(step for step in workflow["jobs"]["changes"]["steps"] if step.get("id") == "matrix")
        assert matrix_step["env"]["PYTHON_VERSIONS"] == f"${{{{ {tiered_expr} }}}}"
    else:
        assert job["strategy"]["matrix"]["python-version"] == f"${{{{ fromJSON({tiered_expr}) }}}}"
    assert job["strategy"]["fail-fast"] is False
    # uv otherwise follows the checkout's .python-version instead of setup-python.
    assert job["env"]["UV_PYTHON"] == version_expr
    setup = next(step for step in job["steps"] if step.get("uses", "").startswith("actions/setup-python@"))
    assert setup["with"]["python-version"] == version_expr
    assert version_expr in job["name"]
    for step in job["steps"]:
        if step.get("uses", "").startswith("actions/upload-artifact@"):
            assert version_expr in step["with"]["name"]


def test_harness_python_matrix_keeps_windows_and_checks_on_python_313() -> None:
    job = _cached_yaml_load((WORKFLOWS / "ci-a13n-harness.yml").read_text())["jobs"]["harness"]
    matrix = job["strategy"]["matrix"]
    assert matrix["name"] == ["tests", "checks", "Windows"]
    assert matrix["exclude"] == [
        {"name": "checks", "python-version": "3.14"},
        {"name": "checks", "python-version": "3.15"},
        {"name": "Windows", "python-version": "3.14"},
        {"name": "Windows", "python-version": "3.15"},
    ]
    assert job["timeout-minutes"] == "${{ matrix.name == 'Windows' && 25 || 10 }}"
    assert {entry["name"] for entry in matrix["include"]} == set(matrix["name"])
    for entry in matrix["include"]:
        assert "python-version" not in entry
        assert entry["runner"] == ("windows-2025" if entry["name"] == "Windows" else "ubuntu-24.04")


def test_service_python_versions_cross_the_selected_tasks() -> None:
    job = _cached_yaml_load((WORKFLOWS / "ci-a13n-service.yml").read_text())["jobs"]["validation"]
    assert set(job["strategy"]["matrix"]) == {"task"}
    assert job["strategy"]["matrix"]["task"] == "${{ fromJSON(needs.changes.outputs.matrix) }}"
    assert job["runs-on"] == "${{ matrix.task.runner }}"
    tests = next(step for step in job["steps"] if step.get("name") == "Test a13n Service")
    assert tests["if"] == "startsWith(matrix.task.name, 'tests-')"
    assert tests["env"]["TEST_TARGETS"] == "${{ matrix.task.targets }}"
    export = next(step for step in job["steps"] if step.get("name") == "Test Service contract export")
    assert export["if"] == "matrix.task.name == 'checks'"
    assert "scripts/tests/test_service_contract.py" in export["run"]
    assert not any(step.get("name") == "Check Service contract export" for step in job["steps"])


def test_native_desktop_cache_is_scoped_and_checks_archive_hashes() -> None:
    steps = _cached_yaml_load((WORKFLOWS / "ci-a13n-service.yml").read_text())["jobs"]["validation"]["steps"]
    resolve = next(step for step in steps if step.get("name") == "Resolve native Browser desktop packages")
    cache = next(step for step in steps if step.get("name") == "Cache native Browser desktop packages")
    install = next(step for step in steps if step.get("name") == "Install native Browser desktop dependencies")
    browser_gate = "matrix.task.name == 'native' && needs.changes.outputs.browser_native == 'true'"
    assert all(step["if"] == browser_gate for step in (resolve, cache, install))
    for step in (resolve, install):
        assert "Dir::Etc::sourcelist=/etc/apt/sources.list.d/ubuntu.sources" in step["run"]
        assert "Dir::Etc::sourceparts=-" in step["run"]
    assert set(resolve["env"]["DESKTOP_PACKAGES"].split()) == {"openbox", "websockify", "x11vnc", "xauth", "xvfb"}
    assert "Acquire::ForceHash=sha256" in resolve["run"]
    assert cache["with"]["key"].endswith("${{ steps.desktop-packages.outputs.digest }}")
    assert "restore-keys" not in cache["with"]
    assert cache["with"]["path"].endswith("/*.deb")
    assert install["run"].index("sha256sum --check") < install["run"].index("--download-only")
    assert install["run"].count("--no-install-recommends") == 2


def test_setup_uv_caches_set_explicit_cache_suffix() -> None:
    cached_steps = 0
    for path in sorted(WORKFLOWS.glob("*.yml")):
        workflow = _cached_yaml_load(path.read_text())
        for job_name, job in workflow["jobs"].items():
            for step in job.get("steps", []):
                if not step.get("uses", "").startswith("astral-sh/setup-uv@"):
                    continue
                inputs = step.get("with") or {}
                if inputs.get("enable-cache") is True:
                    cached_steps += 1
                    suffix = inputs.get("cache-suffix", "")
                    assert isinstance(suffix, str) and suffix.strip(), (path.name, job_name)
                    uv_python = (job.get("env") or {}).get("UV_PYTHON", "")
                    if uv_python:
                        assert uv_python in suffix, (path.name, job_name, suffix, uv_python)
    assert cached_steps >= 20


def test_core_distribution_build_has_one_ci_owner():
    harness = _cached_yaml_load((WORKFLOWS / "ci-a13n-harness.yml").read_text())
    stream = _cached_yaml_load((WORKFLOWS / "ci-a13n-stream-protocol.yml").read_text())
    harness_steps = harness["jobs"]["harness"]["steps"]
    stream_steps = stream["jobs"]["protocol"]["steps"]
    assert not any("uv build --package a13n-harness" in step.get("run", "") for step in harness_steps)
    assert any("uv build --package a13n-harness" in step.get("run", "") for step in stream_steps)
    assert any("--require-local-dependencies" in step.get("run", "") for step in stream_steps)
