"""Exercise local Make launchers without starting applications or infrastructure."""

from __future__ import annotations

import os
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

REPOSITORY_ROOT = Path(__file__).parents[2]
LAUNCHERS = [
    ("cli", "harness-ui", ["python", "-m", "dev.harness-ui.cli"]),
    ("harness-ui-smoke", "harness-ui", ["python", "-m", "dev.harness-ui.smoke"]),
    ("harness-dev", "harness", ["opentelemetry-instrument", "python", "dev/observation-demo/agent.py"]),
]


@pytest.fixture(scope="module")
def fake_bin_dir(tmp_path_factory: pytest.TempPathFactory) -> Path:
    bin_dir = tmp_path_factory.mktemp("make-dev-bin")
    uv = bin_dir / "uv"
    uv.write_text(
        "#!/bin/sh\n"
        "fail=0\n"
        'prev=""\n'
        'rec=""\n'
        'for a in "$@"; do\n'
        '    if [ "$prev" = "--env-file" ] && [ ! -f "$a" ]; then exit 99; fi\n'
        '    if [ -n "${FAIL_COMMAND:-}" ] && [ "$a" = "$FAIL_COMMAND" ]; then fail=37; fi\n'
        '    rec="${rec}\x1f${a}"\n'
        '    prev="$a"\n'
        "done\n"
        'printf \'%s\\n\' "$rec" >> "$UV_CALL_LOG"\n'
        'exit "$fail"\n'
    )
    uv.chmod(0o755)
    # The same recorder stands in for asset tooling, not the foreground server.
    for tool in ("pnpm", "npm", "python3"):
        (bin_dir / tool).symlink_to(uv)
    # Warm the single stub executable once before concurrent threads invoke symlinks.
    subprocess.run([str(uv)], env={**os.environ, "UV_CALL_LOG": str(bin_dir / ".warmup")}, check=False)
    return bin_dir


def _build_workspace(base: Path, fake_bin_dir: Path) -> tuple[Path, dict[str, str]]:
    workspace = (base / "workspace with spaces").resolve()
    workspace.mkdir()
    shutil.copy2(REPOSITORY_ROOT / "Makefile", workspace / "Makefile")
    for profile in ("harness", "harness-ui"):
        directory = workspace / "dev" / profile
        directory.mkdir(parents=True)
        (directory / ".env.example").write_text(f"PROFILE={profile}\n")
    (workspace / "frontend").mkdir()
    for name in ("package.json", "pnpm-lock.yaml", "pnpm-workspace.yaml"):
        (workspace / "frontend" / name).touch()
    env = {
        key: value
        for key, value in os.environ.items()
        if key not in {"MAKEFLAGS", "MFLAGS", "MAKEFILES", "FAIL_COMMAND", "HARNESS_ENV", "HARNESS_UI_ENV"}
    }
    env["PATH"] = f"{fake_bin_dir}{os.pathsep}{os.environ['PATH']}"
    env["UV_CALL_LOG"] = str(workspace / "uv-calls.log")
    return workspace, env


def run_make(workspace: Path, *args: str, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["make", "--no-print-directory", *args],
        cwd=workspace,
        env=env,
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )


def uv_calls(workspace: Path) -> list[list[str]]:
    log = workspace / "uv-calls.log"
    return [line.split("\x1f")[1:] for line in log.read_text().splitlines()] if log.exists() else []


def _run_make_scenario(
    name: str, params: dict[str, Any], base: Path, fake_bin_dir: Path
) -> tuple[Path, subprocess.CompletedProcess[str]]:
    workspace, env = _build_workspace(base, fake_bin_dir)

    if name == "test_service_make_targets_use_stdlib_bootstrap_without_implicit_uv_sync":
        return workspace, run_make(workspace, params["target"], env=env)
    if name == "test_launcher_initializes_environment_before_running":
        return workspace, run_make(workspace, params["target"], env=env)
    if name == "test_env_init_preserves_existing_files_even_with_newer_templates":
        for profile in ("harness", "harness-ui"):
            env_file = workspace / "dev" / profile / ".env"
            env_file.write_text("PRIVATE_SETTING=keep-me\n")
            os.utime(env_file, ns=(1, 1))
        return workspace, run_make(workspace, "env-init", env=env)
    if name == "test_env_init_prepares_both_profiles_without_starting_anything":
        return workspace, run_make(workspace, "env-init", env=env)
    if name == "test_custom_path_with_spaces_uses_only_its_own_file_or_template":
        env_file = workspace / "custom profile.env"
        source = env_file if params["existing"] else Path(f"{env_file}.example")
        source.write_text("CUSTOM=yes\n")
        return workspace, run_make(workspace, params["target"], f"{params['variable']}={env_file}", env=env)
    if name == "test_missing_custom_file_and_template_fail_before_launch":
        return workspace, run_make(workspace, "cli", "HARNESS_UI_ENV=missing.env", env=env)
    if name == "test_parallel_ui_launchers_share_environment_initialization":
        return workspace, run_make(workspace, "-j2", "cli", "harness-ui-smoke", env=env)
    if name == "test_help_and_dry_run_have_no_side_effects":
        return workspace, run_make(workspace, *params["args"], env=env)
    if name == "test_ui_launchers_forward_arguments":
        return workspace, run_make(
            workspace, params["target"], 'CLI_ARGS=--config "config with spaces.yaml" webui', env=env
        )
    if name == "test_cli_forwards_explicit_path_overrides_to_development_launcher":
        return workspace, run_make(
            workspace, "cli", 'CLI_ARGS=--config "custom config.yaml" --data-root "custom data" webui', env=env
        )
    if name == "test_webui_builds_assets_then_launches_without_authentication_override":
        return workspace, run_make(
            workspace,
            "webui",
            'CLI_ARGS=--config "custom config.yaml"',
            f"WEBUI_ARGS={' '.join(params['options'])}",
            env=env,
        )
    if name == "test_webui_asset_failure_prevents_server_start":
        return workspace, run_make(workspace, "webui", env={**env, "FAIL_COMMAND": "build"})
    if name == "test_landing_skips_development_environment_and_path_overrides":
        return workspace, run_make(
            workspace,
            f"{params['interface']}-landing",
            "HARNESS_UI_ENV=missing.env",
            "CLI_ARGS=--config daily.yaml --data-root daily-data",
            "WEBUI_ARGS=--port 9000 --no-share-computer",
            env=env,
        )
    if name == "test_webui_landing_asset_failure_prevents_launch":
        return workspace, run_make(workspace, "webui-landing", env={**env, "FAIL_COMMAND": "build"})
    if name == "test_harness_launcher_forwards_scenario_and_propagates_failure":
        return workspace, run_make(
            workspace, "harness-dev", "HARNESS_ARGS=summary", env={**env, "FAIL_COMMAND": "summary"}
        )
    if name == "test_examples_smoke_stops_when_first_agent_app_run_fails":
        for example in ("agent-app", "environment-provider", "plugins"):
            (workspace / "examples" / example).mkdir(parents=True)
        return workspace, run_make(workspace, "examples-smoke", env={**env, "FAIL_COMMAND": "first turn"})
    if name == "test_database_targets_require_setup_configuration":
        return workspace, run_make(workspace, params["target"], env=env)
    if name == "test_database_targets_use_generated_config_or_explicit_override":
        target, override = params["target"], params["override"]
        config = "custom config.toml" if override else "var/dev/service.toml"
        path = workspace / config
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("[database]\n")
        arguments = [target, f"SERVICE_CONFIG={config}"] if override else [target]
        return workspace, run_make(workspace, *arguments, env=env)

    raise AssertionError(f"Unexpected make scenario: {name}")


@pytest.fixture(scope="module")
def _make_scenarios(
    request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory, fake_bin_dir: Path
) -> dict[str, tuple[Path, subprocess.CompletedProcess[str]]]:
    module_path = Path(__file__).resolve()
    root = tmp_path_factory.mktemp("make-dev-runs")
    tasks: list[tuple[str, str, dict[str, Any], Path]] = []
    for idx, item in enumerate(request.session.items):
        if (
            Path(item.path).resolve() != module_path
            or item.originalname == "test_cli_configuration_and_data_are_git_ignored"
        ):
            continue
        callspec = getattr(item, "callspec", None)
        params = dict(callspec.params) if callspec is not None else {}
        base = root / f"case-{idx}"
        base.mkdir()
        tasks.append((item.nodeid, item.originalname, params, base))
    if not tasks:
        return {}
    with ThreadPoolExecutor(max_workers=min(6, len(tasks))) as pool:
        futures = {
            nodeid: pool.submit(_run_make_scenario, name, params, base, fake_bin_dir)
            for nodeid, name, params, base in tasks
        }
        return {nodeid: future.result() for nodeid, future in futures.items()}


@pytest.fixture
def make_run(
    request: pytest.FixtureRequest, _make_scenarios: dict[str, tuple[Path, subprocess.CompletedProcess[str]]]
) -> tuple[Path, subprocess.CompletedProcess[str]]:
    return _make_scenarios[request.node.nodeid]


@pytest.mark.parametrize(
    ("target", "command"),
    [
        ("dev", "dev"),
        ("service-dev", "service-dev"),
        ("setup", "setup"),
        ("dev-down", "down"),
        ("dev-status", "status"),
    ],
)
def test_service_make_targets_use_stdlib_bootstrap_without_implicit_uv_sync(make_run, target, command) -> None:
    workspace, result = make_run
    assert result.returncode == 0, result.stdout + result.stderr
    calls = uv_calls(workspace)
    assert len(calls) == 1
    assert calls[0][:2] == ["-m", "dev.service"]
    assert calls[0][-1] == command
    assert "run" not in calls[0] and "--all-packages" not in calls[0]


@pytest.mark.parametrize(("target", "profile", "command"), LAUNCHERS)
def test_launcher_initializes_environment_before_running(make_run, target, profile, command) -> None:
    workspace, result = make_run
    assert result.returncode == 0, result.stdout + result.stderr
    env_file = workspace / "dev" / profile / ".env"
    assert env_file.read_bytes() == Path(f"{env_file}.example").read_bytes()
    assert "Initialized" in result.stdout
    assert uv_calls(workspace) == [["run", "--locked", "--env-file", f"dev/{profile}/.env", *command]]


def test_env_init_preserves_existing_files_even_with_newer_templates(make_run) -> None:
    workspace, result = make_run
    files = [workspace / "dev" / profile / ".env" for profile in ("harness", "harness-ui")]
    assert result.returncode == 0, result.stdout + result.stderr
    assert "Initialized" not in result.stdout
    for env_file in files:
        assert env_file.read_text() == "PRIVATE_SETTING=keep-me\n"
        assert env_file.stat().st_mtime_ns == 1
    assert uv_calls(workspace) == []


def test_env_init_prepares_both_profiles_without_starting_anything(make_run) -> None:
    workspace, result = make_run
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.count("Initialized") == 2
    assert (workspace / "dev/harness/.env").is_file()
    assert (workspace / "dev/harness-ui/.env").is_file()
    assert uv_calls(workspace) == []


@pytest.mark.parametrize(("target", "variable"), [("cli", "HARNESS_UI_ENV"), ("harness-dev", "HARNESS_ENV")])
@pytest.mark.parametrize("existing", [False, True])
def test_custom_path_with_spaces_uses_only_its_own_file_or_template(make_run, target, variable, existing) -> None:
    workspace, result = make_run
    env_file = workspace / "custom profile.env"
    assert result.returncode == 0, result.stdout + result.stderr
    assert env_file.read_text() == "CUSTOM=yes\n"
    assert uv_calls(workspace)[0][3] == str(env_file)
    assert not (workspace / "dev/harness/.env").exists()
    assert not (workspace / "dev/harness-ui/.env").exists()


def test_missing_custom_file_and_template_fail_before_launch(make_run) -> None:
    workspace, result = make_run
    assert result.returncode != 0
    assert "Missing environment file: missing.env" in result.stderr
    assert "missing.env.example" in result.stderr
    assert not (workspace / "missing.env").exists()
    assert uv_calls(workspace) == []


def test_parallel_ui_launchers_share_environment_initialization(make_run) -> None:
    workspace, result = make_run
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.count("Initialized") == 1
    assert len(uv_calls(workspace)) == 2


@pytest.mark.parametrize("args", [(), ("help",), ("--dry-run", "env-init", "cli", "harness-dev")])
def test_help_and_dry_run_have_no_side_effects(make_run, args) -> None:
    workspace, result = make_run
    assert result.returncode == 0, result.stdout + result.stderr
    assert not (workspace / "dev/harness/.env").exists()
    assert not (workspace / "dev/harness-ui/.env").exists()
    assert uv_calls(workspace) == []
    if not args or args == ("help",):
        assert "Common workflows:" in result.stdout
        assert "CLI_ARGS" in result.stdout
        assert "All targets:" in result.stdout


@pytest.mark.parametrize("target", ["cli", "a13n-harness-ui"])
def test_ui_launchers_forward_arguments(make_run, target) -> None:
    workspace, result = make_run
    assert result.returncode == 0, result.stdout + result.stderr
    assert uv_calls(workspace)[-1][-3:] == ["--config", "config with spaces.yaml", "webui"]
    if target == "a13n-harness-ui":
        assert "--no-update-check" in uv_calls(workspace)[-1]
        assert "--env-file" not in uv_calls(workspace)[-1]
        assert "--data-root" not in uv_calls(workspace)[-1]
        assert not (workspace / "dev/harness-ui/.env").exists()


def test_cli_forwards_explicit_path_overrides_to_development_launcher(make_run) -> None:
    workspace, result = make_run
    assert result.returncode == 0, result.stdout + result.stderr
    assert uv_calls(workspace)[-1][-5:] == [
        "--config",
        "custom config.yaml",
        "--data-root",
        "custom data",
        "webui",
    ]


@pytest.mark.parametrize("options", [[], ["--port", "9000", "--no-share-computer"]])
def test_webui_builds_assets_then_launches_without_authentication_override(make_run, options) -> None:
    workspace, result = make_run
    assert result.returncode == 0, result.stdout + result.stderr
    calls = uv_calls(workspace)
    build = next(i for i, call in enumerate(calls) if "build" in call)
    prepare = next(i for i, call in enumerate(calls) if "scripts/prepare-a13n-harness-ui-assets.py" in call)
    assert build < prepare < len(calls) - 1
    assert calls[-1] == [
        "run",
        "--locked",
        "--env-file",
        "dev/harness-ui/.env",
        "python",
        "-m",
        "dev.harness-ui.cli",
        "--config",
        "custom config.yaml",
        "webui",
        *options,
    ]
    assert "--apikey" not in calls[-1] and "--dangerous-skip-permissions" not in calls[-1]


def test_webui_asset_failure_prevents_server_start(make_run) -> None:
    workspace, result = make_run
    assert result.returncode != 0
    assert not any("dev.harness-ui.cli" in call for call in uv_calls(workspace))


@pytest.mark.parametrize("interface", ["cli", "webui"])
def test_landing_skips_development_environment_and_path_overrides(make_run, interface) -> None:
    workspace, result = make_run
    assert result.returncode == 0, result.stdout + result.stderr
    calls = uv_calls(workspace)
    assert calls[-1] == [
        "run",
        "--locked",
        "python",
        "-m",
        "dev.harness-ui.landing",
        interface,
        *(["--port", "9000", "--no-share-computer"] if interface == "webui" else []),
    ]
    assert not (workspace / "dev/harness-ui/.env").exists()
    if interface == "webui":
        build = next(i for i, call in enumerate(calls) if "build" in call)
        prepare = next(i for i, call in enumerate(calls) if "scripts/prepare-a13n-harness-ui-assets.py" in call)
        assert build < prepare < len(calls) - 1
    else:
        assert len(calls) == 1


def test_webui_landing_asset_failure_prevents_launch(make_run) -> None:
    workspace, result = make_run
    assert result.returncode != 0
    assert not any("dev.harness-ui.landing" in call for call in uv_calls(workspace))


def test_cli_configuration_and_data_are_git_ignored() -> None:
    paths = [
        "var/harness-ui/a13n-harness-ui.yaml",
        "var/harness-ui/models/local.yaml",
        "var/harness-ui/data/objects/example.json.zst",
    ]
    result = subprocess.run(
        ["git", "check-ignore", "--no-index", *paths],
        cwd=REPOSITORY_ROOT,
        capture_output=True,
        text=True,
        check=False,
        timeout=20,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines() == paths


def test_harness_launcher_forwards_scenario_and_propagates_failure(make_run) -> None:
    workspace, result = make_run
    assert result.returncode != 0
    assert "Error 37" in result.stderr
    assert uv_calls(workspace)[-1][-1] == "summary"


def test_examples_smoke_stops_when_first_agent_app_run_fails(make_run) -> None:
    workspace, result = make_run
    assert result.returncode != 0
    assert "Error 37" in result.stderr
    calls = uv_calls(workspace)
    assert "first turn" in calls[-1]
    assert not any("turn after restart" in call for call in calls)


@pytest.mark.parametrize("target", ["db-upgrade", "db-check"])
def test_database_targets_require_setup_configuration(make_run, target: str) -> None:
    workspace, result = make_run
    assert result.returncode != 0
    assert "Run make setup first" in result.stderr
    assert not uv_calls(workspace)


@pytest.mark.parametrize("target", ["db-upgrade", "db-check"])
@pytest.mark.parametrize("override", [False, True])
def test_database_targets_use_generated_config_or_explicit_override(make_run, target: str, override: bool) -> None:
    workspace, result = make_run
    config = "custom config.toml" if override else "var/dev/service.toml"
    assert result.returncode == 0, result.stdout + result.stderr
    migrations = [call for call in uv_calls(workspace) if "migrate" in call]
    assert len(migrations) == 1
    call = migrations[0]
    assert call[call.index("--config") + 1] == config
    assert ("--check" in call) == (target == "db-check")
