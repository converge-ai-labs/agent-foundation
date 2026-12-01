from __future__ import annotations

import json
import os
import shutil
import subprocess
import tarfile
import zipfile
from graphlib import TopologicalSorter
from pathlib import Path

import pytest
import yaml

WORKFLOW = Path(__file__).parents[2] / ".github/workflows/release-a13n-envd.yml"


@pytest.fixture
def jobs() -> dict:
    return yaml.safe_load(WORKFLOW.read_text(encoding="utf-8"))["jobs"]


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


@pytest.mark.parametrize("version", ["1.2.3", "1.2.3-rc.1"])
@pytest.mark.parametrize("variant", ["default", "slim", "vm"])
@pytest.mark.parametrize("missing_arch", [None, "amd64", "arm64"])
def test_sandbox_binary_staging_preserves_target_bytes_and_requires_both_archives(
    jobs: dict, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, version: str, missing_arch: str | None, variant: str
) -> None:
    monkeypatch.setenv("ENVD_VARIANT", variant)
    suffix = "" if variant == "default" else f"-{variant}"
    archives = tmp_path / "dist/linux"
    archives.mkdir(parents=True)
    targets = {"amd64": "x86_64-unknown-linux-gnu", "arm64": "aarch64-unknown-linux-gnu"}
    for arch, target in targets.items():
        if arch == missing_arch:
            continue
        binary = tmp_path / f"binary-{arch}"
        binary.write_bytes(f"release binary for {target}".encode())
        binary.chmod(0o755)
        with tarfile.open(archives / f"a13n-envd-{version}-{target}{suffix}.tar.gz", "w:gz") as archive:
            archive.add(binary, arcname="a13n-envd")
    monkeypatch.setenv("VERSION", version)
    script = next(step["run"] for step in jobs["publish-image"]["steps"] if step["name"] == "Stage sandbox binaries")

    result = run_step(script, tmp_path)

    assert (result.returncode == 0) == (missing_arch is None), result.stderr
    if missing_arch is None:
        for arch, target in targets.items():
            binary = tmp_path / "tmp/sandbox-binaries" / arch / "a13n-envd"
            assert binary.read_bytes() == f"release binary for {target}".encode()
            assert os.access(binary, os.X_OK)


def release_step(jobs: dict, name: str) -> str:
    return next(step["run"] for step in jobs["create-release"]["steps"] if step["name"] == name)


def run_step(script: str, cwd: Path) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        ["bash", "--noprofile", "--norc", "-eo", "pipefail", "-c", script],
        cwd=cwd,
        check=False,
        capture_output=True,
        text=True,
    )


@pytest.mark.parametrize("existing", [False, True])
def test_release_creation_reuses_existing_assets_without_replacing_them(
    jobs: dict, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, existing: bool
) -> None:
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    for command, exit_code in (("gh", 0 if existing else 1), ("python3", 0)):
        path = fake_bin / command
        path.write_text(f'#!/bin/sh\necho "{command} $*" >> commands\nexit {exit_code}\n', encoding="utf-8")
        path.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake_bin}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("GITHUB_REF_NAME", "release/a13n-envd-v1.2.3")
    monkeypatch.setenv("GITHUB_REPOSITORY", "example/repository")
    monkeypatch.setenv("VERSION", "1.2.3")

    result = run_step(release_step(jobs, "Create release with channel-scoped notes"), tmp_path)

    assert result.returncode == 0, result.stderr
    commands = (tmp_path / "commands").read_text(encoding="utf-8").splitlines()
    assert commands[0] == "gh release view release/a13n-envd-v1.2.3 --repo example/repository"
    assert len(commands) == (1 if existing else 2)
    if not existing:
        assert commands[1].startswith("python3 scripts/create-github-release.py a13n-envd 1.2.3 ")


@pytest.mark.parametrize("status", ["200", "404", "503"])
def test_crate_publication_is_selected_by_version(
    jobs: dict, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, status: str
) -> None:
    fake_bin = tmp_path / "bin"
    fake_bin.mkdir()
    curl = fake_bin / "curl"
    curl.write_text(f'#!/bin/sh\necho "$*" >> requests\nprintf {status}\n', encoding="utf-8")
    curl.chmod(0o755)
    monkeypatch.setenv("PATH", f"{fake_bin}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("GITHUB_RUN_ID", "test")
    monkeypatch.setenv("GITHUB_OUTPUT", str(tmp_path / "output"))
    monkeypatch.setenv("VERSION", "1.2.3")
    script = next(
        step["run"] for step in jobs["publish-crate"]["steps"] if step["name"] == "Resolve crate publication state"
    )

    result = run_step(script, tmp_path)

    requests = (tmp_path / "requests").read_text().splitlines()
    assert len(requests) == 1
    assert requests[0].endswith("https://crates.io/api/v1/crates/a13n-envd/1.2.3")
    if status == "503":
        assert result.returncode != 0
    else:
        assert result.returncode == 0, result.stderr
        assert (tmp_path / "output").read_text().strip() == f"published={str(status == '200').lower()}"


@pytest.mark.parametrize("version", ["1.2.3", "1.2.3-rc.1"])
@pytest.mark.parametrize("binary_version", ["1.2.3", "1.2.3-rc.1", "0.0.0"])
def test_native_release_checks_binary_version_without_inner_isolation(
    jobs: dict, tmp_path: Path, monkeypatch: pytest.MonkeyPatch, version: str, binary_version: str
) -> None:
    steps = jobs["build-binaries"]["steps"]
    step = next(step for step in steps if step["name"] == "Verify native Linux release version")
    assert step["if"] == "matrix.target == 'x86_64-unknown-linux-gnu'"
    assert step["env"] == {
        "TARGET": "${{ matrix.target }}",
        "VERSION": "${{ needs.prepare.outputs.version }}",
    }
    assert all("isolation probe" not in step.get("run", "") for step in steps)
    target = "x86_64-unknown-linux-gnu"
    binary = tmp_path / "target" / target / "release/a13n-envd"
    binary.parent.mkdir(parents=True)
    binary.write_text(f'#!/bin/sh\n[ "$*" = "--version" ] || exit 1\necho "a13n-envd {binary_version}"\n')
    binary.chmod(0o755)
    monkeypatch.setenv("TARGET", target)
    monkeypatch.setenv("VERSION", version)

    result = run_step(step["run"], tmp_path)

    assert (result.returncode == 0) == (version == binary_version)


@pytest.mark.parametrize("target", ["x86_64-unknown-linux-gnu", "aarch64-unknown-linux-gnu"])
@pytest.mark.parametrize("variant", ["default", "slim", "vm"])
def test_linux_release_archives_select_embedded_vm_backends(jobs, tmp_path, monkeypatch, target, variant):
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
    step = next(step for step in job["steps"] if step["name"] == "Build Unix binary archive")
    cargo = tmp_path / "cargo"
    cargo.write_text(
        '#!/bin/sh\nset -eu\nprintf "%s\\n" "$*" >> cargo-args\n'
        'test "$BOXLITE_DEPS_STUB" = 2\ntest "$BOXLITE_EMBED_RUNTIME" = 1\n'
        'mkdir -p "target/$TARGET/release"\n'
        'case "$*" in\n'
        '  *"--features vm "*) test "$(cat "$A13N_ENVD_GUEST_WORKER_BINARY")" = slim-binary ;;\n'
        '  *"--features  "*) printf slim-binary > "target/$TARGET/release/a13n-envd"; exit ;;\n'
        'esac\nprintf host-binary > "target/$TARGET/release/a13n-envd"\n'
    )
    cargo.chmod(0o755)
    (tmp_path / "LICENSE").write_text("license")
    monkeypatch.setenv("PATH", f"{tmp_path}{os.pathsep}{os.environ['PATH']}")
    for key, value in {**job["env"], "TARGET": target, "VERSION": "1.2.3", "ENVD_VARIANT": variant}.items():
        monkeypatch.setenv(key, value)
    result = run_step(step["run"], tmp_path)
    assert result.returncode == 0, result.stderr
    args = (tmp_path / "cargo-args").read_text().splitlines()
    features = {"default": ["desktop"], "slim": [""], "vm": ["", "vm"]}[variant]
    assert args == [
        f"build --release --locked --package a13n-envd --no-default-features --features {feature} --target {target}"
        for feature in features
    ]
    suffix = "" if variant == "default" else f"-{variant}"
    with tarfile.open(tmp_path / f"a13n-envd-1.2.3-{target}{suffix}.tar.gz") as archive:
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
