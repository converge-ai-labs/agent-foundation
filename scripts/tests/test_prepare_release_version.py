from __future__ import annotations

import contextlib
import functools
import importlib.util
import io
import os
import re
import shutil
import subprocess
import sys
import tomllib
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

REPOSITORY_ROOT = Path(__file__).parents[2]
SCRIPTS_DIR = REPOSITORY_ROOT / "scripts"
PREPARER = SCRIPTS_DIR / "prepare-release-version.py"
CHECKER = SCRIPTS_DIR / "check-release-version.py"
RELEASE_FILES = (
    Path("pyproject.toml"),
    Path("release-dependencies.toml"),
    Path("uv.lock"),
    Path("packages/a13n-harness/pyproject.toml"),
    Path("packages/a13n-stream-protocol/pyproject.toml"),
    Path("packages/a13n-harness-ui/pyproject.toml"),
    Path("packages/a13n-logging/pyproject.toml"),
    Path("packages/a13n-service/pyproject.toml"),
    Path("packages/a13n-envd-client/pyproject.toml"),
    Path("Cargo.toml"),
    Path("Cargo.lock"),
    Path("crates/a13n-envd/Cargo.toml"),
)


_WORKSPACE_UV_PACKAGES = frozenset(
    {
        "a13n-harness",
        "a13n-stream-protocol",
        "a13n-harness-ui",
        "a13n-logging",
        "a13n-service",
        "a13n-workspace",
        "a13n-envd-client",
    }
)
_WORKSPACE_CARGO_PACKAGES = frozenset({"a13n-envd"})


def _prune_lockfile(text: str, keep_names: frozenset[str]) -> bytes:
    """Keep the header, every workspace [[package]] block, and one external block from the real lockfile."""
    blocks = re.split(r"(?m)(?=^\[\[package\]\]$)", text)
    kept = [blocks[0]]
    external_kept = False
    for block in blocks[1:]:
        match = re.search(r'^name\s*=\s*"([^"]+)"', block, re.MULTILINE)
        name = match.group(1) if match else ""
        if name in keep_names:
            kept.append(block)
        elif not external_kept:
            kept.append(block)
            external_kept = True
    return "".join(kept).encode("utf-8")


@functools.cache
def _release_file_bytes(*, full_locks: bool = False) -> dict[Path, bytes]:
    data = {relative_path: (REPOSITORY_ROOT / relative_path).read_bytes() for relative_path in RELEASE_FILES}
    if not full_locks:
        data[Path("uv.lock")] = _prune_lockfile(data[Path("uv.lock")].decode("utf-8"), _WORKSPACE_UV_PACKAGES)
        data[Path("Cargo.lock")] = _prune_lockfile(data[Path("Cargo.lock")].decode("utf-8"), _WORKSPACE_CARGO_PACKAGES)
    return data


@functools.cache
def _load_script_module(script: Path):
    if str(SCRIPTS_DIR) not in sys.path:
        sys.path.insert(0, str(SCRIPTS_DIR))
    spec = importlib.util.spec_from_file_location(f"_test_{script.stem.replace('-', '_')}", script)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


@pytest.mark.parametrize(
    "manifest",
    [
        "packages/a13n-harness/pyproject.toml",
        "packages/a13n-stream-protocol/pyproject.toml",
        "packages/a13n-harness-ui/pyproject.toml",
        "packages/a13n-service/pyproject.toml",
        "examples/agent-app/pyproject.toml",
        "examples/plugins/pyproject.toml",
    ],
)
def test_pydantic_ai_dependencies_pin_the_reviewed_minor_line(manifest: str) -> None:
    project = tomllib.loads((REPOSITORY_ROOT / manifest).read_text())["project"]
    requirements = [
        requirement
        for requirement in project["dependencies"]
        if re.match(r"pydantic-ai(?:-slim)?(?:\[|[<>=!~;\s]|$)", requirement)
    ]
    assert len(requirements) == 1
    assert re.fullmatch(r"pydantic-ai(?:-slim)?(?:\[[^\]]+\])?==2\.82\.\*", requirements[0])


def copy_release_files(destination: Path, *, full_locks: bool = False) -> None:
    for relative_path, data in _release_file_bytes(full_locks=full_locks).items():
        target = destination / relative_path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(data)


def _replace_release_dependency(root: Path, component: str, dependency: str, constraint: str) -> None:
    path = root / "release-dependencies.toml"
    lines = path.read_text(encoding="utf-8").splitlines(keepends=True)
    active_table: str | None = None
    replacements = 0
    pattern = re.compile(rf'^({re.escape(dependency)}\s*=\s*")[^"]*(".*?)(\r?\n)?$')
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            active_table = stripped[1:-1]
            continue
        if active_table != component:
            continue
        match = pattern.fullmatch(line)
        if match is not None:
            lines[index] = f"{match.group(1)}{constraint}{match.group(2)}{match.group(3) or ''}"
            replacements += 1
    assert replacements == 1
    path.write_text("".join(lines), encoding="utf-8")


def select_harness_pin(root: Path, component: str, constraint: str = "==3.2.1") -> None:
    for dependency in ("a13n-harness", "a13n-stream-protocol"):
        _replace_release_dependency(root, component, dependency, constraint)


def snapshot(root: Path) -> dict[Path, bytes]:
    return {path: (root / path).read_bytes() for path in RELEASE_FILES}


def run_script(
    script: Path,
    root: Path,
    component: str,
    version: str,
) -> subprocess.CompletedProcess[str]:
    module = _load_script_module(script)
    stdout = io.StringIO()
    stderr = io.StringIO()
    previous_cwd = os.getcwd()
    previous_argv = sys.argv
    returncode = 0
    try:
        os.chdir(root)
        sys.argv = [str(script), component, version]
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(stderr):
            module.main()
    except SystemExit as exc:
        if isinstance(exc.code, int):
            returncode = exc.code
        elif exc.code is None:
            returncode = 0
        else:
            stderr.write(f"{exc.code}\n")
            returncode = 1
    finally:
        sys.argv = previous_argv
        os.chdir(previous_cwd)
    return subprocess.CompletedProcess(
        [sys.executable, str(script), component, version],
        returncode,
        stdout.getvalue(),
        stderr.getvalue(),
    )


@pytest.mark.parametrize(
    ("component", "changed_paths", "uv_packages"),
    [
        (
            "a13n-harness",
            {
                Path("uv.lock"),
                Path("packages/a13n-harness/pyproject.toml"),
                Path("packages/a13n-stream-protocol/pyproject.toml"),
            },
            {"a13n-harness", "a13n-stream-protocol"},
        ),
        (
            "a13n-harness-ui",
            {
                Path("uv.lock"),
                Path("packages/a13n-harness-ui/pyproject.toml"),
            },
            {"a13n-harness-ui"},
        ),
        (
            "a13n-logging",
            {
                Path("uv.lock"),
                Path("packages/a13n-logging/pyproject.toml"),
            },
            {"a13n-logging"},
        ),
        (
            "a13n-service",
            {
                Path("pyproject.toml"),
                Path("uv.lock"),
                Path("packages/a13n-service/pyproject.toml"),
            },
            {"a13n-service", "a13n-workspace"},
        ),
        (
            "a13n-envd",
            {
                Path("Cargo.toml"),
                Path("Cargo.lock"),
                Path("packages/a13n-envd-client/pyproject.toml"),
                Path("uv.lock"),
            },
            {"a13n-envd-client"},
        ),
    ],
)
def test_prepares_only_component_files_and_is_idempotent(
    tmp_path: Path,
    component: str,
    changed_paths: set[Path],
    uv_packages: set[str],
) -> None:
    copy_release_files(tmp_path)
    if component == "a13n-harness-ui":
        select_harness_pin(tmp_path, "a13n-harness-ui")
    before = snapshot(tmp_path)

    result = run_script(PREPARER, tmp_path, component, "9.8.7")

    assert result.returncode == 0, result.stderr
    after = snapshot(tmp_path)
    assert {path for path in RELEASE_FILES if before[path] != after[path]} == changed_paths

    expected_lock_versions = {Path("uv.lock"): uv_packages}
    if component == "a13n-envd":
        expected_lock_versions[Path("Cargo.lock")] = {"a13n-envd"}
    for lock, names in expected_lock_versions.items():
        expected = tomllib.loads(before[lock].decode())
        found = set()
        for package in expected["package"]:
            if package["name"] in names:
                found.add(package["name"])
                assert package["version"] == "0.0.0"
                package["version"] = "9.8.7"
        assert found == names
        assert tomllib.loads(after[lock].decode()) == expected

    check_result = run_script(CHECKER, tmp_path, component, "9.8.7")
    assert check_result.returncode == 0, check_result.stderr

    second_result = run_script(PREPARER, tmp_path, component, "9.8.7")
    assert second_result.returncode == 0, second_result.stderr
    assert snapshot(tmp_path) == after
    assert "no files changed" in second_result.stdout


def test_prepares_ecosystem_specific_rc_versions(tmp_path: Path) -> None:
    copy_release_files(tmp_path)
    for component in ("a13n-harness-ui", "a13n-service"):
        select_harness_pin(tmp_path, component, "==3.2.1rc4")

    for component in (
        "a13n-harness",
        "a13n-harness-ui",
        "a13n-logging",
        "a13n-service",
        "a13n-envd",
    ):
        result = run_script(PREPARER, tmp_path, component, "9.8.7-rc.2")
        assert result.returncode == 0, result.stderr
        check_result = run_script(CHECKER, tmp_path, component, "9.8.7-rc.2")
        assert check_result.returncode == 0, check_result.stderr

    harness_manifest = (tmp_path / "packages/a13n-harness/pyproject.toml").read_text()
    protocol_manifest = (tmp_path / "packages/a13n-stream-protocol/pyproject.toml").read_text()
    ui_manifest = (tmp_path / "packages/a13n-harness-ui/pyproject.toml").read_text()
    assert 'version = "9.8.7rc2"' in harness_manifest
    assert '"a13n-harness==9.8.7rc2"' in protocol_manifest
    assert 'version = "9.8.7rc2"' in ui_manifest
    assert '"a13n-harness[docker,e2b,modal]==3.2.1rc4"' in ui_manifest
    assert '"a13n-stream-protocol==3.2.1rc4"' in ui_manifest
    service_manifest = (tmp_path / "packages/a13n-service/pyproject.toml").read_text()
    assert '"a13n-harness[boxd,e2b,kubernetes]==3.2.1rc4"' in service_manifest
    assert '"a13n-stream-protocol==3.2.1rc4"' in service_manifest
    assert 'version = "9.8.7rc2"' in (tmp_path / "packages/a13n-logging/pyproject.toml").read_text()
    assert 'version = "9.8.7rc2"' in (tmp_path / "pyproject.toml").read_text()
    assert 'version = "9.8.7-rc.2"' in (tmp_path / "Cargo.toml").read_text()
    assert 'version = "9.8.7rc2"' in (tmp_path / "packages/a13n-envd-client/pyproject.toml").read_text()


@pytest.mark.parametrize("logging_version", ["2.3.4", "2.3.4-rc.1"])
def test_logging_and_service_release_independently(tmp_path: Path, logging_version: str) -> None:
    copy_release_files(tmp_path)
    for component, version in (("a13n-logging", logging_version), ("a13n-service", "9.8.7")):
        result = run_script(PREPARER, tmp_path, component, version)
        assert result.returncode == 0, result.stderr

    for component, version in (("a13n-logging", logging_version), ("a13n-service", "9.8.7")):
        result = run_script(CHECKER, tmp_path, component, version)
        assert result.returncode == 0, result.stderr

    result = run_script(PREPARER, tmp_path, "a13n-logging", "3.0.0")
    assert result.returncode == 0, result.stderr
    result = run_script(CHECKER, tmp_path, "a13n-service", "9.8.7")
    assert result.returncode == 0, result.stderr
    mismatch = run_script(CHECKER, tmp_path, "a13n-logging", logging_version)
    assert mismatch.returncode != 0
    assert "packages/a13n-logging/pyproject.toml: 3.0.0" in mismatch.stderr
    assert "uv.lock package a13n-logging: 3.0.0" in mismatch.stderr


def test_release_sequence_preserves_consumer_requirements(tmp_path: Path) -> None:
    from packaging.requirements import Requirement

    copy_release_files(tmp_path)
    harness_version = "1.0.0"
    for component in ("a13n-harness-ui", "a13n-service"):
        select_harness_pin(tmp_path, component, f"=={harness_version}")
    envd_requirement = ">=1.0.0,<1.1.0"
    logging_requirement = ">=1.0.0,<2.0.0"
    for component in ("a13n-harness", "a13n-harness-ui", "a13n-service"):
        _replace_release_dependency(tmp_path, component, "a13n-envd-client", envd_requirement)
        _replace_release_dependency(tmp_path, component, "a13n-logging", logging_requirement)
    releases = (
        ("a13n-envd", "1.0.0"),
        ("a13n-logging", "1.0.0"),
        ("a13n-harness", harness_version),
        ("a13n-harness-ui", "1.0.0"),
        ("a13n-service", "1.0.0"),
    )
    for component, version in releases:
        prepared = run_script(PREPARER, tmp_path, component, version)
        assert prepared.returncode == 0, prepared.stderr
    for component, version in releases:
        checked = run_script(CHECKER, tmp_path, component, version)
        assert checked.returncode == 0, checked.stderr

    released_versions = dict(releases)
    released_versions["a13n-envd-client"] = released_versions["a13n-envd"]
    released_versions["a13n-stream-protocol"] = released_versions["a13n-harness"]
    for package in ("a13n-harness", "a13n-harness-ui", "a13n-service"):
        manifest = tomllib.loads((tmp_path / f"packages/{package}/pyproject.toml").read_text())
        assert f"a13n-envd-client{envd_requirement}" in manifest["project"]["dependencies"]
        assert f"a13n-logging{logging_requirement}" in manifest["project"]["dependencies"]
        for dependency in manifest["project"]["dependencies"]:
            requirement = Requirement(dependency)
            if requirement.name in released_versions:
                assert released_versions[requirement.name] in requirement.specifier, dependency
        if package in {"a13n-harness-ui", "a13n-service"}:
            harness = next(dep for dep in manifest["project"]["dependencies"] if dep.startswith("a13n-harness"))
            pin = f"=={released_versions['a13n-harness']}"
            assert harness.endswith(pin)
            assert f"a13n-stream-protocol{pin}" in manifest["project"]["dependencies"]


@pytest.mark.parametrize(
    ("constraint", "component"),
    [
        ("0.0.0", "a13n-service"),
        (">=0.1.0,<0.2.0", "a13n-harness-ui"),
        ("==0.0.0", "a13n-service"),
        ("==0.19.*", "a13n-harness-ui"),
        ("==0.19.1-rc.1", "a13n-service"),
        ("==0.19.1.dev1", "a13n-harness-ui"),
    ],
)
def test_consumer_release_requires_exact_pin_without_writing(tmp_path: Path, constraint: str, component: str) -> None:
    copy_release_files(tmp_path)
    select_harness_pin(tmp_path, component, constraint)
    before = snapshot(tmp_path)

    result = run_script(PREPARER, tmp_path, component, "9.8.7")

    assert result.returncode != 0
    assert result.stderr
    assert snapshot(tmp_path) == before


def test_checker_rejects_harness_dependency_drift(tmp_path: Path) -> None:
    copy_release_files(tmp_path)
    prepare_result = run_script(PREPARER, tmp_path, "a13n-harness", "9.8.7")
    assert prepare_result.returncode == 0, prepare_result.stderr

    manifest = tmp_path / "packages/a13n-stream-protocol/pyproject.toml"
    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace(
            '"a13n-harness==9.8.7"',
            '"a13n-harness>=9.8.7"',
        ),
        encoding="utf-8",
    )

    result = run_script(CHECKER, tmp_path, "a13n-harness", "9.8.7")

    assert result.returncode != 0
    assert "dependency a13n-harness==9.8.7" in result.stderr


@pytest.mark.parametrize("component", ["a13n-harness-ui", "a13n-service"])
def test_checker_rejects_consumer_dependency_drift(tmp_path: Path, component: str) -> None:
    copy_release_files(tmp_path)
    select_harness_pin(tmp_path, component)
    prepare_result = run_script(PREPARER, tmp_path, component, "9.8.7")
    assert prepare_result.returncode == 0, prepare_result.stderr

    manifest = tmp_path / f"packages/{component}/pyproject.toml"
    manifest.write_text(
        manifest.read_text(encoding="utf-8").replace(
            '"a13n-stream-protocol==3.2.1"',
            '"a13n-stream-protocol==3.2.2"',
        ),
        encoding="utf-8",
    )

    result = run_script(CHECKER, tmp_path, component, "9.8.7")

    assert result.returncode != 0
    assert "dependency a13n-stream-protocol==3.2.1" in result.stderr


def test_rejects_invalid_version_without_writing(tmp_path: Path) -> None:
    copy_release_files(tmp_path)
    before = snapshot(tmp_path)

    result = run_script(PREPARER, tmp_path, "a13n-service", "v1.2.3")

    assert result.returncode != 0
    assert "Release version must use X.Y.Z or X.Y.Z-rc.N syntax" in result.stderr
    assert snapshot(tmp_path) == before


def test_validates_all_targets_before_writing(tmp_path: Path) -> None:
    copy_release_files(tmp_path)
    lock_path = tmp_path / "uv.lock"
    lock_path.write_text(
        lock_path.read_text().replace('name = "a13n-service"', 'name = "missing-service"'),
        encoding="utf-8",
    )
    before = snapshot(tmp_path)

    result = run_script(PREPARER, tmp_path, "a13n-service", "9.8.7")

    assert result.returncode != 0
    assert "package a13n-service" in result.stderr
    assert snapshot(tmp_path) == before


def test_requires_a13n_envd_workspace_version_inheritance(tmp_path: Path) -> None:
    copy_release_files(tmp_path)
    manifest_path = tmp_path / "crates/a13n-envd/Cargo.toml"
    manifest_path.write_text(
        manifest_path.read_text(encoding="utf-8").replace(
            "version.workspace = true",
            'version = "0.0.0"',
        ),
        encoding="utf-8",
    )
    before = snapshot(tmp_path)

    result = run_script(PREPARER, tmp_path, "a13n-envd", "9.8.7")

    assert result.returncode != 0
    assert "package.version.workspace = true" in result.stderr
    assert snapshot(tmp_path) == before


@pytest.mark.parametrize("component", ["a13n-harness-ui", "a13n-service"])
def test_mismatched_consumer_pins_are_blocked_without_writes(tmp_path: Path, component: str) -> None:
    copy_release_files(tmp_path)
    _replace_release_dependency(tmp_path, component, "a13n-harness", "==9.0.0")
    before = snapshot(tmp_path)
    result = run_script(PREPARER, tmp_path, component, "9.8.7")
    assert result.returncode != 0
    assert "same requirement" in result.stderr
    assert snapshot(tmp_path) == before


@pytest.mark.parametrize(
    ("component", "manifest", "dependency", "constraint"),
    [
        ("a13n-harness", "a13n-harness", "a13n-envd-client", ">=0.12.1,<0.13.0"),
        ("a13n-harness", "a13n-harness", "a13n-logging", ">=0.2.0,<0.3.0"),
        ("a13n-harness-ui", "a13n-harness-ui", "a13n-logging", ">=0.2.0,<0.3.0"),
        ("a13n-service", "a13n-service", "a13n-logging", ">=0.2.0,<0.3.0"),
        ("a13n-service", "a13n-service", "a13n-envd-client", ">=0.12.1,<0.13.0"),
        ("a13n-harness-ui", "a13n-harness-ui", "a13n-envd-client", ">=0.12.1,<0.13.0"),
    ],
)
def test_independent_dependency_ranges_are_injected_and_checked(
    tmp_path: Path, component: str, manifest: str, dependency: str, constraint: str
) -> None:
    copy_release_files(tmp_path)
    _replace_release_dependency(tmp_path, component, dependency, constraint)
    result = run_script(PREPARER, tmp_path, component, "9.8.7")
    assert result.returncode == 0, result.stderr
    path = tmp_path / "packages" / manifest / "pyproject.toml"
    requirement = f'"{dependency}{constraint}"'
    assert requirement in path.read_text()
    path.write_text(path.read_text().replace(requirement, f'"{dependency}"'))
    checked = run_script(CHECKER, tmp_path, component, "9.8.7")
    assert checked.returncode != 0
    assert f"dependency {dependency}{constraint}" in checked.stderr


@pytest.mark.parametrize(
    "constraint", [">=0.0.5,<=0.1.0", ">=0.0.5,<0.0.4", ">=0.0.5.dev1,<0.1.0", ">=0.0.5-rc.1,<0.1.0"]
)
def test_invalid_independent_dependency_policy_is_atomic(tmp_path: Path, constraint: str) -> None:
    copy_release_files(tmp_path)
    _replace_release_dependency(tmp_path, "a13n-harness", "a13n-envd-client", constraint)
    before = snapshot(tmp_path)
    result = run_script(PREPARER, tmp_path, "a13n-harness", "9.8.7")
    assert result.returncode != 0
    assert snapshot(tmp_path) == before


def test_range_order_is_normalized_without_changing_policy(tmp_path: Path) -> None:
    copy_release_files(tmp_path)
    _replace_release_dependency(tmp_path, "a13n-harness", "a13n-envd-client", "<0.9.0,>=0.8.5")
    path = tmp_path / "packages/a13n-harness/pyproject.toml"
    result = run_script(PREPARER, tmp_path, "a13n-harness", "9.8.7")
    assert result.returncode == 0, result.stderr
    assert '"a13n-envd-client>=0.8.5,<0.9.0"' in path.read_text()


@pytest.fixture(scope="module")
def _ui_export_results(
    request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory
) -> dict[str, tuple[subprocess.CompletedProcess[str], dict[Path, bytes], dict[Path, bytes]]]:
    module_path = Path(__file__).resolve()
    versions = [
        item.callspec.params["version"]
        for item in request.session.items
        if Path(item.path).resolve() == module_path
        and item.originalname == "test_prepared_ui_release_exports_locked_provider_dependencies"
    ]
    if not versions:
        return {}
    base = tmp_path_factory.mktemp("ui-export")
    prepared_dirs: list[tuple[str, Path, dict[Path, bytes]]] = []
    for version in versions:
        work = base / version
        work.mkdir()
        copy_release_files(work, full_locks=True)
        result = run_script(PREPARER, work, "a13n-harness-ui", version)
        assert result.returncode == 0, result.stderr
        prepared_dirs.append((version, work, snapshot(work)))

    def _run_export(work: Path) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [
                "uv",
                "export",
                "--locked",
                "--offline",
                "--package",
                "a13n-harness-ui",
                "--no-dev",
                "--no-emit-workspace",
                "--no-hashes",
                "--no-header",
                "--no-annotate",
            ],
            cwd=work,
            check=False,
            capture_output=True,
            text=True,
        )

    with ThreadPoolExecutor(max_workers=len(prepared_dirs)) as pool:
        futures = {version: (pool.submit(_run_export, work), work, before) for version, work, before in prepared_dirs}
        return {
            version: (future.result(), before, snapshot(work)) for version, (future, work, before) in futures.items()
        }


@pytest.mark.parametrize("version", ["9.8.7", "9.8.7-rc.2"])
def test_prepared_ui_release_exports_locked_provider_dependencies(_ui_export_results, version: str) -> None:
    exported, before, after = _ui_export_results[version]

    assert exported.returncode == 0, exported.stderr
    assert after == before
    for package in ("docker", "e2b", "modal"):
        assert re.search(rf"^{package}==", exported.stdout, re.MULTILINE)


@pytest.mark.parametrize("version", ["9.8.7", "9.8.7-rc.2"])
def test_same_group_pins_preserve_extras(tmp_path: Path, version: str) -> None:
    copy_release_files(tmp_path)
    manifest = tmp_path / "packages/a13n-stream-protocol/pyproject.toml"
    manifest.write_text(manifest.read_text().replace('"a13n-harness",', '"a13n-harness[docker]",'))

    result = run_script(PREPARER, tmp_path, "a13n-harness", version)

    assert result.returncode == 0, result.stderr
    python_version = version.replace("-rc.", "rc")
    assert f'"a13n-harness[docker]=={python_version}"' in manifest.read_text()
    checked = run_script(CHECKER, tmp_path, "a13n-harness", version)
    assert checked.returncode == 0, checked.stderr


@pytest.mark.parametrize("component", ["a13n-service", "a13n-harness-ui"])
def test_consumer_contract_line_is_injected_without_changing_source_versions(tmp_path: Path, component: str) -> None:
    copy_release_files(tmp_path)
    source_path = tmp_path / f"packages/{component}/pyproject.toml"
    source = tomllib.loads(source_path.read_text())
    assert source["project"]["version"] == "0.0.0"
    assert "release-dependencies" not in source.get("tool", {}).get("a13n", {})
    release_requirements = tomllib.loads((tmp_path / "release-dependencies.toml").read_text())[component]
    requirement = release_requirements["a13n-harness"]
    assert requirement.startswith("==")
    assert release_requirements["a13n-stream-protocol"] == requirement
    version = "1.2.3"
    source_requirement = next(
        item for item in source["project"]["dependencies"] if item.split("[")[0] == "a13n-harness"
    )
    assert ">=" not in source_requirement
    assert "==" not in source_requirement
    result = run_script(PREPARER, tmp_path, component, version)
    assert result.returncode == 0, result.stderr
    prepared = tomllib.loads(source_path.read_text())
    assert source_requirement + requirement in prepared["project"]["dependencies"]
    assert "a13n-stream-protocol" + requirement in prepared["project"]["dependencies"]
    checked = run_script(CHECKER, tmp_path, component, version)
    assert checked.returncode == 0, checked.stderr


def test_release_dependencies_rejects_unexpected_tables_and_keys() -> None:
    from scripts.release_version import ReleaseVersionError, parse_release_dependencies

    base = (REPOSITORY_ROOT / "release-dependencies.toml").read_text(encoding="utf-8")
    assert set(parse_release_dependencies(base)) == {"a13n-harness", "a13n-harness-ui", "a13n-service"}

    with pytest.raises(ReleaseVersionError, match="tables"):
        parse_release_dependencies(base + '\n[extra]\na13n-logging = ">=0.2.0,<0.3.0"\n')

    with pytest.raises(ReleaseVersionError, match="keys"):
        parse_release_dependencies(re.sub(r"(?m)^a13n-logging = .*\n", "", base, count=1))


def _replace_dep_text(text: str, component: str, dependency: str, constraint: str) -> str:
    lines = text.splitlines(keepends=True)
    active_table: str | None = None
    replacements = 0
    pattern = re.compile(rf'^({re.escape(dependency)}\s*=\s*")[^"]*(".*?)(\r?\n)?$')
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            active_table = stripped[1:-1]
            continue
        if active_table != component:
            continue
        match = pattern.fullmatch(line)
        if match is not None:
            lines[index] = f"{match.group(1)}{constraint}{match.group(2)}{match.group(3) or ''}"
            replacements += 1
    assert replacements == 1
    return "".join(lines)


def _fi_data(text: str) -> str:
    encoded = text.encode("utf-8")
    return f"data {len(encoded)}\n{text}\n"


_PIN_CONSUMER_CASES: list[tuple[dict[str, str], tuple[str, ...], tuple[str, ...]]] = [
    ({}, (), ()),
    ({"a13n-harness-ui": "==0.43.2"}, (), ("a13n-harness-ui",)),
    ({"a13n-service": "==0.44.0"}, (), ("a13n-service",)),
    ({"a13n-harness-ui": "==1.0.0", "a13n-service": "==1.0.0"}, (), ("a13n-harness-ui", "a13n-service")),
    ({"a13n-harness-ui": "==0.44.0rc1", "a13n-service": "==0.44.0rc1"}, (), ("a13n-harness-ui", "a13n-service")),
    ({}, ("a13n-harness-ui",), ("a13n-harness-ui",)),
    ({}, ("a13n-service",), ("a13n-service",)),
    ({"a13n-service": "==0.44.0"}, ("a13n-harness-ui",), ("a13n-harness-ui", "a13n-service")),
]


@pytest.fixture(scope="module")
def _pin_repos(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, dict[str, str]]:
    """Build all harness-pin consumer push & merge topologies in one git fast-import."""
    root = tmp_path_factory.mktemp("pin-repos")
    subprocess.run(["git", "init", "--quiet", "--initial-branch=main"], cwd=root, check=True)
    raw_deps = (REPOSITORY_ROOT / "release-dependencies.toml").read_text(encoding="utf-8")
    base_deps = raw_deps
    for consumer in ("a13n-harness-ui", "a13n-service"):
        for dep in ("a13n-harness", "a13n-stream-protocol"):
            base_deps = _replace_dep_text(base_deps, consumer, dep, "==0.43.1")

    stream = [
        "commit refs/heads/base\n",
        "mark :1\n",
        "committer Test <test@example.com> 1700000000 +0000\n",
        _fi_data("base"),
        "M 100644 inline README.md\n",
        _fi_data("base\n"),
        "M 100644 inline release-dependencies.toml\n",
        _fi_data(base_deps),
    ]
    for consumer in ("a13n-harness-ui", "a13n-service"):
        stream.extend(
            [f"M 100644 inline packages/{consumer}/pyproject.toml\n", _fi_data("[project]\ndependencies = []\n")]
        )
    mark = 2
    ref_names = ["refs/heads/base"]
    for idx, (edits, manifests, _expected) in enumerate(_PIN_CONSUMER_CASES):
        edited = base_deps
        for consumer, pin in edits.items():
            for dep in ("a13n-harness", "a13n-stream-protocol"):
                edited = _replace_dep_text(edited, consumer, dep, pin)
        if not edits and not manifests:
            edited = _replace_dep_text(edited, "a13n-harness", "a13n-envd-client", ">=0.8.99,<0.9.0")
        manifest_changes = []
        for consumer in manifests:
            manifest_changes.extend(
                [
                    f"M 100644 inline packages/{consumer}/pyproject.toml\n",
                    _fi_data('[project]\ndependencies = ["pydantic-ai>=2,<3"]\n'),
                ]
            )
        bump_mark = mark
        merge_mark = mark + 1
        mark += 2
        bump_ref = f"refs/heads/bump-{idx}"
        merge_ref = f"refs/heads/merge-{idx}"
        stream.extend(
            [
                f"commit {bump_ref}\n",
                f"mark :{bump_mark}\n",
                f"committer Test <test@example.com> {1700000000 + bump_mark} +0000\n",
                _fi_data("update release dependencies"),
                "from :1\n",
                "M 100644 inline release-dependencies.toml\n",
                _fi_data(edited),
                *manifest_changes,
                f"commit {merge_ref}\n",
                f"mark :{merge_mark}\n",
                f"committer Test <test@example.com> {1700000000 + merge_mark} +0000\n",
                _fi_data("merge bump"),
                "from :1\n",
                f"merge :{bump_mark}\n",
                "M 100644 inline release-dependencies.toml\n",
                _fi_data(edited),
                *manifest_changes,
            ]
        )
        ref_names.extend([bump_ref, merge_ref])

    # Initial-file, unrelated-change, and mismatched-pin chain.
    mismatched_deps = _replace_dep_text(raw_deps, "a13n-service", "a13n-harness", "==9.9.9")
    stream.extend(
        [
            "commit refs/heads/init-base\n",
            f"mark :{mark}\n",
            f"committer Test <test@example.com> {1700000000 + mark} +0000\n",
            _fi_data("base"),
            "M 100644 inline README.md\n",
            _fi_data("base\n"),
            "commit refs/heads/init-added\n",
            f"mark :{mark + 1}\n",
            f"committer Test <test@example.com> {1700000001 + mark} +0000\n",
            _fi_data("add release-dependencies.toml"),
            f"from :{mark}\n",
            "M 100644 inline release-dependencies.toml\n",
            _fi_data(raw_deps),
            "commit refs/heads/init-unrelated\n",
            f"mark :{mark + 2}\n",
            f"committer Test <test@example.com> {1700000002 + mark} +0000\n",
            _fi_data("unrelated"),
            f"from :{mark + 1}\n",
            "M 100644 inline README.md\n",
            _fi_data("unrelated\n"),
            "commit refs/heads/init-mismatch\n",
            f"mark :{mark + 3}\n",
            f"committer Test <test@example.com> {1700000003 + mark} +0000\n",
            _fi_data("mismatched pin"),
            f"from :{mark + 2}\n",
            "M 100644 inline release-dependencies.toml\n",
            _fi_data(mismatched_deps),
        ]
    )
    ref_names.extend(
        ["refs/heads/init-base", "refs/heads/init-added", "refs/heads/init-unrelated", "refs/heads/init-mismatch"]
    )
    subprocess.run(["git", "fast-import", "--quiet"], cwd=root, input="".join(stream), text=True, check=True)
    shas = subprocess.check_output(["git", "rev-parse", *ref_names], cwd=root, text=True).splitlines()
    return root, dict(zip(ref_names, shas, strict=True))


@pytest.fixture(scope="module")
def _pin_consumer_results(
    request: pytest.FixtureRequest,
    tmp_path_factory: pytest.TempPathFactory,
    _pin_repos: tuple[Path, dict[str, str]],
) -> dict[str, object]:
    """Evaluate all selected harness-pin git diff cases concurrently in isolated lightweight copies."""
    from scripts.release_version import ReleaseVersionError, changed_harness_pin_consumers

    module_path = Path(__file__).resolve()
    template_repo, refs = _pin_repos
    work_root = tmp_path_factory.mktemp("pin-consumer-runs")

    def _run_case(name: str, params: dict, work: Path) -> object:
        repo = work / "repo"
        shutil.copytree(template_repo, repo)
        if name == "test_changed_harness_pin_consumers_on_push_and_pull_request":
            idx = _PIN_CONSUMER_CASES.index((params["edits"], params["manifests"], params["expected"]))
            base_sha = refs["refs/heads/base"]
            (repo / ".git/HEAD").write_text(f"ref: refs/heads/bump-{idx}\n", encoding="utf-8")
            push_res = changed_harness_pin_consumers(repo, event_name="push", before_push=base_sha)
            dispatch_res = changed_harness_pin_consumers(repo, event_name="workflow_dispatch")
            (repo / ".git/HEAD").write_text(f"ref: refs/heads/merge-{idx}\n", encoding="utf-8")
            pr_res = changed_harness_pin_consumers(repo, event_name="pull_request")
            return push_res, dispatch_res, pr_res
        if name == "test_changed_harness_pin_consumers_handles_initial_file_and_invalid_pins":
            (repo / ".git/HEAD").write_text("ref: refs/heads/init-added\n", encoding="utf-8")
            added = changed_harness_pin_consumers(repo, event_name="push", before_push=refs["refs/heads/init-base"])
            (repo / ".git/HEAD").write_text("ref: refs/heads/init-unrelated\n", encoding="utf-8")
            unrelated = changed_harness_pin_consumers(
                repo, event_name="push", before_push=refs["refs/heads/init-added"]
            )
            (repo / ".git/HEAD").write_text("ref: refs/heads/init-mismatch\n", encoding="utf-8")
            err: Exception | None = None
            try:
                changed_harness_pin_consumers(repo, event_name="push", before_push=refs["refs/heads/init-unrelated"])
            except ReleaseVersionError as exc:
                err = exc
            return added, unrelated, err
        raise AssertionError(f"Unexpected task: {name}")

    target_names = {
        "test_changed_harness_pin_consumers_on_push_and_pull_request",
        "test_changed_harness_pin_consumers_handles_initial_file_and_invalid_pins",
    }
    tasks: list[tuple[str, str, dict, Path]] = []
    for idx, item in enumerate(request.session.items):
        if Path(item.path).resolve() != module_path or item.originalname not in target_names:
            continue
        callspec = getattr(item, "callspec", None)
        params = dict(callspec.params) if callspec is not None else {}
        work = work_root / f"case-{idx}"
        work.mkdir()
        tasks.append((item.nodeid, item.originalname, params, work))
    if not tasks:
        return {}
    with ThreadPoolExecutor(max_workers=len(tasks)) as pool:
        futures = {nodeid: pool.submit(_run_case, name, params, work) for nodeid, name, params, work in tasks}
        return {nodeid: future.result() for nodeid, future in futures.items()}


@pytest.mark.parametrize(("edits", "manifests", "expected"), _PIN_CONSUMER_CASES)
def test_changed_harness_pin_consumers_on_push_and_pull_request(
    request: pytest.FixtureRequest,
    _pin_consumer_results: dict[str, object],
    edits: dict[str, str],
    manifests: tuple[str, ...],
    expected: tuple[str, ...],
) -> None:
    push_res, dispatch_res, pr_res = _pin_consumer_results[request.node.nodeid]  # type: ignore[misc]
    assert push_res == expected
    assert dispatch_res == ()
    assert pr_res == expected


@pytest.mark.parametrize("pin_on_base", [True, False], ids=["base-only-pin", "earlier-pr-pin"])
def test_changed_harness_pin_consumers_on_pull_request_synchronize(tmp_path: Path, pin_on_base: bool) -> None:
    from scripts.release_version import changed_harness_pin_consumers

    def git(*args: str) -> str:
        return subprocess.check_output(
            ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", "-c", "commit.gpgsign=false", *args],
            cwd=tmp_path,
            text=True,
        ).strip()

    git("init", "--quiet", "--initial-branch=main")
    release_pins = tmp_path / "release-dependencies.toml"
    initial = (REPOSITORY_ROOT / release_pins.name).read_text(encoding="utf-8")
    release_pins.write_text(initial, encoding="utf-8")
    git("add", release_pins.name)
    git("commit", "--quiet", "-m", "Initial release pins")
    git("branch", "pull-head")

    if not pin_on_base:
        git("switch", "--quiet", "pull-head")
    updated = initial
    for dep in ("a13n-harness", "a13n-stream-protocol"):
        updated = _replace_dep_text(updated, "a13n-harness-ui", dep, "==4.5.6")
    release_pins.write_text(updated, encoding="utf-8")
    git("commit", "--quiet", "-am", "Update Harness UI pins")

    if pin_on_base:
        git("switch", "--quiet", "pull-head")
    readme = tmp_path / "README.md"
    readme.write_text("Initial pull request documentation.\n", encoding="utf-8")
    git("add", readme.name)
    git("commit", "--quiet", "-m", "Add documentation")
    before = git("rev-parse", "HEAD")
    readme.write_text("Updated pull request documentation.\n", encoding="utf-8")
    git("commit", "--quiet", "-am", "Update documentation")
    git("switch", "--quiet", "main")
    git("merge", "--quiet", "--no-ff", "--no-edit", "pull-head")

    expected = () if pin_on_base else ("a13n-harness-ui",)
    assert changed_harness_pin_consumers(tmp_path, event_name="pull_request", before_push=before) == expected


@pytest.mark.parametrize(
    "sdk_bumps,advance_pin,expected",
    [
        ((), False, ("a13n-harness-ui", "a13n-service")),
        (("a13n-harness",), False, ()),
        (("a13n-stream-protocol",), False, ()),
        (("a13n-harness", "a13n-stream-protocol"), True, ("a13n-service",)),
    ],
    ids=["consumer-only", "harness-line", "stream-protocol-line", "shared-line-and-advanced-pin"],
)
def test_published_harness_smoke_selection_on_sdk_minor_change(tmp_path, sdk_bumps, advance_pin, expected) -> None:
    from scripts.release_version import changed_harness_pin_consumers

    def git(*args: str) -> str:
        return subprocess.check_output(
            ["git", "-c", "user.name=Test", "-c", "user.email=test@example.com", "-c", "commit.gpgsign=false", *args],
            cwd=tmp_path,
            text=True,
        ).strip()

    def manifest(component: str, line: str) -> None:
        package = "pydantic-ai[retries]" if component == "a13n-harness" else "pydantic-ai-slim"
        path = tmp_path / "packages" / component / "pyproject.toml"
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(f'[project]\ndependencies = ["{package}=={line}.*"]\n', encoding="utf-8")

    git("init", "--quiet", "--initial-branch=main")
    consumers = ("a13n-harness-ui", "a13n-service")
    for component in ("a13n-harness", "a13n-stream-protocol", *consumers):
        manifest(component, "2.17")
    pins = tmp_path / "release-dependencies.toml"
    original = (REPOSITORY_ROOT / pins.name).read_text(encoding="utf-8")
    pins.write_text(original, encoding="utf-8")
    git("add", ".")
    git("commit", "--quiet", "-m", "Baseline")
    base = git("rev-parse", "HEAD")

    for component in (*sdk_bumps, *consumers):
        manifest(component, "2.18")
    if advance_pin:
        updated = original
        for package in ("a13n-harness", "a13n-stream-protocol"):
            updated = _replace_dep_text(updated, "a13n-service", package, "==4.5.6")
        pins.write_text(updated, encoding="utf-8")
    git("commit", "--quiet", "-am", "Change SDK constraints")

    assert changed_harness_pin_consumers(tmp_path, event_name="push", before_push=base) == expected


def test_changed_harness_pin_consumers_handles_initial_file_and_invalid_pins(
    request: pytest.FixtureRequest,
    _pin_consumer_results: dict[str, object],
) -> None:
    from scripts.release_version import ReleaseVersionError

    added, unrelated, err = _pin_consumer_results[request.node.nodeid]  # type: ignore[misc]
    assert added == ("a13n-harness-ui", "a13n-service")
    assert unrelated == ()
    assert isinstance(err, ReleaseVersionError)
    assert "same requirement" in str(err)
