"""Short-transaction persistence and authentication for revocable share grants."""

from __future__ import annotations

import hashlib
import hmac
import secrets
from datetime import UTC, datetime, timedelta
from uuid import uuid4

from sqlalchemy import or_, select
from sqlalchemy.orm import Session

from a13n_harness_ui.errors import HarnessUiError
from a13n_harness_ui.share_models import ShareCreate, ShareCreated, ShareGrant, SharePermission, ShareScope

from .database import DatabaseSessions, short_session, write_transaction
from .models import ShareGrantRecord


def unavailable() -> HarnessUiError:
    return HarnessUiError("This sharing link has expired, was revoked, or is unavailable.", code="share_unavailable")


def _active(record: ShareGrantRecord) -> None:
    if record.revoked_at is not None or (record.expires_at is not None and record.expires_at <= datetime.now(UTC)):
        raise unavailable()


def _view(record: ShareGrantRecord) -> ShareGrant:
    return ShareGrant.model_validate(
        {
            "share_id": record.share_id,
            "scope": record.scope,
            "target_id": record.target_id,
            "permission": record.permission,
            "created_at": record.created_at,
            "expires_at": record.expires_at,
            "revoked_at": record.revoked_at,
        }
    )


class ShareRepository:
    def __init__(self, sessions: DatabaseSessions) -> None:
        self._sessions = sessions

    async def create(self, command: ShareCreate) -> ShareCreated:
        key = secrets.token_urlsafe(32)
        now = datetime.now(UTC)
        hours = command.lifetime_hours
        record = ShareGrantRecord(
            share_id=f"share_{uuid4().hex}",
            scope=command.scope,
            target_id=command.target_id,
            permission=command.permission,
            token_digest=hashlib.sha256(key.encode()).hexdigest(),
            created_at=now,
            expires_at=now + timedelta(hours=hours) if hours is not None else None,
        )

        def persist(session: Session) -> None:
            session.add(record)

        await write_transaction(self._sessions, persist)
        return ShareCreated(grant=_view(record), key=key)

    async def list(self, scope: ShareScope, target_id: str) -> tuple[ShareGrant, ...]:
        async with short_session(self._sessions) as session:
            records = await session.scalars(
                select(ShareGrantRecord)
                .where(
                    ShareGrantRecord.scope == scope,
                    ShareGrantRecord.target_id == target_id,
                    ShareGrantRecord.revoked_at.is_(None),
                    or_(ShareGrantRecord.expires_at.is_(None), ShareGrantRecord.expires_at > datetime.now(UTC)),
                )
                .order_by(ShareGrantRecord.created_at.desc())
            )
            return tuple(_view(record) for record in records)

    async def authenticate(self, share_id: str, key: str) -> ShareGrant:
        async with short_session(self._sessions) as session:
            record = await session.get(ShareGrantRecord, share_id)
            digest = hashlib.sha256(key.encode()).hexdigest()
            if record is None or not hmac.compare_digest(record.token_digest, digest):
                raise unavailable()
            _active(record)
            return _view(record)

    async def active(self, share_id: str) -> ShareGrant:
        """Recheck an already authenticated connection, including permission changes."""
        async with short_session(self._sessions) as session:
            record = await session.get(ShareGrantRecord, share_id)
            if record is None:
                raise unavailable()
            _active(record)
            return _view(record)

    async def update(self, share_id: str, permission: SharePermission) -> ShareGrant:
        def persist(session: Session) -> ShareGrant:
            record = session.get(ShareGrantRecord, share_id)
            if record is None:
                raise unavailable()
            _active(record)
            record.permission = permission
            return _view(record)

        return await write_transaction(self._sessions, persist)

    async def revoke(self, share_id: str) -> None:
        def persist(session: Session) -> None:
            record = session.get(ShareGrantRecord, share_id)
            if record is None:
                raise unavailable()
            if record.revoked_at is None:
                record.revoked_at = datetime.now(UTC)

        await write_transaction(self._sessions, persist)
