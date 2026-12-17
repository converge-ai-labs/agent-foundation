from __future__ import annotations

import json
import os
import shutil
import subprocess
import tarfile
import zipfile
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest
import yaml

ROOT = Path(__file__).parents[2]
WORKFLOW = ROOT / ".github/workflows/release-a13n-envd.yml"
SIZE_WORKFLOW = WORKFLOW.with_name("ci-envd-size-build.yml")
MICROSANDBOX_CACHE = WORKFLOW.parents[1] / "actions/cache-ci-microsandbox/action.yml"


@pytest.fixture(scope="module")
def jobs() -> dict:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]


@pytest.fixture(scope="module")
def shared_stubs(tmp_path_factory: pytest.TempPathFactory) -> dict[str, Path]:
    """Use one dispatcher executable symlinked per command name to avoid repeated macOS exec scans."""
    root = tmp_path_factory.mktemp("envd-workflow-stubs")
    dispatcher = root / "_dispatch"
    dispatcher.write_text(
        "#!/bin/sh\n"
        'case "${0##*/}" in\n'
        "  gh)\n"
        '    echo "gh $*" >> "$MOCK_COMMANDS_LOG"\n'
        '    exit "${MOCK_GH_EXIT:-0}"\n'
        "    ;;\n"
        "  python3)\n"
        '    echo "python3 $*" >> "$MOCK_COMMANDS_LOG"\n'
        "    exit 0\n"
        "    ;;\n"
        "  curl)\n"
        '    echo "$*" >> "$MOCK_REQUESTS_LOG"\n'
        '    printf "%s" "$MOCK_CURL_STATUS"\n'
        "    ;;\n"
        "  cargo)\n"
        "    set -eu\n"
        '    printf "%s\\n" "$*" >> cargo-args\n'
        '    test "$BOXLITE_DEPS_STUB" = 2\n'
        '    test "$BOXLITE_EMBED_RUNTIME" = 1\n'
        '    mkdir -p "target/$TARGET/release"\n'
        '    case "$*" in\n'
        '      *"--features vm "*) test "$(cat "$A13N_ENVD_GUEST_WORKER_BINARY")" = slim-binary ;;\n'
        '      *"--features  "*) printf slim-binary > "target/$TARGET/release/a13n-envd"; exit ;;\n'
        "    esac\n"
        '    printf host-binary > "target/$TARGET/release/a13n-envd"\n'
        "    ;;\n"
        "  a13n-envd)\n"
        '    [ "$*" = "--version" ] || exit 1\n'
        '    echo "a13n-envd $MOCK_BINARY_VERSION"\n'
        "    ;;\n"
        "  *)\n"
        "    exit 0\n"
        "    ;;\n"
        "esac\n",
        encoding="utf-8",
    )
    dispatcher.chmod(0o755)

    release_bin = root / "release-bin"
    release_bin.mkdir()
    (release_bin / "gh").symlink_to(dispatcher)
    (release_bin / "python3").symlink_to(dispatcher)

    curl_bin = root / "curl-bin"
    curl_bin.mkdir()
    (curl_bin / "curl").symlink_to(dispatcher)

    cargo_bin = root / "cargo-bin"
    cargo_bin.mkdir()
    (cargo_bin / "cargo").symlink_to(dispatcher)

    # Warm the single dispatcher executable once before concurrent threads invoke symlinks.
    subprocess.run([str(dispatcher)], capture_output=True, check=False)

    return {
        "release_bin": release_bin,
        "curl_bin": curl_bin,
        "cargo_bin": cargo_bin,
        "version_binary": dispatcher,
    }


_PARALLEL_WORKFLOW_TESTS = frozenset(
    {
        "test_sandbox_binary_staging_preserves_target_bytes_and_requires_both_archives",
        "test_release_creation_reuses_existing_assets_without_replacing_them",
        "test_crate_publication_is_selected_by_version",
        "test_native_release_checks_binary_version_without_inner_isolation",
        "test_linux_release_archives_select_embedded_vm_backends",
    }
)


def release_step(jobs: dict, name: str) -> str:
    return next(step["run"] for step in jobs["create-release"]["steps"] if step["name"] == name)


def run_step(script: str, cwd: Path, env: dict[str, str] | None = None) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", script],
        cwd=cwd,
        env=env,
        check=False,
        capture_output=True,
        text=True,
    )


@pytest.fixture(scope="module")
def _workflow_shell_results(
    request: pytest.FixtureRequest,
    jobs: dict,
    shared_stubs: dict[str, Path],
    tmp_path_factory: pytest.TempPathFactory,
) -> dict[str, object]:
    """Run all selected independent bash workflow cases concurrently."""
    module_path = Path(__file__).resolve()
    base_dir = tmp_path_factory.mktemp("envd-workflow-runs")
    staging_script = next(
        step["run"] for step in jobs["publish-image"]["steps"] if step["name"] == "Stage sandbox binaries"
    )
    release_script = release_step(jobs, "Create release with channel-scoped notes")
    crate_script = next(
        step["run"] for step in jobs["publish-crate"]["steps"] if step["name"] == "Resolve crate publication state"
    )
    build_steps = jobs["build-binaries"]["steps"]
    verify_version_script = next(
        step["run"] for step in build_steps if step["name"] == "Verify native Linux release version"
    )
    build_unix_script = next(step["run"] for step in build_steps if step["name"] == "Build Unix binary archive")
    build_env = jobs["build-binaries"]["env"]
    targets = {"amd64": "x86_64-unknown-linux-gnu", "arm64": "aarch64-unknown-linux-gnu"}

    def _run_case(name: str, params: dict, work: Path) -> object:
        if name == "test_sandbox_binary_staging_preserves_target_bytes_and_requires_both_archives":
            version, variant, missing_arch = params["version"], params["variant"], params["missing_arch"]
            suffix = "" if variant == "default" else f"-{variant}"
            archives = work / "dist/linux"
            archives.mkdir(parents=True)
            for arch, target in targets.items():
                if arch == missing_arch:
                    continue
                binary = work / f"binary-{arch}"
                binary.write_bytes(f"release binary for {target}".encode())
                binary.chmod(0o755)
                with tarfile.open(archives / f"a13n-envd-{version}-{target}{suffix}.tar.gz", "w:gz") as archive:
                    archive.add(binary, arcname="a13n-envd")
            env = {**os.environ, "ENVD_VARIANT": variant, "VERSION": version}
            return run_step(staging_script, work, env=env), work

        if name == "test_release_creation_reuses_existing_assets_without_replacing_them":
            existing = params["existing"]
            commands_log = work / "commands"
            env = {
                **os.environ,
                "PATH": f"{shared_stubs['release_bin']}{os.pathsep}{os.environ['PATH']}",
                "MOCK_COMMANDS_LOG": str(commands_log),
                "MOCK_GH_EXIT": "0" if existing else "1",
                "GITHUB_REF_NAME": "release/a13n-envd-v1.2.3",
                "GITHUB_REPOSITORY": "example/repository",
                "VERSION": "1.2.3",
            }
            result = run_step(release_script, work, env=env)
            return result, commands_log.read_text(encoding="utf-8").splitlines()

        if name == "test_crate_publication_is_selected_by_version":
            status = params["status"]
            requests_log = work / "requests"
            output = work / "output"
            env = {
                **os.environ,
                "PATH": f"{shared_stubs['curl_bin']}{os.pathsep}{os.environ['PATH']}",
                "MOCK_REQUESTS_LOG": str(requests_log),
                "MOCK_CURL_STATUS": status,
                "GITHUB_RUN_ID": "test",
                "GITHUB_OUTPUT": str(output),
                "VERSION": "1.2.3",
            }
            result = run_step(crate_script, work, env=env)
            return result, requests_log.read_text().splitlines(), output

        if name == "test_native_release_checks_binary_version_without_inner_isolation":
            version, binary_version = params["version"], params["binary_version"]
            target = "x86_64-unknown-linux-gnu"
            binary = work / "target" / target / "release/a13n-envd"
            binary.parent.mkdir(parents=True)
            binary.symlink_to(shared_stubs["version_binary"])
            env = {
                **os.environ,
                "MOCK_BINARY_VERSION": binary_version,
                "TARGET": target,
                "VERSION": version,
            }
            return run_step(verify_version_script, work, env=env)

        if name == "test_linux_release_archives_select_embedded_vm_backends":
            target, variant = params["target"], params["variant"]
            (work / "LICENSE").write_text("license")
            env = {
                **os.environ,
                "PATH": f"{shared_stubs['cargo_bin']}{os.pathsep}{os.environ['PATH']}",
                **build_env,
                "TARGET": target,
                "VERSION": "1.2.3",
                "ENVD_VARIANT": variant,
            }
            result = run_step(build_unix_script, work, env=env)
            return result, work

        raise AssertionError(f"Unexpected task: {name}")

    tasks: list[tuple[str, str, dict, Path]] = []
    for idx, item in enumerate(request.session.items):
        if Path(item.path).resolve() != module_path or item.originalname not in _PARALLEL_WORKFLOW_TESTS:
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


@pytest.mark.parametrize("version", ["1.2.3", "1.2.3-rc.1"])
@pytest.mark.parametrize("variant", ["default", "slim", "vm"])
@pytest.mark.parametrize("missing_arch", [None, "amd64", "arm64"])
def test_sandbox_binary_staging_preserves_target_bytes_and_requires_both_archives(
    request: pytest.FixtureRequest, _workflow_shell_results, version: str, missing_arch: str | None, variant: str
) -> None:
    targets = {"amd64": "x86_64-unknown-linux-gnu", "arm64": "aarch64-unknown-linux-gnu"}
    result, work = _workflow_shell_results[request.node.nodeid]

    assert (result.returncode == 0) == (missing_arch is None), result.stderr
    if missing_arch is None:
        for arch, target in targets.items():
            binary = work / "tmp/sandbox-binaries" / arch / "a13n-envd"
            assert binary.read_bytes() == f"release binary for {target}".encode()
            assert os.access(binary, os.X_OK)


@pytest.mark.parametrize("existing", [False, True])
def test_release_creation_reuses_existing_assets_without_replacing_them(
    request: pytest.FixtureRequest, _workflow_shell_results, existing: bool
) -> None:
    result, commands = _workflow_shell_results[request.node.nodeid]

    assert result.returncode == 0, result.stderr
    assert commands[0] == "gh release view release/a13n-envd-v1.2.3 --repo example/repository"
    assert len(commands) == (1 if existing else 2)
    if not existing:
        assert commands[1].startswith("python3 scripts/create-github-release.py a13n-envd 1.2.3 ")


@pytest.mark.parametrize("status", ["200", "404", "503"])
def test_crate_publication_is_selected_by_version(
    request: pytest.FixtureRequest, _workflow_shell_results, status: str
) -> None:
    result, requests, output = _workflow_shell_results[request.node.nodeid]

    assert len(requests) == 1
    assert requests[0].endswith("https://crates.io/api/v1/crates/a13n-envd/1.2.3")
    if status == "503":
        assert result.returncode != 0
    else:
        assert result.returncode == 0, result.stderr
        assert output.read_text().strip() == f"published={str(status == '200').lower()}"


@pytest.mark.parametrize("version", ["1.2.3", "1.2.3-rc.1"])
@pytest.mark.parametrize("binary_version", ["1.2.3", "1.2.3-rc.1", "0.0.0"])
def test_native_release_checks_binary_version_without_inner_isolation(
    request: pytest.FixtureRequest,
    jobs: dict,
    _workflow_shell_results,
    version: str,
    binary_version: str,
) -> None:
    steps = jobs["build-binaries"]["steps"]
    step = next(step for step in steps if step["name"] == "Verify native Linux release version")
    assert step["if"] == "matrix.target == 'x86_64-unknown-linux-gnu'"
    assert step["env"] == {
        "TARGET": "${{ matrix.target }}",
        "VERSION": "${{ needs.prepare.outputs.version }}",
    }
    assert all("isolation probe" not in step.get("run", "") for step in steps)
    result = _workflow_shell_results[request.node.nodeid]

    assert (result.returncode == 0) == (version == binary_version)


@pytest.mark.parametrize("target", ["x86_64-unknown-linux-gnu", "aarch64-unknown-linux-gnu"])
@pytest.mark.parametrize("variant", ["default", "slim", "vm"])
def test_linux_release_archives_select_embedded_vm_backends(
    request: pytest.FixtureRequest, jobs, _workflow_shell_results, target, variant
):
    job = jobs["build-binaries"]
    entry = next(
        item
        for item in job["strategy"]["matrix"]["include"]
        if item["target"] == target and item["envd-variant"] == variant
    )
    assert entry["os"] == ("ubuntu-24.04-arm" if target.startswith("aarch64") else "ubuntu-24.04")
    assert job["env"]["BOXLITE_DEPS_STUB"] == "2"
    assert job["env"]["BOXLITE_EMBED_RUNTIME"] == "1"
    dependencies = next(step for step in job["steps"] if step["name"] == "Install Linux SDK build dependencies")
    assert dependencies["if"] == "runner.os == 'Linux' && matrix.envd-variant == 'vm'"
    assert "protobuf-compiler" in dependencies["run"]
    result, work = _workflow_shell_results[request.node.nodeid]
    assert result.returncode == 0, result.stderr
    args = (work / "cargo-args").read_text().splitlines()
    features = {"default": ["desktop"], "slim": [""], "vm": ["", "vm"]}[variant]
    assert args == [
        f"build --release --locked --package a13n-envd --no-default-features --features {feature} --target {target}"
        for feature in features
    ]
    suffix = "" if variant == "default" else f"-{variant}"
    with tarfile.open(work / f"a13n-envd-1.2.3-{target}{suffix}.tar.gz") as archive:
        binary = archive.extractfile("a13n-envd")
        assert binary is not None
        assert binary.read() == (b"slim-binary" if variant == "slim" else b"host-binary")


@pytest.mark.skipif(shutil.which("pwsh") is None, reason="PowerShell is required to execute the Windows release step")
@pytest.mark.parametrize("target", ["x86_64-pc-windows-msvc", "aarch64-pc-windows-msvc"])
@pytest.mark.parametrize("variant", ["default", "slim"])
def test_windows_release_preserves_feature_arguments_and_archive_bytes(jobs, tmp_path, monkeypatch, target, variant):
    step = next(step for step in jobs["build-binaries"]["steps"] if step["name"] == "Build Windows binary archive")
    assert step["shell"] == "pwsh"
    for key, value in {"TARGET": target, "VERSION": "1.2.3", "ENVD_VARIANT": variant}.items():
        monkeypatch.setenv(key, value)
    (tmp_path / "LICENSE").write_text("license")
    # Execute the actual release script, replacing only the expensive compilation.
    script = tmp_path / "build.ps1"
    script.write_text(
        "$ErrorActionPreference = 'Stop'\n"
        "function cargo {\n"
        "  ConvertTo-Json -InputObject @($args) | Set-Content cargo-args.json\n"
        '  New-Item -ItemType Directory -Force "target/$env:TARGET/release" | Out-Null\n'
        '  [System.IO.File]::WriteAllBytes("$PWD/target/$env:TARGET/release/a13n-envd.exe", [byte[]](1, 2, 3))\n'
        "}\n" + step["run"]
    )
    result = subprocess.run(["pwsh", "-NoProfile", "-File", str(script)], cwd=tmp_path, capture_output=True, text=True)
    assert result.returncode == 0, result.stderr
    assert json.loads((tmp_path / "cargo-args.json").read_text(encoding="utf-8-sig")) == [
        "build",
        "--release",
        "--locked",
        "--package",
        "a13n-envd",
        "--target",
        target,
        *(["--no-default-features"] if variant == "slim" else []),
    ]
    suffix = "-slim" if variant == "slim" else ""
    with zipfile.ZipFile(tmp_path / f"a13n-envd-1.2.3-{target}{suffix}.zip") as archive:
        assert archive.read("a13n-envd.exe") == bytes([1, 2, 3])
        assert archive.read("LICENSE") == b"license"


def test_microsandbox_cache_key_tracks_only_the_selected_pin(tmp_path):
    steps = yaml.safe_load(MICROSANDBOX_CACHE.read_text())["runs"]["steps"]
    script = next(step["run"] for step in steps if step.get("id") == "microsandbox")
    output = tmp_path / "output"
    build = tmp_path / "crates/a13n-envd/build.rs"
    build.parent.mkdir(parents=True)
    source = (ROOT / "crates/a13n-envd/build.rs").read_text()
    build.write_text(source)

    def key(arch: str) -> str:
        output.write_text("")
        target = f"{arch}-unknown-linux-gnu"
        subprocess.run(
            ["bash", "-e", "-c", script],
            cwd=tmp_path,
            env={**os.environ, "TARGET": target, "GITHUB_OUTPUT": str(output), "GITHUB_ENV": str(tmp_path / "env")},
            check=True,
        )
        prefix = f"key=envd-microsandbox-{target}-"
        actual = output.read_text().strip()
        assert actual.startswith(prefix)
        return actual.removeprefix(prefix)

    amd, arm = key("x86_64"), key("aarch64")
    for pin in (amd, arm):
        version, digest = pin.rsplit("-", 1)
        assert f'"{version}"' in source and f'"{digest}"' in source and len(digest) == 64
    build.write_text(source.replace(arm.rsplit("-", 1)[-1], "c" * 64) + "\n// Unrelated edit\n")
    assert key("x86_64") == amd
    assert key("aarch64") == arm.rsplit("-", 1)[0] + "-" + "c" * 64


@pytest.mark.parametrize("invalid", [None, "missing", "checksum", "revision", "architecture"])
def test_vm_size_build_uses_only_the_verified_slim_guest(tmp_path, invalid):
    steps = yaml.safe_load(SIZE_WORKFLOW.read_text())["jobs"]["build"]["steps"]
    produce = next(step["run"] for step in steps if step["name"] == "Prepare the Linux slim guest worker for reuse")
    build = next(step["run"] for step in steps if step.get("id") == "release")
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    guest = tmp_path / "envd-guest"
    binary = tmp_path / "target/release/a13n-envd"
    binary.parent.mkdir(parents=True)
    binary.write_text("original slim binary")
    binary.chmod(0o755)
    for name, body in {
        "git": 'printf "%s\\n" "$GITHUB_SHA"',
        "cargo": 'test -x "$A13N_ENVD_GUEST_WORKER_BINARY" && cat "$A13N_ENVD_GUEST_WORKER_BINARY" > embedded && printf "%s\\n" "$@" > cargo-args',
    }.items():
        stub = tmp_path / name
        stub.write_text(f"#!/bin/bash\n{body}\n")
        stub.chmod(0o755)
    env = {
        **os.environ,
        "GITHUB_SHA": revision,
        "TARGET": "x86_64-unknown-linux-gnu",
        "RUNNER_TEMP": str(tmp_path),
        "PATH": f"{tmp_path}:{os.environ['PATH']}",
    }
    if invalid != "missing":
        subprocess.run(
            ["bash", "-eo", "pipefail", "-c", produce], env={**env, "ENVD_VARIANT": "slim"}, cwd=tmp_path, check=True
        )
    if invalid == "checksum":
        (guest / "a13n-envd").write_text("changed slim binary")
    if invalid == "revision":
        env["GITHUB_SHA"] = "bad-sha"
    if invalid == "architecture":
        env["TARGET"] = "aarch64-unknown-linux-gnu"
    result = subprocess.run(
        ["bash", "-eo", "pipefail", "-c", build], env={**env, "ENVD_VARIANT": "vm"}, cwd=tmp_path, check=False
    )
    assert (result.returncode == 0) == (invalid is None)
    if invalid is None:
        assert (tmp_path / "embedded").read_text() == "original slim binary"
        assert (tmp_path / "cargo-args").read_text().splitlines() == [
            "build",
            "--release",
            "--locked",
            "--package",
            "a13n-envd",
            "--no-default-features",
            "--features",
            "vm",
        ]
    else:
        assert not (tmp_path / "cargo-args").exists()


@pytest.mark.parametrize(
    "goals,full,subset",
    [
        (["eip-test"], True, False),
        (["eip-integration-test"], False, True),
        (["eip-integration-test", "eip-test"], True, True),
    ],
)
def test_eip_full_suite_does_not_repeat_the_rust_protocol_subset(goals, full, subset):
    result = subprocess.run(["make", "--dry-run", *goals], cwd=ROOT, capture_output=True, text=True, check=True)
    cargo = [line for line in result.stdout.splitlines() if line.startswith("cargo test ")]
    assert sum("--no-run" in line for line in cargo) == 1
    assert any("--lib eip::tests::" in line for line in cargo) == subset
    assert any("--no-run" not in line and "--lib eip::tests::" not in line for line in cargo) == full
    assert "test_generated_protocol.py" in result.stdout and "test_environments_envd.py" in result.stdout


@pytest.mark.parametrize("features", ["", "vm"])
@pytest.mark.parametrize("profile,directory", [("release", "release"), ("dev", "debug")])
def test_native_accessibility_make_target_uses_the_selected_profile(features: str, profile: str, directory: str):
    completed = subprocess.run(
        ["make", "--dry-run", "accessibility-linux-test", f"ENVD_FEATURES={features}", f"ENVD_CARGO_PROFILE={profile}"],
        cwd=ROOT,
        capture_output=True,
        text=True,
        check=True,
    )
    commands = completed.stdout
    assert f'cargo build --profile "{profile}" --locked --package a13n-envd --features "{features}"' in commands
    assert (
        f'cargo test --profile "{profile}" --locked --package a13n-envd --features "{features}" --lib accessibility::linux'
        in commands
    )
    assert f'/target/{directory}/a13n-envd"' in commands
