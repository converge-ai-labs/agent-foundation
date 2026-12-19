from __future__ import annotations

import functools
import importlib.metadata
import json
import os
import shlex
import shutil
import socket
import subprocess
from concurrent.futures import ThreadPoolExecutor
from http.client import parse_headers
from pathlib import Path

import pytest
import yaml

from scripts.service_wheel_smoke import wait_for_envd

ROOT = Path(__file__).parents[2]


@functools.cache
def _load_yaml(relative_path: str) -> dict:
    return yaml.safe_load((ROOT / relative_path).read_text())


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


def test_service_wheel_smoke_waits_for_envd_http(monkeypatch: pytest.MonkeyPatch) -> None:
    def respond(listener: socket.socket) -> tuple[bytes, str | None]:
        pending, _ = listener.accept()
        pending.close()  # Docker's forwarded port accepts TCP before Envd answers HTTP.
        ready, _ = listener.accept()
        with ready, ready.makefile("rb") as request:
            ready.settimeout(2)
            request_line = request.readline()
            authorization = parse_headers(request).get("Authorization")
            ready.sendall(b"HTTP/1.1 401 Unauthorized\r\nContent-Length: 0\r\n\r\n")
        return request_line, authorization

    monkeypatch.setenv("http_proxy", "http://127.0.0.1:1")
    monkeypatch.setenv("no_proxy", "")
    with socket.create_server(("127.0.0.1", 0)) as listener, ThreadPoolExecutor(max_workers=1) as worker:
        listener.settimeout(2)
        result = worker.submit(respond, listener)
        wait_for_envd(listener.getsockname()[1])
        request_line, authorization = result.result()
    assert request_line == b"POST /eip/control HTTP/1.1\r\n"
    assert authorization is None


@pytest.mark.parametrize("pair_result", [0, 1])
def test_service_wheel_smoke_propagates_pair_result(tmp_path: Path, pair_result: int) -> None:
    steps = _load_yaml(".github/workflows/release-a13n-service.yml")["jobs"]["build-python"]["steps"]
    gate = next(step["run"] for step in steps if "scripts/service_wheel_smoke.py" in step.get("run", ""))
    bin_path = tmp_path / "service-wheel-smoke" / "bin"
    bin_path.mkdir(parents=True)
    for path, script in (
        (tmp_path / "uv", "exit 0"),
        (bin_path / "a13n-service", "exit 0"),
        (bin_path / "python", 'printf "%s\\n" "$@"; exit "$PAIR_RESULT"'),
    ):
        path.write_text(f"#!/bin/sh\n{script}\n")
        path.chmod(0o755)
    env = {
        **os.environ,
        "RUNNER_TEMP": str(tmp_path),
        "PATH": f"{tmp_path}{os.pathsep}{os.environ['PATH']}",
        "PAIR_RESULT": str(pair_result),
    }
    result = subprocess.run(["bash", "-eu", "-c", gate], env=env, text=True, capture_output=True, timeout=10)
    assert result.returncode == pair_result, result.stderr
    assert result.stdout.splitlines() == ["-I", "scripts/service_wheel_smoke.py"]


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


@pytest.mark.parametrize("failed", ["none", "compose", "quickstart", "both"])
def test_parallel_compose_checks_wait_for_both_and_propagate_failures(
    request: pytest.FixtureRequest, _shell_test_results: dict[str, object], failed
):
    result, work = _shell_test_results[request.node.nodeid]  # type: ignore[misc]
    assert (result.returncode == 0) == (failed == "none")
    for target, port in (("compose", 18080), ("quickstart", 18081)):
        assert (work / f"{target}.finished").exists()
        assert (work / f"{target}.args").read_text().strip() == (f"scripts/deploy_smoke.py {target} --port {port}")


@pytest.mark.parametrize(
    ("changed", "outcome"),
    [
        (None, "publish"),
        ("docs/changes.md", "publish"),
        ("deploy/docker/images/browser/Dockerfile", "skip"),
        ("packages/a13n-harness/a13n_harness/capabilities/browser/randr.py", "skip"),
        (None, "git-error"),
    ],
)
def test_browser_manifest_only_skips_when_browser_inputs_are_stale(tmp_path, changed, outcome):
    upstream = tmp_path / "upstream"
    checkout = tmp_path / "checkout"
    upstream.mkdir()
    checkout.mkdir()

    def git(repo, *args):
        return subprocess.check_output(["git", *args], cwd=repo, text=True).strip()

    git(upstream, "init", "--template=", "--initial-branch=main")
    git(upstream, "config", "user.email", "ci@example.invalid")
    git(upstream, "config", "user.name", "CI Test")
    git(upstream, "config", "commit.gpgsign", "false")
    git(upstream, "commit", "--allow-empty", "-m", "Build revision")
    built = git(upstream, "rev-parse", "HEAD")
    if changed:
        path = upstream / changed
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("change\n")
        git(upstream, "add", changed)
        git(upstream, "commit", "-m", "Advance main")
    # Match checkout@v6: fetch only the run SHA into the main remote-tracking ref.
    git(checkout, "init", "--template=")
    git(checkout, "remote", "add", "origin", upstream.as_uri())
    git(checkout, "fetch", "--depth=1", "origin", f"+{built}:refs/remotes/origin/main")
    git(checkout, "checkout", "-B", "main", "refs/remotes/origin/main")

    steps = _load_yaml(".github/workflows/browser-image.yml")["jobs"]["publish"]["steps"]
    run = next(step["run"] for step in steps if "imagetools create" in step.get("run", ""))
    run = run.replace("${{ github.run_id }}", "123").replace("${{ github.run_attempt }}", "2")
    result = subprocess.run(
        ["bash", "-e", "-c", 'docker() { printf "%s\\n" "$*"; }\n' + run],
        cwd=checkout,
        env={**os.environ, "GITHUB_SHA": "missing-revision" if outcome == "git-error" else built, "IMAGE": "browser"},
        text=True,
        capture_output=True,
    )
    if outcome == "git-error":
        assert result.returncode not in (0, 1)
        assert result.stdout == ""
    else:
        assert result.returncode == 0, result.stderr
        if outcome == "publish":
            assert result.stdout.strip() == (
                "buildx imagetools create -t browser:build-123-2 -t browser:latest "
                "browser:build-123-2-amd64 browser:build-123-2-arm64"
            )
        else:
            assert result.stdout.strip() == "Skipping stale build; browser image inputs changed on main"
