from __future__ import annotations

import os
import subprocess
from pathlib import Path

import pytest
import yaml

WORKFLOW = Path(__file__).parents[2] / ".github/workflows/ci-a13n-envd.yml"
SIZE_WORKFLOW = WORKFLOW.with_name("ci-envd-size-build.yml")
MICROSANDBOX_CACHE = WORKFLOW.parents[1] / "actions/cache-ci-microsandbox/action.yml"
LINUX_ARCHES = {"x86-64": "x86_64", "aarch64": "aarch64"}
SIZE_GUEST_JOBS = tuple(
    f"SIZE_{variant}_{arch.upper()}" for variant in ("SLIM", "VM") for arch in LINUX_ARCHES.values()
)


@pytest.mark.parametrize(
    ("component", "selected", "result"),
    [
        ("PROTOCOL", True, "success"),
        ("CLIENT", True, "failure"),
        ("DAEMON", True, "skipped"),
        ("SIZE", True, "cancelled"),
        ("SIZE", False, "skipped"),
        ("SIZE_VM_AARCH64", True, "skipped"),
        ("SIZE_SLIM_X86_64", True, "failure"),
        ("PROTOCOL", False, "skipped"),
        ("DAEMON", False, "success"),
    ],
)
def test_envd_gate_requires_exact_selected_results(component: str, selected: bool, result: str) -> None:
    gate = yaml.safe_load(WORKFLOW.read_text())["jobs"]["validation"]["steps"][0]
    env = {"CHANGES_RESULT": "success"}
    for name in ("PROTOCOL", "CLIENT", "DAEMON", "SIZE"):
        env[f"{name}_RESULT"] = "success"
        env[f"{name}_SELECTED"] = "true"
    for name in SIZE_GUEST_JOBS:
        env[f"{name}_RESULT"] = "skipped" if component == "SIZE" and not selected else "success"
    env[f"{component}_RESULT"] = result
    env[f"{component}_SELECTED"] = str(selected).lower()
    completed = subprocess.run(["bash", "-e", "-c", gate["run"]], env=env, check=False)
    assert (completed.returncode == 0) == (result == ("success" if selected else "skipped"))


@pytest.mark.parametrize("result", ["failure", "skipped"])
def test_envd_gate_rejects_failed_classification(result: str) -> None:
    gate = yaml.safe_load(WORKFLOW.read_text())["jobs"]["validation"]["steps"][0]
    completed = subprocess.run(["bash", "-e", "-c", gate["run"]], env={"CHANGES_RESULT": result}, check=False)
    assert completed.returncode != 0


def test_clipboard_ci_prevents_xvfb_reset_between_serial_tests():
    job = yaml.safe_load(WORKFLOW.read_text())["jobs"]["daemon"]
    step = next(step for step in job["steps"] if step["name"] == "Test native X11 clipboard under Xvfb")
    assert step["if"] == "matrix.linux && matrix.envd-variant == 'default'"
    assert 'xvfb-run -a -s "-screen 0 1280x1024x24 -noreset"' in step["run"]
    assert '"$DESKTOP_TESTS" clipboard --include-ignored --test-threads=1' in step["run"]
    assert step["env"]["DESKTOP_TESTS"] == "${{ steps.native.outputs.desktop-tests }}"


def test_linux_ci_builds_real_embedded_vm_backends_on_both_architectures():
    job = yaml.safe_load(WORKFLOW.read_text())["jobs"]["daemon"]
    assert job["env"]["BOXLITE_DEPS_STUB"] == "2"
    assert job["env"]["BOXLITE_EMBED_RUNTIME"] == "1"
    dependencies = next(step for step in job["steps"] if step["name"] == "Install Linux isolation dependency")
    assert "protobuf-compiler" in dependencies["run"]
    tests = next(step for step in job["steps"] if step["name"] == "Run a13n-envd tests")
    assert '--locked --package a13n-envd --no-default-features --features "$FEATURES"' in tests["run"]
    entries = job["strategy"]["matrix"]["include"]
    assert len(entries) == 9
    assert {
        (row["envd-variant"], row["features"]) for row in entries if row["target"] == "x86_64-unknown-linux-gnu"
    } == {
        ("slim", ""),
        ("default", "desktop"),
        ("vm", "vm"),
    }
    assert {
        (row["envd-variant"], row["features"]) for row in entries if row["target"] == "aarch64-unknown-linux-gnu"
    } == {
        ("slim", ""),
        ("vm", "vm"),
    }
    assert tests["env"]["ENVD_VARIANT"] == "${{ matrix.envd-variant }}"
    assert 'if [[ "$ENVD_VARIANT" == slim ]]' in tests["run"]
    assert '"$desktop_tests" computer' in tests["run"] and "--lib vm" in tests["run"]
    assert "--release" not in tests["run"]
    assert job["env"]["CARGO_PROFILE_DEV_DEBUG"] == "0"
    assert job["env"]["CARGO_PROFILE_TEST_DEBUG"] == "0"


def test_production_size_builds_run_parallel_to_behavior_checks():
    workflow = yaml.safe_load(WORKFLOW.read_text())
    jobs = workflow["jobs"]
    native, size = jobs["daemon"], jobs["size"]
    assert native["needs"] == size["needs"] == "changes"
    assert jobs["changes"]["outputs"]["size"] == "${{ steps.filter.outputs.size }}"
    assert jobs["size"]["if"] == "github.event_name == 'workflow_dispatch' || needs.changes.outputs.size == 'true'"
    validation_env = jobs["validation"]["steps"][0]["env"]
    assert (
        validation_env["SIZE_SELECTED"]
        == "${{ github.event_name == 'workflow_dispatch' || needs.changes.outputs.size == 'true' }}"
    )

    assert size["strategy"]["fail-fast"] is False
    builds = list(size["strategy"]["matrix"]["include"])
    required = {"size"}
    for job_arch, arch in LINUX_ARCHES.items():
        slim_id, vm_id = f"size-slim-{job_arch}", f"size-vm-{job_arch}"
        slim, vm = jobs[slim_id], jobs[vm_id]
        assert slim["needs"] == "changes" and slim["if"] == size["if"]
        assert vm["needs"] == slim_id
        assert vm["if"] == f"${{{{ !cancelled() && needs.{slim_id}.outputs.guest_artifact != '' }}}}"
        assert vm["with"]["target"] == slim["with"]["target"] == f"{arch}-unknown-linux-gnu"
        assert vm["with"]["variant"] == "vm" and slim["with"]["variant"] == "slim"
        assert slim["with"]["upload_guest"] is True and "upload_guest" not in vm["with"]
        required.update((slim_id, vm_id))
        for job in (slim, vm):
            assert job["uses"] == size["uses"] == "./.github/workflows/ci-envd-size-build.yml"
            row = job["with"]
            builds.append({**row, "envd-variant": row["variant"], "cache-key": row["cache_key"]})
    fields = ("runner", "target", "envd-variant", "cache-key")
    assert sorted(tuple(row[k] for k in fields) for row in builds) == sorted(
        tuple(row[k] for k in fields) for row in native["strategy"]["matrix"]["include"]
    )
    assert (
        len({row["cache-key"] for row in builds})
        == len({(row["target"], row["envd-variant"]) for row in builds})
        == len(builds)
        == 9
    )
    assert required <= set(jobs["validation"]["needs"])

    reusable = yaml.safe_load(SIZE_WORKFLOW.read_text())
    build_job = reusable["jobs"]["build"]
    assert (
        reusable[True]["workflow_call"]["outputs"]["guest_artifact"]["value"]
        == "${{ jobs.build.outputs.guest_artifact }}"
    )
    assert build_job["outputs"]["guest_artifact"] == "${{ steps.upload-guest.outputs.artifact-id }}"
    steps = build_job["steps"]
    download = next(step for step in steps if step.get("uses", "").startswith("actions/download-artifact@"))
    upload = next(step for step in steps if step.get("id") == "upload-guest")
    assert (
        download["with"]["name"] == upload["with"]["name"] == "envd-size-guest-${{ inputs.target }}-${{ github.sha }}"
    )
    assert "run-id" not in download["with"] and "github-token" not in download["with"]
    assert upload["with"]["if-no-files-found"] == "error" and upload["with"]["retention-days"] == 30
    assert download["if"] == "inputs.variant == 'vm'" and upload["if"] == "inputs.upload_guest"
    measure = next(step for step in steps if step["name"] == "Measure release binary and archive size")
    report = next(step for step in steps if step["name"] == "Retain size report even on budget failure")
    assert steps.index(upload) < steps.index(measure) < steps.index(report)
    assert measure["if"] == "${{ !cancelled() && steps.release.outcome == 'success' }}"
    assert (
        "envd_size.py" in measure["run"]
        and "target/release/" in measure["run"]
        and "target/debug" not in str(build_job)
    )
    assert "continue-on-error" not in measure and report["if"] == "always()"
    assert report["uses"].startswith("actions/upload-artifact@")
    assert report["with"]["path"] == "test-results/size/report.json"
    assert report["with"]["name"] == "envd-size-${{ inputs.cache_key }}-attempt-${{ github.run_attempt }}"


def test_envd_ci_caches_pinned_runtime_and_only_saves_windows_rust_cache_on_main():
    native = yaml.safe_load(WORKFLOW.read_text())["jobs"]["daemon"]
    size = yaml.safe_load(SIZE_WORKFLOW.read_text())["jobs"]["build"]
    for job, source in ((native, "matrix"), (size, "inputs")):
        bundle = next(step for step in job["steps"] if step.get("uses") == "./.github/actions/cache-ci-microsandbox")
        assert bundle["if"] == ("matrix.envd-variant == 'vm'" if source == "matrix" else "inputs.variant == 'vm'")
        assert bundle["with"]["target"] == f"${{{{ {source}.target }}}}"
    bundle = next(step for step in yaml.safe_load(MICROSANDBOX_CACHE.read_text())["runs"]["steps"] if step.get("uses"))
    assert bundle["with"]["path"] == "~/.cache/a13n-envd/microsandbox"
    assert bundle["with"]["key"] == "${{ steps.microsandbox.outputs.key }}"
    assert "restore-keys" not in bundle["with"]
    for job in (native, size):
        cache = next(step for step in job["steps"] if step.get("uses") == "Swatinem/rust-cache@v2")
        assert cache["with"]["save-if"] == "${{ runner.os != 'Windows' || github.ref == 'refs/heads/main' }}"


def test_microsandbox_cache_key_tracks_only_the_selected_pin(tmp_path):
    steps = yaml.safe_load(MICROSANDBOX_CACHE.read_text())["runs"]["steps"]
    script = next(step["run"] for step in steps if step.get("id") == "microsandbox")
    output = tmp_path / "output"
    build = tmp_path / "crates/a13n-envd/build.rs"
    build.parent.mkdir(parents=True)
    source = (WORKFLOW.parents[2] / "crates/a13n-envd/build.rs").read_text()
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
    result = subprocess.run(
        ["make", "--dry-run", *goals], cwd=WORKFLOW.parents[2], capture_output=True, text=True, check=True
    )
    cargo = [line for line in result.stdout.splitlines() if line.startswith("cargo test ")]
    assert sum("--no-run" in line for line in cargo) == 1
    assert any("--lib eip::tests::" in line for line in cargo) == subset
    assert any("--no-run" not in line and "--lib eip::tests::" not in line for line in cargo) == full
    assert "test_generated_protocol.py" in result.stdout and "test_environments_envd.py" in result.stdout


def test_linux_ci_runs_native_accessibility_and_selects_its_fixtures():
    workflow = yaml.safe_load(WORKFLOW.read_text())
    job = workflow["jobs"]["daemon"]
    dependencies = next(step for step in job["steps"] if step["name"] == "Install Linux isolation dependency")
    for package in ["dbus-daemon", "at-spi2-core", "python3-gi", "gir1.2-gtk-3.0"]:
        assert package in dependencies["run"]
    native = next(
        step for step in job["steps"] if step["name"] == "Test native AT-SPI in an isolated desktop and user bus"
    )
    assert native["if"] == "matrix.linux && matrix.envd-variant == 'default'"
    assert native["env"]["DESKTOP_TESTS"] == "${{ steps.native.outputs.desktop-tests }}"
    assert '"$DESKTOP_TESTS" accessibility::linux --include-ignored --test-threads=1' in native["run"]
    assert "test_accessibility_linux_native.py" in native["run"]
    events = workflow.get("on", workflow.get(True))
    filters = yaml.safe_load(workflow["jobs"]["changes"]["steps"][1]["with"]["filters"])
    for path in ["dev/fixtures/linux-desktop/**", "packages/a13n-harness/tests/test_accessibility_linux_native.py"]:
        assert path in events["pull_request"]["paths"]
        assert path in events["push"]["paths"]
        assert path in filters["daemon"]


@pytest.mark.parametrize("features", ["", "vm"])
@pytest.mark.parametrize("profile,directory", [("release", "release"), ("dev", "debug")])
def test_native_accessibility_make_target_uses_the_selected_profile(features: str, profile: str, directory: str):
    completed = subprocess.run(
        ["make", "--dry-run", "accessibility-linux-test", f"ENVD_FEATURES={features}", f"ENVD_CARGO_PROFILE={profile}"],
        cwd=WORKFLOW.parents[2],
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


def test_native_accessibility_reuses_the_test_binary_without_standalone_rebuild():
    jobs = yaml.safe_load(WORKFLOW.read_text())["jobs"]
    native = next(step for step in jobs["daemon"]["steps"] if step["name"] == "Run a13n-envd tests")
    assert "cargo build" not in native["run"]
    accessibility = next(
        step
        for step in jobs["daemon"]["steps"]
        if step["name"] == "Test native AT-SPI in an isolated desktop and user bus"
    )
    assert accessibility["env"]["A13N_ENVD_TEST_BINARY"] == "${{ github.workspace }}/target/debug/a13n-envd"
    assert native["id"] == "native"
    assert "--lib --no-run --message-format=json" in native["run"]
    assert 'echo "desktop-tests=$desktop_tests" >> "$GITHUB_OUTPUT"' in native["run"]
    assert "cargo test" not in accessibility["run"]


def test_cgroup_monitoring_uses_current_tested_binary():
    job = yaml.safe_load(WORKFLOW.read_text())["jobs"]["daemon"]
    step = next(step for step in job["steps"] if step["name"] == "Test current Envd binary against real cgroup limits")
    script = step["run"]
    assert "target/release" not in script
    assert "src=$PWD/target/debug/a13n-envd,dst=/test-bin/a13n-envd,readonly" in script
    assert "--cpus=0.5 --memory=512m" in script
    assert "/tests/monitoring_linux.py /test-bin/a13n-envd" in script
