"""Workspace findings, investigation provenance, recurrence evidence and automation."""

from datetime import datetime
from typing import ClassVar

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    DateTime,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    String,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column

from a13n_service.infra.db import Base, Stamped, identity_guarded, immutable, rules


class AnalysisRow(Stamped, Base):
    __tablename__ = "finding_analyses"
    KIND: ClassVar[str] = "finding_analysis"
    __table_args__ = (
        UniqueConstraint("workspace_id", "id"),
        UniqueConstraint("workspace_id", "created_by_id", "request_key"),
        ForeignKeyConstraint(["organization_id", "workspace_id"], ["workspaces.organization_id", "workspaces.id"]),
        ForeignKeyConstraint(["workspace_id", "agent_id"], ["agents.workspace_id", "agents.id"]),
        ForeignKeyConstraint(
            ["workspace_id", "previous_analysis_id"], ["finding_analyses.workspace_id", "finding_analyses.id"]
        ),
        CheckConstraint("trigger IN ('manual', 'scheduled', 'run_now')", name="trigger"),
        Index("ix_finding_analyses_workspace_created", "workspace_id", "created_at", "id"),
        rules(identity_guarded("finding_analyses")),
    )
    id: Mapped[str] = mapped_column(String(72), primary_key=True)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"))
    workspace_id: Mapped[str]
    # Omission selects workspace traces rather than one target Agent.
    agent_id: Mapped[str | None]
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id"), unique=True)
    request_key: Mapped[str] = mapped_column(String(512))
    request_digest: Mapped[str]
    selection: Mapped[dict] = mapped_column(JSONB)
    # Historical columns remain available to prior stored analyses during schema upgrades.
    selected_traces: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    selection_truncated: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    read_trace_ids: Mapped[list] = mapped_column(JSONB)
    trigger: Mapped[str | None]
    focus_after: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    focus_before: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    previous_analysis_id: Mapped[str | None]
    auto_reopen: Mapped[bool] = mapped_column(Boolean, server_default=text("false"))
    created_by_id: Mapped[str] = mapped_column(ForeignKey("principals.id"))
    updated_by_id: Mapped[str] = mapped_column(ForeignKey("principals.id"))


class FindingRow(Stamped, Base):
    __tablename__ = "findings"
    KIND: ClassVar[str] = "finding"
    __table_args__ = (
        UniqueConstraint("workspace_id", "created_by_id", "source_key"),
        UniqueConstraint("workspace_id", "id"),
        ForeignKeyConstraint(["organization_id", "workspace_id"], ["workspaces.organization_id", "workspaces.id"]),
        ForeignKeyConstraint(["workspace_id", "agent_id"], ["agents.workspace_id", "agents.id"]),
        ForeignKeyConstraint(["agent_id", "agent_revision_id"], ["agent_revisions.agent_id", "agent_revisions.id"]),
        CheckConstraint(
            "category IN ('unclear_request','instruction_issue','tool_design','tool_usage','tool_execution','answer_quality','context_gap','workflow_issue','boundary_violation')",
            name="category",
        ),
        CheckConstraint("severity IN ('critical', 'warning', 'suggestion')", name="severity"),
        CheckConstraint(
            "assessment IN ('unreviewed', 'confirmed', 'expected', 'insufficient', 'false_positive')", name="assessment"
        ),
        Index("ix_findings_workspace_created", "workspace_id", "created_at", "id"),
        Index(
            "ix_findings_workspace_source_run",
            "workspace_id",
            "source_run_id",
            postgresql_where=text("source_run_id IS NOT NULL"),
        ),
        Index("ix_findings_revision_feedback", "workspace_id", "agent_id", "agent_revision_id", "updated_at", "id"),
        rules(identity_guarded("findings")),
    )
    id: Mapped[str] = mapped_column(String(72), primary_key=True)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"))
    workspace_id: Mapped[str]
    agent_id: Mapped[str]
    agent_revision_id: Mapped[str | None]
    title: Mapped[str]
    category: Mapped[str]
    severity: Mapped[str]
    explanation: Mapped[str]
    suggestion: Mapped[str]
    evidence: Mapped[list] = mapped_column(JSONB)
    limitations: Mapped[str]
    source_key: Mapped[str]
    source_run_id: Mapped[str | None] = mapped_column(ForeignKey("runs.id"))
    created_by_id: Mapped[str] = mapped_column(ForeignKey("principals.id"))
    updated_by_id: Mapped[str] = mapped_column(ForeignKey("principals.id"))
    assessment: Mapped[str]
    assessment_note: Mapped[str]
    closed: Mapped[bool] = mapped_column(Boolean)
    closed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class FindingRecurrenceRow(Base):
    __tablename__ = "finding_recurrences"
    KIND: ClassVar[str] = "finding_recurrence"
    __table_args__ = (
        ForeignKeyConstraint(["workspace_id", "finding_id"], ["findings.workspace_id", "findings.id"]),
        ForeignKeyConstraint(
            ["workspace_id", "source_analysis_id"], ["finding_analyses.workspace_id", "finding_analyses.id"]
        ),
        ForeignKeyConstraint(["workspace_id", "evidence_run_id"], ["runs.workspace_id", "runs.id"]),
        UniqueConstraint("finding_id", "evidence_run_id"),
        Index("ix_finding_recurrences_finding_created", "finding_id", "created_at", "id"),
        Index("ix_finding_recurrences_source_analysis", "source_analysis_id"),
        rules(immutable("finding_recurrences")),
    )
    id: Mapped[str] = mapped_column(String(72), primary_key=True)
    workspace_id: Mapped[str]
    finding_id: Mapped[str]
    source_analysis_id: Mapped[str]
    evidence_run_id: Mapped[str]
    trace_id: Mapped[str]
    span_ids: Mapped[list] = mapped_column(JSONB)
    note: Mapped[str]
    reopened: Mapped[bool]
    reopen_skipped_reason: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class FindingAutomationRow(Base):
    __tablename__ = "finding_automation"
    KIND: ClassVar[str] = "finding_automation"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "last_analysis_id"], ["finding_analyses.workspace_id", "finding_analyses.id"]
        ),
        ForeignKeyConstraint(
            ["workspace_id", "last_successful_analysis_id"],
            ["finding_analyses.workspace_id", "finding_analyses.id"],
            name="fk_finding_automation_successful_analysis",
        ),
        ForeignKeyConstraint(["workspace_id", "agent_id"], ["agents.workspace_id", "agents.id"]),
        CheckConstraint("cadence_seconds IN (3600, 21600, 86400, 604800)", name="cadence"),
        Index("ix_finding_automation_due", "next_due_at", "workspace_id", postgresql_where=text("enabled")),
    )
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id"), primary_key=True)
    enabled: Mapped[bool]
    cadence_seconds: Mapped[int]
    auto_reopen: Mapped[bool]
    agent_id: Mapped[str | None]
    presets: Mapped[list] = mapped_column(JSONB)
    instructions: Mapped[str]
    authority: Mapped[dict] = mapped_column(JSONB)
    version: Mapped[int] = mapped_column(default=1)
    next_due_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    watermark: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    last_analysis_id: Mapped[str | None]
    last_successful_analysis_id: Mapped[str | None]
    last_dispatch_outcome: Mapped[str | None]


class FindingDispatchRow(Base):
    """A Run now receipt also persists attempts which intentionally did not create a Run."""

    __tablename__ = "finding_dispatches"
    __table_args__ = (
        ForeignKeyConstraint(["workspace_id", "analysis_id"], ["finding_analyses.workspace_id", "finding_analyses.id"]),
        rules(immutable("finding_dispatches")),
    )
    workspace_id: Mapped[str] = mapped_column(ForeignKey("finding_automation.workspace_id"), primary_key=True)
    principal_id: Mapped[str] = mapped_column(ForeignKey("principals.id"), primary_key=True)
    request_key: Mapped[str] = mapped_column(String(512), primary_key=True)
    outcome: Mapped[str]
    analysis_id: Mapped[str | None]
