"""Run staged writes through GuestFiles and the shipped helper in real POSIX processes."""

import asyncio
import os
import stat
import sys
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from zipfile import ZipFile, ZipInfo

import pytest
from a13n_harness.environment.archives import FileArchive
from a13n_harness.environment.files import (
    FileMkdirOperation,
    FileRemoveOperation,
    FileStatOperation,
    FileWriteTextOperation,
)
from a13n_harness.environment.models import EnvironmentError
from a13n_harness.providers.environment._guest_files import GuestFiles
from a13n_harness.providers.environment.native.commands import NativeCommands
from a13n_harness.providers.environment.native.configuration import CommandConfiguration
from a13n_harness.toolsets.files import FileToolset

from ._guest_worker import run_guest_helper

pytestmark = [
    pytest.mark.anyio,
    pytest.mark.skipif(sys.platform == "win32", reason="Guest filesystem helpers execute on POSIX sandboxes"),
]


@pytest.fixture
def guest_files(tmp_path, request):
    # Keep cold CLI coverage for a real staged write; warm forks cover the filesystem variants.
    cold = request.node.originalname == "test_guest_replacement_drops_special_permission_bits"

    async def execute(argv, timeout):
        return await run_guest_helper(argv, timeout, umask=0o027, cold=cold)

    class LocalTransfer:
        async def read_stream(self, path):
            with Path(path).open("rb") as source:
                while chunk := source.read(65536):
                    yield chunk

        async def write_stream(self, path, source, *, mode):
            with Path(path).open("r+b") as destination:
                destination.truncate(0)
                while chunk := source.read(65536):
                    destination.write(chunk)

    configuration = CommandConfiguration(root=str(tmp_path), python=sys.executable)
    return GuestFiles(
        NativeCommands(execute, configuration, "generation-fixture", "mount-fixture", transfer=LocalTransfer())
    )


async def test_guest_model_edit_does_not_require_a_range_larger_than_the_file_limit(tmp_path, guest_files):
    path = tmp_path / "target"
    path.write_bytes(b"a")
    ctx: Any = SimpleNamespace(deps=SimpleNamespace(), capabilities={})
    result = await FileToolset(guest_files).edit(ctx, path.as_posix(), "a", "b")
    assert result["ok"] and path.read_bytes() == b"b"


async def test_guest_upsert_cannot_replace_fifo(tmp_path, guest_files):
    path = tmp_path / "pipe"
    os.mkfifo(path)
    with pytest.raises(EnvironmentError) as error:
        await guest_files.write_text(path.as_posix(), "new", mode="upsert")
    assert error.value.code == "environment_request_invalid"
    assert path.is_fifo() and not list(tmp_path.glob(".a13n-write-*"))


async def test_guest_same_path_move_requires_a_source(tmp_path, guest_files):
    missing = (tmp_path / "missing").as_posix()
    with pytest.raises(EnvironmentError) as error:
        await guest_files.move(missing, missing)
    assert error.value.code == "environment_not_found"


async def test_guest_publication_preserves_existing_file_permissions(tmp_path, guest_files):
    target = tmp_path / "target"
    for operation, original_mode in (("replace", 0o755), ("upsert", 0o600), ("append", 0o640), ("patch", 0o755)):
        target.write_text("old\n")
        target.chmod(original_mode)
        if operation == "patch":
            await guest_files.patch_text((tmp_path / "target").as_posix(), "@@ -1 +1 @@\n-old\n+new\n")
        else:
            await guest_files.write_text((tmp_path / "target").as_posix(), "new\n", mode=operation)
        assert target.read_text() == ("old\nnew\n" if operation == "append" else "new\n")
        assert stat.S_IMODE(target.stat().st_mode) == original_mode
        assert not list(tmp_path.glob(".a13n-write-*"))


async def test_guest_new_file_permissions_retain_guest_umask(tmp_path, guest_files):
    for mode in ("create", "upsert", "append"):
        name = f"new-{mode}"
        await guest_files.write_text((tmp_path / name).as_posix(), "new\n", mode=mode)
        target = tmp_path / name
        assert target.read_text() == "new\n"
        assert stat.S_IMODE(target.stat().st_mode) == 0o640
        assert not list(tmp_path.glob(".a13n-write-*"))


async def test_guest_replacement_preserves_symlink_and_target_permissions(tmp_path, guest_files, symlink):
    target = tmp_path / "target"
    target.write_text("old\n")
    target.chmod(0o755)
    link = tmp_path / "link"
    symlink(link, target.name)
    await guest_files.write_text((tmp_path / "link").as_posix(), "new\n", mode="replace")
    assert link.is_symlink()
    assert target.read_text() == "new\n"
    assert stat.S_IMODE(target.stat().st_mode) == 0o755


async def test_guest_replacement_drops_special_permission_bits(tmp_path, guest_files):
    target = tmp_path / "target"
    target.write_text("old\n")
    target.chmod(0o6755)
    await guest_files.write_text((tmp_path / "target").as_posix(), "new\n", mode="replace")
    assert target.read_text() == "new\n"
    assert stat.S_IMODE(target.stat().st_mode) == 0o755


async def test_guest_replace_missing_file_does_not_publish_and_cleans_stage(tmp_path, guest_files):
    with pytest.raises(EnvironmentError) as caught:
        await guest_files.write_text((tmp_path / "missing").as_posix(), "new\n", mode="replace")
    assert caught.value.code == "environment_not_found"
    assert not list(tmp_path.iterdir())


async def test_guest_replaces_complete_nonempty_directory(tmp_path, guest_files):
    for name in ("source", "destination"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "SKILL.md").write_text(name)
    (tmp_path / "destination" / "obsolete").write_text("old")
    await guest_files.move((tmp_path / "source").as_posix(), (tmp_path / "destination").as_posix(), replace=True)
    assert (tmp_path / "destination" / "SKILL.md").read_text() == "source"
    assert not (tmp_path / "destination" / "obsolete").exists()
    assert not (tmp_path / "source").exists()


async def test_guest_directory_no_replace_preserves_winner(tmp_path, guest_files):
    for name in ("source", "destination"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "SKILL.md").write_text(name)
    with pytest.raises(EnvironmentError) as error:
        await guest_files.move((tmp_path / "source").as_posix(), (tmp_path / "destination").as_posix())
    assert error.value.code == "environment_conflict"
    assert (tmp_path / "destination" / "SKILL.md").read_text() == "destination"


def archive(files, *, root=""):
    buffer = BytesIO()
    with ZipFile(buffer, "w") as package:
        for name, content in files.items():
            package.writestr(root + name, content)
        package.writestr("__MACOSX/ignored", b"ignored")
    return FileArchive(buffer.getvalue(), tuple((name, len(data)) for name, data in files.items()), root)


async def test_guest_archive_uploads_once_and_extracts_only_manifest(tmp_path, guest_files, monkeypatch):
    content = {"SKILL.md": b"skill", "references/nested/binary": b"\x00\xff" * 500, "empty": b""}
    calls, uploads = [], []
    command, upload = guest_files.commands.files, guest_files.commands.write_stream

    async def record(action, arguments, **kwargs):
        calls.append(action)
        return await command(action, arguments, **kwargs)

    async def transfer(path, source):
        uploads.append(path)
        await upload(path, source)

    monkeypatch.setattr(guest_files.commands, "files", record)
    monkeypatch.setattr(guest_files.commands, "write_stream", transfer)
    result = await guest_files.write_archive(
        (tmp_path / "staging/skill").as_posix(), archive(content, root="uploaded/")
    )
    assert result.path == (tmp_path / "staging/skill").as_posix()
    assert calls == ["stage", "archive"]
    assert len(uploads) == 1
    assert {
        str(p.relative_to(tmp_path / "staging/skill")): p.read_bytes()
        for p in (tmp_path / "staging/skill").rglob("*")
        if p.is_file()
    } == content
    assert not list(tmp_path.rglob(".a13n-archive-*"))
    assert stat.S_IMODE((tmp_path / "staging/skill/SKILL.md").stat().st_mode) == 0o640


async def test_guest_archive_never_overwrites_existing_destination(tmp_path, guest_files, symlink):
    target = tmp_path / "target"
    target.mkdir()
    (target / "keep").write_bytes(b"keep")
    (tmp_path / "existing-dir").mkdir()
    (tmp_path / "existing-file").write_bytes(b"keep")
    symlink(tmp_path / "existing-link", target, target_is_directory=True)
    for name in ("existing-dir", "existing-file", "existing-link"):
        with pytest.raises(EnvironmentError) as error:
            await guest_files.write_archive((tmp_path / name).as_posix(), archive({"SKILL.md": b"new"}))
        assert error.value.code == "environment_conflict"
    assert (target / "keep").read_bytes() == b"keep"
    assert not (target / "SKILL.md").exists()
    assert not list(tmp_path.glob(".a13n-archive-*"))


async def test_guest_rejects_invalid_archive_before_creating_destination(tmp_path, guest_files):
    base = archive({"SKILL.md": b"ok"})
    symlink_buf = BytesIO()
    with ZipFile(symlink_buf, "w") as package:
        member = ZipInfo("SKILL.md")
        member.external_attr = (stat.S_IFLNK | 0o777) << 16
        package.writestr(member, b"ok")
    for value in (
        FileArchive(b"invalid ZIP", base.entries),
        FileArchive(base.content, (("missing", 2),)),
        FileArchive(base.content, (("SKILL.md", 1),)),
        FileArchive(base.content, (("SKILL.md", 2), ("skill.md", 2))),
        FileArchive(symlink_buf.getvalue(), base.entries),
    ):
        with pytest.raises(EnvironmentError) as error:
            await guest_files.write_archive((tmp_path / "candidate").as_posix(), value)
        assert error.value.code == "environment_request_invalid"
        assert not (tmp_path / "candidate").exists()
        assert not list(tmp_path.glob(".a13n-archive-*"))


async def test_guest_detects_corrupt_upload_and_retry_succeeds(tmp_path, guest_files, monkeypatch):
    upload = guest_files.commands.write_stream

    async def corrupt(path, source):
        await upload(path, BytesIO(b"corrupt transfer"))

    monkeypatch.setattr(guest_files.commands, "write_stream", corrupt)
    with pytest.raises(EnvironmentError) as error:
        await guest_files.write_archive((tmp_path / "candidate").as_posix(), archive({"SKILL.md": b"ok"}))
    assert error.value.code == "environment_request_invalid"
    assert not (tmp_path / "candidate").exists()
    monkeypatch.setattr(guest_files.commands, "write_stream", upload)
    await guest_files.write_archive((tmp_path / "candidate").as_posix(), archive({"SKILL.md": b"ok"}))
    assert (tmp_path / "candidate/SKILL.md").read_bytes() == b"ok"


def test_archive_manifest_rejects_unsafe_paths():
    for path in ("../escape", "/absolute", "a/../escape", "a\\escape", "C:/escape", "a//b"):
        with pytest.raises(ValueError):
            FileArchive(b"", ((path, 0),))


async def test_guest_archive_enforces_transfer_and_member_limits_before_dispatch(tmp_path, guest_files):
    guest_files.commands.configuration = guest_files.commands.configuration.model_copy(update={"max_file_bytes": 128})
    for value in (FileArchive(b"x" * 129, ()), FileArchive(b"x", (("large", 129),))):
        with pytest.raises(EnvironmentError) as error:
            await guest_files.write_archive((tmp_path / "candidate").as_posix(), value)
        assert error.value.code == "environment_too_large"
    assert not list(tmp_path.iterdir())


async def test_guest_batch_runs_ordered_operations_with_one_command(tmp_path, guest_files, monkeypatch):
    calls = []
    original = guest_files.commands.files

    async def record(action, arguments, **kwargs):
        calls.append(action)
        return await original(action, arguments, **kwargs)

    monkeypatch.setattr(guest_files.commands, "files", record)
    results = await guest_files.batch(
        [
            FileMkdirOperation(path=(tmp_path / "cache").as_posix()),
            FileWriteTextOperation(path=(tmp_path / "cache/pin").as_posix(), text="first", mode="create"),
            FileWriteTextOperation(path=(tmp_path / "cache/pin").as_posix(), text="first second", mode="upsert"),
            FileStatOperation(path=(tmp_path / "cache/pin").as_posix()),
            FileStatOperation(path=(tmp_path / "cache/absent").as_posix(), missing_ok=True),
            FileRemoveOperation(path=(tmp_path / "cache/absent").as_posix(), missing_ok=True),
        ]
    )
    assert calls == ["batch"]
    assert results[1].bytes_written == 5
    assert results[2].bytes_written == 12
    assert results[3].size == 12
    assert results[4:] == (None, None)
    assert (tmp_path / "cache/pin").read_text() == "first second"
    assert stat.S_IMODE((tmp_path / "cache/pin").stat().st_mode) == 0o640


async def test_guest_batch_stops_on_failure_without_replaying_prefix(tmp_path, guest_files):
    with pytest.raises(EnvironmentError) as error:
        await guest_files.batch(
            [
                FileWriteTextOperation(path=(tmp_path / "pin").as_posix(), text="once", mode="create"),
                FileWriteTextOperation(path=(tmp_path / "pin").as_posix(), text="conflict", mode="create"),
                FileWriteTextOperation(path=(tmp_path / "later").as_posix(), text="never", mode="create"),
            ]
        )
    assert error.value.code == "environment_conflict"
    assert (tmp_path / "pin").read_text() == "once"
    assert not (tmp_path / "later").exists()
    assert not list(tmp_path.glob(".a13n-write-*"))


async def test_guest_batch_rejects_oversize_and_nul_text(tmp_path, guest_files, monkeypatch):
    with pytest.raises(EnvironmentError) as nul_error:
        await guest_files.batch(
            [FileWriteTextOperation(path=(tmp_path / "target").as_posix(), text="new\x00", mode="create")]
        )
    assert nul_error.value.code == "environment_unsupported"
    assert not list(tmp_path.iterdir())

    async def forbidden(*args, **kwargs):
        raise AssertionError("Oversized batch must not dispatch")

    monkeypatch.setattr(guest_files.commands, "files", forbidden)
    with pytest.raises(EnvironmentError) as size_error:
        await guest_files.batch(
            [FileWriteTextOperation(path=(tmp_path / "large").as_posix(), text="x" * 65536, mode="create")]
        )
    assert size_error.value.code == "environment_too_large"


async def test_guest_binary_publication_verifies_size_and_checksum_before_replace(tmp_path, guest_files, monkeypatch):
    target = tmp_path / "target"
    target.write_bytes(b"winner")
    upload = guest_files.commands.write_stream
    for payload in (b"new", b"broken"):

        async def damaged(path, source, *, body=payload):
            await upload(path, BytesIO(body))

        monkeypatch.setattr(guest_files.commands, "write_stream", damaged)
        with pytest.raises(EnvironmentError) as caught:
            await guest_files.write_text((tmp_path / "target").as_posix(), "change", mode="replace")
        assert caught.value.code == "environment_request_invalid"
        assert target.read_bytes() == b"winner"
        assert not list(tmp_path.glob(".a13n-*"))


@pytest.mark.parametrize("failure", ["cancel", "transport"])
async def test_guest_archive_failed_upload_cleans_candidate(tmp_path, guest_files, monkeypatch, failure):
    async def fail(path, source):
        assert Path(path).exists()
        if failure == "cancel":
            raise asyncio.CancelledError()
        raise EnvironmentError("Uncertain transfer", code="environment_unknown_outcome")

    monkeypatch.setattr(guest_files.commands, "write_stream", fail)
    with pytest.raises(asyncio.CancelledError if failure == "cancel" else EnvironmentError):
        await guest_files.write_archive((tmp_path / "candidate").as_posix(), archive({"SKILL.md": b"ok"}))
    assert not list(tmp_path.glob(".a13n-*"))
    assert not (tmp_path / "candidate").exists()


async def test_guest_append_does_not_publish_after_existing_prefix_read_fails(tmp_path, guest_files, monkeypatch):
    target = tmp_path / "target"
    target.write_bytes(b"old-prefix-and-suffix")
    failure = EnvironmentError("Existing file disappeared during read", code="environment_not_found")

    async def interrupted(path, **kwargs):
        yield b"old-prefix"
        raise failure

    async def source():
        yield b"new"

    monkeypatch.setattr(guest_files, "read_bytes_stream", interrupted)
    with pytest.raises(EnvironmentError) as caught:
        await guest_files.write_bytes_stream((tmp_path / "target").as_posix(), source(), mode="append")
    assert caught.value is failure
    assert target.read_bytes() == b"old-prefix-and-suffix"
    assert not list(tmp_path.glob(".a13n-*"))
