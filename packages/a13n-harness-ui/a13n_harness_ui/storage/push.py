"""Persistent opt-in subscriptions; delivery itself is deliberately best effort."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from sqlalchemy import delete, select
from sqlalchemy.orm import Session

from a13n_harness_ui.push_models import PushKeys, PushSubscriptionInput

from .database import DatabaseSessions, short_session, write_transaction
from .models import WebPushKeyRecord, WebPushSubscriptionRecord


class PushRepository:
    def __init__(self, sessions: DatabaseSessions) -> None:
        self._sessions = sessions

    async def private_key(self) -> str:
        async with short_session(self._sessions) as session:
            record = await session.get(WebPushKeyRecord, 1)
            if record is not None:
                return record.private_key

        # Recheck under the cross-process writer lock only for first initialization.
        def create_key(session: Session) -> str:
            record = session.get(WebPushKeyRecord, 1)
            if record is None:
                key = ec.generate_private_key(ec.SECP256R1())
                pem = key.private_bytes(
                    serialization.Encoding.PEM,
                    serialization.PrivateFormat.PKCS8,
                    serialization.NoEncryption(),
                ).decode()
                record = WebPushKeyRecord(singleton_id=1, private_key=pem)
                session.add(record)
            return record.private_key

        return await write_transaction(self._sessions, create_key)

    async def save(self, subscription: PushSubscriptionInput) -> str:
        def persist(session: Session) -> None:
            record = session.get(WebPushSubscriptionRecord, subscription.subscription_id)
            if record is None:
                record = WebPushSubscriptionRecord(subscription_id=subscription.subscription_id)
                session.add(record)
            record.endpoint = subscription.endpoint
            record.p256dh = subscription.keys.p256dh
            record.auth = subscription.keys.auth
            record.origin = subscription.origin
            # Older open tabs omit this preference when refreshing the same endpoint.
            if "only_browser_id" in subscription.model_fields_set:
                record.only_browser_id = subscription.only_browser_id
            record.scope = subscription.scope
            record.language = subscription.language
            record.updated_at = datetime.now(UTC)

        await write_transaction(self._sessions, persist)
        return subscription.subscription_id

    async def get(self, subscription_id: str) -> PushSubscriptionInput | None:
        async with short_session(self._sessions) as session:
            record = await session.get(WebPushSubscriptionRecord, subscription_id)
            return None if record is None else _subscription(record)

    async def mark_active(self, subscription_id: str) -> bool:
        now = datetime.now(UTC)
        cutoff = now - timedelta(minutes=5)
        async with short_session(self._sessions) as session:
            row = (
                await session.execute(
                    select(WebPushSubscriptionRecord.last_active_at).where(
                        WebPushSubscriptionRecord.subscription_id == subscription_id
                    )
                )
            ).one_or_none()
        if row is None:
            return False
        if row.last_active_at is not None and row.last_active_at >= cutoff:
            return True

        def mark(session: Session) -> bool:
            record = session.get(WebPushSubscriptionRecord, subscription_id)
            if record is None:
                return False
            if record.last_active_at is None or record.last_active_at < cutoff:
                record.last_active_at = record.updated_at = datetime.now(UTC)
            return True

        return await write_transaction(self._sessions, mark)

    async def recipients(self) -> tuple[PushSubscriptionInput, ...]:
        now = datetime.now(UTC)
        cutoff = now - timedelta(days=90)

        def persist(session: Session) -> tuple[PushSubscriptionInput, ...]:
            session.execute(delete(WebPushSubscriptionRecord).where(WebPushSubscriptionRecord.updated_at < cutoff))
            records = (
                session.scalars(
                    select(WebPushSubscriptionRecord).where(
                        WebPushSubscriptionRecord.last_active_at > now - timedelta(hours=6)
                    )
                )
            ).all()
            return tuple(_subscription(record) for record in records)

        return await write_transaction(self._sessions, persist)

    async def remove(self, subscription_id: str, *, expected_auth: str | None = None) -> None:
        def persist(session: Session) -> None:
            statement = delete(WebPushSubscriptionRecord).where(
                WebPushSubscriptionRecord.subscription_id == subscription_id
            )
            if expected_auth is not None:
                statement = statement.where(WebPushSubscriptionRecord.auth == expected_auth)
            session.execute(statement)

        await write_transaction(self._sessions, persist)


def _subscription(record: WebPushSubscriptionRecord) -> PushSubscriptionInput:
    return PushSubscriptionInput(
        endpoint=record.endpoint,
        keys=PushKeys(p256dh=record.p256dh, auth=record.auth),
        origin=record.origin,
        scope=record.scope,
        only_browser_id=record.only_browser_id,
        language=record.language,
    )
