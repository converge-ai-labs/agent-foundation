"""Applied-edit evidence retained with the existing tool-return history."""

from __future__ import annotations

from itertools import islice
from pathlib import Path
from typing import Any

from a13n_harness import HarnessEvent
from a13n_harness.environment.mounts import EnvironmentSnapshot
from a13n_harness.tools.identity import TOOL_IDENTITY_KEY, ToolIdentity
from a13n_harness.toolsets.events import FileEditAppliedEvent
from ag_ui.core import CustomEvent
from anyio import to_thread
from pydantic import ValidationError
from pydantic_ai.messages import FunctionToolResultEvent, ToolReturnPart
from pydantic_ai.tools import ToolDefinition

from a13n_harness_ui.surfaces import AppliedEditView, HostLocation

_LOCATIONS_KEY = "a13n.harness-ui.host_locations"
_METADATA_KEY = "a13n.harness-ui.applied_edit"


class ToolEvidenceCollector:
    """Annotate actual result parts before continuation capture, never model-facing content."""

    def __init__(self, *, run_id: str, host_roots: dict[str, Path] | None = None) -> None:
        self._roots = dict(host_roots or {})
        self.run_id = run_id
        self._pending: dict[str, AppliedEditView] = {}

    def observe(self, item: object) -> None:
        if not isinstance(item, HarnessEvent) or item.run_id != self.run_id:
            return
        event = item.event
        if isinstance(event, FileEditAppliedEvent) and event.tool_call_id:
            self._pending[event.tool_call_id] = AppliedEditView(
                alias=event.alias,
                file_path=event.file_path,
                before=event.before,
                after=event.after,
            )
        elif isinstance(event, FunctionToolResultEvent) and isinstance(event.part, ToolReturnPart):
            part = event.part
            edit = self._pending.pop(part.tool_call_id, None)
            if edit is not None and (part.metadata is None or isinstance(part.metadata, dict)):
                part.metadata = {**(part.metadata or {}), _METADATA_KEY: edit.model_dump(mode="json")}

    async def locations(
        self, event: FunctionToolResultEvent, definition: ToolDefinition | None, snapshot: EnvironmentSnapshot
    ) -> tuple[CustomEvent, ...]:
        part = event.part
        identity = (definition.metadata or {}).get(TOOL_IDENTITY_KEY) if definition else None
        if not (
            self._roots
            and isinstance(identity, ToolIdentity)
            and identity.tool_id.startswith("filesystem.")
            and isinstance(part, ToolReturnPart)
            and isinstance(part.content, dict)
            and part.content.get("ok") is True
        ):
            return ()
        # Lazy activation may refresh a descriptor without changing its target.
        alias = part.content.get("alias")
        mount = next((m for m in snapshot.mounts if m.name == alias), None)
        if (
            mount is None
            or mount.provider_type not in {"direct_local", "local_envd"}
            or mount.descriptor.working_directory is None
            or self._roots.get(mount.name) != Path(mount.descriptor.working_directory)
        ):
            return ()
        locations = await to_thread.run_sync(file_locations, part.content, self._roots)
        if not locations:
            return ()
        projected = [item.model_dump(mode="json", exclude_none=True) for item in locations]
        if part.metadata is None or isinstance(part.metadata, dict):
            part.metadata = {**(part.metadata or {}), _LOCATIONS_KEY: projected}
        return (
            CustomEvent(
                name=_LOCATIONS_KEY,
                value={
                    "run_id": self.run_id,
                    "event": {"tool_call_id": part.tool_call_id, "host_locations": projected},
                },
            ),
        )


def local_path(roots: dict[str, Path], alias: object, path: object) -> str | None:
    if (
        not isinstance(alias, str)
        or (root := roots.get(alias)) is None
        or not isinstance(path, str)
        or not path
        or len(path) > 4096
    ):
        return None
    candidate = Path(path)
    if not candidate.is_absolute() or ".." in candidate.parts:
        return None
    try:
        root = root.resolve()
        resolved = candidate.resolve()
    except (OSError, RuntimeError, ValueError):
        return None
    return str(resolved) if resolved.is_relative_to(root) else None


def file_locations(value: dict[str, Any], roots: dict[str, Path]) -> list[HostLocation]:
    alias = value.get("alias")
    if not isinstance(alias, str) or alias not in roots:
        return []
    matches = value.get("matches")
    candidates = islice(matches.values(), 8) if isinstance(matches, dict) else (value,)
    result = []
    for item in candidates:
        if isinstance(item, dict) and (path := local_path(roots, alias, item.get("file_path"))):
            line = item.get("line_number")
            result.append(HostLocation(alias=alias, path=path, line=line if type(line) is int and line > 0 else None))
    return result


def host_locations(part: ToolReturnPart) -> tuple[HostLocation, ...]:
    if not isinstance(part.metadata, dict):
        return ()
    try:
        return tuple(HostLocation.model_validate(item) for item in part.metadata.get(_LOCATIONS_KEY, ()))
    except (ValidationError, TypeError):
        return ()


def applied_edit(part: ToolReturnPart) -> AppliedEditView | None:
    """Project only the recognized application metadata; older history needs no migration."""
    if not isinstance(part.metadata, dict) or _METADATA_KEY not in part.metadata:
        return None
    try:
        return AppliedEditView.model_validate(part.metadata[_METADATA_KEY])
    except ValidationError:
        return None
