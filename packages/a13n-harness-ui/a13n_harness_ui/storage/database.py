"""Harness UI-owned SQLite construction and short transaction scopes."""

from __future__ import annotations

import sqlite3
from collections.abc import AsyncGenerator, Callable
from contextlib import asynccontextmanager, closing, nullcontext
from dataclasses import dataclass
from pathlib import Path
from typing import TYPE_CHECKING, Protocol, cast

from a13n_harness.providers.environment.direct_local.protected_files import LocalFileProtection, protect_local_files
from alembic.util.exc import CommandError
from anyio import CancelScope, Lock, Semaphore, fail_after, to_thread
from anyio.lowlevel import checkpoint_if_cancelled
from sqlalchemy import URL, event, text
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.pool import AsyncAdaptedQueuePool

from a13n_harness_ui.errors import StoreIntegrityError

from .migration import DatabaseMigrator, DatabaseSchemaError, MigrationGraphError

if TYPE_CHECKING:
    from a13n_harness_ui.settings import StorageSettings


# Preserve SQLAlchemy's default capacity while admitting cancellable waiters
# outside driver I/O, which must remain shielded through connection return.
_POOL_SIZE = 5
_MAX_OVERFLOW = 10


class _Cursor(Protocol):
    def execute(self, statement: str) -> object: ...

    def close(self) -> None: ...


class _Connection(Protocol):
    def cursor(self) -> _Cursor: ...


class DatabaseSessions(async_sessionmaker[AsyncSession]):
    """One engine's sessions and process-local connection/writer admission."""

    def __init__(self, engine: AsyncEngine) -> None:
        super().__init__(engine, expire_on_commit=False, autoflush=False)
        capacity = _POOL_SIZE + _MAX_OVERFLOW
        if capacity < 1:
            raise ValueError("Database pool capacity must be at least 1.")
        self.write_lock = Lock()
        self._dedicated_writer_slot = capacity > 1
        # Reserve one pool slot for the serialized writer when capacity allows;
        # a single-connection pool shares its lone slot between reads and writes.
        self.read_slots = Semaphore(capacity - 1 if self._dedicated_writer_slot else 1)


@dataclass(frozen=True, slots=True)
class Database:
    """Process-local async access to one migrated metadata database."""

    engine: AsyncEngine
    sessions: DatabaseSessions


@asynccontextmanager
async def open_database(path: Path, settings: StorageSettings) -> AsyncGenerator[Database]:
    """Migrate, open, verify, and close one file-backed SQLite database."""

    # Native search/preview runs in this process too. Opening and closing these
    # files outside SQLite can drop SQLite's POSIX locks, even for binary reads.
    path = path.resolve()
    protection = _protect_database_files(path)
    engine: AsyncEngine | None = None
    try:
        migrator = DatabaseMigrator(path, busy_timeout_seconds=settings.busy_timeout_seconds)
        try:
            await to_thread.run_sync(_run_protected, path, migrator.upgrade)
        except (CommandError, DatabaseSchemaError, MigrationGraphError, OSError, SQLAlchemyError) as exc:
            raise StoreIntegrityError(
                "Harness UI metadata migration failed.",
                code="database_migration_failed",
            ) from exc
        engine = _create_engine(path, settings)
        database = Database(
            engine=engine,
            sessions=DatabaseSessions(engine),
        )
        try:
            await check_database(database)
        except (DatabaseSchemaError, OSError, SQLAlchemyError, TimeoutError) as exc:
            raise StoreIntegrityError(
                "Harness UI metadata database is unavailable or incompatible.",
                code="database_incompatible",
            ) from exc
        yield database
    finally:
        if engine is None:
            protection.close()
        else:
            # dispose() closes idle connections only, and resets the pool's
            # counters. Inspect outstanding checkouts before disposal. Retain
            # protection for this process if handles may have escaped cleanup.
            checked_out = cast(AsyncAdaptedQueuePool, engine.pool).checkedout()
            # A cleanup deadline can cancel the await, but not aiosqlite's
            # queued work. Keep the loop alive through its last close/stop
            # acknowledgement, like the admitted session's connection return.
            with CancelScope(shield=True):
                await engine.dispose()
                if checked_out == 0:
                    protection.close()


@asynccontextmanager
async def _admitted_session(factory: DatabaseSessions) -> AsyncGenerator[AsyncSession]:
    # Shield driver I/O through connection return, never admission waits.
    with CancelScope(shield=True):
        session = factory()
        try:
            yield session
        finally:
            await session.close()


@asynccontextmanager
async def short_session(factory: DatabaseSessions) -> AsyncGenerator[AsyncSession]:
    """Own one short read session and return its connection before cancellation propagates."""

    await checkpoint_if_cancelled()
    async with factory.read_slots, _admitted_session(factory) as session:
        yield session


@asynccontextmanager
async def transaction(factory: DatabaseSessions) -> AsyncGenerator[AsyncSession]:
    """Own one short transaction and its session through commit or rollback."""

    await checkpoint_if_cancelled()
    # Queue locally before checking out a connection; BEGIN IMMEDIATE arbitrates other Apps.
    async with factory.write_lock:
        await checkpoint_if_cancelled()
        slot = nullcontext() if factory._dedicated_writer_slot else factory.read_slots
        async with slot, _admitted_session(factory) as session:
            await session.execute(text("BEGIN IMMEDIATE"))
            try:
                yield session
            except BaseException:
                await session.rollback()
                raise
            else:
                await session.commit()


def is_sqlite_busy(error: OperationalError) -> bool:
    """Recognize SQLite contention, including extended BUSY and LOCKED codes."""
    return isinstance(error.orig, sqlite3.OperationalError) and getattr(error.orig, "sqlite_errorcode", 0) & 0xFF in (
        sqlite3.SQLITE_BUSY,
        sqlite3.SQLITE_LOCKED,
    )


async def check_database(database: Database, *, timeout_seconds: float = 20.0) -> None:
    """Verify basic access and schema compatibility without scanning stored data."""

    with fail_after(timeout_seconds):
        async with database.engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
    path = Path(database.engine.url.database or "").resolve()
    await to_thread.run_sync(_run_protected, path, DatabaseMigrator(path).verify_current)


def _protect_database_files(path: Path) -> LocalFileProtection:
    return protect_local_files(Path(f"{path}{suffix}") for suffix in ("", "-wal", "-shm", "-journal"))


def _run_protected(path: Path, operation: Callable[[], None]) -> None:
    # Direct asyncio Task.cancel() can abandon an AnyIO worker. Its SQLite
    # handles must stay protected until the operation actually closes them.
    with closing(_protect_database_files(path)):
        operation()


def _create_engine(path: Path, settings: StorageSettings) -> AsyncEngine:
    url = URL.create("sqlite+aiosqlite", database=str(path.absolute()))
    engine = create_async_engine(url, pool_size=_POOL_SIZE, max_overflow=_MAX_OVERFLOW)
    busy_timeout_ms = int(settings.busy_timeout_seconds * 1000)

    @event.listens_for(engine.sync_engine, "connect")
    def configure_connection(dbapi_connection: object, _connection_record: object) -> None:
        cursor = cast(_Connection, dbapi_connection).cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute(f"PRAGMA busy_timeout={busy_timeout_ms}")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA synchronous=NORMAL")
        finally:
            cursor.close()

    return engine


__all__ = ["Database", "DatabaseSessions", "check_database", "open_database", "short_session", "transaction"]
