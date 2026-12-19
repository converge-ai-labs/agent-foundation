"""One current Session binding per Thread and Host-selected Device target."""

from a13n_harness.environment.session_recovery import SessionRecoveryRecord
from a13n_harness.providers.environment.local_envd.configuration import LocalEnvdLaunchConfiguration
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import select
from sqlalchemy.orm import Session

from a13n_harness_ui.configuration.models import DeviceResource
from a13n_harness_ui.errors import StoreConflictError

from .database import DatabaseSessions, short_session, write_transaction
from .models import EnvdSessionBindingRecord

type SessionTarget = LocalEnvdLaunchConfiguration | DeviceResource


class SessionBindingHead(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    # Configuration selection, independent of attachment owner_epoch.
    version: int = Field(ge=1)
    configuration_digest: str | None
    session: SessionRecoveryRecord | None = None
    session_version: int | None = None
    session_target: SessionTarget | None = None
    # Selection that opened the native Session, retained across removal/reselection.
    session_selection_digest: str | None = None


class EnvdSessionRepository:
    def __init__(self, sessions: DatabaseSessions) -> None:
        self._sessions = sessions

    async def get(self, thread_id: str, device_key: str) -> SessionBindingHead | None:
        async with short_session(self._sessions) as session:
            row = await session.get(EnvdSessionBindingRecord, (thread_id, device_key))
            return None if row is None else SessionBindingHead.model_validate_json(row.head_json)

    async def list(self, thread_id: str) -> dict[str, SessionBindingHead]:
        async with short_session(self._sessions) as session:
            rows = await session.scalars(
                select(EnvdSessionBindingRecord).where(EnvdSessionBindingRecord.thread_id == thread_id)
            )
            return {row.device_key: SessionBindingHead.model_validate_json(row.head_json) for row in rows}

    async def select(
        self,
        thread_id: str,
        device_key: str,
        *,
        expected: SessionBindingHead | None,
        replacement: SessionBindingHead,
    ) -> None:
        """Compare the complete head; external Session I/O never owns this transaction."""
        await self.select_many(thread_id, {device_key: (expected, replacement)})

    async def select_many(
        self,
        thread_id: str,
        changes: dict[str, tuple[SessionBindingHead | None, SessionBindingHead]],
        *,
        complete: bool = False,
    ) -> None:
        """Compare and publish one selection atomically, including removed Device keys."""
        if not changes and not complete:
            return
        if all(expected == replacement for expected, replacement in changes.values()):
            self._check_selection(await self.list(thread_id), changes, complete)
            return

        def publish(session: Session) -> None:
            rows = {
                row.device_key: row
                for row in session.scalars(
                    select(EnvdSessionBindingRecord).where(EnvdSessionBindingRecord.thread_id == thread_id)
                )
            }
            self._check_selection(
                {key: SessionBindingHead.model_validate_json(row.head_json) for key, row in rows.items()},
                changes,
                complete,
            )
            for device_key, (expected, replacement) in changes.items():
                row = rows.get(device_key)
                if row is None:
                    session.add(
                        EnvdSessionBindingRecord(
                            thread_id=thread_id, device_key=device_key, head_json=replacement.model_dump_json()
                        )
                    )
                elif replacement != expected:
                    row.head_json = replacement.model_dump_json()

        await write_transaction(self._sessions, publish)

    @staticmethod
    def _check_selection(
        heads: dict[str, SessionBindingHead],
        changes: dict[str, tuple[SessionBindingHead | None, SessionBindingHead]],
        complete: bool,
    ) -> None:
        if complete and heads.keys() - changes.keys():
            raise StoreConflictError("Session selection changed", code="envd_session_conflict")
        if any(heads.get(key) != expected for key, (expected, _) in changes.items()):
            raise StoreConflictError("Session binding changed", code="envd_session_conflict")
