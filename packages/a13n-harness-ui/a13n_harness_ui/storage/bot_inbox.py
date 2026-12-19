"""One automatic inbox and atomic Heartbeat clock; no execution waits."""

import json
from datetime import UTC, datetime, timedelta
from typing import Literal, cast
from uuid import uuid4

from sqlalchemy import delete, select
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from a13n_harness_ui.bot_models import BotInboxInput, BotState
from a13n_harness_ui.configuration.models import BotConfiguration
from a13n_harness_ui.errors import ThreadError

from .database import DatabaseSessions, short_session, write_transaction
from .models import BotInboxRecord, BotStateRecord, ConnectorConfigurationRecord


def serialize_batch(inputs: tuple[BotInboxInput, ...]) -> str:
    return json.dumps([item.model_dump(mode="json") for item in inputs], ensure_ascii=False, separators=(",", ":"))


class BotInboxRepository:
    def __init__(self, sessions: DatabaseSessions) -> None:
        self._sessions = sessions

    async def heartbeat(self, *, policy: BotConfiguration, now: datetime, text: str) -> bool:
        """Retain/coalesce a due opportunity and advance its clock in one transaction."""
        async with short_session(self._sessions) as session:
            row = await session.get(BotStateRecord, 1)
            state = BotState() if row is None else BotState.model_validate_json(row.payload)
            if not policy.heartbeat_enabled:
                has_heartbeat = (
                    await session.scalar(
                        select(BotInboxRecord.input_id).where(BotInboxRecord.source == "heartbeat").limit(1)
                    )
                    is not None
                )
                if not has_heartbeat and state.next_heartbeat_at is None and state.heartbeat_interval_seconds is None:
                    return False
            elif not policy.enabled:
                if state.next_heartbeat_at is None and state.heartbeat_interval_seconds is None:
                    return False
            elif (
                state.next_heartbeat_at is not None
                and state.heartbeat_interval_seconds == policy.interval_seconds
                and state.next_heartbeat_at > now
            ):
                return False

        def persist(session: Session) -> bool:
            due = False
            row = session.get(BotStateRecord, 1)
            state = BotState() if row is None else BotState.model_validate_json(row.payload)
            next_at = state.next_heartbeat_at
            interval = state.heartbeat_interval_seconds
            if not policy.heartbeat_enabled:
                session.execute(delete(BotInboxRecord).where(BotInboxRecord.source == "heartbeat"))
            if not policy.enabled or not policy.heartbeat_enabled:
                next_at, interval = None, None
            elif next_at is None or interval != policy.interval_seconds:
                next_at, interval = now + timedelta(seconds=policy.interval_seconds), policy.interval_seconds
            elif next_at <= now:
                due = True
                session.execute(
                    insert(BotInboxRecord)
                    .values(
                        input_id=f"heartbeat-{uuid4().hex}",
                        source="heartbeat",
                        connector_id=None,
                        source_event_id=next_at.isoformat(),
                        event_type="heartbeat",
                        text=text,
                        created_at=now,
                    )
                    .on_conflict_do_nothing()
                )
                next_at = now + timedelta(seconds=policy.interval_seconds)
            updated = state.model_copy(update={"next_heartbeat_at": next_at, "heartbeat_interval_seconds": interval})
            if updated != state:
                if row is None:
                    session.add(BotStateRecord(singleton_id=1, payload=updated.model_dump_json()))
                else:
                    row.payload = updated.model_dump_json()
            return due

        return await write_transaction(self._sessions, persist)

    async def thread_message(
        self, *, source_thread_id: str, source_thread_title: str | None, text: str, kind: Literal["task", "report"]
    ) -> str:
        input_id = f"thread-{uuid4().hex}"
        envelope = BotInboxInput(
            input_id=input_id,
            source="thread",
            source_thread_id=source_thread_id,
            source_thread_title=source_thread_title,
            source_event_id=input_id,
            event_type=kind,
            text=text,
            created_at=datetime.now(UTC),
        )
        if len(serialize_batch((envelope,)).encode("utf-8")) > 60 * 1024:
            raise ThreadError(
                "Thread message envelope exceeds the automatic batch limit.", code="thread_message_too_large"
            )

        def persist(session: Session) -> None:
            session.add(BotInboxRecord(**envelope.model_dump()))

        await write_transaction(self._sessions, persist)
        return input_id

    async def retain_schedule(self, occurrence_id: str, text: str) -> None:
        def persist(session: Session) -> None:
            session.add(
                BotInboxRecord(
                    input_id=occurrence_id,
                    source="schedule",
                    source_event_id=occurrence_id,
                    event_type="schedule",
                    text=text,
                    created_at=datetime.now(UTC),
                )
            )

        await write_transaction(self._sessions, persist)

    async def discard_schedule(self, occurrence_id: str | None = None) -> None:
        statement = delete(BotInboxRecord).where(BotInboxRecord.source == "schedule")
        if occurrence_id is not None:
            statement = statement.where(BotInboxRecord.source_event_id == occurrence_id)

        def persist(session: Session) -> None:
            session.execute(statement)

        await write_transaction(self._sessions, persist)

    async def pending(self) -> tuple[BotInboxInput, ...]:
        """Fair Heartbeat selection followed by oldest eligible Connector events."""
        async with short_session(self._sessions) as session:
            rows = (
                await session.scalars(
                    select(BotInboxRecord)
                    .outerjoin(ConnectorConfigurationRecord)
                    .where(
                        BotInboxRecord.source.in_(("heartbeat", "thread"))
                        | (
                            (BotInboxRecord.source == "connector")
                            & ConnectorConfigurationRecord.enabled.is_(True)
                            & ConnectorConfigurationRecord.deliver_to_bot.is_(True)
                        )
                    )
                    .order_by(
                        (BotInboxRecord.source == "heartbeat").desc(),
                        BotInboxRecord.created_at,
                        BotInboxRecord.input_id,
                    )
                    .limit(32)
                )
            ).all()
            result: tuple[BotInboxInput, ...] = ()
            for row in rows:
                item = BotInboxInput(
                    input_id=row.input_id,
                    source=cast(Literal["connector", "heartbeat", "thread"], row.source),
                    connector_id=row.connector_id,
                    source_thread_id=row.source_thread_id,
                    source_thread_title=row.source_thread_title,
                    source_event_id=row.source_event_id,
                    event_type=row.event_type,
                    text=row.text,
                    created_at=row.created_at,
                )
                candidate = (*result, item)
                if len(serialize_batch(candidate).encode("utf-8")) > 60 * 1024:
                    break
                result = candidate
            return result

    async def delivered(self, inputs: tuple[BotInboxInput, ...]) -> None:
        if inputs:

            def persist(session: Session) -> None:
                session.execute(
                    delete(BotInboxRecord).where(BotInboxRecord.input_id.in_(item.input_id for item in inputs))
                )

            await write_transaction(self._sessions, persist)
