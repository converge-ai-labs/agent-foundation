from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import threading
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from queue import Queue
from typing import Any

import pytest

from scripts import verify, verify_cache


@pytest.fixture(scope="module")
def _repository_template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("verify-cache-template")

    def git(*args: str) -> str:
        return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True).stdout.strip()

    git("init", "-q")
    for name in ("backend.py", "frontend.ts", "shared.json"):
        (root / name).write_text("original")
    git("add", ".")
    git("-c", "user.name=t", "-c", "user.email=t@example.com", "commit", "-qm", "initial")
    return root


@pytest.fixture
def repository(tmp_path: Path, monkeypatch, _repository_template: Path):
    repo = tmp_path / "repo"
    shutil.copytree(_repository_template, repo)
    monkeypatch.setattr(verify, "REPOSITORY_ROOT", repo)
    return repo


def test_failure_does_not_discard_unaffected_successes(repository: Path, monkeypatch, capsys) -> None:
    record = repository / ".git/checks.json"
    steps = [
        verify.Step("backend", ["check", "backend"], cwd=repository, inputs=("backend.py", "shared.json")),
        verify.Step("frontend", ["check", "frontend"], cwd=repository, inputs=("frontend.ts", "shared.json")),
    ]
    calls = []
    fail_frontend = True
    real_run = subprocess.run

    def run(command, **kwargs):
        if command[0] != "check":
            return real_run(command, **kwargs)
        calls.append(command[1])
        return subprocess.CompletedProcess(command, int(fail_frontend and command[1] == "frontend"))

    monkeypatch.setattr(subprocess, "run", run)

    def verify_now() -> int:
        cache = verify_cache.Successes(repository, record, verify.snapshot())
        return verify.run(steps, dry_run=False, cache=cache)

    assert verify_now() == 1
    assert calls == ["backend", "frontend"]
    (repository / "frontend.ts").write_text("fixed")
    fail_frontend = False
    calls.clear()
    assert verify_now() == 0
    assert calls == ["frontend"]
    assert "backend: reusing successful check" in capsys.readouterr().out
    calls.clear()
    (repository / "shared.json").write_text("changed")
    assert verify_now() == 0
    assert calls == ["backend", "frontend"]
    calls.clear()
    monkeypatch.setenv("PYTEST_ADDOPTS", "--new-option")
    assert verify_now() == 0
    assert calls == ["backend", "frontend"]


def test_cache_keys_use_nodeids_and_detect_deletions_and_new_inputs(repository: Path, tmp_path: Path) -> None:
    cache = verify_cache.Successes(repository, repository / ".git/checks.json", verify.snapshot())
    listings = [tmp_path / "first.txt", tmp_path / "second.txt"]
    for listing in listings:
        listing.write_text("tests/test_example.py::test_value[a b]\n")

    def signature(cache, listing):
        return cache.signature(["make", "test", f"PYTHON_TEST_DIRS=@{listing}"], repository, ("backend.py",), None)

    first = signature(cache, listings[0])
    assert signature(cache, listings[1]) == first
    listings[1].write_text("tests/test_example.py::test_value[c]\n")
    assert signature(cache, listings[1]) != first
    (repository / "backend.py").unlink()
    changed = verify_cache.Successes(repository, repository / ".git/checks.json", verify.snapshot())
    assert signature(changed, listings[0]) != first


def test_dry_run_never_records_success(repository: Path) -> None:
    record = repository / ".git/checks.json"
    cache = verify_cache.Successes(repository, record, verify.snapshot())
    assert verify.run([verify.Step("unused", ["does-not-exist"])], dry_run=True, cache=cache) == 0
    assert not record.exists()


def test_declared_globs_include_new_resource_inputs(repository: Path) -> None:
    record = repository / ".git/checks.json"
    before = verify_cache.Successes(repository, record, verify.snapshot())
    inputs = ("config/*.json",)
    signature = before.signature(["check"], repository, inputs, None)
    (repository / "config").mkdir()
    (repository / "config/new.json").write_text("{}")
    after = verify_cache.Successes(repository, record, verify.snapshot())
    assert after.signature(["check"], repository, inputs, None) != signature


def _start_verify_process(
    processes: list[subprocess.Popen[str]], root: Path, name: str, *args: str
) -> tuple[subprocess.Popen[str], Queue[str]]:
    script = """
import sys
from pathlib import Path
from scripts import verify, verify_cache

verify.REPOSITORY_ROOT = Path(sys.argv[1])
name = sys.argv[2]

def check(args, tree):
    records = verify_cache.Successes(verify.REPOSITORY_ROOT, verify._git_path('a13n-verify-checks'), tree)
    previous = ','.join(sorted(records.passed))
    records.save(name, name)
    print('entered', name, previous, flush=True)
    sys.stdin.readline()
    return 0

verify.verify_changes = check
raise SystemExit(verify.main(sys.argv[3:]))
"""
    process = subprocess.Popen(
        [sys.executable, "-c", script, str(root), name, *args],
        stdin=subprocess.PIPE,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env={**os.environ, "PYTHONPATH": str(Path(verify.__file__).resolve().parents[1])},
    )
    processes.append(process)
    output: Queue[str] = Queue()

    def read_output():
        assert process.stdout is not None
        for line in process.stdout:
            output.put(line.strip())

    threading.Thread(target=read_output, daemon=True).start()
    return process, output


def _cleanup_processes(processes: list[subprocess.Popen[str]]) -> None:
    for process in processes:
        if process.poll() is None:
            process.kill()
        process.wait(timeout=10)
        for stream in (process.stdin, process.stdout):
            if stream is not None:
                stream.close()


def _release(process: subprocess.Popen[str]) -> None:
    assert process.stdin is not None
    process.stdin.write("\n")
    process.stdin.flush()
    assert process.wait(timeout=10) == 0


def _run_concurrent_verify(repo: Path, no_cache: bool, terminate: bool) -> dict[str, Any]:
    processes: list[subprocess.Popen[str]] = []
    try:
        first, first_output = _start_verify_process(processes, repo, "first")
        first_entered = first_output.get(timeout=10)
        record = repo / ".git/a13n-verify-checks"
        second, second_output = _start_verify_process(processes, repo, "second", *(["--no-cache"] if no_cache else []))
        second_waiting = second_output.get(timeout=10)
        record_while_locked = json.loads(record.read_text())
        if terminate:
            first.kill()
            first.wait(timeout=10)
        else:
            _release(first)
        second_entered = second_output.get(timeout=10)
        _release(second)
        final_record = json.loads(record.read_text())
        return {
            "repo": repo,
            "first_entered": first_entered,
            "second_waiting": second_waiting,
            "record_while_locked": record_while_locked,
            "second_entered": second_entered,
            "final_record": final_record,
        }
    finally:
        _cleanup_processes(processes)


def _run_other_worktree(repo: Path) -> dict[str, Any]:
    other = repo.parent / "other-worktree"
    subprocess.run(
        ["git", "worktree", "add", "--detach", str(other), "HEAD"], cwd=repo, capture_output=True, check=True
    )
    processes: list[subprocess.Popen[str]] = []
    try:
        first, first_output = _start_verify_process(processes, repo, "first")
        first_entered = first_output.get(timeout=10)
        second, second_output = _start_verify_process(processes, other, "second")
        second_entered = second_output.get(timeout=10)
        first_poll = first.poll()
        _release(second)
        _release(first)
        return {
            "repo": repo,
            "first_entered": first_entered,
            "second_entered": second_entered,
            "first_poll": first_poll,
        }
    finally:
        _cleanup_processes(processes)


@pytest.fixture(scope="module", autouse=True)
def _concurrent_results_future(
    request: pytest.FixtureRequest,
    tmp_path_factory: pytest.TempPathFactory,
    _repository_template: Path,
):
    """Start multi-process lock scenarios in the background so they overlap with earlier tests."""
    module_path = Path(__file__).resolve()
    root = tmp_path_factory.mktemp("verify-cache-concurrent")
    tasks: list[tuple[str, Any]] = []
    for index, item in enumerate(request.session.items):
        if Path(item.path).resolve() != module_path:
            continue
        if item.originalname == "test_concurrent_verify_waits_then_reads_completed_records":
            params = item.callspec.params
            case_dir = root / f"concurrent-{index}"
            repo = case_dir / "repo"
            shutil.copytree(_repository_template, repo)
            tasks.append(
                (
                    item.nodeid,
                    lambda r=repo, nc=params["no_cache"], term=params["terminate"]: _run_concurrent_verify(r, nc, term),
                )
            )
        elif item.originalname == "test_other_worktree_does_not_wait_for_active_verify":
            case_dir = root / f"worktree-{index}"
            repo = case_dir / "repo"
            shutil.copytree(_repository_template, repo)
            tasks.append((item.nodeid, lambda r=repo: _run_other_worktree(r)))
    if not tasks:
        yield {}
        return
    pool = ThreadPoolExecutor(max_workers=len(tasks))
    futures = {nodeid: pool.submit(fn) for nodeid, fn in tasks}
    try:
        yield futures
    finally:
        pool.shutdown(wait=True)


@pytest.fixture(scope="module")
def _concurrent_results(_concurrent_results_future) -> dict[str, dict[str, Any]]:
    return {nodeid: future.result() for nodeid, future in _concurrent_results_future.items()}


@pytest.mark.parametrize("no_cache", [False, True])
@pytest.mark.parametrize("terminate", [False, True])
def test_concurrent_verify_waits_then_reads_completed_records(
    request: pytest.FixtureRequest, monkeypatch, _concurrent_results, no_cache, terminate
):
    result = _concurrent_results[request.node.nodeid]
    monkeypatch.setattr(verify, "REPOSITORY_ROOT", result["repo"])
    assert result["first_entered"] == "entered first"
    assert result["second_waiting"].startswith("waiting for another verify run in this worktree")
    # In particular, --no-cache must not clear a running process's results before locking.
    assert result["record_while_locked"] == {"first": "first"}
    assert result["second_entered"] == ("entered second" if no_cache else "entered second first")
    assert result["final_record"] == ({"second": "second"} if no_cache else {"first": "first", "second": "second"})
    # The parent and child environments differ; inspect the completed baseline directly.
    tree, mode, _context = verify._git_path(verify.PASSED_RECORD).read_text().split()
    assert (tree, mode) == (verify.snapshot(), "changed")


def test_other_worktree_does_not_wait_for_active_verify(
    request: pytest.FixtureRequest, monkeypatch, _concurrent_results
):
    result = _concurrent_results[request.node.nodeid]
    monkeypatch.setattr(verify, "REPOSITORY_ROOT", result["repo"])
    assert result["first_entered"] == "entered first"
    assert result["second_entered"] == "entered second"
    assert result["first_poll"] is None
    assert json.loads(verify._git_path("a13n-verify-checks").read_text()) == {"first": "first"}


def test_dry_run_does_not_acquire_worktree_lock(repository: Path, monkeypatch):
    def unexpected_lock(_path):
        pytest.fail("dry-run should not wait for the verification lock")

    monkeypatch.setattr(verify_cache, "worktree_lock", unexpected_lock)
    monkeypatch.setattr(verify, "plan", lambda *args, **kwargs: verify.Plan())
    assert verify.main(["--dry-run", "--no-cache", "README.md"]) == 0


def test_passed_baseline_expires_when_gate_coverage_changes(repository, monkeypatch):
    tree = verify.snapshot()
    verify.record_passed(tree, consumers=False)
    assert verify.passed_tree(consumers=False) == tree
    monkeypatch.setattr(verify_cache, "CACHE_VERSION", verify_cache.CACHE_VERSION + 1)
    assert verify.passed_tree(consumers=False) is None


def test_environment_tracks_selected_rust_compiler(repository, monkeypatch):
    real_run = subprocess.run
    real_which = verify_cache.shutil.which
    version = "rustc 1.96.0"

    def which(tool):
        return "/mock/rustc" if tool == "rustc" else real_which(tool)

    def run(command, **kwargs):
        if command == ["/mock/rustc", "--version"]:
            return subprocess.CompletedProcess(command, 0, stdout=version, stderr="")
        return real_run(command, **kwargs)

    monkeypatch.setattr(verify_cache.shutil, "which", which)
    monkeypatch.setattr(subprocess, "run", run)
    baseline = verify_cache.environment(repository)
    version = "rustc 1.100.1"
    assert verify_cache.environment(repository) != baseline


def test_environment_ignores_shell_bookkeeping_but_tracks_check_inputs(repository, monkeypatch):
    initial = verify_cache.environment(repository)
    volatile = ("_", "SHLVL", "PWD", "OLDPWD", "TERM", "COLORTERM", "COLUMNS", "LINES", "LS_COLORS")
    for key in volatile:
        monkeypatch.setenv(key, "new-shell-value")
    assert verify_cache.environment(repository) == initial
    for key in (
        "PYTEST_ADDOPTS",
        "A13N_TEST_MODE",
        "PYTHONPATH",
        "UV_NO_SYNC",
        "NODE_OPTIONS",
        "PATH",
        "VIRTUAL_ENV",
        "CUSTOM_TEST_INPUT",
    ):
        with monkeypatch.context() as patch:
            patch.setenv(key, "new-check-input")
            assert verify_cache.environment(repository) != initial

    tree = verify.snapshot()
    cache = verify_cache.Successes(repository, repository / "checks", tree)

    def signature(env):
        return cache.signature(["pytest"], repository, ("",), env)

    assert signature({"TERM": "xterm"}) == signature({"TERM": "plain"})
    assert signature({"PYTEST_ADDOPTS": "-x"}) != signature({"PYTEST_ADDOPTS": "-q"})
