from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import xml.etree.ElementTree as ET
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[2]
WORKFLOWS = ROOT / ".github/workflows"


def test_windows_pr_runner_passes_targets_literally_and_propagates_pytest_failure(monkeypatch) -> None:
    from scripts import ci_ui_windows

    targets = ["packages/a13n-harness-ui/tests/sub dir/test_ui.py", "test_acp.py::test_host_inputs[files]"]
    monkeypatch.setenv("UI_WINDOWS_SELECTION", json.dumps(targets))
    monkeypatch.setattr(sys, "argv", ["ci_ui_windows.py", "test-pr"])

    def pytest_call(argv):
        assert argv[:5] == [sys.executable, "-m", "pytest", "-n", "4"]
        assert argv[-len(targets) :] == targets
        return 1

    monkeypatch.setattr(subprocess, "call", pytest_call)
    assert ci_ui_windows.main() == 1


def test_failure_report_contains_fixture_phase_and_captured_output(tmp_path: Path) -> None:
    source = tmp_path / "test_failure.py"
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
    report = tmp_path / "failure.xml"
    env = {**os.environ, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1", "PYTEST_ADDOPTS": ""}
    process = subprocess.run(
        [sys.executable, "-m", "pytest", "-c", str(ROOT / "pyproject.toml"), str(source), f"--junitxml={report}"],
        cwd=tmp_path,
        env=env,
        capture_output=True,
        timeout=30,
        text=True,
    )
    assert process.returncode == 1, process.stdout + process.stderr
    suite = ET.parse(report).getroot().find("testsuite")
    assert suite is not None
    assert suite.get("failures") == "1" and suite.get("errors") == "1"
    contents = report.read_text()
    for witness in ("setup witness", "call witness", "teardown witness", "primary failure", "cleanup failure"):
        assert witness in contents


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
    return bin_dir


def test_service_selection_includes_new_nested_files_and_passes_paths_literally(
    tmp_path: Path, _ci_stubs: Path
) -> None:
    workflow = yaml.safe_load((WORKFLOWS / "ci-a13n-service.yml").read_text())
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


def _matrix(workflow: str, output: Path, **values: str) -> dict[str, list[dict]]:
    jobs = yaml.safe_load((WORKFLOWS / workflow).read_text())["jobs"]
    step = next(step for step in jobs["changes"]["steps"] if step.get("id") == "matrix")
    env = dict.fromkeys(step["env"], "false") | values
    subprocess.run(
        ["bash", "-e", "-c", step["run"]], env={**os.environ, **env, "GITHUB_OUTPUT": str(output)}, check=True
    )
    return {key: json.loads(value) for key, value in (line.split("=", 1) for line in output.read_text().splitlines())}


@pytest.mark.parametrize(
    ("inputs", "counts"),
    [
        ({}, {}),
        ({"DAEMON": "true"}, {"slim": 4}),
        ({"DAEMON": "true", "DESKTOP": "true"}, {"slim": 4, "default": 3}),
        ({"DAEMON": "true", "VM": "true"}, {"slim": 4, "vm": 2}),
        ({"DAEMON": "true", "WIDE": "true"}, {"slim": 4, "default": 3, "vm": 2}),
        ({"FULL": "true", "WIDE": "true"}, {"slim": 4, "default": 3, "vm": 2}),
    ],
)
def test_daemon_matrix_keeps_core_platforms_and_selects_specialized_flavors(tmp_path, inputs, counts):
    from collections import Counter

    daemon = _matrix("ci-a13n-envd.yml", tmp_path / "matrix", **inputs)["daemon"]
    assert Counter(entry["envd-variant"] for entry in daemon) == counts
    assert len({(entry["target"], entry["envd-variant"]) for entry in daemon}) == len(daemon)


@pytest.mark.parametrize("selection", ["source", "browser", "arm64", "dispatch"])
def test_container_matrix_only_builds_binaries_consumed_by_selected_images(tmp_path, selection):
    options = {}
    if selection == "browser":
        options["BROWSER_CHANGED"] = "true"
    elif selection != "dispatch":
        options["SANDBOX_CHANGED"] = "true"
    if selection == "arm64":
        options["ARM64_CHANGED"] = "true"
    event = "workflow_dispatch" if selection == "dispatch" else "pull_request"
    matrix = _matrix("ci-containers.yml", tmp_path / "matrix", GITHUB_EVENT_NAME=event, **options)
    images, binaries = matrix["images"], matrix["sandbox_binaries"]
    assert len(images) == {"source": 3, "browser": 1, "arm64": 6, "dispatch": 9}[selection]
    needed = {(row["envd_variant"], row["arch"], row["runner"]) for row in images if "envd_variant" in row}
    assert len(needed) == len(binaries)
    assert {(row["variant"], row["arch"], row["runner"]) for row in binaries} == needed
    assert {arch for _, arch, _ in needed} == {
        "source": {"amd64"},
        "browser": set(),
        "arm64": {"amd64", "arm64"},
        "dispatch": {"amd64", "arm64"},
    }[selection]


@pytest.mark.parametrize(
    ("workflow", "job"),
    [
        ("ci-a13n-envd.yml", "validation"),
        ("ci-a13n-harness-ui.yml", "linux"),
        ("ci-a13n-harness-ui.yml", "windows-result"),
    ],
)
def test_rollup_allows_only_unselected_checks_to_skip(workflow, job):
    step = yaml.safe_load((WORKFLOWS / workflow).read_text())["jobs"][job]["steps"][0]
    env = {**os.environ, **dict.fromkeys(step["env"], "skipped"), "CHANGES_RESULT": "success"}
    for key in step["env"]:
        if key.endswith("_SELECTED"):
            env[key] = "false"

    def run(**changes):
        return subprocess.run(["bash", "-e", "-c", step["run"]], env=env | changes, check=False).returncode

    component = "PROTOCOL" if job == "validation" else "TESTS"
    selected = {f"{component}_SELECTED": "true"}
    assert run() == 0
    assert run(CHANGES_RESULT="failure") != 0
    assert run(**selected) != 0
    assert run(**selected, **{f"{component}_RESULT": "success"}) == 0
