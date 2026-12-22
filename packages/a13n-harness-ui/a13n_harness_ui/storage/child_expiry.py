"""Retire child checkpoint payloads while preserving settled outcomes and identities."""

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

from a13n_logging import get_logger
from anyio import create_task_group
from sqlalchemy import bindparam, literal_column, select, text, tuple_
from sqlalchemy.orm import Session

from a13n_harness_ui.errors import ObjectIntegrityError

from .child_display import child_history
from .continuations import write_display_payload
from .contracts import (
    EXPIRED_CHILD_SOURCE_PREFIX,
    ChildExecutionHead,
    ChildOutcome,
    CompactChildActivity,
    CompactChildDisplay,
    StoredChildCheckpoint,
)
from .database import DatabaseSessions, short_session, try_write_transaction
from .display import DisplayArchive
from .models import ChildExecutionRecord
from .objects import ImmutableObjectStore
from .repositories import _child_value

_BATCH_SIZE = 32

# Use one indexed lineage walk for the bounded batch: ancestors represent owners,
# descendants represent work whose completion can still need this checkpoint.
# CROSS JOIN keeps the writer recheck driven by candidate IDs, not the age index.
_ELIGIBLE = text("""
WITH RECURSIVE ids AS (SELECT value AS id FROM json_each(:ids)),
ancestors(execution_id, thread_id, parent_id) AS (
    SELECT c.execution_id, t.thread_id, t.parent_thread_id
    FROM ids JOIN child_execution c ON c.execution_id = ids.id
    JOIN thread t ON t.thread_id = c.child_thread_id
    UNION ALL
    SELECT a.execution_id, t.thread_id, t.parent_thread_id
    FROM ancestors a JOIN thread t ON t.thread_id = a.parent_id
),
descendants(execution_id, thread_id) AS (
    SELECT c.execution_id, c.child_thread_id FROM ids JOIN child_execution c ON c.execution_id = ids.id
    UNION ALL
    SELECT d.execution_id, t.thread_id FROM descendants d JOIN thread t ON t.parent_thread_id = d.thread_id
),
related AS (
    SELECT execution_id, thread_id FROM ancestors UNION SELECT execution_id, thread_id FROM descendants
)
SELECT a.execution_id, a.thread_id AS root_id,
       (SELECT max(segment_index) FROM child_execution WHERE child_thread_id = c.child_thread_id) AS latest
FROM ancestors a CROSS JOIN child_execution c ON c.execution_id = a.execution_id
JOIN thread root ON root.thread_id = a.thread_id
WHERE a.parent_id IS NULL
  AND c.status != 'running' AND c.completed_at < :cutoff AND c.updated_at < :cutoff
  AND c.selected_checkpoint_digest IS NOT NULL AND c.outcome_json IS NULL
  AND coalesce(json_extract(root.last_execution_json, '$.status'), '') NOT IN ('preparing', 'running')
  AND coalesce(json_type(root.read_model_json, '$.deferred_requests'), '') != 'object'
  AND (root.continuation_digest IS NULL OR (
      root.read_model_json IS NOT NULL
      AND root.read_model_digest IS root.continuation_digest
      AND root.read_model_schema_version IS root.continuation_schema_version
  ))
  AND NOT EXISTS (
      SELECT 1 FROM related r JOIN child_execution live ON live.child_thread_id = r.thread_id
      WHERE r.execution_id = c.execution_id
        AND (live.status = 'running' OR live.execution_id IN (SELECT value FROM json_each(:active)))
  )
  AND NOT EXISTS (
      SELECT 1 FROM related r JOIN tool_execution tool ON tool.thread_id = r.thread_id
      WHERE r.execution_id = c.execution_id
        AND (NOT tool.terminal OR tool.completion_state IN ('waiting', 'pending'))
  )
  AND NOT EXISTS (
      SELECT 1 FROM related r WHERE r.execution_id = c.execution_id
        AND r.thread_id IN (SELECT value FROM json_each(:busy))
  )
  AND NOT EXISTS (
      SELECT 1 FROM planned_restart p, json_each(p.payload, '$.items') item
      JOIN related r ON r.thread_id = json_extract(item.value, '$.thread_id')
      WHERE r.execution_id = c.execution_id
        AND (json_extract(p.payload, '$.state') IS NOT 'consumed' OR NOT EXISTS (
            SELECT 1 FROM json_each(p.payload, '$.results') result
            WHERE json_extract(result.value, '$.thread_id') = r.thread_id
              AND json_extract(result.value, '$.state') IN ('restored', 'blocked')
        ))
  )
""").bindparams(bindparam("cutoff", type_=ChildExecutionRecord.__table__.c.updated_at.type))


def _parameters(
    ids: list[str], cutoff: datetime, active: frozenset[str] = frozenset(), busy: frozenset[str] = frozenset()
) -> dict[str, datetime | str]:
    return {
        "ids": json.dumps(ids),
        "cutoff": cutoff,
        "active": json.dumps(list(active)),
        "busy": json.dumps(list(busy)),
    }


@dataclass(frozen=True, slots=True)
class PreparedOutcome:
    head: ChildExecutionHead
    outcome: ChildOutcome
    latest_segment: int


class ChildDetailExpiry:
    def __init__(self, sessions: DatabaseSessions, objects: ImmutableObjectStore) -> None:
        self._sessions = sessions
        self._objects = objects
        self._after: tuple[datetime, str] | None = None

    @property
    def has_backlog(self) -> bool:
        # A full page of protected heads can still have eligible successors.
        return self._after is not None

    async def prepare(
        self, days: int | Literal["never"], *, now: datetime | None = None, limit: int = _BATCH_SIZE
    ) -> tuple[datetime, tuple[PreparedOutcome, ...]]:
        now = now or datetime.now(UTC)
        if days == "never":
            self._after = None
            return now, ()
        # Clamp very large valid settings before constructing a timedelta.
        cutoff = now - timedelta(days=min(days, (now - datetime.min.replace(tzinfo=UTC)).days))
        record = ChildExecutionRecord
        order = (record.updated_at, record.execution_id)
        query = select(record).where(
            literal_column("child_execution.status != 'running'"),
            record.selected_checkpoint_digest.is_not(None),
            record.updated_at < cutoff,
            record.completed_at < cutoff,
        )
        if self._after is not None:
            query = query.where(tuple_(*order) > self._after)
        async with short_session(self._sessions) as session:
            rows = tuple(await session.scalars(query.order_by(*order).limit(limit)))
            self._after = (rows[-1].updated_at, rows[-1].execution_id) if len(rows) == limit else None
            if not rows:
                return cutoff, ()
            eligibility = await session.execute(_ELIGIBLE, _parameters([row.execution_id for row in rows], cutoff))
            eligible = {execution_id: (root_id, latest) for execution_id, root_id, latest in eligibility}
            heads = tuple(_child_value(row) for row in rows if row.execution_id in eligible)
        prepared: list[PreparedOutcome] = []
        pending = iter(heads)

        async def worker() -> None:
            for head in pending:
                root_id, latest = eligible[head.execution_id]
                try:
                    if (outcome := await self._prepare_outcome(head, root_id)) is not None:
                        prepared.append(PreparedOutcome(head, outcome, latest))
                except ObjectIntegrityError:
                    get_logger(__name__).warning("Could not verify expiring child checkpoint: %s", head.execution_id)

        # Bound simultaneous decoded checkpoints; only immutable work overlaps.
        async with create_task_group() as group:
            for _ in range(min(2, len(heads))):
                group.start_soon(worker)
        return cutoff, tuple(prepared)

    async def _prepare_outcome(self, head: ChildExecutionHead, root_id: str) -> ChildOutcome | None:
        ref = head.selected_checkpoint
        assert ref is not None
        checkpoint = await self._objects.read_model(ref, StoredChildCheckpoint)
        if (
            checkpoint.execution_id != head.execution_id
            or checkpoint.child_thread_id != head.child_thread_id
            or checkpoint.child_run_id != head.child_run_id
            or checkpoint.segment_index != head.segment_index
            or checkpoint.run_composition != head.run_composition
        ):
            raise ObjectIntegrityError(
                "Child checkpoint does not match its execution.", code="object_payload_incompatible"
            )
        if checkpoint.deferred_requests is not None:
            return None
        display = CompactChildDisplay(
            activities=(CompactChildActivity(kind="failure", text=head.failure.message[:4096]),)
            if head.failure
            else (),
            final_answer=checkpoint.display.final_answer,
            mcp_apps=checkpoint.display.mcp_apps,
        )
        outcome_ref, _ = await write_display_payload(
            self._objects,
            DisplayArchive(tail=child_history(display, head.child_run_id, checkpoint.created_at)),
            checkpoint_id=EXPIRED_CHILD_SOURCE_PREFIX + head.execution_id,
        )
        return ChildOutcome(
            root_thread_id=root_id, checkpoint_digest=ref.logical_digest, display=outcome_ref, mcp_apps=display.mcp_apps
        )

    async def commit(
        self,
        cutoff: datetime,
        prepared: tuple[PreparedOutcome, ...],
        *,
        active: frozenset[str] = frozenset(),
        busy: frozenset[str] = frozenset(),
    ) -> int:
        if not prepared:
            return 0
        expected = {item.head.execution_id: item for item in prepared}
        receipts = {key: item.outcome.model_dump_json() for key, item in expected.items()}

        count = 0

        def apply(session: Session) -> None:
            nonlocal count
            eligible = {
                execution_id: (root_id, latest)
                for execution_id, root_id, latest in session.execute(
                    _ELIGIBLE, _parameters(list(expected), cutoff, active, busy)
                )
            }
            for row in session.scalars(
                select(ChildExecutionRecord).where(ChildExecutionRecord.execution_id.in_(eligible))
            ):
                item = expected[row.execution_id]
                if (
                    eligible[row.execution_id] != (item.outcome.root_thread_id, item.latest_segment)
                    or _child_value(row) != item.head
                ):
                    continue
                row.outcome_json = receipts[row.execution_id]
                row.selected_checkpoint_digest = None
                row.selected_checkpoint_schema_version = None
                count += 1

        await try_write_transaction(self._sessions, apply)
        return count
