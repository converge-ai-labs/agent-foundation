"""Sessions, threads, queued input, runs, their display pages, attempts and usage facts.

Per-row states are CHECK constraints. Rules comparing old and new values (legal transitions, frozen
selections, immutable facts) and cross-row pointer agreement are the triggers declared with each table.
"""

from datetime import datetime
from typing import Any

from a13n_harness import PrivateNetworkAccess
from sqlalchemy import (
    BigInteger,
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
from sqlalchemy.dialects.postgresql import JSON, JSONB, TSVECTOR
from sqlalchemy.orm import Mapped, mapped_column

from a13n_service.app_provenance import AppOwned, app_context_requires_owner, guard_app_provenance
from a13n_service.infra.db import Base, Stamped, immutable, rules, trigger
from a13n_service.runs.schemas import EntryStatus, RunStatus

_TOUCH_THREADS = """
CREATE FUNCTION touch_threads() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    -- The thread version is the change signal for every visible inbox change; stamp_resource bumps it.
    UPDATE threads SET updated_at = clock_timestamp() WHERE id IN (SELECT DISTINCT thread_id FROM changed);
    RETURN NULL;
END $$
"""


def _thread_pointer_check(table: str) -> str:
    return (
        f"CREATE CONSTRAINT TRIGGER check_thread_pointers AFTER INSERT OR UPDATE ON {table}"
        " DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_thread_pointers()"
    )


_CHECK_THREAD_POINTERS = """
CREATE FUNCTION check_thread_pointers() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE t threads; target text;
BEGIN
    IF TG_TABLE_NAME = 'threads' THEN target := NEW.id; ELSE target := NEW.thread_id; END IF;
    SELECT * INTO t FROM threads WHERE id = target;
    IF t.current_run_id IS DISTINCT FROM (
            SELECT id FROM runs WHERE thread_id = target AND status IN ('accepted', 'running'))
        OR (t.last_run_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM runs WHERE id = t.last_run_id AND sealed_at IS NOT NULL))
    THEN RAISE EXCEPTION 'thread % run pointers disagree with run status', target; END IF;
    RETURN NULL;
END $$
"""


class SessionRow(AppOwned, Stamped, Base):
    __tablename__ = "sessions"
    __table_args__ = (
        app_context_requires_owner(),
        Index("ix_sessions_workspace_updated", "workspace_id", "updated_at", "id"),
        CheckConstraint("private_network_access IN ('deny', 'allow_local')", name="private_network_access"),
        CheckConstraint("purpose IN ('conversation', 'memory_organization')", name="purpose"),
        UniqueConstraint("workspace_id", "id"),
        ForeignKeyConstraint(["organization_id", "workspace_id"], ["workspaces.organization_id", "workspaces.id"]),
        ForeignKeyConstraint(
            ["workspace_id", "id", "last_run_id"],
            ["runs.workspace_id", "runs.session_id", "runs.id"],
            name="fk_sessions_last_run",
            use_alter=True,
        ),
        # A run's acceptance updates the session but not its version, so label edits keep their ETag.
        rules(guard_app_provenance("sessions", "app_id", "app_context"), unversioned=("last_run_id", "updated_at")),
    )
    id: Mapped[str] = mapped_column(String(72), primary_key=True)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"))
    workspace_id: Mapped[str]
    auto_recreate_lost_environment: Mapped[bool] = mapped_column(server_default=text("true"))
    private_network_access: Mapped[PrivateNetworkAccess | None] = mapped_column(String(11))
    title: Mapped[str | None] = mapped_column(String(256))
    origin: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    labels: Mapped[dict] = mapped_column(JSONB)
    created_by_id: Mapped[str] = mapped_column(ForeignKey("principals.id"))
    memory: Mapped[dict] = mapped_column(JSONB, default=dict, server_default=text("'{}'::jsonb"))
    purpose: Mapped[str] = mapped_column(String, default="conversation", server_default=text("'conversation'"))
    # The most recently accepted business run: maintenance never replaces this preview.
    last_run_id: Mapped[str | None] = mapped_column(String(72))


class ThreadRow(AppOwned, Stamped, Base):
    __tablename__ = "threads"
    __table_args__ = (
        app_context_requires_owner(),
        Index("ix_threads_session_created", "workspace_id", "session_id", "created_at", "id"),
        UniqueConstraint("workspace_id", "id"),
        UniqueConstraint("workspace_id", "session_id", "id"),
        UniqueConstraint("workspace_id", "session_id", "schedule_occurrence_id", "id"),
        ForeignKeyConstraint(
            ["workspace_id", "session_id", "schedule_occurrence_id"],
            ["schedule_occurrences.workspace_id", "schedule_occurrences.session_id", "schedule_occurrences.id"],
            name="fk_threads_schedule_occurrence",
            use_alter=True,
        ),
        Index("ix_threads_schedule_occurrence", "workspace_id", "schedule_occurrence_id", "created_at", "id"),
        CheckConstraint("origin <> 'fork' OR schedule_occurrence_id IS NULL", name="fork_schedule"),
        ForeignKeyConstraint(["organization_id", "workspace_id"], ["workspaces.organization_id", "workspaces.id"]),
        ForeignKeyConstraint(["workspace_id", "session_id"], ["sessions.workspace_id", "sessions.id"]),
        ForeignKeyConstraint(
            ["workspace_id", "session_id", "origin_thread_id"],
            ["threads.workspace_id", "threads.session_id", "threads.id"],
            name="fk_threads_origin_thread",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "session_id", "origin_run_id"],
            ["runs.workspace_id", "runs.session_id", "runs.id"],
            name="fk_threads_origin_run",
            use_alter=True,
        ),
        *(
            ForeignKeyConstraint(
                ["id", pointer],
                ["runs.thread_id", "runs.id"],
                name=f"fk_threads_{pointer}",
                use_alter=True,
                deferrable=True,
                initially="DEFERRED",
            )
            for pointer in ("current_run_id", "last_run_id")
        ),
        CheckConstraint("purpose IN ('conversation', 'memory_organization')", name="purpose"),
        CheckConstraint("purpose = 'conversation' OR origin = 'new'", name="purpose_origin"),
        CheckConstraint("origin IN ('new', 'fork', 'child')", name="origin"),
        CheckConstraint(
            "(origin = 'new' AND origin_thread_id IS NULL AND origin_run_id IS NULL AND origin_tool_call_id IS NULL)"
            " OR (origin = 'fork' AND origin_thread_id IS NOT NULL AND origin_run_id IS NOT NULL"
            " AND origin_tool_call_id IS NULL)"
            " OR (origin = 'child' AND origin_thread_id IS NOT NULL AND origin_run_id IS NOT NULL"
            " AND origin_tool_call_id IS NOT NULL)",
            name="origin_links",
        ),
        CheckConstraint("(origin = 'child') = (subagent IS NOT NULL)", name="subagent"),
        CheckConstraint("agent_snapshot IS NULL OR origin IN ('child', 'fork')", name="agent_snapshot"),
        CheckConstraint("origin = 'new' OR message_history::jsonb = '[]'::jsonb", name="imported_history"),
        # A spawn is identified by its tool call, so the parent's recovery finds the same child thread.
        Index(
            "uq_threads_child_origin",
            "origin_run_id",
            "origin_tool_call_id",
            unique=True,
            postgresql_where=text("origin = 'child'"),
        ),
        # A parent's child threads in the order they were spawned, which its subagent tools page through.
        Index(
            "ix_threads_children",
            "origin_thread_id",
            "created_at",
            "id",
            postgresql_where=text("origin = 'child'"),
        ),
        # advance_threads evidence: idle threads; the sweep then excludes those whose last run waits or paused them.
        Index("ix_threads_advanceable", "id", postgresql_where=text("current_run_id IS NULL AND archived_at IS NULL")),
        rules(
            guard_app_provenance("threads", "app_id", "app_context"),
            _CHECK_THREAD_POINTERS,
            _thread_pointer_check("threads"),
            # Tables whose statements change a thread's inbox or mounts share one version bump.
            _TOUCH_THREADS,
            """
            CREATE FUNCTION guard_thread_history() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF NEW.message_history::text IS DISTINCT FROM OLD.message_history::text
                THEN RAISE EXCEPTION 'thread initial history is immutable'; END IF;
                IF NEW.agent_snapshot IS DISTINCT FROM OLD.agent_snapshot
                THEN RAISE EXCEPTION 'thread agent snapshot is immutable'; END IF;
                IF NEW.schedule_occurrence_id IS DISTINCT FROM OLD.schedule_occurrence_id
                THEN RAISE EXCEPTION 'thread schedule occurrence is immutable'; END IF;
                RETURN NEW;
            END $$
            """,
            trigger("threads", "guard_thread_history"),
        ),
    )
    id: Mapped[str] = mapped_column(String(72), primary_key=True)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"))
    workspace_id: Mapped[str]
    session_id: Mapped[str]
    schedule_occurrence_id: Mapped[str | None] = mapped_column(String(72))
    purpose: Mapped[str] = mapped_column(default="conversation", server_default="conversation")
    origin: Mapped[str]
    origin_thread_id: Mapped[str | None]
    origin_run_id: Mapped[str | None] = mapped_column(String(72))
    origin_tool_call_id: Mapped[str | None]
    # JSON preserves nested key order: native tool parts render objects into model-visible strings.
    # Imported model context is immutable and distinct from checkpoints and executed facts.
    message_history: Mapped[list] = mapped_column(
        JSON, default=list, server_default=text("'[]'::jsonb"), deferred=True, deferred_raiseload=True
    )
    # The name of the async subagent edge that spawned a child thread, as its parent's graph declared it then.
    subagent: Mapped[str | None]
    agent_snapshot: Mapped[dict | None] = mapped_column(JSONB)
    # current: accepted or running. last: most recently sealed, the history a successor continues.
    current_run_id: Mapped[str | None] = mapped_column(String(72))
    last_run_id: Mapped[str | None] = mapped_column(String(72))
    mcp_headers: Mapped[dict] = mapped_column(JSONB)
    execution: Mapped[dict | None] = mapped_column(JSONB)
    labels: Mapped[dict] = mapped_column(JSONB)
    archived_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class ThreadObjectRow(Base):
    """Private immutable content with Thread-scoped retention and cleanup ownership."""

    __tablename__ = "thread_objects"
    __table_args__ = (
        ForeignKeyConstraint(["organization_id", "workspace_id"], ["workspaces.organization_id", "workspaces.id"]),
        ForeignKeyConstraint(["workspace_id", "thread_id"], ["threads.workspace_id", "threads.id"]),
        CheckConstraint("retention IN ('pending', 'temporary', 'stored', 'deleted')", name="retention"),
        CheckConstraint("size >= 0", name="size"),
        UniqueConstraint("content_ref"),
        Index("ix_thread_objects_lru", "thread_id", "retention", "accessed_at", "id"),
        Index("ix_thread_objects_cleanup", "retention", "created_at"),
        rules(
            """
            CREATE FUNCTION guard_thread_objects() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF ROW(NEW.id, NEW.organization_id, NEW.workspace_id, NEW.thread_id, NEW.content_ref,
                       NEW.digest, NEW.size, NEW.content_type, NEW.name, NEW.created_at)
                   IS DISTINCT FROM ROW(OLD.id, OLD.organization_id, OLD.workspace_id, OLD.thread_id, OLD.content_ref,
                                        OLD.digest, OLD.size, OLD.content_type, OLD.name, OLD.created_at)
                THEN RAISE EXCEPTION 'thread object identity and content are immutable'; END IF;
                IF NOT (NEW.retention = OLD.retention
                    OR (OLD.retention = 'pending' AND NEW.retention IN ('temporary', 'deleted'))
                    OR (OLD.retention = 'temporary' AND NEW.retention IN ('stored', 'deleted'))
                    OR (OLD.retention = 'stored' AND NEW.retention = 'deleted'))
                THEN RAISE EXCEPTION 'invalid thread object retention transition'; END IF;
                RETURN NEW;
            END $$
            """,
            trigger("thread_objects", "guard_thread_objects"),
        ),
    )
    id: Mapped[str] = mapped_column(String(72), primary_key=True)
    organization_id: Mapped[str]
    workspace_id: Mapped[str]
    thread_id: Mapped[str]
    content_ref: Mapped[str]
    digest: Mapped[str] = mapped_column(String(64))
    size: Mapped[int] = mapped_column(BigInteger)
    content_type: Mapped[str]
    name: Mapped[str | None]
    retention: Mapped[str]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    accessed_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class CompactionRow(Base):
    """One detached generation and its independent checkpoint settlement."""

    __tablename__ = "compactions"
    __table_args__ = (
        ForeignKeyConstraint(["organization_id", "workspace_id"], ["workspaces.organization_id", "workspaces.id"]),
        ForeignKeyConstraint(["workspace_id", "thread_id"], ["threads.workspace_id", "threads.id"]),
        ForeignKeyConstraint(["thread_id", "run_id"], ["runs.thread_id", "runs.id"]),
        ForeignKeyConstraint(["run_id", "attempt_id"], ["run_attempts.run_id", "run_attempts.id"]),
        CheckConstraint("status IN ('running', 'ready', 'failed')", name="status"),
        CheckConstraint("(status = 'running') = (completed_at IS NULL)", name="completed"),
        CheckConstraint("(status = 'ready') = (result_ref IS NOT NULL)", name="result"),
        CheckConstraint("(settled_at IS NULL) = (disposition IS NULL)", name="settlement"),
        CheckConstraint("disposition IN ('applied', 'skipped', 'archived', 'expired')", name="disposition"),
        Index("uq_compactions_unsettled", "thread_id", unique=True, postgresql_where=text("settled_at IS NULL")),
        Index("ix_compactions_owner", "lease_expires_at", postgresql_where=text("status = 'running'")),
        Index("ix_compactions_retention", "completed_at", postgresql_where=text("settled_at IS NULL")),
        rules(
            """
            CREATE FUNCTION guard_compaction() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF ROW(NEW.thread_id, NEW.run_id, NEW.attempt_id, NEW.owner_token_hash, NEW.input_digest)
                    IS DISTINCT FROM
                    ROW(OLD.thread_id, OLD.run_id, OLD.attempt_id, OLD.owner_token_hash, OLD.input_digest)
                THEN RAISE EXCEPTION 'compaction identity is immutable'; END IF;
                IF OLD.status <> 'running' AND
                    ROW(NEW.status, NEW.result_ref, NEW.completed_at, NEW.error_code)
                    IS DISTINCT FROM ROW(OLD.status, OLD.result_ref, OLD.completed_at, OLD.error_code)
                THEN RAISE EXCEPTION 'compaction generation is terminal'; END IF;
                IF OLD.settled_at IS NOT NULL AND
                    ROW(NEW.settled_at, NEW.disposition) IS DISTINCT FROM ROW(OLD.settled_at, OLD.disposition)
                THEN RAISE EXCEPTION 'compaction settlement is terminal'; END IF;
                RETURN NEW;
            END $$
            """,
            trigger("compactions", "guard_compaction"),
        ),
    )
    id: Mapped[str] = mapped_column(String(72), primary_key=True)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"))
    workspace_id: Mapped[str]
    thread_id: Mapped[str]
    run_id: Mapped[str]
    attempt_id: Mapped[str]
    owner_token_hash: Mapped[str]
    lease_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    input_digest: Mapped[str]
    input_ref: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    result_ref: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    status: Mapped[str]
    error_code: Mapped[str | None]
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    settled_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    disposition: Mapped[str | None]


class ToolExecutionRow(Base):
    """One retained invocation with either worker or external settlement authority."""

    __tablename__ = "tool_executions"
    __table_args__ = (
        ForeignKeyConstraint(["organization_id", "workspace_id"], ["workspaces.organization_id", "workspaces.id"]),
        ForeignKeyConstraint(["workspace_id", "thread_id"], ["threads.workspace_id", "threads.id"]),
        ForeignKeyConstraint(["thread_id", "run_id"], ["runs.thread_id", "runs.id"]),
        ForeignKeyConstraint(["run_id", "attempt_id"], ["run_attempts.run_id", "run_attempts.id"]),
        CheckConstraint("status IN ('queued', 'running', 'succeeded', 'failed', 'cancelled', 'lost')", name="status"),
        CheckConstraint("(status IN ('queued', 'running')) = (completed_at IS NULL)", name="completed"),
        CheckConstraint("(completed_at IS NULL) = (expires_at IS NULL)", name="expiry"),
        CheckConstraint(
            "(external IS NULL AND worker_id IS NOT NULL AND lease_token_hash IS NOT NULL AND lease_expires_at IS NOT NULL)"
            " OR (external IS NOT NULL AND worker_id IS NULL AND lease_token_hash IS NULL AND lease_expires_at IS NULL"
            " AND shell IS NULL AND mcp_task IS NULL AND mcp_poll_at IS NULL)",
            name="authority",
        ),
        Index("ix_tool_executions_thread_created", "thread_id", "created_at", "id"),
        Index(
            "ix_tool_executions_owner", "worker_id", "lease_expires_at", postgresql_where=text("completed_at IS NULL")
        ),
        Index(
            "ix_tool_executions_mcp_due",
            "mcp_poll_at",
            postgresql_where=text("completed_at IS NULL AND mcp_poll_at IS NOT NULL"),
        ),
        Index("ix_tool_executions_expiry", "expires_at", postgresql_where=text("expires_at IS NOT NULL")),
    )
    id: Mapped[str] = mapped_column(String(72), primary_key=True)
    organization_id: Mapped[str]
    workspace_id: Mapped[str]
    thread_id: Mapped[str]
    run_id: Mapped[str]
    attempt_id: Mapped[str]
    worker_id: Mapped[str | None]
    lease_token_hash: Mapped[str | None]
    lease_expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    status: Mapped[str]
    sequential: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    completed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    first_delivered_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    expires_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    cancel_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    # Harness identity and observations; the Service origin IDs above remain separate.
    record: Mapped[dict] = mapped_column(JSONB)
    result_ref: Mapped[dict | None] = mapped_column(JSONB)
    payload_pruned: Mapped[bool] = mapped_column(default=False)
    # Native start evidence is committed before dispatch, independently of result objects.
    shell: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    mcp_task: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    external: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    mcp_poll_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    environment_mounts: Mapped[list] = mapped_column(JSONB)


class ThreadCodeActRow(Base):
    """Explicit stored values have one shared owner, independent of Run checkpoints."""

    __tablename__ = "thread_codeact"
    thread_id: Mapped[str] = mapped_column(ForeignKey("threads.id"), primary_key=True)
    values: Mapped[dict] = mapped_column(JSONB)


class InboxEntryRow(Base):
    __tablename__ = "inbox_entries"
    __table_args__ = (
        ForeignKeyConstraint(
            ["workspace_id", "schedule_occurrence_id"],
            ["schedule_occurrences.workspace_id", "schedule_occurrences.id"],
            name="fk_inbox_entries_schedule_occurrence",
            use_alter=True,
        ),
        # Reordering sets several positions in one transaction; uniqueness is checked once they are all set.
        UniqueConstraint("thread_id", "position", deferrable=True, initially="IMMEDIATE"),
        UniqueConstraint("thread_id", "id"),
        ForeignKeyConstraint(["organization_id", "workspace_id"], ["workspaces.organization_id", "workspaces.id"]),
        ForeignKeyConstraint(["workspace_id", "thread_id"], ["threads.workspace_id", "threads.id"]),
        ForeignKeyConstraint(["workspace_id", "agent_id"], ["agents.workspace_id", "agents.id"]),
        ForeignKeyConstraint(["agent_id", "agent_revision_id"], ["agent_revisions.agent_id", "agent_revisions.id"]),
        ForeignKeyConstraint(
            ["thread_id", "assigned_run_id"],
            ["runs.thread_id", "runs.id"],
            name="fk_inbox_entries_assigned_run",
            use_alter=True,
            deferrable=True,
            initially="DEFERRED",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "child_run_id"],
            ["runs.workspace_id", "runs.id"],
            name="fk_inbox_entries_child_run",
            use_alter=True,
        ),
        ForeignKeyConstraint(
            ["workspace_id", "origin_run_id"],
            ["runs.workspace_id", "runs.id"],
            name="fk_inbox_entries_origin_run",
            use_alter=True,
        ),
        Index(
            "uq_inbox_entries_request",
            "workspace_id",
            "principal_id",
            "request_key",
            unique=True,
            postgresql_where=text("request_key IS NOT NULL"),
        ),
        Index(
            "uq_inbox_entries_child_result", "child_run_id", unique=True, postgresql_where=text("kind = 'child_result'")
        ),
        Index("ix_inbox_entries_pending", "thread_id", "position", postgresql_where=text("status = 'pending'")),
        Index("ix_inbox_entries_assigned", "assigned_run_id", postgresql_where=text("status = 'assigned'")),
        CheckConstraint(
            "kind IN ('message', 'child_result', 'child_message', 'tool_result', 'browser_handback', 'desktop_handback')",
            name="kind",
        ),
        CheckConstraint("delivery IN ('steer', 'next_run')", name="delivery"),
        CheckConstraint("status IN ('pending', 'assigned', 'consumed', 'failed', 'withdrawn')", name="status"),
        CheckConstraint("position > 0", name="position"),
        CheckConstraint("size >= 0", name="size"),
        CheckConstraint("(kind = 'message') = (agent_id IS NOT NULL)", name="message_agent"),
        CheckConstraint(
            "(kind = 'child_result') = (child_run_id IS NOT NULL) AND (kind <> 'message') = (origin_run_id IS NOT NULL)",
            name="child_result",
        ),
        CheckConstraint("status NOT IN ('assigned', 'consumed') OR assigned_run_id IS NOT NULL", name="assignment"),
        CheckConstraint("status <> 'pending' OR assigned_run_id IS NULL", name="pending"),
        CheckConstraint("(status = 'consumed') = (incorporated_checkpoint_seq IS NOT NULL)", name="consumed"),
        CheckConstraint("(status IN ('pending', 'assigned')) = (finished_at IS NULL)", name="finished"),
        CheckConstraint("(status = 'failed') = (failure IS NOT NULL)", name="failure"),
        CheckConstraint("request_kind IN ('thread', 'message', 'fork', 'child_message')", name="request_kind"),
        CheckConstraint(
            "(request_key IS NULL) = (request_digest IS NULL)"
            " AND (request_key IS NULL) = (request_kind IS NULL)"
            " AND (request_key IS NULL) = (request_target IS NULL)",
            name="request",
        ),
        rules(
            guard_app_provenance("inbox_entries", "app_id"),
            """
            CREATE FUNCTION guard_entry() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF ROW(NEW.id, NEW.organization_id, NEW.workspace_id, NEW.thread_id, NEW.kind, NEW.principal_id,
                       NEW.authority, NEW.child_run_id, NEW.origin_run_id, NEW.request_key, NEW.request_digest,
                       NEW.request_kind, NEW.request_target, NEW.created_at)
                   IS DISTINCT FROM ROW(OLD.id, OLD.organization_id, OLD.workspace_id, OLD.thread_id, OLD.kind,
                       OLD.principal_id, OLD.authority, OLD.child_run_id, OLD.origin_run_id, OLD.request_key,
                       OLD.request_digest, OLD.request_kind, OLD.request_target, OLD.created_at)
                THEN RAISE EXCEPTION 'entry identity and replay evidence are immutable'; END IF;
                IF OLD.status IN ('consumed', 'failed', 'withdrawn')
                THEN RAISE EXCEPTION 'settled entries are immutable'; END IF;
                IF OLD.status = 'assigned' AND (
                    (to_jsonb(NEW) - ARRAY['status', 'assigned_run_id', 'incorporated_checkpoint_seq', 'failure',
                                           'finished_at'])
                    IS DISTINCT FROM
                    (to_jsonb(OLD) - ARRAY['status', 'assigned_run_id', 'incorporated_checkpoint_seq', 'failure',
                                           'finished_at'])
                    OR (NEW.status <> 'pending' AND NEW.assigned_run_id IS DISTINCT FROM OLD.assigned_run_id)
                ) THEN RAISE EXCEPTION 'assigned entries are immutable'; END IF;
                IF NEW.status <> OLD.status AND NOT (
                    (OLD.status = 'pending' AND NEW.status IN ('assigned', 'failed', 'withdrawn'))
                    OR (OLD.status = 'assigned' AND NEW.status IN ('pending', 'consumed', 'failed', 'withdrawn'))
                ) THEN RAISE EXCEPTION 'invalid entry transition % to %', OLD.status, NEW.status; END IF;
                RETURN NEW;
            END $$
            """,
            trigger("inbox_entries", "guard_entry"),
            "CREATE TRIGGER touch_threads_on_insert AFTER INSERT ON inbox_entries"
            " REFERENCING NEW TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION touch_threads()",
            "CREATE TRIGGER touch_threads_on_update AFTER UPDATE ON inbox_entries"
            " REFERENCING NEW TABLE AS changed FOR EACH STATEMENT EXECUTE FUNCTION touch_threads()",
        ),
    )
    app_id: Mapped[str | None] = mapped_column(String(128))
    id: Mapped[str] = mapped_column(String(72), primary_key=True)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"))
    workspace_id: Mapped[str]
    thread_id: Mapped[str]
    schedule_occurrence_id: Mapped[str | None] = mapped_column(String(72))
    kind: Mapped[str]
    delivery: Mapped[str]
    position: Mapped[int] = mapped_column(BigInteger)
    principal_id: Mapped[str] = mapped_column(ForeignKey("principals.id"))
    authority: Mapped[dict] = mapped_column(JSONB)
    # Bounded inline content; large material is an asset the input references by ID.
    input: Mapped[dict] = mapped_column(JSONB)
    size: Mapped[int]
    agent_id: Mapped[str | None]
    agent_revision_id: Mapped[str | None]
    options: Mapped[dict] = mapped_column(JSONB)
    child_run_id: Mapped[str | None] = mapped_column(String(72))
    origin_run_id: Mapped[str | None] = mapped_column(String(72))
    # Replay evidence: the key, the operation it named, its target and the canonical request digest.
    request_key: Mapped[str | None]
    request_digest: Mapped[str | None]
    request_kind: Mapped[str | None]
    request_target: Mapped[str | None]
    status: Mapped[EntryStatus] = mapped_column(String)
    assigned_run_id: Mapped[str | None] = mapped_column(String(72))
    incorporated_checkpoint_seq: Mapped[int | None] = mapped_column(BigInteger)
    failure: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


_RUN_PROGRESS = (
    "'status', 'wait_reason', 'pending', 'cancel_requested_at', 'current_attempt_id', 'available_at', 'attempts',"
    " 'checkpoint', 'tail', 'memory_cursors', 'output', 'failure', 'usage_at_seal', 'labels', 'started_at',"
    " 'sealed_at', 'version', 'updated_at'"
)


class RealtimeTicketRow(Base):
    __tablename__ = "realtime_tickets"
    __table_args__ = (Index("ix_realtime_tickets_workspace_expiry", "workspace_id", "expires_at"),)

    digest: Mapped[str] = mapped_column(String(64), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id", ondelete="CASCADE"))
    expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    request: Mapped[dict] = mapped_column(JSONB)


class RealtimeCallRow(Base):
    """Private metadata used for live authority, quotas and orphaned provider calls."""

    __tablename__ = "realtime_calls"
    run_id: Mapped[str] = mapped_column(ForeignKey("runs.id", ondelete="CASCADE"), primary_key=True)
    transport: Mapped[str] = mapped_column(String(16))
    credential: Mapped[dict] = mapped_column(JSONB)
    provider_session: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    hangup_retry_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class RunRow(AppOwned, Stamped, Base):
    __tablename__ = "runs"
    __table_args__ = (
        app_context_requires_owner(),
        ForeignKeyConstraint(
            ["thread_id", "occurrence_trigger_entry_id"],
            ["inbox_entries.thread_id", "inbox_entries.id"],
            name="fk_runs_occurrence_trigger_entry",
            use_alter=True,
        ),
        Index("ix_runs_search_vector", "search_vector", postgresql_using="gin"),
        Index("ix_runs_thread_created", "thread_id", "created_at", "id"),
        Index("ix_runs_session_created", "workspace_id", "session_id", "created_at", "id"),
        Index(
            "ix_runs_workspace_started",
            "workspace_id",
            "started_at",
            postgresql_where=text("started_at IS NOT NULL"),
        ),
        Index(
            "ix_runs_workspace_sealed",
            "workspace_id",
            "sealed_at",
            "id",
            postgresql_where=text("sealed_at IS NOT NULL"),
        ),
        UniqueConstraint("thread_id", "id"),
        UniqueConstraint("workspace_id", "id"),
        UniqueConstraint("workspace_id", "session_id", "id"),
        UniqueConstraint("source_entry_id"),
        ForeignKeyConstraint(["organization_id", "workspace_id"], ["workspaces.organization_id", "workspaces.id"]),
        ForeignKeyConstraint(
            ["workspace_id", "session_id", "thread_id"], ["threads.workspace_id", "threads.session_id", "threads.id"]
        ),
        ForeignKeyConstraint(["workspace_id", "agent_id"], ["agents.workspace_id", "agents.id"]),
        ForeignKeyConstraint(["agent_id", "agent_revision_id"], ["agent_revisions.agent_id", "agent_revisions.id"]),
        ForeignKeyConstraint(
            ["thread_id", "source_entry_id"],
            ["inbox_entries.thread_id", "inbox_entries.id"],
            deferrable=True,
            initially="DEFERRED",
        ),
        ForeignKeyConstraint(
            ["workspace_id", "session_id", "parent_run_id"], ["runs.workspace_id", "runs.session_id", "runs.id"]
        ),
        ForeignKeyConstraint(
            ["id", "current_attempt_id"],
            ["run_attempts.run_id", "run_attempts.id"],
            name="fk_runs_current_attempt",
            use_alter=True,
            deferrable=True,
            initially="DEFERRED",
        ),
        # One active run per thread.
        Index(
            "uq_runs_active_thread",
            "thread_id",
            unique=True,
            postgresql_where=text("status IN ('accepted', 'running')"),
        ),
        Index("ix_runs_due", "available_at", "id", postgresql_where=text("status = 'accepted'")),
        Index(
            "uq_runs_resume_request",
            "workspace_id",
            "resumed_by_id",
            "request_key",
            unique=True,
            postgresql_where=text("request_key IS NOT NULL"),
        ),
        # Active-use evidence for shared environments: which accepted or running runs mount an instance.
        Index(
            "ix_runs_active_mounts",
            "environment_mounts",
            postgresql_using="gin",
            postgresql_where=text("status IN ('accepted', 'running')"),
        ),
        CheckConstraint("(revision_selection = 'snapshot') = (agent_revision_id IS NULL)", name="agent_source"),
        CheckConstraint(
            "revision_selection IN ('pinned', 'default', 'inherited', 'snapshot')", name="revision_selection"
        ),
        CheckConstraint(
            "trigger IN ('input', 'queued', 'resume', 'child_result', 'child_message', 'tool_result', 'browser_handback', 'desktop_handback', 'spawned', 'realtime')",
            name="trigger",
        ),
        CheckConstraint("lineage IN ('root', 'continue', 'fork')", name="lineage"),
        CheckConstraint(
            "status IN ('accepted', 'running', 'waiting', 'completed', 'failed', 'cancelled')", name="status"
        ),
        CheckConstraint("wait_reason IN ('approval', 'call', 'multiple', 'desktop_control')", name="wait_reason"),
        # A run starts from exactly one source: a queued entry or the answers resuming its parent.
        CheckConstraint("(source_entry_id IS NULL) = (trigger IN ('resume', 'realtime'))", name="source"),
        CheckConstraint("(resume IS NULL) = (resumed_by_id IS NULL)", name="resumed_by"),
        CheckConstraint("(request_key IS NULL) = (request_digest IS NULL)", name="request"),
        CheckConstraint("request_key IS NULL OR resume IS NOT NULL", name="request_resume"),
        CheckConstraint("(trigger = 'resume') = (resume IS NOT NULL)", name="resume_trigger"),
        CheckConstraint("(lineage = 'root') = (parent_run_id IS NULL)", name="parent"),
        CheckConstraint(
            "(status IN ('waiting', 'completed', 'failed', 'cancelled')) = (sealed_at IS NOT NULL)", name="sealed"
        ),
        CheckConstraint("(status IN ('failed', 'cancelled')) = (failure IS NOT NULL)", name="failure"),
        CheckConstraint(
            "status NOT IN ('waiting', 'completed') OR (checkpoint IS NOT NULL AND tail IS NOT NULL)",
            name="outcome_state",
        ),
        CheckConstraint("(status = 'waiting') = (wait_reason IS NOT NULL AND pending IS NOT NULL)", name="waiting"),
        CheckConstraint("(status = 'running') = (current_attempt_id IS NOT NULL)", name="attempt"),
        CheckConstraint("attempts >= 0 AND attempts <= max_attempts", name="attempts"),
        rules(
            guard_app_provenance("runs", "app_id", "app_context", "trigger_app_id"),
            f"""
            CREATE FUNCTION guard_run() RETURNS trigger LANGUAGE plpgsql AS $$
            DECLARE new_facts runs := NEW; old_facts runs := OLD;
            BEGIN
                -- Avoid serializing the large search vector on every lease/checkpoint update.
                new_facts.search_vector := NULL;
                old_facts.search_vector := NULL;
                IF OLD.status IN ('waiting', 'completed', 'failed', 'cancelled') THEN
                    -- Labels are the one editable property of a sealed run.
                    IF NEW.search_vector IS DISTINCT FROM OLD.search_vector
                        OR (to_jsonb(new_facts) - ARRAY['labels', 'version', 'updated_at'])
                        IS DISTINCT FROM (to_jsonb(old_facts) - ARRAY['labels', 'version', 'updated_at'])
                    THEN RAISE EXCEPTION 'sealed run facts are immutable'; END IF;
                    RETURN NEW;
                END IF;
                IF NEW.environment_mounts IS DISTINCT FROM OLD.environment_mounts THEN
                    IF OLD.status <> 'running' OR NEW.status <> 'running'
                        OR OLD.cancel_requested_at IS NOT NULL OR NEW.cancel_requested_at IS NOT NULL
                        OR jsonb_typeof(NEW.environment_mounts) <> 'array'
                    THEN RAISE EXCEPTION 'only running runs may append environment mounts'; END IF;
                    IF jsonb_array_length(NEW.environment_mounts) < jsonb_array_length(OLD.environment_mounts)
                        OR EXISTS (
                            SELECT 1 FROM jsonb_array_elements(OLD.environment_mounts) WITH ORDINALITY AS m(value, position)
                            WHERE NEW.environment_mounts->(m.position::int - 1) IS DISTINCT FROM m.value
                        ) OR EXISTS (
                            SELECT 1 FROM jsonb_array_elements(NEW.environment_mounts) AS m(value)
                            GROUP BY m.value->>'name' HAVING count(*) > 1 OR m.value->>'name' IS NULL
                        )
                    THEN RAISE EXCEPTION 'run environment mounts are append-only with unique names'; END IF;
                    new_facts.environment_mounts := OLD.environment_mounts;
                END IF;
                IF (to_jsonb(new_facts) - ARRAY[{_RUN_PROGRESS}]) IS DISTINCT FROM (to_jsonb(old_facts) - ARRAY[{_RUN_PROGRESS}])
                THEN RAISE EXCEPTION 'accepted run selection is immutable'; END IF;
                IF NEW.status <> OLD.status AND NOT (
                    (OLD.status = 'accepted' AND NEW.status IN ('running', 'failed', 'cancelled'))
                    OR (OLD.status = 'running' AND NEW.status IN ('accepted', 'waiting', 'completed', 'failed',
                                                                   'cancelled'))
                ) THEN RAISE EXCEPTION 'invalid run transition % to %', OLD.status, NEW.status; END IF;
                RETURN NEW;
            END $$
            """,
            """
            CREATE FUNCTION check_run_agent_source() RETURNS trigger LANGUAGE plpgsql AS $$
            DECLARE owner threads;
            BEGIN
                SELECT * INTO STRICT owner FROM threads WHERE id = NEW.thread_id;
                IF (owner.agent_snapshot IS NOT NULL) <> (NEW.revision_selection = 'snapshot')
                THEN RAISE EXCEPTION 'run source must match its thread'; END IF;
                IF owner.agent_snapshot IS NOT NULL AND (
                    NEW.agent_id IS DISTINCT FROM (SELECT agent_id FROM runs WHERE id = owner.origin_run_id)
                    OR NEW.options->'overrides' IS NOT NULL AND NEW.options->'overrides' <> 'null'::jsonb
                ) THEN RAISE EXCEPTION 'snapshot source and configuration are immutable'; END IF;
                RETURN NEW;
            END $$
            """,
            "CREATE TRIGGER check_run_agent_source BEFORE INSERT ON runs FOR EACH ROW EXECUTE FUNCTION check_run_agent_source()",
            trigger("runs", "guard_run"),
            _thread_pointer_check("runs"),
            # A checkpoint commit keeps the run's version, so session streams send its state only on real changes.
            unversioned=(
                "checkpoint",
                "tail",
                "memory_cursors",
                "search_vector",
                "trigger_app_id",
                "app_id",
                "app_context",
            ),
            compare_columns=True,
        ),
    )
    trigger_app_id: Mapped[str | None] = mapped_column(String(128))
    id: Mapped[str] = mapped_column(String(72), primary_key=True)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"))
    workspace_id: Mapped[str]
    session_id: Mapped[str]
    thread_id: Mapped[str]
    agent_id: Mapped[str]
    agent_revision_id: Mapped[str | None]
    revision_selection: Mapped[str]
    principal_id: Mapped[str] = mapped_column(ForeignKey("principals.id"))
    authority: Mapped[dict] = mapped_column(JSONB)
    # `RunOptions` frozen at acceptance: validated, their overrides with pins resolved.
    options: Mapped[dict] = mapped_column(JSONB)
    # App policy and installed ownership frozen at acceptance, never hydrated from current policy.
    app_activation: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    # The digest of the options as the source message submitted them, or as the run's history inherited them:
    # a steer joins the run only when its own options have this digest.
    options_digest: Mapped[str] = mapped_column(String(64))
    # The thread's caller headers, frozen at acceptance; no view shows them.
    mcp_headers: Mapped[dict] = mapped_column(JSONB)
    environment_mounts: Mapped[list] = mapped_column(JSONB)
    browser_binding: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    # SQL NULL identifies historical Runs whose immutable snapshot uses the singular field.
    browser_bindings: Mapped[list[dict] | None] = mapped_column(JSONB(none_as_null=True))

    @property
    def frozen_browser_bindings(self) -> list[dict]:
        if self.browser_bindings is not None:
            return self.browser_bindings
        return [self.browser_binding] if self.browser_binding is not None else []

    # The thread's memory mounts, frozen at acceptance.
    memory_mounts: Mapped[list] = mapped_column(JSONB, server_default=text("'[]'::jsonb"))
    source_entry_id: Mapped[str | None] = mapped_column(String(72))
    occurrence_trigger_entry_id: Mapped[str | None] = mapped_column(String(72))
    resume: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    resumed_by_id: Mapped[str | None] = mapped_column(ForeignKey("principals.id"))
    request_key: Mapped[str | None]
    request_digest: Mapped[str | None]
    trigger: Mapped[str]
    lineage: Mapped[str]
    parent_run_id: Mapped[str | None] = mapped_column(String(72))
    status: Mapped[RunStatus] = mapped_column(String)
    wait_reason: Mapped[str | None]
    pending: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    cancel_requested_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    current_attempt_id: Mapped[str | None] = mapped_column(String(72))
    available_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    attempts: Mapped[int] = mapped_column(server_default=text("0"))
    max_attempts: Mapped[int]
    # Internal derived data: list/get queries must not fetch the vector. Keep the default client-side so
    # Stamped.eager_defaults does not fetch this deferred column after unrelated updates.
    search_vector: Mapped[str] = mapped_column(TSVECTOR, default="", deferred=True, deferred_raiseload=True)
    # Typed pointers to the latest committed state and display tail objects; only fenced commits move them.
    checkpoint: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    tail: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    # Each mounted memory's change cursor its context has delivered, by memory ID, committed with `checkpoint`; a
    # null cursor gives the next run the memory's full context.
    memory_cursors: Mapped[dict] = mapped_column(JSONB, server_default=text("'{}'::jsonb"))
    # Any JSON value, bounded by `worker.output_bytes`; large results are assets the output references.
    output: Mapped[Any] = mapped_column(JSONB(none_as_null=True), nullable=True)
    failure: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    usage_at_seal: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    labels: Mapped[dict] = mapped_column(JSONB)
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    sealed_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))


class PendingAnswerRow(Base):
    """Retired answer storage retained for migration compatibility; execution never reads or writes it."""

    __tablename__ = "pending_answers"
    __table_args__ = (
        ForeignKeyConstraint(["workspace_id", "run_id"], ["runs.workspace_id", "runs.id"]),
        UniqueConstraint("workspace_id", "answered_by_id", "request_key", name="uq_pending_answers_request"),
        rules(immutable("pending_answers")),
    )
    run_id: Mapped[str] = mapped_column(String(72), primary_key=True)
    tool_call_id: Mapped[str] = mapped_column(String(1024), primary_key=True)
    workspace_id: Mapped[str] = mapped_column(ForeignKey("workspaces.id"))
    answer: Mapped[dict] = mapped_column(JSONB)
    answered_by_id: Mapped[str] = mapped_column(ForeignKey("principals.id"))
    request_key: Mapped[str] = mapped_column(String(512))
    request_digest: Mapped[str] = mapped_column(String(64))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.clock_timestamp())


class RunItemPageRow(Base):
    """A history page of a run's display: its consecutive final items, written once and kept with the run."""

    __tablename__ = "run_item_pages"
    __table_args__ = (
        ForeignKeyConstraint(["organization_id", "workspace_id"], ["workspaces.organization_id", "workspaces.id"]),
        ForeignKeyConstraint(["workspace_id", "run_id"], ["runs.workspace_id", "runs.id"]),
        CheckConstraint("first_ordinal >= 1 AND last_ordinal >= first_ordinal", name="ordinals"),
        CheckConstraint("size >= 0", name="size"),
        rules(immutable("run_item_pages")),
    )
    run_id: Mapped[str] = mapped_column(String(72), primary_key=True)
    first_ordinal: Mapped[int] = mapped_column(BigInteger, primary_key=True, autoincrement=False)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"))
    workspace_id: Mapped[str]
    last_ordinal: Mapped[int] = mapped_column(BigInteger)
    key: Mapped[str]
    digest: Mapped[str] = mapped_column(String(64))
    size: Mapped[int] = mapped_column(BigInteger)
    refs: Mapped[list[dict]] = mapped_column(JSONB, nullable=False, default=list, server_default="[]")


_ATTEMPT_PROGRESS = (
    "'status', 'harness_run_id', 'lease_expires_at', 'heartbeat_at', 'yield_reason', 'failure', 'started_at',"
    " 'finished_at', 'updated_at'"
)

_CHECK_ATTEMPT_POINTER = """
CREATE FUNCTION check_attempt_pointer() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE r runs; target text;
BEGIN
    IF TG_TABLE_NAME = 'runs' THEN target := NEW.id; ELSE target := NEW.run_id; END IF;
    SELECT * INTO r FROM runs WHERE id = target;
    IF r.current_attempt_id IS DISTINCT FROM (
        SELECT id FROM run_attempts WHERE run_id = target AND status IN ('leased', 'running'))
    THEN RAISE EXCEPTION 'run % attempt pointer disagrees with attempt status', target; END IF;
    RETURN NULL;
END $$
"""


class AttemptRow(Base):
    __tablename__ = "run_attempts"
    __table_args__ = (
        UniqueConstraint("run_id", "number"),
        UniqueConstraint("run_id", "id"),
        ForeignKeyConstraint(["organization_id", "workspace_id"], ["workspaces.organization_id", "workspaces.id"]),
        ForeignKeyConstraint(["workspace_id", "run_id"], ["runs.workspace_id", "runs.id"]),
        ForeignKeyConstraint(["run_id", "replaces_attempt_id"], ["run_attempts.run_id", "run_attempts.id"]),
        # One live attempt per run.
        Index("uq_run_attempts_live", "run_id", unique=True, postgresql_where=text("status IN ('leased', 'running')")),
        Index("ix_run_attempts_expiry", "lease_expires_at", postgresql_where=text("status IN ('leased', 'running')")),
        CheckConstraint(
            "status IN ('leased', 'running', 'succeeded', 'yielded', 'failed', 'cancelled')", name="status"
        ),
        CheckConstraint("start_reason IN ('initial', 'recovery', 'handoff')", name="start_reason"),
        CheckConstraint(
            "(status IN ('succeeded', 'yielded', 'failed', 'cancelled')) = (finished_at IS NOT NULL)", name="finished"
        ),
        CheckConstraint("(start_reason = 'initial') = (replaces_attempt_id IS NULL)", name="replaces"),
        rules(
            f"""
            CREATE FUNCTION guard_attempt() RETURNS trigger LANGUAGE plpgsql AS $$
            BEGIN
                IF OLD.status IN ('succeeded', 'yielded', 'failed', 'cancelled')
                THEN RAISE EXCEPTION 'finished attempts are immutable'; END IF;
                IF (to_jsonb(NEW) - ARRAY[{_ATTEMPT_PROGRESS}])
                    IS DISTINCT FROM (to_jsonb(OLD) - ARRAY[{_ATTEMPT_PROGRESS}])
                    OR (OLD.harness_run_id IS NOT NULL AND NEW.harness_run_id IS DISTINCT FROM OLD.harness_run_id)
                THEN RAISE EXCEPTION 'attempt identity is immutable'; END IF;
                IF OLD.status = 'running' AND NEW.status = 'leased'
                THEN RAISE EXCEPTION 'invalid attempt transition running to leased'; END IF;
                -- A lease that has expired stays expired, even before the sweep closes it.
                IF NEW.lease_expires_at > OLD.lease_expires_at AND OLD.lease_expires_at <= clock_timestamp()
                THEN RAISE EXCEPTION 'expired leases cannot be renewed'; END IF;
                NEW.updated_at := clock_timestamp();
                RETURN NEW;
            END $$
            """,
            trigger("run_attempts", "guard_attempt"),
            _CHECK_ATTEMPT_POINTER,
            *(
                f"CREATE CONSTRAINT TRIGGER check_attempt_pointer AFTER INSERT OR UPDATE ON {table}"
                " DEFERRABLE INITIALLY DEFERRED FOR EACH ROW EXECUTE FUNCTION check_attempt_pointer()"
                for table in ("runs", "run_attempts")
            ),
        ),
    )
    id: Mapped[str] = mapped_column(String(72), primary_key=True)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"))
    workspace_id: Mapped[str]
    run_id: Mapped[str]
    number: Mapped[int]
    status: Mapped[str]
    start_reason: Mapped[str]
    replaces_attempt_id: Mapped[str | None]
    worker_id: Mapped[str]
    worker_build: Mapped[str]
    harness_run_id: Mapped[str | None]
    lease_token_hash: Mapped[str] = mapped_column(String(64))
    lease_expires_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    heartbeat_at: Mapped[datetime] = mapped_column(DateTime(timezone=True))
    yield_reason: Mapped[str | None]
    failure: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    created_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
    started_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    finished_at: Mapped[datetime | None] = mapped_column(DateTime(timezone=True))
    updated_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


_GUARD_USAGE = """
CREATE FUNCTION guard_usage() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN RAISE EXCEPTION 'usage cannot be deleted'; END IF;
    IF (to_jsonb(NEW) - '{record,digest}'::text[])
        IS DISTINCT FROM (to_jsonb(OLD) - '{record,digest}'::text[])
    THEN RAISE EXCEPTION 'usage attribution is immutable'; END IF;
    IF NEW.record->>'kind' IS DISTINCT FROM OLD.record->>'kind'
    THEN RAISE EXCEPTION 'usage kind is immutable'; END IF;
    IF OLD.record->>'kind' = 'cursor' THEN
        IF (NEW.record->>'sequence')::bigint <= (OLD.record->>'sequence')::bigint
        THEN RAISE EXCEPTION 'usage cursor sequence must advance'; END IF;
    ELSIF OLD.record->>'kind' != 'model' OR NOT EXISTS (
        SELECT 1 FROM usage_records scope
        WHERE scope.record->>'kind' = 'cursor'
          AND scope.run_attempt_id = OLD.run_attempt_id
          AND scope.harness_run_id = OLD.harness_run_id
    ) THEN RAISE EXCEPTION 'legacy facts and provider receipts are immutable'; END IF;
    RETURN NEW;
END $$
"""


class ModelDispatchRow(Base):
    """Durable request occupancy; a missing usage report never refunds a dispatch."""

    __tablename__ = "model_dispatches"
    __table_args__ = (
        ForeignKeyConstraint(["run_id", "run_attempt_id"], ["run_attempts.run_id", "run_attempts.id"]),
        Index("ix_model_dispatches_run", "run_id"),
        rules(immutable("model_dispatches")),
    )
    call_id: Mapped[str] = mapped_column(primary_key=True)
    run_id: Mapped[str]
    run_attempt_id: Mapped[str]
    admitted_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())


class UsageRecordRow(Base):
    """Current contributions and bounded producer cursors; attribution never changes."""

    __tablename__ = "usage_records"
    __table_args__ = (
        ForeignKeyConstraint(["organization_id", "workspace_id"], ["workspaces.organization_id", "workspaces.id"]),
        ForeignKeyConstraint(["workspace_id", "run_id"], ["runs.workspace_id", "runs.id"]),
        ForeignKeyConstraint(["run_id", "run_attempt_id"], ["run_attempts.run_id", "run_attempts.id"]),
        Index("ix_usage_records_run", "run_id"),
        Index(
            "ix_usage_records_scope_owner",
            "run_attempt_id",
            "harness_run_id",
            postgresql_where=text("record->>'kind' = 'cursor'"),
        ),
        Index("ix_usage_records_workspace_ingested", "workspace_id", "ingested_at"),
        rules(_GUARD_USAGE, trigger("usage_records", "guard_usage", on="BEFORE UPDATE OR DELETE")),
    )
    id: Mapped[str] = mapped_column(primary_key=True)
    organization_id: Mapped[str] = mapped_column(ForeignKey("organizations.id"))
    workspace_id: Mapped[str]
    run_id: Mapped[str]
    run_attempt_id: Mapped[str]
    harness_run_id: Mapped[str]
    call_id: Mapped[str | None]
    digest: Mapped[str] = mapped_column(String(64))
    record: Mapped[dict] = mapped_column(JSONB)
    model_id: Mapped[str | None] = mapped_column(ForeignKey("models.id"))
    price_snapshot: Mapped[dict | None] = mapped_column(JSONB(none_as_null=True))
    ingested_at: Mapped[datetime] = mapped_column(DateTime(timezone=True), server_default=func.now())
