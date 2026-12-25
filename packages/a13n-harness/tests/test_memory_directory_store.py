from __future__ import annotations

import asyncio
import errno
import os
import subprocess
import sys
from collections.abc import Awaitable
from pathlib import Path
from types import SimpleNamespace

import pytest
from a13n_harness.providers.memory import (
    Changes,
    DirectoryFileStore,
    FileEntry,
    FileFormat,
    FileStore,
    FullResync,
    MemoryStoreError,
    Origin,
    SearchableFileStore,
    directory,
)
from filelock import FileLock, Timeout

pytestmark = pytest.mark.anyio

ORIGIN = Origin(run_id="run-1", principal_id="user-1", tool_call_id="call-1")


async def _failure(call: Awaitable[object]) -> MemoryStoreError:
    with pytest.raises(MemoryStoreError) as caught:
        await call
    return caught.value


async def test_writes_are_compare_and_swap_on_content_versions(tmp_path: Path) -> None:
    store = DirectoryFileStore(tmp_path / "memory")
    assert isinstance(store, FileStore)
    assert not isinstance(store, SearchableFileStore)

    first = await store.write("notes/tea.md", "likes tea\n", expected=None, origin=ORIGIN)

    assert (tmp_path / "memory/notes/tea.md").read_text() == "likes tea\n"
    assert (await store.read("notes/tea.md")).version == first
    assert await store.list() == [FileEntry(path="notes/tea.md", version=first, size=10, description="likes tea")]
    assert await store.write("notes/tea-copy.md", "likes tea\n", expected=None, origin=ORIGIN) == first

    exists = await _failure(store.write("notes/tea.md", "other\n", expected=None, origin=ORIGIN))
    assert exists.code == "version_mismatch"
    assert exists.current is not None and exists.current.text == "likes tea\n"

    second = await store.write("notes/tea.md", "likes coffee\n", expected=first, origin=ORIGIN)
    assert second != first
    stale = await _failure(store.write("notes/tea.md", "late\n", expected=first, origin=ORIGIN))
    assert stale.code == "version_mismatch"
    assert stale.current is not None and stale.current.version == second
    assert (await store.read("notes/tea.md")).text == "likes coffee\n"


@pytest.mark.parametrize("windows_descriptor_inode", [False, True])
async def test_listing_reuses_unchanged_file_metadata_and_observes_replacement(
    tmp_path, monkeypatch, windows_descriptor_inode
):
    store = DirectoryFileStore(tmp_path)
    target = tmp_path / "memory.md"
    target.write_text("first\n")
    reads = 0
    open_regular = directory._open_regular

    def result(path):
        nonlocal reads
        if path == target:
            reads += 1
        return open_regular(path)

    monkeypatch.setattr(directory, "_open_regular", result)
    if windows_descriptor_inode:

        def fstat(fd):
            metadata = os.fstat(fd)
            return SimpleNamespace(
                st_mode=metadata.st_mode,
                st_size=metadata.st_size,
                st_mtime_ns=metadata.st_mtime_ns,
                st_ctime_ns=metadata.st_ctime_ns,
                st_ino=-1,
            )

        windows_os = SimpleNamespace(**(vars(os) | {"name": "nt", "fstat": fstat}))
        monkeypatch.setattr(directory, "os", windows_os)
    first = await store.list()
    assert await store.list() == first
    assert reads == 1
    replacement = tmp_path / "replacement.md"
    replacement.write_text("other\n")
    stamp = target.stat()
    os.utime(replacement, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
    replacement.replace(target)
    [changed] = await store.list()
    assert changed.version != first[0].version and changed.description == "other"
    assert reads == 2
    target.unlink()
    assert await store.list() == []


async def test_delete_checks_the_version_and_prunes_empty_directories(tmp_path: Path) -> None:
    store = DirectoryFileStore(tmp_path)
    version = await store.write("a/b/c.md", "x\n", expected=None, origin=ORIGIN)

    stale = await _failure(store.delete("a/b/c.md", expected="0" * 16, origin=ORIGIN))
    assert stale.code == "version_mismatch"
    assert stale.current is not None and stale.current.version == version

    await store.delete("a/b/c.md", expected=version, origin=ORIGIN)
    assert await store.list() == []
    assert not (tmp_path / "a").exists()

    missing = await _failure(store.delete("a/b/c.md", expected=version, origin=ORIGIN))
    assert missing.code == "version_mismatch"
    assert missing.current is None


async def test_move_is_one_rename_that_refuses_an_existing_destination(tmp_path: Path) -> None:
    store = DirectoryFileStore(tmp_path)
    version = await store.write("inbox/tea.md", "likes tea\n", expected=None, origin=ORIGIN)
    taken = await store.write("archive/tea.md", "old\n", expected=None, origin=ORIGIN)

    exists = await _failure(store.move("inbox/tea.md", "archive/tea.md", expected=version, origin=ORIGIN))
    assert exists.code == "already_exists"
    assert exists.current is not None and exists.current.version == taken

    stale = await _failure(store.move("inbox/tea.md", "tea.md", expected=taken, origin=ORIGIN))
    assert stale.code == "version_mismatch"

    assert await store.move("inbox/tea.md", "prefs/tea.md", expected=version, origin=ORIGIN) == version
    assert [entry.path for entry in await store.list()] == ["archive/tea.md", "prefs/tea.md"]
    assert not (tmp_path / "inbox").exists()


async def test_reads_do_not_initialize_bookkeeping_or_missing_roots(tmp_path: Path) -> None:
    missing_root = tmp_path / "missing-root"
    missing_store = DirectoryFileStore(missing_root)
    assert await missing_store.list() == []
    assert (await _failure(missing_store.read("absent.md"))).code == "not_found"
    assert not missing_root.exists()

    existing_root = tmp_path / "existing-root"
    existing_root.mkdir()
    (existing_root / "entry.md").write_bytes(b"entry\n")
    existing_store = DirectoryFileStore(existing_root)
    assert (await existing_store.read("entry.md")).text == "entry\n"
    assert [entry.path for entry in await existing_store.list()] == ["entry.md"]
    assert not (existing_root / ".a13n-memory").exists()


async def test_bookkeeping_and_unreadable_files_stay_out_of_the_listing(tmp_path: Path) -> None:
    store = DirectoryFileStore(tmp_path)
    await store.write("kept.md", "kept\n", expected=None, origin=ORIGIN)
    (tmp_path / "binary.bin").write_bytes(b"\xff\xfe")
    (tmp_path / "broken.md").write_text("---\ndescription: [unclosed\n---\n")

    assert (tmp_path / ".a13n-memory").is_dir()
    entries = {entry.path: entry for entry in await store.list()}
    assert set(entries) == {"broken.md", "kept.md"}
    assert entries["broken.md"].description is None

    with pytest.raises(MemoryStoreError) as caught:
        await store.write(".a13n-memory/lock", "x", expected=None, origin=ORIGIN)
    assert caught.value.code == "invalid_path"
    with pytest.raises(MemoryStoreError) as caught:
        await store.read("binary.bin")
    assert caught.value.code == "invalid_file"


async def test_files_with_crlf_line_endings_keep_their_frontmatter(tmp_path: Path) -> None:
    store = DirectoryFileStore(tmp_path)
    (tmp_path / "tea.md").write_bytes(b"---\r\ndescription: Tea preferences\r\n---\r\nlikes tea\r\n")
    (tmp_path / "broken.md").write_bytes(b"---\r\ndescription: [unclosed\r\n---\r\n")

    entries = {entry.path: entry for entry in await store.list()}
    assert entries["tea.md"].description == "Tea preferences"
    assert entries["broken.md"].description is None
    with pytest.raises(MemoryStoreError) as caught:
        await store.write("new.md", "---\r\ndescription: [unclosed\r\n---\r\n", expected=None, origin=ORIGIN)
    assert caught.value.code == "invalid_file"


async def test_linked_bookkeeping_never_opens_an_external_lock(tmp_path: Path, symlink) -> None:
    root, outside = tmp_path / "memory", tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (root / "entry.md").write_bytes(b"entry\n")
    symlink(root / ".a13n-memory", outside, target_is_directory=True)

    store = DirectoryFileStore(root)
    assert (await store.read("entry.md")).text == "entry\n"
    assert [entry.path for entry in await store.list()] == ["entry.md"]
    assert (await _failure(store.write("new.md", "new", expected=None, origin=ORIGIN))).code == "invalid_path"
    assert list(outside.iterdir()) == []


async def test_symbolic_links_are_never_followed(tmp_path: Path, symlink) -> None:
    root, outside = tmp_path / "memory", tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.md").write_text("secret\n")
    store = DirectoryFileStore(root)
    await store.write("kept.md", "kept\n", expected=None, origin=ORIGIN)
    symlink(root / "linked.md", outside / "secret.md")
    symlink(root / "linked", outside)

    assert [entry.path for entry in await store.list()] == ["kept.md"]
    for call in (
        store.read("linked.md"),
        store.read("linked/secret.md"),
        store.write("linked/new.md", "x\n", expected=None, origin=ORIGIN),
        store.move("kept.md", "linked/kept.md", expected=(await store.read("kept.md")).version, origin=ORIGIN),
    ):
        assert (await _failure(call)).code == "invalid_path"
    assert sorted(path.name for path in outside.iterdir()) == ["secret.md"]


async def test_writes_apply_the_file_format(tmp_path: Path) -> None:
    store = DirectoryFileStore(tmp_path, format=FileFormat(max_file_bytes=8))
    for path, text, code in [
        ("big.md", "123456789", "too_large"),
        ("bad.md", "---\nx", "invalid_file"),
        ("../escape.md", "x", "invalid_path"),
    ]:
        with pytest.raises(MemoryStoreError) as caught:
            await store.write(path, text, expected=None, origin=ORIGIN)
        assert caught.value.code == code
    assert await store.list() == []


async def test_a_file_and_a_directory_cannot_share_a_name(tmp_path: Path) -> None:
    store = DirectoryFileStore(tmp_path)
    await store.write("notes/tea.md", "x\n", expected=None, origin=ORIGIN)
    for path in ("notes", "notes/tea.md/deeper.md"):
        with pytest.raises(MemoryStoreError) as caught:
            await store.write(path, "y\n", expected=None, origin=ORIGIN)
        assert caught.value.code == "invalid_path"
    loose = await store.write("loose.md", "z\n", expected=None, origin=ORIGIN)
    assert (await _failure(store.move("loose.md", "notes", expected=loose, origin=ORIGIN))).code == "invalid_path"
    assert (await _failure(store.read("notes"))).code == "not_found"
    # No staged file is left behind; the lock file itself is removed on release on Windows.
    assert [file.name for file in (tmp_path / ".a13n-memory").iterdir() if file.name != "lock"] == []


async def test_the_cursor_is_a_listing_digest_and_any_change_resyncs(tmp_path: Path) -> None:
    store = DirectoryFileStore(tmp_path)
    first = await store.changes(None)
    assert isinstance(first, FullResync)
    assert await store.changes(first.cursor) == Changes(cursor=first.cursor, paths=())

    version = await store.write("a.md", "a\n", expected=None, origin=ORIGIN)
    written = await store.changes(first.cursor)
    assert isinstance(written, FullResync)
    assert written.cursor != first.cursor

    await store.write("a.md", "b\n", expected=version, origin=ORIGIN)
    edited = await store.changes(written.cursor)
    assert isinstance(edited, FullResync)
    assert edited.cursor not in {first.cursor, written.cursor}


@pytest.mark.skipif(sys.platform != "win32", reason="Windows readers can block file replacement and removal")
async def test_windows_read_and_list_hold_the_mutation_lock_while_reading_bytes(tmp_path: Path, monkeypatch) -> None:
    store = DirectoryFileStore(tmp_path)
    await store.write("entry.md", "entry\n", expected=None, origin=ORIGIN)
    target = tmp_path / "entry.md"
    contender = FileLock(tmp_path / ".a13n-memory" / "lock")
    open_regular = directory._open_regular
    reads = []

    def check_lock(path):
        if path == target:
            with pytest.raises(Timeout), contender.acquire(timeout=0):
                pass
            reads.append(path)
        return open_regular(path)

    monkeypatch.setattr(directory, "_open_regular", check_lock)
    assert (await store.read("entry.md")).text == "entry\n"
    assert [entry.path for entry in await store.list()] == ["entry.md"]
    assert reads == [target, target]


async def test_concurrent_tasks_linearize_their_compare_and_swap(tmp_path: Path) -> None:
    store = DirectoryFileStore(tmp_path)
    await store.write("log.md", "", expected=None, origin=ORIGIN)

    async def append(token: str) -> None:
        while True:
            current = await store.read("log.md")
            try:
                await store.write("log.md", current.text + f"{token}\n", expected=current.version, origin=ORIGIN)
                return
            except MemoryStoreError as error:
                assert error.code == "version_mismatch"

    await asyncio.gather(*(append(f"t{index}") for index in range(20)))
    assert sorted((await store.read("log.md")).text.split()) == sorted(f"t{index}" for index in range(20))


_INCREMENT = """
import asyncio, sys
from a13n_harness.providers.memory import DirectoryFileStore, MemoryStoreError, Origin

async def main(root, count):
    store = DirectoryFileStore(root)
    for _ in range(count):
        while True:
            current = await store.read("counter")
            try:
                await store.write("counter", str(int(current.text) + 1), expected=current.version, origin=Origin())
                break
            except MemoryStoreError as error:
                assert error.code == "version_mismatch"

asyncio.run(main(sys.argv[1], int(sys.argv[2])))
"""


async def test_concurrent_processes_linearize_their_compare_and_swap(tmp_path: Path) -> None:
    store = DirectoryFileStore(tmp_path)
    await store.write("counter", "0", expected=None, origin=ORIGIN)
    # Two writers of 40 increments collide about as often as four writers of 10, with half the interpreters.
    processes = [
        await asyncio.create_subprocess_exec(sys.executable, "-c", _INCREMENT, str(tmp_path), "40") for _ in range(2)
    ]
    assert [await process.wait() for process in processes] == [0, 0]
    assert (await store.read("counter")).text == "80"


async def test_purge_removes_every_file(tmp_path: Path) -> None:
    root = tmp_path / "memory"
    store = DirectoryFileStore(root)
    await store.write("a/b.md", "x\n", expected=None, origin=ORIGIN)
    await store.purge()
    # FileLock may remove its lock file when releasing it. Purge leaves bookkeeping untouched.
    assert {path.name for path in root.iterdir()} == {".a13n-memory"}
    assert await store.list() == []
    await store.purge()
    await store.write("new.md", "new\n", expected=None, origin=ORIGIN)
    assert [entry.path for entry in await store.list()] == ["new.md"]


async def test_dependency_conflicts_leave_directory_files_unchanged(tmp_path: Path) -> None:
    async def run_case(change: str) -> None:
        root = tmp_path / change
        store, other = DirectoryFileStore(root), DirectoryFileStore(root)
        source = await store.write("source.md", "v1", expected=None, origin=ORIGIN)
        target = await store.write("target.md", "target", expected=None, origin=ORIGIN)
        if change == "update":
            await other.write("source.md", "v2", expected=source, origin=ORIGIN)
        elif change == "delete":
            await other.delete("source.md", expected=source, origin=ORIGIN)
        else:
            await other.move("source.md", "renamed.md", expected=source, origin=ORIGIN)
        before = await store.list()
        dependencies = {"source.md": source}
        calls = {
            "create": lambda: store.write(
                "derived.md", "stale", expected=None, origin=ORIGIN, dependencies=dependencies
            ),
            "write": lambda: store.write(
                "target.md", "stale", expected=target, origin=ORIGIN, dependencies=dependencies
            ),
            "move": lambda: store.move(
                "target.md", "derived.md", expected=target, origin=ORIGIN, dependencies=dependencies
            ),
            "delete": lambda: store.delete("target.md", expected=target, origin=ORIGIN, dependencies=dependencies),
        }
        for operation, invoke in calls.items():
            assert (await _failure(invoke())).code == "read_conflict", (change, operation)
            assert await store.list() == before, (change, operation)

    for change in ("update", "delete", "move"):
        await run_case(change)

    unrelated_root = tmp_path / "unrelated"
    store = DirectoryFileStore(unrelated_root)
    source = await store.write("source.md", "source", expected=None, origin=ORIGIN)
    await store.write("unrelated.md", "other", expected=None, origin=ORIGIN)
    dependencies = {"source.md": source, "missing.md": None}
    await store.write("derived.md", "derived", expected=None, origin=ORIGIN, dependencies=dependencies)
    await store.write("missing.md", "created", expected=None, origin=ORIGIN)
    assert (
        await _failure(store.write("refused.md", "stale", expected=None, origin=ORIGIN, dependencies=dependencies))
    ).code == "read_conflict"


async def test_directory_dependency_checks_and_mutation_share_the_lock(tmp_path: Path) -> None:
    # Both operations derive a replacement from the same two-file snapshot.
    # Exactly one can commit, even though their destination paths differ.
    first, second = DirectoryFileStore(tmp_path), DirectoryFileStore(tmp_path)
    a = await first.write("a.md", "a", expected=None, origin=ORIGIN)
    b = await first.write("b.md", "b", expected=None, origin=ORIGIN)
    dependencies = {"a.md": a, "b.md": b}
    outcomes = await asyncio.gather(
        first.write("a.md", "from b", expected=a, origin=ORIGIN, dependencies=dependencies),
        second.write("b.md", "from a", expected=b, origin=ORIGIN, dependencies=dependencies),
        return_exceptions=True,
    )
    assert sum(isinstance(outcome, str) for outcome in outcomes) == 1
    errors = [outcome for outcome in outcomes if isinstance(outcome, MemoryStoreError)]
    assert len(errors) == 1 and errors[0].code == "read_conflict"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows NTFS junctions")
async def test_windows_junction_is_ignored_by_memory_listing_and_purge(tmp_path: Path) -> None:
    root, outside = tmp_path / "memory", tmp_path / "outside"
    outside.mkdir()
    payload = outside / "note.md"
    payload.write_bytes(b"preserved")
    store = DirectoryFileStore(root)
    await store.write("kept.md", "kept\n", expected=None, origin=ORIGIN)
    junction = root / "junction"
    subprocess.run(
        [os.environ.get("COMSPEC", "cmd.exe"), "/c", "mklink", "/J", str(junction), str(outside)], check=True
    )
    assert [entry.path for entry in await store.list()] == ["kept.md"]
    assert (await _failure(store.read("junction/note.md"))).code == "invalid_path"
    await store.purge()
    assert not junction.exists()
    assert payload.read_bytes() == b"preserved"


async def test_windows_memory_rejects_drive_device_and_stream_names(tmp_path, monkeypatch):
    from types import SimpleNamespace

    monkeypatch.setattr(directory, "os", SimpleNamespace(name="nt"))
    store = DirectoryFileStore(tmp_path)
    for path in ("C:/note.md", "normal/name:stream", "NUL.txt"):
        assert (await _failure(store.read(path))).code == "invalid_path"


async def test_listing_hashes_and_validates_full_legacy_file(tmp_path):
    path = tmp_path / "note.md"
    text = "a" * (directory._READ_CHUNK - 1) + "雪" + "tail"
    path.write_bytes(text.encode())
    former = await DirectoryFileStore(tmp_path).read("note.md")
    small = DirectoryFileStore(tmp_path, format=FileFormat(max_file_bytes=8))
    [entry] = await small.list()
    assert entry.version == former.version and entry.size == len(text.encode())
    assert await small.read("note.md") == former
    path.write_bytes(text.encode() + b"\xff")
    assert await small.list() == []


@pytest.mark.skipif(os.name != "posix", reason="POSIX filesystem entries")
async def test_nonregular_files_are_not_listed_or_read(tmp_path):
    store = DirectoryFileStore(tmp_path)
    os.mkfifo(tmp_path / "notify")
    assert await store.list() == []
    assert (await _failure(store.read("notify"))).code == "invalid_file"


@pytest.mark.skipif(os.name != "posix", reason="POSIX filesystem entries")
async def test_unencodable_names_are_not_listed(tmp_path):
    try:
        (tmp_path / os.fsdecode(b"memory-\xff")).write_text("invalid filename")
    except OSError as error:
        if error.errno != errno.EILSEQ:
            raise
        pytest.skip("The test filesystem requires valid UTF-8 filenames")
    assert await DirectoryFileStore(tmp_path).list() == []


@pytest.mark.parametrize("action", ["move", "delete"])
async def test_postcommit_prune_failure_does_not_hide_mutation(tmp_path, monkeypatch, action):
    store = DirectoryFileStore(tmp_path)
    version = await store.write("old/note", "text", expected=None, origin=ORIGIN)
    original = Path.rmdir

    def deny_old(path):
        if path == tmp_path / "old":
            raise PermissionError("cannot prune")
        return original(path)

    monkeypatch.setattr(Path, "rmdir", deny_old)
    if action == "move":
        assert await store.move("old/note", "new/note", expected=version, origin=ORIGIN) == version
        assert (await store.read("new/note")).text == "text"
    else:
        await store.delete("old/note", expected=version, origin=ORIGIN)
    assert not (tmp_path / "old/note").exists()
