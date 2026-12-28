"""Reusable model-facing file Toolset over the provider-neutral FileOperator."""

from __future__ import annotations

import asyncio
import fnmatch
import posixpath
from collections.abc import Awaitable, Callable, Iterable, Mapping, Sequence
from dataclasses import dataclass
from pathlib import PurePosixPath
from typing import Annotated, Any, Literal, cast

from pydantic import BaseModel, ConfigDict, Field, JsonValue
from pydantic_ai import RunContext, ToolReturn
from pydantic_ai.toolsets import FunctionToolset

from a13n_harness._json import redact_bearer_lines, redact_json
from a13n_harness.audio_input import AUDIO_OVERSIZE_GUIDANCE
from a13n_harness.context import AgentContext, SkillPath, ToolMetadataKey
from a13n_harness.environment._mount_path import is_path_within, operation_path_parent
from a13n_harness.environment._streams import read_bounded_bytes
from a13n_harness.environment.files import (
    FileMetadata,
    FileOperator,
    FileQueryRequest,
    FileTextResult,
    FileTextSearchRequest,
)
from a13n_harness.environment.models import EnvironmentAction, EnvironmentError
from a13n_harness.environment.mounts import EnvironmentPath
from a13n_harness.environment.providers import BoundEnvironment, DeferredFilePath, FileScopeProvider, FileScopeSelection
from a13n_harness.environment.scoped_files import ScopedFileOperator
from a13n_harness.events import FileChangeProjection, FilesystemChangedValue, emit_capability_event, emit_tool_event
from a13n_harness.filters.cold_start import COLD_START_RETENTION_METADATA_KEY
from a13n_harness.image_formats import raster_mime_for_extension
from a13n_harness.media_types import audio_mime_for_extension
from a13n_harness.tools.metadata import (
    HarnessTool,
    HarnessToolMetadata,
    ToolOutputPolicy,
)

from ._instructions import InstructionFunctionToolset, section, tool_guidance
from ._media import audio_source_byte_limit, dispatch_media
from ._results import ToolError, ToolFailure, environment_failure, environment_precheck_failure, tool_failure
from ._scoped_files import ScopedFileAccess, selected_alias
from .events import FileEditAppliedEvent
from .file_media import (
    MAX_MEDIA_UNDERSTANDING_BYTES,
    MediaUnderstandingProvider,
    MediaUnderstandingRequest,
    NativeInputMediaKind,
    media_source_byte_limit,
)
from .file_results import (
    FileCopyItem,
    FileCopyToolResult,
    FileDeleteResult,
    FileEditResult,
    FileGlobResult,
    FileGrepResult,
    FileListResult,
    FileMetadataProjection,
    FileMkdirResult,
    FileMoveResult,
    FileMutationItem,
    FilePathPairItem,
    FileViewResult,
    FileWriteResult,
)
from .output import (
    DEFAULT_TOOL_OUTPUT_CHARS,
    FINAL_TOOL_OUTPUT_HARD_CHARS,
    acknowledge_tool_output,
    continuation_disclosure,
    create_tool_output_disclosure,
    disclose_mapping_field,
    disclose_sequence_field,
    fit_text_fields_to_limit,
    tool_output_size,
)

_MAX_MODEL_TEXT_BYTES = 256 * 1024
_MAX_MODEL_TEXT_PAGE_BYTES = 4 * 1024 * 1024
_MAX_MODEL_EDIT_BYTES = 16 * 1024 * 1024
_MAX_MODEL_RESULTS = 1_000
_MAX_MODEL_VIEW_OUTPUT_BYTES = MAX_MEDIA_UNDERSTANDING_BYTES
_MAX_MODEL_TEXT_RULE_PAGE_BYTES = 16 * 1024 * 1024
_SKILL_MARKDOWN_LINE_LIMIT = 800
_SKILL_MARKDOWN_MAX_LINE_LENGTH = 20_000

_FILE_TOOL_ACTIONS = {
    "write": EnvironmentAction.FILE_WRITE_TEXT,
    # Empty-old-string edits can create a file without reading it.
    "edit": EnvironmentAction.FILE_WRITE_TEXT,
    "multi_edit": EnvironmentAction.FILE_WRITE_TEXT,
    "mkdir": EnvironmentAction.FILE_MKDIR,
    "move": EnvironmentAction.FILE_MOVE,
    "delete": EnvironmentAction.FILE_REMOVE,
    "ls": EnvironmentAction.FILE_LIST,
    "glob": EnvironmentAction.FILE_QUERY,
    "grep": EnvironmentAction.FILE_SEARCH_TEXT,
}


type _UnlimitedOrPositiveResults = Literal[-1] | Annotated[int, Field(gt=0, le=_MAX_MODEL_RESULTS)]


@dataclass(frozen=True, slots=True)
class FileViewRule:
    """One typed run-scoped widening rule for text file views."""

    roots: tuple[EnvironmentPath, ...]
    suffixes: tuple[str, ...]
    initial_line_limit: int | None = None
    max_line_length: int | None = None
    page_bytes: int | None = None
    semantic_output_chars: int | None = None

    def __post_init__(self) -> None:
        roots = tuple(self.roots)
        suffixes = tuple(suffix.casefold() for suffix in self.suffixes)
        if not roots or not all(isinstance(root, EnvironmentPath) for root in roots):
            raise ValueError("FileViewRule roots must contain resolved EnvironmentPath values")
        if not suffixes or any(not suffix.startswith(".") or "/" in suffix or "\x00" in suffix for suffix in suffixes):
            raise ValueError("FileViewRule suffixes must contain file suffixes beginning with '.'")
        for name in ("initial_line_limit", "max_line_length", "page_bytes", "semantic_output_chars"):
            value = getattr(self, name)
            if value is not None and (not isinstance(value, int) or isinstance(value, bool) or value <= 0):
                raise ValueError(f"FileViewRule {name} must be a positive integer")
        object.__setattr__(self, "roots", roots)
        object.__setattr__(self, "suffixes", suffixes)


FILE_VIEW_RULES = ToolMetadataKey("a13n.files.view-rules", FileViewRule)


@dataclass(frozen=True, slots=True)
class _FileViewProfile:
    preserve_on_cold_start: bool
    initial_line_limit: int
    max_line_length: int
    page_bytes: int
    semantic_output_chars: int


@dataclass(frozen=True, slots=True)
class _FileEditOutcome:
    path: str
    bytes_written: int
    before: str | None
    after: str

    @property
    def changed(self) -> bool:
        return self.before != self.after


_VIDEO_MEDIA_TYPES = {
    ".mp4": "video/mp4",
    ".webm": "video/webm",
    ".mov": "video/quicktime",
}


class FileTextEdit(BaseModel):
    """One exact replacement in a multi-edit call."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    old_string: str = Field(description="Text to replace (must match exactly, including whitespace and indentation)")
    new_string: str = Field(description="Replacement text")
    replace_all: bool = Field(default=False, description="Replace every occurrence instead of one unique match")


class FilePathPair(BaseModel):
    """One source and destination pair for a file mutation."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    src: str = Field(min_length=1, description="Logical source path")
    dst: str = Field(min_length=1, description="Logical destination path")


class FileCopyPair(FilePathPair):
    """Copy endpoints independently select the current default when omitted."""

    src_alias: str | None = None
    dst_alias: str | None = None


_FILES_GUIDANCE = tool_guidance(
    "files",
    section("files", "essential-rules"),
    section("files", "move", all_of=("move",)),
    section("files", "copy", all_of=("copy",)),
    section("files", "delete", all_of=("delete",)),
    *(
        section("files", name.replace("_", "-"), all_of=(name,), reference=True)
        for name in ("view", "write", "edit", "multi_edit", "ls", "glob", "grep")
    ),
)


class FileToolset:
    """Standard file-tool semantics reusable with any FileOperator implementation."""

    def __init__(
        self,
        files: FileOperator | None = None,
        *,
        execution_guard: Callable[[], None] | None = None,
        file_scopes: FileScopeProvider | None = None,
        media_understanding: (
            MediaUnderstandingProvider
            | Callable[[RunContext[AgentContext], NativeInputMediaKind], MediaUnderstandingProvider | None]
            | None
        ) = None,
    ) -> None:
        self._file_access = ScopedFileAccess(files, file_scopes)
        self._has_file_scopes = file_scopes is not None
        self._file_scopes = file_scopes
        self._execution_guard = execution_guard
        self._media_understanding = media_understanding
        self._mutation_lock = asyncio.Lock()

    @staticmethod
    def available_names(mount_actions: Sequence[frozenset[EnvironmentAction]]) -> frozenset[str]:
        """Expose tools with at least one valid branch; facades check actual arguments."""
        names = {
            name for name, action in _FILE_TOOL_ACTIONS.items() if any(action in actions for actions in mount_actions)
        }
        if any(
            EnvironmentAction.FILE_READ_TEXT in actions
            or {EnvironmentAction.FILE_STAT, EnvironmentAction.FILE_READ_BYTES} <= actions
            for actions in mount_actions
        ):
            names.add("view")
        if any(EnvironmentAction.FILE_COPY_SOURCE in actions for actions in mount_actions) and any(
            EnvironmentAction.FILE_COPY_DESTINATION in actions for actions in mount_actions
        ):
            names.add("copy")
        return frozenset(names)

    def get_toolset(
        self,
        *,
        shell_active: bool = False,
        include_mutations: bool = True,
        allowed_names: frozenset[str] | None = None,
    ) -> FunctionToolset[AgentContext]:
        tools = (
            self._tool(
                self.view,
                "filesystem.view",
                name="view",
                description=(
                    "Read bounded text or analyze common image, video, and audio files. "
                    "Uses configured media understanding when the active model lacks native media support."
                ),
                max_output_bytes=_MAX_MODEL_VIEW_OUTPUT_BYTES,
            ),
            self._tool(
                self.write,
                "filesystem.write",
                name="write",
                description="Write, overwrite, or append text to a file.",
            ),
            self._tool(
                self.edit,
                "filesystem.edit",
                name="edit",
                description="Perform one exact string replacement; an empty old_string creates a file.",
            ),
            self._tool(
                self.multi_edit,
                "filesystem.multi_edit",
                name="multi_edit",
                description="Apply multiple exact replacements to one file in sequence.",
            ),
            self._tool(
                self.mkdir,
                "filesystem.mkdir",
                name="mkdir",
                description="Create multiple directories in one bounded batch.",
            ),
            self._tool(
                self.move,
                "filesystem.move",
                name="move",
                description="Move files or directories using source and destination pairs.",
                superseded_by_tool_ids={"environment.shell_exec"} if shell_active else None,
            ),
            self._tool(
                self.copy,
                "filesystem.copy",
                name="copy",
                description="Copy files, including streaming copies across Environment mounts.",
                superseded_by_tool_ids={"environment.shell_exec"} if shell_active else None,
            ),
            self._tool(
                self.delete,
                "filesystem.remove",
                name="delete",
                description="Delete files or directories with explicit recursive and force controls.",
                superseded_by_tool_ids={"environment.shell_exec"} if shell_active else None,
            ),
            self._tool(
                self.ls,
                "filesystem.ls",
                name="ls",
                description="List one directory with bounded file metadata.",
            ),
            self._tool(
                self.glob,
                "filesystem.glob",
                name="glob",
                description="Find paths by glob pattern; bare patterns match recursively.",
            ),
            self._tool(
                self.grep,
                "filesystem.grep",
                name="grep",
                description="Search text file contents with a regular expression.",
            ),
        )
        if not include_mutations:
            tools = tuple(tool for tool in tools if tool.name in {"view", "ls", "glob", "grep"})
        if allowed_names is not None:
            tools = tuple(tool for tool in tools if tool.name in allowed_names)
        return InstructionFunctionToolset(
            tools=tools,
            id="a13n-file-tools",
            guidance=_FILES_GUIDANCE,
        )

    def _tool(
        self,
        function: Callable[..., object],
        tool_id: str,
        *,
        name: str,
        description: str,
        max_output_bytes: int = 4 * 1024 * 1024,
        superseded_by_tool_ids: set[str] | None = None,
    ) -> HarnessTool:
        return HarnessTool(
            function,
            harness_metadata=HarnessToolMetadata(
                tool_id=tool_id,
                output_policy=ToolOutputPolicy(
                    max_inline_bytes=256 * 1024,
                    max_output_bytes=max_output_bytes,
                    overflow="truncate",
                    redact=True,
                ),
                superseded_by_tool_ids=frozenset(superseded_by_tool_ids or ()),
            ),
            name=name,
            description=description,
        )

    async def _precheck_batch(
        self, targets: Iterable[tuple[str, str | None, EnvironmentAction]]
    ) -> list[FileScopeSelection | None]:
        # Freeze every endpoint before the first await, including both defaults on copy.
        scopes = self._file_scopes
        selected: list[FileScopeSelection | None] = []
        permissions = (
            {mount.name: mount.permission_ceiling.operations for mount in scopes.snapshot.mounts}
            if isinstance(scopes, BoundEnvironment)
            else None
        )
        for path, alias, action in targets:
            if not path:
                raise EnvironmentError("File path must not be empty.", code="environment_request_invalid")
            target = self._file_access.select(path, alias)
            if permissions is not None and action not in permissions[selected_alias(target)]:
                raise EnvironmentError("File operation is not permitted.", code="environment_denied")
            selected.append(target)
        # A lazy target may only reveal its path style after preparation.
        if scopes is not None:
            for i, target in enumerate(selected):
                if target is not None and isinstance(target.resolved_path, DeferredFilePath):
                    current = scopes.select_files(target.logical_path, alias=target.alias)
                    if current.resolved_path.mount_id != target.resolved_path.mount_id:
                        raise EnvironmentError("File scope selection is stale.", code="environment_stale_mount")
                    selected[i] = await scopes.resolve_files(target.logical_path, alias=target.alias)
        return selected

    async def view(
        self,
        ctx: RunContext[AgentContext],
        file_path: Annotated[
            str,
            Field(description="File path on the selected Environment mount."),
        ],
        line_offset: Annotated[int | None, Field(default=None, ge=0)] = None,
        line_limit: Annotated[int, Field(default=300, gt=0, le=_MAX_MODEL_RESULTS)] = 300,
        max_line_length: Annotated[int, Field(default=2_000, gt=0, le=_MAX_MODEL_TEXT_BYTES)] = 2_000,
        instructions: Annotated[
            str | None,
            Field(default=None, max_length=64 * 1024, description="Focused media analysis instructions"),
        ] = None,
        alias: str | None = None,
    ) -> FileViewResult:
        """Read bounded text or attach a common media file natively."""
        extension = posixpath.splitext(file_path)[1].casefold()
        if extension == ".pdf":
            return tool_failure(
                "document_conversion_required",
                "Convert the PDF before reading its text or page layout.",
                retry_hint="request_change",
                details={"tool": "pdf_convert"},
            )
        profile = _file_view_profile(ctx.deps, file_path, alias)
        retention_metadata = {COLD_START_RETENTION_METADATA_KEY: "preserve"} if profile.preserve_on_cold_start else None
        media_type = (
            raster_mime_for_extension(extension)
            or audio_mime_for_extension(extension)
            or _VIDEO_MEDIA_TYPES.get(extension)
        )
        if media_type is not None:
            kind = cast(NativeInputMediaKind, media_type.split("/", maxsplit=1)[0])
            maximum = audio_source_byte_limit(ctx, media_type) if kind == "audio" else media_source_byte_limit(kind)
            try:
                selection = self._file_access.select(file_path, alias)
                async with self._file_access.scope(selection) as files:
                    self._guard_execution()
                    metadata = await files.stat(file_path)
                    resolved = files.select_files(file_path) if isinstance(files, ScopedFileOperator) else selection
                    host_symlink = (
                        metadata.kind == "symlink" and resolved is not None and resolved.preserve_parent_segments
                    )
                    if metadata.kind != "file" and not host_symlink:
                        raise EnvironmentError(
                            "Media view source is not a file.",
                            code="environment_request_invalid",
                        )
                    if not host_symlink and metadata.size is not None and metadata.size > maximum:
                        raise EnvironmentError(
                            "Media file exceeds the model view limit.",
                            code="environment_too_large",
                        )
                    self._guard_unscoped_step()
                    data = await read_bounded_bytes(files, file_path, maximum)
                    if data is None:
                        raise EnvironmentError(
                            "Media file exceeds the model view limit.",
                            code="environment_too_large",
                        )
                    source = resolved.require_resolved_path() if resolved is not None else None
            except EnvironmentError as exc:
                if kind == "audio" and exc.code == "environment_too_large":
                    return tool_failure(
                        exc.code,
                        f"Audio exceeds the view limit of {maximum:,} source bytes. {AUDIO_OVERSIZE_GUIDANCE}",
                        retry_hint="request_change",
                    )
                return _environment_error_result(exc)

            media = await dispatch_media(
                ctx,
                MediaUnderstandingRequest(
                    kind=kind,
                    media_type=media_type,
                    source=source,
                    source_name=file_path,
                    source_bytes=data,
                    instructions=instructions,
                ),
                resolve=self._resolve_media_understanding,
                tool_id="filesystem.view",
                usage_source="files.media_understanding",
                metadata=retention_metadata,
            )

            if isinstance(media, ToolReturn):
                media.return_value = {
                    "ok": True,
                    "alias": selected_alias(selection),
                    "file_path": metadata.path,
                    "content": media.return_value,
                }
            return media

        effective_line_limit = line_limit
        if line_offset in {None, 0}:
            effective_line_limit = max(effective_line_limit, profile.initial_line_limit)
        effective_max_line_length = max(max_line_length, profile.max_line_length)

        async def disclose(value: Mapping[str, JsonValue]) -> Mapping[str, JsonValue]:
            return await _disclose_line_preserving_file_page(
                ctx.deps,
                value,
                limit=profile.semantic_output_chars,
            )

        viewed = await self._execute(
            file_path,
            alias,
            lambda files: self._read_text_page(
                files,
                file_path,
                line_offset=line_offset or 0,
                line_limit=effective_line_limit,
                max_line_length=effective_max_line_length,
                page_bytes=profile.page_bytes,
            ),
            lambda result: {
                "file_path": result.path,
                "content": result.text,
                "line_offset": result.line_offset,
                "lines_read": result.lines_read,
                "has_more": result.has_more,
                "truncated_lines": list(result.truncated_lines),
            },
            disclose=disclose,
        )
        if viewed.get("ok") is True and retention_metadata is not None:
            return ToolReturn(return_value=viewed, metadata=retention_metadata)
        return viewed

    async def _read_text_page(
        self,
        files: FileOperator,
        path: str,
        *,
        line_offset: int,
        line_limit: int,
        max_line_length: int,
        page_bytes: int,
    ) -> FileTextResult:
        # Bound each provider call without turning worst-case line width into
        # the total row limit. Short lines can fill the requested page.
        lines: list[str] = []
        truncated_lines: list[int] = []
        remaining_bytes = page_bytes
        has_more = True
        result_path = path
        while len(lines) < line_limit and remaining_bytes > 0 and has_more:
            self._guard_unscoped_step()
            batch = await files.read_text(
                path,
                line_offset=line_offset + len(lines),
                line_limit=min(line_limit - len(lines), max(1, remaining_bytes // (4 * max_line_length + 1))),
                max_line_length=max_line_length,
            )
            result_path = batch.path
            has_more = batch.has_more
            if batch.lines_read == 0:
                break
            for line in _lf_lines(batch.text) or [""]:
                size = len(line.encode("utf-8"))
                if size > remaining_bytes:
                    has_more = True
                    remaining_bytes = 0
                    break
                lines.append(line)
                remaining_bytes -= size
            truncated_lines.extend(number for number in batch.truncated_lines if number <= line_offset + len(lines))
        return FileTextResult(
            path=result_path,
            text="".join(lines),
            line_offset=line_offset,
            lines_read=len(lines),
            has_more=has_more,
            truncated_lines=tuple(truncated_lines),
        )

    async def write(
        self,
        ctx: RunContext[AgentContext],
        file_path: Annotated[
            str,
            Field(description="Logical destination path on the selected mount."),
        ],
        content: Annotated[str, Field(description="Complete text to write or text to append")],
        mode: Annotated[Literal["w", "a"], Field(default="w")] = "w",
        alias: str | None = None,
    ) -> FileWriteResult:
        """Write or append text, creating parent directories when needed."""

        async def operation(files: FileOperator):
            async with self._mutation_lock:
                self._guard_execution()
                await self._ensure_parent(files, file_path)
                self._guard_unscoped_step()
                return await files.write_text(
                    file_path,
                    content,
                    mode="append" if mode == "a" else "upsert",
                )

        result = await self._execute(
            file_path,
            alias,
            operation,
            lambda result: {"file_path": result.path, "bytes_written": result.bytes_written},
        )
        if result["ok"] and (mode != "a" or content):
            await _emit_filesystem_changed(
                ctx,
                tool_id="filesystem.write",
                changes=(FileChangeProjection(alias=result["alias"], path=result["file_path"], action="written"),),
            )
        return result

    async def edit(
        self,
        ctx: RunContext[AgentContext],
        file_path: Annotated[str, Field(description="Logical file path on the selected mount.")],
        old_string: Annotated[
            str,
            Field(description="Exact text to replace; an empty value creates a new file"),
        ],
        new_string: Annotated[str, Field(description="Replacement text")],
        replace_all: Annotated[bool, Field(default=False)] = False,
        alias: str | None = None,
    ) -> FileEditResult:
        """Apply one exact replacement without requiring a unified diff."""
        return await self._apply_edits(
            ctx,
            file_path,
            (FileTextEdit(old_string=old_string, new_string=new_string, replace_all=replace_all),),
            alias=alias,
            tool_id="filesystem.edit",
        )

    async def multi_edit(
        self,
        ctx: RunContext[AgentContext],
        file_path: Annotated[str, Field(description="Logical file path on the selected mount.")],
        edits: Annotated[
            Sequence[FileTextEdit],
            Field(description="Exact replacements applied in order", min_length=1, max_length=256),
        ],
        alias: str | None = None,
    ) -> FileEditResult:
        """Validate all replacements in memory, then publish one final file write."""
        return await self._apply_edits(
            ctx,
            file_path,
            tuple(edits),
            alias=alias,
            tool_id="filesystem.multi_edit",
        )

    async def mkdir(
        self,
        ctx: RunContext[AgentContext],
        paths: Annotated[
            Sequence[str],
            Field(description="Directory paths to create", min_length=1, max_length=256),
        ],
        parents: Annotated[bool, Field(description="Create missing parent directories")] = False,
        alias: str | None = None,
    ) -> FileMkdirResult | ToolFailure:
        """Create a bounded batch of directories and report each outcome."""
        results: list[FileMutationItem] = []
        created_paths: list[str] = []
        try:
            selected = await self._precheck_batch((path, alias, EnvironmentAction.FILE_MKDIR) for path in paths)
        except EnvironmentError as exc:
            return environment_precheck_failure(exc)
        effective_alias = selected_alias(selected[0])
        async with self._mutation_lock:
            for path, target in zip(paths, selected, strict=True):
                try:
                    async with self._file_access.scope(target) as files:
                        self._guard_execution()
                        created = await files.mkdir(path, parents=parents, exist_ok=False)
                    created_paths.append(created.path)
                    results.append({"ok": True, "path": path})
                except EnvironmentError as exc:
                    results.append({"ok": False, "path": path, "error": _environment_tool_error(exc)})
        changes = tuple(
            FileChangeProjection(alias=effective_alias, path=path, action="created") for path in created_paths
        )
        await _emit_filesystem_changed(ctx, tool_id="filesystem.mkdir", changes=changes)
        return {
            "alias": effective_alias,
            "ok": all(item["ok"] for item in results),
            "results": results,
            "count": len(results),
        }

    async def move(
        self,
        ctx: RunContext[AgentContext],
        pairs: Annotated[
            Sequence[FilePathPair],
            Field(description="Source and destination pairs to move", min_length=1, max_length=256),
        ],
        overwrite: Annotated[bool, Field(description="Replace existing destinations")] = False,
        alias: str | None = None,
    ) -> FileMoveResult | ToolFailure:
        """Move a bounded batch of files or directories within their mounts."""
        results: list[FilePathPairItem] = []
        changes: list[FileChangeProjection] = []
        try:
            selected = await self._precheck_batch(
                (path, alias, EnvironmentAction.FILE_MOVE) for pair in pairs for path in (pair.src, pair.dst)
            )
        except EnvironmentError as exc:
            return environment_precheck_failure(exc)
        effective_alias = selected_alias(selected[0])
        async with self._mutation_lock:
            for pair, target in zip(pairs, selected[::2], strict=True):
                try:
                    async with self._file_access.scope(target) as files:
                        self._guard_execution()
                        source = target.require_resolved_path().path if target is not None else pair.src
                        moved = await files.move(pair.src, pair.dst, replace=overwrite)
                    changes.append(
                        FileChangeProjection(
                            alias=effective_alias,
                            path=source,
                            action="moved",
                            destination_alias=effective_alias,
                            destination=moved.path,
                        )
                    )
                    results.append({"ok": True, "src": pair.src, "dst": pair.dst})
                except EnvironmentError as exc:
                    results.append(
                        {
                            "ok": False,
                            "src": pair.src,
                            "dst": pair.dst,
                            "error": _environment_tool_error(exc),
                        }
                    )
        await _emit_filesystem_changed(ctx, tool_id="filesystem.move", changes=tuple(changes))
        return {
            "alias": effective_alias,
            "ok": all(item["ok"] for item in results),
            "results": results,
            "count": len(results),
        }

    async def copy(
        self,
        ctx: RunContext[AgentContext],
        pairs: Annotated[
            Sequence[FileCopyPair],
            Field(description="Source and destination pairs to copy", min_length=1, max_length=256),
        ],
        overwrite: Annotated[bool, Field(description="Replace existing destinations")] = False,
    ) -> FileCopyToolResult | ToolFailure:
        """Copy a bounded batch of files, including across Environment mounts."""
        results: list[FileCopyItem] = []
        changes: list[FileChangeProjection] = []
        try:
            selected = await self._precheck_batch(
                endpoint
                for pair in pairs
                for endpoint in (
                    (pair.src, pair.src_alias, EnvironmentAction.FILE_COPY_SOURCE),
                    (pair.dst, pair.dst_alias, EnvironmentAction.FILE_COPY_DESTINATION),
                )
            )
        except EnvironmentError as exc:
            return environment_precheck_failure(exc)
        async with self._mutation_lock:
            for pair, src, dst in zip(pairs, selected[::2], selected[1::2], strict=True):
                item: FileCopyItem = {
                    "ok": False,
                    "src": pair.src,
                    "src_alias": selected_alias(src),
                    "dst": pair.dst,
                    "dst_alias": selected_alias(dst),
                }
                try:
                    self._guard_execution()
                    source = src.require_resolved_path().path if src is not None else pair.src
                    if self._file_scopes is None:
                        async with self._file_access.scope(src) as files:
                            result = await files.copy(pair.src, pair.dst, replace=overwrite)
                    else:
                        assert src is not None and dst is not None
                        result = await self._file_scopes.copy_files(src, dst, replace=overwrite)
                    item["ok"] = True
                    item["bytes_copied"] = result.bytes_copied
                    changes.append(
                        FileChangeProjection(
                            alias=item["src_alias"],
                            path=source,
                            action="copied",
                            destination_alias=item["dst_alias"],
                            destination=result.path,
                        )
                    )
                except EnvironmentError as exc:
                    item["error"] = _environment_tool_error(exc)
                results.append(item)
        await _emit_filesystem_changed(ctx, tool_id="filesystem.copy", changes=tuple(changes))
        return {"ok": all(item["ok"] for item in results), "results": results, "count": len(results)}

    async def delete(
        self,
        ctx: RunContext[AgentContext],
        paths: Annotated[
            Sequence[str],
            Field(description="File or directory paths to delete", min_length=1, max_length=256),
        ],
        recursive: Annotated[bool, Field(description="Delete non-empty directories recursively")] = False,
        force: Annotated[bool, Field(description="Treat missing paths as successful no-ops")] = False,
        alias: str | None = None,
    ) -> FileDeleteResult | ToolFailure:
        """Delete a bounded batch while preserving provider root protections."""
        results: list[FileMutationItem] = []
        deleted_paths: list[str] = []
        try:
            selected = await self._precheck_batch((path, alias, EnvironmentAction.FILE_REMOVE) for path in paths)
        except EnvironmentError as exc:
            return environment_precheck_failure(exc)
        effective_alias = selected_alias(selected[0])
        async with self._mutation_lock:
            for path, target in zip(paths, selected, strict=True):
                try:
                    async with self._file_access.scope(target) as files:
                        self._guard_execution()
                        removed = await files.remove(path, recursive=recursive)
                    results.append({"ok": True, "path": path})
                    deleted_paths.append(removed.path)
                except EnvironmentError as exc:
                    if force and exc.code == "environment_not_found":
                        results.append({"ok": True, "path": path})
                    else:
                        results.append({"ok": False, "path": path, "error": _environment_tool_error(exc)})
        changes = tuple(
            FileChangeProjection(alias=effective_alias, path=path, action="deleted") for path in deleted_paths
        )
        await _emit_filesystem_changed(ctx, tool_id="filesystem.remove", changes=changes)
        return {
            "alias": effective_alias,
            "ok": all(item["ok"] for item in results),
            "results": results,
            "count": len(results),
        }

    async def ls(
        self,
        ctx: RunContext[AgentContext],
        path: Annotated[str, Field(description="Logical directory path")],
        ignore: Annotated[Sequence[str] | None, Field(default=None)] = None,
        offset: Annotated[int, Field(default=0, ge=0)] = 0,
        max_results: _UnlimitedOrPositiveResults = 500,
        alias: str | None = None,
    ) -> FileListResult:
        """List one directory and optionally omit matching entry names."""
        limit = _MAX_MODEL_RESULTS if max_results == -1 else max_results

        async def disclose(value: Mapping[str, JsonValue]) -> Mapping[str, JsonValue]:
            bounded, showing = await disclose_sequence_field(
                ctx.deps,
                value,
                field="entries",
                content_complete=not bool(value.get("has_more")),
                noun="directory page",
                continuation_hint="Call ls again with next_offset as offset to continue listing this directory.",
            )
            bounded["showing"] = showing
            entries = value.get("entries")
            _restart_unspilled_page(
                bounded,
                shown=showing,
                total=len(entries) if isinstance(entries, list) else showing,
                cursor_field="next_offset",
                restart_cursor=offset,
                hint="Call ls again with this next_offset as offset and a smaller max_results value.",
            )
            return bounded

        def project(result) -> Mapping[str, JsonValue]:
            entries = [
                self._project_metadata(entry)
                for entry in result.entries
                if not ignore or not any(fnmatch.fnmatch(posixpath.basename(entry.path), pattern) for pattern in ignore)
            ]
            next_offset = result.offset + len(result.entries) if result.has_more else None
            return {
                "path": path,
                "entries": cast(JsonValue, entries),
                "count": len(entries),
                "showing": len(entries),
                "has_more": result.has_more,
                "next_offset": next_offset,
            }

        return await self._execute(
            path,
            alias,
            lambda files: files.list(
                path,
                offset=offset,
                max_results=limit,
                include_hidden=False,
            ),
            project,
            disclose=disclose,
        )

    async def glob(
        self,
        ctx: RunContext[AgentContext],
        pattern: Annotated[str, Field(description="Glob pattern; bare patterns match recursively")],
        root: Annotated[str, Field(default=".", description="Logical root to search from")] = ".",
        include_ignored: Annotated[
            bool,
            Field(default=False, description="If true, do not interpret repository ignore files"),
        ] = False,
        include_hidden: Annotated[bool, Field(default=False)] = False,
        offset: Annotated[int, Field(default=0, ge=0)] = 0,
        max_results: _UnlimitedOrPositiveResults = 500,
        alias: str | None = None,
    ) -> FileGlobResult:
        """Find matching paths through one provider-neutral Environment query operation."""
        limit = _MAX_MODEL_RESULTS if max_results == -1 else max_results
        request = FileQueryRequest(
            root=root,
            pattern=pattern,
            recursive=True,
            include_hidden=include_hidden,
            ignore_mode="none" if include_ignored else "git",
            offset=offset,
            max_results=limit,
        )

        async def disclose(value: Mapping[str, JsonValue]) -> Mapping[str, JsonValue]:
            bounded, showing = await disclose_sequence_field(
                ctx.deps,
                value,
                field="files",
                content_complete=not bool(value.get("has_more")),
                noun="glob page",
                continuation_hint="Call glob again with next_offset as offset to continue this query.",
            )
            bounded["showing"] = showing
            files = value.get("files")
            _restart_unspilled_page(
                bounded,
                shown=showing,
                total=len(files) if isinstance(files, list) else showing,
                cursor_field="next_offset",
                restart_cursor=offset,
                hint="Call glob again with this next_offset as offset and a smaller max_results value.",
            )
            return bounded

        return await self._execute(
            root,
            alias,
            lambda files: files.query(request),
            lambda result: {
                "files": [entry.path for entry in result.entries],
                "count": len(result.entries),
                "showing": len(result.entries),
                "has_more": result.has_more,
                "next_offset": result.offset + len(result.entries) if result.has_more else None,
            },
            disclose=disclose,
        )

    async def grep(
        self,
        ctx: RunContext[AgentContext],
        pattern: Annotated[str, Field(description="Text to search for; regex by default, literal when regex=false")],
        root: Annotated[
            str,
            Field(default=".", description="Logical file or directory to search; directories are searched recursively"),
        ] = ".",
        include: Annotated[
            str, Field(default="**/*", description="Glob selecting relative paths, or the basename of an explicit file")
        ] = "**/*",
        include_ignored: Annotated[
            bool,
            Field(default=False, description="If true, do not interpret repository ignore files"),
        ] = False,
        include_hidden: Annotated[bool, Field(default=False)] = False,
        regex: Annotated[
            bool, Field(default=True, description="Use regular expressions; false searches literal text")
        ] = True,
        case_sensitive: Annotated[
            bool, Field(default=True, description="Match case exactly; false ignores case")
        ] = True,
        context_lines: Annotated[int, Field(default=2, ge=0, le=20)] = 2,
        offset: Annotated[int, Field(default=0, ge=0)] = 0,
        max_results: _UnlimitedOrPositiveResults = 100,
        max_matches_per_file: _UnlimitedOrPositiveResults = 20,
        max_files: _UnlimitedOrPositiveResults = -1,
        alias: str | None = None,
    ) -> FileGrepResult:
        """Search bounded UTF-8 text through one provider-neutral Environment operation."""
        result_limit = _MAX_MODEL_RESULTS if max_results == -1 else max_results
        request = FileTextSearchRequest(
            root=root,
            pattern=pattern,
            regex=regex,
            case_sensitive=case_sensitive,
            include=include,
            include_hidden=include_hidden,
            ignore_mode="none" if include_ignored else "git",
            context_lines=context_lines,
            offset=offset,
            max_matches=result_limit,
            max_matches_per_file=None if max_matches_per_file == -1 else max_matches_per_file,
            max_files=None if max_files == -1 else max_files,
            max_line_length=2_000,
        )

        def project(result) -> Mapping[str, JsonValue]:
            matches: dict[str, JsonValue] = {}
            for match in result.matches:
                key = f"{match.path}:{match.line}"
                matches[key] = cast(
                    JsonValue,
                    {
                        "file_path": match.path,
                        "line_number": match.line,
                        "matching_line": match.text,
                        "text_truncated": match.text_truncated,
                        "context": match.context,
                        "context_start_line": match.context_start_line,
                    },
                )
            return {
                "matches": cast(JsonValue, matches),
                "count": len(matches),
                "showing": len(matches),
                "has_more": result.has_more,
                "next_offset": result.offset + len(result.matches) if result.has_more else None,
            }

        async def disclose(value: Mapping[str, JsonValue]) -> Mapping[str, JsonValue]:
            bounded, showing = await disclose_mapping_field(
                ctx.deps,
                value,
                field="matches",
                content_complete=not bool(value.get("has_more")),
                noun="grep page",
                continuation_hint="Call grep again with next_offset as offset to continue this search.",
            )
            bounded["showing"] = showing
            matches = value.get("matches")
            _restart_unspilled_page(
                bounded,
                shown=showing,
                total=len(matches) if isinstance(matches, dict) else showing,
                cursor_field="next_offset",
                restart_cursor=offset,
                hint="Call grep again with this next_offset as offset and smaller result limits.",
            )
            return bounded

        return await self._execute(
            root,
            alias,
            lambda files: files.search_text(request),
            project,
            disclose=disclose,
        )

    async def _apply_edits(
        self,
        ctx: RunContext[AgentContext],
        file_path: str,
        edits: tuple[FileTextEdit, ...],
        *,
        alias: str | None,
        tool_id: Literal["filesystem.edit", "filesystem.multi_edit"],
    ) -> FileEditResult:
        async def operation(files: FileOperator) -> _FileEditOutcome:
            async with self._mutation_lock:
                self._guard_execution()
                create = edits[0].old_string == ""
                original_content: str | None = None
                if create:
                    content = edits[0].new_string
                    pending = edits[1:]
                    write_mode = "create"
                else:
                    data = await read_bounded_bytes(files, file_path, _MAX_MODEL_EDIT_BYTES)
                    if data is None:
                        raise EnvironmentError(
                            "Edit target exceeds the model edit limit.",
                            code="environment_too_large",
                        )
                    try:
                        content = data.decode("utf-8", errors="strict")
                    except UnicodeDecodeError as exc:
                        raise EnvironmentError(
                            "Edit target is not valid UTF-8 text.",
                            code="environment_unsupported",
                        ) from exc
                    original_content = content
                    pending = edits
                    write_mode = "replace"

                content = await asyncio.to_thread(
                    _apply_text_edits,
                    content,
                    pending,
                    2 if create else 1,
                )
                if original_content is not None and content == original_content:
                    self._guard_unscoped_step()
                    path = (
                        files.select_files(file_path).require_resolved_path().path
                        if isinstance(files, ScopedFileOperator)
                        else (await files.stat(file_path)).path
                    )
                    return _FileEditOutcome(path=path, bytes_written=0, before=content, after=content)
                if create:
                    await self._ensure_parent(files, file_path)
                self._guard_unscoped_step()
                result = await files.write_text(file_path, content, mode=write_mode)
                return _FileEditOutcome(
                    path=result.path,
                    bytes_written=result.bytes_written,
                    before=original_content,
                    after=content,
                )

        async def observe(outcome: _FileEditOutcome, effective_alias: str) -> None:
            if not outcome.changed:
                return
            await _emit_filesystem_changed(
                ctx,
                tool_id=tool_id,
                changes=(
                    FileChangeProjection(
                        alias=effective_alias,
                        path=outcome.path,
                        action="created" if outcome.before is None else "modified",
                    ),
                ),
            )
            if isinstance(ctx, RunContext) and isinstance(ctx.deps, AgentContext):
                await emit_capability_event(
                    ctx,
                    FileEditAppliedEvent(
                        tool_call_id=ctx.tool_call_id,
                        alias=effective_alias,
                        file_path=outcome.path,
                        before=outcome.before or "",
                        after=outcome.after,
                    ),
                )

        return await self._execute(
            file_path,
            alias,
            operation,
            lambda outcome: {
                "file_path": outcome.path,
                "edits_applied": len(edits),
                "bytes_written": outcome.bytes_written,
                "created": outcome.before is None,
            },
            observe=observe,
        )

    async def _ensure_parent(self, files: FileOperator, file_path: str) -> None:
        path = file_path
        if isinstance(files, ScopedFileOperator):
            path = await files.resolve_write_path(file_path)
            if operation_path_parent(path) == files.select_files(".").resolved_path.path:
                return
        # Let the provider handle a directory operand without creating any components first.
        if path.endswith(("/", "/.", "/..")):
            return
        parent = operation_path_parent(path)
        if parent and parent != "." and operation_path_parent(parent) != parent:
            try:
                await files.mkdir(parent, parents=True, exist_ok=True)
            except EnvironmentError as exc:
                # A provider may reject mkdir on a symlink that the write can traverse.
                if exc.code != "environment_conflict":
                    raise

    @staticmethod
    def _project_metadata(metadata: FileMetadata) -> FileMetadataProjection:
        return {
            "path": metadata.path,
            "kind": metadata.kind,
            "size": metadata.size,
            "writable": metadata.writable,
        }

    async def _execute[T](
        self,
        path: str,
        alias: str | None,
        operation: Callable[[FileOperator], Awaitable[T]],
        project: Callable[[T], Mapping[str, object]],
        *,
        disclose: Callable[[Mapping[str, JsonValue]], Awaitable[Mapping[str, JsonValue]]] | None = None,
        observe: Callable[[T, str], Awaitable[None]] | None = None,
    ) -> Any:
        try:
            selection = self._file_access.select(path, alias)
            async with self._file_access.scope(selection) as files:
                self._guard_execution()
                result = await operation(files)
        except EnvironmentError as exc:
            return _environment_error_result(exc)
        # Observation cannot turn an already completed write into an execution failure.
        if observe is not None:
            await observe(result, selected_alias(selection))
        projected = cast(
            dict[str, JsonValue], {"ok": True, "alias": selected_alias(selection), **dict(project(result))}
        )
        if disclose is not None:
            return await disclose(projected)
        return projected

    def _resolve_media_understanding(
        self,
        ctx: RunContext[AgentContext],
        kind: NativeInputMediaKind,
    ) -> MediaUnderstandingProvider | None:
        value = self._media_understanding
        if value is None:
            return None
        if isinstance(value, MediaUnderstandingProvider):
            return value
        provider = value(ctx, kind)
        if provider is not None and not isinstance(provider, MediaUnderstandingProvider):
            raise TypeError("media_understanding resolver returned an invalid provider")
        return provider

    def _guard_execution(self) -> None:
        if self._execution_guard is not None:
            self._execution_guard()

    def _guard_unscoped_step(self) -> None:
        if not self._has_file_scopes:
            self._guard_execution()


async def _emit_filesystem_changed(
    ctx: RunContext[AgentContext],
    *,
    tool_id: str,
    changes: tuple[FileChangeProjection, ...],
) -> None:
    if not changes or not isinstance(ctx, RunContext) or not isinstance(ctx.deps, AgentContext):
        return
    await emit_tool_event(
        ctx,
        tool_id=tool_id,
        name="filesystem.changed",
        value=FilesystemChangedValue(changes=changes),
    )


def _restart_unspilled_page(
    result: dict[str, JsonValue],
    *,
    shown: int,
    total: int,
    cursor_field: str,
    restart_cursor: int,
    hint: str,
) -> None:
    if shown >= total:
        return
    disclosure = result.get("disclosure")
    if not isinstance(disclosure, dict) or disclosure.get("output_file") is not None:
        return
    result[cursor_field] = restart_cursor
    if "has_more" in result:
        result["has_more"] = True
    disclosure["hint"] = hint


def _file_view_profile(context: AgentContext, file_path: str, alias: str | None = None) -> _FileViewProfile:
    initial_line_limit = 0
    max_line_length = 0
    page_bytes = _MAX_MODEL_TEXT_PAGE_BYTES
    semantic_output_chars = DEFAULT_TOOL_OUTPUT_CHARS
    if not isinstance(context, AgentContext):
        return _FileViewProfile(
            preserve_on_cold_start=False,
            initial_line_limit=initial_line_limit,
            max_line_length=max_line_length,
            page_bytes=page_bytes,
            semantic_output_chars=semantic_output_chars,
        )
    try:
        selection = context.environment.select_files(file_path, alias=alias)
        candidate = selection.resolved_path
    except EnvironmentError:
        return _FileViewProfile(
            preserve_on_cold_start=False,
            initial_line_limit=initial_line_limit,
            max_line_length=max_line_length,
            page_bytes=page_bytes,
            semantic_output_chars=semantic_output_chars,
        )

    def is_skill_root(skill: SkillPath) -> bool:
        if selection.alias != skill.alias:
            return False
        root = skill.directory
        if isinstance(candidate, DeferredFilePath):
            return isinstance(root, DeferredFilePath) and candidate.is_within(root)
        if isinstance(root, DeferredFilePath):
            if candidate.mount_id != root.mount_id or skill.logical_path is None:
                return False
            try:
                root = context.environment.resolve_path(skill.logical_path, alias=alias)
            except EnvironmentError:
                return False
        return _is_within_environment_root(candidate, root)

    is_skill_file = any(is_skill_root(skill) for skill in context.skill_paths.values)
    path = candidate.relative_path if isinstance(candidate, DeferredFilePath) else candidate.path
    suffix = PurePosixPath(path or "").suffix.casefold()
    if suffix == ".md" and is_skill_file:
        initial_line_limit = _SKILL_MARKDOWN_LINE_LIMIT
        max_line_length = _SKILL_MARKDOWN_MAX_LINE_LENGTH
        page_bytes = _MAX_MODEL_TEXT_RULE_PAGE_BYTES
        semantic_output_chars = FINAL_TOOL_OUTPUT_HARD_CHARS

    if isinstance(candidate, EnvironmentPath):
        for rule in context.tool_metadata.values(FILE_VIEW_RULES):
            if suffix not in rule.suffixes or not any(
                _is_within_environment_root(candidate, root) for root in rule.roots
            ):
                continue
            if rule.initial_line_limit is not None:
                initial_line_limit = max(initial_line_limit, min(rule.initial_line_limit, _MAX_MODEL_RESULTS))
            if rule.max_line_length is not None:
                max_line_length = max(max_line_length, min(rule.max_line_length, _MAX_MODEL_TEXT_BYTES))
            if rule.page_bytes is not None:
                page_bytes = max(page_bytes, min(rule.page_bytes, _MAX_MODEL_TEXT_RULE_PAGE_BYTES))
            if rule.semantic_output_chars is not None:
                semantic_output_chars = max(
                    semantic_output_chars,
                    min(rule.semantic_output_chars, FINAL_TOOL_OUTPUT_HARD_CHARS),
                )

    return _FileViewProfile(
        preserve_on_cold_start=is_skill_file,
        initial_line_limit=initial_line_limit,
        max_line_length=max_line_length,
        page_bytes=page_bytes,
        semantic_output_chars=semantic_output_chars,
    )


def _is_within_environment_root(candidate: EnvironmentPath, root: EnvironmentPath) -> bool:
    if candidate.mount_id != root.mount_id:
        return False
    return is_path_within(candidate.path, root.path)


async def _disclose_line_preserving_file_page(
    context: AgentContext,
    value: Mapping[str, JsonValue],
    *,
    limit: int,
) -> Mapping[str, JsonValue]:
    content = value["content"]
    assert isinstance(content, str)
    result = redact_json({**value, "content": ""})
    assert isinstance(result, dict)
    content, protected_offsets = redact_bearer_lines(content)
    result["content"] = content
    next_page_hint = "Call view again with next_line_offset as line_offset to continue reading this file."
    source_hint = (
        "Source lines listed in truncated_lines (one-based) were shortened; has_more only describes later lines. "
        "To inspect an omitted suffix, reread that line with line_offset set to its number minus one, "
        "line_limit=1, and a larger max_line_length within the tool limits. Provider byte limits still apply."
    )
    shortened = bool(result.get("truncated_lines"))
    continuation_hint = next_page_hint
    if shortened:
        result["disclosure"] = cast(JsonValue, continuation_disclosure(result, hint=source_hint))
        continuation_hint += " " + source_hint
    result_fits = tool_output_size(result) <= limit
    if result_fits and not bool(result.get("has_more")):
        return acknowledge_tool_output(result)
    line_offset, lines_read = result["line_offset"], result["lines_read"]
    assert isinstance(line_offset, int) and isinstance(lines_read, int)

    if result_fits:
        result["next_line_offset"] = line_offset + lines_read
        result["disclosure"] = cast(
            JsonValue,
            continuation_disclosure(
                result,
                hint=continuation_hint,
            ),
        )
        if tool_output_size(result) <= limit:
            return acknowledge_tool_output(result)

    lines = _lf_lines(content) or ([""] if lines_read == 1 else [])
    assert len(lines) == lines_read

    disclosure = continuation_disclosure(
        result,
        hint=continuation_hint,
    )
    preview: dict[str, JsonValue] = {
        **result,
        "content": "",
        "lines_read": 0,
        "has_more": True,
        "next_line_offset": line_offset,
        "truncated_lines": [],
        "disclosure": cast(JsonValue, disclosure),
    }
    provider_shortened = cast(list[int], result["truncated_lines"])
    shown = 0
    selected_content = candidate_content = ""
    for count, line in enumerate(lines, start=1):
        candidate_content += line
        if count in protected_offsets:
            continue
        preview.update(
            content=candidate_content,
            lines_read=count,
            next_line_offset=line_offset + count,
            truncated_lines=[number for number in provider_shortened if line_offset < number <= line_offset + count],
        )
        if tool_output_size(preview) > limit:
            break
        selected_content = candidate_content
        shown = count

    if shown == 0 and lines:
        # Spill an oversized source line or indivisible group of redacted lines.
        # The continuation cursor must never start inside a matched credential.
        group_size = next(count for count in range(1, len(lines) + 1) if count not in protected_offsets)
        group = "".join(lines[:group_size])
        disclosure = await create_tool_output_disclosure(
            context,
            result,
            content_complete=not bool(result.get("has_more")) and not shortened,
            noun="file page",
        )
        disclosure["hint"] += (
            " Only prefixes of source lines in truncated_lines are shown because of the model output limit."
        )
        if any(number <= line_offset + group_size for number in provider_shortened):
            disclosure["hint"] += " " + source_hint
        preview.update(
            content=group,
            lines_read=group_size,
            has_more=bool(result.get("has_more")) or lines_read > group_size,
            truncated_lines=list(range(line_offset + 1, line_offset + group_size + 1)),
            disclosure=cast(JsonValue, disclosure),
        )
        if preview["has_more"]:
            preview["next_line_offset"] = line_offset + group_size
            disclosure["hint"] += " " + next_page_hint
        else:
            preview.pop("next_line_offset", None)
        # Reserve room for source line breaks omitted by the prefix fit.
        line_feeds = group.count("\n") if group_size > 1 else 0
        preview = fit_text_fields_to_limit(preview, text_fields=("content",), limit=limit - 2 * line_feeds, suffix="")
        prefix = cast(str, preview["content"])
        prefix_line_feeds = prefix.count("\n")
        complete_lines = group_size if prefix == group else prefix_line_feeds
        preview["content"] = prefix + "\n" * max(0, line_feeds - prefix_line_feeds)
        preview["truncated_lines"] = [
            number
            for index, number in enumerate(range(line_offset + 1, line_offset + group_size + 1))
            if number in provider_shortened or index >= complete_lines
        ]
        return acknowledge_tool_output(preview)
    preview.update(
        content=selected_content,
        lines_read=shown,
        next_line_offset=line_offset + shown,
        truncated_lines=[number for number in provider_shortened if line_offset < number <= line_offset + shown],
    )
    return acknowledge_tool_output(preview)


def _lf_lines(content: str) -> list[str]:
    if not content:
        return []
    parts = content.split("\n")
    lines = [f"{part}\n" for part in parts[:-1]]
    if parts[-1]:
        lines.append(parts[-1])
    return lines


def _environment_tool_error(exc: EnvironmentError) -> ToolError:
    return _environment_error_result(exc)["error"]


def _environment_error_result(exc: EnvironmentError) -> ToolFailure:
    if exc.code == "environment_not_found":
        exc = EnvironmentError(
            str(exc),
            code=exc.code,
            retry_hint=exc.retry_hint,
            details={"reason": "path_not_found", **exc.details},
        )
    return environment_failure(exc)


def _apply_text_edits(
    content: str,
    edits: tuple[FileTextEdit, ...],
    start_index: int = 1,
) -> str:
    size = len(content.encode("utf-8"))
    if size > _MAX_MODEL_EDIT_BYTES:
        raise EnvironmentError("Edit target exceeds the model edit limit.", code="environment_too_large")
    for index, item in enumerate(edits, start=start_index):
        if item.old_string == "":
            raise EnvironmentError(
                "Only the first edit may use an empty old_string.",
                code="environment_request_invalid",
                details={"edit_index": index},
            )
        first = content.find(item.old_string)
        if first == -1:
            raise EnvironmentError(
                "Exact edit text was not found.",
                code="environment_edit_not_found",
                details={"edit_index": index},
            )
        if not item.replace_all and content.find(item.old_string, first + 1) != -1:
            raise EnvironmentError(
                "Exact edit text is not unique; add context or set replace_all.",
                code="environment_edit_ambiguous",
                details={"edit_index": index},
            )
        count = content.count(item.old_string) if item.replace_all else 1
        size += count * (len(item.new_string.encode("utf-8")) - len(item.old_string.encode("utf-8")))
        if size > _MAX_MODEL_EDIT_BYTES:
            raise EnvironmentError("Edited file exceeds the model edit limit.", code="environment_too_large")
        content = content.replace(item.old_string, item.new_string, count)
    return content


__all__ = ["FILE_VIEW_RULES", "FileCopyPair", "FilePathPair", "FileTextEdit", "FileToolset", "FileViewRule"]
