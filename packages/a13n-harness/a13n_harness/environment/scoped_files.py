"""Guarded file operations within one captured mount scope."""

from __future__ import annotations

from collections.abc import AsyncGenerator, AsyncIterable, Callable, Sequence
from contextlib import AbstractAsyncContextManager, AsyncExitStack
from dataclasses import dataclass
from typing import Any

from a13n_harness.environment._streams import closing_stream
from a13n_harness.environment.archives import FileArchive
from a13n_harness.environment.batches import file_operation_action, validate_file_batch
from a13n_harness.environment.files import (
    FileBatchValue,
    FileCopyResult,
    FileDocument,
    FileDocumentRequest,
    FileDocumentText,
    FileEntriesResult,
    FileMetadata,
    FileMutationResult,
    FileOperation,
    FilePatchResult,
    FileQueryRequest,
    FileTextResult,
    FileTextSearchRequest,
    FileTextSearchResult,
    FileTreeRequest,
    FileTreeResult,
    FileWriteMode,
    FileWriteResult,
)
from a13n_harness.environment.models import EnvironmentAction, EnvironmentError
from a13n_harness.environment.mounts import EnvironmentPath
from a13n_harness.environment.providers import FileScopeSelection
from a13n_harness.environment.trees import encoded_path_prefix_bytes


@dataclass(frozen=True, slots=True)
class _PreparedFile:
    selected: EnvironmentPath
    backend: Any
    validate_result: Callable[[Any], None]
    preserve_parent_segments: bool = False


ResolvePath = Callable[[str], FileScopeSelection]
PrepareFile = Callable[
    [FileScopeSelection, EnvironmentAction],
    AbstractAsyncContextManager[_PreparedFile],
]


class ScopedFileOperator:
    def __init__(self, resolve: ResolvePath, prepare: PrepareFile) -> None:
        self._resolve = resolve
        self._prepare = prepare

    def select_files(self, path: str) -> FileScopeSelection:
        return self._resolve(path)

    async def resolve_write_path(self, path: str) -> str:
        """Use the live target's path syntax before creating a write's parent directories."""
        async with self._prepare(self._resolve(path), EnvironmentAction.FILE_WRITE_TEXT) as prepared:
            return prepared.selected.path

    async def discover_documents(self, request: FileDocumentRequest) -> AsyncGenerator[FileDocument]:
        selected = self._resolve(request.root)
        async with AsyncExitStack() as stack:
            for action in (EnvironmentAction.FILE_LIST, EnvironmentAction.FILE_STAT, EnvironmentAction.FILE_READ_TEXT):
                prepared = await stack.enter_async_context(self._prepare(selected, action))
            routed = request.model_copy(update={"root": prepared.selected.path})
            async with closing_stream(prepared.backend.discover_documents(routed)) as stream:
                async for document in stream:
                    if isinstance(document, FileDocumentText):
                        prepared.validate_result(document.info)
                        prepared.validate_result(document.prefix)
                    yield document

    async def list_tree(self, request: FileTreeRequest) -> FileTreeResult:
        async with self._prepare(self._resolve(request.root), EnvironmentAction.FILE_LIST) as prepared:
            prefix_bytes = request.path_prefix_bytes
            if prefix_bytes is None:
                prefix_bytes = encoded_path_prefix_bytes(prepared.selected.path)
            routed = request.model_copy(update={"root": prepared.selected.path, "path_prefix_bytes": prefix_bytes})
            result = await prepared.backend.list_tree(routed)
            prepared.validate_result(result)
            return result

    async def batch(self, operations: Sequence[FileOperation]) -> tuple[FileBatchValue, ...]:
        validate_file_batch(operations)
        if not operations:
            return ()
        selections = [self._resolve(item.path) for item in operations]
        async with AsyncExitStack() as stack:
            prepared = [
                await stack.enter_async_context(self._prepare(selected, file_operation_action(item)))
                for selected, item in zip(selections, operations, strict=True)
            ]
            routed = [
                item.model_copy(update={"path": route.selected.path})
                for item, route in zip(operations, prepared, strict=True)
            ]
            results = await prepared[0].backend.batch(routed)
            if len(results) != len(operations):
                raise EnvironmentError("Invalid file batch response.", code="environment_provider_failure")
            for route, result in zip(prepared, results, strict=True):
                if result is not None:
                    route.validate_result(result)
            return tuple(results)

    async def write_archive(self, path: str, archive: FileArchive) -> FileMutationResult:
        selected = self._resolve(path)
        async with self._prepare(selected, EnvironmentAction.FILE_MKDIR):
            async with self._prepare(selected, EnvironmentAction.FILE_WRITE_BYTES) as prepared:
                result = await prepared.backend.write_archive(prepared.selected.path, archive)
                prepared.validate_result(result)
                return result

    async def read_text(self, path: str, *, _confine_to_root: bool = False, **kwargs: Any) -> FileTextResult:
        async with self._prepare(self._resolve(path), EnvironmentAction.FILE_READ_TEXT) as prepared:
            if _confine_to_root and prepared.preserve_parent_segments:
                kwargs["_confine_to_root"] = True
            result = await prepared.backend.read_text(prepared.selected.path, **kwargs)
            prepared.validate_result(result)
            return result

    async def read_bytes(
        self,
        path: str,
        *,
        offset: int = 0,
        length: int | None = None,
    ) -> bytes:
        async with self._prepare(self._resolve(path), EnvironmentAction.FILE_READ_BYTES) as prepared:
            return await prepared.backend.read_bytes(
                prepared.selected.path,
                offset=offset,
                length=length,
            )

    async def read_bytes_stream(
        self,
        path: str,
        *,
        chunk_size: int = 65_536,
    ) -> AsyncGenerator[bytes]:
        async with self._prepare(self._resolve(path), EnvironmentAction.FILE_READ_BYTES) as prepared:
            async with closing_stream(
                prepared.backend.read_bytes_stream(prepared.selected.path, chunk_size=chunk_size)
            ) as stream:
                async for chunk in stream:
                    yield chunk

    async def write_bytes_stream(
        self,
        path: str,
        stream: AsyncIterable[bytes],
        *,
        mode: FileWriteMode,
    ) -> FileWriteResult:
        async with self._prepare(self._resolve(path), EnvironmentAction.FILE_WRITE_BYTES) as prepared:
            result = await prepared.backend.write_bytes_stream(
                prepared.selected.path,
                stream,
                mode=mode,
            )
            prepared.validate_result(result)
            return result

    async def write_text(
        self,
        path: str,
        text: str,
        *,
        mode: FileWriteMode,
    ) -> FileWriteResult:
        async with self._prepare(self._resolve(path), EnvironmentAction.FILE_WRITE_TEXT) as prepared:
            result = await prepared.backend.write_text(
                prepared.selected.path,
                text,
                mode=mode,
            )
            prepared.validate_result(result)
            return result

    async def patch_text(
        self,
        path: str,
        patch: str,
    ) -> FilePatchResult:
        async with self._prepare(self._resolve(path), EnvironmentAction.FILE_PATCH_TEXT) as prepared:
            result = await prepared.backend.patch_text(
                prepared.selected.path,
                patch,
            )
            prepared.validate_result(result)
            return result

    async def stat(self, path: str) -> FileMetadata:
        async with self._prepare(self._resolve(path), EnvironmentAction.FILE_STAT) as prepared:
            result = await prepared.backend.stat(prepared.selected.path)
            prepared.validate_result(result)
            return result

    async def list(self, path: str, **kwargs: Any) -> FileEntriesResult:
        async with self._prepare(self._resolve(path), EnvironmentAction.FILE_LIST) as prepared:
            result = await prepared.backend.list(prepared.selected.path, **kwargs)
            prepared.validate_result(result)
            return result

    async def query(self, request: FileQueryRequest) -> FileEntriesResult:
        async with self._prepare(self._resolve(request.root), EnvironmentAction.FILE_QUERY) as prepared:
            result = await prepared.backend.query(request.model_copy(update={"root": prepared.selected.path}))
            prepared.validate_result(result)
            return result

    async def search_text(self, request: FileTextSearchRequest) -> FileTextSearchResult:
        async with self._prepare(self._resolve(request.root), EnvironmentAction.FILE_SEARCH_TEXT) as prepared:
            result = await prepared.backend.search_text(request.model_copy(update={"root": prepared.selected.path}))
            prepared.validate_result(result)
            return result

    async def mkdir(self, path: str, **kwargs: Any) -> FileMutationResult:
        async with self._prepare(self._resolve(path), EnvironmentAction.FILE_MKDIR) as prepared:
            result = await prepared.backend.mkdir(prepared.selected.path, **kwargs)
            prepared.validate_result(result)
            return result

    async def move(
        self,
        source: str,
        destination: str,
        *,
        replace: bool = False,
    ) -> FileMutationResult:
        source_selected = self._resolve(source)
        destination_selected = self._resolve(destination)
        async with self._prepare(source_selected, EnvironmentAction.FILE_MOVE) as source_file:
            async with self._prepare(destination_selected, EnvironmentAction.FILE_MOVE) as destination_file:
                result = await source_file.backend.move(
                    source_file.selected.path,
                    destination_file.selected.path,
                    replace=replace,
                )
                destination_file.validate_result(result)
                return result

    async def remove(self, path: str, **kwargs: Any) -> FileMutationResult:
        async with self._prepare(self._resolve(path), EnvironmentAction.FILE_REMOVE) as prepared:
            result = await prepared.backend.remove(prepared.selected.path, **kwargs)
            prepared.validate_result(result)
            return result

    async def copy(
        self,
        source: str,
        destination: str,
        *,
        replace: bool = False,
    ) -> FileCopyResult:
        source_selection, destination_selection = self._resolve(source), self._resolve(destination)
        async with self._prepare(source_selection, EnvironmentAction.FILE_COPY_SOURCE) as src:
            async with self._prepare(destination_selection, EnvironmentAction.FILE_COPY_DESTINATION) as dst:
                return await copy_prepared(src, dst, replace=replace)


async def copy_prepared(
    source_file: _PreparedFile, destination_file: _PreparedFile, *, replace: bool
) -> FileCopyResult:
    if (
        source_file.selected.mount_id == destination_file.selected.mount_id
        and source_file.backend is destination_file.backend
    ):
        result = await source_file.backend.copy(
            source_file.selected.path,
            destination_file.selected.path,
            replace=replace,
        )
        destination_file.validate_result(result)
        return result

    async with closing_stream(source_file.backend.read_bytes_stream(source_file.selected.path)) as stream:
        written = await destination_file.backend.write_bytes_stream(
            destination_file.selected.path,
            stream,
            mode="upsert" if replace else "create",
        )
    destination_file.validate_result(written)
    result = FileCopyResult(
        path=destination_file.selected.path,
        bytes_copied=written.bytes_written,
        receipt=written.receipt,
    )
    destination_file.validate_result(result)
    return result
