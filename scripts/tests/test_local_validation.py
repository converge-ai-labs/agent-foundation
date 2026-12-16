from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path, PureWindowsPath

import pytest
import yaml

from scripts.run_python_tests import balanced_shards, default_workers, main

REPOSITORY_ROOT = Path(__file__).parents[2]
SERVICE = "packages/a13n-service/tests"
UI = "packages/a13n-harness-ui/tests"


@pytest.fixture
def test_workspace(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> list[list[str]]:
    for root in (SERVICE, UI, "scripts/tests"):
        directory = tmp_path / root
        directory.mkdir(parents=True)
        for name in ("test_one.py", "test_two.py"):
            (directory / name).touch()
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("A13N_TEST_LOCK", str(tmp_path / "test.lock"))
    calls: list[list[str]] = []

    def run(command, *, check):
        calls.append(command)
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr("scripts.run_python_tests.subprocess.run", run)
    return calls


def test_selected_paths_share_one_process_per_package_with_a_worker_per_file(test_workspace) -> None:
    first = f"{SERVICE}/test_one.py::test_example"
    second = f"{SERVICE}/test_two.py"
    ui = f"{UI}/test_one.py::test_example"
    assert main([first, ui, second, f"{UI}/test_one.py::test_other"]) == 0
    assert test_workspace == [
        [sys.executable, "-m", "pytest", "-n", "2", "--dist", "loadgroup", first, second],
        # A single file runs in one process anyway, so it skips xdist workers.
        [sys.executable, "-m", "pytest", "-n", "0", "--dist", "loadgroup", ui, f"{UI}/test_one.py::test_other"],
    ]


def test_directory_selection_keeps_the_suite_worker_count(test_workspace) -> None:
    for index in range(10):
        (Path(SERVICE) / f"test_more_{index}.py").touch()
    assert main([SERVICE]) == 0
    assert test_workspace[0][4] == str(default_workers(Path(SERVICE)))


def test_default_selection_keeps_all_packages_and_accepts_zero_workers(test_workspace) -> None:
    assert main(["--workers", "0"]) == 0
    assert [command[-1] for command in test_workspace] == [UI, SERVICE, "scripts/tests"]
    assert all(command[4] == "0" for command in test_workspace)


def test_file_shards_are_disjoint_complete_and_include_new_nested_files(test_workspace) -> None:
    nested = Path(UI) / "nested"
    nested.mkdir()
    for name in ("test_new.py", "another_test.py", "test_space $(false).py", "helper.py"):
        (nested / name).touch()
    expected = sorted(
        [f"{UI}/test_one.py", f"{UI}/test_two.py"]
        + [(nested / name).as_posix() for name in ("test_new.py", "another_test.py", "test_space $(false).py")]
    )
    for shard in (1, 2):
        assert main(["--shard", str(shard), "2", "--workers", "3", UI]) == 0
    selections = [command[7:] for command in test_workspace]
    assert selections == [expected[::2], expected[1::2]]
    assert not set(selections[0]) & set(selections[1])
    assert sorted(selections[0] + selections[1]) == expected
    assert all(command[3:7] == ["-n", "3", "--dist", "loadgroup"] for command in test_workspace)


def test_balanced_shards_use_current_files_and_median_for_missing_timings() -> None:
    files = ["slow.py", "medium.py", "fast.py", "new.py"]
    durations = {"slow.py": 10.0, "medium.py": 6.0, "fast.py": 2.0, "deleted.py": 10000.0}
    assert balanced_shards(files, 2, durations) == [["slow.py", "fast.py"], ["medium.py", "new.py"]]
    assert balanced_shards(list(reversed(files)), 2, durations) == balanced_shards(files, 2, durations)
    assert balanced_shards(files, 2, {}) == [["fast.py", "new.py"], ["medium.py", "slow.py"]]


def test_balanced_cli_shards_cover_discovered_files_once(test_workspace, tmp_path: Path) -> None:
    new = Path(UI) / "nested/test_new.py"
    new.parent.mkdir()
    new.touch()
    durations = tmp_path / "durations.json"
    durations.write_text(json.dumps({f"{UI}/test_one.py": 20.0, f"{UI}/test_two.py": 2.0, "deleted.py": 10000.0}))
    for shard in (1, 2):
        assert main(["--shard", str(shard), "2", "--durations", str(durations), UI]) == 0
    selections = [command[7:] for command in test_workspace]
    assert selections == [[f"{UI}/test_one.py"], [new.as_posix(), f"{UI}/test_two.py"]]


@pytest.mark.parametrize(
    "arguments",
    [
        ["--durations", "durations.json", UI],
        ["--shard", "0", "2", UI],
        ["--shard", "3", "2", UI],
        ["--shard", "1", "0", UI],
        ["--shard", "1", "2"],
        ["--shard", "1", "2", UI, SERVICE],
        ["--shard", "1", "2", f"{UI}/test_one.py::test_case"],
        ["--shard", "3", "3", UI],
    ],
)
def test_invalid_or_empty_shards_fail_without_running_tests(test_workspace, arguments) -> None:
    with pytest.raises(SystemExit) as error:
        main(arguments)
    assert error.value.code == 2
    assert test_workspace == []


@pytest.mark.parametrize("invalid", ["missing.py", "packages", f"{SERVICE}/missing.py"])
def test_invalid_selection_fails_before_starting_any_suite(test_workspace, invalid) -> None:
    with pytest.raises(SystemExit) as error:
        main([SERVICE, invalid])
    assert error.value.code == 2
    assert test_workspace == []


def test_failed_suite_preserves_exit_code_and_stops_later_packages(test_workspace, monkeypatch) -> None:
    def fail(command, *, check):
        test_workspace.append(command)
        return subprocess.CompletedProcess(command, 5)

    monkeypatch.setattr("scripts.run_python_tests.subprocess.run", fail)
    assert main([SERVICE, UI]) == 5
    assert len(test_workspace) == 1


def test_pytest_groups_by_file_and_preserves_explicit_cross_file_groups(tmp_path: Path) -> None:
    shutil.copy2(REPOSITORY_ROOT / "conftest.py", tmp_path / "conftest.py")
    with (tmp_path / "conftest.py").open("a") as config:
        config.write(
            "\nimport json\n"
            "def pytest_collection_finish(session):\n"
            "    groups = {item.nodeid: [mark.args[0] for mark in item.iter_markers('xdist_group')] "
            "for item in session.items}\n"
            "    Path('groups.json').write_text(json.dumps(groups))\n"
        )
    (tmp_path / "pytest.ini").write_text("[pytest]\nmarkers = xdist_group(name): worker group\n")
    for name in ("one", "two"):
        (tmp_path / f"test_{name}.py").write_text(
            "import pytest\n"
            "def test_default(): pass\n"
            "def test_same_file(): pass\n"
            "@pytest.mark.xdist_group('shared')\n"
            "def test_shared(): pass\n"
        )
    result = subprocess.run(
        [sys.executable, "-m", "pytest", "--collect-only", "-q"],
        cwd=tmp_path,
        env={**os.environ, "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1", "PYTEST_ADDOPTS": ""},
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    groups = json.loads((tmp_path / "groups.json").read_text())
    assert len(groups) == 6
    for name in ("one", "two"):
        assert groups[f"test_{name}.py::test_default"] == [f"test_{name}.py"]
        assert groups[f"test_{name}.py::test_same_file"] == [f"test_{name}.py"]
        assert groups[f"test_{name}.py::test_shared"] == ["shared"]


def test_examples_build_assets_once_before_server_tests_and_packaging() -> None:
    result = subprocess.run(
        ["make", "--dry-run", "examples-check-all"],
        cwd=REPOSITORY_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    output = result.stdout
    build = "npm --prefix examples/mcp-apps run build"
    assert output.count(build) == 1
    for command in (
        'uv sync --quiet --project "examples/mcp-apps" --locked',
        '(cd "examples/mcp-apps" && uv run --no-sync pytest)',
        '(cd "examples/mcp-apps" && rm -rf dist && uv build)',
    ):
        assert output.count(command) == 1
        assert output.index(build) < output.index(command)
    assert output.count('uv sync --quiet --project "examples/') == 5


def test_full_frontend_check_and_python_packaging_share_one_build() -> None:
    result = subprocess.run(
        ["make", "--dry-run", "frontend-check-all", "python-build"],
        cwd=REPOSITORY_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.count("pnpm --dir frontend --filter a13n-harness-ui-webui run build\n") == 1
    assert result.stdout.count("pnpm --dir frontend run check\n") == 1
    assert result.stdout.count("pnpm --dir frontend run test\n") == 1
    assert result.stdout.count("pnpm --dir frontend --filter a13n-ui run build\n") == 1
    assert result.stdout.count("pnpm --dir frontend --filter a13n-console run build\n") == 1
    assert result.stdout.count("pnpm --dir frontend install --frozen-lockfile\n") == 1
    assert "scripts/prepare-a13n-harness-ui-assets.py" in result.stdout
    assert "uv build --all-packages" in result.stdout


@pytest.mark.parametrize("component", ["a13n-logging", "a13n-service"])
def test_logging_and_service_build_targets_publish_only_their_own_package(component: str) -> None:
    result = subprocess.run(
        ["make", "--dry-run", f"{component}-python-build"],
        cwd=REPOSITORY_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    assert result.returncode == 0, result.stdout + result.stderr
    build_commands = [line for line in result.stdout.splitlines() if "uv build" in line]
    assert build_commands == [f"uv build --package {component} --out-dir dist"]


@pytest.mark.parametrize(
    "path,regenerates",
    [
        ("packages/a13n-service/tests/test_foundation.py", False),
        ("packages/a13n-harness/tests/test_agent.py", False),
        ("packages/a13n-harness-ui/a13n_harness_ui/app.py", False),
        ("packages/a13n-harness-ui/pyproject.toml", False),
        ("packages/a13n-harness/a13n_harness/builder.py", True),
        ("packages/a13n-envd-client/pyproject.toml", True),
        ("packages/a13n-stream-protocol/pyproject.toml", True),
        ("packages/a13n-logging/pyproject.toml", True),
        ("packages/a13n-service/a13n_service/app.py", True),
        ("packages/a13n-service/pyproject.toml", True),
        ("scripts/export-a13n-service-openapi.py", True),
        ("frontend/generation-cache.mjs", True),
        ("uv.lock", True),
    ],
)
def test_service_contract_hook_skips_package_tests_but_keeps_contract_inputs(path: str, regenerates: bool) -> None:
    config = yaml.safe_load((REPOSITORY_ROOT / ".pre-commit-config.yaml").read_text())
    hook = next(hook for repo in config["repos"] for hook in repo["hooks"] if hook["id"] == "service-contract-generate")
    selected = bool(re.search(hook["files"], path)) and not re.search(hook.get("exclude", "^$"), path)
    assert bool(selected) is regenerates


def test_makefile_exports_service_contract_without_ambient_settings() -> None:
    makefile = (REPOSITORY_ROOT / "Makefile").read_text()
    invocations = re.findall(r"^\t.*scripts/export-a13n-service-openapi\.py.*$", makefile, re.MULTILINE)
    assert len(invocations) >= 3
    assert all("--clean-env" in line.split() for line in invocations), invocations


@pytest.mark.parametrize(
    "targets,hygiene_sync_count,workspace_sync_count",
    [
        (["check"], 0, 1),
        (["check", "LINT_BASE=HEAD"], 1, 1),
        (["lint-hygiene", "LINT_BASE=HEAD"], 1, 0),
        (["-j4", "lint", "typecheck", "LINT_BASE=HEAD"], 1, 1),
    ],
)
def test_validation_shares_dependency_sync_across_checks(
    targets: list[str], hygiene_sync_count: int, workspace_sync_count: int
) -> None:
    result = subprocess.run(
        ["make", "--dry-run", *targets], cwd=REPOSITORY_ROOT, capture_output=True, text=True, check=True
    )
    hygiene_sync = "uv sync --quiet --locked\n"
    workspace_sync = "uv sync --quiet --locked --all-packages\n"
    assert result.stdout.count(hygiene_sync) == hygiene_sync_count
    assert result.stdout.count(workspace_sync) == workspace_sync_count
    if hygiene_sync_count and workspace_sync_count:
        assert result.stdout.index(hygiene_sync) < result.stdout.index(workspace_sync)
    if targets[0] == "check":
        assert result.stdout.count("pnpm --dir frontend install --frozen-lockfile\n") == 1
        assert "cargo clippy --workspace" in result.stdout
        assert "scripts/export-a13n-service-openapi.py --check --clean-env" in result.stdout
    if "LINT_BASE=HEAD" in targets:
        assert "uv lock --check" not in result.stdout.splitlines()
        assert 'git diff --name-only -z --no-renames --diff-filter=ACMRT "$LINT_BASE" HEAD' in result.stdout
        assert "--from-ref" not in result.stdout


@pytest.mark.skipif(os.name == "nt", reason="POSIX Make recipe fixture")
@pytest.mark.parametrize("kept", [None, "space and\nnewline.md"])
@pytest.mark.parametrize("pr_scope", [False, True])
def test_file_hooks_only_receive_existing_nonignored_files(tmp_path, monkeypatch, kept, pr_scope) -> None:
    shutil.copy2(REPOSITORY_ROOT / "Makefile", tmp_path)

    def git(*args: str) -> None:
        subprocess.run(
            ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", *args], cwd=tmp_path, check=True
        )

    git("init", "-q")
    (tmp_path / ".git/info/exclude").write_text("/Makefile\n/bin/\n/calls\n/ignored.md\n")
    deleted = tmp_path / "deleted.md"
    deleted.touch()
    files = [kept] if kept is not None else []
    if pr_scope:
        git("commit", "-qm", "base", "--allow-empty")
        if kept is not None:
            files.append("changed.json")
    for name in files:
        (tmp_path / name).touch()
    git("add", "--", deleted.name, *(files if pr_scope else []))
    if pr_scope:
        git("commit", "-qm", "change")
        (tmp_path / "outside.md").touch()
    deleted.unlink()
    (tmp_path / "ignored.md").touch()
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for tool in ("uv", "pnpm", "cargo"):
        command = bin_dir / tool
        command.write_text(
            f"#!{sys.executable}\n"
            "import json, sys\n"
            "with open('calls', 'a') as log:\n"
            f"    log.write(json.dumps([{tool!r}, *sys.argv[1:]]) + '\\n')\n"
        )
        command.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.delenv("LINT_BASE", raising=False)

    targets = ["lint-hygiene", "LINT_BASE=HEAD^"] if pr_scope else ["format", "lint-hygiene"]
    subprocess.run(["make", *targets], cwd=tmp_path, capture_output=True, text=True, check=True)

    calls = [json.loads(line) for line in (tmp_path / "calls").read_text().splitlines()]
    hooks = [call for call in calls if "pre-commit" in call]
    markdown = [call for call in calls if "mdformat" in call and "pre-commit" not in call]
    if kept is None:
        assert not hooks and not markdown
    else:
        assert len(hooks) == (6 if pr_scope else 10)
        assert all(call[call.index("--files") + 1 :] == sorted(files) for call in hooks)
        assert markdown == [["uv", "run", "--no-sync", "mdformat", "--check", "--number", kept]]


def test_automation_ci_covers_markdown_hook_configuration() -> None:
    workflow = yaml.safe_load((REPOSITORY_ROOT / ".github/workflows/ci-automation.yml").read_text())
    for event in ("pull_request", "push"):
        patterns = workflow[True][event]["paths"]
        for path in (".pre-commit-config.yaml", ".mdformat.toml"):
            assert any(Path(path).full_match(pattern) for pattern in patterns), (event, path)


@pytest.mark.parametrize("target", ["install", "format", "check", "check-all", "build", "clean"])
def test_root_targets_do_not_require_sdk_checkouts(tmp_path: Path, target: str) -> None:
    shutil.copy2(REPOSITORY_ROOT / "Makefile", tmp_path / "Makefile")
    result = subprocess.run(["make", "--dry-run", target], cwd=tmp_path, capture_output=True, text=True, check=False)
    assert result.returncode == 0, result.stdout + result.stderr
    assert "sdk/" not in result.stdout
    assert "sdk-" not in result.stdout
    assert "a13n-service-cli" not in result.stdout
    assert not (tmp_path / "sdk").exists()


def test_windows_shard_paths_match_portable_duration_keys(test_workspace, tmp_path, monkeypatch):
    files = [f"{UI}/test_one.py", f"{UI}/test_two.py"]
    monkeypatch.setattr(
        "scripts.run_python_tests.selected_files", lambda selections: {PureWindowsPath(path) for path in files}
    )
    durations = tmp_path / "durations.json"
    durations.write_text(json.dumps({files[0]: 20.0, files[1]: 2.0}))
    assert main(["--workers", "2", "--shard", "1", "2", "--durations", str(durations), UI]) == 0
    assert test_workspace[0][7:] == [files[0]]


@pytest.mark.skipif(os.name == "nt", reason="POSIX Make recipe fixture")
@pytest.mark.parametrize("marker", ["missing", "stale", "filtered", "current"])
def test_contract_recipe_installs_frontend_only_when_needed(tmp_path, monkeypatch, marker):
    shutil.copy2(REPOSITORY_ROOT / "Makefile", tmp_path)
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    for tool in ("uv", "pnpm"):
        command = bin_dir / tool
        command.write_text(f'#!/bin/sh\nprintf "%s\\n" "{tool} $*" >> calls\n')
        command.chmod(0o755)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    modules = tmp_path / "frontend/node_modules/.modules.yaml"
    modules.parent.mkdir(parents=True)
    lock = tmp_path / "frontend/pnpm-lock.yaml"
    lock.touch()
    os.utime(lock, (30, 30))
    if marker != "missing":
        modules.touch()
        timestamp = 20 if marker == "stale" else 40
        os.utime(modules, (timestamp, timestamp))
    for relative in (
        "frontend/apps/a13n-console/node_modules/openapi-typescript",
        "frontend/apps/a13n-console/node_modules/typescript",
        "frontend/node_modules/prettier",
    ):
        dependency = tmp_path / relative
        if marker == "filtered" and dependency.name == "openapi-typescript":
            continue
        installed = modules.parent / ".pnpm" / dependency.name
        installed.mkdir(parents=True)
        dependency.parent.mkdir(parents=True, exist_ok=True)
        dependency.symlink_to(installed, target_is_directory=True)

    subprocess.run(["make", "service-contract-generate"], cwd=tmp_path, check=True)
    calls = (tmp_path / "calls").read_text().splitlines()
    assert calls == [
        *(["pnpm --dir frontend install --frozen-lockfile"] if marker != "current" else []),
        "uv run --locked --package a13n-service python scripts/export-a13n-service-openapi.py --clean-env",
        "pnpm --dir frontend --filter a13n-console run generate",
    ]
