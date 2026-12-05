from __future__ import annotations

import json
import os
import shutil
import subprocess
import tarfile
import zipfile
from concurrent.futures import ThreadPoolExecutor
from graphlib import TopologicalSorter
from pathlib import Path

import pytest
import yaml

WORKFLOW = Path(__file__).parents[2] / ".github/workflows/release-a13n-envd.yml"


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


def test_client_publication_waits_for_downloads_without_a_registry_cycle(jobs: dict) -> None:
    graph = {}
    for name, job in jobs.items():
        needs = job.get("needs", [])
        graph[name] = {needs} if isinstance(needs, str) else set(needs)
        assert graph[name] <= jobs.keys()
    order = list(TopologicalSorter(graph).static_order())

    assert graph["create-release"] == {"prepare", "build-client", "build-binaries"}
    assert "create-release" in graph["publish-client"]
    assert order.index("create-release") < order.index("publish-client")
    assert {"publish-crate", "publish-client"} <= graph["publish-image"]
    assert "if" not in jobs["publish-client"]
    release_steps = jobs["create-release"]["steps"]
    assert release_steps[-1]["name"] == "Create release with channel-scoped notes"
    assert "if" not in release_steps[-1]
    assert "continue-on-error" not in release_steps[-1]
    assert "continue-on-error" not in jobs["create-release"]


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


def test_release_publishes_three_flavors_without_a_cartesian_vm_matrix(jobs):
    rows = jobs["build-binaries"]["strategy"]["matrix"]["include"]
    targets = {
        "x86_64-unknown-linux-gnu",
        "aarch64-unknown-linux-gnu",
        "x86_64-apple-darwin",
        "aarch64-apple-darwin",
        "x86_64-pc-windows-msvc",
        "aarch64-pc-windows-msvc",
    }
    assert len(rows) == 14
    assert {(row["target"], row["envd-variant"]) for row in rows} == {
        *((target, variant) for target in targets for variant in ("default", "slim")),
        *((target, "vm") for target in targets if "linux" in target),
    }
    windows = next(step for step in jobs["build-binaries"]["steps"] if step["name"] == "Build Windows binary archive")
    assert windows["env"]["ENVD_VARIANT"] == "${{ matrix.envd-variant }}"
    assert "--no-default-features" in windows["run"]
    assert "$env:TARGET$suffix.zip" in windows["run"]


def test_stable_metadata_is_published_only_after_all_release_channels_succeed(jobs: dict) -> None:
    job = jobs["update-release-metadata"]
    assert set(job["needs"]) == {"prepare", "create-release", "publish-crate", "publish-client", "publish-image"}
    assert job["if"] == "${{ !contains(needs.prepare.outputs.version, '-rc.') }}"
    assert job["permissions"] == {"contents": "write"}
    assert "continue-on-error" not in job
    checkout = next(step for step in job["steps"] if step.get("uses", "").startswith("actions/checkout@"))
    assert checkout["with"]["persist-credentials"] is False
    step = job["steps"][-1]
    assert step["env"] == {
        "GH_TOKEN": "${{ secrets.GITHUB_TOKEN }}",
        "VERSION": "${{ needs.prepare.outputs.version }}",
    }
    assert step["run"] == 'python3 scripts/envd_release_metadata.py "$VERSION"'
