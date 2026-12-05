from __future__ import annotations

import shutil
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from typing import Any

import pytest

sys.path.insert(0, str(Path(__file__).parents[1]))

import envd_release_metadata as metadata


def git(directory: Path, *arguments: str) -> str:
    return subprocess.run(["git", *arguments], cwd=directory, check=True, capture_output=True, text=True).stdout.strip()


@pytest.fixture(scope="module")
def _bare_remote_template(tmp_path_factory: pytest.TempPathFactory) -> Path:
    root = tmp_path_factory.mktemp("envd-metadata-templates")
    repository = root / "empty.git"
    git(root, "init", "--bare", str(repository))
    return repository


@pytest.fixture(scope="module")
def _published_remote_template(tmp_path_factory: pytest.TempPathFactory, _bare_remote_template: Path) -> Path:
    root = tmp_path_factory.mktemp("envd-metadata-published")
    repository = root / "published.git"
    shutil.copytree(_bare_remote_template, repository)
    message = "chore(releases): advance a13n-envd stable to 1.2.3"
    body = "1.2.3\n"
    stream = (
        f"commit refs/heads/{metadata.BRANCH}\n"
        "committer Test <test@example.com> 1700000000 +0000\n"
        f"data {len(message.encode())}\n{message}\n"
        f"M 100644 inline {metadata.POINTER.as_posix()}\n"
        f"data {len(body.encode())}\n{body}\n"
    )
    subprocess.run(["git", "fast-import", "--quiet"], cwd=repository, input=stream, text=True, check=True)
    return repository


@pytest.fixture
def published_remote(tmp_path: Path, _published_remote_template: Path) -> Path:
    repository = tmp_path / "remote.git"
    shutil.copytree(_published_remote_template, repository)
    return repository


def stable(remote: Path) -> str:
    return git(remote, "show", f"refs/heads/{metadata.BRANCH}:{metadata.POINTER.as_posix()}")


def _commit_on_bare(remote: Path, file_path: str, content: str, message: str) -> None:
    parent = git(remote, "rev-parse", f"refs/heads/{metadata.BRANCH}")
    encoded_msg = message.encode("utf-8")
    encoded_body = content.encode("utf-8")
    stream = (
        f"commit refs/heads/{metadata.BRANCH}\n"
        f"committer Test <test@example.com> 1700000000 +0000\n"
        f"data {len(encoded_msg)}\n{message}\n"
        f"from {parent}\n"
        f"M 100644 inline {file_path}\n"
        f"data {len(encoded_body)}\n{content}\n"
    )
    subprocess.run(["git", "fast-import", "--quiet"], cwd=remote, input=stream, text=True, check=True)


def _run_remote_scenario(
    name: str,
    params: dict[str, Any],
    base: Path,
    empty_template: Path,
    published_template: Path,
) -> Any:
    if name == "test_first_publication_creates_only_the_pointer_with_no_source_history":
        remote = base / "remote.git"
        shutil.copytree(empty_template, remote)
        changed = metadata.publish(str(remote), "1.2.3")
        return changed, remote

    if name == "test_same_older_and_rc_retries_leave_the_pointer_and_commit_unchanged":
        remote = base / "remote.git"
        shutil.copytree(published_template, remote)
        before = git(remote, "rev-parse", metadata.BRANCH)
        changed = metadata.publish(str(remote), params["version"])
        return before, changed, remote

    if name == "test_advancement_compares_versions_numerically_and_preserves_other_metadata":
        remote = base / "remote.git"
        shutil.copytree(empty_template, remote)
        metadata.publish(str(remote), "1.9.9")
        _commit_on_bare(remote, "other-component.txt", "untouched\n", "Add another channel")
        previous = git(remote, "rev-parse", metadata.BRANCH)
        changed = metadata.publish(str(remote), "1.10.0")
        return previous, changed, remote

    if name == "test_invalid_existing_pointer_is_not_overwritten":
        remote = base / "remote.git"
        shutil.copytree(published_template, remote)
        _commit_on_bare(remote, metadata.POINTER.as_posix(), params["content"], "Corrupt pointer")
        before = git(remote, "rev-parse", metadata.BRANCH)
        exc: Exception | None = None
        try:
            metadata.publish(str(remote), "1.2.4")
        except Exception as err:
            exc = err
        return before, exc, remote

    if name == "test_remote_lookup_failure_does_not_initialize_metadata":
        exc = None
        try:
            metadata.publish(str(base / "does-not-exist.git"), "1.2.3")
        except Exception as err:
            exc = err
        return exc

    raise AssertionError(f"Unknown scenario: {name}")


_PARALLEL_TESTS = {
    "test_first_publication_creates_only_the_pointer_with_no_source_history",
    "test_same_older_and_rc_retries_leave_the_pointer_and_commit_unchanged",
    "test_advancement_compares_versions_numerically_and_preserves_other_metadata",
    "test_invalid_existing_pointer_is_not_overwritten",
    "test_remote_lookup_failure_does_not_initialize_metadata",
}


@pytest.fixture(scope="module")
def _remote_scenarios(
    request: pytest.FixtureRequest,
    tmp_path_factory: pytest.TempPathFactory,
    _bare_remote_template: Path,
    _published_remote_template: Path,
) -> dict[str, Any]:
    module_path = Path(__file__).resolve()
    root = tmp_path_factory.mktemp("envd-metadata-runs")
    tasks = []
    for index, item in enumerate(request.session.items):
        if Path(item.path).resolve() != module_path or item.originalname not in _PARALLEL_TESTS:
            continue
        callspec = getattr(item, "callspec", None)
        params = dict(callspec.params) if callspec is not None else {}
        base = root / f"case-{index}"
        base.mkdir()
        tasks.append(
            (
                item.nodeid,
                lambda n=item.originalname, p=params, b=base: _run_remote_scenario(
                    n, p, b, _bare_remote_template, _published_remote_template
                ),
            )
        )
    if not tasks:
        return {}
    with ThreadPoolExecutor(max_workers=len(tasks)) as pool:
        futures = {nodeid: pool.submit(fn) for nodeid, fn in tasks}
        return {nodeid: future.result() for nodeid, future in futures.items()}


def test_first_publication_creates_only_the_pointer_with_no_source_history(
    request: pytest.FixtureRequest, _remote_scenarios: dict[str, Any]
) -> None:
    changed, remote = _remote_scenarios[request.node.nodeid]
    assert changed
    assert stable(remote) == "1.2.3"
    assert git(remote, "ls-tree", "-r", "--name-only", metadata.BRANCH) == "a13n-envd/stable.txt"
    assert git(remote, "rev-list", "--count", metadata.BRANCH) == "1"
    assert git(remote, "show", "--format=%P", "--no-patch", metadata.BRANCH) == ""
    assert git(remote, "show", "--format=%s", "--no-patch", metadata.BRANCH) == (
        "chore(releases): advance a13n-envd stable to 1.2.3"
    )


@pytest.mark.parametrize("version", ["1.2.3", "1.2.2", "0.99.99", "2.0.0-rc.1"])
def test_same_older_and_rc_retries_leave_the_pointer_and_commit_unchanged(
    request: pytest.FixtureRequest, _remote_scenarios: dict[str, Any], version: str
) -> None:
    before, changed, remote = _remote_scenarios[request.node.nodeid]
    assert not changed
    assert git(remote, "rev-parse", metadata.BRANCH) == before
    assert stable(remote) == "1.2.3"


def test_rc_does_not_initialize_or_access_a_remote(tmp_path: Path) -> None:
    assert not metadata.publish(str(tmp_path / "does-not-exist.git"), "1.2.3-rc.1")


def test_advancement_compares_versions_numerically_and_preserves_other_metadata(
    request: pytest.FixtureRequest, _remote_scenarios: dict[str, Any]
) -> None:
    previous, changed, remote = _remote_scenarios[request.node.nodeid]
    assert changed
    assert stable(remote) == "1.10.0"
    assert git(remote, "rev-parse", f"{metadata.BRANCH}^") == previous
    assert git(remote, "show", f"{metadata.BRANCH}:other-component.txt") == "untouched"


@pytest.mark.parametrize("version", ["latest", "01.2.3", "1.2.3rc1", "1.2.3\nevil"])
def test_invalid_versions_fail_before_accessing_the_remote(tmp_path: Path, version: str) -> None:
    with pytest.raises(ValueError, match="Release version"):
        metadata.publish(str(tmp_path / "does-not-exist.git"), version)


@pytest.mark.parametrize("content", ["not a version\n", "1.2.3-rc.1\n", ""])
def test_invalid_existing_pointer_is_not_overwritten(
    request: pytest.FixtureRequest, _remote_scenarios: dict[str, Any], content: str
) -> None:
    before, exc, remote = _remote_scenarios[request.node.nodeid]
    assert isinstance(exc, ValueError)
    assert git(remote, "rev-parse", metadata.BRANCH) == before


def test_remote_lookup_failure_does_not_initialize_metadata(
    request: pytest.FixtureRequest, _remote_scenarios: dict[str, Any]
) -> None:
    exc = _remote_scenarios[request.node.nodeid]
    assert isinstance(exc, subprocess.CalledProcessError)


def test_concurrent_advance_rejects_the_push_without_overwriting_the_remote(
    published_remote: Path, monkeypatch
) -> None:
    original = metadata.git
    raced = False

    def concurrent_git(directory, *arguments, **kwargs):
        nonlocal raced
        if arguments[0] == "push" and not raced:
            raced = True
            metadata.publish(str(published_remote), "1.2.5")
        return original(directory, *arguments, **kwargs)

    monkeypatch.setattr(metadata, "git", concurrent_git)
    with pytest.raises(subprocess.CalledProcessError):
        metadata.publish(str(published_remote), "1.2.4")
    assert stable(published_remote) == "1.2.5"
    assert not metadata.publish(str(published_remote), "1.2.4")
