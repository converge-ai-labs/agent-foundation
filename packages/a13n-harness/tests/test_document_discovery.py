"""Document discovery preserves file authority and removes redundant catalog reads."""

from dataclasses import replace
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from a13n_harness import AgentIdentityRef, AgentInstanceContext, DefinitionError
from a13n_harness.capabilities import FileSkillSource, SkillCatalogItem, SkillManager
from a13n_harness.environment import (
    EnvironmentAction,
    EnvironmentError,
    EnvironmentPermissionSet,
    FileDocumentFailure,
    FileDocumentRequest,
    FileDocumentText,
)
from a13n_harness.environment.advanced import create_environment_runtime
from a13n_harness.providers.environment.direct_local.files import LocalFileOperator

from .environment_helpers import DirectLocalFilePolicy
from .test_skills import _runtime_mount

pytestmark = pytest.mark.anyio


def _files(root, *, host_paths=False):
    return LocalFileOperator(
        root=root,
        policy=DirectLocalFilePolicy(
            max_value_bytes=2 * 1024 * 1024, filesystem_scope="host" if host_paths else "directory"
        ),
        execution_id="test",
        generation="1",
    )


def _skill(root: Path, directory: str, name: str) -> None:
    target = root / directory
    target.mkdir(parents=True, exist_ok=True)
    (target / "SKILL.md").write_text(f"---\nname: {name}\ndescription: A skill.\n---\n")


def _instance():
    return AgentInstanceContext(identity=AgentIdentityRef(issuer="test", subject="discovery"), agent_instance_id="scan")


async def test_discovery_collects_short_pages_before_deciding_entry_overflow(tmp_path, monkeypatch):
    for name in ("a", "b", "c"):
        _skill(tmp_path, name, name)
    files = _files(tmp_path)
    listing = files.list

    async def byte_capped(path, *, max_results, **kwargs):
        return await listing(path, max_results=min(1, max_results), **kwargs)

    monkeypatch.setattr(files, "list", byte_capped)
    request = FileDocumentRequest(root=tmp_path.as_posix(), basename="SKILL.md", max_entries=3)
    results = [item async for item in files.discover_documents(request)]
    assert [item.info.path for item in results] == [(tmp_path / name / "SKILL.md").as_posix() for name in "abc"]
    _skill(tmp_path, "d", "d")
    with pytest.raises(EnvironmentError) as failure:
        await anext(files.discover_documents(request))
    assert failure.value.details == {"reason": "entries_exceeded"}


@pytest.mark.parametrize("host_paths", [False, True])
async def test_local_discovery_observes_links_errors_and_bounds(tmp_path, symlink, host_paths):
    _skill(tmp_path, "skills", "root")
    _skill(tmp_path, "skills/z", "last")
    _skill(tmp_path, "skills/.hidden", "hidden")
    _skill(tmp_path, "skills/z/nested", "nested")
    (tmp_path / "skills/a").mkdir()
    symlink(tmp_path / "skills/a/SKILL.md", Path("../z/SKILL.md"))
    (tmp_path / "skills/b").mkdir()
    (tmp_path / "skills/b/SKILL.md").write_bytes(b"\xff")
    symlink(tmp_path / "skills/link", "z", target_is_directory=True)
    files = _files(tmp_path, host_paths=host_paths)
    outcomes = [
        item
        async for item in files.discover_documents(
            FileDocumentRequest(root=(tmp_path / "skills").as_posix(), basename="SKILL.md")
        )
    ]
    assert [item.path if isinstance(item, FileDocumentFailure) else item.info.path for item in outcomes] == [
        (tmp_path / "skills/SKILL.md").as_posix(),
        (tmp_path / "skills/a/SKILL.md").as_posix(),
        (tmp_path / "skills/b/SKILL.md").as_posix(),
        (tmp_path / "skills/z/SKILL.md").as_posix(),
    ]
    assert isinstance(outcomes[1], FileDocumentText)
    assert outcomes[1].info.kind == "file"
    assert outcomes[1].info.size == (tmp_path / "skills/z/SKILL.md").stat().st_size
    assert isinstance(outcomes[2], FileDocumentFailure)
    assert outcomes[2].phase == "read"
    assert outcomes[2].error.code == "environment_unsupported"
    iterator = files.discover_documents(
        FileDocumentRequest(root=(tmp_path / "skills").as_posix(), basename="SKILL.md", max_entries=2)
    )
    with pytest.raises(EnvironmentError) as failure:
        await anext(iterator)
    assert failure.value.details == {"reason": "entries_exceeded"}


@pytest.mark.parametrize("linked_parent", [False, True])
async def test_local_discovery_preserves_selected_root_through_directory_links(tmp_path, linked_parent, symlink):
    _skill(tmp_path, "actual/skills", "root")
    _skill(tmp_path, "actual/skills/a", "child")
    _skill(tmp_path, "actual/skills/.hidden", "hidden")
    _skill(tmp_path, "actual/skills/a/nested", "nested")
    symlink(tmp_path / "actual/skills/link", "a", target_is_directory=True)
    if linked_parent:
        symlink(tmp_path / "selected", "actual", target_is_directory=True)
        root = (tmp_path / "selected/skills").as_posix()
    else:
        symlink(tmp_path / "selected", Path("actual/skills"), target_is_directory=True)
        root = (tmp_path / "selected").as_posix()
    files = _files(tmp_path)
    documents = [item async for item in files.discover_documents(FileDocumentRequest(root=root, basename="SKILL.md"))]

    assert [item.info.path for item in documents] == [f"{root}/SKILL.md", f"{root}/a/SKILL.md"]
    assert [item.prefix.path for item in documents] == [f"{root}/SKILL.md", f"{root}/a/SKILL.md"]
    assert [item.info.kind for item in documents] == ["file", "file"]
    assert "name: child" in documents[1].prefix.text
    catalog = await SkillManager((FileSkillSource("selected", (root,)),)).scan(files=files)
    assert [(item.name, item.path) for item in catalog] == [("child", f"{root}/a"), ("root", root)]


async def test_local_discovery_rejects_selected_root_link_outside_file_authority(tmp_path, symlink):
    _skill(tmp_path, "outside/skills/a", "outside")
    confined = tmp_path / "confined"
    confined.mkdir()
    symlink(confined / "skills", tmp_path / "outside/skills", target_is_directory=True)
    files = _files(confined)

    with pytest.raises(EnvironmentError) as failure:
        await anext(
            files.discover_documents(FileDocumentRequest(root=(confined / "skills").as_posix(), basename="SKILL.md"))
        )
    assert failure.value.code == "environment_denied"


async def test_file_catalog_reuses_discovered_metadata_but_custom_sources_are_checked(tmp_path, monkeypatch):
    _skill(tmp_path, "skills/a", "one")
    files = _files(tmp_path)
    forbidden = AsyncMock(side_effect=AssertionError("unexpected per-document operation"))
    monkeypatch.setattr(files, "stat", forbidden)
    monkeypatch.setattr(files, "read_text", forbidden)
    assert [
        item.name
        for item in await SkillManager((FileSkillSource("files", ((tmp_path / "skills").as_posix(),)),)).scan(
            files=files
        )
    ] == ["one"]
    forbidden.assert_not_called()

    async def catalog(*, files):
        return (SkillCatalogItem(name="one", description="A skill.", path=(tmp_path / "skills/a").as_posix()),)

    source = SimpleNamespace(alias=None, source_id="custom", roots=((tmp_path / "skills").as_posix(),), catalog=catalog)
    check = AsyncMock(side_effect=EnvironmentError("gone", code="environment_not_found"))
    monkeypatch.setattr(files, "stat", check)
    with pytest.raises(DefinitionError) as failure:
        await SkillManager((source,)).scan(files=files)
    assert failure.value.code == "skill_path_unavailable"
    check.assert_awaited_once_with((tmp_path / "skills/a/SKILL.md").as_posix())


async def test_discovery_stays_on_selected_mount(tmp_path):
    parent, child = tmp_path / "parent", tmp_path / "child"
    _skill(parent, "skills", "root")
    _skill(parent, "skills/a", "local")
    _skill(child, "skills/a", "child")
    runtime = create_environment_runtime(
        mounts={"parent": _runtime_mount(parent), "child": _runtime_mount(child, environment_id="child")}
    )
    async with runtime.bind(thread_id="thread", run_id="run", instance=_instance(), host_refs={}) as environment:
        for alias, expected in (("parent", ["root", "local"]), ("child", ["child"])):
            async with environment.open_files(environment.select_files("skills", alias=alias)) as files:
                documents = [
                    item
                    async for item in files.discover_documents(FileDocumentRequest(root="skills", basename="SKILL.md"))
                ]
                assert [item.prefix.text.splitlines()[1] for item in documents] == [
                    f"name: {name}" for name in expected
                ]


@pytest.mark.parametrize(
    "missing", [EnvironmentAction.FILE_LIST, EnvironmentAction.FILE_STAT, EnvironmentAction.FILE_READ_TEXT]
)
async def test_discovery_requires_each_compound_permission_before_dispatch(tmp_path, monkeypatch, missing):
    _skill(tmp_path, "skills/a", "one")
    mount = replace(
        _runtime_mount(tmp_path),
        permission_ceiling=EnvironmentPermissionSet(operations=frozenset(EnvironmentAction) - {missing}),
    )
    runtime = create_environment_runtime(mounts={"local": mount}, default_mount="local")
    monkeypatch.setattr(LocalFileOperator, "discover_documents", lambda *args: pytest.fail("unauthorized native scan"))
    async with runtime.bind(thread_id="thread", run_id="run", instance=_instance(), host_refs={}) as environment:
        with pytest.raises(EnvironmentError) as failure:
            async with environment.open_files(environment.select_files("skills")) as files:
                await anext(files.discover_documents(FileDocumentRequest(root="skills", basename="SKILL.md")))
    assert failure.value.code == "environment_denied"


async def test_eip_catalog_uses_one_native_page_and_no_final_stat(monkeypatch):
    from a13n_envd_client.eip import v1 as eip

    from .providers_environment.test_eip_files import discovery_fragment, discovery_operator

    text = "---\nname: native\ndescription: One native page.\n---\n"
    item = discovery_fragment(text)
    files, client = discovery_operator(
        [eip.FileDiscoverDocumentsResult(documents=(item,), entries_exceeded=False, omitted_unrepresentable_entries=0)]
    )
    forbidden = AsyncMock(side_effect=AssertionError("unexpected extra file RPC"))
    for method in ("list", "stat", "read_text"):
        monkeypatch.setattr(files, method, forbidden)
    catalog = await SkillManager((FileSkillSource("native", ("/skills",)),)).scan(files=files)
    assert [item.name for item in catalog] == ["native"]
    assert client.client.file_discover_documents.await_count == 1
    forbidden.assert_not_called()


async def test_local_discovery_keeps_protected_file_read_guard(tmp_path, monkeypatch):
    from a13n_harness.providers.environment.direct_local import files as local_files

    _skill(tmp_path, "skills", "private")

    def deny(path):
        raise EnvironmentError("protected", code="environment_denied")

    monkeypatch.setattr(local_files, "check_local_file_read", deny)
    outcomes = [
        item
        async for item in _files(tmp_path).discover_documents(
            FileDocumentRequest(root=(tmp_path / "skills").as_posix(), basename="SKILL.md")
        )
    ]
    assert len(outcomes) == 1
    assert isinstance(outcomes[0], FileDocumentFailure)
    assert outcomes[0].error.code == "environment_denied"
