"""Compound file-operation support shared by Environment-backed Toolsets."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from contextvars import ContextVar

from a13n_harness.environment._mount_path import normalize_operation_path, operation_path_parent, parse_mount_path
from a13n_harness.environment.files import FileCopyResult, FileMutationResult, FileOperator
from a13n_harness.environment.models import EnvironmentError
from a13n_harness.environment.mounts import EnvironmentPath
from a13n_harness.environment.providers import FileScopeProvider, FileScopeSelection
from a13n_harness.environment.virtual_files import VirtualFileOperator


class ScopedFileAccess:
    """Keep compound execution on one selected file scope."""

    def __init__(
        self,
        files: FileOperator,
        scopes: FileScopeProvider | None,
    ) -> None:
        self._files = files
        self._scopes = scopes
        self._selection: ContextVar[tuple[FileScopeSelection, FileOperator] | None] = ContextVar(
            f"scoped_file_selection_{id(self)}",
            default=None,
        )

    async def move(
        self,
        source: str,
        destination: str,
        *,
        replace: bool,
        guard: Callable[[], None] | None = None,
    ) -> FileMutationResult:
        scopes = self._scopes
        if scopes is None:
            if guard is not None:
                guard()
            return await self._files.move(source, destination, replace=replace)
        source_selection = scopes.select_files(source)
        destination_selection = scopes.select_files(destination)
        if (
            source_selection.resolved_path.mount_id != destination_selection.resolved_path.mount_id
            or source_selection.observed_generation != destination_selection.observed_generation
        ):
            raise EnvironmentError(
                "Cross-mount move must be expressed as copy and separately authorized remove.",
                code="environment_unsupported",
            )
        if guard is not None:
            guard()
        async with scopes.open_files(source_selection) as files:
            return await files.move(source, destination, replace=replace)

    async def copy(
        self,
        source: str,
        destination: str,
        *,
        replace: bool,
        guard: Callable[[], None] | None = None,
    ) -> FileCopyResult:
        scopes = self._scopes
        if scopes is None:
            if guard is not None:
                guard()
            return await self._files.copy(source, destination, replace=replace)
        source_selection = scopes.select_files(source)
        destination_selection = scopes.select_files(destination)
        if guard is not None:
            guard()
        if isinstance(self._files, VirtualFileOperator):
            return await self._files._copy_resolved(
                source,
                destination,
                source_selected=source_selection,
                destination_selected=destination_selection,
                replace=replace,
            )
        same_mount = (
            source_selection.resolved_path.mount_id == destination_selection.resolved_path.mount_id
            and source_selection.observed_generation == destination_selection.observed_generation
        )
        if not same_mount:
            raise EnvironmentError(
                "Cross-mount copy requires a provider-neutral virtual file router.",
                code="environment_unsupported",
            )
        async with scopes.open_files(source_selection) as source_files:
            return await source_files.copy(source, destination, replace=replace)

    def resolved_path(self, path: str) -> EnvironmentPath | None:
        """Return the execution-local path, or project the current route outside a scope."""
        if self._scopes is None:
            return None
        scope = self._selection.get()
        if scope is not None and scope[0].logical_path == path:
            selection, files = scope
            if isinstance(files, VirtualFileOperator):
                selection = files.select_files(path)
        else:
            selection = self._scopes.select_files(path)
        resolved = selection.resolved_path
        return resolved if isinstance(resolved, EnvironmentPath) else None

    def has_mount_root_parent(self, path: str) -> bool:
        """Use the selected provider path, independent of aggregate root flavor or spelling."""
        scope = self._selection.get()
        if scope is None or scope[0].logical_path != path:
            return False
        selection, _ = scope
        resolved = self.resolved_path(path)
        if resolved is not None:
            parent = operation_path_parent(resolved.path)
            if parent == "/":
                return True
            if selection.mount_path is None:
                return parent != resolved.path and operation_path_parent(parent) == parent
        if selection.mount_path is None:
            return False
        logical_parent = operation_path_parent(normalize_operation_path(path))
        try:
            return parse_mount_path(logical_parent).suffix_below(parse_mount_path(selection.mount_path)) == ()
        except ValueError:
            return False

    @asynccontextmanager
    async def scope(self, path: str, *, selection: FileScopeSelection | None = None) -> AsyncGenerator[FileOperator]:
        if self._scopes is None:
            yield self._files
            return
        if selection is None:
            selection = self._scopes.select_files(path)
        async with self._scopes.open_files(selection) as files:
            token = self._selection.set((selection, files))
            try:
                yield files
            finally:
                self._selection.reset(token)


__all__ = ["ScopedFileAccess"]
