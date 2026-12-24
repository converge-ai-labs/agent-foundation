"""Compound file-operation support shared by Environment-backed Toolsets."""

from __future__ import annotations

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager

from a13n_harness.environment.files import FileOperator
from a13n_harness.environment.models import EnvironmentError
from a13n_harness.environment.providers import FileScopeProvider, FileScopeSelection


class ScopedFileAccess:
    """Bind a call to one selection, or to the standalone operator's single workspace."""

    def __init__(self, files: FileOperator | None, scopes: FileScopeProvider | None) -> None:
        if files is None and scopes is None:
            raise ValueError("A file operator or file scope provider is required.")
        self._files = files
        self._scopes = scopes

    def select(self, path: str, alias: str | None) -> FileScopeSelection | None:
        if self._scopes is not None:
            return self._scopes.select_files(path, alias=alias)
        if alias not in {None, "workspace"}:
            raise EnvironmentError("Unknown workspace alias.", code="environment_selection_invalid")
        return None

    @asynccontextmanager
    async def scope(self, selection: FileScopeSelection | None) -> AsyncGenerator[FileOperator]:
        if selection is None:
            assert self._files is not None
            yield self._files
        else:
            assert self._scopes is not None
            async with self._scopes.open_files(selection) as files:
                yield files


def selected_alias(selection: FileScopeSelection | None) -> str:
    return selection.alias if selection is not None else "workspace"
