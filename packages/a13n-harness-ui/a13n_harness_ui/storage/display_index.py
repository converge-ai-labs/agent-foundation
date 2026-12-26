"""Exact-source display metadata and disposable sidecar selection."""

from __future__ import annotations

from dataclasses import dataclass

from pydantic import BaseModel, ConfigDict
from sqlalchemy import case, delete, desc, func, or_, select, tuple_, update
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from .database import DatabaseSessions, short_session, write_transaction
from .models import ChildExecutionRecord, DisplayIndexRecord, DisplaySidecarRecord, ThreadRecord
from .objects import ObjectKind, ObjectRef

PROJECTION_VERSION = 3
_INDEX_BATCH = 128


class DisplayHeader(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    run_composition: ObjectRef | None = None
    latest_request_tokens: int | None = None
    context_empty: bool | None = None
    title_head: str = ""
    title_tail: str = ""
    materialization_checked: bool = False
    materialization_version: int | None = None


@dataclass(frozen=True, slots=True)
class DisplaySelection:
    source_id: str
    completion_version: int
    continuation_version: str | None
    sidecar: ObjectRef | None


def _sidecar_ref(digest: str | None) -> ObjectRef | None:
    if digest is None:
        return None
    return ObjectRef(object_kind=ObjectKind.continuation_display, object_schema_version="1", logical_digest=digest)


def _current_source():
    from .repositories import child_display_source

    source = child_display_source()
    child = (
        select(source)
        .where(
            ChildExecutionRecord.child_thread_id == ThreadRecord.thread_id,
            source.is_not(None),
        )
        .order_by(ChildExecutionRecord.segment_index.desc())
        .limit(1)
        .correlate(ThreadRecord)
        .scalar_subquery()
    )
    return func.coalesce(
        case((ThreadRecord.parent_thread_id.is_not(None), child)),
        ThreadRecord.continuation_digest,
        "initial:" + ThreadRecord.initial_state_digest,
    )


def live_sidecars():
    return (
        select(DisplaySidecarRecord.display_digest, DisplaySidecarRecord.thread_id, DisplaySidecarRecord.source_id)
        .join(ThreadRecord, ThreadRecord.thread_id == DisplaySidecarRecord.thread_id)
        .where(
            DisplaySidecarRecord.projection_version.in_((2, PROJECTION_VERSION)),
            DisplaySidecarRecord.source_id == _current_source(),
        )
    )


class DisplayIndex:
    def __init__(self, sessions: DatabaseSessions) -> None:
        self._sessions = sessions

    async def sidecar(self, thread_id: str, source_id: str) -> ObjectRef | None:
        async with short_session(self._sessions) as session:
            digest = await session.scalar(
                select(DisplaySidecarRecord.display_digest)
                .where(
                    DisplaySidecarRecord.thread_id == thread_id,
                    DisplaySidecarRecord.source_id == source_id,
                    DisplaySidecarRecord.projection_version.in_((2, PROJECTION_VERSION)),
                )
                .order_by(desc(DisplaySidecarRecord.projection_version))
                .limit(1)
            )
        return _sidecar_ref(digest)

    async def current(self, thread_id: str, source_id: str) -> DisplaySelection | None:
        """Read source admission, sidecar and completion version in one indexed query."""
        async with short_session(self._sessions) as session:
            row = (
                await session.execute(
                    select(
                        _current_source(),
                        ThreadRecord.completion_version,
                        case((ThreadRecord.parent_thread_id.is_(None), ThreadRecord.continuation_schema_version)),
                        DisplaySidecarRecord.display_digest,
                    )
                    .outerjoin(
                        DisplaySidecarRecord,
                        (DisplaySidecarRecord.thread_id == ThreadRecord.thread_id)
                        & (DisplaySidecarRecord.source_id == source_id)
                        & (DisplaySidecarRecord.projection_version.in_((2, PROJECTION_VERSION))),
                    )
                    .where(ThreadRecord.thread_id == thread_id)
                    .order_by(desc(DisplaySidecarRecord.projection_version))
                    .limit(1)
                )
            ).one_or_none()
        if row is None:
            return None
        current, completion, continuation, digest = row
        return DisplaySelection(current, completion, continuation, _sidecar_ref(digest))

    async def revoke_sidecar(self, thread_id: str, source_id: str, digest: str) -> None:
        """Discard only the mapping whose payload failed verification."""

        def revoke(session: Session) -> None:
            removed = session.scalar(
                delete(DisplaySidecarRecord)
                .where(
                    DisplaySidecarRecord.thread_id == thread_id,
                    DisplaySidecarRecord.source_id == source_id,
                    DisplaySidecarRecord.projection_version.in_((2, PROJECTION_VERSION)),
                    DisplaySidecarRecord.display_digest == digest,
                )
                .returning(DisplaySidecarRecord.display_digest)
            )
            if removed is not None:
                session.execute(
                    update(DisplayIndexRecord)
                    .where(
                        DisplayIndexRecord.thread_id == thread_id,
                        DisplayIndexRecord.source_id == source_id,
                    )
                    .values(
                        metadata_json=func.json_set(
                            DisplayIndexRecord.metadata_json, "$.materialization_checked", False
                        )
                    )
                )

        await write_transaction(self._sessions, revoke)

    async def read_header(self, thread_id: str, source_id: str) -> DisplayHeader | None:
        async with short_session(self._sessions) as session:
            data = await session.scalar(
                select(DisplayIndexRecord.metadata_json).where(
                    DisplayIndexRecord.thread_id == thread_id,
                    DisplayIndexRecord.source_id == source_id,
                )
            )
        return DisplayHeader.model_validate_json(data) if data is not None else None

    async def select(
        self, thread_id: str, source_id: str, header: DisplayHeader, display: ObjectRef | None = None
    ) -> bool:
        """Install an index header and, if present, its GC root under one source CAS."""
        # Context accounting and materialization can finish in either order.
        # Only revocation clears the checked flag for a selected source.
        if header.materialization_checked:
            header = header.model_copy(update={"materialization_version": PROJECTION_VERSION})
        patch = header.model_dump_json(
            exclude_none=True,
            exclude=None if header.materialization_checked else {"materialization_checked", "materialization_version"},
        )

        def publish(session: Session) -> bool:
            actual = session.scalar(select(_current_source()).where(ThreadRecord.thread_id == thread_id))
            if actual != source_id:
                return False
            session.execute(
                insert(DisplayIndexRecord)
                .values(
                    thread_id=thread_id,
                    source_id=source_id,
                    metadata_json=patch,
                )
                .on_conflict_do_update(
                    index_elements=[DisplayIndexRecord.thread_id, DisplayIndexRecord.source_id],
                    set_={"metadata_json": func.json_patch(DisplayIndexRecord.metadata_json, patch)},
                )
            )
            if display is not None:
                if display.object_kind != ObjectKind.continuation_display:
                    raise ValueError("Invalid display sidecar kind")
                session.execute(
                    delete(DisplaySidecarRecord).where(
                        DisplaySidecarRecord.thread_id == thread_id,
                        DisplaySidecarRecord.source_id == source_id,
                        DisplaySidecarRecord.projection_version == 2,
                    )
                )
                session.execute(
                    insert(DisplaySidecarRecord)
                    .values(
                        thread_id=thread_id,
                        source_id=source_id,
                        projection_version=PROJECTION_VERSION,
                        display_digest=display.logical_digest,
                    )
                    .on_conflict_do_update(
                        index_elements=[
                            DisplaySidecarRecord.thread_id,
                            DisplaySidecarRecord.source_id,
                            DisplaySidecarRecord.projection_version,
                        ],
                        set_={"display_digest": display.logical_digest},
                    )
                )
            return True

        return await write_transaction(self._sessions, publish)

    async def newest_missing(self, *, limit: int = 16, preferred: tuple[str, ...] = ()) -> tuple[tuple[str, str], ...]:
        source = _current_source().label("source_id")
        async with short_session(self._sessions) as session:
            rows = await session.execute(
                select(ThreadRecord.thread_id, source)
                .where(
                    ThreadRecord.parent_thread_id.is_(None),
                    ThreadRecord.continuation_digest.is_not(None),
                    # An explicit legacy open may have a checked header from an older projection.
                    or_(
                        ThreadRecord.thread_id.in_(preferred),
                        ~select(DisplayIndexRecord.thread_id)
                        .where(
                            DisplayIndexRecord.thread_id == ThreadRecord.thread_id,
                            DisplayIndexRecord.source_id == source,
                            func.json_extract(DisplayIndexRecord.metadata_json, "$.materialization_checked") == 1,
                            func.json_extract(DisplayIndexRecord.metadata_json, "$.materialization_version")
                            == PROJECTION_VERSION,
                        )
                        .exists(),
                    ),
                )
                .order_by(
                    desc(ThreadRecord.thread_id.in_(preferred)),
                    desc(func.coalesce(ThreadRecord.touched_at, ThreadRecord.created_at)),
                    ThreadRecord.thread_id,
                )
                .limit(limit)
            )
            return tuple((thread_id, source_id) for thread_id, source_id in rows)

    async def prune(self) -> None:
        """Drop stale metadata. Root eligibility ends at selection, before pruning."""
        sidecar_columns = (
            DisplaySidecarRecord.thread_id,
            DisplaySidecarRecord.source_id,
            DisplaySidecarRecord.projection_version,
        )
        stale = (
            select(*sidecar_columns)
            .join(ThreadRecord)
            .where(
                (DisplaySidecarRecord.source_id != _current_source())
                | (DisplaySidecarRecord.projection_version.not_in((2, PROJECTION_VERSION)))
            )
            .limit(_INDEX_BATCH)
        )
        header_columns = (DisplayIndexRecord.thread_id, DisplayIndexRecord.source_id)
        obsolete = (
            select(*header_columns)
            .join(ThreadRecord)
            .where(DisplayIndexRecord.source_id != _current_source())
            .limit(_INDEX_BATCH)
        )

        def prune(session: Session) -> None:
            session.execute(delete(DisplaySidecarRecord).where(tuple_(*sidecar_columns).in_(stale)))
            session.execute(delete(DisplayIndexRecord).where(tuple_(*header_columns).in_(obsolete)))

        await write_transaction(self._sessions, prune)
