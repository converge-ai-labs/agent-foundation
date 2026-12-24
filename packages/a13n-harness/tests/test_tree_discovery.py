"""Metadata tree budgets, breadth-first order, and routed path accounting."""

from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from a13n_harness.capabilities.context import WorkspaceOutlineConfiguration, _scan_workspace_outline
from a13n_harness.environment import EnvironmentError, FileTreeRequest
from a13n_harness.environment.advanced import create_environment_runtime
from a13n_harness.environment.trees import encoded_path_prefix_bytes, list_tree, tree_entry_bytes
from a13n_harness.providers.environment.eip.files import EIPFileOperator

from .test_document_discovery import _files, _instance
from .test_skills import _runtime_mount

pytestmark = pytest.mark.anyio


def seed(root, symlink):
    for directory in ("a", "z", ".hidden"):
        (root / directory).mkdir()
        (root / directory / "child").write_text("never read")
    (root / "a.txt").write_text("never read")
    symlink(root / "link", "a", target_is_directory=True)


async def test_local_tree_bfs_depth_hidden_and_metadata_only(tmp_path, monkeypatch, symlink):
    seed(tmp_path, symlink)
    files = _files(tmp_path)
    monkeypatch.setattr(files, "read_text", AsyncMock(side_effect=AssertionError("content read")))
    result = await files.list_tree(FileTreeRequest(root=tmp_path.as_posix()))
    assert [entry.path for entry in result.entries] == [
        (tmp_path / part).as_posix() for part in ("a", "a.txt", "link", "z", "a/child", "z/child")
    ]
    assert not result.truncated and result.directory_calls == 3
    shallow = await files.list_tree(FileTreeRequest(root=tmp_path.as_posix(), max_depth=1, include_hidden=True))
    assert shallow.truncated and shallow.directory_calls == 1
    assert shallow.entries[0].path == (tmp_path / ".hidden").as_posix()


@pytest.mark.parametrize("budget", ["bytes", "entries", "calls"])
async def test_tree_stops_before_another_directory_call(tmp_path, monkeypatch, budget, symlink):
    seed(tmp_path, symlink)
    files = _files(tmp_path)
    original = files.list
    calls = []

    async def observed(path, **kwargs):
        calls.append(path)
        return await original(path, **kwargs)

    monkeypatch.setattr(files, "list", observed)
    options = (
        {"max_bytes": 1}
        if budget == "bytes"
        else {"max_entries": 1}
        if budget == "entries"
        else {"max_directory_calls": 1}
    )
    result = await files.list_tree(FileTreeRequest(root=tmp_path.as_posix(), **options))
    assert result.truncated and result.directory_calls == 1
    assert calls == [tmp_path.as_posix()]
    assert len(result.entries) == (0 if budget == "bytes" else 1 if budget == "entries" else 4)


async def test_tree_continuation_finishes_parent_before_children(tmp_path, monkeypatch, symlink):
    seed(tmp_path, symlink)
    files = _files(tmp_path)
    original = files.list

    async def small_page(path, **kwargs):
        return await original(path, **{**kwargs, "max_results": 1})

    monkeypatch.setattr(files, "list", small_page)
    result = await files.list_tree(FileTreeRequest(root=tmp_path.as_posix()))
    assert [entry.path for entry in result.entries] == [
        (tmp_path / part).as_posix() for part in ("a", "a.txt", "link", "z", "a/child", "z/child")
    ]
    assert result.directory_calls == 6 and not result.truncated


async def test_scoped_tree_accounts_escaped_logical_prefix_before_descent(tmp_path, symlink):
    directory = tmp_path / "long-中-root"
    directory.mkdir()
    seed(directory, symlink)
    logical = directory.as_posix()
    runtime = create_environment_runtime(mounts={"root": _runtime_mount(tmp_path)})
    async with runtime.bind(thread_id="thread", run_id="run", instance=_instance(), host_refs={}) as env:
        async with env.open_files(env.select_files(".", alias="root")) as files:
            request = FileTreeRequest(root=logical, max_directory_calls=1)
            initial = await files.list_tree(request)
            cost = tree_entry_bytes(initial.entries[0], logical, encoded_path_prefix_bytes(logical))
            exact = await files.list_tree(request.model_copy(update={"max_bytes": cost}))
            short = await files.list_tree(request.model_copy(update={"max_bytes": cost - 1}))
            assert exact.entries == initial.entries[:1] and exact.truncated
            assert short.entries == () and short.truncated
            content = await _scan_workspace_outline(
                files, WorkspaceOutlineConfiguration(root=logical, max_bytes=1024), "root"
            )
            assert len(content.encode()) <= 1024 and "long-中" in content


# The canonical path alone exceeds the byte budget; the host path need not be unusually long.
@pytest.mark.parametrize("name", ["long-" + "x" * 88, "t"], ids=["over-budget", "within-budget"])
async def test_scoped_tree_accounts_canonical_selected_link_root(tmp_path, name, symlink):
    from a13n_harness._json import dump_json_bytes
    from a13n_harness.environment.trees import tree_entry_value

    target = tmp_path / name
    target.mkdir()
    for index in range(10):
        (target / f"file-{index}").touch()
    link = "selected-link"
    symlink(tmp_path / link, target, target_is_directory=True)
    runtime = create_environment_runtime(mounts={"root": _runtime_mount(tmp_path)})
    async with runtime.bind(thread_id="thread", run_id="run", instance=_instance(), host_refs={}) as env:
        async with env.open_files(env.select_files(".", alias="root")) as files:
            root = (tmp_path / link).as_posix()
            result = await files.list_tree(FileTreeRequest(root=root, max_bytes=100))
            assert result.truncated
            assert sum(len(dump_json_bytes(tree_entry_value(entry))) + 1 for entry in result.entries) <= 100
            content = await _scan_workspace_outline(
                files, WorkspaceOutlineConfiguration(root=root, max_bytes=1024), "root"
            )
            assert len(content.encode()) <= 1024
            assert (target / "file-0").as_posix() in content


async def test_unadvertised_tree_uses_explicit_compatibility_but_native_failure_does_not(
    tmp_path, monkeypatch, symlink
):
    seed(tmp_path, symlink)
    local = _files(tmp_path)
    session = SimpleNamespace(
        descriptor=SimpleNamespace(working_directory="/", path_style="posix", available_methods=())
    )
    files = EIPFileOperator(session=session, environment_id="test", execution_id="test", generation="1")
    monkeypatch.setattr(files, "list", local.list)
    assert await files.list_tree(FileTreeRequest(root=tmp_path.as_posix())) == await list_tree(
        local, FileTreeRequest(root=tmp_path.as_posix())
    )
    session.descriptor.available_methods = ("file.tree",)
    session.max_response_bytes = 1024 * 1024
    session.client = SimpleNamespace(
        file_tree=AsyncMock(side_effect=EnvironmentError("failed", code="environment_provider_failure"))
    )
    monkeypatch.setattr(files, "list", AsyncMock(side_effect=AssertionError("fallback after failure")))
    with pytest.raises(EnvironmentError, match="failed"):
        await files.list_tree(FileTreeRequest(root=tmp_path.as_posix()))


async def test_tree_stays_on_selected_alias(tmp_path):
    parent, child = tmp_path / "parent", tmp_path / "child"
    for root in (parent, child):
        (root / "a").mkdir(parents=True)
        (root / "a" / root.name).touch()
    runtime = create_environment_runtime(
        mounts={"parent": _runtime_mount(parent), "child": _runtime_mount(child, environment_id="child")}
    )
    async with runtime.bind(thread_id="thread", run_id="run", instance=_instance(), host_refs={}) as env:
        for root in (parent, child):
            async with env.open_files(env.select_files(".", alias=root.name)) as files:
                result = await files.list_tree(FileTreeRequest(root="."))
            assert [entry.path for entry in result.entries] == [
                (root / "a").as_posix(),
                (root / "a" / root.name).as_posix(),
            ]
