"""Narrow retained Bot ingress and separately published user communication."""

from sqlalchemy import func, select, tuple_, update
from sqlalchemy.orm import Session

from a13n_harness_ui.bot_models import BOT_THREAD_ID, BotInput, BotMessage, BotState
from a13n_harness_ui.errors import ThreadError

from .database import DatabaseSessions, short_session, write_transaction
from .models import BotInputRecord, BotMessageRecord, BotStateRecord, ThreadRecord


class BotRepository:
    def __init__(self, sessions: DatabaseSessions) -> None:
        self._sessions = sessions

    async def state(self) -> BotState:
        async with short_session(self._sessions) as session:
            row = await session.get(BotStateRecord, 1)
            return BotState() if row is None else BotState.model_validate_json(row.payload)

    async def save_state(self, state: BotState) -> None:
        def persist(session: Session) -> None:
            _write_state(session, session.get(BotStateRecord, 1), state)

        await write_transaction(self._sessions, persist)

    async def get_input(self, input_id: str) -> BotInput | None:
        async with short_session(self._sessions) as session:
            row = await session.get(BotInputRecord, input_id)
            return BotInput.model_validate_json(row.payload) if row is not None else None

    async def retain(self, item: BotInput) -> BotInput:
        def persist(session: Session) -> BotInput:
            row = session.get(BotInputRecord, item.input_id)
            if row is not None:
                previous = BotInput.model_validate_json(row.payload)
                if (previous.source, previous.text, previous.parts, previous.source_id, previous.causation_id) != (
                    item.source,
                    item.text,
                    item.parts,
                    item.source_id,
                    item.causation_id,
                ):
                    raise ThreadError("This Bot input ID already has different content.", code="bot_input_conflict")
                return previous
            pending = session.scalar(
                select(func.count())
                .select_from(BotInputRecord)
                .where(BotInputRecord.state.in_(("queued", "dispatching", "admitted")))
            )
            if pending is not None and pending >= 16:
                raise ThreadError("Bot has 16 pending inputs. Inspect them before adding more.", code="bot_input_full")
            session.add(
                BotInputRecord(
                    input_id=item.input_id, state=item.state, created_at=item.created_at, payload=item.model_dump_json()
                )
            )
            return item

        return await write_transaction(self._sessions, persist)

    async def save_input(self, item: BotInput) -> None:
        def persist(session: Session) -> None:
            _write_input(session, item)

        await write_transaction(self._sessions, persist)

    async def interrupt_input(self, item: BotInput, message: str, *, pause: bool) -> None:
        """Settle the input and its diagnostic together so recovery never loses a pending input."""

        def persist(session: Session) -> None:
            _write_input(session, item.model_copy(update={"state": "interrupted", "error": message}))
            row = session.get(BotStateRecord, 1)
            state = BotState() if row is None else BotState.model_validate_json(row.payload)
            state = state.model_copy(update={"paused": state.paused or pause, "last_error": message})
            _write_state(session, row, state)

        await write_transaction(self._sessions, persist)

    async def inputs(self, *, pending_only: bool = False) -> tuple[BotInput, ...]:
        statement = select(BotInputRecord)
        if pending_only:
            statement = statement.where(BotInputRecord.state.in_(("queued", "dispatching", "admitted")))
        statement = statement.order_by(BotInputRecord.created_at.desc(), BotInputRecord.input_id.desc()).limit(32)
        async with short_session(self._sessions) as session:
            rows = (await session.scalars(statement)).all()
            return tuple(reversed([BotInput.model_validate_json(row.payload) for row in rows]))

    async def publish(self, message: BotMessage) -> bool:
        def persist(session: Session) -> bool:
            row = session.get(BotMessageRecord, message.message_id)
            if row is not None:
                return False
            session.add(
                BotMessageRecord(
                    message_id=message.message_id, created_at=message.created_at, payload=message.model_dump_json()
                )
            )
            if message.role == "assistant":
                session.execute(
                    update(ThreadRecord)
                    .where(ThreadRecord.thread_id == BOT_THREAD_ID)
                    .values(
                        unread=True,
                        read_state_version=ThreadRecord.read_state_version + 1,
                    )
                )
            return True

        return await write_transaction(self._sessions, persist)

    async def has_visible_result(self, *, direct_reply: bool = False) -> bool:
        """Final text or intentional publications advance Bot's result marker, regardless of input source."""
        if direct_reply:
            return True
        current = tuple(
            item for item in await self.inputs(pending_only=True) if item.state in {"dispatching", "admitted"}
        )
        identities = tuple(item.input_id for item in current)
        if not identities:
            return False
        async with short_session(self._sessions) as session:
            return bool(
                await session.scalar(
                    select(BotMessageRecord.message_id)
                    .where(
                        func.json_extract(BotMessageRecord.payload, "$.role") == "assistant",
                        func.json_extract(BotMessageRecord.payload, "$.input_id").in_(identities),
                    )
                    .limit(1)
                )
            )

    async def messages(self, *, before: str | None = None, limit: int = 100) -> tuple[BotMessage, ...]:
        statement = select(BotMessageRecord)
        async with short_session(self._sessions) as session:
            if before is not None:
                anchor = await session.get(BotMessageRecord, before)
                if anchor is None:
                    raise ThreadError("Message cursor is unavailable.", code="bot_message_cursor_invalid")
                statement = statement.where(
                    tuple_(BotMessageRecord.created_at, BotMessageRecord.message_id) < (anchor.created_at, before)
                )
            rows = (
                await session.scalars(
                    statement.order_by(BotMessageRecord.created_at.desc(), BotMessageRecord.message_id.desc()).limit(
                        limit
                    )
                )
            ).all()
            return tuple(reversed([BotMessage.model_validate_json(row.payload) for row in rows]))


def _write_state(session: Session, row: BotStateRecord | None, state: BotState) -> None:
    payload = state.model_dump_json()
    if row is None:
        session.add(BotStateRecord(singleton_id=1, payload=payload))
    else:
        row.payload = payload


def _write_input(session: Session, item: BotInput) -> None:
    row = session.get(BotInputRecord, item.input_id)
    if row is None:
        raise ThreadError("Bot input is unavailable.", code="bot_input_missing")
    row.state, row.payload = item.state, item.model_dump_json()
