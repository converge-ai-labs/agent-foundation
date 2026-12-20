"""Locally owned safe-boundary handoffs, with a single atomic startup claim."""

from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from a13n_harness_ui.errors import RunCoordinationError
from a13n_harness_ui.restart_models import RestartBatch

from .database import DatabaseSessions, short_session, write_transaction
from .models import PlannedRestartRecord
from .publish_gate import PublishGate


class RestartRepository:
    def __init__(self, sessions: DatabaseSessions, gate: PublishGate) -> None:
        self._sessions = sessions
        self._gate = gate

    async def get(self) -> RestartBatch | None:
        async with short_session(self._sessions) as session:
            record = await session.get(PlannedRestartRecord, 1)
            return None if record is None else RestartBatch.model_validate_json(record.payload)

    async def publish(self, batch: RestartBatch) -> None:
        payload = batch.model_dump_json()
        stmt = insert(PlannedRestartRecord).values(singleton_id=1, payload=payload)

        def persist(session: Session) -> None:
            session.execute(
                stmt.on_conflict_do_update(
                    index_elements=[PlannedRestartRecord.singleton_id],
                    set_={"payload": stmt.excluded.payload},
                )
            )

        async with self._gate.shared():
            await write_transaction(self._sessions, persist)

    async def replace(self, expected: RestartBatch, replacement: RestartBatch) -> None:
        def persist(session: Session) -> None:
            record = session.get(PlannedRestartRecord, 1)
            if record is None or RestartBatch.model_validate_json(record.payload) != expected:
                raise RunCoordinationError("The update handoff changed.", code="restart_conflict")
            record.payload = replacement.model_dump_json()

        async with self._gate.shared():
            await write_transaction(self._sessions, persist)

    async def claim(self) -> RestartBatch | None:
        def persist(session: Session) -> RestartBatch | None:
            record = session.get(PlannedRestartRecord, 1)
            if record is None:
                return None
            batch = RestartBatch.model_validate_json(record.payload)
            if batch.state not in {"watching", "ready"} or not batch.items:
                return None
            claimed = batch.model_copy(update={"state": "consumed", "error": "Startup recovery did not finish."})
            record.payload = claimed.model_dump_json()
            return claimed

        return await write_transaction(self._sessions, persist)
