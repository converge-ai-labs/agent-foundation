from __future__ import annotations

import functools
import importlib.metadata
import json
import os
import shlex
import shutil
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[2]


@functools.cache
def _load_yaml(relative_path: str) -> dict:
    return yaml.safe_load((ROOT / relative_path).read_text())


@functools.cache
def _load_filters(workflow_rel: str) -> dict[str, list[str]]:
    workflow = _load_yaml(workflow_rel)
    step = next(step for step in workflow["jobs"]["changes"]["steps"] if step.get("id") == "filter")
    return yaml.safe_load(step["with"]["filters"])


def _image_workflow_matches(workflow: dict, paths: list[str], event: str) -> bool:
    def selected(path: str) -> bool:
        include = False
        for pattern in workflow[True][event]["paths"]:
            if Path(path).full_match(pattern.removeprefix("!")):
                include = not pattern.startswith("!")
        return include

    return any(selected(path) for path in paths)


def _frontend_image_matches(workflow: dict, paths: list[str]) -> bool:
    step = next(step for step in workflow["jobs"]["changes"]["steps"] if step.get("id") == "frontend-image")
    assert step["with"]["predicate-quantifier"] == "every"
    patterns = yaml.safe_load(step["with"]["filters"])["service"]

    def satisfies(path: str, pattern: str) -> bool:
        excluded = pattern.startswith("!")
        prefix, values = pattern.removeprefix("!").split("{", 1)
        choices, suffix = values.split("}", 1)
        return any(Path(path).full_match(prefix + choice + suffix) for choice in choices.split(",")) != excluded

    return any(all(satisfies(path, pattern) for pattern in patterns) for path in paths)


@functools.lru_cache(maxsize=1)
def _has_docker_compose() -> bool:
    if shutil.which("docker") is None:
        return False
    version = subprocess.run(["docker", "compose", "version"], capture_output=True, text=True, check=False)
    return version.returncode == 0


@pytest.fixture(scope="module")
def _shared_image_stubs(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    """Use one dispatcher executable symlinked under each command name to avoid repeated macOS exec scans."""
    root = tmp_path_factory.mktemp("image-workflow-stubs")
    dispatcher = root / "_dispatch"
    dispatcher.write_text(
        "#!/bin/sh\n"
        'case "${MOCK_STUB_MODE:-}" in\n'
        "  manifest)\n"
        '    echo "$*" > "$MOCK_DOCKER_OUT"\n'
        '    exit "${MOCK_DOCKER_EXIT:-0}"\n'
        "    ;;\n"
        "  init)\n"
        '    echo "$3" >> "$MOCK_INIT_CALLS"\n'
        '    if [ "$3" = migrate ]; then exit "${MOCK_MIGRATION_STATUS:-0}"; fi\n'
        "    read -r password\n"
        '    [ "$password" = local-public-password-123 ] || exit 99\n'
        '    exit "${MOCK_BOOTSTRAP_STATUS:-0}"\n'
        "    ;;\n"
        "  digest)\n"
        '    echo "$4" >> images\n'
        "    echo sha256:same\n"
        "    ;;\n"
        "  compose_check)\n"
        '    printf "%s\\n" "$*" > "$2.args"\n'
        "    sleep 0.01\n"
        '    touch "$2.finished"\n'
        '    if [ "$FAILED" = "$2" ] || [ "$FAILED" = both ]; then exit 1; fi\n'
        "    ;;\n"
        "  *)\n"
        '    echo "Unknown MOCK_STUB_MODE: ${MOCK_STUB_MODE:-}" >&2\n'
        "    exit 2\n"
        "    ;;\n"
        "esac\n"
    )
    dispatcher.chmod(0o755)

    bins: dict[str, Path] = {}
    for key, command_name in (
        ("manifest", "docker"),
        ("init", "a13n-service"),
        ("digest", "docker"),
        ("compose_check", "python3"),
    ):
        bin_dir = root / f"{key}-bin"
        bin_dir.mkdir()
        (bin_dir / command_name).symlink_to(dispatcher)
        bins[key] = bin_dir

    # Warm the single dispatcher executable once before concurrent threads invoke symlinks to it.
    subprocess.run([str(dispatcher)], env={**os.environ, "MOCK_STUB_MODE": ""}, capture_output=True, check=False)
    return bins


_PARALLEL_SHELL_TESTS = frozenset(
    {
        "test_compose_renders_default_and_complete_docker_overrides",
        "test_development_images_publish_only_variant_dev_tags_without_smoke_or_sha_tags",
        "test_development_sandbox_publication_requires_both_binary_builds",
        "test_all_release_image_tags_follow_one_channel_policy",
        "test_service_release_requires_its_reviewed_sandbox",
        "test_quickstart_initializer_propagates_failures",
        "test_sandbox_release_checks_each_variant_digest",
        "test_parallel_compose_checks_wait_for_both_and_propagate_failures",
    }
)


@pytest.fixture(scope="module")
def _shell_test_results(
    request: pytest.FixtureRequest,
    tmp_path_factory: pytest.TempPathFactory,
    _shared_image_stubs: dict[str, Path],
) -> dict[str, object]:
    """Run all selected independent shell/docker workflow cases concurrently."""
    module_path = Path(__file__).resolve()
    base_dir = tmp_path_factory.mktemp("image-workflow-runs")
    has_compose: bool | None = None

    images_wf = _load_yaml(".github/workflows/images.yml")
    images_matrix_script = next(
        step["run"] for step in images_wf["jobs"]["changes"]["steps"] if step.get("id") == "matrix"
    )
    images_gate_script = next(
        step["run"]
        for step in images_wf["jobs"]["publish"]["steps"]
        if step["name"] == "Require successful sandbox binaries"
    )
    release_tag_scripts = {
        comp: next(
            step["run"]
            for step in _load_yaml(f".github/workflows/release-{comp}.yml")["jobs"]["publish-image"]["steps"]
            if step["name"] == "Resolve image tags"
        )
        for comp in ("a13n-service", "a13n-envd")
    }
    service_release_gate = next(
        step["run"]
        for step in _load_yaml(".github/workflows/release-a13n-service.yml")["jobs"]["build-python"]["steps"]
        if step["name"] == "Verify reviewed sandbox release is published"
    )
    quickstart_init_cmd = _load_yaml("deploy/docker/compose/a13n-service-quickstart.yaml")["services"]["init"][
        "command"
    ]
    sandbox_digest_script = next(
        step["run"]
        for step in _load_yaml(".github/workflows/release-a13n-envd.yml")["jobs"]["publish-image"]["steps"]
        if step["name"] == "Verify published image tags"
    )
    parallel_compose_script = next(
        step["run"]
        for step in _load_yaml(".github/workflows/ci-containers.yml")["jobs"]["containers"]["steps"]
        if step["name"] == "Check independent Compose stacks concurrently"
    )

    def _run_task(name: str, params: dict, work: Path) -> object:
        if name == "test_compose_renders_default_and_complete_docker_overrides":
            legacy_image, pull_policy = params["legacy_image"], params["pull_policy"]
            environment = {key: value for key, value in os.environ.items() if not key.startswith(("A13N_", "COMPOSE_"))}
            if legacy_image is not None:
                environment["A13N_DOCKER_ENVIRONMENT_IMAGE"] = legacy_image
            env_file = work / ".env"
            env_file.write_text("")
            command = [
                "docker",
                "compose",
                "--env-file",
                str(env_file),
                "-f",
                str(ROOT / "deploy/docker/compose/a13n-service.yaml"),
            ]
            if pull_policy is not None:
                expected = {"enabled": True, "image": "a13n-sandbox:local", "pull_policy": pull_policy}
                override = work / "compose.local.yaml"
                override.write_text(
                    yaml.safe_dump(
                        {
                            "services": {
                                "service": {"environment": {"A13N_PROVISIONING__DOCKER": json.dumps(expected)}}
                            },
                        }
                    )
                )
                command.extend(["-f", str(override)])
            result = subprocess.run(
                [*command, "config", "--format", "json"],
                cwd=work,
                env=environment,
                capture_output=True,
                text=True,
                check=True,
                timeout=30,
            )
            return json.loads(result.stdout)["services"]["service"]["environment"]["A13N_PROVISIONING__DOCKER"]

        if name == "test_development_images_publish_only_variant_dev_tags_without_smoke_or_sha_tags":
            output = work / "output"
            env = {
                **os.environ,
                "GITHUB_OUTPUT": str(output),
                "GITHUB_EVENT_NAME": params["event"],
                "A13N_SERVICE_CHANGED": params["service_changed"],
                "BROWSER_CHANGED": params["browser_changed"],
                "SANDBOX_CHANGED": params["sandbox_changed"],
            }
            subprocess.run(["bash", "-eu", "-c", images_matrix_script], env=env, check=True)
            return json.loads(output.read_text().removeprefix("images="))

        if name == "test_development_sandbox_publication_requires_both_binary_builds":
            env = {**os.environ, "BINARY_BUILD_RESULT": params["result"]}
            return subprocess.run(["bash", "-eu", "-c", images_gate_script], env=env, check=False)

        if name == "test_all_release_image_tags_follow_one_channel_policy":
            component = params["component"]
            variant = params["variant"]
            envd_variant = params["envd_variant"]
            version = params["version"]
            output = work / "output"
            image_name = "a13n-browser" if variant == "browser" else component
            image = f"ghcr.io/example/{image_name}"
            env = {
                **os.environ,
                "IMAGE_NAME": image_name,
                "IMAGE": image,
                "VERSION": version,
                "VARIANT": variant,
                "ENVD_VARIANT": envd_variant,
                "GITHUB_OUTPUT": str(output),
            }
            subprocess.run(["bash", "-eu", "-c", release_tag_scripts[component]], env=env, check=True)
            return [line for line in output.read_text().splitlines() if line.startswith(image)]

        if name == "test_service_release_requires_its_reviewed_sandbox":
            output = work / "image"
            env = {
                **os.environ,
                "MOCK_STUB_MODE": "manifest",
                "MOCK_DOCKER_OUT": str(output),
                "MOCK_DOCKER_EXIT": "0" if params["available"] else "1",
                "PATH": f"{_shared_image_stubs['manifest']}{os.pathsep}{os.environ['PATH']}",
            }
            result = subprocess.run(
                ["bash", "-eu", "-c", service_release_gate],
                cwd=ROOT,
                env=env,
                capture_output=True,
                text=True,
            )
            return result, output.read_text().strip()

        if name == "test_quickstart_initializer_propagates_failures":
            calls = work / "calls"
            env = {
                **os.environ,
                "MOCK_STUB_MODE": "init",
                "MOCK_INIT_CALLS": str(calls),
                "MOCK_MIGRATION_STATUS": str(params["migration_status"]),
                "MOCK_BOOTSTRAP_STATUS": str(params["bootstrap_status"]),
                "PATH": f"{_shared_image_stubs['init']}:/usr/bin:/bin",
            }
            result = subprocess.run(
                [*quickstart_init_cmd[:2], quickstart_init_cmd[2].replace("$$", "$")],
                env=env,
                check=False,
            )
            return result, calls.read_text().splitlines()

        if name == "test_sandbox_release_checks_each_variant_digest":
            env = {
                **os.environ,
                "MOCK_STUB_MODE": "digest",
                "PATH": f"{_shared_image_stubs['digest']}{os.pathsep}{os.environ['PATH']}",
                "IMAGE": "example/sandbox",
                "VERSION": params["version"],
                "VARIANT": params["variant"],
                "ENVD_VARIANT": "default",
            }
            subprocess.run(["bash", "-eu", "-c", sandbox_digest_script], cwd=work, env=env, check=True)
            return (work / "images").read_text().splitlines()

        if name == "test_parallel_compose_checks_wait_for_both_and_propagate_failures":
            env = {
                **os.environ,
                "MOCK_STUB_MODE": "compose_check",
                "PATH": f"{_shared_image_stubs['compose_check']}{os.pathsep}{os.environ['PATH']}",
                "FAILED": params["failed"],
            }
            result = subprocess.run(["bash", "-e", "-o", "pipefail", "-c", parallel_compose_script], cwd=work, env=env)
            return result, work

        raise AssertionError(f"Unexpected task: {name}")

    tasks: list[tuple[str, str, dict, Path]] = []
    for idx, item in enumerate(request.session.items):
        if Path(item.path).resolve() != module_path or item.originalname not in _PARALLEL_SHELL_TESTS:
            continue
        if item.originalname == "test_compose_renders_default_and_complete_docker_overrides":
            if has_compose is None:
                has_compose = _has_docker_compose()
            if not has_compose:
                continue
        callspec = getattr(item, "callspec", None)
        params = dict(callspec.params) if callspec is not None else {}
        work = base_dir / f"case-{idx}"
        work.mkdir()
        tasks.append((item.nodeid, item.originalname, params, work))

    if not tasks:
        return {}
    with ThreadPoolExecutor(max_workers=min(12, len(tasks))) as pool:
        futures = {nodeid: pool.submit(_run_task, name, params, work) for nodeid, name, params, work in tasks}
        return {nodeid: future.result() for nodeid, future in futures.items()}


@pytest.mark.parametrize(
    ("legacy_image", "pull_policy"),
    [
        (None, None),
        ("", None),
        ("a13n-sandbox:ignored", None),
        ("a13n-sandbox:ignored", "if_missing"),
        ("a13n-sandbox:ignored", "never"),
    ],
)
def test_compose_renders_default_and_complete_docker_overrides(
    request: pytest.FixtureRequest, _shell_test_results: dict[str, object], legacy_image, pull_policy
) -> None:
    if not _has_docker_compose():
        pytest.skip("Docker Compose is not installed")
    expected = (
        {"enabled": True}
        if pull_policy is None
        else {"enabled": True, "image": "a13n-sandbox:local", "pull_policy": pull_policy}
    )
    rendered = _shell_test_results[request.node.nodeid]
    assert isinstance(rendered, str)
    assert json.loads(rendered) == expected


@pytest.mark.parametrize(
    "event,service_changed,browser_changed,sandbox_changed,expected",
    [
        ("workflow_dispatch", "false", "false", "false", {"a13n-service", "a13n-browser", "a13n-sandbox"}),
        ("push", "true", "false", "false", {"a13n-service"}),
        ("push", "false", "true", "false", {"a13n-browser"}),
        ("push", "false", "false", "true", {"a13n-sandbox"}),
        ("push", "true", "true", "true", {"a13n-service", "a13n-browser", "a13n-sandbox"}),
        ("push", "false", "false", "false", set()),
    ],
)
def test_development_images_publish_only_variant_dev_tags_without_smoke_or_sha_tags(
    request: pytest.FixtureRequest,
    _shell_test_results: dict[str, object],
    event,
    service_changed,
    browser_changed,
    sandbox_changed,
    expected,
) -> None:
    workflow = _load_yaml(".github/workflows/images.yml")
    assert workflow[True]["push"]["branches"] == ["main"]
    # Incremental matrices must not cancel or drop another component's publication.
    assert workflow["concurrency"]["cancel-in-progress"] is False
    assert workflow["concurrency"]["queue"] == "max"
    assert workflow["jobs"]["changes"]["if"] == "github.ref == 'refs/heads/main'"
    steps = workflow["jobs"]["publish"]["steps"]
    metadata = next(step for step in steps if step.get("id") == "meta")
    assert metadata["with"]["tags"].strip() == "type=raw,value=${{ matrix.tag }}"
    build = next(step for step in steps if step.get("uses", "").startswith("docker/build-push-action"))
    assert build["with"]["push"] is True
    assert "BUILD_REVISION=${{ github.sha }}" in build["with"]["build-args"]
    assert "Smoke-check" not in str(steps)
    images = _shell_test_results[request.node.nodeid]
    assert isinstance(images, list)
    assert {image["name"] for image in images} == expected
    assert all(image["platforms"] == "linux/amd64,linux/arm64" for image in images)
    sandbox = [image for image in images if image["name"] == "a13n-sandbox"]
    assert {(image["variant"], image["tag"]) for image in sandbox} == (
        {
            ("standard", "dev"),
            ("slim", "dev-slim"),
            ("desktop", "dev-desktop"),
            ("standard", "dev-vm"),
            ("slim", "dev-slim-vm"),
            ("desktop", "dev-desktop-vm"),
        }
        if "a13n-sandbox" in expected
        else set()
    )
    assert all(image["tag"] == "dev" for image in images if image["name"] in {"a13n-service", "a13n-browser"})
    assert "SANDBOX_VARIANT={0}" in build["with"]["build-args"]
    assert "matrix.tag" in build["with"]["cache-to"]


@pytest.mark.parametrize("result", ["success", "failure", "skipped", "cancelled"])
def test_development_sandbox_publication_requires_both_binary_builds(
    request: pytest.FixtureRequest, _shell_test_results: dict[str, object], result
) -> None:
    completed = _shell_test_results[request.node.nodeid]
    assert isinstance(completed, subprocess.CompletedProcess)
    assert (completed.returncode == 0) is (result == "success")


@pytest.mark.parametrize(
    "component,variant",
    [
        ("a13n-service", "standard"),
        ("a13n-service", "browser"),
        ("a13n-envd", "standard"),
        ("a13n-envd", "slim"),
        ("a13n-envd", "desktop"),
    ],
)
@pytest.mark.parametrize("envd_variant", ["default", "vm"])
@pytest.mark.parametrize("version", ["1.2.3", "1.2.3-rc.2"])
def test_all_release_image_tags_follow_one_channel_policy(
    request: pytest.FixtureRequest, _shell_test_results: dict[str, object], component, variant, envd_variant, version
) -> None:
    image_name = "a13n-browser" if variant == "browser" else component
    image = f"ghcr.io/example/{image_name}"
    tags = _shell_test_results[request.node.nodeid]
    suffix = f"-{variant}" if variant not in {"standard", "browser"} else ""
    stable = variant if variant != "standard" else "latest"
    if component == "a13n-envd" and envd_variant == "vm":
        suffix += "-vm"
        stable = "vm" if variant == "standard" else f"{variant}-vm"
    expected = [f"{image}:{version}{suffix}"]
    if "-rc." not in version and variant != "browser":
        expected.append(f"{image}:{stable}")
    assert tags == expected


@pytest.mark.parametrize("component", ["a13n-service"])
@pytest.mark.parametrize(
    "tag,installed,accepted",
    [
        ("1.2.3", "1.2.3", True),
        ("1.2.3-rc.2", "1.2.3rc2", True),
        ("1.2.3", "0.0.0", False),
        ("1.2.3-rc.2", "1.2.3rc1", False),
        ("dev", "0.0.0", True),
    ],
)
def test_python_image_build_checks_installed_release_identity(component, tag, installed, accepted, monkeypatch) -> None:
    dockerfile = (ROOT / f"deploy/docker/images/{component}/Dockerfile").read_text()
    command = next(line.removeprefix("RUN ") for line in dockerfile.splitlines() if line.startswith("RUN python -c "))
    program = shlex.split(command)[2]
    monkeypatch.setenv("BUILD_VERSION", tag)
    monkeypatch.setattr(importlib.metadata, "version", lambda _name: installed)
    # Execute the actual Docker build assertion with controlled distribution metadata.
    if accepted:
        exec(program, {})
    else:
        with pytest.raises((AssertionError, SystemExit)):
            exec(program, {})


@pytest.mark.parametrize("workflow_name,event", [("images.yml", "push"), ("ci-containers.yml", "pull_request")])
def test_package_tests_do_not_trigger_images(workflow_name: str, event: str) -> None:
    rel = f".github/workflows/{workflow_name}"
    workflow = _load_yaml(rel)
    filters = _load_filters(rel)
    packages = (
        "a13n-envd-client",
        "a13n-harness",
        "a13n-stream-protocol",
        "a13n-harness-ui",
        "a13n-logging",
        "a13n-service",
    )
    paths = [
        Path(f"packages/{package}/{suffix}")
        for package in packages
        for suffix in ("tests/test_example.py", "tests/conftest.py", "tests/fixtures/data.json")
    ]
    for patterns in (workflow[True][event]["paths"], *filters.values()):
        assert not [path for path in paths if any(path.full_match(pattern) for pattern in patterns)]


@pytest.mark.parametrize(
    "path,expected",
    [
        ("packages/a13n-service/a13n_service/app.py", {"service"}),
        ("packages/a13n-service/a13n_service/migrations/versions/initial.py", {"service"}),
        ("packages/a13n-service/README.md", {"service"}),
        ("packages/a13n-harness/a13n_harness/types.py", {"service"}),
        ("packages/a13n-envd-client/a13n_envd_client/eip/client.py", {"service"}),
        ("packages/a13n-logging/a13n_logging/__init__.py", {"service"}),
        ("packages/a13n-harness/pyproject.toml", {"service"}),
        ("packages/a13n-harness/LICENSE", {"service"}),
        ("packages/a13n-harness-ui/pyproject.toml", {"service"}),
        ("packages/a13n-harness-ui/hatch_build.py", set()),
        ("packages/a13n-harness-ui/build_skills.py", set()),
        ("packages/a13n-harness-ui/a13n_harness_ui/app.py", set()),
        ("frontend/apps/a13n-harness-ui/src/shell/workbench.tsx", set()),
        ("frontend/packages/a13n-ui/src/components/button.tsx", {"service"}),
        ("frontend/pnpm-lock.yaml", {"service"}),
        ("frontend/patches/some-package.patch", {"service"}),
        ("frontend/tsconfig.base.json", {"service"}),
        ("docs/a13n-harness-ui/configuration.md", set()),
        ("docs/a13n-harness-ui/meta.json", set()),
        ("deploy/docker/images/a13n-service/service.toml", {"service"}),
        ("deploy/docker/images/a13n-service/entrypoint.sh", {"service"}),
        ("deploy/docker/images/sandbox/Dockerfile", {"sandbox"}),
        ("deploy/docker/images/sandbox/entrypoint.sh", {"sandbox"}),
        ("deploy/docker/images/sandbox/desktop.py", {"sandbox"}),
        (
            "packages/a13n-service/a13n_service/providers/environment/desktop_guest.py",
            {"service", "browser", "sandbox"},
        ),
        ("crates/a13n-envd/src/daemon_supervisor.rs", {"sandbox"}),
        ("deploy/docker/images/sandbox/init-skills.sh", {"sandbox"}),
        ("crates/a13n-envd/src/main.rs", {"sandbox"}),
        ("uv.lock", {"service"}),
        ("frontend/apps/a13n-console/src/app.tsx", {"service"}),
        ("proto/a13n-service/openapi.json", {"service"}),
        ("scripts/export-a13n-service-openapi.py", {"service"}),
        ("frontend/apps/a13n-docs/index.md", set()),
    ],
)
def test_development_images_retain_real_build_inputs(path: str, expected: set[str]) -> None:
    rel = ".github/workflows/images.yml"
    workflow = _load_yaml(rel)
    filters = _load_filters(rel)
    assert all(not pattern.startswith("!") for patterns in filters.values() for pattern in patterns)
    actual = {name for name, patterns in filters.items() if any(Path(path).full_match(pattern) for pattern in patterns)}
    if _frontend_image_matches(workflow, [path]):
        actual.add("service")
    assert actual == expected
    assert _image_workflow_matches(workflow, [path], "push") == bool(expected)


@pytest.mark.parametrize(
    "rel,event,filter_id,selection",
    [
        ("images.yml", "push", "filter", "service"),
        ("ci-a13n-service-e2e.yml", "pull_request", "paths", "deploy"),
        ("ci-a13n-service-e2e.yml", "push", "paths", "deploy"),
    ],
)
def test_test_only_edits_do_not_select_images_but_mixed_edits_do(rel, event, filter_id, selection):
    workflow = _load_yaml(f".github/workflows/{rel}")
    steps = workflow["jobs"]["changes"]["steps"]
    filters = yaml.safe_load(next(step for step in steps if step.get("id") == filter_id)["with"]["filters"])
    for test_path in (
        "frontend/apps/a13n-console/src/routes/view.test.tsx",
        "frontend/apps/a13n-console/src/tests/fixtures/settings.json",
        "frontend/apps/a13n-console/test-durations.json",
        "frontend/packages/a13n-ui/src/button.spec.tsx",
        "frontend/packages/a13n-ui/src/tests/fixtures/data.json",
        "frontend/packages/a13n-ui/test-durations.json",
        "crates/a13n-envd/tests/test_daemon.rs",
        "packages/a13n-service/tests/fixtures/settings.json",
        "packages/a13n-harness/tests/test_runtime.py",
    ):
        assert not any(Path(test_path).full_match(pattern) for patterns in filters.values() for pattern in patterns), (
            test_path
        )
        assert not _frontend_image_matches(workflow, [test_path]), test_path
        assert not _image_workflow_matches(workflow, [test_path], event), test_path

    test_path = "frontend/apps/a13n-console/src/routes/view.test.tsx"
    mixed = [test_path, "frontend/apps/a13n-console/src/routes/view.tsx"]
    assert _frontend_image_matches(workflow, mixed)
    assert _image_workflow_matches(workflow, mixed, event)
    source = "packages/a13n-service/a13n_service/providers/environment/desktop_guest.py"
    assert any(Path(source).full_match(pattern) for pattern in filters[selection])
    assert _image_workflow_matches(workflow, [test_path, source], event)


@pytest.mark.parametrize(
    "name",
    [
        "deploy/docker/images/a13n-service/service.toml",
        "deploy/docker/images/a13n-service/entrypoint.sh",
        "deploy/docker/compose/a13n-service.yaml",
        "scripts/deploy_smoke.py",
    ],
)
def test_container_checks_retain_service_runtime_configuration(name: str) -> None:
    rel = ".github/workflows/ci-containers.yml"
    workflow = _load_yaml(rel)
    path = Path(name)
    assert any(path.full_match(pattern) for pattern in workflow[True]["pull_request"]["paths"])
    filters = _load_filters(rel)
    assert any(path.full_match(pattern) for pattern in filters["service"])


def test_container_checks_exclude_envd_tests_but_retain_envd_sources() -> None:
    rel = ".github/workflows/ci-containers.yml"
    workflow = _load_yaml(rel)
    filters = _load_filters(rel)
    test_path = Path("crates/a13n-envd/tests/integration/health.rs")
    src_path = Path("crates/a13n-envd/src/main.rs")
    assert not any(test_path.full_match(pattern) for pattern in workflow[True]["pull_request"]["paths"])
    assert not any(test_path.full_match(pattern) for pattern in filters["sandbox"])
    assert any(src_path.full_match(pattern) for pattern in workflow[True]["pull_request"]["paths"])
    assert any(src_path.full_match(pattern) for pattern in filters["sandbox"])


def test_service_release_publishes_both_architectures_and_pins_its_compose_image(tmp_path, monkeypatch) -> None:
    workflow = _load_yaml(".github/workflows/release-a13n-service.yml")
    jobs = workflow["jobs"]
    build = next(s for s in jobs["publish-image"]["steps"] if s.get("uses", "").startswith("docker/build-push-action"))
    assert build["with"]["platforms"] == "linux/amd64,linux/arm64"
    assert "publish-chart" in jobs["create-release"]["needs"]
    compose = ROOT / "deploy/docker/compose"
    (tmp_path / "deploy").mkdir()
    shutil.copytree(compose, tmp_path / "deploy/docker/compose")
    (tmp_path / "dist").mkdir()
    step = next(s for s in jobs["create-release"]["steps"] if s["name"].startswith("Pin the release image"))
    monkeypatch.setenv("A13N_SERVICE_IMAGE", workflow["env"]["A13N_SERVICE_IMAGE"])
    monkeypatch.setenv("VERSION", "1.2.3-rc.1")
    subprocess.run(["bash", "-eu", "-c", step["run"]], check=True, cwd=tmp_path)
    source = (compose / "a13n-service.yaml").read_text()
    pinned = (tmp_path / "dist/a13n-service.yaml").read_text()
    assert pinned == source.replace(
        "${A13N_SERVICE_IMAGE:-ghcr.io/converge-ai-labs/a13n-service:latest}",
        "${A13N_SERVICE_IMAGE:-ghcr.io/converge-ai-labs/a13n-service:1.2.3-rc.1}",
    )
    assert pinned != source
    quickstart = (compose / "a13n-service-quickstart.yaml").read_text()
    assert (tmp_path / "dist/a13n-service-quickstart.yaml").read_text() == quickstart.replace(
        "${A13N_SERVICE_IMAGE:-ghcr.io/converge-ai-labs/a13n-service:dev}",
        "${A13N_SERVICE_IMAGE:-ghcr.io/converge-ai-labs/a13n-service:1.2.3-rc.1}",
    )
    browser = (compose / "a13n-service-browser.yaml").read_text()
    assert (tmp_path / "dist/a13n-service-browser.yaml").read_text() == browser.replace(
        "${A13N_SERVICE_IMAGE:-ghcr.io/converge-ai-labs/a13n-service:latest}",
        "${A13N_SERVICE_IMAGE:-ghcr.io/converge-ai-labs/a13n-service:1.2.3-rc.1}",
    )
    assert sorted(path.name for path in (tmp_path / "dist").iterdir()) == [
        "a13n-service-browser.yaml",
        "a13n-service-quickstart.yaml",
        "a13n-service.yaml",
    ]


@pytest.mark.parametrize("available", [True, False])
def test_service_release_requires_its_reviewed_sandbox(
    request: pytest.FixtureRequest, _shell_test_results: dict[str, object], available
) -> None:
    jobs = _load_yaml(".github/workflows/release-a13n-service.yml")["jobs"]
    steps = jobs["build-python"]["steps"]
    gate = next(step for step in steps if step["name"] == "Verify reviewed sandbox release is published")
    assert steps.index(gate) < next(i for i, step in enumerate(steps) if step.get("id") == "version")
    assert jobs["publish-python"]["needs"] == "build-python"
    result, inspected = _shell_test_results[request.node.nodeid]  # type: ignore[misc]
    assert (result.returncode == 0) is available, result.stderr
    assert inspected == "manifest inspect ghcr.io/converge-ai-labs/a13n-sandbox:0.11.0"


def test_quickstart_waits_for_initialization_without_host_authority() -> None:
    document = _load_yaml("deploy/docker/compose/a13n-service-quickstart.yaml")
    services = document["services"]
    assert document["name"] != "a13n-service"
    assert services["service"]["depends_on"]["init"]["condition"] == "service_completed_successfully"
    assert services["init"]["depends_on"]["postgres"]["condition"] == "service_healthy"
    assert services["service"]["environment"]["A13N_DATABASE__AUTO_MIGRATE"] == "false"
    assert services["service"]["ports"] == ["127.0.0.1:${A13N_PORT:-8080}:8000"]
    assert services["service"]["volumes"] == ["service-data:/app/var"]
    assert services["init"]["healthcheck"] == {"disable": True}
    for name, service in services.items():
        assert "user" not in service
        if name != "service":
            assert "ports" not in service


@pytest.mark.parametrize(
    ("migration_status", "bootstrap_status", "expected"), [(0, 0, 0), (0, 3, 0), (0, 1, 1), (0, 2, 2), (1, 0, 1)]
)
def test_quickstart_initializer_propagates_failures(
    request: pytest.FixtureRequest, _shell_test_results: dict[str, object], migration_status, bootstrap_status, expected
):
    result, calls = _shell_test_results[request.node.nodeid]  # type: ignore[misc]
    assert result.returncode == expected
    assert calls == (["migrate"] if migration_status else ["migrate", "bootstrap"])


@pytest.mark.parametrize("version", ["1.2.3", "1.2.3-rc.1"])
@pytest.mark.parametrize("variant", ["standard", "slim", "desktop"])
def test_sandbox_release_checks_each_variant_digest(
    request: pytest.FixtureRequest, _shell_test_results: dict[str, object], version, variant
):
    jobs = _load_yaml(".github/workflows/release-a13n-envd.yml")["jobs"]
    publish = jobs["publish-image"]
    assert {(row["variant"], row["envd-variant"]) for row in publish["strategy"]["matrix"]["include"]} == {
        ("standard", "slim"),
        ("slim", "slim"),
        ("desktop", "default"),
        ("standard", "vm"),
        ("slim", "vm"),
        ("desktop", "vm"),
    }
    steps = publish["steps"]
    build = next(step for step in steps if step.get("uses", "").startswith("docker/build-push-action"))
    assert "SANDBOX_VARIANT=${{ matrix.variant }}" in build["with"]["build-args"]
    assert "matrix.variant" in build["with"]["cache-to"]
    images = _shell_test_results[request.node.nodeid]
    suffix = f"-{variant}" if variant != "standard" else ""
    expected = [f"example/sandbox:{version}{suffix}"]
    if "-rc." not in version:
        expected.append(f"example/sandbox:{variant if variant != 'standard' else 'latest'}")
    assert images == expected


def test_container_ci_checks_all_variants_on_both_native_architectures(tmp_path, monkeypatch):
    workflow = _load_yaml(".github/workflows/ci-containers.yml")
    steps = workflow["jobs"]["changes"]["steps"]
    matrix = next(step for step in steps if step.get("id") == "matrix")
    output = tmp_path / "output"
    monkeypatch.setenv("GITHUB_OUTPUT", str(output))
    monkeypatch.setenv("GITHUB_EVENT_NAME", "pull_request")
    monkeypatch.setenv("A13N_SERVICE_CHANGED", "false")
    monkeypatch.setenv("BROWSER_CHANGED", "false")
    monkeypatch.setenv("SANDBOX_CHANGED", "true")
    subprocess.run(["bash", "-eu", "-c", matrix["run"]], check=True)
    images = json.loads(output.read_text().removeprefix("images="))
    assert {image["runner"] for image in images} == {"ubuntu-24.04", "ubuntu-24.04-arm"}
    assert len(images) == 6
    assert len({image["cache_scope"] for image in images}) == 6
    binaries = workflow["jobs"]["sandbox-binaries"]
    assert binaries["uses"] == "./.github/workflows/sandbox-binary.yml"
    assert {item["arch"] for item in binaries["strategy"]["matrix"]["include"]} == {"amd64", "arm64"}
    assert workflow["jobs"]["containers"]["needs"] == ["changes", "sandbox-binaries"]
    build_steps = workflow["jobs"]["containers"]["steps"]
    download = next(step for step in build_steps if step.get("uses", "").startswith("actions/download-artifact@"))
    assert download["with"]["name"] == "sandbox-binary-${{ matrix.arch }}-${{ matrix.envd_variant }}"
    assert download["with"]["path"] == "tmp/sandbox-binaries/${{ matrix.arch }}"
    build = next(step for step in build_steps if step.get("uses", "").startswith("docker/build-push-action@"))
    assert "if" not in build
    assert build["with"]["load"] is True
    assert build["with"]["file"] == "${{ matrix.dockerfile }}"
    assert build["with"]["tags"] == "${{ matrix.tag }}"
    assert build["with"]["build-args"] == "${{ matrix.build_args }}"
    assert "matrix.cache_scope" in build["with"]["cache-from"]
    assert "matrix.cache_scope" in build["with"]["cache-to"]
    for runner in ("ubuntu-24.04", "ubuntu-24.04-arm"):
        selected = [image for image in images if image["runner"] == runner]
        assert {image["dockerfile"] for image in selected} == {"deploy/docker/images/sandbox/Dockerfile"}
        assert {(image["tag"], image["build_args"]) for image in selected} == {
            ("a13n-sandbox:local", "SANDBOX_VARIANT=standard\nENVD_BINARY_SOURCE=prebuilt\nENVD_VARIANT=slim"),
            ("a13n-sandbox:local-slim", "SANDBOX_VARIANT=slim\nENVD_BINARY_SOURCE=prebuilt\nENVD_VARIANT=slim"),
            (
                "a13n-sandbox:local-desktop",
                "SANDBOX_VARIANT=desktop\nENVD_BINARY_SOURCE=prebuilt\nENVD_VARIANT=default",
            ),
        }
        assert {image["check_target"] for image in selected} == {
            "image-check-sandbox",
            "image-check-sandbox-slim",
            "image-check-sandbox-desktop",
        }
    filters = yaml.safe_load(next(step for step in steps if step.get("id") == "filter")["with"]["filters"])
    for name in (
        "deploy/docker/images/sandbox/init-skills.sh",
        "deploy/docker/images/sandbox/entrypoint.sh",
        "crates/a13n-envd/src/daemon_supervisor.rs",
        "deploy/docker/images/sandbox/desktop.py",
        "packages/a13n-service/a13n_service/providers/environment/desktop_guest.py",
        "scripts/sandbox_smoke.py",
    ):
        assert any(Path(name).full_match(pattern) for pattern in workflow[True]["pull_request"]["paths"])
        assert any(Path(name).full_match(pattern) for pattern in filters["sandbox"])
    makefile = (ROOT / "Makefile").read_text()
    assert 'scripts/sandbox_smoke.py --image "$(SANDBOX_IMAGE)" --variant standard' in makefile
    assert 'scripts/sandbox_smoke.py --image "$(SANDBOX_SLIM_IMAGE)" --variant slim' in makefile

    assert 'scripts/sandbox_smoke.py --image "$(SANDBOX_DESKTOP_IMAGE)" --variant desktop' in makefile


@pytest.mark.parametrize("failed", ["none", "compose", "quickstart", "both"])
def test_parallel_compose_checks_wait_for_both_and_propagate_failures(
    request: pytest.FixtureRequest, _shell_test_results: dict[str, object], failed
):
    result, work = _shell_test_results[request.node.nodeid]  # type: ignore[misc]
    assert (result.returncode == 0) == (failed == "none")
    for target, port in (("compose", 18080), ("quickstart", 18081)):
        assert (work / f"{target}.finished").exists()
        assert (work / f"{target}.args").read_text().strip() == (f"scripts/deploy_smoke.py {target} --port {port}")


def test_sandbox_source_and_development_builds_select_optional_vm_backends():
    workflow = yaml.safe_load((ROOT / ".github/workflows/images.yml").read_text())
    job = workflow["jobs"]["sandbox-binaries"]
    step = next(step for step in job["steps"] if "cargo build" in step.get("run", ""))
    assert '--features "$features"' in step["run"]
    assert "features=vm" in step["run"]
    assert '--features "" --target "$TARGET"' in step["run"]
    assert 'A13N_ENVD_GUEST_WORKER_BINARY="$PWD/target/$TARGET/release/a13n-envd-guest-worker"' in step["run"]
    assert set(job["strategy"]["matrix"]["envd-variant"]) == {"default", "slim", "vm"}
    assert step["env"]["BOXLITE_DEPS_STUB"] == "2"
    assert step["env"]["BOXLITE_EMBED_RUNTIME"] == "1"
    assert any("protobuf-compiler" in step.get("run", "") for step in job["steps"])
    dockerfile = (ROOT / "deploy/docker/images/sandbox/Dockerfile").read_text()
    assert "ARG ENVD_VARIANT=auto" in dockerfile
    assert "vm) features=vm" in dockerfile
    assert 'if [ "$variant" = vm ]' in dockerfile
    assert '--no-default-features --features ""' in dockerfile
    assert 'A13N_ENVD_GUEST_WORKER_BINARY="$PWD/target/release/a13n-envd-guest-worker"' in dockerfile
    assert "ENV BOXLITE_DEPS_STUB=2 BOXLITE_EMBED_RUNTIME=1" in dockerfile
    assert "protobuf-compiler" in dockerfile


def test_shared_sandbox_binary_is_source_keyed_and_required_by_ci_consumers():
    path = ".github/workflows/sandbox-binary.yml"
    workflow = yaml.safe_load((ROOT / path).read_text())
    steps = workflow["jobs"]["build"]["steps"]
    cache = next(step for step in steps if step.get("id") == "binary")
    assert "restore-keys" not in cache["with"]
    for source in (
        path,
        "Cargo.toml",
        "Cargo.lock",
        "crates/a13n-envd/Cargo.toml",
        "crates/a13n-envd/build.rs",
        "crates/a13n-envd/build_support/**",
        "crates/a13n-envd/src/**",
        "crates/a13n-envd/protocol/**",
    ):
        assert source in cache["with"]["key"]
    assert "crates/a13n-envd/tests" not in cache["with"]["key"]
    assert "crates/a13n-envd/**" not in cache["with"]["key"]
    build = next(step for step in steps if "cargo build" in step.get("run", ""))
    assert "--release --locked" in build["run"]
    assert '--no-default-features --features "$features"' in build["run"]
    assert 'if [[ "$ENVD_VARIANT" == vm ]]' in build["run"]
    assert '--no-default-features --features ""' in build["run"]
    assert 'A13N_ENVD_GUEST_WORKER_BINARY="$PWD/target/release/a13n-envd-guest-worker"' in build["run"]
    assert "inputs.variant" in cache["with"]["key"]
    assert workflow[True]["workflow_call"]["inputs"]["variant"]["default"] == "default"
    assert workflow["env"]["BOXLITE_DEPS_STUB"] == "2"
    assert workflow["env"]["BOXLITE_EMBED_RUNTIME"] == "1"
    assert build["if"] == "steps.binary.outputs.cache-hit != 'true'"
    upload = next(step for step in steps if step.get("uses", "").startswith("actions/upload-artifact@"))
    assert "if" not in upload and upload["with"]["if-no-files-found"] == "error"
    assert upload["with"]["name"] == "sandbox-binary-${{ inputs.arch }}-${{ inputs.variant }}"
    for name in ("ci-a13n-service-e2e.yml", "ci-containers.yml"):
        consumer = yaml.safe_load((ROOT / ".github/workflows" / name).read_text())
        assert path in consumer[True]["pull_request"]["paths"]
        assert any(job.get("uses") == "./" + path for job in consumer["jobs"].values())
