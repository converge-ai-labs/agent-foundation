"""One current CRDT value per WebUI composer, never an edit or execution log."""

from __future__ import annotations

import json
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import Literal

from sqlalchemy import NotNullable, delete, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from a13n_harness_ui.errors import StoreConflictError, StoreError

from .database import DatabaseSessions, short_session, write_transaction
from .models import ThreadRecord, WebuiDraftRecord, WebuiNewDraftRecord

DRAFT_RETENTION = timedelta(days=30)
_UNSET = object()


@dataclass(frozen=True, slots=True)
class StoredDraft:
    thread_id: str
    draft_id: str
    document_update: bytes
    options_update: bytes
    unsent_since: datetime | None
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class StoredNewDraft:
    draft_id: str
    document_update: bytes
    options_update: bytes
    defaults_json: str
    config_version: int
    coordinator: bool
    coordinator_thread_id: str | None
    acp_options_json: str | None
    preview_text: str
    attachment_count: int
    unsent_since: datetime | None
    converted_thread_id: str | None
    converted_at: datetime | None
    discarded_at: datetime | None
    conversion_source_id: str | None
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class NewDraftSummaryRow:
    draft_id: str
    project_id: str | None
    coordinator: bool
    coordinator_thread_id: str | None
    config_version: int
    preview_text: str
    attachment_count: int
    unsent_since: datetime
    created_at: datetime
    updated_at: datetime


@dataclass(frozen=True, slots=True)
class PromotedDraftHandoff:
    draft_id: str
    document_update: bytes
    options_update: bytes
    unsent_since: datetime | None
    expected_version: int | None = None
    source_id: str | None = None


def _project_id_from_defaults(defaults_json: str) -> str | None:
    try:
        parsed = json.loads(defaults_json)
    except ValueError:
        return None
    if isinstance(parsed, dict):
        value = parsed.get("project_id")
        if isinstance(value, str) and value:
            return value
    return None


def _stored_new_draft(row: WebuiNewDraftRecord) -> StoredNewDraft:
    return StoredNewDraft(
        draft_id=row.draft_id,
        document_update=row.document_update,
        options_update=row.options_update,
        defaults_json=row.defaults_json,
        config_version=row.config_version,
        coordinator=row.coordinator,
        coordinator_thread_id=row.coordinator_thread_id,
        acp_options_json=row.acp_options_json,
        preview_text=row.preview_text,
        attachment_count=row.attachment_count,
        unsent_since=row.unsent_since,
        converted_thread_id=row.converted_thread_id,
        converted_at=row.converted_at,
        discarded_at=row.discarded_at,
        conversion_source_id=row.conversion_source_id,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


def _discard(row: WebuiNewDraftRecord, now: datetime) -> None:
    row.discarded_at = now
    row.document_update = b""
    row.options_update = b""
    row.defaults_json = "{}"
    row.acp_options_json = None
    row.preview_text = ""
    row.attachment_count = 0
    row.unsent_since = None
    row.coordinator = False
    row.coordinator_thread_id = None


class DraftRepository:
    def __init__(self, sessions: DatabaseSessions) -> None:
        self._sessions = sessions

    async def get(self, thread_id: str) -> StoredDraft | None:
        async with short_session(self._sessions) as session:
            row = await session.get(WebuiDraftRecord, thread_id)
            return (
                None
                if row is None
                else StoredDraft(
                    thread_id=row.thread_id,
                    draft_id=row.draft_id,
                    document_update=row.document_update,
                    options_update=row.options_update,
                    unsent_since=row.unsent_since,
                    updated_at=row.updated_at,
                )
            )

    async def save(self, value: StoredDraft) -> None:
        try:

            def persist(session: Session) -> None:
                row = session.get(WebuiDraftRecord, value.thread_id)
                if row is None:
                    row = WebuiDraftRecord(thread_id=value.thread_id)
                    session.add(row)
                row.draft_id = value.draft_id
                row.document_update = value.document_update
                row.options_update = value.options_update
                row.unsent_since = value.unsent_since
                row.updated_at = value.updated_at

            await write_transaction(self._sessions, persist)
        except SQLAlchemyError as exc:
            raise StoreError(
                "Couldn't save the shared draft. Your unacknowledged edits remain in this browser.",
                code="draft_save_failed",
            ) from exc

    async def unsent(self) -> tuple[tuple[str, str, datetime], ...]:
        async with short_session(self._sessions) as session:
            rows = await session.execute(
                select(
                    WebuiDraftRecord.thread_id, WebuiDraftRecord.draft_id, NotNullable(WebuiDraftRecord.unsent_since)
                )
                .join(ThreadRecord, ThreadRecord.thread_id == WebuiDraftRecord.thread_id)
                .where(ThreadRecord.hidden.is_(False), WebuiDraftRecord.unsent_since.is_not(None))
            )
            return tuple((thread_id, draft_id, since) for thread_id, draft_id, since in rows)

    async def prune(self, *, active: tuple[str, ...], limit: int = 100) -> tuple[str, ...]:
        def persist(session: Session) -> tuple[str, ...]:
            candidates = (
                select(WebuiDraftRecord.thread_id)
                .where(
                    WebuiDraftRecord.updated_at < datetime.now(UTC) - DRAFT_RETENTION,
                    WebuiDraftRecord.unsent_since.is_(None),
                )
                .where(WebuiDraftRecord.thread_id.not_in(active))
                .order_by(WebuiDraftRecord.updated_at, WebuiDraftRecord.thread_id)
                .limit(limit)
            )
            removed = tuple((session.scalars(candidates)).all())
            if removed:
                session.execute(delete(WebuiDraftRecord).where(WebuiDraftRecord.thread_id.in_(removed)))
            return removed

        return await write_transaction(self._sessions, persist)


class NewDraftRepository:
    def __init__(self, sessions: DatabaseSessions) -> None:
        self._sessions = sessions

    async def get(self, draft_id: str) -> StoredNewDraft | None:
        async with short_session(self._sessions) as session:
            row = await session.get(WebuiNewDraftRecord, draft_id)
            return None if row is None else _stored_new_draft(row)

    async def create(self, value: StoredNewDraft) -> tuple[StoredNewDraft, bool]:
        """Insert a pre-Thread draft idempotently by draft_id."""
        try:

            def persist(session: Session) -> tuple[StoredNewDraft, bool]:
                existing = session.get(WebuiNewDraftRecord, value.draft_id)
                if existing is not None:
                    return _stored_new_draft(existing), False
                row = WebuiNewDraftRecord(
                    draft_id=value.draft_id,
                    document_update=value.document_update,
                    options_update=value.options_update,
                    defaults_json=value.defaults_json,
                    config_version=value.config_version,
                    coordinator=value.coordinator,
                    coordinator_thread_id=value.coordinator_thread_id,
                    acp_options_json=value.acp_options_json,
                    preview_text=value.preview_text,
                    attachment_count=value.attachment_count,
                    unsent_since=value.unsent_since,
                    converted_thread_id=value.converted_thread_id,
                    converted_at=value.converted_at,
                    conversion_source_id=value.conversion_source_id,
                    created_at=value.created_at,
                    updated_at=value.updated_at,
                )
                session.add(row)
                session.flush()
                return _stored_new_draft(row), True

            return await write_transaction(self._sessions, persist)
        except SQLAlchemyError as exc:
            raise StoreError(
                "Couldn't save the draft. Your unacknowledged edits remain in this browser.",
                code="draft_save_failed",
            ) from exc

    async def list_active(self) -> tuple[NewDraftSummaryRow, ...]:
        cutoff = datetime.now(UTC) - DRAFT_RETENTION
        async with short_session(self._sessions) as session:
            rows = await session.execute(
                select(
                    WebuiNewDraftRecord.draft_id,
                    WebuiNewDraftRecord.defaults_json,
                    WebuiNewDraftRecord.coordinator,
                    WebuiNewDraftRecord.coordinator_thread_id,
                    WebuiNewDraftRecord.config_version,
                    WebuiNewDraftRecord.preview_text,
                    WebuiNewDraftRecord.attachment_count,
                    NotNullable(WebuiNewDraftRecord.unsent_since),
                    WebuiNewDraftRecord.created_at,
                    WebuiNewDraftRecord.updated_at,
                )
                .where(WebuiNewDraftRecord.converted_thread_id.is_(None), WebuiNewDraftRecord.discarded_at.is_(None))
                .where(WebuiNewDraftRecord.unsent_since.is_not(None))
                .where(WebuiNewDraftRecord.updated_at >= cutoff)
                .order_by(WebuiNewDraftRecord.updated_at.desc(), WebuiNewDraftRecord.draft_id.asc())
            )
            return tuple(
                NewDraftSummaryRow(
                    draft_id=draft_id,
                    project_id=_project_id_from_defaults(defaults_json),
                    coordinator=coordinator,
                    coordinator_thread_id=coordinator_thread_id,
                    config_version=config_version,
                    preview_text=preview_text,
                    attachment_count=attachment_count,
                    unsent_since=unsent_since,
                    created_at=created_at,
                    updated_at=updated_at,
                )
                for (
                    draft_id,
                    defaults_json,
                    coordinator,
                    coordinator_thread_id,
                    config_version,
                    preview_text,
                    attachment_count,
                    unsent_since,
                    created_at,
                    updated_at,
                ) in rows
            )

    async def save_content(
        self,
        draft_id: str,
        *,
        document_update: bytes,
        options_update: bytes,
        preview_text: str,
        attachment_count: int,
        unsent_since: datetime | None,
        updated_at: datetime,
    ) -> None:
        try:

            def persist(session: Session) -> None:
                row = session.get(WebuiNewDraftRecord, draft_id)
                if row is None or row.discarded_at is not None:
                    raise StoreError("Draft not found.", code="draft_missing")
                if row.converted_thread_id is not None:
                    raise StoreConflictError("This draft has already been sent.", code="draft_already_promoted")
                row.document_update = document_update
                row.options_update = options_update
                row.preview_text = preview_text
                row.attachment_count = attachment_count
                row.unsent_since = unsent_since
                row.updated_at = updated_at

            await write_transaction(self._sessions, persist)
        except (StoreError, StoreConflictError):
            raise
        except SQLAlchemyError as exc:
            raise StoreError(
                "Couldn't save the shared draft. Your unacknowledged edits remain in this browser.",
                code="draft_save_failed",
            ) from exc

    async def update_config(
        self,
        draft_id: str,
        *,
        expected_version: int,
        defaults_json: str | object = _UNSET,
        coordinator: bool | object = _UNSET,
        coordinator_thread_id: str | object | None = _UNSET,
        acp_options_json: str | object | None = _UNSET,
        updated_at: datetime,
    ) -> StoredNewDraft:
        try:

            def persist(session: Session) -> StoredNewDraft:
                row = session.get(WebuiNewDraftRecord, draft_id)
                if row is None or row.discarded_at is not None:
                    raise StoreError("Draft not found.", code="draft_missing")
                if row.converted_thread_id is not None:
                    raise StoreConflictError("This draft has already been sent.", code="draft_already_promoted")
                if row.config_version != expected_version:
                    raise StoreConflictError(
                        "Draft settings changed elsewhere. Refresh before trying again.",
                        code="draft_config_conflict",
                    )
                if defaults_json is not _UNSET:
                    assert isinstance(defaults_json, str)
                    row.defaults_json = defaults_json
                if coordinator is not _UNSET:
                    assert isinstance(coordinator, bool)
                    row.coordinator = coordinator
                if coordinator_thread_id is not _UNSET:
                    assert coordinator_thread_id is None or isinstance(coordinator_thread_id, str)
                    row.coordinator_thread_id = coordinator_thread_id
                if acp_options_json is not _UNSET:
                    assert acp_options_json is None or isinstance(acp_options_json, str)
                    row.acp_options_json = acp_options_json
                row.config_version += 1
                row.updated_at = updated_at
                session.flush()
                return _stored_new_draft(row)

            return await write_transaction(self._sessions, persist)
        except (StoreError, StoreConflictError):
            raise
        except SQLAlchemyError as exc:
            raise StoreError("Couldn't save draft settings.", code="draft_save_failed") from exc

    async def delete_unconverted(self, draft_id: str) -> Literal["deleted", "missing", "promoted"]:
        def persist(session: Session) -> Literal["deleted", "missing", "promoted"]:
            row = session.get(WebuiNewDraftRecord, draft_id)
            if row is None or row.discarded_at is not None:
                return "missing"
            if row.converted_thread_id is not None:
                return "promoted"
            _discard(row, datetime.now(UTC))
            return "deleted"

        return await write_transaction(self._sessions, persist)

    async def delete_if_empty(self, draft_id: str) -> bool:
        def persist(session: Session) -> bool:
            row = session.get(WebuiNewDraftRecord, draft_id)
            if (
                row is None
                or row.discarded_at is not None
                or row.converted_thread_id is not None
                or row.unsent_since is not None
            ):
                return False
            _discard(row, datetime.now(UTC))
            return True

        return await write_transaction(self._sessions, persist)

    async def active_ids(self) -> tuple[str, ...]:
        cutoff = datetime.now(UTC) - DRAFT_RETENTION
        async with short_session(self._sessions) as session:
            return tuple(
                (
                    await session.scalars(
                        select(WebuiNewDraftRecord.draft_id)
                        .where(
                            WebuiNewDraftRecord.converted_thread_id.is_(None),
                            WebuiNewDraftRecord.discarded_at.is_(None),
                        )
                        .where(WebuiNewDraftRecord.updated_at >= cutoff)
                    )
                ).all()
            )

    async def prune(self, *, active: tuple[str, ...], limit: int = 100) -> tuple[str, ...]:
        def persist(session: Session) -> tuple[str, ...]:
            now = datetime.now(UTC)
            candidates = (
                select(WebuiNewDraftRecord)
                .where(WebuiNewDraftRecord.discarded_at.is_(None))
                .where(WebuiNewDraftRecord.updated_at < now - DRAFT_RETENTION)
                .where(WebuiNewDraftRecord.draft_id.not_in(active))
                .order_by(WebuiNewDraftRecord.updated_at, WebuiNewDraftRecord.draft_id)
                .limit(limit)
            )
            rows = (session.scalars(candidates)).all()
            for row in rows:
                _discard(row, now)
            return tuple(row.draft_id for row in rows)

        return await write_transaction(self._sessions, persist)
