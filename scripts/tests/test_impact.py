from __future__ import annotations

import gzip
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

import pytest
from tia import astmap

from scripts import impact, verify

SOURCE = '''"""Models."""

LIMIT = 1


def value():
    return LIMIT


def other():
    return 2
'''
TESTS = """from a13n_core import models


def test_value():
    assert models.value() == 1


def test_other():
    assert models.other() == 2
"""
SETTINGS_SOURCE = """class Settings:
    limit = 1

    def current(self):
        return self.limit
"""
MODELS = "packages/a13n-core/a13n_core/models.py"
SETTINGS = "packages/a13n-core/a13n_core/settings.py"
UNMEASURED = "packages/a13n-core/a13n_core/unmeasured.py"
TEST_FILE = "packages/a13n-core/tests/test_models.py"
PACKAGE = "a13n-core"


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture(scope="module", autouse=True)
def _xdist_recording_process(request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory):
    """Start the xdist recording subprocess immediately so it overlaps with earlier tests."""
    module_path = Path(__file__).resolve()
    needed = any(
        Path(item.path).resolve() == module_path
        and item.originalname == "test_recording_under_xdist_writes_a_map_without_group_suffixes"
        for item in request.session.items
    )
    if not needed:
        yield None
        return
    work = tmp_path_factory.mktemp("impact-xdist")
    root = Path(verify.REPOSITORY_ROOT)
    target = work / "map.json.gz"
    env = {
        **os.environ,
        impact.MAP_VARIABLE: str(target),
        impact.COVERAGE_VARIABLE: str(work / "coverage"),
        "COVERAGE_CORE": "ctrace",
        "PYTHONPATH": str(root),
        "PYTEST_ADDOPTS": "",
    }
    planning = "scripts/tests/test_verify.py::test_parent_directory_absorbs_child_selections"
    reporting = "scripts/tests/test_ci_inputs.py::test_failure_report_contains_fixture_phase_and_captured_output"
    command = [
        sys.executable,
        "-m",
        "pytest",
        "-v",
        "-n",
        "2",
        "--dist",
        "loadgroup",
        "-p",
        "scripts.impact",
        planning,
        reporting,
    ]
    process = subprocess.Popen(
        command,
        cwd=root,
        env=env,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        yield process, target, root, planning, reporting
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)


@pytest.fixture(scope="module")
def _repo_template(tmp_path_factory: pytest.TempPathFactory) -> tuple[Path, str, bytes]:
    base = tmp_path_factory.mktemp("impact-repo-template")
    repo_dir = base / "repo"
    repo_dir.mkdir()
    for relative, content in {
        MODELS: SOURCE,
        SETTINGS: SETTINGS_SOURCE,
        UNMEASURED: "X = 1\n",
        TEST_FILE: TESTS,
    }.items():
        path = repo_dir / relative
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content)
    _git(repo_dir, "init", "-q")
    _git(repo_dir, "-c", "user.name=t", "-c", "user.email=t@example.com", "add", ".")
    _git(repo_dir, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "base")
    ref = _git(repo_dir, "rev-parse", "HEAD")
    document = {
        "version": 5,
        "ref": ref,
        "tests": {
            f"{TEST_FILE}::test_value": {MODELS: ["value"], TEST_FILE: ["test_value"]},
            f"{TEST_FILE}::test_other": {MODELS: ["other"], TEST_FILE: ["test_other"]},
            f"{TEST_FILE}::test_settings": {SETTINGS: ["Settings.current"]},
            f"{TEST_FILE}::test_unrelated_a": {},
            f"{TEST_FILE}::test_unrelated_b": {},
        },
        "reads": {},
        "funcmaps": {
            relative: {str(n): q for n, q in astmap.line_to_qualname_from_file(str(repo_dir / relative)).items()}
            for relative in (MODELS, SETTINGS, TEST_FILE)
        },
        "dynamic": {},
        "durations": {
            f"{TEST_FILE}::test_value": 0.5,
            f"{TEST_FILE}::test_other": 1.5,
            f"{TEST_FILE}::test_settings": 1,
        },
    }
    compressed = gzip.compress(json.dumps(document).encode("utf-8"))
    return repo_dir, ref, compressed


@pytest.fixture
def repo(tmp_path: Path, monkeypatch: pytest.MonkeyPatch, _repo_template: tuple[Path, str, bytes]) -> Path:
    """A committed miniature repository with a recorded map: two mapped tests, two unrelated ones."""
    template_repo, ref, compressed = _repo_template
    repo_dir = tmp_path / "repo"
    shutil.copytree(template_repo, repo_dir)
    monkeypatch.setattr(impact, "REPOSITORY_ROOT", repo_dir)
    monkeypatch.setattr(verify, "REPOSITORY_ROOT", repo_dir)
    monkeypatch.setattr(verify, "PACKAGES", repo_dir / "packages")
    monkeypatch.setenv("XDG_CACHE_HOME", str(tmp_path / "cache"))
    target = impact.map_path(PACKAGE, ref)
    target.parent.mkdir(parents=True)
    target.write_bytes(compressed)
    return repo_dir


def _select(root: Path, *files: str) -> impact.Selection:
    found = impact.find_map(PACKAGE)
    assert found is not None
    return impact.select(found, files or (MODELS,))


def test_find_map_walks_ancestors_and_reports_distance(repo: Path) -> None:
    assert impact.find_map("a13n-missing") is None
    found = impact.find_map(PACKAGE)
    assert found is not None and found.distance == 0 and len(found.tests) == 5
    (repo / "note.txt").write_text("later\n")
    _git(repo, "add", "note.txt")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "later")
    found = impact.find_map(PACKAGE)
    assert found is not None and found.distance == 1


def test_find_map_falls_back_to_a_recorded_commit_outside_the_history(repo: Path) -> None:
    base = _git(repo, "rev-parse", "HEAD")
    (repo / "note.txt").write_text("side\n")
    _git(repo, "add", "note.txt")
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "side")
    recorded = _git(repo, "rev-parse", "HEAD")
    _git(repo, "reset", "-q", "--hard", base)  # the recorded commit exists but is no longer an ancestor
    with gzip.open(impact.map_path(PACKAGE, base), "rt") as handle:
        document = json.load(handle)
    impact.map_path(PACKAGE, base).unlink()
    with gzip.open(impact.map_path(PACKAGE, recorded), "wt") as handle:
        json.dump({**document, "ref": recorded}, handle)
    found = impact.find_map(PACKAGE)
    assert found is not None and found.distance == -1 and found.commit == recorded
    (repo / MODELS).write_text(SOURCE.replace("    return LIMIT", "    return LIMIT + 0"))
    assert _select(repo).tests == {f"{TEST_FILE}::test_value"}


def test_module_level_edit_or_insertion_selects_every_test_touching_the_file(repo: Path) -> None:
    (repo / MODELS).write_text(SOURCE.replace("LIMIT = 1", "LIMIT = 2"))
    assert _select(repo).tests == {f"{TEST_FILE}::test_value", f"{TEST_FILE}::test_other"}
    (repo / MODELS).write_text(SOURCE.replace('"""Models."""\n', '"""Models."""\nimport os  # noqa: F401\n'))
    assert _select(repo).tests == {f"{TEST_FILE}::test_value", f"{TEST_FILE}::test_other"}


def test_class_body_edit_selects_every_test_touching_the_file(repo: Path) -> None:
    # Class bodies run at import, outside every test, so the map never records the class itself.
    (repo / SETTINGS).write_text(SETTINGS_SOURCE.replace("limit = 1", "limit = 2"))
    assert _select(repo, SETTINGS).tests == {f"{TEST_FILE}::test_settings"}


def test_cosmetic_change_and_unmapped_file_are_reported(repo: Path) -> None:
    (repo / MODELS).write_text(SOURCE.replace('"""Models."""', '"""Domain models."""'))
    selection = _select(repo)
    assert selection.tests == set() and selection.cosmetic == {MODELS}
    (repo / UNMEASURED).write_text("X = 2\n")  # tracked, changed, but no test ever executed it
    (repo / MODELS).write_text(SOURCE.replace("    return LIMIT", "    return LIMIT + 0"))
    selection = _select(repo, MODELS, UNMEASURED)
    assert selection.unmapped == {UNMEASURED} and selection.tests == {f"{TEST_FILE}::test_value"}


def test_large_selections_keep_only_affected_tests(repo: Path) -> None:
    (repo / MODELS).write_text(SOURCE.replace("LIMIT = 1", "LIMIT = 2"))
    found = impact.find_map(PACKAGE)
    assert found is not None
    found.tests.pop(f"{TEST_FILE}::test_unrelated_a")
    found.tests.pop(f"{TEST_FILE}::test_unrelated_b")
    selection = impact.select(found, [MODELS])
    assert selection.tests == {f"{TEST_FILE}::test_value", f"{TEST_FILE}::test_other"}


@pytest.mark.parametrize(
    "replacement",
    [
        TESTS + "\n\ndef test_new():\n    assert False\n",
        TESTS.replace("test_value", "test_renamed"),
        TESTS.replace(
            "def test_value():", "import pytest\n\n@pytest.mark.parametrize('value', [1, 2])\ndef test_value(value):"
        ),
    ],
    ids=["added", "renamed", "parametrized"],
)
def test_changed_test_file_runs_current_tests_instead_of_recorded_nodeids(repo: Path, replacement: str) -> None:
    (repo / TEST_FILE).write_text(replacement)
    result = verify.plan(verify.changed_files("HEAD"), graph=verify.PythonGraph(repo))
    assert result.python_tests == {TEST_FILE}


def test_deleted_source_uses_recorded_dependents_without_linting_missing_file(repo: Path) -> None:
    (repo / MODELS).unlink()
    files = verify.changed_files("HEAD")
    assert files == [MODELS]
    result = verify.plan(files, graph=verify.PythonGraph(repo))
    assert result.python_tests == {f"{TEST_FILE}::test_value", f"{TEST_FILE}::test_other"}
    assert not result.python_files


def test_deleted_unmapped_source_falls_back_to_own_package(repo: Path) -> None:
    (repo / UNMEASURED).unlink()
    result = verify.plan(verify.changed_files("HEAD"), graph=verify.PythonGraph(repo))
    assert result.python_tests == {f"packages/{PACKAGE}/tests"}
    assert not result.python_files


def test_renamed_source_keeps_old_path_for_selecting_dependents(repo: Path) -> None:
    renamed = MODELS.replace("models.py", "renamed.py")
    (repo / MODELS).rename(repo / renamed)
    _git(repo, "add", "-A")
    assert verify.changed_files("HEAD") == [MODELS, renamed]
    assert _select(repo, MODELS).tests == {f"{TEST_FILE}::test_value", f"{TEST_FILE}::test_other"}


def test_test_file_changed_since_the_recording_runs_in_full(repo: Path) -> None:
    # The recorded node ids of a test file edited after the recording may no longer exist.
    (repo / TEST_FILE).write_text(TESTS.replace("test_value", "test_renamed"))
    _git(repo, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qam", "rename")
    (repo / MODELS).write_text(SOURCE.replace("    return LIMIT", "    return LIMIT + 0"))
    assert _select(repo).tests == {TEST_FILE}


def test_deleted_tests_are_not_selected_from_old_maps(repo: Path) -> None:
    (repo / MODELS).write_text(SOURCE.replace("return LIMIT", "return LIMIT + 1"))
    (repo / TEST_FILE).unlink()
    result = verify.plan(verify.changed_files("HEAD"), graph=verify.PythonGraph(repo))
    assert not result.python_tests


def test_verify_plan_prefers_the_map_and_falls_back_for_unmapped_files(repo: Path) -> None:
    (repo / MODELS).write_text(SOURCE.replace("    return LIMIT", "    return LIMIT + 0"))
    result = verify.plan([MODELS], graph=verify.PythonGraph(repo))
    assert result.python_tests == {f"{TEST_FILE}::test_value"}
    result = verify.plan([MODELS, TEST_FILE, "packages/a13n-core/tests/conftest.py"], graph=verify.PythonGraph(repo))
    assert result.python_tests == {"packages/a13n-core/tests"}
    steps = verify.steps_for(verify.plan([MODELS], graph=verify.PythonGraph(repo)))
    listing = steps[-1].command[2]
    assert listing.startswith("PYTHON_TEST_DIRS=@")
    assert Path(listing.split("@", 1)[1]).read_text().strip() == f"{TEST_FILE}::test_value"


def test_short_recorded_selections_run_without_xdist_workers(repo: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    found = impact.find_map(PACKAGE)
    assert found is not None
    assert impact.recorded_seconds(found, [f"{TEST_FILE}::test_value", TEST_FILE]) == 3.5
    assert impact.recorded_seconds(found, ["packages/a13n-core/tests"]) == 3
    assert impact.recorded_seconds(found, [f"{TEST_FILE}::test_unrelated_a"]) is None
    (repo / MODELS).write_text(SOURCE.replace("LIMIT = 1", "LIMIT = 2"))
    result = verify.plan([MODELS], graph=verify.PythonGraph(repo))
    assert result.python_seconds == 2
    assert verify.steps_for(result)[-1].command[-1] == "PYTHON_TEST_WORKERS=0"
    monkeypatch.setattr(verify, "SERIAL_SECONDS", 1)
    assert "PYTHON_TEST_WORKERS=0" not in verify.steps_for(result)[-1].command


def test_recording_under_xdist_writes_a_map_without_group_suffixes(_xdist_recording_process) -> None:
    # The root pytest hook puts these files in different xdist groups. Each
    # worker contributes coverage, including a nested failing reporting run.
    assert _xdist_recording_process is not None
    process, target, root, planning, reporting = _xdist_recording_process
    stdout, stderr = process.communicate(timeout=60)
    assert process.returncode == 0, stdout + stderr
    workers: set[str] = set()
    for nodeid in (planning, reporting):
        match = re.search(r"\[(gw\d+)\].*PASSED\s+" + re.escape(nodeid), stdout)
        assert match is not None, stdout
        workers.add(match[1])
    assert len(workers) == 2, stdout
    with gzip.open(target, "rt") as handle:
        document = json.load(handle)
    assert set(document["tests"]) == {planning, reporting}
    assert set(document["durations"]) == {planning, reporting}
    assert "plan" in document["tests"][planning]["scripts/verify.py"]
    assert "plan" in document["funcmaps"]["scripts/verify.py"].values()
    assert reporting.split("::")[1] in document["tests"][reporting]["scripts/tests/test_ci_inputs.py"]
    assert document["ref"] == _git(root, "rev-parse", "HEAD")


@pytest.mark.parametrize("side_branch", [False, True])
def test_old_maps_are_not_loaded(repo, monkeypatch, side_branch):
    base = _git(repo, "rev-parse", "HEAD")
    if side_branch:
        _git(repo, "branch", "mainline")
    for _ in range(3):
        _git(repo, "-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "step", "--allow-empty")
    if side_branch:
        recorded = _git(repo, "rev-parse", "HEAD")
        impact.map_path(PACKAGE, base).rename(impact.map_path(PACKAGE, recorded))
        _git(repo, "switch", "mainline")
    monkeypatch.setattr(impact, "SEARCH_COMMITS", 2)
    monkeypatch.setattr(impact, "MAX_FALLBACK_COMMITS", 2)
    assert impact.find_map(PACKAGE) is None


def test_missing_map_object_is_ignored_without_stderr(repo, capfd):
    base = _git(repo, "rev-parse", "HEAD")
    impact.map_path(PACKAGE, base).rename(impact.map_path(PACKAGE, "0" * len(base)))
    assert impact.find_map(PACKAGE) is None
    assert not capfd.readouterr().err


def test_unmapped_files_do_not_diff_against_the_recorded_commit(repo, monkeypatch):
    def unexpected_diff(*args, **kwargs):
        pytest.fail("No requested file appears in the impact map")

    monkeypatch.setattr("tia.diff.changed_lines", unexpected_diff)
    assert _select(repo, UNMEASURED, "README.md") == impact.Selection(unmapped={UNMEASURED})
