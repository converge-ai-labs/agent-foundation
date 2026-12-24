"""Content-bearing native observations, separate from content-free telemetry."""

from __future__ import annotations

from dataclasses import dataclass

from pydantic_ai.messages import CapabilityEvent

from a13n_harness.environment.mounts import EnvironmentFileRef


@dataclass(kw_only=True)
class FileEditAppliedEvent(CapabilityEvent, namespace="a13n.filesystem", name="edit_applied"):
    """Actual text before and after one successful edit or atomic multi-edit."""

    alias: str
    file_path: str
    before: str
    after: str


@dataclass(kw_only=True)
class HandoffSummaryEvent(CapabilityEvent, namespace="a13n.context", name="handoff_summary", dispatch="immediate"):
    """Persisted summary awaiting application at the next model boundary."""

    operation_id: str
    summary: str
    files: tuple[EnvironmentFileRef, ...]


@dataclass(kw_only=True)
class ShellStatusEvent(CapabilityEvent, namespace="a13n.shell", name="status"):
    """Observed process status; a callback is advisory, not execution authority."""

    process_id: str | None
    phase: str
    exit_code: int | None
    callback: bool = False
