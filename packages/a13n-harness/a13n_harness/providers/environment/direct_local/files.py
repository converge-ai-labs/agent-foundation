"""Direct Local filesystem implementation."""

from __future__ import annotations

import asyncio
import codecs
import ctypes
import errno
import itertools
import ntpath
import os
import shutil
import stat as stat_module
import sys
import tempfile
from collections.abc import AsyncGenerator, AsyncIterable, AsyncIterator, Iterator, Sequence
from contextlib import asynccontextmanager
from io import StringIO
from pathlib import Path, PurePosixPath
from typing import TYPE_CHECKING, Any, BinaryIO

from a13n_logging import get_logger
from anyio import to_thread
from pathspec.gitignore import GitIgnoreSpec
from pathspec.patterns.gitignore import GitIgnorePatternError
from pathspec.patterns.gitignore.spec import GitIgnoreSpecPattern

from a13n_harness.environment._streams import closing_stream
from a13n_harness.environment.archives import FileArchive, extract_archive_files
from a13n_harness.environment.batches import apply_file_batch
from a13n_harness.environment.discovery import discover_documents, document_failure
from a13n_harness.environment.files import (
    FileBatchValue,
    FileCopyResult,
    FileDocument,
    FileDocumentRequest,
    FileDocumentText,
    FileEntriesResult,
    FileKind,
    FileMetadata,
    FileMutationResult,
    FileOperation,
    FilePatchResult,
    FileQueryRequest,
    FileTextMatch,
    FileTextResult,
    FileTextSearchRequest,
    FileTextSearchResult,
    FileTreeRequest,
    FileTreeResult,
    FileWriteMode,
    FileWriteResult,
)
from a13n_harness.environment.models import EnvironmentError, EnvironmentOperationReceipt
from a13n_harness.environment.text import apply_unified_diff
from a13n_harness.environment.trees import list_tree as list_tree_from_operations
from a13n_harness.providers.environment._file_patterns import PathPattern, PatternError, content_pattern
from a13n_harness.providers.environment._file_search import search_text_file
from a13n_harness.providers.environment._file_text import UnsupportedTextError, read_text_stream
from a13n_harness.providers.environment.direct_local.protected_files import (
    check_local_file_read,
    is_protected_local_file,
)

if TYPE_CHECKING:
    from a13n_harness.providers.environment.direct_local.shared import _DirectLocalFilePolicy


class _LocalWriter:
    def __init__(
        self,
        operator: LocalFileOperator,
        logical_path: str,
        native_path: Path,
        mode: FileWriteMode,
        *,
        validate_text_append: bool,
    ) -> None:
        self._operator = operator
        self._logical_path = logical_path
        self._native_path = native_path
        self._mode: FileWriteMode = mode
        self._validate_text_append = validate_text_append
        self._temp_path: Path | None = None
        self._file: Any | None = None
        self._payload_bytes = 0
        self._committed = False

    async def open(self) -> None:
        try:
            # Keep candidates private while allowing ordinary file creation to
            # apply the Host's umask. mkstemp's fixed 0600 is not a file default.
            name = await asyncio.to_thread(
                lambda: tempfile.mkdtemp(
                    prefix=".a13n-write-",
                    dir=self._native_path.parent,
                )
            )
            self._temp_path = Path(name) / "content"
            self._file = await asyncio.to_thread(self._temp_path.open, "xb")
        except OSError as exc:
            raise _environment_error_from_os(exc, action="open a staged file") from exc
        if self._mode == "append" and await asyncio.to_thread(self._native_path.exists):
            await self._copy_append_source()

    async def _copy_append_source(self) -> None:
        try:
            source = await asyncio.to_thread(_open_read_stream, self._native_path)
        except OSError as exc:
            raise _environment_error_from_os(exc, action="open an append source") from exc
        decoder = codecs.getincrementaldecoder("utf-8")("strict") if self._validate_text_append else None
        try:
            try:
                while chunk := await asyncio.to_thread(source.read, 65_536):
                    if decoder is not None:
                        if b"\x00" in chunk:
                            raise EnvironmentError(
                                "Text append source contains NUL.",
                                code="environment_unsupported",
                            )
                        try:
                            decoder.decode(chunk, final=False)
                        except UnicodeDecodeError as exc:
                            raise EnvironmentError(
                                "Text append source is not valid UTF-8.",
                                code="environment_unsupported",
                            ) from exc
                    await self._write(chunk, payload=False)
                if decoder is not None:
                    try:
                        decoder.decode(b"", final=True)
                    except UnicodeDecodeError as exc:
                        raise EnvironmentError(
                            "Text append source is not valid UTF-8.",
                            code="environment_unsupported",
                        ) from exc
            except OSError as exc:
                raise _environment_error_from_os(exc, action="read an append source") from exc
        finally:
            try:
                await asyncio.to_thread(source.close)
            except OSError:
                pass

    async def write(self, chunk: bytes) -> None:
        await self._write(chunk, payload=True)

    async def _write(self, chunk: bytes, *, payload: bool) -> None:
        if self._file is None or self._committed:
            raise EnvironmentError("File writer is not writable.", code="environment_conflict")
        if not isinstance(chunk, bytes):
            raise TypeError("raw writer chunks must be bytes")
        try:
            await asyncio.to_thread(self._file.write, chunk)
        except OSError as exc:
            raise _environment_error_from_os(exc, action="write a staged file") from exc
        if payload:
            self._payload_bytes += len(chunk)

    async def commit(self) -> FileWriteResult:
        if self._file is None or self._temp_path is None or self._committed:
            raise EnvironmentError("File writer cannot commit.", code="environment_conflict")
        try:
            await asyncio.to_thread(self._file.flush)
            await asyncio.to_thread(os.fsync, self._file.fileno())
            await asyncio.to_thread(self._file.close)
        except OSError as exc:
            raise _environment_error_from_os(exc, action="commit a staged file") from exc
        self._file = None
        publication = asyncio.create_task(
            asyncio.to_thread(
                self._operator._publish_staged,
                self._temp_path,
                self._native_path,
                self._mode,
            )
        )
        while not publication.done():
            try:
                await asyncio.shield(publication)
            except asyncio.CancelledError:
                continue
        publication.result()
        self._temp_path = None
        self._committed = True
        return FileWriteResult(
            path=self._logical_path,
            bytes_written=self._payload_bytes,
            receipt=self._operator._receipt(),
        )

    async def abort(self) -> None:
        failure: EnvironmentError | None = None
        if self._file is not None:
            try:
                await asyncio.to_thread(self._file.close)
            except OSError as exc:
                failure = _environment_error_from_os(exc, action="close a staged file")
            finally:
                self._file = None
        if self._temp_path is not None:
            try:
                await asyncio.to_thread(self._temp_path.unlink, missing_ok=True)
                await asyncio.to_thread(self._temp_path.parent.rmdir)
            except OSError as exc:
                cleanup = _environment_error_from_os(exc, action="remove a staged file")
                if failure is None:
                    failure = cleanup
                else:
                    failure.add_note(f"Staged file removal also failed: {cleanup!r}")
            finally:
                self._temp_path = None
        if failure is not None:
            raise failure


class LocalFileOperator:
    """Direct Local file operations with staged publication."""

    async def discover_documents(self, request: FileDocumentRequest) -> AsyncIterator[FileDocument]:
        if self._host_paths:
            # Explicit reads may leave the project; automatic discovery must not.
            try:
                await asyncio.to_thread(self._resolve, request.root, confine_to_root=True)
            except EnvironmentError as error:
                if error.details.get("reason") == "outside_provider_root":
                    return
                raise

        async def read(path: str) -> FileDocument | None:
            return await to_thread.run_sync(self._read_document, path, request)

        async with closing_stream(discover_documents(self, request, read_document=read)) as stream:
            async for document in stream:
                yield document

    def _read_document(self, path: str, request: FileDocumentRequest) -> FileDocument | None:
        try:
            native = self._resolve(path, confine_to_root=True)
            before = native.lstat()
            if not stat_module.S_ISREG(before.st_mode):
                return None
        except OSError as exc:
            error = _environment_error_from_os(exc, action="probe a document")
            if error.code == "environment_not_found":
                return None
            return document_failure(path, "probe", error)
        except EnvironmentError as error:
            if error.code in {"environment_not_found", "environment_unsupported"} or (
                self._host_paths and error.details.get("reason") == "outside_provider_root"
            ):
                return None
            return document_failure(path, "probe", error)
        try:
            with _open_read_stream(native) as file:
                metadata = os.fstat(file.fileno())
                if not stat_module.S_ISREG(metadata.st_mode):
                    return None
                text, lines, more, clipped = read_text_stream(
                    file,
                    0,
                    request.line_limit,
                    request.max_line_length,
                    min(self._policy.max_value_bytes, request.max_bytes or self._policy.max_value_bytes),
                )
                # stat() uses path metadata; descriptor timestamps can differ on Windows.
                after = native.lstat()
            revision = _regular_file_revision(before)
            return FileDocumentText(
                FileMetadata(
                    path=path,
                    kind="file",
                    size=metadata.st_size,
                    writable=self._is_writable_target(native),
                    revision=revision
                    if stat_module.S_ISREG(after.st_mode) and revision == _regular_file_revision(after)
                    else None,
                ),
                FileTextResult(
                    path=path, text=text, line_offset=0, lines_read=lines, has_more=more, truncated_lines=clipped
                ),
            )
        except UnsupportedTextError as exc:
            error = EnvironmentError(str(exc), code="environment_unsupported")
            error.__cause__ = exc
            return document_failure(path, "read", error)
        except OSError as exc:
            return document_failure(path, "read", _environment_error_from_os(exc, action="read a document"))
        except EnvironmentError as error:
            return document_failure(path, "read", error)

    async def list_tree(self, request: FileTreeRequest) -> FileTreeResult:
        return await list_tree_from_operations(self, request)

    async def batch(self, operations: Sequence[FileOperation]) -> tuple[FileBatchValue, ...]:
        return await apply_file_batch(self, operations)

    async def write_archive(self, path: str, archive: FileArchive) -> FileMutationResult:
        if any(size > self._policy.max_value_bytes for _, size in archive.entries):
            raise EnvironmentError("Archive member exceeds the configured limit.", code="environment_too_large")
        return await extract_archive_files(self, path, archive)

    def __init__(
        self,
        *,
        root: Path,
        policy: _DirectLocalFilePolicy,
        execution_id: str,
        generation: str,
    ) -> None:
        self._root = root.resolve(strict=True)
        self._policy = policy
        self._execution_id = execution_id
        self._generation = generation
        self._operations = itertools.count(1)
        self._closed = False

    def close(self) -> None:
        self._closed = True

    def _require_open(self) -> None:
        if self._closed:
            raise EnvironmentError("Direct Local file scope is closed.", code="environment_stale_mount")

    def _receipt(self) -> EnvironmentOperationReceipt:
        return EnvironmentOperationReceipt(
            execution_id=self._execution_id,
            observed_generation=self._generation,
            operation_id=f"operation-{next(self._operations)}",
            stage="completed",
            outcome="succeeded",
        )

    def _logical(self, native: Path) -> str:
        if self._policy.private_package:
            return "/" + "/".join(native.relative_to(self._root).parts)
        return native.as_posix()

    @property
    def _host_paths(self) -> bool:
        return self._policy.filesystem_scope == "host"

    def _lexical(self, path: str, *, host_paths: bool = False) -> Path:
        pure = PurePosixPath(path) if self._policy.private_package else Path(path)
        if not pure.is_absolute() or "\x00" in path or (not host_paths and ".." in pure.parts):
            raise EnvironmentError(
                "Expected an absolute file path without traversal.", code="environment_request_invalid"
            )
        if os.name == "nt" and any("\\" in part or ":" in part or ntpath.isreserved(part) for part in pure.parts[1:]):
            raise EnvironmentError("Invalid Windows file path.", code="environment_request_invalid")
        candidate = self._root.joinpath(*pure.parts[1:]) if self._policy.private_package else Path(path)
        if not host_paths and not candidate.is_relative_to(self._root):
            raise self._outside_root()
        return candidate

    @staticmethod
    def _outside_root() -> EnvironmentError:
        return EnvironmentError(
            "File path escapes the configured root.",
            code="environment_denied",
            details={"reason": "outside_provider_root"},
        )

    def _resolve(
        self, path: str, *, follow_final: bool = True, require_exists: bool = True, confine_to_root: bool = False
    ) -> Path:
        self._require_open()
        host_paths = self._host_paths and not confine_to_root
        candidate = self._lexical(path, host_paths=host_paths)
        try:
            if host_paths:
                if follow_final or self._directory_reference(path):
                    # Pathlib drops trailing separators and dots, and older Python
                    # versions can resolve file/.. differently from native stat.
                    if ".." in candidate.parts or self._requires_directory(path) or self._directory_reference(path):
                        os.stat(path)
                    return candidate.resolve(strict=True)
                if ".." in candidate.parent.parts:
                    candidate.parent.stat()
                return candidate.parent.resolve(strict=True) / candidate.name
            if follow_final:
                if require_exists:
                    resolved = candidate.resolve(strict=True)
                else:
                    parent = candidate.parent.resolve(strict=True)
                    resolved = parent / candidate.name
            elif candidate == self._root:
                resolved = self._root
            else:
                parent = candidate.parent.resolve(strict=require_exists)
                resolved = parent / candidate.name
        except OSError as exc:
            raise _environment_error_from_os(exc, action="resolve a file path") from exc
        try:
            suffix = resolved.relative_to(self._root).parts
            if os.name == "nt":
                # Windows path comparisons are case-insensitive even on case-sensitive directories.
                ancestor = resolved.parents[len(suffix) - 1] if suffix else resolved
                if not ancestor.samefile(self._root):
                    raise ValueError
        except ValueError:
            raise self._outside_root() from None
        except OSError as exc:
            raise _environment_error_from_os(exc, action="verify a file path is confined") from exc
        return resolved

    @staticmethod
    def _directory_reference(path: str) -> bool:
        # Dot components refer to directories; they are not final directory entries.
        if os.name == "nt":
            path = path.replace("\\", "/")
        return path.rstrip("/").rsplit("/", 1)[-1] in {"", ".", ".."}

    def _requires_directory(self, path: str) -> bool:
        return self._host_paths and path.endswith(("/", "\\") if os.name == "nt" else "/")

    @staticmethod
    def _terminal_separator_error() -> EnvironmentError:
        return EnvironmentError("A terminal separator requires a directory entry.", code="environment_request_invalid")

    def _resolve_mutation(self, path: str, *, require_exists: bool = False) -> Path:
        if self._host_paths and self._directory_reference(path):
            raise EnvironmentError("Select a named mutation target.", code="environment_request_invalid")
        return self._resolve(path, follow_final=False, require_exists=require_exists)

    async def resolve_native_directory(self, path: str | None) -> Path:
        """Resolve a provider-local cwd without exposing native-path fallback publicly."""
        return await asyncio.to_thread(
            self._resolve_directory, path or self._root.as_posix(), "Command cwd", field="cwd"
        )

    def _resolve_directory(self, path: str, subject: str, *, field: str = "path") -> Path:
        native = self._resolve(path)
        try:
            is_directory = stat_module.S_ISDIR(native.stat().st_mode)
        except OSError as exc:
            raise _environment_error_from_os(exc, action="inspect a directory") from exc
        if not is_directory:
            raise EnvironmentError(
                f"{subject} is not a directory.",
                code="environment_request_invalid",
                details={"field": field, "reason": "not_directory", "hint": "Select a directory for this operation."},
            )
        return native

    def _resolve_file(self, path: str, subject: str, *, confine_to_root: bool = False) -> Path:
        native = self._resolve(path, confine_to_root=confine_to_root)
        try:
            is_file = stat_module.S_ISREG(native.stat().st_mode)
        except OSError as exc:
            raise _environment_error_from_os(exc, action="inspect a file") from exc
        if not is_file:
            raise EnvironmentError(
                f"{subject} is not a regular file.",
                code="environment_request_invalid",
                details={
                    "field": "path",
                    "reason": "not_file",
                    "hint": "Select a regular file, not a directory or special file.",
                },
            )
        return native

    def _require_writable(self, path: Path) -> None:
        self._require_open()
        if self._policy.private_package:
            raise EnvironmentError("Private packages are read-only.", code="environment_denied")
        if path == self._root:
            raise EnvironmentError("The provider root cannot be mutated.", code="environment_denied")
        if not self._is_writable_target(path):
            raise EnvironmentError(
                "A filesystem root or provider root ancestor cannot be mutated.", code="environment_denied"
            )

    def _require_mutable_directory(self, metadata: os.stat_result) -> None:
        # Alternate case or names can identify the same directory on the native filesystem.
        if self._host_paths and any(
            os.path.samestat(metadata, ancestor.stat()) for ancestor in (self._root, *self._root.parents)
        ):
            raise EnvironmentError("A provider root or its ancestor cannot be mutated.", code="environment_denied")

    def _is_writable_target(self, path: Path) -> bool:
        if self._policy.private_package or path == self._root:
            return False
        return not self._host_paths or (path != path.parent and not self._root.is_relative_to(path))

    @staticmethod
    def _validate_writer_destination(path: Path) -> None:
        try:
            destination = path.lstat()
        except FileNotFoundError:
            return
        except OSError as exc:
            raise _environment_error_from_os(exc, action="inspect a write destination") from exc
        if _is_link(path):
            raise EnvironmentError("Writing through a symlink is denied.", code="environment_denied")
        if not stat_module.S_ISREG(destination.st_mode):
            raise EnvironmentError("Destination is not a regular file.", code="environment_request_invalid")

    def _publish_staged(
        self,
        staged: Path,
        destination: Path,
        mode: FileWriteMode,
    ) -> None:
        self._require_writable(destination)
        exists = destination.exists()
        if _is_link(destination):
            raise EnvironmentError("Writing through a symlink is denied.", code="environment_denied")
        if destination.is_dir():
            raise EnvironmentError("Destination is a directory.", code="environment_request_invalid")
        if mode in {"replace", "append"} and not exists:
            raise EnvironmentError("Destination does not exist.", code="environment_not_found")
        try:
            parent = destination.parent.resolve(strict=True)
        except OSError as exc:
            raise _environment_error_from_os(exc, action="resolve a destination parent") from exc
        if not self._host_paths and not parent.is_relative_to(self._root):
            raise EnvironmentError("Destination parent escaped the configured root.", code="environment_denied")
        try:
            if mode == "create":
                os.link(staged, destination)
            else:
                if exists:
                    # Content edits retain access/executable bits, not the private
                    # staging mode. Do not transfer set-ID bits to a new inode.
                    os.chmod(staged, stat_module.S_IMODE(destination.stat().st_mode) & 0o777)
                os.replace(staged, destination)
        except OSError as exc:
            raise _environment_error_from_os(exc, action="publish a staged file") from exc
        try:
            if mode == "create":
                staged.unlink()
            staged.parent.rmdir()
        except OSError:
            # Publication has succeeded; staging cleanup cannot undo it.
            pass

    async def read_text(
        self,
        path: str,
        *,
        line_offset: int = 0,
        line_limit: int = 200,
        max_line_length: int = 2_000,
        max_bytes: int | None = None,
        _confine_to_root: bool = False,
    ) -> FileTextResult:
        if line_offset < 0:
            raise EnvironmentError("line_offset must not be negative.", code="environment_request_invalid")
        if line_limit < 1:
            raise EnvironmentError("line_limit must be positive.", code="environment_request_invalid")
        if max_line_length < 1:
            raise EnvironmentError("max_line_length must be positive.", code="environment_request_invalid")
        if max_bytes is not None and max_bytes < 1:
            raise EnvironmentError("max_bytes must be positive.", code="environment_request_invalid")
        byte_limit = min(self._policy.max_value_bytes, max_bytes or self._policy.max_value_bytes)
        native = await asyncio.to_thread(self._resolve_file, path, "Path", confine_to_root=_confine_to_root)
        try:
            text, lines_read, has_more, truncated_lines = await asyncio.to_thread(
                _read_text_page,
                native,
                line_offset,
                line_limit,
                max_line_length,
                byte_limit,
            )
        except UnsupportedTextError as exc:
            raise EnvironmentError(str(exc), code="environment_unsupported") from exc
        except OSError as exc:
            raise _environment_error_from_os(exc, action="read a text file") from exc
        return FileTextResult(
            path=path,
            text=text,
            line_offset=line_offset,
            lines_read=lines_read,
            has_more=has_more,
            truncated_lines=truncated_lines,
        )

    async def read_bytes(
        self,
        path: str,
        *,
        offset: int = 0,
        length: int | None = None,
    ) -> bytes:
        if offset < 0 or (length is not None and length < 0):
            raise EnvironmentError("Invalid byte read range.", code="environment_request_invalid")
        native = await asyncio.to_thread(self._resolve_file, path, "Raw read source")
        try:
            size = (await asyncio.to_thread(native.stat)).st_size
        except OSError as exc:
            raise _environment_error_from_os(exc, action="inspect a raw read source") from exc
        selected_bytes = max(size - offset, 0)
        if length is not None:
            selected_bytes = min(selected_bytes, length)
        if selected_bytes > self._policy.max_value_bytes:
            raise EnvironmentError("Raw read exceeds value limit.", code="environment_too_large")
        read_length = None if length is None else min(length, self._policy.max_value_bytes + 1)
        try:
            data = await asyncio.to_thread(
                _read_bytes_at_most,
                native,
                offset,
                read_length,
                self._policy.max_value_bytes,
            )
        except OSError as exc:
            raise _environment_error_from_os(exc, action="read a binary file") from exc
        if len(data) > self._policy.max_value_bytes:
            raise EnvironmentError("Raw read exceeds value limit.", code="environment_too_large")
        return data

    async def read_bytes_stream(
        self,
        path: str,
        *,
        chunk_size: int = 65_536,
    ) -> AsyncIterator[bytes]:
        if chunk_size < 1:
            raise EnvironmentError("chunk_size must be positive.", code="environment_request_invalid")
        effective_chunk_size = min(chunk_size, self._policy.max_value_bytes)
        native = await asyncio.to_thread(self._resolve_file, path, "Raw read source")
        try:
            file = await asyncio.to_thread(_open_read_stream, native)
        except OSError as exc:
            raise _environment_error_from_os(exc, action="open a binary file") from exc
        try:
            while True:
                try:
                    chunk = await asyncio.to_thread(file.read, effective_chunk_size)
                except OSError as exc:
                    raise _environment_error_from_os(exc, action="read a binary file") from exc
                if not chunk:
                    break
                yield chunk
        finally:
            try:
                await asyncio.to_thread(file.close)
            except OSError:
                pass

    async def write_bytes_stream(
        self,
        path: str,
        stream: AsyncIterable[bytes],
        *,
        mode: FileWriteMode,
    ) -> FileWriteResult:
        async with self._open_writer(
            path,
            mode=mode,
            validate_text_append=False,
        ) as writer:
            async for chunk in stream:
                await writer.write(chunk)
            return await writer.commit()

    async def write_text(
        self,
        path: str,
        text: str,
        *,
        mode: FileWriteMode,
    ) -> FileWriteResult:
        if "\x00" in text:
            raise EnvironmentError("Text contains NUL.", code="environment_unsupported")
        data = text.encode("utf-8")
        if len(data) > self._policy.max_value_bytes:
            raise EnvironmentError("Text write exceeds configured limit.", code="environment_too_large")
        async with self._open_writer(
            path,
            mode=mode,
            validate_text_append=True,
        ) as writer:
            await writer.write(data)
            return await writer.commit()

    async def patch_text(
        self,
        path: str,
        patch: str,
    ) -> FilePatchResult:
        native = await asyncio.to_thread(self._resolve_file, path, "Patch source")
        try:
            data = await asyncio.to_thread(
                _read_bytes_at_most,
                native,
                0,
                self._policy.max_value_bytes + 1,
                self._policy.max_value_bytes + 1,
            )
        except OSError as exc:
            raise _environment_error_from_os(exc, action="read a patch source") from exc
        if len(data) > self._policy.max_value_bytes:
            raise EnvironmentError("Patch source exceeds configured limit.", code="environment_too_large")
        if b"\x00" in data:
            raise EnvironmentError("Patch source contains NUL.", code="environment_unsupported")
        try:
            source = data.decode("utf-8", errors="strict")
        except UnicodeDecodeError as exc:
            raise EnvironmentError(
                "Patch source is not valid UTF-8.",
                code="environment_unsupported",
            ) from exc
        updated, count = apply_unified_diff(
            source,
            patch,
            max_result_bytes=self._policy.max_value_bytes,
        )
        result = await self.write_text(path, updated, mode="replace")
        return FilePatchResult(
            path=path,
            hunks_applied=count,
            receipt=result.receipt,
        )

    async def stat(self, path: str) -> FileMetadata:
        return await asyncio.to_thread(self._stat_path, path)

    def _stat_path(self, path: str) -> FileMetadata:
        native = self._resolve(path, follow_final=False)
        return self._metadata_for_native(native, path)

    def _metadata_for_native(self, native: Path, logical_path: str) -> FileMetadata:
        try:
            metadata = native.lstat()
        except OSError as exc:
            raise _environment_error_from_os(exc, action="inspect file metadata") from exc
        mode = metadata.st_mode
        if _is_link(native):
            kind: FileKind = "symlink"
        elif stat_module.S_ISREG(mode):
            kind = "file"
        elif stat_module.S_ISDIR(mode):
            kind = "directory"
        else:
            kind = "other"
        return FileMetadata(
            path=logical_path,
            kind=kind,
            size=metadata.st_size if kind == "file" else None,
            writable=self._is_writable_target(native),
            revision=_regular_file_revision(metadata) if kind == "file" else None,
        )

    async def list(
        self,
        path: str,
        *,
        offset: int = 0,
        max_results: int,
        include_hidden: bool = False,
    ) -> FileEntriesResult:
        if offset < 0 or max_results <= 0:
            raise EnvironmentError("Invalid list range.", code="environment_request_invalid")
        return await asyncio.to_thread(
            self._list_page,
            path,
            offset,
            max_results,
            include_hidden,
        )

    def _list_page(
        self,
        path: str,
        offset: int,
        max_results: int,
        include_hidden: bool,
    ) -> FileEntriesResult:
        native = self._resolve_directory(path, "List path")
        try:
            children = sorted(native.iterdir(), key=lambda item: item.name)
        except OSError as exc:
            raise _environment_error_from_os(exc, action="enumerate a directory") from exc
        if not include_hidden:
            children = [item for item in children if not item.name.startswith(".")]
        selected = children[offset : offset + max_results]
        entries = tuple(self._metadata_for_native(item, self._logical(item)) for item in selected)
        return FileEntriesResult(
            entries=entries,
            offset=offset,
            has_more=offset + len(selected) < len(children),
        )

    async def query(self, request: FileQueryRequest) -> FileEntriesResult:
        return await asyncio.to_thread(self._query_page, request)

    def _query_page(self, request: FileQueryRequest) -> FileEntriesResult:
        root = self._resolve_directory(request.root, "Query root", field="root")
        selected, has_more = _collect_query_slice(
            root,
            self._root,
            request.pattern,
            request.recursive,
            request.include_hidden,
            request.ignore_mode,
            request.kinds,
            request.offset,
            request.max_results,
        )
        entries = tuple(self._metadata_for_native(item, self._logical(item)) for item in selected)
        return FileEntriesResult(entries=entries, offset=request.offset, has_more=has_more)

    async def search_text(self, request: FileTextSearchRequest) -> FileTextSearchResult:
        return await asyncio.to_thread(self._search_page, request)

    def _search_page(self, request: FileTextSearchRequest) -> FileTextSearchResult:
        root = self._resolve(request.root)
        try:
            mode = root.stat().st_mode
        except OSError as exc:
            raise _environment_error_from_os(exc, action="inspect the search root") from exc
        single_file = stat_module.S_ISREG(mode)
        if not single_file and not stat_module.S_ISDIR(mode):
            raise EnvironmentError(
                "Search root is not a regular file or directory.",
                code="environment_request_invalid",
                details={
                    "field": "root",
                    "reason": "not_searchable",
                    "hint": "Select a regular file or directory; special files cannot be searched.",
                },
            )
        try:
            include = PathPattern(request.include, "include")
            regex = content_pattern(request.pattern, request.regex, request.case_sensitive)
        except PatternError as exc:
            raise EnvironmentError(str(exc), code="environment_request_invalid", details=exc.details) from exc
        needle = request.pattern

        matches: list[FileTextMatch] = []
        seen = 0
        files_scanned = 0
        paths = (
            iter((root,))
            if single_file
            else _iter_native_paths(
                root,
                recursive=True,
                include_hidden=request.include_hidden,
                ignore_mode=request.ignore_mode,
                ignore_root=self._root,
            )
        )
        for native in paths:
            relative = PurePosixPath(request.root).name if single_file else native.relative_to(root).as_posix()
            if not include.matches(relative):
                continue
            metadata = _regular_search_file_metadata(native)
            if metadata is None or metadata.st_size > request.max_file_bytes:
                continue
            try:
                if single_file:
                    check_local_file_read(native)
                elif is_protected_local_file(native):
                    continue
            except OSError as exc:
                if single_file:
                    raise _environment_error_from_os(exc, action="search a file") from exc
                continue
            if request.max_files is not None and files_scanned >= request.max_files:
                raise EnvironmentError(
                    "Text search exceeded the eligible file limit.",
                    code="environment_too_large",
                )
            files_scanned += 1
            per_file_limit = request.max_matches_per_file
            remaining = request.max_matches - len(matches) + 1
            try:
                scanned = search_text_file(
                    native,
                    needle,
                    regex,
                    request.case_sensitive,
                    max(request.offset - seen, 0),
                    remaining,
                    per_file_limit,
                    request.context_lines,
                    request.max_line_length,
                    min(self._policy.max_value_bytes, request.max_file_bytes),
                    request.max_file_bytes,
                )
            except OverflowError as exc:
                raise EnvironmentError(str(exc), code="environment_too_large") from exc
            except OSError as exc:
                if single_file:
                    raise _environment_error_from_os(exc, action="search a file") from exc
                continue
            if scanned is None:
                continue
            file_matches, file_match_count = scanned
            seen += file_match_count
            matches.extend(
                FileTextMatch(
                    path=request.root if single_file else self._logical(native),
                    line=line_number,
                    text=text,
                    text_truncated=truncated,
                    context=context,
                    context_start_line=context_start_line,
                )
                for line_number, text, truncated, context, context_start_line in file_matches
            )
            if len(matches) > request.max_matches:
                return FileTextSearchResult(
                    matches=tuple(matches[: request.max_matches]),
                    offset=request.offset,
                    has_more=True,
                )
        return FileTextSearchResult(matches=tuple(matches), offset=request.offset, has_more=False)

    async def mkdir(self, path: str, *, parents: bool = False, exist_ok: bool = False) -> FileMutationResult:
        try:
            await asyncio.to_thread(self._mkdir_native, path, parents=parents, exist_ok=exist_ok)
        except OSError as exc:
            raise _environment_error_from_os(exc, action="create a directory") from exc
        return FileMutationResult(path=path, receipt=self._receipt())

    def _mkdir_native(self, path: str, *, parents: bool, exist_ok: bool) -> None:
        if self._host_paths:
            self._require_open()
            native = self._lexical(path, host_paths=True)
            if exist_ok and os.path.isdir(path):
                return
            if self._directory_reference(path):
                raise EnvironmentError("Select a named directory to create.", code="environment_request_invalid")
            # Path.mkdir owns creation of missing parents. Resolving them up front
            # could collapse a missing component followed by .. to a different path.
        else:
            native = self._resolve(path, follow_final=False, require_exists=False)
            # Ensuring the existing root is a no-op, not root creation.
            if native == self._root and exist_ok and native.is_dir():
                return
        self._require_writable(native)
        native.mkdir(parents=parents, exist_ok=exist_ok)

    async def move(
        self,
        source: str,
        destination: str,
        *,
        replace: bool = False,
    ) -> FileMutationResult:
        try:
            await asyncio.to_thread(self._move_native, source, destination, replace)
        except OSError as exc:
            raise _environment_error_from_os(exc, action="move a file") from exc
        return FileMutationResult(path=destination, receipt=self._receipt())

    def _move_native(self, source: str, destination: str, replace: bool) -> None:
        source_native = self._resolve_mutation(source, require_exists=True)
        destination_native = self._resolve_mutation(destination)
        self._require_writable(source_native)
        self._require_writable(destination_native)
        source_metadata = source_native.lstat()
        source_is_directory = stat_module.S_ISDIR(source_metadata.st_mode) and not _is_link(source_native)
        destination_requires_directory = self._requires_directory(destination)
        if not source_is_directory and (self._requires_directory(source) or destination_requires_directory):
            raise self._terminal_separator_error()
        if source_is_directory:
            self._require_mutable_directory(source_metadata)
        if str(source_native) == str(destination_native):
            return
        if os.name == "nt" and source_native == destination_native:
            # Let the OS compare directory entries, including case-sensitive Windows directories.
            try:
                case_only = os.path.samestat(source_metadata, destination_native.lstat())
            except FileNotFoundError:
                case_only = False
            if case_only:
                _rename_no_replace(source_native, destination_native)
                return
        destination_metadata = None
        if destination_requires_directory or replace:
            try:
                destination_metadata = destination_native.lstat()
            except FileNotFoundError:
                pass
        if (
            destination_requires_directory
            and destination_metadata is not None
            and (not stat_module.S_ISDIR(destination_metadata.st_mode) or _is_link(destination_native))
        ):
            raise self._terminal_separator_error()
        if destination_native.exists() and not replace:
            raise EnvironmentError("Move destination exists.", code="environment_conflict")
        if _is_link(destination_native):
            raise EnvironmentError("Move destination link is denied.", code="environment_denied")
        if not replace:
            _rename_no_replace(source_native, destination_native)
            return
        if destination_metadata is not None:
            destination_is_directory = stat_module.S_ISDIR(destination_metadata.st_mode)
            if source_is_directory != destination_is_directory:
                raise EnvironmentError("Move source and destination kinds differ.", code="environment_request_invalid")
            if destination_is_directory:
                self._require_mutable_directory(destination_metadata)
        try:
            os.replace(source_native, destination_native)
        except OSError as exc:
            if not source_is_directory:
                raise
            if sys.platform == "win32":
                if destination_metadata is None or exc.errno not in {errno.EACCES, errno.EEXIST, errno.ENOTEMPTY}:
                    raise
                # Compare directory identities because alternate Windows names can
                # refer to an ancestor without sharing the same path spelling.
                for ancestor in (source_native, *source_native.parents):
                    if not self._host_paths and ancestor == self._root:
                        break
                    if os.path.samestat(ancestor.stat(), destination_metadata):
                        raise EnvironmentError(
                            "Move destination contains the source.", code="environment_request_invalid"
                        ) from exc
                # Windows has no directory exchange; replacement accepts the remove/rename gap.
                _remove_directory(destination_native, recursive=True)
                os.replace(source_native, destination_native)
                return
            if exc.errno not in {errno.ENOTEMPTY, errno.EEXIST}:
                raise
            _rename_atomic(source_native, destination_native, exchange=True)
            try:
                shutil.rmtree(source_native)
            except OSError as cleanup_error:
                raise EnvironmentError(
                    "Directory replacement published, but displaced source cleanup failed.",
                    code="environment_unknown_outcome",
                ) from cleanup_error

    async def remove(
        self,
        path: str,
        *,
        recursive: bool = False,
    ) -> FileMutationResult:
        try:
            await asyncio.to_thread(self._remove_native, path, recursive)
        except OSError as exc:
            raise _environment_error_from_os(exc, action="remove a file") from exc
        return FileMutationResult(path=path, receipt=self._receipt())

    def _remove_native(self, path: str, recursive: bool) -> None:
        native = self._resolve_mutation(path, require_exists=True)
        self._require_writable(native)
        metadata = native.lstat()
        is_link = _is_link(native)
        if self._requires_directory(path) and (is_link or not stat_module.S_ISDIR(metadata.st_mode)):
            raise self._terminal_separator_error()
        if is_link:
            if native.is_junction():
                native.rmdir()
            else:
                native.unlink()
        elif stat_module.S_ISREG(metadata.st_mode):
            native.unlink()
        elif stat_module.S_ISDIR(metadata.st_mode):
            self._require_mutable_directory(metadata)
            _remove_directory(native, recursive=recursive)
        else:
            raise EnvironmentError("Unsupported file kind.", code="environment_unsupported")

    @asynccontextmanager
    async def _open_writer(
        self,
        path: str,
        *,
        mode: FileWriteMode,
        validate_text_append: bool,
    ) -> AsyncGenerator[_LocalWriter]:
        if self._requires_directory(path):
            raise EnvironmentError(
                "A file write path cannot end in a directory separator.", code="environment_request_invalid"
            )
        native = await asyncio.to_thread(self._resolve_mutation, path)
        self._require_writable(native)
        await asyncio.to_thread(self._validate_writer_destination, native)
        writer = _LocalWriter(
            self,
            path,
            native,
            mode,
            validate_text_append=validate_text_append,
        )
        try:
            await writer.open()
            yield writer
        finally:
            if not writer._committed:
                active_error = sys.exception()
                try:
                    await writer.abort()
                except BaseException as cleanup_error:
                    if active_error is None:
                        raise
                    active_error.add_note(f"Staged file cleanup also failed: {cleanup_error!r}")

    async def copy(
        self,
        source: str,
        destination: str,
        *,
        replace: bool = False,
    ) -> FileCopyResult:
        async with closing_stream(self.read_bytes_stream(source)) as stream:
            result = await self.write_bytes_stream(destination, stream, mode="upsert" if replace else "create")
        return FileCopyResult(
            path=destination,
            bytes_copied=result.bytes_written,
            receipt=result.receipt,
        )


def _open_read_stream(path: Path) -> BinaryIO:
    check_local_file_read(path)
    return path.open("rb")


def _read_bytes_at_most(
    path: Path,
    offset: int,
    length: int | None,
    max_bytes: int,
) -> bytes:
    with _open_read_stream(path) as file:
        file.seek(offset)
        return file.read(max_bytes + 1 if length is None else length)


def _read_text_page(
    path: Path,
    line_offset: int,
    line_limit: int,
    max_line_length: int,
    max_bytes: int,
) -> tuple[str, int, bool, tuple[int, ...]]:
    with _open_read_stream(path) as file:
        return read_text_stream(file, line_offset, line_limit, max_line_length, max_bytes)


def _rename_no_replace(source: Path, destination: Path) -> None:
    """Publish one native entry without overwriting a concurrent destination."""
    if sys.platform == "win32":
        os.rename(source, destination)
        return
    _rename_atomic(source, destination, exchange=False)


def _rename_atomic(source: Path, destination: Path, *, exchange: bool) -> None:
    """Use the platform's no-replace or exchange publication primitive."""
    if sys.platform not in {"linux", "darwin"}:
        raise EnvironmentError("Atomic directory move is unavailable.", code="environment_unsupported")

    library = ctypes.CDLL(None, use_errno=True)
    name = "renamex_np" if sys.platform == "darwin" else "renameat2"
    rename = getattr(library, name, None)
    if rename is None:
        raise EnvironmentError("Atomic directory move is unavailable.", code="environment_unsupported")
    rename.restype = ctypes.c_int
    if sys.platform == "darwin":
        rename.argtypes = [ctypes.c_char_p, ctypes.c_char_p, ctypes.c_uint]
        result = rename(os.fsencode(source), os.fsencode(destination), 2 if exchange else 4)  # SWAP / EXCL
    else:
        rename.argtypes = [ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint]
        result = rename(-100, os.fsencode(source), -100, os.fsencode(destination), 2 if exchange else 1)
    if result != 0:
        number = ctypes.get_errno()
        if number in {errno.ENOSYS, errno.EINVAL, errno.ENOTSUP, errno.EOPNOTSUPP, errno.EXDEV}:
            raise EnvironmentError("Atomic directory move is unavailable.", code="environment_unsupported")
        raise OSError(number, os.strerror(number))


def _environment_error_from_os(exc: OSError, *, action: str) -> EnvironmentError:
    if isinstance(exc, FileNotFoundError):
        code = "environment_not_found"
    elif isinstance(exc, FileExistsError):
        code = "environment_conflict"
    elif isinstance(exc, PermissionError):
        code = "environment_denied"
    elif isinstance(exc, NotADirectoryError | IsADirectoryError):
        code = "environment_request_invalid"
    else:
        code = "environment_provider_failure"
    return EnvironmentError(f"Direct Local could not {action}.", code=code)


def _iter_native_paths(
    root: Path,
    *,
    recursive: bool,
    include_hidden: bool,
    ignore_mode: str = "none",
    ignore_root: Path | None = None,
) -> Iterator[Path]:
    """Walk incrementally in deterministic order with optional nested git-ignore pruning."""

    def iterate(
        directory: Path,
        ignore_specs: tuple[tuple[Path, GitIgnoreSpec], ...],
    ) -> Iterator[Path]:
        active_specs = ignore_specs
        if ignore_mode == "git":
            spec = _load_git_ignore(directory / ".gitignore")
            if spec is not None:
                active_specs += ((directory, spec),)
        try:
            children = sorted(directory.iterdir(), key=lambda item: item.name)
        except OSError as exc:
            raise EnvironmentError(
                "File query could not enumerate a directory.", code="environment_provider_failure"
            ) from exc
        actions: list[tuple[str, Path, bool]] = []
        for child in children:
            relative = child.relative_to(root)
            if not include_hidden and any(part.startswith(".") for part in relative.parts):
                continue
            try:
                is_directory = not _is_link(child) and child.is_dir()
            except OSError:
                continue
            if ignore_mode == "git" and _is_git_ignored(child, is_directory, active_specs):
                continue
            actions.append((child.name, child, False))
            if recursive and is_directory:
                actions.append((child.name + "/", child, True))
        # Descending at name + '/' keeps a.txt before a/x.txt without collecting
        # the complete tree or losing the directory entry's own earlier position.
        for _, child, descend in sorted(actions):
            if descend:
                yield from iterate(child, active_specs)
            else:
                yield child

    initial_specs: tuple[tuple[Path, GitIgnoreSpec], ...] = ()
    if ignore_mode == "git" and ignore_root is not None:
        try:
            relative_root = root.relative_to(ignore_root)
        except ValueError:
            relative_root = None
        if relative_root is not None:
            directory = ignore_root
            for part in relative_root.parts:
                if directory == root:
                    break
                spec = _load_git_ignore(directory / ".gitignore")
                if spec is not None:
                    initial_specs += ((directory, spec),)
                directory /= part
    return iterate(root, initial_specs)


def _load_git_ignore(path: Path) -> GitIgnoreSpec | None:
    limit = 1024 * 1024
    try:
        metadata = path.lstat()
        if not stat_module.S_ISREG(metadata.st_mode) or is_protected_local_file(path):
            return None
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0)
        with os.fdopen(os.open(path, flags), "rb") as file:
            if not os.path.samestat(metadata, os.fstat(file.fileno())):
                return None
            data = file.read(limit + 1)
        if len(data) > limit:
            return None
        patterns: list[GitIgnoreSpecPattern] = []
        invalid_count = 0
        invalid_lines: list[int] = []
        for line_number, line in enumerate(StringIO(data.decode("utf-8", errors="replace"), newline=None), start=1):
            try:
                patterns.append(GitIgnoreSpecPattern(line))
            except GitIgnorePatternError:
                # Ignore only the rejected rule, not valid rules before or after it.
                invalid_count += 1
                if len(invalid_lines) < 10:
                    invalid_lines.append(line_number)
        if invalid_count:
            get_logger(__name__).warning(
                "gitignore_invalid_pattern",
                extra={
                    "path": str(path),
                    "invalid_count": invalid_count,
                    "lines": invalid_lines,
                    "action": "Skipped invalid rules; remaining rules remain active.",
                },
            )
        return GitIgnoreSpec(patterns)
    except OSError:
        return None


def _is_git_ignored(
    path: Path,
    is_directory: bool,
    specs: tuple[tuple[Path, GitIgnoreSpec], ...],
) -> bool:
    if ".git" in path.parts:
        return True
    ignored = False
    for base, spec in specs:
        try:
            local = path.relative_to(base)
        except ValueError:
            continue
        candidate = local.as_posix() + ("/" if is_directory else "")
        result = spec.check_file(candidate)
        if result.include is not None:
            ignored = result.include
    return ignored


def _collect_query_slice(
    root: Path,
    ignore_root: Path,
    pattern: str,
    recursive: bool,
    include_hidden: bool,
    ignore_mode: str,
    kinds: frozenset[FileKind] | None,
    offset: int,
    limit: int,
) -> tuple[list[Path], bool]:
    """Walk in deterministic path order while retaining only the requested slice and lookahead."""

    try:
        matcher = PathPattern(pattern)
    except PatternError as exc:
        raise EnvironmentError(str(exc), code="environment_request_invalid", details=exc.details) from exc
    selected: list[Path] = []
    matched = 0
    for item in _iter_native_paths(
        root,
        recursive=recursive,
        include_hidden=include_hidden,
        ignore_mode=ignore_mode,
        ignore_root=ignore_root,
    ):
        relative = item.relative_to(root).as_posix()
        if not matcher.matches(relative):
            continue
        kind = _native_kind(item)
        if kinds and kind not in kinds:
            continue
        if matched < offset:
            matched += 1
            continue
        if len(selected) == limit:
            return selected, True
        selected.append(item)
        matched += 1
    return selected, False


def _is_link(path: Path) -> bool:
    return path.is_symlink() or path.is_junction()


def _remove_directory(path: Path, *, recursive: bool) -> None:
    if recursive and not path.is_junction():
        shutil.rmtree(path)
    else:
        path.rmdir()


def _native_kind(path: Path) -> str:
    if _is_link(path):
        return "symlink"
    if path.is_file():
        return "file"
    if path.is_dir():
        return "directory"
    return "other"


def _regular_file_revision(metadata: os.stat_result) -> str:
    return f"{metadata.st_dev}:{metadata.st_ino}:{metadata.st_size}:{metadata.st_mtime_ns}:{metadata.st_ctime_ns}"


def _regular_search_file_metadata(path: Path) -> os.stat_result | None:
    try:
        metadata = path.lstat()
    except FileNotFoundError:
        return None
    except OSError as exc:
        raise _environment_error_from_os(exc, action="inspect a search candidate") from exc
    return metadata if stat_module.S_ISREG(metadata.st_mode) else None
