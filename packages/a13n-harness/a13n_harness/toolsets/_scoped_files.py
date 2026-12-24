"""Compound file-operation support shared by Environment-backed Toolsets."""

from __future__ import annotations

from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager
from contextvars import ContextVar

from a13n_harness.environment._mount_path import operation_path_parent
from a13n_harness.environment.files import FileCopyResult, FileMutationResult, FileOperator
from a13n_harness.environment.models import EnvironmentError
from a13n_harness.environment.mounts import EnvironmentPath
from a13n_harness.environment.providers import FileScopeProvider, FileScopeSelection


class ScopedFileAccess:
    """Keep compound execution on one selected file scope."""

    def __init__(
        self,
        files: FileOperator,
        scopes: FileScopeProvider | None,
    ) -> None:
        self._files = files
        self._scopes = scopes
        self._selection: ContextVar[FileScopeSelection | None] = ContextVar(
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
        return await scopes.copy_files(source_selection, destination_selection, replace=replace)

    def resolved_path(self, path: str) -> EnvironmentPath | None:
        """Return the execution-local path, or project the current route outside a scope."""
        if self._scopes is None:
            return None
        selection = self._selection.get()
        if selection is None or selection.logical_path != path:
            resolved = self._scopes.select_files(path).resolved_path
            return resolved if isinstance(resolved, EnvironmentPath) else None
        resolved = selection.resolved_path
        if isinstance(resolved, EnvironmentPath):
            return resolved
        # Activation can resolve a pending path, but the scope can't follow a new mount.
        try:
            current = self._scopes.select_files(path).resolved_path
        except EnvironmentError:
            return None
        return current if isinstance(current, EnvironmentPath) and current.mount_id == resolved.mount_id else None

    def has_mount_root_parent(self, path: str) -> bool:
        """Use the selected provider path, independent of aggregate root flavor or spelling."""
        selection = self._selection.get()
        if selection is None or selection.logical_path != path:
            return False
        resolved = self.resolved_path(path)
        if resolved is None:
            return False
        parent = operation_path_parent(resolved.path)
        return parent == "/" or (parent != resolved.path and operation_path_parent(parent) == parent)

    @asynccontextmanager
    async def scope(self, path: str, *, selection: FileScopeSelection | None = None) -> AsyncGenerator[FileOperator]:
        if self._scopes is None:
            yield self._files
            return
        if selection is None:
            selection = self._scopes.select_files(path)
        token = self._selection.set(selection)
        try:
            async with self._scopes.open_files(selection) as files:
                yield files
        finally:
            self._selection.reset(token)


__all__ = ["ScopedFileAccess"]
