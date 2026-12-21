"""Run the checks and tests that local changes can affect.

The selection follows the import graph: a changed Python module selects every
test file that imports it, directly or through other modules; a changed
frontend file selects the Vitest files that import it. Configuration and lock
changes select the checks and dependency owners they actually affect.
"""

from __future__ import annotations

import argparse
import ast
import hashlib
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import tomllib
from collections import defaultdict, deque
from collections.abc import Iterable
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from scripts import impact, verify_cache, verify_dependencies, verify_inputs

REPOSITORY_ROOT = Path(__file__).resolve().parents[1]
PACKAGES = REPOSITORY_ROOT / "packages"
FRONTEND = REPOSITORY_ROOT / "frontend"
SCRIPTS = REPOSITORY_ROOT / "scripts"

# Files that change how every test runs.
GLOBAL_PYTHON_INPUTS = {"conftest.py", "scripts/run_python_tests.py"}
GLOBAL_FRONTEND_INPUTS = {"frontend/pnpm-workspace.yaml"}
FRONTEND_PROJECT_INPUTS = {"vitest.config.ts", "tsconfig.json", "tests/setup.ts"}
FRONTEND_SUFFIXES = {".ts", ".tsx", ".mjs", ".js", ".css", ".json"}
FRONTEND_PROJECTS = verify_inputs.FRONTEND_PROJECTS
COMPACT_PYTEST = "-q --tb=short --no-header"
DEFAULT_BASE = "origin/main"
RUST_INPUTS = ("Makefile", "Cargo.toml", "Cargo.lock", "crates")
EIP_DIRS = (
    "crates/a13n-envd/protocol",
    "packages/a13n-envd-client/a13n_envd_client/eip",
    "proto/a13n-envd",
    "scripts/eip_codegen",
)
SERVICE_CONTRACT_INPUTS = (
    "Makefile",
    ".pre-commit-config.yaml",
    ".python-version",
    "pyproject.toml",
    "uv.lock",
    "packages",
    "proto/a13n-service",
    "scripts/export-a13n-service-openapi.py",
    "frontend/package.json",
    "frontend/pnpm-lock.yaml",
    "frontend/pnpm-workspace.yaml",
    "frontend/apps/a13n-console/package.json",
    "frontend/apps/a13n-console/generate-service-client.mjs",
    "frontend/apps/a13n-console/src/service-client",
    "frontend/generation-cache.mjs",
)
# Below this much recorded (coverage-traced) test time, xdist worker startup costs more than it saves.
SERIAL_SECONDS = 10.0
# Per-worktree record of the last tree verify passed on, and whether consumers were included.
PASSED_RECORD = "a13n-verify-passed"


@dataclass
class Plan:
    workflows: set[str] = field(default_factory=set)
    lint_all_workflows: bool = False
    examples: bool = False
    rust: bool = False
    eip: bool = False
    service_contract: bool = False
    python_tests: set[str] = field(default_factory=set)
    consumer_tests: set[str] = field(default_factory=set)
    python_files: set[str] = field(default_factory=set)
    frontend_related: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    frontend_full: set[str] = field(default_factory=set)
    frontend_tests: dict[str, set[str]] = field(default_factory=lambda: defaultdict(set))
    frontend_build: set[str] = field(default_factory=set)
    static_checks: set[str] = field(default_factory=set)
    frontend_files: set[str] = field(default_factory=set)
    markdown_files: set[str] = field(default_factory=set)
    notes: list[str] = field(default_factory=list)
    # Recorded serial time of the Python selection, None when some selected test was never measured.
    python_seconds: float | None = None
    _graph: PythonGraph | None = field(default=None, repr=False, compare=False)

    @property
    def frontend_projects(self) -> set[str]:
        return self.frontend_full | set(self.frontend_related) | set(self.frontend_tests) | self.frontend_build


# --------------------------------------------------------------------------- change discovery


def _git(*args: str, env: dict[str, str] | None = None, root: Path | None = None) -> str:
    result = subprocess.run(
        ["git", *args], cwd=root or REPOSITORY_ROOT, capture_output=True, text=True, env=env, check=False
    )
    if result.returncode:
        raise SystemExit(f"git {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout


def _git_path(name: str, *, root: Path | None = None) -> Path:
    root = root or REPOSITORY_ROOT
    return root / _git("rev-parse", "--git-path", name, root=root).strip()


def changed_files(base: str) -> list[str]:
    """Committed changes since the merge base plus everything in the working tree."""
    files: set[str] = set()
    for command in (
        ("diff", "--name-only", "-z", "--no-renames", "--merge-base", base),
        ("diff", "--name-only", "-z", "--no-renames", "HEAD"),
        ("ls-files", "-z", "--others", "--exclude-standard"),
    ):
        files.update(path for path in _git(*command).split("\0") if path)
    return sorted(files)


def snapshot() -> str:
    """A tree object of the working tree, untracked files included, written without touching the index."""
    with tempfile.TemporaryDirectory() as scratch:
        index = Path(scratch) / "index"
        # A copy of the real index keeps its stat cache, so only modified files are hashed; keeping its
        # modification time keeps Git's check for files changed within the same second as the index.
        shutil.copy2(_git_path("index"), index)
        env = {**os.environ, "GIT_INDEX_FILE": str(index)}
        _git("add", "--all", env=env)
        return _git("write-tree", env=env).strip()


def passed_tree(*, consumers: bool) -> str | None:
    """The last tree verify passed on in a mode covering this one, if its object still exists."""
    try:
        tree, mode, context = _git_path(PASSED_RECORD).read_text().split()
    except (OSError, ValueError):
        return None
    if consumers and mode != "consumers":
        return None
    if context != verify_cache.environment(REPOSITORY_ROOT):
        return None
    exists = subprocess.run(
        ["git", "cat-file", "-e", f"{tree}^{{tree}}"], cwd=REPOSITORY_ROOT, stderr=subprocess.DEVNULL, check=False
    )
    return tree if exists.returncode == 0 else None


def record_passed(tree: str, *, consumers: bool) -> None:
    _git_path(PASSED_RECORD).write_text(
        f"{tree} {'consumers' if consumers else 'changed'} {verify_cache.environment(REPOSITORY_ROOT)}\n"
    )


def changes_between(old: str, new: str) -> list[str]:
    return sorted(path for path in _git("diff", "--name-only", "-z", "--no-renames", old, new).split("\0") if path)


# --------------------------------------------------------------------------- python import graph


@dataclass(frozen=True)
class Module:
    path: Path
    name: str  # dotted module name, "tests.*" names are scoped by distribution
    distribution: str | None  # packages/<distribution>, None for scripts


# Relative import levels must stay unresolved in the content cache: files with
# identical bytes can live under different package names.
type RawImports = list[tuple[int, str, list[tuple[str, str]]]]
IMPORT_CACHE_VERSION = [1, *sys.version_info[:2]]


def _cache_entries(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    if isinstance(data, dict) and data.get("version") == IMPORT_CACHE_VERSION:
        if isinstance(entries := data.get("entries"), dict):
            return entries
    return {}


def _save_cache(path: Path, entries: dict) -> None:
    temporary = None
    try:
        with tempfile.NamedTemporaryFile("w", encoding="utf-8", dir=path.parent, delete=False) as handle:
            temporary = Path(handle.name)
            json.dump(
                {"version": IMPORT_CACHE_VERSION, "entries": entries}, handle, separators=(",", ":"), sort_keys=True
            )
        temporary.replace(path)
    except OSError:
        # These records are only an optimization; concurrent dry runs and
        # read-only worktrees can always reconstruct them from source.
        if temporary is not None:
            temporary.unlink(missing_ok=True)


class ImportCache:
    def __init__(self, root: Path) -> None:
        self.root = root
        self.stat_path: Path | None = None
        self.content_path: Path | None = None
        self.stats: dict = {}
        self.content: dict = {}
        self.updated_stats: dict = {}
        self.updated_content: dict[str, RawImports] = {}
        if not (root / ".git").exists():
            return
        try:
            stat_path = _git_path("a13n-verify-stat.json", root=root)
            content_path = root / _git("rev-parse", "--git-common-dir", root=root).strip() / "a13n-verify-imports.json"
        except (OSError, SystemExit):
            return
        self.stat_path, self.content_path = stat_path, content_path
        self.stats = _cache_entries(stat_path)
        self.content = _cache_entries(content_path)

    def imports(self, path: Path) -> RawImports:
        if self.stat_path is None:
            return _parse_imports(path.read_bytes(), path)
        relative = path.relative_to(self.root).as_posix()
        stat = path.stat()
        current = [stat.st_mtime_ns, stat.st_size]
        previous = self.stats.get(relative)
        if (
            isinstance(previous, list)
            and len(previous) == 3
            and previous[:2] == current
            and isinstance(previous[2], str)
        ):
            if isinstance(names := self.content.get(previous[2]), list):
                self.updated_stats[relative] = previous
                return names
        source = path.read_bytes()
        key = hashlib.blake2b(source, digest_size=20).hexdigest()
        self.updated_stats[relative] = [*current, key]
        if isinstance(names := self.content.get(key), list):
            return names
        if key not in self.updated_content:
            self.updated_content[key] = _parse_imports(source, path)
        return self.updated_content[key]

    def save(self) -> None:
        if self.content_path is not None and self.updated_content:
            # Retain other worktrees' entries when possible. A concurrent replacement
            # may lose a cache hit but never changes how an import is interpreted.
            _save_cache(self.content_path, _cache_entries(self.content_path) | self.updated_content)
        if self.stat_path is not None and self.updated_stats != self.stats:
            _save_cache(self.stat_path, self.updated_stats)


def _parse_imports(source: bytes, path: Path) -> RawImports:
    imports: RawImports = []
    if b"import" not in source:
        return imports
    try:
        tree = ast.parse(source.decode("utf-8"), filename=str(path))
    except (SyntaxError, UnicodeDecodeError):
        return imports
    statements: deque[ast.AST] = deque(tree.body)
    while statements:
        node = statements.popleft()
        if isinstance(node, ast.Import):
            imports.extend((0, alias.name, []) for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            imports.append(
                (node.level, node.module or "", [(alias.name, alias.asname or alias.name) for alias in node.names])
            )
        else:
            # Imports are statements. Expressions (e.g. large literal tables) cannot contain them.
            statements.extend(
                child
                for child in ast.iter_child_nodes(node)
                if isinstance(child, (ast.stmt, ast.ExceptHandler, ast.match_case))
            )
    return imports


class PythonGraph:
    """Reverse import graph over workspace packages, their tests and scripts."""

    def __init__(self, root: Path | None = None) -> None:
        self.root = root or REPOSITORY_ROOT
        self.modules: dict[Path, Module] = {}
        self._by_name: dict[tuple[str | None, str], Path] = {}
        self._importers: dict[Path, set[Path]] = defaultdict(set)
        self._reexport_cache: dict[Path, dict[str, Path]] = {}
        self._imports_cache: dict[Path, list[tuple[str, list[tuple[str, str]]]]] = {}
        for path, module in self._discover():
            self.modules[path] = module
            self._by_name[(module.distribution if module.name.startswith("tests") else None, module.name)] = path
        for source in self.modules:
            for test in verify_dependencies.tests_for(source.relative_to(self.root).as_posix(), self.root):
                if test.suffix == ".py":
                    self._importers[source].add(test)
        cache = ImportCache(self.root)
        self._raw_imports = {path: cache.imports(path) for path in self.modules}
        cache.save()
        for path, module in self.modules.items():
            for target in self._imports(path, module):
                self._importers[target].add(path)

    def _discover(self) -> Iterable[tuple[Path, Module]]:
        packages = self.root / "packages"
        if packages.is_dir():
            for distribution in sorted(packages.iterdir()):
                if not distribution.is_dir():
                    continue
                for top in sorted(distribution.iterdir()):
                    if not top.is_dir() or top.name.startswith((".", "_")):
                        continue
                    for path in top.rglob("*.py"):
                        if "__pycache__" in path.parts:
                            continue
                        yield path, Module(path, self._dotted(path, top.parent), distribution.name)
        scripts = self.root / "scripts"
        if scripts.is_dir():
            for path in scripts.rglob("*.py"):
                if "__pycache__" not in path.parts:
                    yield path, Module(path, self._dotted(path, self.root), None)

    @staticmethod
    def _dotted(path: Path, base: Path) -> str:
        parts = list(path.relative_to(base).with_suffix("").parts)
        if parts[-1] == "__init__":
            parts.pop()
        return ".".join(parts)

    def _resolve(self, name: str, module: Module) -> Path | None:
        scope = module.distribution if name == "tests" or name.startswith("tests.") else None
        candidate = name
        while candidate:
            path = self._by_name.get((scope, candidate))
            if path is not None:
                return path
            candidate, _, _ = candidate.rpartition(".")
        # Executed scripts and several tooling tests put scripts/ on sys.path.
        if module.distribution is None and not name.startswith("scripts."):
            return self._resolve(f"scripts.{name}", module)
        return None

    def _import_names(self, path: Path, module: Module) -> list[tuple[str, list[tuple[str, str]]]]:
        """Return (module name, [(imported name, bound name)]) for each import in the file."""
        if path in self._imports_cache:
            return self._imports_cache[path]
        imports: list[tuple[str, list[tuple[str, str]]]] = []
        self._imports_cache[path] = imports
        package = module.name if path.name == "__init__.py" else module.name.rpartition(".")[0]
        for level, prefix, aliases in self._raw_imports[path]:
            if level:
                base_parts = package.split(".") if package else []
                base = ".".join(base_parts[: len(base_parts) - level + 1])
                prefix = f"{base}.{prefix}" if prefix else base
            imports.append((prefix, aliases))
        return imports

    def _reexports(self, init: Path) -> dict[str, Path]:
        """Names a package ``__init__`` re-exports, mapped to the module that defines them."""
        cached = self._reexport_cache.get(init)
        if cached is not None:
            return cached
        mapping: dict[str, Path] = {}
        self._reexport_cache[init] = mapping  # guards against import cycles between inits
        module = self.modules[init]
        for prefix, names in self._import_names(init, module):
            for imported, bound in names:
                if imported == "*":
                    target = self._resolve(prefix, module)
                    if target is not None and target != init:
                        mapping.update(self._reexports(target) if target.name == "__init__.py" else {})
                    continue
                target = self._resolve(f"{prefix}.{imported}", module) or self._resolve(prefix, module)
                if target is not None and target != init:
                    mapping[bound] = target
        return mapping

    def _imports(self, path: Path, module: Module) -> set[Path]:
        targets: set[Path] = set()
        for prefix, names in self._import_names(path, module):
            base = self._resolve(prefix, module)
            if not names:
                if base is not None and base != path:
                    targets.add(base)
                continue
            for imported, _bound in names:
                submodule = self._resolve(f"{prefix}.{imported}", module)
                if submodule is not None and submodule != base:
                    target = submodule
                elif base is not None and base.name == "__init__.py" and imported in self._reexports(base):
                    # ``from package import Name`` depends on the module defining Name, not the whole package.
                    target = self._reexports(base)[imported]
                else:
                    target = base
                if target is not None and target != path:
                    targets.add(target)
        return targets

    def affected_tests(self, changed: Iterable[Path]) -> set[Path]:
        """Every test file that transitively imports one of the changed modules."""
        seen: set[Path] = set()
        queue = deque(changed)
        while queue:
            current = queue.popleft()
            if current in seen:
                continue
            seen.add(current)
            queue.extend(self._importers.get(current, ()))
        return {path for path in seen if path.name.startswith("test_") and path.name.endswith(".py")}


# --------------------------------------------------------------------------- planning


def _distribution_tests(path: Path) -> str | None:
    try:
        relative = path.relative_to(PACKAGES)
    except ValueError:
        return None
    tests = PACKAGES / relative.parts[0] / "tests"
    return tests.relative_to(REPOSITORY_ROOT).as_posix() if tests.is_dir() else None


def _package_documentation(path: Path) -> bool:
    relative = path.relative_to(PACKAGES)
    return (len(relative.parts) == 2 and (path.suffix == ".md" or path.name.startswith(("LICENSE", "NOTICE")))) or (
        len(relative.parts) > 2 and relative.parts[1] == "docs"
    )


def _frontend_manifest(path: str, project: str | None, base: str, result: Plan) -> None:
    documents = verify_inputs.documents(REPOSITORY_ROOT, path, base)
    if (REPOSITORY_ROOT / path).is_file():
        result.frontend_files.add(path)
    affected = FRONTEND_PROJECTS if project is None or project.startswith("packages/") else (project,)
    if documents is None:
        result.frontend_full.update(affected)
        result.notes.append(f"{path}: unknown manifest scope; running {', '.join(affected)}")
        return
    old, new = documents
    changed = verify_inputs.changed_keys(old, new) - verify_inputs.NODE_METADATA
    if "scripts" in changed:
        scripts = verify_inputs.changed_keys(old.get("scripts", {}), new.get("scripts", {}))
        if scripts <= {"build", "dev", "clean", "format", "format:check", "check", "typecheck"}:
            changed.remove("scripts")
            if "build" in scripts:
                result.frontend_build.update(affected)
            if scripts & {"check", "typecheck"}:
                result.static_checks.update(f"typecheck {p}" for p in affected)
    if "exports" in changed and project is not None:
        changed.remove("exports")
        before, after = old.get("exports", {}), new.get("exports", {})
        if isinstance(before, dict) and isinstance(after, dict):
            keys = verify_inputs.changed_keys(before, after)
            targets = verify_inputs.export_targets({key: [before.get(key), after.get(key)] for key in keys})
        else:
            targets = verify_inputs.export_targets([before, after])
        if not targets or any("*" in target or not (FRONTEND / project / target).is_file() for target in targets):
            result.frontend_full.update(affected)
        else:
            for candidate in affected:
                result.frontend_related[candidate].update(f"frontend/{project}/{target}" for target in targets)
    if changed:
        result.frontend_full.update(affected)
        result.notes.append(f"{path}: {', '.join(sorted(changed))} affects {', '.join(affected)}")
    else:
        result.notes.append(f"{path}: metadata, command or export changes; selecting their checks and importers")


def plan(
    files: Iterable[str], graph: PythonGraph | None = None, *, consumers: bool = False, base: str = "HEAD"
) -> Plan:
    files = [Path(relative).as_posix() for relative in files]
    result = Plan(
        rust=any(path in {"Cargo.toml", "Cargo.lock"} or path.startswith("crates/") for path in files),
        eip="uv.lock" in files or any(path.startswith(f"{directory}/") for path in files for directory in EIP_DIRS),
        service_contract=verify_inputs.service_contract_changed(REPOSITORY_ROOT, files),
    )
    python_sources: list[Path] = []
    package_python: list[Path] = []
    python_full = False
    frontend_full = False

    for posix in files:
        path = REPOSITORY_ROOT / posix
        if posix.endswith(".md") and path.is_file():
            result.markdown_files.add(posix)
        declared = verify_dependencies.tests_for(posix, REPOSITORY_ROOT)
        if declared:
            selected = {test.relative_to(REPOSITORY_ROOT).as_posix() for test in declared}
            result.python_tests.update(test for test in selected if test.endswith(".py"))
            for test in selected:
                if test.startswith("frontend/"):
                    project = "/".join(test.split("/")[1:3])
                    result.frontend_tests[project].add(test)
            result.notes.append(f"{posix}: declared file/command dependencies -> {', '.join(sorted(selected))}")
        if posix == "Makefile" or (posix.startswith("examples/") and not posix.endswith(".md")):
            # Examples own independent environments and build inputs, outside the workspace runner.
            result.examples = True
        if posix == "uv.lock":
            documents = verify_inputs.documents(REPOSITORY_ROOT, posix, base)
            suites = verify_inputs.python_lock(*documents) if documents else None
            if suites is None:
                python_full = True
                result.notes.append(
                    f"{posix}: shared Python environment or unknown lock scope; running every Python suite"
                )
            else:
                result.python_tests.update(suite for suite in suites if (REPOSITORY_ROOT / suite).is_dir())
                if suites:
                    graph = graph or PythonGraph(REPOSITORY_ROOT)
                    owners = {suite.split("/")[1] for suite in suites}
                    sources = [source for source, module in graph.modules.items() if module.distribution in owners]
                    result.python_tests.update(
                        test.relative_to(REPOSITORY_ROOT).as_posix() for test in graph.affected_tests(sources)
                    )
                result.notes.append(f"{posix}: resolved dependency consumers -> {', '.join(sorted(suites)) or 'none'}")
        elif path.name == "pyproject.toml" and (posix == "pyproject.toml" or posix.startswith("packages/")):
            documents = verify_inputs.documents(REPOSITORY_ROOT, posix, base)
            runtime, checks = verify_inputs.python_manifest(*documents) if documents else (True, set())
            result.static_checks.update(checks)
            if posix == "pyproject.toml" and (documents is None or "ruff" in checks):
                # The generator runs Ruff before comparing the checked-in Python artifacts.
                result.eip = True
            if runtime:
                tests_dir = _distribution_tests(path)
                if tests_dir:
                    result.python_tests.add(tests_dir)
                else:
                    python_full = True
                result.notes.append(
                    f"{posix}: dependency/test configuration or unknown scope; running {tests_dir or 'every Python suite'}"
                )
            else:
                result.notes.append(f"{posix}: metadata/static-tool configuration; no application tests")
        elif posix in GLOBAL_PYTHON_INPUTS:
            python_full = True
            result.notes.append(f"{posix} changes every Python suite")
        elif posix.startswith(("scripts/", ".github/")):
            if posix.startswith(".github/workflows/") and path.suffix in {".yml", ".yaml"}:
                if path.is_file():
                    result.workflows.add(posix)
                else:
                    result.lint_all_workflows = True
                result.notes.append(f"{posix}: validate workflow syntax with actionlint")
            elif posix == ".github/actionlint.yaml":
                result.lint_all_workflows = True
            if posix.endswith(".py") and path.is_file():
                result.python_files.add(posix)
            if path.name == "conftest.py" and path.is_relative_to(SCRIPTS / "tests"):
                scope = path.parent
                while not scope.is_dir():
                    scope = scope.parent
                selected = scope.relative_to(REPOSITORY_ROOT).as_posix()
                result.python_tests.add(selected)
                result.notes.append(f"{posix}: shared pytest fixtures; running {selected}")
            elif path.suffix == ".py":
                python_sources.append(path)
            elif not declared and not posix.endswith(".md"):
                result.python_tests.add("scripts/tests")
                result.notes.append(f"{posix}: no declared tooling tests; running scripts/tests")
        elif posix.startswith("packages/"):
            tests_dir = _distribution_tests(path)
            if posix.endswith(".py") and path.is_file():
                result.python_files.add(posix)
            if (
                tests_dir
                and posix.startswith(tests_dir + "/")
                and path.suffix == ".py"
                and path.name.startswith("test_")
                and path.is_file()
            ):
                # Recorded node IDs cannot cover newly added, renamed or reparametrized tests.
                result.python_tests.add(posix)
            if path.suffix == ".py" and tests_dir and path.name != "conftest.py":
                package_python.append(path)
            elif tests_dir and posix.startswith(tests_dir + "/"):
                scope = path.parent
                while not scope.is_dir():
                    scope = scope.parent
                result.python_tests.add(scope.relative_to(REPOSITORY_ROOT).as_posix())
            elif path.suffix == ".py":
                python_sources.append(path)
            elif tests_dir and not declared and not _package_documentation(path):
                result.python_tests.add(tests_dir)
                result.notes.append(f"{posix} is a non-Python package input; running {tests_dir}")
        elif posix.startswith("frontend/"):
            if posix == "frontend/pnpm-lock.yaml":
                documents = verify_inputs.documents(REPOSITORY_ROOT, posix, base)
                projects = verify_inputs.frontend_lock(*documents) if documents else None
                result.frontend_full.update(FRONTEND_PROJECTS if projects is None else projects)
                result.notes.append(
                    f"{posix}: {'shared environment or unknown lock scope' if projects is None else 'resolved dependency consumers'} -> {', '.join(sorted(result.frontend_full)) or 'none'}"
                )
                continue
            if posix in GLOBAL_FRONTEND_INPUTS:
                frontend_full = True
                result.notes.append(f"{posix} changes every frontend project")
                continue
            project = next((p for p in FRONTEND_PROJECTS if posix.startswith(f"frontend/{p}/")), None)
            if posix.endswith("/package.json"):
                _frontend_manifest(posix, project, base, result)
                continue
            if project is None or "/node_modules/" in posix:
                continue
            inside = posix[len(f"frontend/{project}/") :]
            if inside in FRONTEND_PROJECT_INPUTS:
                result.frontend_full.add(project)
                result.notes.append(f"{posix}: shared test/TypeScript configuration; running {project}")
            elif inside == "vite.config.ts" and (path.parent / "vitest.config.ts").is_file():
                # These projects have independent test configuration. Build-only changes
                # use their focused build fixture, or a production build if none exists.
                if path.is_file():
                    result.frontend_files.add(posix)
                if not declared:
                    result.frontend_build.add(project)
                result.notes.append(f"{posix}: independent Vitest config; selecting build validation")
            elif inside == "vite.config.ts":
                result.frontend_full.add(project)
                result.notes.append(f"{posix}: Vitest inherits Vite configuration; running {project}")
            elif path.suffix in FRONTEND_SUFFIXES:
                # Shared packages are imported by the applications; an application imports only itself.
                affected = FRONTEND_PROJECTS if project.startswith("packages/") else (project,)
                if not path.is_file():
                    result.frontend_full.update(affected)
                    continue
                result.frontend_files.add(posix)
                for candidate in affected:
                    result.frontend_related[candidate].add(posix)

    maps: dict[str, impact.ImpactMap | None] = {}
    mapped = _impact_selection(package_python, result, maps, consumers=consumers) if package_python else set()
    for path in package_python:
        posix = path.relative_to(REPOSITORY_ROOT).as_posix()
        if path in mapped:
            continue
        if path.name.startswith("test_") and posix.startswith(f"{_distribution_tests(path)}/") and path.is_file():
            result.python_tests.add(posix)
        else:
            python_sources.append(path)

    if python_sources:
        graph = graph or PythonGraph()
        for source in python_sources:
            if source not in graph.modules:
                if verify_dependencies.tests_for(source.relative_to(REPOSITORY_ROOT).as_posix(), REPOSITORY_ROOT):
                    continue
                tests_dir = _distribution_tests(source) or ("scripts/tests" if source.is_relative_to(SCRIPTS) else None)
                if tests_dir:
                    result.python_tests.add(tests_dir)
                    result.notes.append(
                        f"no impact map for deleted source {source.relative_to(REPOSITORY_ROOT)}; running {tests_dir}"
                    )
                continue
            owner = graph.modules[source].distribution
            affected = graph.affected_tests([source])
            if affected:
                names = sorted(path.relative_to(REPOSITORY_ROOT).as_posix() for path in affected)
                result.notes.append(
                    f"{source.relative_to(REPOSITORY_ROOT)}: Python dependency graph -> {', '.join(names)}"
                )
            if not affected:
                tests_dir = _distribution_tests(source) or ("scripts/tests" if source.is_relative_to(SCRIPTS) else None)
                if tests_dir:
                    result.python_tests.add(tests_dir)
                    result.notes.append(
                        f"no test imports {source.relative_to(REPOSITORY_ROOT).as_posix()}; running {tests_dir}"
                    )
                continue
            for path in affected:
                relative = path.relative_to(REPOSITORY_ROOT).as_posix()
                # Consumers of a shared package are widened in explicitly; CI runs them regardless.
                if consumers or graph.modules[path].distribution == owner:
                    result.python_tests.add(relative)
                else:
                    result.consumer_tests.add(relative)

    result.consumer_tests -= result.python_tests
    if result.consumer_tests:
        by_owner: dict[str, int] = defaultdict(int)
        for relative in result.consumer_tests:
            by_owner[relative.split("/")[1] if relative.startswith("packages/") else "scripts"] += 1
        summary = ", ".join(f"{count} in {owner}" for owner, count in sorted(by_owner.items()))
        result.notes.append(f"downstream tests not selected ({summary}); pass --consumers to include them")

    if python_full:
        result.python_tests = {"ALL"}
    if frontend_full:
        result.frontend_full = set(FRONTEND_PROJECTS)
    for project in result.frontend_full:
        result.frontend_related.pop(project, None)
        result.frontend_tests.pop(project, None)
    for project, sources in result.frontend_related.items():
        # Vitest's related graph includes its seed files, including explicit tests.
        # Merge both selections so a build fixture is never executed twice.
        sources.update(result.frontend_tests.pop(project, ()))
    _collapse_python_selection(result)
    result.python_seconds = _recorded_seconds(result.python_tests, maps)
    result._graph = graph
    return result


def _recorded_seconds(tests: set[str], maps: dict[str, impact.ImpactMap | None]) -> float | None:
    """Recorded serial time of package test selections; None when any part was never measured."""
    by_package: dict[str, list[str]] = defaultdict(list)
    for entry in tests:
        if not entry.startswith("packages/"):
            return None
        by_package[entry.split("/")[1]].append(entry)
    total = 0.0
    for package, entries in by_package.items():
        if package not in maps:
            maps[package] = impact.find_map(package)
        found = maps[package]
        seconds = impact.recorded_seconds(found, entries) if found else None
        if seconds is None:
            return None
        total += seconds
    return total if by_package else None


def _impact_selection(
    paths: list[Path], result: Plan, maps: dict[str, impact.ImpactMap | None], *, consumers: bool
) -> set[Path]:
    """Select node ids from recorded impact maps; returns the paths the owning package's map covered."""
    handled: set[Path] = set()
    posix = {path: path.relative_to(REPOSITORY_ROOT).as_posix() for path in paths}
    owners = {path: posix[path].split("/")[1] for path in paths}
    maps.update((package, impact.find_map(package)) for package in impact.packages_with_tests())
    for package in sorted(set(owners.values())):
        if maps.get(package) is None:
            result.notes.append(f"no impact map for {package}; selecting by import graph (make impact-record)")
    for package, found in sorted(maps.items()):
        if found is None:
            continue
        selection = impact.select(found, posix.values())
        own = package in owners.values()
        if own:
            handled.update(path for path in paths if owners[path] == package and posix[path] not in selection.unmapped)
            for path in sorted(selection.cosmetic):
                result.notes.append(f"{path}: comment, docstring, or formatting change only")
            if found.distance < 0:
                result.notes.append(
                    f"{package} impact map was recorded outside this history (rebase?); "
                    "selection also covers the upstream difference"
                )
            elif found.distance > impact.STALE_COMMITS:
                result.notes.append(
                    f"{package} impact map is {found.distance} commits behind HEAD; run make impact-record"
                )
        if own or consumers:
            result.python_tests.update(selection.tests)
        else:
            result.consumer_tests.update(selection.tests)
    return handled


def _collapse_python_selection(result: Plan) -> None:
    """Drop entries already covered by a selected parent directory or test file."""
    selected = sorted(result.python_tests, key=len)
    kept: list[str] = []
    for entry in selected:
        if any(entry == parent or entry.startswith((parent + "/", parent + "::")) for parent in kept):
            continue
        kept.append(entry)
    result.python_tests = set(kept)


# --------------------------------------------------------------------------- execution


@dataclass
class Step:
    name: str
    command: list[str]
    cwd: Path = REPOSITORY_ROOT
    env: dict[str, str] | None = None
    inputs: tuple[str, ...] = ("",)


def _python_inputs(owner: str, graph: PythonGraph) -> tuple[str, ...]:
    """Conservative package-level cache inputs, including transitive workspace imports."""
    common = ("pyproject.toml", "uv.lock", "conftest.py", "Makefile", "scripts")
    if owner == "scripts":
        return ("",)  # tooling tests may inspect any repository surface
    edges: dict[str, set[str]] = defaultdict(set)
    for path in PACKAGES.glob("*/pyproject.toml"):
        try:
            manifest = tomllib.loads(path.read_text())
        except (OSError, ValueError):
            return ("packages", *common)
        project = manifest.get("project", {})
        requirements = list(project.get("dependencies", []))
        for group in (
            *project.get("optional-dependencies", {}).values(),
            *manifest.get("dependency-groups", {}).values(),
        ):
            requirements.extend(item for item in group if isinstance(item, str))
        for requirement in requirements:
            if name := re.match(r"[\w.-]+", requirement):
                edges[path.parent.name].add(name[0].lower().replace("_", "-"))
    # Test imports can cross a workspace boundary even when it is only a root dev dependency.
    for target, importers in graph._importers.items():
        dependency = graph.modules.get(target)
        if dependency and dependency.distribution:
            for importer in importers:
                module = graph.modules.get(importer)
                if module and module.distribution:
                    edges[module.distribution].add(dependency.distribution)
    packages = verify_inputs.closure({owner}, edges)
    declared = verify_dependencies.inputs_for([f"packages/{owner}/tests"])
    return (*common, *(f"packages/{name}" for name in sorted(packages)), *sorted(declared))


def _contract_and_rust_steps(*, eip: bool, rust: bool, service_contract: bool) -> list[Step]:
    steps = []
    if eip:
        inputs = (
            "Makefile",
            "pyproject.toml",
            "uv.lock",
            "conftest.py",
            "scripts/tests/test_eip_codegen.py",
            *EIP_DIRS,
        )
        steps.append(Step("eip verify", ["make", "eip-verify"], inputs=inputs))
    if rust:
        steps.append(Step("rust check", ["make", "rust-check"], inputs=RUST_INPUTS))
        steps.append(Step("rust tests", ["make", "rust-test"], inputs=RUST_INPUTS))
    if service_contract:
        steps.append(Step("service contract check", ["make", "service-contract-check"], inputs=SERVICE_CONTRACT_INPUTS))
    return steps


def steps_for(result: Plan, graph: PythonGraph | None = None) -> list[Step]:
    steps: list[Step] = []
    static_commands = {
        "ruff": ["uv", "run", "--locked", "ruff", "check", "--no-fix", "packages", "scripts"],
        "ty": ["make", "typecheck"],
        "deptry": ["make", "deps-check"],
    }
    for check in sorted(result.static_checks):
        if check.startswith("typecheck "):
            project = check.split(" ", 1)[1]
            steps.append(Step(check, ["pnpm", "--filter", f"./{project}", "run", "typecheck"], cwd=FRONTEND))
        else:
            steps.append(Step(check + " configuration", static_commands[check]))
            if check == "ruff":
                steps.append(
                    Step(
                        "ruff configuration format",
                        ["uv", "run", "--locked", "ruff", "format", "--check", "packages", "scripts"],
                    )
                )
    if result.workflows or result.lint_all_workflows:
        # CI owns the actionlint version and compatibility flags; reuse its command.
        workflow = yaml.load(
            (REPOSITORY_ROOT / ".github/workflows/ci-automation.yml").read_text(), Loader=yaml.BaseLoader
        )
        validation = next(
            step for step in workflow["jobs"]["workflows"]["steps"] if step["name"] == "Validate workflows"
        )
        command = [part.replace("$PWD", str(REPOSITORY_ROOT)) for part in shlex.split(validation["run"])]
        if not result.lint_all_workflows:
            command.extend(sorted(result.workflows))
        steps.append(Step("actionlint", command, cwd=REPOSITORY_ROOT))
    python_files = sorted(result.python_files)
    if any(f.startswith("packages/a13n-service/") for f in python_files):
        steps.append(Step("Service import boundaries", ["make", "service-boundaries"]))
    if python_files:
        steps.append(Step("ruff check", ["uv", "run", "--locked", "ruff", "check", "--no-fix", *python_files]))
        steps.append(Step("ruff format", ["uv", "run", "--locked", "ruff", "format", "--check", *python_files]))
        # Tests are outside the full type gate; package build hooks run in the backend's environment.
        typed = [
            f
            for f in python_files
            if not f.startswith("scripts/tests/")
            and (not f.startswith("packages/") or ("/tests/" not in f and not f.endswith("/hatch_build.py")))
        ]
        if typed:
            steps.append(Step("ty", ["uv", "run", "--locked", "ty", "check", "--force-exclude", *typed]))
    if result.markdown_files:
        steps.append(
            Step(
                "mdformat", ["uv", "run", "--locked", "mdformat", "--check", "--number", *sorted(result.markdown_files)]
            )
        )
    steps.extend(_contract_and_rust_steps(eip=result.eip, rust=result.rust, service_contract=result.service_contract))
    frontend_files = sorted(result.frontend_files)
    if frontend_files:
        relative = [f[len("frontend/") :] for f in frontend_files]
        steps.append(Step("prettier", ["pnpm", "exec", "prettier", "--check", *relative], cwd=FRONTEND))
    for project in sorted(result.frontend_projects):
        if (
            any(f.startswith(f"frontend/{project}/") and f.endswith((".ts", ".tsx")) for f in frontend_files)
            or project in result.frontend_full
        ):
            steps.append(
                Step(f"typecheck {project}", ["pnpm", "--filter", f"./{project}", "run", "typecheck"], cwd=FRONTEND)
            )
    if result.python_tests:
        env = {**os.environ, "PYTEST_ADDOPTS": f"{os.environ.get('PYTEST_ADDOPTS', '')} {COMPACT_PYTEST}".strip()}
        if result.python_tests == {"ALL"}:
            steps.append(Step("python tests (all)", ["make", "test"], env=env))
        else:
            by_owner: dict[str, list[str]] = defaultdict(list)
            for entry in sorted(result.python_tests):
                owner = entry.split("/")[1] if entry.startswith("packages/") else "scripts"
                by_owner[owner].append(entry)
            if graph is None and any(owner != "scripts" for owner in by_owner):
                graph = PythonGraph(REPOSITORY_ROOT)
            for owner, entries in by_owner.items():
                if any("::" in entry for entry in entries):
                    # Node ids may contain spaces and brackets, so the runner reads them from a file.
                    with tempfile.NamedTemporaryFile(
                        "w", prefix="a13n-verify-", suffix=".txt", delete=False
                    ) as listing:
                        listing.write("\n".join(entries) + "\n")
                    selection = f"@{listing.name}"
                else:
                    selection = " ".join(entries)
                command = ["make", "test", f"PYTHON_TEST_DIRS={selection}"]
                if result.python_seconds is not None and result.python_seconds < SERIAL_SECONDS:
                    command.append("PYTHON_TEST_WORKERS=0")
                inputs = _python_inputs(owner, graph) if graph and owner != "scripts" else ("",)
                steps.append(Step(f"python tests {owner}", command, env=env, inputs=inputs))
    for project, tests in sorted(result.frontend_tests.items()):
        relative = [str(REPOSITORY_ROOT / test) for test in sorted(tests)]
        steps.append(
            Step(
                f"vitest selected {project}",
                ["pnpm", "--filter", f"./{project}", "exec", "vitest", "run", *relative, "--reporter=dot"],
                cwd=FRONTEND,
            )
        )
    for project in sorted(result.frontend_full):
        steps.append(
            Step(
                f"vitest {project}",
                ["pnpm", "--filter", f"./{project}", "exec", "vitest", "run", "--reporter=dot"],
                cwd=FRONTEND,
            )
        )
    for project, files in sorted(result.frontend_related.items()):
        related = [str(REPOSITORY_ROOT / f) for f in sorted(files)]
        steps.append(
            Step(
                f"vitest related {project}",
                [
                    "pnpm",
                    "--filter",
                    f"./{project}",
                    "exec",
                    "vitest",
                    "related",
                    *related,
                    "--run",
                    "--reporter=dot",
                    "--passWithNoTests",
                ],
                cwd=FRONTEND,
            )
        )
    if result.examples:
        steps.append(Step("examples", ["make", "examples-check-all"]))
    for project in sorted(result.frontend_build):
        steps.append(Step(f"build {project}", ["pnpm", "--filter", f"./{project}", "run", "build"], cwd=FRONTEND))
    for step in steps:
        if step.cwd == FRONTEND:
            projects = [p for p in FRONTEND_PROJECTS if p in step.name]
            step.inputs = (
                "Makefile",
                "scripts/verify.py",
                "scripts/verify_inputs.py",
                "scripts/verify_cache.py",
                "scripts/verify_dependencies.py",
                "frontend/package.json",
                "frontend/pnpm-lock.yaml",
                "frontend/pnpm-workspace.yaml",
                "frontend/.prettier*",
                "frontend/packages",
                *(f"frontend/{p}" for p in projects),
                *(result.frontend_files if not projects else ()),
            )
            step.inputs += tuple(sorted(verify_dependencies.inputs_for(f"frontend/{p}" for p in projects)))
        elif step.name in {"ruff check", "ruff format", "mdformat"}:
            step.inputs = (
                "pyproject.toml",
                "uv.lock",
                ".mdformat.toml",
                "scripts/verify.py",
                *python_files,
                *sorted(result.markdown_files),
            )
    return steps


def full_steps() -> list[Step]:
    return [
        Step("lint", ["make", "lint"]),
        Step("typecheck", ["make", "typecheck"]),
        Step("frontend check", ["make", "frontend-check"]),
        *_contract_and_rust_steps(eip=True, rust=True, service_contract=True),
        Step("python tests (all)", ["make", "test"]),
        Step("frontend tests", ["make", "frontend-test"]),
        Step("examples", ["make", "examples-check-all"]),
    ]


def run(steps: list[Step], *, dry_run: bool, cache: verify_cache.Successes | None = None) -> int:
    try:
        return _run_steps(steps, dry_run=dry_run, cache=cache)
    finally:
        for step in steps:
            for argument in step.command:
                if argument.startswith("PYTHON_TEST_DIRS=@"):
                    Path(argument.split("@", 1)[1]).unlink(missing_ok=True)


def _run_steps(steps: list[Step], *, dry_run: bool, cache: verify_cache.Successes | None) -> int:
    failures = 0
    for step in steps:
        signature = cache.signature(step.command, step.cwd, step.inputs, step.env) if cache else None
        if cache and cache.passed.get(step.name) == signature:
            print(f"\n==> {step.name}: reusing successful check (inputs unchanged)", flush=True)
            continue
        shown = " ".join(step.command)
        if len(shown) > 200:
            shown = shown[:197] + "..."
        print(f"\n==> {step.name}: {shown}", flush=True)
        if dry_run:
            continue
        started = time.monotonic()
        result = subprocess.run(step.command, cwd=step.cwd, env=step.env, check=False)
        if cache:
            cache.save(step.name, signature if result.returncode == 0 else None)
        elapsed = time.monotonic() - started
        status = "ok" if result.returncode == 0 else f"FAILED ({result.returncode})"
        print(f"<== {step.name}: {status} in {elapsed:.1f}s", flush=True)
        failures += result.returncode != 0
    return 1 if failures else 0


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--base",
        help=f"Verify every change since the merge base with this ref (default {DEFAULT_BASE}) instead of "
        "only the changes since the last passing run",
    )
    parser.add_argument("--full", action="store_true", help="Run the complete lint, type, and test gates instead")
    parser.add_argument("--dry-run", action="store_true", help="Print the selected steps without running them")
    parser.add_argument(
        "--no-cache",
        action="store_true",
        help="Rerun checks after changing external services or ignored environment inputs",
    )
    parser.add_argument(
        "--consumers", action="store_true", help="Also run tests in other packages that import the changed modules"
    )
    parser.add_argument("paths", nargs="*", help="Treat these paths as the change set instead of consulting git")
    args = parser.parse_args(argv)

    if args.dry_run:
        return _verify(args)
    # Include explicit paths, --full and --no-cache. Wait before clearing records
    # or taking a snapshot, so the next run sees the preceding run's final state.
    with verify_cache.worktree_lock(_git_path("a13n-verify.lock")):
        return _verify(args)


def _verify(args: argparse.Namespace) -> int:
    if args.no_cache and not args.dry_run:
        _git_path(PASSED_RECORD).unlink(missing_ok=True)
        _git_path("a13n-verify-checks").unlink(missing_ok=True)
    tree = None if args.paths or args.dry_run else snapshot()
    if args.full:
        status = run(full_steps(), dry_run=args.dry_run)
    else:
        status = verify_changes(args, tree)
    if status == 0 and tree is not None:
        record_passed(tree, consumers=args.consumers or args.full)
    return status


def verify_changes(args: argparse.Namespace, tree: str | None) -> int:
    files = args.paths
    since = "given"
    base = "HEAD"
    if not files:
        base = _git("merge-base", args.base or DEFAULT_BASE, "HEAD").strip()
        files = changed_files(args.base or DEFAULT_BASE)
        since = f"since {args.base or DEFAULT_BASE}"
        passed = None if args.base or args.no_cache else passed_tree(consumers=args.consumers)
        if passed is not None:
            # Everything the last passing run covered still holds for files unchanged since then.
            since_passed = changes_between(passed, tree or snapshot())
            if len(since_passed) <= len(files):
                files, since = since_passed, "since the last passing verify"
                base = passed
    if not files:
        print(f"no changes {since}; nothing to verify")
        return 0
    result = plan(files, consumers=args.consumers, base=base)
    print(f"{len(files)} changed file(s) {since}")
    for note in result.notes:
        print(f"  note: {note}")
    if result.python_tests:
        targets = (
            "every Python suite"
            if result.python_tests == {"ALL"}
            else f"{len(result.python_tests)} Python test target(s)"
        )
        if result.python_seconds is not None:
            targets += f", recorded at {result.python_seconds:.1f}s"
        print(f"  selected: {targets}")
    for project in sorted(result.frontend_projects):
        scope = (
            "full run"
            if project in result.frontend_full
            else f"{len(result.frontend_related.get(project, ()))} related source(s), {len(result.frontend_tests.get(project, ()))} explicit test file(s)"
        )
        print(f"  selected: {project} ({scope})")
    steps = steps_for(result, graph=result._graph)
    if not steps:
        print("changes touch no verifiable inputs")
        return 0
    cache = (
        verify_cache.Successes(REPOSITORY_ROOT, _git_path("a13n-verify-checks"), tree)
        if tree and not args.no_cache
        else None
    )
    return run(steps, dry_run=args.dry_run, cache=cache)


if __name__ == "__main__":
    raise SystemExit(main())
