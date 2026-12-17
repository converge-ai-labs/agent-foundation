from __future__ import annotations

import argparse
import os
import re
import stat
import subprocess
import tempfile
import tomllib
from dataclasses import dataclass
from pathlib import Path

COMPONENTS = (
    "a13n-harness",
    "a13n-harness-ui",
    "a13n-logging",
    "a13n-service",
    "a13n-envd",
)
HARNESS_MANIFEST = Path("packages/a13n-harness/pyproject.toml")
HARNESS_PACKAGE = "a13n-harness"
STREAM_PROTOCOL_MANIFEST = Path("packages/a13n-stream-protocol/pyproject.toml")
HARNESS_MANIFESTS = (
    HARNESS_MANIFEST,
    STREAM_PROTOCOL_MANIFEST,
)
HARNESS_PACKAGES = (
    HARNESS_PACKAGE,
    "a13n-stream-protocol",
)
HARNESS_UI_MANIFEST = Path("packages/a13n-harness-ui/pyproject.toml")
HARNESS_UI_PACKAGE = "a13n-harness-ui"
RELEASE_DEPENDENCIES_FILE = Path("release-dependencies.toml")
LOGGING_MANIFEST = Path("packages/a13n-logging/pyproject.toml")
LOGGING_PACKAGE = "a13n-logging"
A13N_SERVICE_MANIFEST = Path("packages/a13n-service/pyproject.toml")
A13N_SERVICE_PACKAGE = "a13n-service"
A13N_SERVICE_MANIFESTS = (
    Path("pyproject.toml"),
    A13N_SERVICE_MANIFEST,
)
A13N_SERVICE_PACKAGES = (
    "a13n-workspace",
    A13N_SERVICE_PACKAGE,
)
ROOT_UV_LOCK = Path("uv.lock")
A13N_ENVD_WORKSPACE_MANIFEST = Path("Cargo.toml")
A13N_ENVD_MANIFEST = Path("crates/a13n-envd/Cargo.toml")
A13N_ENVD_LOCK = Path("Cargo.lock")
A13N_ENVD_CLIENT_MANIFEST = Path("packages/a13n-envd-client/pyproject.toml")
A13N_ENVD_CLIENT_PACKAGE = "a13n-envd-client"
HARNESS_PIN_CONSUMERS = (
    HARNESS_UI_PACKAGE,
    A13N_SERVICE_PACKAGE,
)
_EXPECTED_RELEASE_DEPENDENCIES: dict[str, tuple[str, ...]] = {
    HARNESS_PACKAGE: (LOGGING_PACKAGE, A13N_ENVD_CLIENT_PACKAGE),
    HARNESS_UI_PACKAGE: (*HARNESS_PACKAGES, LOGGING_PACKAGE, A13N_ENVD_CLIENT_PACKAGE),
    A13N_SERVICE_PACKAGE: (*HARNESS_PACKAGES, LOGGING_PACKAGE, A13N_ENVD_CLIENT_PACKAGE),
}
_RELEASE_DEPENDENCY_MANIFESTS: dict[str, Path] = {
    HARNESS_PACKAGE: HARNESS_MANIFEST,
    HARNESS_UI_PACKAGE: HARNESS_UI_MANIFEST,
    A13N_SERVICE_PACKAGE: A13N_SERVICE_MANIFEST,
}
RELEASE_VERSION_PATTERN = re.compile(
    r"(?P<major>0|[1-9][0-9]*)\."
    r"(?P<minor>0|[1-9][0-9]*)\."
    r"(?P<patch>0|[1-9][0-9]*)"
    r"(?:-rc\.(?P<rc>[1-9][0-9]*))?"
)
_VERSION_LINE_PATTERN = re.compile(r'^(\s*version\s*=\s*")[^"]*(".*?)(\r?\n)?$')
_DEPENDENCY_LINE_PATTERN = re.compile(r'^(?P<prefix>\s*")(?P<requirement>[^"]+)(?P<suffix>".*?)(?P<newline>\r?\n)?$')
_PYDANTIC_AI_MINOR_LINE = re.compile(r"pydantic-ai(?:-slim)?(?:\[[^\]]+\])?\s*==\s*(\d+\.\d+)\.\*\s*")


class ReleaseVersionError(ValueError):
    pass


@dataclass(frozen=True)
class ReleaseVersion:
    major: int
    minor: int
    patch: int
    rc: int | None

    @property
    def canonical(self) -> str:
        base = f"{self.major}.{self.minor}.{self.patch}"
        if self.rc is None:
            return base
        return f"{base}-rc.{self.rc}"

    @property
    def python_package(self) -> str:
        if self.rc is None:
            return self.canonical
        return f"{self.major}.{self.minor}.{self.patch}rc{self.rc}"

    @property
    def is_prerelease(self) -> bool:
        return self.rc is not None

    @property
    def precedence_key(self) -> tuple[int, int, int, int, int]:
        if self.rc is None:
            return self.major, self.minor, self.patch, 1, 0
        return self.major, self.minor, self.patch, 0, self.rc


def parse_release_version(version: str) -> ReleaseVersion:
    match = RELEASE_VERSION_PATTERN.fullmatch(version)
    if match is None:
        raise ReleaseVersionError(f"Release version must use X.Y.Z or X.Y.Z-rc.N syntax: {version}")
    rc = match.group("rc")
    return ReleaseVersion(
        major=int(match.group("major")),
        minor=int(match.group("minor")),
        patch=int(match.group("patch")),
        rc=int(rc) if rc is not None else None,
    )


def validate_version_syntax(version: str) -> None:
    parse_release_version(version)


def python_package_version(version: str) -> str:
    return parse_release_version(version).python_package


def _load_toml(root: Path, relative_path: Path) -> dict[str, object]:
    path = root / relative_path
    try:
        with path.open("rb") as file:
            return tomllib.load(file)
    except (OSError, tomllib.TOMLDecodeError) as error:
        raise ReleaseVersionError(f"Cannot read TOML from {relative_path}: {error}") from error


def _mapping(value: object, label: str) -> dict[str, object]:
    if not isinstance(value, dict):
        raise ReleaseVersionError(f"Missing {label}")
    return value


def _string(value: object, label: str) -> str:
    if not isinstance(value, str):
        raise ReleaseVersionError(f"Missing {label}")
    return value


def _project_version(root: Path, relative_path: Path) -> str:
    project = _mapping(_load_toml(root, relative_path).get("project"), f"project.version in {relative_path}")
    return _string(project.get("version"), f"project.version in {relative_path}")


def _project_dependency_requirement(root: Path, relative_path: Path, package_name: str) -> str:
    project = _mapping(_load_toml(root, relative_path).get("project"), f"project.dependencies in {relative_path}")
    dependencies = project.get("dependencies")
    if not isinstance(dependencies, list):
        raise ReleaseVersionError(f"Missing project.dependencies in {relative_path}")
    pattern = re.compile(rf"^{re.escape(package_name)}(?=$|\s|[<>=!~;@\[])")
    matches = [value for value in dependencies if isinstance(value, str) and pattern.match(value)]
    if len(matches) != 1:
        raise ReleaseVersionError(
            f"Expected exactly one {package_name} dependency in {relative_path}, found {len(matches)}"
        )
    return matches[0]


def _dependency_with_constraint(requirement: str, package_name: str, constraint: str) -> str:
    """Replace release bounds without dropping the dependency's selected extras."""
    match = re.match(rf"^{re.escape(package_name)}(?:\[[^\]]+\])?", requirement)
    if match is None:
        raise ReleaseVersionError(f"Expected {package_name} dependency, found {requirement}")
    return f"{match.group(0)}{constraint}"


def validate_dependency_range(value: str) -> str:
    """Normalize the supported inclusive-minimum/exclusive-maximum release policy."""
    parts = [part.strip() for part in value.split(",")]
    lower = [part[2:] for part in parts if part.startswith(">=")]
    upper = [part[1:] for part in parts if part.startswith("<") and not part.startswith("<=")]
    if len(parts) != 2 or len(lower) != 1 or len(upper) != 1:
        raise ReleaseVersionError(f"Dependency range must use >=MIN,<MAX: {value}")
    minimum = parse_release_version(re.sub(r"rc([1-9][0-9]*)$", r"-rc.\1", lower[0]))
    maximum = parse_release_version(upper[0])
    if lower[0] != minimum.python_package or maximum.is_prerelease:
        raise ReleaseVersionError(
            f"Dependency bounds must use Python release syntax with a stable upper bound: {value}"
        )
    if (minimum.major, minimum.minor, minimum.patch) == (0, 0, 0):
        raise ReleaseVersionError(f"Dependency minimum must select a published release, not 0.0.0: {value}")
    # PEP 440's exclusive upper bound also excludes prereleases of that release.
    if (minimum.major, minimum.minor, minimum.patch) >= (maximum.major, maximum.minor, maximum.patch):
        raise ReleaseVersionError(f"Dependency range must be non-empty: {value}")
    return f">={minimum.python_package},<{maximum.python_package}"


def validate_dependency_pin(value: str) -> str:
    """Require one exact published Python release, including normalized RCs."""
    if not value.startswith("=="):
        raise ReleaseVersionError(f"Dependency pin must use ==VERSION: {value}")
    version = parse_release_version(re.sub(r"rc([1-9][0-9]*)$", r"-rc.\1", value[2:]))
    if value[2:] != version.python_package or (version.major, version.minor, version.patch) == (0, 0, 0):
        raise ReleaseVersionError(f"Dependency pin must select a published Python release: {value}")
    return f"=={version.python_package}"


def parse_release_dependencies(
    content: str,
    label: str = str(RELEASE_DEPENDENCIES_FILE),
) -> dict[str, dict[str, str]]:
    """Parse and validate cross-release-group requirements from release-dependencies.toml."""
    try:
        document = tomllib.loads(content)
    except tomllib.TOMLDecodeError as error:
        raise ReleaseVersionError(f"Cannot read TOML from {label}: {error}") from error
    if set(document) != set(_EXPECTED_RELEASE_DEPENDENCIES):
        raise ReleaseVersionError(
            f"Expected {label} tables {sorted(_EXPECTED_RELEASE_DEPENDENCIES)}, found {sorted(document)}"
        )
    parsed: dict[str, dict[str, str]] = {}
    for component, expected in _EXPECTED_RELEASE_DEPENDENCIES.items():
        table_label = f"[{component}] in {label}"
        declarations = _mapping(document.get(component), table_label)
        if set(declarations) != set(expected):
            raise ReleaseVersionError(f"Expected {table_label} keys {sorted(expected)}, found {sorted(declarations)}")
        ranges = {
            package: (validate_dependency_pin if package in HARNESS_PACKAGES else validate_dependency_range)(
                _string(declarations[package], f"{table_label}.{package}")
            )
            for package in expected
        }
        if component in HARNESS_PIN_CONSUMERS and len({ranges[package] for package in HARNESS_PACKAGES}) != 1:
            raise ReleaseVersionError("Consumers must declare the same requirement for all Harness-group dependencies")
        parsed[component] = ranges
    return parsed


def load_release_dependencies(root: Path) -> dict[str, dict[str, str]]:
    return parse_release_dependencies(_read_text(root, RELEASE_DEPENDENCIES_FILE))


def release_dependency_ranges(root: Path, component: str) -> dict[str, str]:
    """Read independently versioned dependencies without constraining local workspace members."""
    if component not in _EXPECTED_RELEASE_DEPENDENCIES:
        raise ReleaseVersionError(f"No release dependencies declared for component: {component}")
    return load_release_dependencies(root)[component]


def _git(root: Path, *args: str) -> str:
    completed = subprocess.run(
        ["git", *args],
        cwd=root,
        check=False,
        capture_output=True,
        text=True,
    )
    if completed.returncode != 0:
        raise ReleaseVersionError(f"git {' '.join(args)} failed: {completed.stderr.strip()}")
    return completed.stdout


def _git_file_exists(root: Path, revision: str, path: Path) -> bool:
    return (
        subprocess.run(
            ["git", "cat-file", "-e", f"{revision}:{path.as_posix()}"],
            cwd=root,
            check=False,
            capture_output=True,
        ).returncode
        == 0
    )


def _resolve_diff_revisions(root: Path, *, event_name: str, before_push: str) -> tuple[str, str] | None:
    # A synchronized PR's `before` is the old PR head, not its base.
    if event_name == "push" or (event_name == "" and before_push):
        if not re.fullmatch(r"[0-9a-f]{40}", before_push) or before_push == "0" * 40:
            return None
        is_ancestor = subprocess.run(
            ["git", "merge-base", "--is-ancestor", before_push, "HEAD"],
            cwd=root,
            check=False,
            capture_output=True,
        )
        if is_ancestor.returncode != 0:
            return None
        return before_push, "HEAD"
    if event_name in {"", "pull_request"}:
        parents = _git(root, "rev-list", "--parents", "-n", "1", "HEAD").split()
        if len(parents) != 3:
            return None
        return parents[1], parents[0]
    return None


def _pydantic_ai_minor_lines(root: Path, revision: str, manifest: Path) -> frozenset[str]:
    label = f"{revision}:{manifest.as_posix()}"
    try:
        document = tomllib.loads(_git(root, "show", label))
    except tomllib.TOMLDecodeError as error:
        raise ReleaseVersionError(f"Cannot read TOML from {label}: {error}") from error
    project = _mapping(document.get("project"), f"project in {label}")
    dependencies = project.get("dependencies", [])
    if not isinstance(dependencies, list):
        raise ReleaseVersionError(f"Invalid project.dependencies in {label}")
    return frozenset(
        match[1]
        for dependency in dependencies
        if isinstance(dependency, str) and (match := _PYDANTIC_AI_MINOR_LINE.fullmatch(dependency))
    )


def changed_harness_pin_consumers(
    root: Path,
    *,
    event_name: str = "",
    before_push: str = "",
) -> tuple[str, ...]:
    """Select consumers to test against their published Harness-group pins."""
    revisions = _resolve_diff_revisions(root, event_name=event_name, before_push=before_push)
    if revisions is None:
        return ()
    base, head = revisions
    manifests = {consumer: _RELEASE_DEPENDENCY_MANIFESTS[consumer].as_posix() for consumer in HARNESS_PIN_CONSUMERS}
    pins_file = RELEASE_DEPENDENCIES_FILE.as_posix()
    paths = (pins_file, *manifests.values(), *(path.as_posix() for path in HARNESS_MANIFESTS))
    changed = set(_git(root, "diff", "--name-only", "--no-renames", base, head, "--", *paths).splitlines())
    manifest_consumers = {consumer for consumer, manifest in manifests.items() if manifest in changed}
    # The workspace exercises the new shared SDK line. Unchanged published pins can resolve it only after
    # Harness ships on that line; advancing a consumer pin always exercises the published packages.
    if manifest_consumers and any(
        path.as_posix() in changed
        and _git_file_exists(root, base, path)
        and _git_file_exists(root, head, path)
        and _pydantic_ai_minor_lines(root, base, path) != _pydantic_ai_minor_lines(root, head, path)
        for path in HARNESS_MANIFESTS
    ):
        manifest_consumers.clear()
    if pins_file not in changed:
        return tuple(consumer for consumer in HARNESS_PIN_CONSUMERS if consumer in manifest_consumers)
    after = parse_release_dependencies(_git(root, "show", f"{head}:{pins_file}"), label=f"{head}:{pins_file}")
    if not _git_file_exists(root, base, RELEASE_DEPENDENCIES_FILE):
        return HARNESS_PIN_CONSUMERS
    before = parse_release_dependencies(_git(root, "show", f"{base}:{pins_file}"), label=f"{base}:{pins_file}")
    return tuple(
        consumer
        for consumer in HARNESS_PIN_CONSUMERS
        if consumer in manifest_consumers
        or any(before[consumer][package] != after[consumer][package] for package in HARNESS_PACKAGES)
    )


def _workspace_package_version(root: Path) -> str:
    workspace = _mapping(
        _load_toml(root, A13N_ENVD_WORKSPACE_MANIFEST).get("workspace"),
        f"workspace.package.version in {A13N_ENVD_WORKSPACE_MANIFEST}",
    )
    package = _mapping(
        workspace.get("package"),
        f"workspace.package.version in {A13N_ENVD_WORKSPACE_MANIFEST}",
    )
    return _string(
        package.get("version"),
        f"workspace.package.version in {A13N_ENVD_WORKSPACE_MANIFEST}",
    )


def _validate_a13n_envd_inheritance(root: Path) -> None:
    package = _mapping(
        _load_toml(root, A13N_ENVD_MANIFEST).get("package"),
        f"package.version.workspace in {A13N_ENVD_MANIFEST}",
    )
    version = package.get("version")
    if not isinstance(version, dict) or version.get("workspace") is not True:
        raise ReleaseVersionError(f"Expected package.version.workspace = true in {A13N_ENVD_MANIFEST}")


def _lock_package_version(root: Path, relative_path: Path, package_name: str) -> str:
    packages = _load_toml(root, relative_path).get("package")
    if not isinstance(packages, list):
        raise ReleaseVersionError(f"Missing package {package_name} in {relative_path}")
    matches = [package for package in packages if isinstance(package, dict) and package.get("name") == package_name]
    if len(matches) != 1:
        raise ReleaseVersionError(
            f"Expected exactly one package {package_name} in {relative_path}, found {len(matches)}"
        )
    return _string(matches[0].get("version"), f"package {package_name} version in {relative_path}")


def component_versions(root: Path, component: str) -> dict[str, str]:
    if component not in COMPONENTS:
        raise ReleaseVersionError(f"Unknown release component: {component}")

    if component == "a13n-harness":
        versions = {str(path): _project_version(root, path) for path in HARNESS_MANIFESTS}
        versions.update(
            {
                f"{ROOT_UV_LOCK} package {package_name}": _lock_package_version(
                    root,
                    ROOT_UV_LOCK,
                    package_name,
                )
                for package_name in HARNESS_PACKAGES
            }
        )
        return versions
    if component == "a13n-harness-ui":
        return {
            str(HARNESS_UI_MANIFEST): _project_version(root, HARNESS_UI_MANIFEST),
            f"{ROOT_UV_LOCK} package {HARNESS_UI_PACKAGE}": _lock_package_version(
                root,
                ROOT_UV_LOCK,
                HARNESS_UI_PACKAGE,
            ),
        }
    if component == "a13n-logging":
        manifest, package = LOGGING_MANIFEST, LOGGING_PACKAGE
        return {
            str(manifest): _project_version(root, manifest),
            f"{ROOT_UV_LOCK} package {package}": _lock_package_version(
                root,
                ROOT_UV_LOCK,
                package,
            ),
        }
    if component == "a13n-service":
        versions = {str(path): _project_version(root, path) for path in A13N_SERVICE_MANIFESTS}
        versions.update(
            {
                f"{ROOT_UV_LOCK} package {package_name}": _lock_package_version(
                    root,
                    ROOT_UV_LOCK,
                    package_name,
                )
                for package_name in A13N_SERVICE_PACKAGES
            }
        )
        return versions
    if component == "a13n-envd":
        _validate_a13n_envd_inheritance(root)
        return {
            f"{A13N_ENVD_WORKSPACE_MANIFEST} workspace package": _workspace_package_version(root),
            f"{A13N_ENVD_MANIFEST} inherited workspace package": _workspace_package_version(root),
            f"{A13N_ENVD_LOCK} package a13n-envd": _lock_package_version(
                root,
                A13N_ENVD_LOCK,
                "a13n-envd",
            ),
            str(A13N_ENVD_CLIENT_MANIFEST): _project_version(root, A13N_ENVD_CLIENT_MANIFEST),
            f"{ROOT_UV_LOCK} package {A13N_ENVD_CLIENT_PACKAGE}": _lock_package_version(
                root,
                ROOT_UV_LOCK,
                A13N_ENVD_CLIENT_PACKAGE,
            ),
        }
    return {}


def _expected_component_versions(
    component: str,
    release_version: ReleaseVersion,
    labels: tuple[str, ...],
) -> dict[str, str]:
    if component in {"a13n-harness", "a13n-harness-ui", "a13n-logging", "a13n-service"}:
        return {label: release_version.python_package for label in labels}
    if component == "a13n-envd":
        python_labels = {
            str(A13N_ENVD_CLIENT_MANIFEST),
            f"{ROOT_UV_LOCK} package {A13N_ENVD_CLIENT_PACKAGE}",
        }
        return {
            label: release_version.python_package if label in python_labels else release_version.canonical
            for label in labels
        }
    return {label: release_version.canonical for label in labels}


def validate_component_version(root: Path, component: str, version: str) -> None:
    release_version = parse_release_version(version)
    versions = component_versions(root, component)
    expected_versions = _expected_component_versions(component, release_version, tuple(versions))
    mismatches = {
        label: (actual, expected_versions[label])
        for label, actual in versions.items()
        if actual != expected_versions[label]
    }
    if mismatches:
        details = "\n".join(
            f"- {label}: {actual} (expected {expected})" for label, (actual, expected) in mismatches.items()
        )
        raise ReleaseVersionError(f"Expected {component} version {version}:\n{details}")

    if release_version.canonical == "0.0.0":
        return
    if component == "a13n-harness":
        for manifest, package_name in ((STREAM_PROTOCOL_MANIFEST, HARNESS_PACKAGE),):
            actual = _project_dependency_requirement(root, manifest, package_name)
            expected = _dependency_with_constraint(actual, package_name, f"=={release_version.python_package}")
            if actual != expected:
                raise ReleaseVersionError(f"Expected {manifest} dependency {expected}, found {actual}")
    manifest = _RELEASE_DEPENDENCY_MANIFESTS.get(component)
    if manifest is not None:
        for package_name, constraint in release_dependency_ranges(root, component).items():
            actual = _project_dependency_requirement(root, manifest, package_name)
            expected = _dependency_with_constraint(actual, package_name, constraint)
            if actual != expected:
                raise ReleaseVersionError(f"Expected {manifest} dependency {expected}, found {actual}")


def _replace_table_version(content: str, table_name: str, version: str, path: Path) -> str:
    lines = content.splitlines(keepends=True)
    active_table: str | None = None
    replacements = 0
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            active_table = stripped[1:-1]
            continue
        if active_table != table_name:
            continue
        match = _VERSION_LINE_PATTERN.fullmatch(line)
        if match is None:
            continue
        newline = match.group(3) or ""
        lines[index] = f"{match.group(1)}{version}{match.group(2)}{newline}"
        replacements += 1
    if replacements != 1:
        raise ReleaseVersionError(
            f"Expected exactly one {table_name}.version assignment in {path}, found {replacements}"
        )
    return "".join(lines)


def _replace_project_dependency(
    content: str,
    package_name: str,
    constraint: str,
    path: Path,
) -> str:
    package_pattern = re.compile(rf"^{re.escape(package_name)}(?=$|\s|[<>=!~;@\[])")
    lines = content.splitlines(keepends=True)
    matching_indexes: list[int] = []
    for index, line in enumerate(lines):
        match = _DEPENDENCY_LINE_PATTERN.fullmatch(line)
        if match is not None and package_pattern.match(match.group("requirement")):
            matching_indexes.append(index)
    if len(matching_indexes) != 1:
        raise ReleaseVersionError(
            f"Expected exactly one {package_name} dependency in {path}, found {len(matching_indexes)}"
        )
    index = matching_indexes[0]
    match = _DEPENDENCY_LINE_PATTERN.fullmatch(lines[index])
    if match is None:
        raise AssertionError("dependency line disappeared")
    requirement = _dependency_with_constraint(match.group("requirement"), package_name, constraint)
    lines[index] = f"{match.group('prefix')}{requirement}{match.group('suffix')}{match.group('newline') or ''}"
    return "".join(lines)


def _replace_lock_package_version(
    content: str,
    package_name: str,
    version: str,
    path: Path,
) -> str:
    lines = content.splitlines(keepends=True)
    starts = [index for index, line in enumerate(lines) if line.strip() == "[[package]]"]
    starts.append(len(lines))
    matching_blocks: list[tuple[int, int]] = []
    name_pattern = re.compile(rf'^\s*name\s*=\s*"{re.escape(package_name)}"\s*(?:#.*)?(?:\r?\n)?$')
    for block_index in range(len(starts) - 1):
        start = starts[block_index]
        end = starts[block_index + 1]
        if any(name_pattern.fullmatch(line) is not None for line in lines[start:end]):
            matching_blocks.append((start, end))
    if len(matching_blocks) != 1:
        raise ReleaseVersionError(
            f"Expected exactly one package {package_name} in {path}, found {len(matching_blocks)}"
        )

    start, end = matching_blocks[0]
    version_indexes = [
        index for index in range(start, end) if _VERSION_LINE_PATTERN.fullmatch(lines[index]) is not None
    ]
    if len(version_indexes) != 1:
        raise ReleaseVersionError(
            f"Expected exactly one version for package {package_name} in {path}, found {len(version_indexes)}"
        )
    index = version_indexes[0]
    match = _VERSION_LINE_PATTERN.fullmatch(lines[index])
    if match is None:
        raise AssertionError("version line disappeared")
    newline = match.group(3) or ""
    lines[index] = f"{match.group(1)}{version}{match.group(2)}{newline}"
    return "".join(lines)


def _read_text(root: Path, relative_path: Path) -> str:
    try:
        return (root / relative_path).read_text(encoding="utf-8")
    except OSError as error:
        raise ReleaseVersionError(f"Cannot read {relative_path}: {error}") from error


def _atomic_write(path: Path, content: str) -> None:
    mode = stat.S_IMODE(path.stat().st_mode)
    descriptor, temporary_name = tempfile.mkstemp(
        dir=path.parent,
        prefix=f".{path.name}.",
        suffix=".tmp",
        text=True,
    )
    temporary_path = Path(temporary_name)
    try:
        with os.fdopen(descriptor, "w", encoding="utf-8", newline="") as file:
            file.write(content)
            file.flush()
            os.fsync(file.fileno())
        os.chmod(temporary_path, mode)
        os.replace(temporary_path, path)
    except BaseException:
        temporary_path.unlink(missing_ok=True)
        raise


def prepare_component_version(root: Path, component: str, version: str) -> tuple[Path, ...]:
    release_version = parse_release_version(version)
    canonical_version = release_version.canonical
    python_version = release_version.python_package
    component_versions(root, component)
    planned: dict[Path, str] = {}

    if component == "a13n-harness":
        for path in HARNESS_MANIFESTS:
            planned[path] = _replace_table_version(
                _read_text(root, path),
                "project",
                python_version,
                path,
            )
        for manifest, package_name in ((STREAM_PROTOCOL_MANIFEST, HARNESS_PACKAGE),):
            planned[manifest] = _replace_project_dependency(
                planned[manifest],
                package_name,
                f"=={python_version}",
                manifest,
            )
        lock_content = _read_text(root, ROOT_UV_LOCK)
        for package_name in HARNESS_PACKAGES:
            lock_content = _replace_lock_package_version(
                lock_content,
                package_name,
                python_version,
                ROOT_UV_LOCK,
            )
        planned[ROOT_UV_LOCK] = lock_content
    elif component == "a13n-harness-ui":
        ui_content = _replace_table_version(
            _read_text(root, HARNESS_UI_MANIFEST),
            "project",
            python_version,
            HARNESS_UI_MANIFEST,
        )
        planned[HARNESS_UI_MANIFEST] = ui_content
        planned[ROOT_UV_LOCK] = _replace_lock_package_version(
            _read_text(root, ROOT_UV_LOCK),
            HARNESS_UI_PACKAGE,
            python_version,
            ROOT_UV_LOCK,
        )
    elif component == "a13n-logging":
        manifest, package = LOGGING_MANIFEST, LOGGING_PACKAGE
        planned[manifest] = _replace_table_version(
            _read_text(root, manifest),
            "project",
            python_version,
            manifest,
        )
        planned[ROOT_UV_LOCK] = _replace_lock_package_version(
            _read_text(root, ROOT_UV_LOCK),
            package,
            python_version,
            ROOT_UV_LOCK,
        )
    elif component == "a13n-service":
        for path in A13N_SERVICE_MANIFESTS:
            planned[path] = _replace_table_version(
                _read_text(root, path),
                "project",
                python_version,
                path,
            )
        lock_content = _read_text(root, ROOT_UV_LOCK)
        for package_name in A13N_SERVICE_PACKAGES:
            lock_content = _replace_lock_package_version(
                lock_content,
                package_name,
                python_version,
                ROOT_UV_LOCK,
            )
        planned[ROOT_UV_LOCK] = lock_content
    elif component == "a13n-envd":
        planned[A13N_ENVD_WORKSPACE_MANIFEST] = _replace_table_version(
            _read_text(root, A13N_ENVD_WORKSPACE_MANIFEST),
            "workspace.package",
            canonical_version,
            A13N_ENVD_WORKSPACE_MANIFEST,
        )
        planned[A13N_ENVD_LOCK] = _replace_lock_package_version(
            _read_text(root, A13N_ENVD_LOCK),
            "a13n-envd",
            canonical_version,
            A13N_ENVD_LOCK,
        )
        planned[A13N_ENVD_CLIENT_MANIFEST] = _replace_table_version(
            _read_text(root, A13N_ENVD_CLIENT_MANIFEST),
            "project",
            python_version,
            A13N_ENVD_CLIENT_MANIFEST,
        )
        planned[ROOT_UV_LOCK] = _replace_lock_package_version(
            _read_text(root, ROOT_UV_LOCK),
            A13N_ENVD_CLIENT_PACKAGE,
            python_version,
            ROOT_UV_LOCK,
        )

    manifest = _RELEASE_DEPENDENCY_MANIFESTS.get(component)
    if manifest is not None:
        for package_name, constraint in release_dependency_ranges(root, component).items():
            planned[manifest] = _replace_project_dependency(planned[manifest], package_name, constraint, manifest)

    changed = tuple(path for path in sorted(planned) if planned[path] != _read_text(root, path))
    for relative_path in changed:
        _atomic_write(root / relative_path, planned[relative_path])

    validate_component_version(root, component, version)
    return changed


def main() -> None:
    parser = argparse.ArgumentParser(description="Inspect release-dependencies.toml changes.")
    parser.add_argument(
        "--changed-harness-pin-consumers",
        action="store_true",
        help="Print space-separated consumer packages whose Harness-group pin changed.",
    )
    parser.add_argument("--event-name", default=os.environ.get("GITHUB_EVENT_NAME", ""))
    parser.add_argument("--before", default=os.environ.get("PUSH_BEFORE", ""))
    args = parser.parse_args()
    if not args.changed_harness_pin_consumers:
        parser.error("Specify --changed-harness-pin-consumers")
    try:
        consumers = changed_harness_pin_consumers(
            Path.cwd(),
            event_name=args.event_name,
            before_push=args.before,
        )
    except ReleaseVersionError as error:
        raise SystemExit(str(error)) from error
    print(" ".join(consumers))


if __name__ == "__main__":
    main()
