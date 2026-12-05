"""The deployment smoke run always removes its disposable stack and never passes credentials as arguments."""

import os
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from unittest.mock import Mock

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import deploy_smoke


@pytest.fixture(scope="module")
def _compose_smoke_results(
    request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory
) -> dict[str, list[tuple[list[str], str | None]]]:
    module_path = Path(__file__).resolve()
    sources = [
        item.callspec.params["image_source"]
        for item in request.session.items
        if Path(item.path).resolve() == module_path
        and item.originalname == "test_compose_smoke_uses_the_build_image_for_both_stacks"
    ]
    if not sources:
        return {}
    bin_dir = tmp_path_factory.mktemp("deploy-smoke-stub")
    python = bin_dir / "python3"
    python.write_text(
        "#!/bin/sh\n"
        'for arg in "$@"; do printf "%s|" "$arg"; done\n'
        'printf "\\t%s\\n" "${A13N_SERVICE_IMAGE-__UNSET__}"\n'
    )
    python.chmod(0o755)
    subprocess.run([str(python)], capture_output=True, check=False)

    base_env = {
        key: value
        for key, value in os.environ.items()
        if key not in {"MAKEFLAGS", "MFLAGS", "MAKEFILES", "A13N_SERVICE_IMAGE"}
    }
    base_env["PATH"] = f"{bin_dir}{os.pathsep}{os.environ['PATH']}"

    def _run_case(image_source: str) -> list[tuple[list[str], str | None]]:
        image = "a13n-service:local" if image_source == "default" else "a13n-service:smoke-test"
        env = dict(base_env)
        if image_source == "environment":
            env["A13N_SERVICE_IMAGE"] = image
        arguments = [f"A13N_SERVICE_IMAGE={image}"] if image_source == "make" else []
        result = subprocess.run(
            ["make", "--no-print-directory", "compose-smoke", *arguments],
            cwd=deploy_smoke.ROOT,
            env=env,
            capture_output=True,
            text=True,
            check=True,
            timeout=20,
        )
        parsed: list[tuple[list[str], str | None]] = []
        for line in result.stdout.splitlines():
            raw_args, raw_img = line.split("\t", 1)
            args = [arg for arg in raw_args.split("|") if arg]
            parsed.append((args, None if raw_img == "__UNSET__" else raw_img))
        return parsed

    with ThreadPoolExecutor(max_workers=len(sources)) as pool:
        futures = {source: pool.submit(_run_case, source) for source in sources}
        return {source: future.result() for source, future in futures.items()}


@pytest.mark.parametrize("image_source", ["default", "environment", "make"])
def test_compose_smoke_uses_the_build_image_for_both_stacks(_compose_smoke_results, image_source) -> None:
    image = "a13n-service:local" if image_source == "default" else "a13n-service:smoke-test"
    assert _compose_smoke_results[image_source] == [
        (["scripts/deploy_smoke.py", stack], image) for stack in ("compose", "quickstart")
    ]


@pytest.mark.parametrize("failing", [None, "restarted", "defaults_changed"])
def test_compose_smoke_checks_both_starts_and_always_removes_the_stack(monkeypatch, failing) -> None:
    commands: list[tuple[str, ...]] = []
    checks: list[tuple[str, bool]] = []

    def compose(*args: str, capture: bool = False) -> str:
        commands.append(args)
        return "digest  /app/var/encryption.key\n" if capture else ""

    def check(base_url: str, email: str, password: str, *, first_run: bool) -> deploy_smoke.Browser:
        checks.append((base_url, first_run))
        if failing == "restarted" and not first_run:
            raise RuntimeError("sign-in failed")
        provider = {"id": "envp_docker", "type": "docker", "config": {}, "created_by_id": None}
        template = {
            "id": "envt_recreated" if failing == "defaults_changed" and not first_run else "envt_linux",
            "provider_id": provider["id"],
            "created_by_id": None,
            "config": {
                "recipe": {
                    "image": "ghcr.io/converge-ai-labs/a13n-sandbox:dev",
                    "pull_policy": "if_missing",
                }
            },
        }
        browser = Mock(spec=deploy_smoke.Browser)
        browser.expect.side_effect = [{"items": [provider]}, {"items": [template]}]
        return browser

    monkeypatch.setattr(deploy_smoke, "compose", compose)
    monkeypatch.setattr(deploy_smoke, "check", check)
    # compose_smoke exports the port for docker compose; owning the variable here removes it after the test, so
    # later tests in this process do not load it as a Service setting.
    monkeypatch.setenv("A13N_PORT", "18123")
    if failing:
        error = RuntimeError if failing == "restarted" else AssertionError
        with pytest.raises(error):
            deploy_smoke.compose_smoke("18123")
        assert ("logs", "--no-color", "--tail", "200", "service") in commands
    else:
        deploy_smoke.compose_smoke("18123")
    assert checks == [("http://localhost:18123", True), ("http://127.0.0.1:18123", False)]
    assert commands[0] == ("up", "--detach", "--wait") and commands[-1] == ("down", "--volumes")
    assert ("restart", "service") in commands


def test_failed_expectations_report_the_error_but_not_the_request() -> None:
    browser = deploy_smoke.Browser("http://127.0.0.1:1")
    browser.request = lambda *_: (401, "application/json", {"error": {"code": "unauthenticated"}})  # type: ignore[method-assign]
    with pytest.raises(RuntimeError) as failure:
        browser.expect(200, "POST", "/api/v1/auth/login", {"email": "a@example.com", "password": "not-in-errors"})
    assert "unauthenticated" in str(failure.value) and "not-in-errors" not in str(failure.value)


@pytest.mark.parametrize("enabled", [False, True])
def test_kind_smoke_opt_in_uses_the_deployed_journey(monkeypatch, tmp_path, enabled):
    monkeypatch.setenv("K8S_ENVIRONMENTS", "1" if enabled else "0")
    monkeypatch.setattr(deploy_smoke, "state_directory", lambda: tmp_path)
    monkeypatch.setattr(deploy_smoke, "read_env", lambda _: {"EMAIL": "owner@example.com", "PASSWORD": "private"})
    check, run = Mock(), Mock()
    monkeypatch.setattr(deploy_smoke, "check", check)
    monkeypatch.setattr(deploy_smoke.subprocess, "run", run)
    deploy_smoke.kind_smoke()
    check.assert_called_once_with(deploy_smoke.CONSOLE_URL, "owner@example.com", "private", first_run=False)
    if enabled:
        run.assert_called_once_with(
            ["uv", "run", "--locked", "python", "-m", "e2e.service.deployed_kubernetes"],
            cwd=deploy_smoke.ROOT,
            check=True,
        )
    else:
        run.assert_not_called()


def test_native_journey_reuses_fixture_source_and_keeps_it_out_of_runtime_identity(monkeypatch):
    monkeypatch.syspath_prepend(str(deploy_smoke.ROOT))
    from e2e.service.deployed_kubernetes import fixture_manifests

    config, pod, service = fixture_manifests("a13n-service:current", "smoke-example")
    assert config["data"]["scripted_model.py"] == (deploy_smoke.ROOT / "dev/fixtures/scripted_model.py").read_text()
    assert pod["spec"]["automountServiceAccountToken"] is False
    assert pod["spec"]["containers"][0]["image"] == "a13n-service:current"
    assert service["spec"]["selector"] == pod["metadata"]["labels"]
    assert "nodePort" not in service["spec"]["ports"][0]
