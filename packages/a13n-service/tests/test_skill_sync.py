"""Shared publication, mode selection and isolation on real local files."""

import asyncio
from types import SimpleNamespace

import pytest
from a13n_harness.environment.archives import FileArchive
from a13n_harness.providers.environment.direct_local.files import LocalFileOperator
from a13n_harness.providers.environment.direct_local.shared import _DirectLocalFilePolicy
from a13n_service.resources.agents.schemas import (
    AgentConfig,
    AgentOverride,
    IsolatedSkillSync,
    SharedSkillSync,
    apply_override,
    freeze_override,
)
from a13n_service.resources.skills.package import pack
from a13n_service.runs import skills
from a13n_service.runs.skill_cache import Cache
from pydantic import ValidationError

pytestmark = pytest.mark.anyio


@pytest.fixture
def sync_root(tmp_path):
    files = LocalFileOperator(
        root=tmp_path,
        policy=_DirectLocalFilePolicy(max_value_bytes=1024 * 1024),
        execution_id="test",
        generation="test",
    )
    try:
        yield files, tmp_path / "workspace" / ".agents" / "skills"
    finally:
        files.close()


def materializer(monkeypatch, version="new", *, overwrite=True, cleanup=False, empty=False):
    async def load(storage, objects, workspace, revisions):
        return [
            FileArchive(
                pack({"SKILL.md": revision.encode(), revision: b"content"}),
                (("SKILL.md", len(revision.encode())), (revision, 7)),
            )
            for revision in revisions
        ]

    async def prove():
        pass

    monkeypatch.setattr(skills, "load_packages", load)
    return skills._SkillPackages(
        () if empty else (skills.SkillPackage(version, version, "review", version),),
        SimpleNamespace(storage=None, objects=None),
        "workspace",
        prove,
        cache=Cache(),
        sync=SharedSkillSync(overwrite=overwrite, cleanup=cleanup),
    )


@pytest.mark.parametrize("overwrite", [False, True])
@pytest.mark.parametrize("cleanup", [False, True])
async def test_sync_policy_matrix(sync_root, monkeypatch, overwrite, cleanup):
    files, root = sync_root
    (root / "review").mkdir(parents=True)
    (root / "review" / "SKILL.md").write_text("old")
    (root / "review" / "obsolete").write_text("old")
    (root / "manual").mkdir()
    (root / "manual" / "SKILL.md").write_text("manual")
    (root / ".hidden").write_text("manual")
    cache = root.parent / "skill-cache" / "digest" / "review"
    cache.mkdir(parents=True)
    (cache / "SKILL.md").write_text("isolated")
    source = materializer(monkeypatch, overwrite=overwrite, cleanup=cleanup)
    await source.materialize(files=files)
    assert (root / "review" / "SKILL.md").read_text() == ("new" if overwrite else "old")
    assert (root / "review" / "obsolete").exists() is (not overwrite)
    assert (root / "manual").exists() is (not cleanup)
    assert (root / ".hidden").exists() is (not cleanup)
    assert (cache / "SKILL.md").read_text() == "isolated"
    assert not list(root.parent.glob(".skill-stage-*"))
    assert not source.cache.uses
    assert (await source.catalog(files=files))[0].path == "/workspace/.agents/skills/review"


async def test_default_republishes_and_last_run_wins(sync_root, monkeypatch):
    files, root = sync_root
    await materializer(monkeypatch, "first").materialize(files=files)
    await materializer(monkeypatch, "second").materialize(files=files)
    assert {item.name for item in (root / "review").iterdir()} == {"SKILL.md", "second"}
    assert (root / "review" / "SKILL.md").read_text() == "second"


async def test_empty_selection_can_cleanup(sync_root, monkeypatch):
    files, root = sync_root
    root.mkdir(parents=True)
    (root / "unselected").write_text("old")
    await materializer(monkeypatch, empty=True, cleanup=True).materialize(files=files)
    assert list(root.iterdir()) == []


@pytest.mark.parametrize("overwrite", [False, True])
async def test_concurrent_publication_preserves_complete_winner(sync_root, monkeypatch, overwrite):
    files, root = sync_root
    first = materializer(monkeypatch, "first", overwrite=overwrite)
    second = materializer(monkeypatch, "second")
    move = files.move
    ready, release = asyncio.Event(), asyncio.Event()

    async def delayed(source, destination, *, replace=False):
        if destination.endswith("/skills/review") and await files.read_bytes(source + "/SKILL.md") == b"first":
            ready.set()
            await release.wait()
        return await move(source, destination, replace=replace)

    monkeypatch.setattr(files, "move", delayed)
    task = asyncio.create_task(first.materialize(files=files))
    await asyncio.wait_for(ready.wait(), 5)
    await second.materialize(files=files)
    release.set()
    await task
    winner = "first" if overwrite else "second"
    assert (root / "review" / "SKILL.md").read_text() == winner
    assert {item.name for item in (root / "review").iterdir()} == {"SKILL.md", winner}
    assert not list(root.parent.glob(".skill-stage-*"))


@pytest.mark.parametrize("overwrite", [False, True])
async def test_cancelled_publication_keeps_outstanding_candidate(sync_root, monkeypatch, overwrite):
    files, root = sync_root
    if overwrite:
        await materializer(monkeypatch, "old").materialize(files=files)
    source = materializer(monkeypatch, overwrite=overwrite)
    move = files.move
    ready, release = asyncio.Event(), asyncio.Event()
    outstanding = []

    async def delayed(candidate, destination, *, replace=False):
        async def publish():
            ready.set()
            await release.wait()
            return await move(candidate, destination, replace=replace)

        operation = asyncio.create_task(publish())
        outstanding.append(operation)
        return await asyncio.shield(operation)

    monkeypatch.setattr(files, "move", delayed)
    task = asyncio.create_task(source.materialize(files=files))
    await asyncio.wait_for(ready.wait(), 5)
    task.cancel()
    with pytest.raises(asyncio.CancelledError):
        await task
    assert len(list(root.parent.glob(".skill-stage-*"))) == 1
    release.set()
    await asyncio.gather(*outstanding)
    assert (root / "review" / "SKILL.md").read_text() == "new"


def test_modes_defaults_and_whole_block_override():
    config = AgentConfig(model="test")
    assert config.skill_sync == SharedSkillSync(overwrite=True, cleanup=False)
    isolated = apply_override(config, AgentOverride(skill_sync=IsolatedSkillSync(cache_count=7)))
    assert isolated.skill_sync == IsolatedSkillSync(cache_count=7)
    assert apply_override(isolated, AgentOverride()).skill_sync == isolated.skill_sync
    assert apply_override(isolated, AgentOverride(skill_sync=None)).skill_sync == isolated.skill_sync
    shared = apply_override(isolated, AgentOverride(skill_sync=SharedSkillSync(overwrite=False)))
    assert shared.skill_sync == SharedSkillSync(overwrite=False, cleanup=False)
    override = AgentOverride(skill_sync=IsolatedSkillSync(cache_count=7))
    frozen = freeze_override(override, isolated)
    assert frozen.skill_sync == isolated.skill_sync
    assert AgentConfig.model_validate(isolated.model_dump()).skill_sync == isolated.skill_sync


@pytest.mark.parametrize(
    "value",
    [
        {"mode": "shared", "cache_count": 1},
        {"mode": "isolated", "cleanup": True},
        {"mode": "isolated", "overwrite": False},
        {"mode": "isolated", "cache_count": -1},
        {"mode": "unknown"},
    ],
)
def test_mode_specific_fields_are_rejected(value):
    with pytest.raises(ValidationError):
        AgentConfig.model_validate({"model": "test", "skill_sync": value})


async def test_cleanup_requires_primary_even_without_selected_skills():
    from a13n_service.infra.errors import ServiceError

    with pytest.raises(ServiceError):
        await skills.resolve_skills(
            None, SimpleNamespace(environment_mounts=[]), (), sync=SharedSkillSync(cleanup=True)
        )


@pytest.mark.parametrize("failure", ["stage", "environment_unsupported", "environment_conflict"])
async def test_failed_overwrite_preserves_old_directory(sync_root, monkeypatch, failure):
    from a13n_harness.environment.models import EnvironmentError
    from a13n_service.infra.errors import ServiceError

    files, root = sync_root
    await materializer(monkeypatch, "old").materialize(files=files)
    source = materializer(monkeypatch)

    async def fail(*args, **kwargs):
        raise EnvironmentError("Publication failed", code="environment_unsupported" if failure == "stage" else failure)

    if failure == "stage":
        monkeypatch.setattr(files, "write_archive", fail)
    else:
        monkeypatch.setattr(files, "move", fail)
    with pytest.raises(ServiceError):
        await source.materialize(files=files)
    assert (root / "review" / "SKILL.md").read_text() == "old"
    assert {item.name for item in (root / "review").iterdir()} == {"SKILL.md", "old"}
    # Only an unconfirmed move keeps its stage; it must never race the provider's rename.
    stages = [item for item in root.parent.iterdir() if item.name.startswith(".skill-stage-")]
    assert len(stages) == (failure == "environment_unsupported")


async def test_overwrite_keeps_old_directory_until_publication(sync_root, monkeypatch):
    files, root = sync_root
    await materializer(monkeypatch, "old").materialize(files=files)
    source = materializer(monkeypatch)
    move = files.move
    ready, release = asyncio.Event(), asyncio.Event()

    async def delayed(candidate, destination, *, replace=False):
        assert replace is True
        assert (root / "review" / "SKILL.md").read_text() == "old"
        assert await files.read_bytes(candidate + "/SKILL.md") == b"new"
        ready.set()
        await release.wait()
        return await move(candidate, destination, replace=replace)

    monkeypatch.setattr(files, "move", delayed)
    task = asyncio.create_task(source.materialize(files=files))
    await asyncio.wait_for(ready.wait(), 5)
    assert (root / "review" / "SKILL.md").read_text() == "old"
    release.set()
    await task
    assert (root / "review" / "SKILL.md").read_text() == "new"


@pytest.mark.parametrize("sync", [SharedSkillSync(), IsolatedSkillSync()])
async def test_cold_skills_load_and_stage_bounded_archive_batches(sync_root, monkeypatch, sync):
    files, root = sync_root
    source = materializer(monkeypatch)
    source.sync = sync
    source.skills = tuple(skills.SkillPackage(name, name, name, name) for name in ("one", "two", "three"))
    monkeypatch.setattr(skills, "_ARCHIVE_BATCH", 2)
    load, write = skills.load_packages, files.write_archive
    loaded, staged = [], []

    async def track_load(storage, objects, workspace, revisions):
        assert len(staged) == sum(map(len, loaded))
        if isinstance(sync, SharedSkillSync):
            assert not list(root.iterdir())
        loaded.append(revisions)
        return await load(storage, objects, workspace, revisions)

    async def track_write(path, archive):
        await write(path, archive)
        staged.append(path)

    monkeypatch.setattr(skills, "load_packages", track_load)
    monkeypatch.setattr(files, "write_archive", track_write)
    await source.materialize(files=files)
    assert loaded == [["one", "two"], ["three"]]
    assert len(staged) == len(source.skills)
    await source.cache.release(files)


async def test_failed_preparation_leaves_no_shared_candidates(sync_root, monkeypatch):
    from a13n_harness.environment.models import EnvironmentError
    from a13n_service.infra.errors import ServiceError

    files, root = sync_root
    source = materializer(monkeypatch)
    source.skills = tuple(skills.SkillPackage(name, name, name, name) for name in ("one", "two", "three"))
    write = files.write_archive

    async def fail_one(path, archive):
        await write(path, archive)
        if path.endswith("/two"):
            raise EnvironmentError("Disconnected", code="environment_unavailable")

    monkeypatch.setattr(files, "write_archive", fail_one)
    with pytest.raises(ServiceError):
        await source.materialize(files=files)
    assert [item.name for item in root.parent.iterdir()] == ["skills"]
    assert not list(root.iterdir())


@pytest.mark.parametrize("sync", [SharedSkillSync(overwrite=False), IsolatedSkillSync()])
def test_only_content_addressed_manifest_publishes_a_document_digest(sync) -> None:
    async def prove():
        pass

    [manifest] = skills._SkillPackages(
        (skills.SkillPackage("revision", "digest", "review", "description"),),
        SimpleNamespace(storage=None, objects=None),
        "workspace",
        prove,
        cache=Cache(),
        sync=sync,
    ).manifests()
    if isinstance(sync, IsolatedSkillSync):
        assert manifest.document_digest == "digest" and "/skill-cache/digest/" in manifest.path
    else:
        assert manifest.document_digest is None and manifest.path.endswith("/skills/review")


async def test_shared_prebaked_skills_batch_directory_checks_without_loading_archives(sync_root, monkeypatch):
    from a13n_harness.environment.files import FileStatOperation
    from a13n_service.runs.skill_cache import FILE_BATCH

    files, root = sync_root
    packages = tuple(skills.SkillPackage(f"source-{i}", f"{i:064x}", f"skill-{i}", "example") for i in range(1001))
    for skill in packages:
        (root / skill.name).mkdir(parents=True)
    batches = []
    batch = files.batch

    async def track(operations):
        assert all(isinstance(op, FileStatOperation) and op.missing_ok for op in operations)
        batches.append(len(operations))
        return await batch(operations)

    async def unexpected(*args, **kwargs):
        pytest.fail("Pre-baked skill directories require no lease proof or archive download")

    monkeypatch.setattr(files, "batch", track)
    monkeypatch.setattr(skills, "load_packages", unexpected)
    source = skills._SkillPackages(
        packages,
        SimpleNamespace(storage=None, objects=None),
        "workspace",
        unexpected,
        cache=Cache(),
        sync=SharedSkillSync(overwrite=False),
    )
    await source.materialize(files=files)
    remainder = len(packages) % FILE_BATCH
    assert sum(batches) == len(packages)
    assert batches == [FILE_BATCH] * (len(packages) // FILE_BATCH) + ([remainder] if remainder else [])


@pytest.mark.parametrize("count", [0, 128])
async def test_isolated_cache_budget_preserves_large_current_selection(sync_root, monkeypatch, count):
    files, root = sync_root
    packages = tuple(skills.SkillPackage(f"source-{i}", f"{i:064x}", f"skill-{i}", "example") for i in range(130))
    disk_cache = root.parent / "skill-cache"
    for skill in packages:
        (disk_cache / skill.digest / skill.name).mkdir(parents=True)
    trims = []
    cache = Cache()
    trim = cache.trim

    async def track(files, *, capacity):
        trims.append(capacity)
        return await trim(files, capacity=capacity)

    async def unexpected(*args, **kwargs):
        pytest.fail("Warm isolated packages require no archive downloads")

    monkeypatch.setattr(cache, "trim", track)
    monkeypatch.setattr(skills, "load_packages", unexpected)
    source = skills._SkillPackages(
        packages,
        SimpleNamespace(storage=None, objects=None),
        "workspace",
        unexpected,
        cache=cache,
        sync=IsolatedSkillSync(cache_count=count),
    )
    for _ in range(2):
        await source.materialize(files=files)
        await cache.release(files)
    assert trims == ([len(packages)] * 2 if count else [])
    assert all((disk_cache / skill.digest / skill.name).is_dir() for skill in packages)
