"""Relational heads for accepted generations, Threads, child executions, and Environment state."""

from __future__ import annotations

from datetime import date, datetime
from typing import Literal

from sqlalchemy import (
    Boolean,
    CheckConstraint,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    LargeBinary,
    String,
    Text,
    UniqueConstraint,
    func,
    text,
)
from sqlalchemy.orm import Mapped, mapped_column

from a13n_harness_ui.push_models import PushLanguage

from .metadata import Base
from .utc_datetime import UtcDateTime

_DIGEST = 64
_ID = 128


class DisplaySidecarRecord(Base):
    """Replaceable materialization of an exact legacy display source."""

    __tablename__ = "display_sidecar"

    thread_id: Mapped[str] = mapped_column(ForeignKey("thread.thread_id", ondelete="CASCADE"), primary_key=True)
    source_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    projection_version: Mapped[int] = mapped_column(Integer, primary_key=True)
    display_digest: Mapped[str] = mapped_column(String(_DIGEST), nullable=False)


class DisplayIndexRecord(Base):
    """Small exact-source headers; no transcript payloads."""

    __tablename__ = "display_index"

    thread_id: Mapped[str] = mapped_column(ForeignKey("thread.thread_id", ondelete="CASCADE"), primary_key=True)
    source_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    metadata_json: Mapped[str] = mapped_column(Text, nullable=False)


class DisplayLookupRecord(Base):
    """Thin turn, tool, App and compatibility coordinates for one display source."""

    __tablename__ = "display_lookup"
    __table_args__ = (
        ForeignKeyConstraint(
            ("thread_id", "source_id"), ("display_index.thread_id", "display_index.source_id"), ondelete="CASCADE"
        ),
        {"sqlite_with_rowid": False},
    )

    thread_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    source_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    kind: Mapped[str] = mapped_column(String(16), primary_key=True)
    key: Mapped[str] = mapped_column(String(256), primary_key=True)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    detail_json: Mapped[str | None] = mapped_column(Text, nullable=True)


class AcceptedConfigurationRecord(Base):
    __tablename__ = "accepted_configuration"

    generation_digest: Mapped[str] = mapped_column(String(_DIGEST), primary_key=True)
    object_schema_version: Mapped[str] = mapped_column(String(64), nullable=False)
    object_digest: Mapped[str] = mapped_column(String(_DIGEST), nullable=False)
    accepted_at: Mapped[datetime] = mapped_column(UtcDateTime(), nullable=False)


class CurrentConfigurationRecord(Base):
    __tablename__ = "current_configuration"
    __table_args__ = (CheckConstraint("singleton_id = 1", name="singleton"),)

    singleton_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    generation_digest: Mapped[str] = mapped_column(
        String(_DIGEST),
        ForeignKey("accepted_configuration.generation_digest", ondelete="RESTRICT"),
        nullable=False,
    )


class ConfigurationSourceRecord(Base):
    __tablename__ = "configuration_source"

    generation_digest: Mapped[str] = mapped_column(
        String(_DIGEST),
        ForeignKey("accepted_configuration.generation_digest", ondelete="CASCADE"),
        primary_key=True,
    )
    relative_path: Mapped[str] = mapped_column(Text, primary_key=True)
    source_digest: Mapped[str] = mapped_column(String(_DIGEST), nullable=False)
    resource_kind: Mapped[str] = mapped_column(String(64), nullable=False)
    resource_id: Mapped[str | None] = mapped_column(String(_ID), nullable=True)


class ResourceIndexRecord(Base):
    __tablename__ = "resource_index"
    generation_digest: Mapped[str] = mapped_column(
        String(_DIGEST),
        ForeignKey("accepted_configuration.generation_digest", ondelete="CASCADE"),
        primary_key=True,
    )
    relative_path: Mapped[str] = mapped_column(Text, nullable=False)
    resource_kind: Mapped[str] = mapped_column(String(64), primary_key=True)
    resource_id: Mapped[str] = mapped_column(String(_ID), primary_key=True)
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    source_digest: Mapped[str] = mapped_column(String(_DIGEST), nullable=False)
    normalized_digest: Mapped[str] = mapped_column(String(_DIGEST), nullable=False)


class DeletedThreadRecord(Base):
    """Permanent deletion evidence, independent of the removed Thread row."""

    __tablename__ = "deleted_thread"

    thread_id: Mapped[str] = mapped_column(String(_ID), primary_key=True)


class CompactionRecord(Base):
    """Generation outcomes and independent Host settlement, awaiting pruning."""

    __tablename__ = "compaction"
    __table_args__ = (
        CheckConstraint("status IN ('running', 'ready', 'failed')", name="status"),
        CheckConstraint(
            "(settled_at IS NULL AND disposition IS NULL) OR "
            "(settled_at IS NOT NULL AND disposition IS NOT NULL "
            "AND disposition IN ('applied', 'skipped', 'cleared', 'expired'))",
            name="settlement",
        ),
        Index("uq_compaction_unsettled_thread", "thread_id", unique=True, sqlite_where=text("settled_at IS NULL")),
        Index("ix_compaction_retention", "settled_at", "created_at", "operation_id"),
    )

    operation_id: Mapped[str] = mapped_column(String(_ID), primary_key=True)
    thread_id: Mapped[str] = mapped_column(String(_ID), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    payload: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), nullable=False)
    settled_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    disposition: Mapped[str | None] = mapped_column(String(16), nullable=True)


class ToolExecutionHeadRecord(Base):
    """One retained call and its independently settled completion input."""

    __tablename__ = "tool_execution"
    __table_args__ = (
        Index("ix_tool_execution_expiry", "expires_at", "execution_id"),
        Index("ix_tool_execution_pending", "completion_state", "thread_id", "execution_id", "expires_at"),
    )

    execution_id: Mapped[str] = mapped_column(String(_ID), primary_key=True)
    thread_id: Mapped[str] = mapped_column(String(_ID), nullable=False, index=True)
    record_json: Mapped[str] = mapped_column(Text, nullable=False)
    payload_digest: Mapped[str | None] = mapped_column(String(_DIGEST), nullable=True)
    consumed_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    composition_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    terminal: Mapped[bool] = mapped_column(Boolean, nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), nullable=False)
    foreground_released: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    delivery_acknowledged: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    completion_state: Mapped[str] = mapped_column(String(16), nullable=False, default="waiting")


class ConnectorConfigurationRecord(Base):
    """Host-private Connector instance configuration, including plaintext credentials."""

    __tablename__ = "connector_configuration"
    __table_args__ = (
        Index("uq_connector_configuration_group_name", "group_name", unique=True, sqlite_where=text("deleted = 0")),
    )

    connector_id: Mapped[str] = mapped_column(String(_ID), primary_key=True)
    kind: Mapped[str] = mapped_column(String(64), nullable=False)
    enabled: Mapped[bool] = mapped_column(Boolean, nullable=False)
    deliver_to_bot: Mapped[bool] = mapped_column(Boolean, nullable=False)
    selected_events: Mapped[str] = mapped_column(Text, nullable=False)
    settings: Mapped[str] = mapped_column(Text, nullable=False)
    credentials: Mapped[str] = mapped_column(Text, nullable=False)
    name: Mapped[str] = mapped_column(String(128), nullable=False, server_default=text("''"))
    group_name: Mapped[str] = mapped_column(String(32), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    credential_version: Mapped[int] = mapped_column(Integer, nullable=False, server_default="1")
    rules: Mapped[str] = mapped_column(Text, nullable=False, server_default="[]")
    deleted: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="0")


class ConnectorStateRecord(Base):
    __tablename__ = "connector_state"

    connector_id: Mapped[str] = mapped_column(
        String(_ID), ForeignKey("connector_configuration.connector_id", ondelete="CASCADE"), primary_key=True
    )
    key: Mapped[str] = mapped_column(String(128), primary_key=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    value: Mapped[str] = mapped_column(Text, nullable=False)
    deleted: Mapped[bool] = mapped_column(Boolean, nullable=False, server_default="0")


class ConnectorSetupOfferRecord(Base):
    __tablename__ = "connector_setup_offer"

    offer_id: Mapped[str] = mapped_column(String(_ID), primary_key=True)
    thread_id: Mapped[str] = mapped_column(
        String(80), ForeignKey("thread.thread_id", ondelete="CASCADE"), nullable=False, index=True
    )
    payload: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), nullable=False)


class BotInboxRecord(Base):
    __tablename__ = "bot_inbox"
    __table_args__ = (
        CheckConstraint(
            "(source = 'connector' AND connector_id IS NOT NULL AND source_thread_id IS NULL) OR "
            "(source = 'heartbeat' AND connector_id IS NULL AND source_thread_id IS NULL AND event_type = 'heartbeat') OR "
            "(source = 'thread' AND connector_id IS NULL AND source_thread_id IS NOT NULL) OR "
            "(source = 'schedule' AND connector_id IS NULL AND source_thread_id IS NULL AND event_type = 'schedule')",
            name="source",
        ),
        UniqueConstraint("connector_id", "source_event_id", name="connector_source_event"),
        Index("uq_bot_inbox_heartbeat", "source", unique=True, sqlite_where=text("source = 'heartbeat'")),
        Index("uq_bot_inbox_schedule_event", "source_event_id", unique=True, sqlite_where=text("source = 'schedule'")),
        Index("ix_bot_inbox_pending", "created_at", "input_id"),
    )

    input_id: Mapped[str] = mapped_column(String(_ID), primary_key=True)
    source: Mapped[str] = mapped_column(String(16), nullable=False)
    connector_id: Mapped[str | None] = mapped_column(
        String(_ID), ForeignKey("connector_configuration.connector_id", ondelete="CASCADE"), nullable=True
    )
    source_thread_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    source_thread_title: Mapped[str | None] = mapped_column(Text, nullable=True)
    event_type: Mapped[str] = mapped_column(String(128), nullable=False)
    source_event_id: Mapped[str] = mapped_column(String(512), nullable=False)
    text: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), nullable=False)


class ThreadLinkRecord(Base):
    __tablename__ = "thread_link"
    __table_args__ = (CheckConstraint("kind IN ('worktree', 'url')", name="kind"),)

    thread_id: Mapped[str] = mapped_column(
        String(80), ForeignKey("thread.thread_id", ondelete="CASCADE"), primary_key=True
    )
    kind: Mapped[str] = mapped_column(String(16), primary_key=True)
    target: Mapped[str] = mapped_column(Text, primary_key=True)
    label: Mapped[str | None] = mapped_column(Text, nullable=True)
    status_snapshot_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime(), nullable=False)


class BotNoteRecord(Base):
    __tablename__ = "bot_note"
    __table_args__ = (CheckConstraint("length(CAST(content AS BLOB)) BETWEEN 1 AND 16384", name="content_size"),)

    thread_id: Mapped[str] = mapped_column(
        String(80), ForeignKey("thread.thread_id", ondelete="CASCADE"), primary_key=True
    )
    content: Mapped[str] = mapped_column(Text, nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime(), nullable=False)
    last_writer_thread_id: Mapped[str] = mapped_column(String(80), nullable=False)


class InboxItemRecord(Base):
    """One intentional human-facing message posted by an ordinary root Run."""

    __tablename__ = "inbox_item"
    __table_args__ = (
        CheckConstraint("kind IN ('result', 'needs_human', 'milestone')", name="kind"),
        UniqueConstraint("thread_id", "tool_call_id", name="uq_inbox_item_tool_call"),
        CheckConstraint("(tool_call_id IS NULL) <> (sender_app_id IS NULL)", name="sender"),
        Index("ix_inbox_item_open", "done_at", "created_at", "item_id"),
    )

    item_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    thread_id: Mapped[str] = mapped_column(
        String(80), ForeignKey("thread.thread_id", ondelete="CASCADE"), nullable=False
    )
    tool_call_id: Mapped[str | None] = mapped_column(String(_ID), nullable=True)
    sender_app_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    kind: Mapped[Literal["result", "needs_human", "milestone"]] = mapped_column(String(16), nullable=False)
    title: Mapped[str] = mapped_column(String(120), nullable=False)
    message: Mapped[str] = mapped_column(Text, nullable=False)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), nullable=False)
    read_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    done_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)


class BotStateRecord(Base):
    __tablename__ = "bot_state"
    __table_args__ = (CheckConstraint("singleton_id = 1", name="singleton"),)

    singleton_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    payload: Mapped[str] = mapped_column(Text, nullable=False)


class BotInputRecord(Base):
    __tablename__ = "bot_input"

    input_id: Mapped[str] = mapped_column(String(_ID), primary_key=True)
    state: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), nullable=False)
    payload: Mapped[str] = mapped_column(Text, nullable=False)


class BotMessageRecord(Base):
    __tablename__ = "bot_message"
    __table_args__ = (Index("ix_bot_message_created_id", "created_at", "message_id"),)

    message_id: Mapped[str] = mapped_column(String(_ID), primary_key=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), nullable=False)
    payload: Mapped[str] = mapped_column(Text, nullable=False)


class PlannedRestartRecord(Base):
    """The only prepared/claimed update handoff for this local data root."""

    __tablename__ = "planned_restart"
    __table_args__ = (CheckConstraint("singleton_id = 1", name="singleton"),)

    singleton_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    payload: Mapped[str] = mapped_column(Text, nullable=False)


class WebPushKeyRecord(Base):
    __tablename__ = "web_push_key"
    __table_args__ = (CheckConstraint("singleton_id = 1", name="singleton"),)

    singleton_id: Mapped[int] = mapped_column(Integer, primary_key=True)
    private_key: Mapped[str] = mapped_column(Text, nullable=False)


class WebPushSubscriptionRecord(Base):
    __tablename__ = "web_push_subscription"

    subscription_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    endpoint: Mapped[str] = mapped_column(Text, nullable=False)
    p256dh: Mapped[str] = mapped_column(Text, nullable=False)
    auth: Mapped[str] = mapped_column(Text, nullable=False)
    origin: Mapped[str] = mapped_column(Text, nullable=False)
    only_browser_id: Mapped[str | None] = mapped_column(String(40))
    scope: Mapped[Literal["all", "bot", "inbox"]] = mapped_column(String(8), nullable=False, server_default="all")
    language: Mapped[PushLanguage] = mapped_column(String(8), nullable=False, server_default="en")
    last_active_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime(), nullable=False)


class ShareGrantRecord(Base):
    """Revocable guest access; the secret itself is never retained."""

    __tablename__ = "share_grant"
    __table_args__ = (
        CheckConstraint("scope IN ('project', 'thread')", name="scope"),
        CheckConstraint("permission IN ('view', 'prompt')", name="permission"),
    )

    share_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    scope: Mapped[str] = mapped_column(String(16), nullable=False)
    target_id: Mapped[str] = mapped_column(String(_ID), nullable=False, index=True)
    permission: Mapped[str] = mapped_column(String(16), nullable=False)
    token_digest: Mapped[str] = mapped_column(String(_DIGEST), nullable=False)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), nullable=False)
    expires_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    revoked_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)


class ProjectModelPreferenceRecord(Base):
    __tablename__ = "project_model_preference"

    project_id: Mapped[str] = mapped_column(String(_ID), primary_key=True)
    model_id: Mapped[str] = mapped_column(String(_ID), nullable=False)


class CoordinatorRecord(Base):
    __tablename__ = "coordinator"

    thread_id: Mapped[str] = mapped_column(
        String(80), ForeignKey("thread.thread_id", ondelete="RESTRICT"), primary_key=True
    )
    auto_followup: Mapped[bool] = mapped_column(Boolean, nullable=False, default=True, server_default=text("1"))


class CoordinatorWorkerRecord(Base):
    """A managed root conversation; unrelated to subagent execution lineage."""

    __tablename__ = "coordinator_worker"

    worker_thread_id: Mapped[str] = mapped_column(
        String(80), ForeignKey("thread.thread_id", ondelete="CASCADE"), primary_key=True
    )
    coordinator_thread_id: Mapped[str] = mapped_column(
        String(80), ForeignKey("coordinator.thread_id", ondelete="RESTRICT"), nullable=False, index=True
    )


class ThreadRecord(Base):
    __tablename__ = "thread"

    memory_scope: Mapped[str | None] = mapped_column(String(256), nullable=True, unique=True)
    app_id: Mapped[str | None] = mapped_column(String(64), nullable=True)
    app_key: Mapped[str | None] = mapped_column(String(128), nullable=True)
    schedule_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    schedule_occurrence_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    hidden: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("0"))
    thread_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    parent_thread_id: Mapped[str | None] = mapped_column(
        String(80), ForeignKey("thread.thread_id", ondelete="CASCADE"), nullable=True, index=True
    )
    metadata_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    title: Mapped[str | None] = mapped_column(String(512), nullable=True)
    search_text: Mapped[str] = mapped_column(Text, nullable=False, default="", server_default=text("''"))
    first_input: Mapped[str] = mapped_column(String(512), nullable=False, default="", server_default=text("''"))
    latest_input: Mapped[str] = mapped_column(String(2048), nullable=False, default="", server_default=text("''"))
    latest_reply: Mapped[str] = mapped_column(String(2048), nullable=False, default="", server_default=text("''"))
    reply_kind: Mapped[str] = mapped_column(String(16), nullable=False, default="none", server_default="none")
    activity_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True, index=True)
    touched_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True, index=True)
    archived: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    starred: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("0"))
    pinned_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime(), nullable=False, index=True)
    initial_state_schema_version: Mapped[str] = mapped_column(String(64), nullable=False)
    initial_state_digest: Mapped[str] = mapped_column(String(_DIGEST), nullable=False)
    continuation_schema_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    continuation_digest: Mapped[str | None] = mapped_column(String(_DIGEST), nullable=True)
    read_model_digest: Mapped[str | None] = mapped_column(String(_DIGEST), nullable=True)
    read_model_schema_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    read_model_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    git_branch_snapshot: Mapped[str | None] = mapped_column(Text, nullable=True)
    last_execution_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    external_context_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    acp_state_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    unread: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("0"))
    read_state_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    completion_version: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    completion_run_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    completion_digest: Mapped[str | None] = mapped_column(String(_DIGEST), nullable=True)
    completed_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)


Index(
    "uq_thread_schedule_occurrence",
    ThreadRecord.schedule_occurrence_id,
    unique=True,
    sqlite_where=text("schedule_occurrence_id IS NOT NULL"),
)

Index(
    "uq_thread_app_key",
    ThreadRecord.app_id,
    ThreadRecord.app_key,
    unique=True,
    sqlite_where=text("app_id IS NOT NULL AND app_key IS NOT NULL"),
)

Index(
    "ix_thread_root_touched",
    func.coalesce(ThreadRecord.touched_at, ThreadRecord.created_at).desc(),
    ThreadRecord.thread_id.desc(),
    sqlite_where=text("+memory_scope IS NULL AND +parent_thread_id IS NULL AND hidden IS 0"),
)

Index(
    "ix_thread_unread",
    ThreadRecord.memory_scope,
    ThreadRecord.unread,
    ThreadRecord.parent_thread_id,
    ThreadRecord.archived,
    ThreadRecord.updated_at,
    ThreadRecord.thread_id,
    sqlite_where=text(
        "unread = 1 AND memory_scope IS NULL AND parent_thread_id IS NULL AND archived IS 0 AND hidden IS 0"
    ),
)

Index(
    "ix_thread_pinned",
    ThreadRecord.pinned_at.desc(),
    ThreadRecord.thread_id.desc(),
    sqlite_where=text(
        "pinned_at IS NOT NULL AND +memory_scope IS NULL AND +parent_thread_id IS NULL AND archived IS 0 AND hidden IS 0"
    ),
)


class ThreadRunRecord(Base):
    """Retained execution and output for an opted-in root Run."""

    __tablename__ = "thread_run"

    run_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    thread_id: Mapped[str] = mapped_column(
        String(80), ForeignKey("thread.thread_id", ondelete="CASCADE"), nullable=False, index=True
    )
    execution_json: Mapped[str] = mapped_column(Text, nullable=False)
    output_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    schedule_origin_json: Mapped[str | None] = mapped_column(Text, nullable=True)


class ScheduleRecord(Base):
    __tablename__ = "schedule"
    __table_args__ = (
        CheckConstraint(
            "(target_mode = 'thread' AND target_thread_id IS NOT NULL AND project_id IS NULL "
            "AND agent_id IS NULL AND model_id IS NULL) OR "
            "(target_mode = 'new_thread' AND target_thread_id IS NULL AND agent_id IS NOT NULL)",
            name="target",
        ),
        CheckConstraint(
            "(rule_kind = 'cron' AND cron_expression IS NOT NULL AND timezone IS NOT NULL "
            "AND interval_seconds IS NULL AND interval_anchor_at IS NULL AND once_at IS NULL) OR "
            "(rule_kind = 'interval' AND cron_expression IS NULL AND timezone IS NULL "
            "AND interval_seconds IS NOT NULL AND interval_anchor_at IS NOT NULL AND once_at IS NULL) OR "
            "(rule_kind = 'once' AND cron_expression IS NULL AND timezone IS NULL "
            "AND interval_seconds IS NULL AND interval_anchor_at IS NULL AND once_at IS NOT NULL "
            "AND max_runs IS NULL AND expires_at IS NULL)",
            name="rule",
        ),
        CheckConstraint("interval_seconds >= 60", name="interval_minimum"),
        CheckConstraint("max_runs > 0", name="max_runs_positive"),
        CheckConstraint("run_count >= 0 AND failure_streak >= 0 AND version > 0", name="counts"),
        CheckConstraint("max_lateness_seconds BETWEEN 60 AND 86400", name="max_lateness"),
        CheckConstraint("created_via IN ('webui', 'agent')", name="created_via"),
        CheckConstraint("status IN ('enabled', 'paused', 'completed')", name="status"),
        Index("ix_schedule_due", "status", "next_at", "schedule_id"),
        Index("ix_schedule_target_status", "target_thread_id", "status"),
        Index("ix_schedule_expires_at", "expires_at"),
    )

    schedule_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    name: Mapped[str] = mapped_column(String(256), nullable=False)
    prompt: Mapped[str] = mapped_column(Text, nullable=False)
    target_mode: Mapped[str] = mapped_column(String(16), nullable=False)
    target_thread_id: Mapped[str | None] = mapped_column(
        String(80), ForeignKey("thread.thread_id", ondelete="CASCADE"), nullable=True
    )
    project_id: Mapped[str | None] = mapped_column(String(_ID), nullable=True)
    agent_id: Mapped[str | None] = mapped_column(String(_ID), nullable=True)
    model_id: Mapped[str | None] = mapped_column(String(_ID), nullable=True)
    created_via: Mapped[str] = mapped_column(String(16), nullable=False)
    created_by_thread_id: Mapped[str | None] = mapped_column(
        String(80), ForeignKey("thread.thread_id", ondelete="SET NULL"), nullable=True
    )
    rule_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    cron_expression: Mapped[str | None] = mapped_column(String(256), nullable=True)
    timezone: Mapped[str | None] = mapped_column(String(128), nullable=True)
    interval_seconds: Mapped[int | None] = mapped_column(Integer, nullable=True)
    interval_anchor_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    once_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    next_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    last_processed_fire_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    expires_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    max_runs: Mapped[int | None] = mapped_column(Integer, nullable=True)
    run_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    failure_streak: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    max_lateness_seconds: Mapped[int] = mapped_column(Integer, nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime(), nullable=False)
    delete_requested_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)


class ScheduleOccurrenceRecord(Base):
    __tablename__ = "schedule_occurrence"
    __table_args__ = (
        CheckConstraint("trigger IN ('timer', 'manual')", name="trigger"),
        CheckConstraint(
            "(status IN ('dispatching', 'running', 'suspended') AND finished_at IS NULL) OR "
            "(status IN ('succeeded', 'quiet', 'failed', 'cancelled', 'skipped') AND finished_at IS NOT NULL)",
            name="lifecycle",
        ),
        CheckConstraint("revision > 0 AND read_revision BETWEEN 0 AND revision", name="revisions"),
        Index("uq_schedule_timer_slot", "schedule_id", "due_at", unique=True, sqlite_where=text("trigger = 'timer'")),
        Index("uq_schedule_unfinished", "schedule_id", unique=True, sqlite_where=text("finished_at IS NULL")),
        Index("ix_schedule_occurrence_thread", "thread_id", "finished_at"),
    )

    occurrence_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    schedule_id: Mapped[str] = mapped_column(
        String(80), ForeignKey("schedule.schedule_id", ondelete="CASCADE"), nullable=False
    )
    trigger: Mapped[str] = mapped_column(String(16), nullable=False)
    due_at: Mapped[datetime] = mapped_column(UtcDateTime(), nullable=False)
    covered_from_at: Mapped[datetime] = mapped_column(UtcDateTime(), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False)
    reason: Mapped[str | None] = mapped_column(String(64), nullable=True)
    thread_id: Mapped[str | None] = mapped_column(
        String(80), ForeignKey("thread.thread_id", ondelete="SET NULL"), nullable=True
    )
    receipt_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    run_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    continuation_digest: Mapped[str | None] = mapped_column(String(_DIGEST), nullable=True)
    name_snapshot: Mapped[str] = mapped_column(String(256), nullable=False)
    started_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    finished_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    revision: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    read_revision: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    error_code: Mapped[str | None] = mapped_column(String(64), nullable=True)
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True)


Index(
    "ix_schedule_occurrence_history",
    ScheduleOccurrenceRecord.schedule_id,
    ScheduleOccurrenceRecord.due_at.desc(),
    ScheduleOccurrenceRecord.occurrence_id.desc(),
)


class LiveTranscriptHeadRecord(Base):
    """Voice transcript authority, independent of ordinary execution checkpoints."""

    __tablename__ = "live_transcript_head"

    thread_id: Mapped[str] = mapped_column(
        String(80), ForeignKey("thread.thread_id", ondelete="CASCADE"), primary_key=True
    )
    object_schema_version: Mapped[str] = mapped_column(String(64), nullable=False)
    logical_digest: Mapped[str] = mapped_column(String(_DIGEST), nullable=False)


class ThreadWorkRecord(Base):
    """Small, replaceable work projection independent of transcript indexes."""

    __tablename__ = "thread_work"

    thread_id: Mapped[str] = mapped_column(
        String(80), ForeignKey("thread.thread_id", ondelete="CASCADE"), primary_key=True
    )
    source_id: Mapped[str] = mapped_column(String(80), nullable=False)
    object_schema_version: Mapped[str] = mapped_column(String(64), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    summary_json: Mapped[str] = mapped_column(Text, nullable=False)
    tasks_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    notes_json: Mapped[str | None] = mapped_column(Text, nullable=True)


class ThreadInspectionRecord(Base):
    """Rebuildable inspection index for one exact selected Thread source."""

    __tablename__ = "thread_inspection"

    thread_id: Mapped[str] = mapped_column(
        String(80), ForeignKey("thread.thread_id", ondelete="CASCADE"), primary_key=True
    )
    source_id: Mapped[str] = mapped_column(String(80), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    sealed_prefix_digest: Mapped[str | None] = mapped_column(String(64))
    message_count: Mapped[int] = mapped_column(Integer, nullable=False)
    turn_count: Mapped[int] = mapped_column(Integer, nullable=False)
    metadata_json: Mapped[str] = mapped_column(Text, nullable=False)
    payload_bytes: Mapped[int] = mapped_column(Integer, nullable=False, default=0, server_default="0")
    accessed_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True, index=True)


class TranscriptEntryRecord(Base):
    __tablename__ = "transcript_entry"
    __table_args__ = (Index("ix_transcript_entry_title", "thread_id", "has_title_context", "position"),)

    thread_id: Mapped[str] = mapped_column(
        String(80), ForeignKey("thread_inspection.thread_id", ondelete="CASCADE"), primary_key=True
    )
    position: Mapped[int] = mapped_column(Integer, primary_key=True)
    value_zstd: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    value_digest: Mapped[str] = mapped_column(String(32), nullable=False)
    has_title_context: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("0"))


class TranscriptToolCallRecord(Base):
    """Narrow index from tool_call_id to transcript entry position within a Thread."""

    __tablename__ = "transcript_tool_call"
    __table_args__ = (Index("ix_transcript_tool_call_position", "thread_id", "position"),)

    thread_id: Mapped[str] = mapped_column(
        String(80), ForeignKey("thread_inspection.thread_id", ondelete="CASCADE"), primary_key=True
    )
    tool_call_id: Mapped[str] = mapped_column(String(256), primary_key=True)
    position: Mapped[int] = mapped_column(Integer, primary_key=True)


class TranscriptTurnRecord(Base):
    __tablename__ = "transcript_turn"
    __table_args__ = (Index("ix_transcript_turn_input", "thread_id", "input_position"),)

    thread_id: Mapped[str] = mapped_column(
        String(80), ForeignKey("thread_inspection.thread_id", ondelete="CASCADE"), primary_key=True
    )
    position: Mapped[int] = mapped_column(Integer, primary_key=True)
    turn_id: Mapped[str] = mapped_column(Text, nullable=False)
    input_position: Mapped[int] = mapped_column(Integer, nullable=False)
    end_position: Mapped[int] = mapped_column(Integer, nullable=False)
    value_json: Mapped[str] = mapped_column(Text, nullable=False)


class WebuiDraftRecord(Base):
    """Current bounded editing state, independent of Thread execution configuration."""

    __tablename__ = "webui_draft"
    __table_args__ = (
        CheckConstraint("length(document_update) + length(options_update) <= 524288", name="document_size"),
    )

    thread_id: Mapped[str] = mapped_column(
        String(80), ForeignKey("thread.thread_id", ondelete="CASCADE"), primary_key=True
    )
    draft_id: Mapped[str] = mapped_column(String(100), nullable=False)
    document_update: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    options_update: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    unsent_since: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime(), nullable=False, index=True)


class WebuiNewDraftRecord(Base):
    """Pre-Thread shared WebUI draft decoupled from Thread listings and execution."""

    __tablename__ = "webui_new_draft"
    __table_args__ = (
        CheckConstraint("length(document_update) + length(options_update) <= 524288", name="document_size"),
        CheckConstraint("config_version >= 1", name="config_version"),
        CheckConstraint("attachment_count >= 0", name="attachment_count"),
    )

    draft_id: Mapped[str] = mapped_column(String(100), primary_key=True)
    document_update: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    options_update: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)
    defaults_json: Mapped[str] = mapped_column(Text, nullable=False, default="{}")
    config_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    coordinator: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    coordinator_thread_id: Mapped[str | None] = mapped_column(String(80), nullable=True, index=True)
    acp_options_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    preview_text: Mapped[str] = mapped_column(Text, nullable=False, default="")
    attachment_count: Mapped[int] = mapped_column(Integer, nullable=False, default=0)
    unsent_since: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    converted_thread_id: Mapped[str | None] = mapped_column(String(80), nullable=True, unique=True)
    converted_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    discarded_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)
    conversion_source_id: Mapped[str | None] = mapped_column(String(80), nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime(), nullable=False, index=True)


class ThreadConfigurationRecord(Base):
    __tablename__ = "thread_configuration"
    __table_args__ = (
        CheckConstraint("version >= 1", name="version"),
        CheckConstraint(
            "working_directory_mode IN ('custom', 'project', 'coordinator', 'legacy')",
            name="working_directory_mode",
        ),
        CheckConstraint(
            "agent_source_kind IN ('agent', 'markdown', 'memory', 'live', 'bot', 'dynamic', 'acp_agent', 'app', 'computer')",
            name="agent_source_kind",
        ),
    )

    thread_id: Mapped[str] = mapped_column(
        String(80), ForeignKey("thread.thread_id", ondelete="CASCADE"), primary_key=True
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    project_id: Mapped[str | None] = mapped_column(String(_ID), nullable=True)
    agent_source_kind: Mapped[str] = mapped_column(String(16), nullable=False)
    agent_source_id: Mapped[str] = mapped_column(String(_ID), nullable=False)
    default_model_id: Mapped[str | None] = mapped_column(String(_ID), nullable=True)
    model_controls_json: Mapped[str] = mapped_column(Text, nullable=False, server_default="{}")
    environment_profile_id: Mapped[str] = mapped_column(String(_ID), nullable=False)
    working_directory_mode: Mapped[str] = mapped_column(String(16), nullable=False, server_default="custom")
    local_roots_json: Mapped[str] = mapped_column(Text, nullable=False, server_default="[]")
    environment_bindings_json: Mapped[str] = mapped_column(Text, nullable=False, server_default="[]")
    default_environment: Mapped[str | None] = mapped_column(String(63), nullable=True)
    harness_plugin_ids_json: Mapped[str] = mapped_column(Text, nullable=False)
    environment_run_extension_ids_json: Mapped[str] = mapped_column(Text, nullable=False)
    mcp_server_ids_json: Mapped[str] = mapped_column(Text, nullable=False)


class ChildExecutionRecord(Base):
    __tablename__ = "child_execution"
    __table_args__ = (
        CheckConstraint("segment_index >= 0", name="segment_index"),
        CheckConstraint("status IN ('running', 'succeeded', 'failed', 'cancelled', 'lost')", name="status"),
        CheckConstraint(
            "(segment_index = 0 AND resumed_from IS NULL) OR (segment_index > 0 AND resumed_from IS NOT NULL)",
            name="resume_link",
        ),
        UniqueConstraint("child_thread_id", "segment_index", name="segment"),
        Index("ix_child_execution_parent_status", "parent_thread_id", "status", "execution_id"),
    )

    execution_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    parent_thread_id: Mapped[str] = mapped_column(
        String(80), ForeignKey("thread.thread_id", ondelete="CASCADE"), nullable=False, index=True
    )
    child_thread_id: Mapped[str] = mapped_column(
        String(80), ForeignKey("thread.thread_id", ondelete="CASCADE"), nullable=False, index=True
    )
    child_run_id: Mapped[str] = mapped_column(String(80), nullable=False)
    segment_index: Mapped[int] = mapped_column(Integer, nullable=False)
    run_composition_schema_version: Mapped[str] = mapped_column(String(64), nullable=False)
    run_composition_digest: Mapped[str] = mapped_column(String(_DIGEST), nullable=False)
    status: Mapped[str] = mapped_column(String(16), nullable=False, index=True)
    selected_checkpoint_schema_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    selected_checkpoint_digest: Mapped[str | None] = mapped_column(String(_DIGEST), nullable=True)
    resumed_from: Mapped[str | None] = mapped_column(
        String(80), ForeignKey("child_execution.execution_id", ondelete="RESTRICT"), nullable=True, unique=True
    )
    failure_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    created_at: Mapped[datetime] = mapped_column(UtcDateTime(), nullable=False)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime(), nullable=False)
    completed_at: Mapped[datetime | None] = mapped_column(UtcDateTime(), nullable=True)


class McpOAuthRecord(Base):
    """App-private registration and grant; references alone enter captured recipes."""

    __tablename__ = "mcp_oauth"
    __table_args__ = (
        UniqueConstraint("owner", name="owner"),
        CheckConstraint("credential_version >= 0", name="credential_version"),
    )

    binding_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    owner: Mapped[str] = mapped_column(Text, nullable=False)
    configuration_digest: Mapped[str] = mapped_column(String(_DIGEST), nullable=False)
    generation: Mapped[str] = mapped_column(String(80), nullable=False)
    credential_version: Mapped[int] = mapped_column(Integer, nullable=False)
    refresh_pending: Mapped[bool] = mapped_column(Boolean, nullable=False)
    bundle_json: Mapped[str | None] = mapped_column(Text, nullable=True)


class UsageModelRecord(Base):
    """The configured Model resource selected by an immutable Harness UI recipe."""

    __tablename__ = "usage_model"
    recipe_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    model_id: Mapped[str | None] = mapped_column(String(128))
    route: Mapped[str | None] = mapped_column(String(512))


class ThreadUsageRecord(Base):
    """First observed canonical usage scope or legacy fact header within one root Thread family."""

    __tablename__ = "thread_usage"
    __table_args__ = (
        UniqueConstraint("root_thread_id", "record_id", name="identity"),
        Index("ix_thread_usage_unindexed", "sequence", sqlite_where=text("indexed_through IS NULL")),
    )

    # NULL means this retained envelope still needs projection after an upgrade.
    indexed_through: Mapped[datetime | None] = mapped_column(UtcDateTime())

    sequence: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    root_thread_id: Mapped[str] = mapped_column(
        String(80), ForeignKey("thread.thread_id", ondelete="CASCADE"), nullable=False, index=True
    )
    origin_thread_id: Mapped[str] = mapped_column(
        String(80), ForeignKey("thread.thread_id", ondelete="CASCADE"), nullable=False, index=True
    )
    record_id: Mapped[str] = mapped_column(String(128), nullable=False)
    run_id: Mapped[str] = mapped_column(String(256), nullable=False)
    descendant: Mapped[bool] = mapped_column(Boolean, nullable=False)
    # Compact UsageScope + observed_through JSON for scopes; NULL for legacy single-record facts.
    scope_json: Mapped[str | None] = mapped_column(Text, nullable=True)
    observed_at: Mapped[datetime] = mapped_column(UtcDateTime(), nullable=False)


class ThreadUsageEntryRecord(Base):
    """Normalized, Zstd-compressed usage contribution owned by one thread_usage header."""

    __tablename__ = "thread_usage_entry"
    __table_args__ = (
        Index("ix_thread_usage_entry_root_record", "root_thread_id", "record_id", "usage_sequence"),
        Index(
            "ix_thread_usage_entry_root_run_primary",
            "root_thread_id",
            "run_id",
            "is_root_primary",
            "usage_sequence",
            "ordinal",
        ),
        Index("ix_thread_usage_entry_root_primary", "root_thread_id", "is_root_primary", "usage_sequence", "ordinal"),
    )

    usage_sequence: Mapped[int] = mapped_column(
        Integer, ForeignKey("thread_usage.sequence", ondelete="CASCADE"), primary_key=True
    )
    record_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    ordinal: Mapped[int] = mapped_column(Integer, nullable=False)
    root_thread_id: Mapped[str] = mapped_column(String(80), nullable=False)
    kind: Mapped[str] = mapped_column(String(16), nullable=False)
    run_id: Mapped[str] = mapped_column(String(256), nullable=False)
    agent_instance_id: Mapped[str] = mapped_column(String(256), nullable=False)
    is_root_primary: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False, server_default=text("0"))
    summary_json: Mapped[str] = mapped_column(Text, nullable=False)
    payload_zstd: Mapped[bytes] = mapped_column(LargeBinary, nullable=False)


class UsageFactRecord(Base):
    """Winning contribution; receipt identities have no response day and are not charged here."""

    __tablename__ = "usage_fact"
    __table_args__ = (Index("ix_usage_fact_root_day", "root_thread_id", "day"),)

    root_thread_id: Mapped[str] = mapped_column(String(80), primary_key=True)
    record_id: Mapped[str] = mapped_column(String(128), primary_key=True)
    sequence: Mapped[int] = mapped_column(ForeignKey("thread_usage.sequence", ondelete="CASCADE"), index=True)
    day: Mapped[date | None] = mapped_column(index=True)
    recipe_id: Mapped[str | None]
    model_key: Mapped[str | None]
    model_label: Mapped[str | None]
    input_tokens: Mapped[int]
    output_tokens: Mapped[int]
    cache_read_tokens: Mapped[int]
    cache_write_tokens: Mapped[int]
    cost: Mapped[str | None]


class EnvdSessionBindingRecord(Base):
    __tablename__ = "envd_session_binding"

    thread_id: Mapped[str] = mapped_column(
        String(80), ForeignKey("thread.thread_id", ondelete="CASCADE"), primary_key=True
    )
    device_key: Mapped[str] = mapped_column(String(200), primary_key=True)
    head_json: Mapped[str] = mapped_column(Text, nullable=False)


class EnvironmentBindingRecord(Base):
    __tablename__ = "environment_binding"
    __table_args__ = (
        CheckConstraint(
            "(state_digest IS NULL AND state_schema_version IS NULL) OR "
            "(state_digest IS NOT NULL AND state_schema_version IS NOT NULL)",
            name="state_reference",
        ),
    )

    thread_id: Mapped[str] = mapped_column(
        String(80), ForeignKey("thread.thread_id", ondelete="CASCADE"), primary_key=True
    )
    environment_profile_id: Mapped[str] = mapped_column(String(_ID), primary_key=True)
    profile_digest: Mapped[str] = mapped_column(String(_DIGEST), primary_key=True)
    adapter_key: Mapped[str] = mapped_column(String(200), primary_key=True)
    normalized_root: Mapped[str] = mapped_column(Text, primary_key=True)
    device_id: Mapped[str] = mapped_column(String(_ID), primary_key=True, server_default=text("''"))
    alias: Mapped[str] = mapped_column(String(63), primary_key=True, server_default=text("''"))
    state_schema_version: Mapped[str | None] = mapped_column(String(64), nullable=True)
    state_digest: Mapped[str | None] = mapped_column(String(_DIGEST), nullable=True)
    updated_at: Mapped[datetime] = mapped_column(UtcDateTime(), nullable=False)


__all__ = [
    "AcceptedConfigurationRecord",
    "ChildExecutionRecord",
    "ConfigurationSourceRecord",
    "CurrentConfigurationRecord",
    "EnvironmentBindingRecord",
    "ResourceIndexRecord",
    "ThreadConfigurationRecord",
    "ThreadRecord",
    "ThreadUsageRecord",
]
