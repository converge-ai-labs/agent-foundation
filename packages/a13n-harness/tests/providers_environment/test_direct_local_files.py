"""Bounded text pages are successful observations, not oversized requests."""

import asyncio
import errno
import os
import stat
import subprocess
import sys
from io import BytesIO
from pathlib import Path
from types import SimpleNamespace
from zipfile import ZipFile

import pytest
from a13n_harness.environment.archives import FileArchive
from a13n_harness.environment.files import FileDocumentRequest, FileDocumentText, FileQueryRequest
from a13n_harness.environment.models import EnvironmentError
from a13n_harness.providers.environment.direct_local import files as local_files
from a13n_harness.providers.environment.direct_local.configuration import (
    DirectLocalEnvironmentConfiguration,
    DirectLocalRootConfiguration,
)
from a13n_harness.providers.environment.direct_local.files import LocalFileOperator, _load_git_ignore
from a13n_harness.providers.environment.direct_local.shared import _DirectLocalFilePolicy

pytestmark = pytest.mark.anyio


def _files(root: Path, budget: int = 1024) -> LocalFileOperator:
    return LocalFileOperator(
        root=root,
        policy=_DirectLocalFilePolicy(max_value_bytes=budget),
        execution_id="workspace",
        generation="test",
    )


@pytest.mark.parametrize("different_descriptor_ctime", [False, True])
async def test_document_discovery_matches_stat_revision(tmp_path, monkeypatch, different_descriptor_ctime):
    path = tmp_path / "SKILL.md"
    path.write_bytes(b"---\nname: example\n---\n")
    files = _files(tmp_path)
    if different_descriptor_ctime:
        fstat = os.fstat
        with path.open("rb") as file:
            expected = fstat(file.fileno())

        def descriptor_stat(fd):
            info = fstat(fd)
            if (info.st_dev, info.st_ino) != (expected.st_dev, expected.st_ino):
                return info
            return SimpleNamespace(
                st_mode=info.st_mode,
                st_dev=info.st_dev,
                st_ino=info.st_ino,
                st_size=info.st_size,
                st_mtime_ns=info.st_mtime_ns,
                st_ctime_ns=path.lstat().st_ctime_ns - 1,
            )

        # Exercise differing descriptor and path timestamps on all platforms.
        monkeypatch.setattr(local_files.os, "fstat", descriptor_stat)

    request = FileDocumentRequest(root=tmp_path.as_posix(), basename=path.name)
    (document,) = [result async for result in files.discover_documents(request)]
    assert isinstance(document, FileDocumentText)
    assert document.info.revision is not None
    assert document.info.revision == (await files.stat(path.as_posix())).revision


async def test_gitignore_skips_links_and_oversized_content(tmp_path, symlink):
    rules = tmp_path / "rules"
    rules.write_bytes(b"*.tmp\n")
    path = tmp_path / ".gitignore"
    symlink(path, rules)
    assert _load_git_ignore(path) is None
    rules.write_bytes(b"*.tmp\n" + b"#" * (1024 * 1024))
    assert _load_git_ignore(rules) is None


@pytest.mark.parametrize(
    "patch",
    [
        "@@ -1 +2 @@\n-old\n+new\n",
        "@@ -1,2 +1 @@\n-old\n+new\n",
        "@@ -1 +1,2 @@\n-old\n+new\n",
        "@@ -1 +1 @@\n-old\n+new\n\\ No newline at end of file\n",
        "@@ -1 +1 @@\n-old\n\\ No newline at end of file\n+new\n",
        "@@ -1 +1 @@\n\\ No newline at end of file\n-old\n+new\n",
        "@@ -2,0 +3 @@\n+\n\\ No newline at end of file\n",
    ],
)
async def test_invalid_patch_does_not_publish(tmp_path, patch):
    target = tmp_path / "file"
    target.write_bytes(b"old\ntail\n")
    with pytest.raises(EnvironmentError) as error:
        await _files(tmp_path).patch_text(target.as_posix(), patch)
    assert error.value.code == "environment_request_invalid"
    assert target.read_bytes() == b"old\ntail\n"


async def test_patch_empty_ranges_and_no_newline_preserve_bare_cr(tmp_path):
    target = tmp_path / "file"
    target.write_bytes(b"old\nkeep\nlast\r")
    result = await _files(tmp_path).patch_text(
        target.as_posix(),
        "@@ -1 +0,0 @@\n-old\n"
        "@@ -2,0 +2 @@\n+inserted\n"
        "@@ -3 +3 @@\n-last\r\n\\ No newline at end of file\n+end\r\n\\ No newline at end of file\n",
    )
    assert result.hunks_applied == 3
    assert target.read_bytes() == b"keep\ninserted\nend\r"


@pytest.mark.parametrize("budget", [3, 4])
async def test_archive_bounds_declared_and_actual_member_size_before_publication(tmp_path, budget):
    data = BytesIO()
    with ZipFile(data, "w") as archive:
        archive.writestr("item", b"abc")
    # CRC and compressed length are correct, but the manifest and central directory overstate the size.
    payload = bytearray(data.getvalue())
    size = payload.index(b"PK\x01\x02") + 24
    payload[size : size + 4] = (4).to_bytes(4, "little")
    candidate = tmp_path / "candidate"
    with pytest.raises(EnvironmentError) as error:
        await _files(tmp_path, budget).write_archive(candidate.as_posix(), FileArchive(bytes(payload), (("item", 4),)))
    assert error.value.code == ("environment_too_large" if budget == 3 else "environment_request_invalid")
    assert not (candidate / "item").exists()


@pytest.mark.parametrize("invalid_line", ["!", "trailing\\"])
async def test_invalid_gitignore_warning_is_bounded_and_preserves_valid_rules(tmp_path, caplog, invalid_line):
    path = tmp_path / ".gitignore"
    path.write_text("*.tmp\n" + (invalid_line + "\n") * 25 + "!keep.tmp\n")
    spec = _load_git_ignore(path)
    assert spec is not None
    assert spec.match_file("skip.tmp")
    assert not spec.match_file("keep.tmp")
    assert len(caplog.records) == 1
    warning = caplog.records[0]
    assert warning.levelname == "WARNING"
    assert warning.message == "gitignore_invalid_pattern"
    assert warning.path == str(path)
    assert warning.invalid_count == 25
    assert warning.lines == list(range(2, 12))
    assert "remaining rules" in warning.action
    assert warning.exc_info is None


async def test_gitignore_with_only_invalid_rules_has_an_empty_matcher(tmp_path, caplog):
    path = tmp_path / ".gitignore"
    path.write_text("!\ntrailing\\\n")
    spec = _load_git_ignore(path)
    assert spec is not None
    assert not spec.match_file("visible.txt")
    assert len(caplog.records) == 1
    assert caplog.records[0].invalid_count == 2


async def test_gitignore_does_not_swallow_unexpected_parser_errors(tmp_path, monkeypatch):
    path = tmp_path / ".gitignore"
    path.write_text("*.tmp\n")

    def broken_parser(line):
        raise RuntimeError("unexpected parser failure")

    monkeypatch.setattr(local_files, "GitIgnoreSpecPattern", broken_parser)
    with pytest.raises(RuntimeError, match="unexpected parser failure"):
        _load_git_ignore(path)


async def test_copy_closes_source_on_write_failure(tmp_path, monkeypatch):
    files = _files(tmp_path)
    source = tmp_path / "source"
    source.write_bytes(b"payload")
    reader = source.open("rb")
    monkeypatch.setattr(local_files, "_open_read_stream", lambda path: reader)

    async def fail_write(path, stream, *, mode):
        assert await anext(stream) == b"payload"
        raise OSError(errno.ENOSPC, "destination full")

    monkeypatch.setattr(files, "write_bytes_stream", fail_write)
    try:
        with pytest.raises(OSError, match="destination full"):
            await files.copy(source.as_posix(), (tmp_path / "destination").as_posix())
        assert reader.closed
    finally:
        reader.close()
        files.close()


@pytest.mark.parametrize("exists", [False, True])
@pytest.mark.parametrize("replace", [False, True])
async def test_copy_replacement_permission_does_not_require_existing_destination(tmp_path, exists, replace):
    payload = b"complete replacement"
    (tmp_path / "source").write_bytes(payload)
    if exists:
        (tmp_path / "destination").write_bytes(b"original")
    files = _files(tmp_path)
    try:
        if exists and not replace:
            with pytest.raises(EnvironmentError) as error:
                await files.copy(
                    (tmp_path / "source").as_posix(), (tmp_path / "destination").as_posix(), replace=replace
                )
            assert error.value.code == "environment_conflict"
            assert (tmp_path / "destination").read_bytes() == b"original"
        else:
            result = await files.copy(
                (tmp_path / "source").as_posix(), (tmp_path / "destination").as_posix(), replace=replace
            )
            assert result.bytes_copied == len(payload)
            assert (tmp_path / "destination").read_bytes() == payload
        assert (tmp_path / "source").read_bytes() == payload
        assert sorted(path.name for path in tmp_path.iterdir()) == ["destination", "source"]
    finally:
        files.close()


async def test_small_file_accepts_large_requested_page(tmp_path: Path) -> None:
    (tmp_path / "SKILL.md").write_bytes(b"# Skill\nRead the guide.\n")
    result = await _files(tmp_path, 64).read_text(
        (tmp_path / "SKILL.md").as_posix(), line_limit=1000, max_line_length=20_000
    )
    assert result.text == "# Skill\nRead the guide.\n"
    assert result.lines_read == 2
    assert result.has_more is False
    assert result.truncated_lines == ()


@pytest.mark.parametrize("destination_kind", ["empty-directory", "nonempty-directory", "file"])
async def test_replacement_move_preserves_incompatible_entries(tmp_path: Path, destination_kind: str) -> None:
    source, destination = tmp_path / "source", tmp_path / "destination"
    if destination_kind == "file":
        source.mkdir()
        (source / "source-child").write_bytes(b"source")
        destination.write_bytes(b"destination")
    else:
        source.write_bytes(b"source")
        destination.mkdir()
        if destination_kind == "nonempty-directory":
            (destination / "destination-child").write_bytes(b"destination")
    before = {
        str(path.relative_to(tmp_path)): path.read_bytes() if path.is_file() else None for path in tmp_path.rglob("*")
    }
    with pytest.raises(EnvironmentError) as error:
        await _files(tmp_path).move(
            (tmp_path / "source").as_posix(), (tmp_path / "destination").as_posix(), replace=True
        )
    assert error.value.code == "environment_request_invalid"
    assert {
        str(path.relative_to(tmp_path)): path.read_bytes() if path.is_file() else None for path in tmp_path.rglob("*")
    } == before


async def test_replacement_move_publishes_complete_file_without_backup(tmp_path: Path) -> None:
    (tmp_path / "source").write_bytes(b"new")
    (tmp_path / "destination").write_bytes(b"old")
    await _files(tmp_path).move((tmp_path / "source").as_posix(), (tmp_path / "destination").as_posix(), replace=True)
    assert list(tmp_path.iterdir()) == [tmp_path / "destination"]
    assert (tmp_path / "destination").read_bytes() == b"new"


async def test_remove_missing_file_reports_absence(tmp_path: Path) -> None:
    with pytest.raises(EnvironmentError) as error:
        await _files(tmp_path).remove((tmp_path / "missing").as_posix())
    assert error.value.code == "environment_not_found"
    assert not list(tmp_path.iterdir())


async def test_ensuring_existing_root_allows_child_writes_without_mutating_root(tmp_path: Path) -> None:
    files = _files(tmp_path, 64)
    root_identity = tmp_path.stat().st_ino
    await files.mkdir(tmp_path.as_posix(), parents=True, exist_ok=True)
    await files.write_text((tmp_path / "download.txt").as_posix(), "downloaded", mode="create")
    assert (tmp_path / "download.txt").read_bytes() == b"downloaded"
    assert tmp_path.stat().st_ino == root_identity
    with pytest.raises(EnvironmentError, match="root cannot be mutated"):
        await files.mkdir(tmp_path.as_posix(), exist_ok=False)
    (tmp_path / "download.txt").unlink()
    tmp_path.rmdir()
    with pytest.raises(EnvironmentError):
        await files.mkdir(tmp_path.as_posix(), parents=True, exist_ok=True)
    assert not tmp_path.exists()


@pytest.mark.parametrize("line", ["abcd\n", "中文\r\n", "𐐀𐐁\n"])
@pytest.mark.parametrize("caller_budget", [False, True])
async def test_byte_budget_pages_complete_lines_without_skipping(
    tmp_path: Path, line: str, caller_budget: bool
) -> None:
    content = line * 7 + "tail"
    (tmp_path / "text").write_bytes(content.encode())
    budget = len(line.encode()) * 2
    files = _files(tmp_path, 1024 if caller_budget else budget)
    options = {"max_bytes": budget} if caller_budget else {}
    offset = 0
    pages = []
    while True:
        page = await files.read_text(
            (tmp_path / "text").as_posix(), line_offset=offset, line_limit=1000, max_line_length=20_000, **options
        )
        assert page.lines_read > 0
        assert len(page.text.encode()) <= budget
        assert not page.truncated_lines
        pages.append(page.text)
        offset += page.lines_read
        if not page.has_more:
            break
    assert "".join(pages) == content
    assert offset == 8
    end = await files.read_text((tmp_path / "text").as_posix(), line_offset=offset)
    assert (end.text, end.lines_read, end.has_more) == ("", 0, False)


@pytest.mark.parametrize("terminator", ["", "\n"])
@pytest.mark.parametrize("caller_budget", [False, True])
async def test_single_line_byte_clipping_is_utf8_safe_and_explicit(
    tmp_path: Path, terminator: str, caller_budget: bool
) -> None:
    (tmp_path / "text").write_bytes(("中文𐐀" * 10 + terminator).encode())
    page = await _files(tmp_path, 1024 if caller_budget else 8).read_text(
        (tmp_path / "text").as_posix(), line_limit=1000, max_line_length=20_000, max_bytes=8 if caller_budget else None
    )
    assert page.text == "中文" + terminator
    assert page.lines_read == 1
    assert page.has_more is False
    assert page.truncated_lines == (1,)
    assert len(page.text.encode()) <= 8


async def test_clipped_line_preserves_source_number_and_later_lines(tmp_path: Path) -> None:
    (tmp_path / "text").write_bytes(b"skip\n" + b"x" * 100 + b"\nnext\n")
    files = _files(tmp_path, 8)
    page = await files.read_text((tmp_path / "text").as_posix(), line_offset=1, line_limit=1000, max_line_length=20_000)
    assert (page.text, page.lines_read, page.has_more, page.truncated_lines) == ("xxxxxxx\n", 1, True, (2,))
    next_page = await files.read_text((tmp_path / "text").as_posix(), line_offset=page.line_offset + page.lines_read)
    assert (next_page.text, next_page.has_more) == ("next\n", False)


@pytest.mark.parametrize("data", [b"x" * 100 + b"\xff\n", b"x" * 100 + b"\0\n"])
async def test_clipping_does_not_hide_invalid_source_text(tmp_path: Path, data: bytes) -> None:
    (tmp_path / "text").write_bytes(data)
    with pytest.raises(EnvironmentError) as error:
        await _files(tmp_path, 8).read_text((tmp_path / "text").as_posix())
    assert error.value.code == "environment_unsupported"


@pytest.mark.parametrize("maximum", [0, -1])
async def test_invalid_caller_text_budget_is_rejected(tmp_path: Path, maximum: int) -> None:
    with pytest.raises(EnvironmentError) as error:
        await _files(tmp_path).read_text((tmp_path / "missing").as_posix(), max_bytes=maximum)
    assert error.value.code == "environment_request_invalid"


async def test_caller_text_budget_cannot_raise_provider_limit(tmp_path: Path) -> None:
    (tmp_path / "text").write_bytes(b"abc\n" * 4)
    page = await _files(tmp_path, 8).read_text((tmp_path / "text").as_posix(), max_bytes=1024)
    assert page.text == "abc\n" * 2
    assert page.lines_read == 2 and page.has_more


async def test_large_bounds_do_not_mask_a_missing_file(tmp_path: Path) -> None:
    with pytest.raises(EnvironmentError) as error:
        await _files(tmp_path, 8).read_text((tmp_path / "missing").as_posix(), line_limit=1000, max_line_length=20_000)
    assert error.value.code == "environment_not_found"


async def test_default_value_budget_accepts_larger_files_but_rejects_actual_overflow(tmp_path: Path) -> None:
    configuration = DirectLocalEnvironmentConfiguration(root=DirectLocalRootConfiguration(path=tmp_path))
    assert configuration.max_value_bytes == 64 * 1024 * 1024
    files = _files(tmp_path, configuration.max_value_bytes)
    path = tmp_path / "binary"
    with path.open("wb") as stream:
        stream.truncate(17 * 1024 * 1024)
    assert len(await files.read_bytes((tmp_path / "binary").as_posix())) == 17 * 1024 * 1024
    with path.open("wb") as stream:
        stream.truncate(configuration.max_value_bytes + 1)
    with pytest.raises(EnvironmentError) as error:
        await files.read_bytes((tmp_path / "binary").as_posix())
    assert error.value.code == "environment_too_large"
    assert await files.read_bytes((tmp_path / "binary").as_posix(), length=8) == b"\0" * 8


@pytest.mark.parametrize("action", ["read", "stat", "write"])
async def test_closed_file_facet_rejects_native_access(tmp_path: Path, action: str) -> None:
    (tmp_path / "file").write_bytes(b"original")
    files = _files(tmp_path)
    files.close()
    with pytest.raises(EnvironmentError) as error:
        if action == "read":
            await files.read_bytes((tmp_path / "file").as_posix())
        elif action == "stat":
            await files.stat((tmp_path / "file").as_posix())
        else:
            await files.write_text((tmp_path / "file").as_posix(), "replacement", mode="replace")
    assert error.value.code == "environment_stale_mount"
    assert (tmp_path / "file").read_bytes() == b"original"


@pytest.mark.skipif(os.name != "posix", reason="POSIX permission bits")
async def test_content_update_preserves_existing_permissions(tmp_path: Path) -> None:
    path = tmp_path / "file"
    (tmp_path / "source").write_bytes(b"new\n")
    files = _files(tmp_path)
    try:
        for operation in ("replace", "upsert", "append", "patch", "stream", "copy"):
            for permissions in (0o644, 0o755, 0o640, 0o600):
                path.write_bytes(b"old\n")
                path.chmod(permissions)
                if operation == "patch":
                    await files.patch_text(
                        (tmp_path / "file").as_posix(), "--- a/file\n+++ b/file\n@@ -1 +1 @@\n-old\n+new\n"
                    )
                elif operation == "stream":

                    async def chunks():
                        yield b"new\n"

                    await files.write_bytes_stream((tmp_path / "file").as_posix(), chunks(), mode="replace")
                elif operation == "copy":
                    await files.copy((tmp_path / "source").as_posix(), (tmp_path / "file").as_posix(), replace=True)
                else:
                    await files.write_text((tmp_path / "file").as_posix(), "new\n", mode=operation)
                assert path.read_bytes() == (b"old\nnew\n" if operation == "append" else b"new\n"), (
                    operation,
                    oct(permissions),
                )
                assert stat.S_IMODE(path.stat().st_mode) == permissions, (operation, oct(permissions))
                assert not list(tmp_path.glob(".a13n-write-*"))
    finally:
        files.close()


@pytest.mark.skipif(os.name != "posix", reason="POSIX permission bits")
async def test_failed_permission_preservation_does_not_publish(tmp_path: Path, monkeypatch) -> None:
    path = tmp_path / "file"
    path.write_bytes(b"old\n")
    path.chmod(0o644)

    def deny_chmod(*args, **kwargs):
        raise PermissionError("cannot preserve permissions")

    monkeypatch.setattr(local_files.os, "chmod", deny_chmod)
    with pytest.raises(EnvironmentError) as error:
        await _files(tmp_path).write_text((tmp_path / "file").as_posix(), "new\n", mode="replace")
    assert error.value.code == "environment_denied"
    assert path.read_bytes() == b"old\n"
    assert stat.S_IMODE(path.stat().st_mode) == 0o644
    assert list(tmp_path.iterdir()) == [path]


@pytest.mark.skipif(os.name != "posix", reason="POSIX permission bits")
async def test_content_update_does_not_transfer_special_mode_bits(tmp_path: Path) -> None:
    path = tmp_path / "file"
    path.write_bytes(b"old\n")
    path.chmod(0o6755)
    await _files(tmp_path).write_text((tmp_path / "file").as_posix(), "new\n", mode="replace")
    assert stat.S_IMODE(path.stat().st_mode) == 0o755


@pytest.mark.skipif(os.name != "posix", reason="POSIX permission bits")
async def test_new_file_uses_host_creation_permissions(tmp_path: Path) -> None:
    # umask is process-global: run all mask variants inside one isolated child interpreter.
    script = """
import asyncio, os, stat, sys
from io import BytesIO
from pathlib import Path
from a13n_harness.providers.environment.direct_local.files import LocalFileOperator
from a13n_harness.providers.environment.direct_local.shared import _DirectLocalFilePolicy
base = Path(sys.argv[1])
async def main():
    for mask in (0o022, 0o027, 0o077):
        os.umask(mask)
        root = base / f'mask-{mask:o}'
        root.mkdir()
        files = LocalFileOperator(root=root, policy=_DirectLocalFilePolicy(max_value_bytes=1024),
                                  execution_id='workspace', generation='test')
        try:
            for mode in ['create', 'upsert']:
                for operation in ['text', 'stream', 'copy']:
                    name = f'{mode}-{operation}'
                    if operation == 'text':
                        await files.write_text((root / name).as_posix(), 'new', mode=mode)
                    elif operation == 'stream':
                        async def chunks():
                            yield b'new'
                        await files.write_bytes_stream((root / name).as_posix(), chunks(), mode=mode)
                    else:
                        (root / 'source').write_bytes(b'new')
                        await files.copy((root / 'source').as_posix(), (root / name).as_posix(), replace=mode == 'upsert')
                    assert (root / name).read_bytes() == b'new'
                    assert stat.S_IMODE((root / name).stat().st_mode) == 0o666 & ~mask
            assert not list(root.glob('.a13n-write-*'))
        finally:
            files.close()
asyncio.run(main())
"""
    result = await asyncio.to_thread(
        subprocess.run,
        [sys.executable, "-c", script, str(tmp_path)],
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 0, result.stdout + result.stderr


@pytest.mark.skipif(os.name != "posix", reason="POSIX permission bits")
@pytest.mark.parametrize("failure_type", [RuntimeError, asyncio.CancelledError])
async def test_staging_is_private_and_aborted_stream_is_removed(tmp_path: Path, failure_type) -> None:
    path = tmp_path / "file"
    path.write_bytes(b"original")
    path.chmod(0o600)

    async def chunks():
        yield b"private candidate"
        staging = next(tmp_path.glob(".a13n-write-*"))
        assert staging.is_dir()
        assert stat.S_IMODE(staging.stat().st_mode) == 0o700
        assert path.read_bytes() == b"original"
        raise failure_type("incomplete stream")

    with pytest.raises(failure_type, match="incomplete stream"):
        await _files(tmp_path).write_bytes_stream((tmp_path / "file").as_posix(), chunks(), mode="replace")
    assert list(tmp_path.iterdir()) == [path]
    assert path.read_bytes() == b"original"
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


async def test_directory_replacement_publishes_complete_tree_and_removes_old_files(tmp_path):
    files = _files(tmp_path)
    source, destination = tmp_path / "source", tmp_path / "destination"
    source.mkdir()
    (source / "SKILL.md").write_text("new")
    (source / "scripts").mkdir()
    (source / "scripts" / "run.py").write_text("new script")
    destination.mkdir()
    (destination / "SKILL.md").write_text("old")
    (destination / "obsolete").write_text("old")
    await files.move((tmp_path / "source").as_posix(), (tmp_path / "destination").as_posix(), replace=True)
    assert not source.exists()
    assert (destination / "SKILL.md").read_text() == "new"
    assert (destination / "scripts" / "run.py").read_text() == "new script"
    assert not (destination / "obsolete").exists()


@pytest.mark.skipif(sys.platform == "win32", reason="Windows directory replacement accepts a visibility gap")
async def test_concurrent_directory_replacements_never_expose_a_partial_document(tmp_path):
    files = _files(tmp_path)
    destination = tmp_path / "published"
    destination.mkdir()
    (destination / "SKILL.md").write_text("initial")
    values = {"initial"}
    sources = []
    for i in range(32):
        source = tmp_path / f"candidate-{i}"
        source.mkdir()
        value = str(i) * 1024
        values.add(value)
        (source / "SKILL.md").write_text(value)
        sources.append(source)
    finished = asyncio.Event()

    async def observe():
        while not finished.is_set():
            assert await asyncio.to_thread((destination / "SKILL.md").read_text) in values

    reader = asyncio.create_task(observe())
    try:
        await asyncio.gather(
            *(files.move(source.as_posix(), (tmp_path / "published").as_posix(), replace=True) for source in sources)
        )
    finally:
        finished.set()
        await reader
    assert not any(source.exists() for source in sources)


@pytest.mark.parametrize("number", [errno.EXDEV, errno.EIO, errno.ENOENT])
async def test_windows_directory_replacement_preserves_destination_on_unrelated_failure(tmp_path, monkeypatch, number):
    files = _files(tmp_path)
    for name in ("source", "destination"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "SKILL.md").write_text(name)
    failure = OSError(number, "rename failed")

    def fail_rename(source, destination):
        raise failure

    monkeypatch.setattr(local_files, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(local_files.os, "replace", fail_rename)
    with pytest.raises(OSError) as failed:
        files._move_native((tmp_path / "source").as_posix(), (tmp_path / "destination").as_posix(), True)
    assert failed.value is failure
    assert (tmp_path / "source" / "SKILL.md").read_text() == "source"
    assert (tmp_path / "destination" / "SKILL.md").read_text() == "destination"


@pytest.mark.parametrize("number", [errno.EACCES, errno.EEXIST, errno.ENOTEMPTY])
async def test_windows_directory_replacement_removes_existing_tree_before_retry(tmp_path, monkeypatch, number):
    files = _files(tmp_path)
    source, destination = tmp_path / "source", tmp_path / "destination"
    for path in (source, destination):
        path.mkdir()
        (path / "SKILL.md").write_text(path.name)
    native_replace = os.replace
    calls = 0

    def replace_after_removal(source, destination):
        nonlocal calls
        calls += 1
        if calls == 1:
            raise OSError(number, "destination directory exists")
        assert not destination.exists()
        native_replace(source, destination)

    monkeypatch.setattr(local_files, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(local_files.os, "replace", replace_after_removal)
    files._move_native((tmp_path / "source").as_posix(), (tmp_path / "destination").as_posix(), True)
    assert calls == 2
    assert not source.exists()
    assert (destination / "SKILL.md").read_text() == "source"


async def test_directory_no_replace_preserves_existing_tree(tmp_path):
    files = _files(tmp_path)
    for name in ("source", "destination"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "SKILL.md").write_text(name)
    with pytest.raises(EnvironmentError) as failed:
        await files.move((tmp_path / "source").as_posix(), (tmp_path / "destination").as_posix())
    assert failed.value.code == "environment_conflict"
    assert (tmp_path / "destination" / "SKILL.md").read_text() == "destination"
    assert (tmp_path / "source" / "SKILL.md").read_text() == "source"


@pytest.mark.skipif(sys.platform == "win32", reason="Windows uses remove/rename instead of exchange")
async def test_unsupported_exchange_preserves_both_directories(tmp_path, monkeypatch):
    files = _files(tmp_path)
    for name in ("source", "destination"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "SKILL.md").write_text(name)

    def unavailable(source, destination, *, exchange):
        assert exchange is True
        raise EnvironmentError("Atomic exchange unavailable", code="environment_unsupported")

    monkeypatch.setattr(local_files, "_rename_atomic", unavailable)
    with pytest.raises(EnvironmentError) as failed:
        await files.move((tmp_path / "source").as_posix(), (tmp_path / "destination").as_posix(), replace=True)
    assert failed.value.code == "environment_unsupported"
    for name in ("source", "destination"):
        assert (tmp_path / name / "SKILL.md").read_text() == name


@pytest.mark.skipif(sys.platform == "win32", reason="Windows directory replacement accepts a visibility gap")
async def test_displaced_cleanup_failure_reports_unknown_after_publication(tmp_path, monkeypatch):
    files = _files(tmp_path)
    for name in ("source", "destination"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "SKILL.md").write_text(name)

    def failed_cleanup(path):
        assert path == tmp_path / "source"
        raise OSError(errno.EIO, "cleanup failed")

    monkeypatch.setattr(local_files.shutil, "rmtree", failed_cleanup)
    with pytest.raises(EnvironmentError) as failed:
        await files.move((tmp_path / "source").as_posix(), (tmp_path / "destination").as_posix(), replace=True)
    assert failed.value.code == "environment_unknown_outcome"
    assert (tmp_path / "destination" / "SKILL.md").read_text() == "source"
    assert (tmp_path / "source" / "SKILL.md").read_text() == "destination"


async def test_windows_replacement_failure_after_removal_leaves_candidate(tmp_path, monkeypatch):
    files = _files(tmp_path)
    for name in ("source", "destination"):
        (tmp_path / name).mkdir()
        (tmp_path / name / "SKILL.md").write_text(name)
    calls = 0

    def fail_replace(source, destination):
        nonlocal calls
        calls += 1
        raise OSError(errno.EACCES if calls == 1 else errno.EIO, "rename failed")

    monkeypatch.setattr(local_files, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(local_files.os, "replace", fail_replace)
    with pytest.raises(OSError) as failed:
        files._move_native((tmp_path / "source").as_posix(), (tmp_path / "destination").as_posix(), True)
    assert failed.value.errno == errno.EIO
    assert calls == 2
    assert not (tmp_path / "destination").exists()
    assert (tmp_path / "source" / "SKILL.md").read_text() == "source"


@pytest.mark.parametrize("path", [r"/folder\name", "/folder/C:other", "/folder/.. "])
def test_windows_provider_paths_reject_ambiguous_native_components(tmp_path, monkeypatch, path):
    files = _files(tmp_path)
    monkeypatch.setattr(local_files, "os", SimpleNamespace(name="nt"))
    for resolve in (files._lexical, files._resolve):
        with pytest.raises(EnvironmentError) as failure:
            resolve(path)
        assert failure.value.code == "environment_request_invalid"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows filesystem rename semantics")
@pytest.mark.parametrize("replace", [False, True])
async def test_windows_move_changes_only_the_case(tmp_path, replace):
    (tmp_path / "Mixed").mkdir()
    (tmp_path / "Mixed" / "content.txt").write_bytes(b"preserved")
    await _files(tmp_path).move((tmp_path / "Mixed").as_posix(), (tmp_path / "mixed").as_posix(), replace=replace)
    assert [entry.name for entry in tmp_path.iterdir()] == ["mixed"]
    assert (tmp_path / "mixed" / "content.txt").read_bytes() == b"preserved"


@pytest.mark.skipif(sys.platform != "win32", reason="Windows NTFS junctions")
async def test_windows_junction_is_a_link_and_remove_preserves_target(tmp_path):
    root, outside = tmp_path / "environment", tmp_path / "outside"
    root.mkdir()
    outside.mkdir()
    (outside / "data.txt").write_bytes(b"preserved")
    subprocess.run(
        [os.environ.get("COMSPEC", "cmd.exe"), "/c", "mklink", "/J", str(root / "junction"), str(outside)], check=True
    )
    files = _files(root)
    assert (await files.stat((root / "junction").as_posix())).kind == "symlink"
    with pytest.raises(EnvironmentError) as failure:
        await files.stat((root / "junction/data.txt").as_posix())
    assert failure.value.code == "environment_denied"
    await files.remove((root / "junction").as_posix(), recursive=True)
    assert not (root / "junction").exists()
    assert (outside / "data.txt").read_bytes() == b"preserved"


async def test_windows_directory_replacement_does_not_remove_source_ancestor(tmp_path, monkeypatch):
    parent = tmp_path / "parent"
    source = parent / "source"
    source.mkdir(parents=True)
    payload = source / "data.txt"
    payload.write_bytes(b"preserved")
    files = _files(tmp_path)

    def cannot_replace(_source, _destination):
        raise PermissionError(errno.EACCES, "destination directory is not empty")

    # Exercise the Windows fallback on Linux without modifying the real platform.
    monkeypatch.setattr(local_files, "sys", SimpleNamespace(platform="win32"))
    monkeypatch.setattr(local_files.os, "replace", cannot_replace)
    with pytest.raises(EnvironmentError) as failure:
        await files.move((tmp_path / "parent/source").as_posix(), (tmp_path / "parent").as_posix(), replace=True)
    assert failure.value.code == "environment_request_invalid"
    assert payload.read_bytes() == b"preserved"


async def test_host_scope_follows_explicit_links_without_walking_them(tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    nested = tmp_path / "external" / "nested"
    nested.mkdir(parents=True)
    skill = nested.parent / "SKILL.md"
    skill.write_text("external instructions")
    (nested.parent / "landmark.txt").write_text("external")
    (root / "landmark.txt").write_text("inside")
    try:
        (root / "external-skill").symlink_to(nested.parent, target_is_directory=True)
        (root / "nested").symlink_to(nested, target_is_directory=True)
        (root / "SKILL.md").symlink_to(skill)
    except OSError as exc:
        pytest.skip(f"Symlinks unavailable: {exc}")
    files = LocalFileOperator(
        root=root,
        policy=_DirectLocalFilePolicy(1024, filesystem_scope="host"),
        execution_id="workspace",
        generation="test",
    )
    assert (await files.read_text((root / "SKILL.md").as_posix())).text == "external instructions"
    assert (await files.read_text((root / "external-skill/SKILL.md").as_posix())).text == "external instructions"
    assert (await files.stat((root / "SKILL.md").as_posix())).kind == "symlink"
    entries = await files.query(
        FileQueryRequest(root=root.as_posix(), pattern="**/SKILL.md", recursive=True, kinds=("file",), max_results=20)
    )
    assert not entries.entries
    for discovery_root in (root, root / "external-skill"):
        request = FileDocumentRequest(root=discovery_root.as_posix(), basename="SKILL.md")
        assert not [document async for document in files.discover_documents(request)]
    with pytest.raises(EnvironmentError, match="symlink"):
        await files.write_text((root / "SKILL.md").as_posix(), "changed", mode="replace")
    assert skill.read_text() == "external instructions"

    # Windows and POSIX can interpret symlink/.. differently. Compare to the local OS.
    operand = root / "nested/../landmark.txt"
    assert (await files.read_text(operand.as_posix())).text == operand.read_text()
    cwd = root / "nested/.."
    assert os.path.samefile(await files.resolve_native_directory(cwd.as_posix()), cwd)
    through_file = root / "landmark.txt/../landmark.txt"
    try:
        native_text = through_file.read_text()
    except OSError:
        with pytest.raises(EnvironmentError):
            await files.read_text(through_file.as_posix())
    else:
        assert (await files.read_text(through_file.as_posix())).text == native_text
    directory_scope = _files(root)
    for path in (root / "SKILL.md", skill):
        with pytest.raises(EnvironmentError) as read_failure:
            await directory_scope.read_text(path.as_posix())
        assert read_failure.value.code == "environment_denied"
    with pytest.raises(EnvironmentError) as cwd_failure:
        await directory_scope.resolve_native_directory(nested.parent.as_posix())
    assert cwd_failure.value.code == "environment_denied"
    with pytest.raises(EnvironmentError) as traversal_failure:
        await directory_scope.resolve_native_directory((root / "..").as_posix())
    assert traversal_failure.value.code == "environment_request_invalid"


async def test_host_scope_does_not_mutate_dot_entries_or_workspace_ancestors(tmp_path):
    root = tmp_path / "project"
    child = root / "child"
    child.mkdir(parents=True)
    sibling = tmp_path / "sibling"
    sibling.mkdir()
    (root / "kept").write_text("keep")
    files = LocalFileOperator(
        root=root,
        policy=_DirectLocalFilePolicy(1024, filesystem_scope="host"),
        execution_id="workspace",
        generation="test",
    )
    for target in (f"{child.as_posix()}/.", (child / "..").as_posix(), root.as_posix(), tmp_path.as_posix()):
        with pytest.raises(EnvironmentError):
            await files.remove(target, recursive=True)
        with pytest.raises(EnvironmentError):
            await files.move(sibling.as_posix(), target, replace=True)
    assert sibling.is_dir()
    assert (root / "kept").read_text() == "keep"
    # A new destination with an existing parent resolves natively without following
    # a final link. The same operand can be used for other normal file operations.
    destination = (child / "../../sibling/published.txt").as_posix()
    await files.write_text(destination, "published", mode="create")
    assert (sibling / "published.txt").read_text() == "published"


async def test_host_scope_protects_directory_identity_on_case_insensitive_filesystems(tmp_path):
    root = tmp_path / "Parent" / "Project"
    root.mkdir(parents=True)
    payload = root / "payload.txt"
    payload.write_text("keep")
    alternate_root = root.with_name("project")
    if not alternate_root.exists() or not alternate_root.samefile(root):
        pytest.skip("This filesystem is case sensitive")
    alternate_parent = root.parent.with_name("parent")
    sibling = tmp_path / "sibling"
    sibling.mkdir()
    files = LocalFileOperator(
        root=root,
        policy=_DirectLocalFilePolicy(1024, filesystem_scope="host"),
        execution_id="workspace",
        generation="test",
    )
    for alias in (alternate_root, alternate_parent):
        with pytest.raises(EnvironmentError) as failure:
            await files.remove(alias.as_posix(), recursive=True)
        assert failure.value.code == "environment_denied"
        with pytest.raises(EnvironmentError) as failure:
            await files.move(alias.as_posix(), (tmp_path / "renamed").as_posix())
        assert failure.value.code == "environment_denied"
        with pytest.raises(EnvironmentError) as failure:
            await files.move(sibling.as_posix(), alias.as_posix(), replace=True)
        assert failure.value.code == "environment_denied"
    assert payload.read_text() == "keep" and sibling.is_dir()


@pytest.mark.parametrize("separator", tuple(dict.fromkeys(("/", os.sep))))
async def test_host_scope_requires_directory_for_terminal_separator(tmp_path, separator):
    files = LocalFileOperator(
        root=tmp_path,
        policy=_DirectLocalFilePolicy(1024, filesystem_scope="host"),
        execution_id="workspace",
        generation="test",
    )
    origin = tmp_path / "origin.txt"
    existing = tmp_path / "existing.txt"
    missing = tmp_path / "missing"
    origin.write_text("original")
    existing.write_text("existing")
    directory = tmp_path / "directory"
    directory.mkdir()
    (directory / "child.txt").write_text("child")
    origin_ref = origin.as_posix() + separator
    existing_ref = existing.as_posix() + separator
    missing_ref = missing.as_posix() + separator

    for operation, args, kwargs in (
        (files.write_text, (origin_ref, "overwrite"), {"mode": "replace"}),
        (files.write_text, (missing_ref, "create"), {"mode": "create"}),
        (files.remove, (origin_ref,), {"recursive": True}),
        (files.move, (origin_ref, missing.as_posix()), {}),
        (files.move, (origin.as_posix(), origin_ref), {"replace": True}),
        (files.move, (origin.as_posix(), existing_ref), {"replace": True}),
        (files.move, (origin.as_posix(), missing_ref), {}),
        (files.move, (directory.as_posix(), existing_ref), {"replace": True}),
    ):
        with pytest.raises(EnvironmentError) as failure:
            await operation(*args, **kwargs)
        assert failure.value.code == "environment_request_invalid"
        assert origin.read_text() == "original" and existing.read_text() == "existing"
        assert not missing.exists()
        assert (directory / "child.txt").read_text() == "child"

    await files.move(directory.as_posix() + separator, missing_ref)
    assert not directory.exists() and (missing / "child.txt").read_text() == "child"
    await files.remove(missing_ref, recursive=True)
    assert not missing.exists()


async def test_host_scope_trailing_separator_does_not_follow_final_directory_link(tmp_path, symlink):
    files = LocalFileOperator(
        root=tmp_path,
        policy=_DirectLocalFilePolicy(1024, filesystem_scope="host"),
        execution_id="workspace",
        generation="test",
    )
    target, moving, link = (tmp_path / name for name in ("real", "moving", "link"))
    target.mkdir()
    moving.mkdir()
    payload = target / "keep.txt"
    payload.write_text("keep")
    symlink(link, target, target_is_directory=True)
    link_ref = link.as_posix() + "/"

    with pytest.raises(EnvironmentError):
        await files.remove(link_ref, recursive=True)
    with pytest.raises(EnvironmentError):
        await files.move(link_ref, (tmp_path / "renamed").as_posix())
    with pytest.raises(EnvironmentError):
        await files.move(moving.as_posix(), link_ref, replace=True)
    assert link.is_symlink() and payload.read_text() == "keep" and moving.is_dir()
