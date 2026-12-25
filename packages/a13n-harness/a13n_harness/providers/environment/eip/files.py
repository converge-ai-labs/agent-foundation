from __future__ import annotations

import asyncio
from collections.abc import AsyncIterable, AsyncIterator, Sequence

from a13n_envd_client import EIPSession
from a13n_envd_client.eip import v1 as eip

from a13n_harness.environment.archives import FileArchive, extract_archive_files
from a13n_harness.environment.batches import apply_file_batch
from a13n_harness.environment.discovery import discover_documents as discover_from_operations
from a13n_harness.environment.files import (
    FileBatchValue,
    FileCopyResult,
    FileDocument,
    FileDocumentRequest,
    FileEntriesResult,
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
from a13n_harness.environment.models import EnvironmentError
from a13n_harness.environment.trees import encoded_path_prefix_bytes
from a13n_harness.environment.trees import list_tree as list_tree_from_operations
from a13n_harness.providers.environment.eip._common import (
    RESPONSE_ENVELOPE_RESERVE_BYTES,
    convert_receipt,
    invoke,
    new_context,
    raise_converted,
    session_client,
)
from a13n_harness.providers.environment.eip._discovery import discover_documents
from a13n_harness.providers.environment.eip.paths import from_eip_path, to_eip_path

_INLINE_TEXT_LIMIT = 1024 * 1024
_CONTROL_ENVELOPE_RESERVE = 4096


class EIPFileOperator:
    async def batch(self, operations: Sequence[FileOperation]) -> tuple[FileBatchValue, ...]:
        return await apply_file_batch(self, operations)

    async def write_archive(self, path: str, archive: FileArchive) -> FileMutationResult:
        return await extract_archive_files(self, path, archive)

    def __init__(
        self,
        *,
        session: EIPSession,
        environment_id: str,
        execution_id: str,
        generation: str,
        working_directory: str | None = None,
    ) -> None:
        self._session = session
        self._windows = session.descriptor.path_style == eip.PathStyle.WINDOWS
        self.working_directory = working_directory or from_eip_path(
            session.descriptor.working_directory, windows=self._windows
        )
        self._environment_id = environment_id
        self._execution_id = execution_id
        self._generation = generation

    @property
    def _client(self) -> eip.EIPClient:
        return session_client(self._session)

    def to_eip_path(self, path: str) -> eip.EIPPath:
        try:
            return eip.EIPPath(path=to_eip_path(path, cwd=self.working_directory, windows=self._windows))
        except ValueError:
            raise EnvironmentError("Environment path is invalid", code="environment_request_invalid") from None

    def from_eip_path(self, path: eip.EIPPath) -> str:
        return from_eip_path(path.path, windows=self._windows)

    async def list_tree(self, request: FileTreeRequest) -> FileTreeResult:
        if "file.tree" not in self._session.descriptor.available_methods:
            return await list_tree_from_operations(self, request)
        root = self.to_eip_path(request.root)
        prefix_bytes = request.path_prefix_bytes
        if prefix_bytes is None:
            prefix_bytes = encoded_path_prefix_bytes(self.from_eip_path(root))
        result = await invoke(
            self._client.file_tree(
                eip.FileTreeParams(
                    context=new_context(),
                    root=root,
                    max_depth=request.max_depth,
                    max_entries=request.max_entries,
                    max_directory_calls=request.max_directory_calls,
                    include_hidden=request.include_hidden,
                    metadata_byte_limit=request.max_bytes,
                    path_prefix_bytes=prefix_bytes,
                    result_byte_limit=max(1, self._session.max_response_bytes - RESPONSE_ENVELOPE_RESERVE_BYTES),
                )
            )
        )
        return FileTreeResult(
            entries=tuple(self._metadata(entry.info) for entry in result.entries),
            truncated=result.truncated,
            directory_calls=result.directory_calls,
        )

    def discover_documents(self, request: FileDocumentRequest) -> AsyncIterator[FileDocument]:
        if "file.discover_documents" not in self._session.descriptor.available_methods:
            return discover_from_operations(self, request)
        return discover_documents(self._session, request, self.to_eip_path(request.root), self._metadata)

    async def read_text(
        self,
        path: str,
        *,
        line_offset: int = 0,
        line_limit: int = 200,
        max_line_length: int = 2_000,
        max_bytes: int | None = None,
    ) -> FileTextResult:
        if max_bytes is not None and max_bytes < 1:
            raise EnvironmentError("max_bytes must be positive.", code="environment_request_invalid")
        result = await invoke(
            self._client.file_read_text(
                eip.FileReadTextParams(
                    context=new_context(),
                    path=self.to_eip_path(path),
                    line_offset=line_offset,
                    line_limit=line_limit,
                    max_line_length=max_line_length,
                    text_byte_limit=max_bytes,
                )
            )
        )
        return FileTextResult(
            path=self.from_eip_path(result.info.path),
            text=result.text,
            line_offset=result.line_offset,
            lines_read=result.lines_read,
            has_more=result.has_more,
            truncated_lines=result.truncated_lines,
        )

    async def read_bytes(
        self,
        path: str,
        *,
        offset: int = 0,
        length: int | None = None,
    ) -> bytes:
        try:
            self._require_transfer_method("file.open_reader")
            reader = self._session.open_reader(
                self.to_eip_path(path),
                byte_range=eip.FileByteRange(offset=offset, length=length),
            )
            async with reader:
                return b"".join([chunk async for chunk in reader])
        except asyncio.CancelledError:
            raise
        except BaseException as error:
            raise_converted(error)

    async def _read_bytes_stream(self, path: str, chunk_size: int) -> AsyncIterator[bytes]:
        del chunk_size
        try:
            self._require_transfer_method("file.open_reader")
            reader = self._session.open_reader(self.to_eip_path(path))
            async with reader:
                async for chunk in reader:
                    yield chunk
        except (asyncio.CancelledError, GeneratorExit):
            raise
        except BaseException as error:
            raise_converted(error)

    def read_bytes_stream(self, path: str, *, chunk_size: int = 65_536) -> AsyncIterator[bytes]:
        if chunk_size <= 0:
            raise ValueError("chunk_size must be positive")
        return self._read_bytes_stream(path, chunk_size)

    async def write_bytes_stream(
        self,
        path: str,
        stream: AsyncIterable[bytes],
        *,
        mode: FileWriteMode,
    ) -> FileWriteResult:
        try:
            self._require_transfer_method("file.open_writer")
            writer = self._session.open_writer(self.to_eip_path(path), mode=eip.FileWriteMode(mode))
            async with writer:
                async for chunk in stream:
                    await writer.write(chunk)
                result = await writer.commit()
        except asyncio.CancelledError:
            raise
        except BaseException as error:
            raise_converted(error)
        return FileWriteResult(
            path=self.from_eip_path(result.info.path),
            bytes_written=result.transferred_bytes,
            receipt=self._receipt(result.receipt),
        )

    def _require_transfer_method(self, method: str) -> None:
        if method not in self._session.descriptor.available_methods:
            raise EnvironmentError("EIP file transfer is not supported", code="environment_unsupported")

    async def write_text(
        self,
        path: str,
        text: str,
        *,
        mode: FileWriteMode,
    ) -> FileWriteResult:
        params = eip.FileWriteTextParams(
            context=new_context(), path=self.to_eip_path(path), mode=eip.FileWriteMode(mode), text=text
        )
        # Only file.write_text validates the existing prefix on append. Let the client
        # enforce its request ceiling rather than switching to binary append.
        if mode != "append" and "file.open_writer" in self._session.descriptor.available_methods:
            # Keep large edits off the control plane. Measure the serialized params for
            # small candidates so JSON escaping and UTF-8 both count against the limit.
            budget = min(_INLINE_TEXT_LIMIT, self._session.max_request_bytes) - _CONTROL_ENVELOPE_RESERVE
            try:
                use_stream = len(text) > budget or len(eip.encode_model(params)) > budget
                payload = text.encode("utf-8") if use_stream else None
            except UnicodeEncodeError as error:
                raise EnvironmentError("Text must be valid UTF-8", code="environment_request_invalid") from error
            if payload is not None:
                if "\0" in text:
                    raise EnvironmentError("Text must not contain NUL", code="environment_request_invalid")

                async def chunks() -> AsyncIterator[bytes]:
                    for start in range(0, len(payload), 65_536):
                        yield payload[start : start + 65_536]

                return await self.write_bytes_stream(path, chunks(), mode=mode)
        result = await invoke(self._client.file_write_text(params))
        return FileWriteResult(
            path=self.from_eip_path(result.info.path),
            bytes_written=result.bytes_written,
            receipt=self._receipt(result.receipt),
        )

    async def patch_text(self, path: str, patch: str) -> FilePatchResult:
        result = await invoke(
            self._client.file_patch_text(
                eip.FilePatchTextParams(
                    context=new_context(),
                    path=self.to_eip_path(path),
                    patch_format="unified_diff",
                    patch=patch,
                )
            )
        )
        return FilePatchResult(
            path=self.from_eip_path(result.info.path),
            hunks_applied=result.hunks_applied,
            receipt=self._receipt(result.receipt),
        )

    async def stat(self, path: str) -> FileMetadata:
        result = await invoke(
            self._client.file_stat(
                eip.FileStatParams(context=new_context(), path=self.to_eip_path(path), follow_symlinks=False)
            )
        )
        return self._metadata(result.info)

    async def list(
        self,
        path: str,
        *,
        offset: int = 0,
        max_results: int,
        include_hidden: bool = False,
    ) -> FileEntriesResult:
        result = await invoke(
            self._client.file_list(
                eip.FileListParams(
                    context=new_context(),
                    path=self.to_eip_path(path),
                    offset=offset,
                    max_results=max_results,
                    include_hidden=include_hidden,
                )
            )
        )
        return FileEntriesResult(
            entries=tuple(self._metadata(entry.info) for entry in result.entries),
            offset=result.offset,
            has_more=result.has_more,
        )

    async def query(self, request: FileQueryRequest) -> FileEntriesResult:
        result = await invoke(
            self._client.file_find(
                eip.FileFindParams(
                    context=new_context(),
                    root=self.to_eip_path(request.root),
                    pattern=request.pattern,
                    recursive=request.recursive,
                    include_hidden=request.include_hidden,
                    kinds=() if request.kinds is None else tuple(eip.FileKind(kind) for kind in sorted(request.kinds)),
                    respect_git_ignore=request.ignore_mode == "git",
                    offset=request.offset,
                    max_results=request.max_results,
                )
            )
        )
        return FileEntriesResult(
            entries=tuple(self._metadata(entry.info) for entry in result.entries),
            offset=result.offset,
            has_more=result.has_more,
        )

    async def search_text(self, request: FileTextSearchRequest) -> FileTextSearchResult:
        result = await invoke(
            self._client.file_search(
                eip.FileSearchParams(
                    context=new_context(),
                    root=self.to_eip_path(request.root),
                    query=request.pattern,
                    mode=eip.SearchMode.REGEX if request.regex else eip.SearchMode.LITERAL,
                    case_sensitive=request.case_sensitive,
                    include_hidden=request.include_hidden,
                    offset=request.offset,
                    max_results=request.max_matches,
                    max_line_length=request.max_line_length,
                    include_pattern=request.include,
                    respect_git_ignore=request.ignore_mode == "git",
                    context_lines=request.context_lines,
                    max_matches_per_file=request.max_matches_per_file,
                    max_files=request.max_files,
                    max_file_bytes=request.max_file_bytes,
                )
            )
        )
        return FileTextSearchResult(
            matches=tuple(
                FileTextMatch(
                    path=self.from_eip_path(match.path),
                    line=match.line_number,
                    text=match.preview,
                    text_truncated=match.preview_truncated,
                    context=match.context,
                    context_start_line=match.context_start_line,
                )
                for match in result.matches
            ),
            offset=result.offset,
            has_more=result.has_more,
        )

    async def mkdir(self, path: str, *, parents: bool = False, exist_ok: bool = False) -> FileMutationResult:
        result = await invoke(
            self._client.file_mkdir(
                eip.FileMkdirParams(
                    context=new_context(),
                    path=self.to_eip_path(path),
                    parents=parents,
                    exist_ok=exist_ok,
                )
            )
        )
        return FileMutationResult(path=self.from_eip_path(result.info.path), receipt=self._receipt(result.receipt))

    async def move(
        self,
        source: str,
        destination: str,
        *,
        replace: bool = False,
    ) -> FileMutationResult:
        result = await invoke(
            self._client.file_move(
                eip.FileMoveParams(
                    context=new_context(),
                    source=self.to_eip_path(source),
                    destination=self.to_eip_path(destination),
                    replace=replace,
                )
            )
        )
        return FileMutationResult(
            path=self.from_eip_path(result.destination.path),
            receipt=self._receipt(result.receipt),
        )

    async def remove(self, path: str, *, recursive: bool = False) -> FileMutationResult:
        target = await self.stat(path)
        result = await invoke(
            self._client.file_remove(
                eip.FileRemoveParams(
                    context=new_context(),
                    path=self.to_eip_path(path),
                    expected_kind=eip.FileKind(target.kind),
                    recursive=recursive,
                    max_entries=2**64 - 1,
                )
            )
        )
        return FileMutationResult(path=path, receipt=self._receipt(result.receipt))

    async def copy(
        self,
        source: str,
        destination: str,
        *,
        replace: bool = False,
    ) -> FileCopyResult:
        result = await invoke(
            self._client.file_copy(
                eip.FileCopyParams(
                    context=new_context(),
                    source=self.to_eip_path(source),
                    destination=self.to_eip_path(destination),
                    replace=replace,
                )
            )
        )
        return FileCopyResult(
            path=self.from_eip_path(result.destination.path),
            bytes_copied=result.bytes_copied,
            receipt=self._receipt(result.receipt),
        )

    def _metadata(self, info: eip.FileInfo) -> FileMetadata:
        return FileMetadata(
            path=self.from_eip_path(info.path),
            kind=info.kind.value,
            size=info.size_bytes,
            writable="file.write_text" in self._session.descriptor.available_methods,
        )

    def _receipt(self, receipt: eip.OperationReceipt):
        return convert_receipt(
            receipt,
            session=self._session,
            execution_id=self._execution_id,
            generation=self._generation,
        )
