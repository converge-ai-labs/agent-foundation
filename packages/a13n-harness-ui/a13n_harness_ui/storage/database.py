"""Harness UI-owned SQLite construction and short transaction scopes."""

from __future__ import annotations

import asyncio
import shutil
import sqlite3
from collections.abc import AsyncGenerator, Callable
from concurrent.futures import Future, ThreadPoolExecutor
from contextlib import asynccontextmanager, closing, nullcontext, suppress
from contextvars import Context, copy_context
from dataclasses import dataclass
from pathlib import Path
from threading import Lock as ThreadLock
from time import monotonic
from typing import TYPE_CHECKING, Protocol, cast

from a13n_harness.providers.environment.direct_local.protected_files import LocalFileProtection, protect_local_files
from a13n_logging import get_logger
from alembic.util.exc import CommandError
from anyio import CancelScope, Lock, Semaphore, fail_after, to_thread
from anyio.lowlevel import checkpoint_if_cancelled
from sqlalchemy import URL, Engine, create_engine, event, text
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import Session
from sqlalchemy.pool import AsyncAdaptedQueuePool

from a13n_harness_ui.errors import StoreConflictError, StoreError, StoreIntegrityError
from a13n_harness_ui.settings import DEFAULT_SQLITE_BUSY_TIMEOUT_SECONDS

from .migration import DatabaseMigrator, DatabaseSchemaError, MigrationGraphError

if TYPE_CHECKING:
    from a13n_harness_ui.settings import StorageSettings


# Preserve SQLAlchemy's default capacity while admitting cancellable waiters
# outside driver I/O, which must remain shielded through connection return.
_POOL_SIZE = 5
_MAX_OVERFLOW = 10
_WRITE_BATCH_LIMIT = 32
_INCREMENTAL_VACUUM_PAGES = 256
logger = get_logger(__name__)

# Keep the lifecycle gate after incomplete disposal, just like native file
# protection. A timed-out or checked-out SQLite handle can outlive the App.
_retained_lifecycle_gates: list[sqlite3.Connection] = []


class _Cursor(Protocol):
    def execute(self, statement: str) -> object: ...

    def close(self) -> None: ...


class _Connection(Protocol):
    def cursor(self) -> _Cursor: ...


@dataclass(frozen=True, slots=True)
class _Write[T]:
    apply: Callable[[Session], T]
    result: Future[T]
    queued_at: float
    context: Context


class _SQLiteWriter:
    """Run complete transactions on one thread; durable results cross back once."""

    def __init__(self, engine: Engine) -> None:
        self._engine = engine
        self._executor = ThreadPoolExecutor(max_workers=1, thread_name_prefix="harness-ui-sqlite-writer")
        self._admission = ThreadLock()
        self._pending: list[_Write[object]] | None = None
        self._queued_batches = 0
        self._closing = False

    def submit[T](self, apply: Callable[[Session], T], *, group: bool) -> Future[T]:
        result = self._submit(apply, group=group, advisory=False)
        assert result is not None
        return result

    def try_submit(self, apply: Callable[[Session], None]) -> Future[None] | None:
        return self._submit(apply, group=False, advisory=True)

    def _submit[T](self, apply: Callable[[Session], T], *, group: bool, advisory: bool) -> Future[T] | None:
        result: Future[T] = Future()
        item = cast("_Write[object]", _Write(apply, result, monotonic(), copy_context()))
        with self._admission:
            if self._closing:
                raise RuntimeError("SQLite writer is closed.")
            if advisory and self._queued_batches:
                return None
            if group and self._pending is not None:
                self._pending.append(item)
                if len(self._pending) >= _WRITE_BATCH_LIMIT:
                    self._pending = None
            else:
                batch = [item]
                self._pending = batch if group else None
                self._queued_batches += 1
                self._executor.submit(self._run_batch, batch, advisory=advisory)
        return result

    def _run_batch(self, batch: list[_Write[object]], *, advisory: bool) -> None:
        try:
            self._execute(batch, advisory=advisory)
        finally:
            with self._admission:
                self._queued_batches -= 1

    def _execute(self, batch: list[_Write[object]], *, advisory: bool) -> None:
        with self._admission:
            if self._pending is batch:
                self._pending = None
        admitted = [item for item in batch if item.result.set_running_or_notify_cancel()]
        if not admitted:
            return
        started = monotonic()
        acquired = started
        results: list[tuple[object, Exception | None]] = []
        try:
            with self._engine.connect() as connection:
                driver = cast(sqlite3.Connection, connection.connection.driver_connection)
                if advisory:
                    (timeout,) = connection.exec_driver_sql("PRAGMA busy_timeout").one()
                    connection.exec_driver_sql("PRAGMA busy_timeout=25")
                    # Reset SQLAlchemy's autobegin before the Session takes ownership.
                    connection.rollback()
                try:
                    with Session(connection, expire_on_commit=False, autoflush=False) as session:
                        session.execute(text("BEGIN IMMEDIATE"))
                        acquired = monotonic()
                        if len(admitted) == 1:
                            item = admitted[0]
                            results.append((item.context.run(item.apply, session), None))
                        else:
                            for item in admitted:
                                failure: Exception | None = None
                                try:
                                    with session.begin_nested():
                                        try:
                                            value = item.context.run(item.apply, session)
                                            session.flush()
                                        except Exception as exc:
                                            failure = exc
                                            raise
                                except Exception as exc:
                                    if not driver.in_transaction:
                                        # A full rollback can make savepoint cleanup hide the original error.
                                        if failure is not None and failure is not exc:
                                            raise failure from None
                                        raise
                                    results.append((None, exc))
                                else:
                                    if not driver.in_transaction:
                                        raise RuntimeError("SQLite ended a grouped write before commit.")
                                    results.append((value, None))
                        session.commit()
                finally:
                    if advisory:
                        connection.exec_driver_sql(f"PRAGMA busy_timeout={int(timeout)}")
        except BaseException as exc:
            for item in admitted:
                item.result.set_exception(exc)
        else:
            for item, (value, failure) in zip(admitted, results, strict=True):
                if failure is None:
                    item.result.set_result(value)
                else:
                    item.result.set_exception(failure)
        elapsed = monotonic() - acquired
        queue_wait = started - admitted[0].queued_at
        busy_wait = acquired - started
        if max(queue_wait, busy_wait, elapsed) >= 0.5:
            logger.warning(
                "SQLite write completed slowly",
                extra={
                    "queue_wait_seconds": queue_wait,
                    "begin_wait_seconds": busy_wait,
                    "hold_seconds": elapsed,
                    "batch_size": len(admitted),
                },
            )

    def close(self) -> None:
        with self._admission:
            self._closing = True
            dispose = self._executor.submit(self._engine.dispose)
        self._executor.shutdown(wait=True)
        dispose.result()


class DatabaseSessions(async_sessionmaker[AsyncSession]):
    """One engine's sessions and process-local connection/writer admission."""

    def __init__(self, engine: AsyncEngine, writer: _SQLiteWriter) -> None:
        super().__init__(engine, expire_on_commit=False, autoflush=False)
        self._writer = writer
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

    @property
    def writer_engine(self) -> Engine:
        """Synchronous writer engine for storage diagnostics."""
        return self.sessions._writer._engine


@asynccontextmanager
async def open_database(path: Path, settings: StorageSettings) -> AsyncGenerator[Database]:
    """Migrate, open, verify, and close one file-backed SQLite database."""

    # Native search/preview runs in this process too. Opening and closing these
    # files outside SQLite can drop SQLite's POSIX locks, even for binary reads.
    path = path.resolve()
    protection = _protect_database_files(path)
    gate: sqlite3.Connection | None = None
    engine: AsyncEngine | None = None
    writer: _SQLiteWriter | None = None
    try:
        try:
            path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
            gate = _acquire_lifecycle_gate(path, exclusive=False)
        except (OSError, sqlite3.Error) as exc:
            raise StoreIntegrityError(
                "Harness UI metadata lifecycle lock is unavailable.", code="database_lifecycle_lock_unavailable"
            ) from exc
        migrator = DatabaseMigrator(path, busy_timeout_seconds=settings.busy_timeout_seconds)
        try:
            await to_thread.run_sync(_run_protected, path, migrator.upgrade)
        except (CommandError, DatabaseSchemaError, MigrationGraphError, OSError, SQLAlchemyError) as exc:
            raise StoreIntegrityError(
                "Harness UI metadata migration failed.",
                code="database_migration_failed",
            ) from exc
        engine = _create_engine(path, settings)
        sync_engine = create_engine(URL.create("sqlite", database=str(path)), pool_size=1, max_overflow=0)
        _configure_engine(sync_engine, settings)
        writer = _SQLiteWriter(sync_engine)
        database = Database(engine=engine, sessions=DatabaseSessions(engine, writer))
        try:
            await check_database(database)
        except (DatabaseSchemaError, OSError, SQLAlchemyError, TimeoutError) as exc:
            raise StoreIntegrityError(
                "Harness UI metadata database is unavailable or incompatible.",
                code="database_incompatible",
            ) from exc
        yield database
    finally:

        async def dispose() -> None:
            released = engine is None
            try:
                if engine is not None:
                    # dispose() resets the pool's counters but cannot close checked-out handles.
                    checked_out = cast(AsyncAdaptedQueuePool, engine.pool).checkedout()
                    if writer is not None:
                        await to_thread.run_sync(writer.close)
                    await engine.dispose()
                    released = checked_out == 0
            finally:
                if released:
                    if gate is not None:
                        gate.close()
                    protection.close()
                elif gate is not None:
                    _retained_lifecycle_gates.append(gate)

        # Keep the event loop and file protection alive until both drivers close,
        # including when the owning asyncio Task is cancelled during shutdown.
        with CancelScope(shield=True):
            closing_task = asyncio.create_task(dispose())
            try:
                await asyncio.shield(closing_task)
            except asyncio.CancelledError:
                await _settle(closing_task)
                raise


@dataclass(frozen=True, slots=True)
class DatabaseCompaction:
    """Metadata database sizes after checkpointing and before or after VACUUM."""

    bytes_before: int
    bytes_after: int


def compact_database(
    path: Path, *, busy_timeout_seconds: float = DEFAULT_SQLITE_BUSY_TIMEOUT_SECONDS
) -> DatabaseCompaction:
    """Rebuild a stopped metadata database in place and verify it before and after.

    The lifecycle gate excludes current Harness UI Apps. SQLite's own exclusive
    locking also rejects active uncoordinated connections, but old Apps and
    external SQLite clients must be stopped. SQLite owns the journal and atomic
    rewrite; neither the database nor its sidecars are replaced by the filesystem.
    """
    path = path.resolve()
    if not path.is_file():
        raise StoreError(f"Metadata database does not exist: {path}", code="database_missing")
    try:
        with (
            closing(_protect_database_files(path)),
            closing(_acquire_lifecycle_gate(path, exclusive=True, timeout=busy_timeout_seconds)),
        ):
            # mode=rw cannot create a database if it disappeared after the check.
            with closing(sqlite3.connect(f"{path.as_uri()}?mode=rw", uri=True, timeout=busy_timeout_seconds)) as db:
                db.execute("PRAGMA locking_mode=EXCLUSIVE")
                db.execute("PRAGMA synchronous=FULL")
                # Acquire and retain SQLite's exclusive lock without leaving a
                # transaction open: VACUUM manages its own transaction.
                db.execute("BEGIN EXCLUSIVE")
                db.commit()
                _quick_check(db)
                _checkpoint(db)
                before = path.stat().st_size
                # SQLite may need both a temporary copy and a journal/WAL.
                required = before * 2
                available = shutil.disk_usage(path.parent).free
                if available < required:
                    raise StoreError(
                        f"Not enough free space to compact metadata: need {required:,} bytes, "
                        f"have {available:,} bytes on the data filesystem.",
                        code="database_compaction_no_space",
                    )
                db.execute("VACUUM")
                _checkpoint(db)
                _quick_check(db, after_vacuum=True)
                return DatabaseCompaction(bytes_before=before, bytes_after=path.stat().st_size)
    except sqlite3.Error as exc:
        if _sqlite_busy(exc):
            raise StoreConflictError(
                "The metadata database is busy. Stop all Harness UI instances and other SQLite clients, then retry.",
                code="database_busy",
            ) from exc
        raise StoreError(f"Metadata compaction failed: {exc}", code="database_compaction_failed") from exc


def _quick_check(db: sqlite3.Connection, *, after_vacuum: bool = False) -> None:
    if db.execute("PRAGMA quick_check(1)").fetchone() != ("ok",):
        stage = "after" if after_vacuum else "before"
        raise StoreIntegrityError(
            f"Metadata database failed SQLite quick_check {stage} VACUUM.",
            code="database_compaction_check_failed",
        )


def _checkpoint(db: sqlite3.Connection) -> None:
    row = db.execute("PRAGMA wal_checkpoint(TRUNCATE)").fetchone()
    if row is None or row[0] != 0:
        raise StoreConflictError(
            "The metadata WAL could not be checkpointed. Stop all SQLite clients and retry.", code="database_busy"
        )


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


async def write_transaction[T](factory: DatabaseSessions, apply: Callable[[Session], T], *, group: bool = False) -> T:
    """Run database-only work; cancel queued work, never interrupt an active transaction."""
    await checkpoint_if_cancelled()
    return await _await_write(factory._writer.submit(apply, group=group))


async def _await_write[T](result: Future[T]) -> T:
    wrapped = asyncio.wrap_future(result)
    try:
        return await asyncio.shield(wrapped)
    except asyncio.CancelledError:
        if not result.cancel():
            # The writer accepted this work: hold the caller's lifecycle fences
            # until the transaction has committed or rolled back.
            with suppress(Exception):
                await _settle(wrapped)
        raise


async def _settle[T](future: asyncio.Future[T]) -> T:
    with CancelScope(shield=True):
        while not future.done():
            try:
                return await asyncio.shield(future)
            except asyncio.CancelledError:
                continue
    return future.result()


async def try_write_transaction(factory: DatabaseSessions, apply: Callable[[Session], None]) -> None:
    """Attempt an advisory write only when the writer is idle, with a 25 ms busy timeout."""
    await checkpoint_if_cancelled()
    result = factory._writer.try_submit(apply)
    if result is not None:
        await _await_write(result)


async def incremental_vacuum(factory: DatabaseSessions) -> None:
    """Reclaim a bounded number of free pages only when the writer is idle."""
    async with short_session(factory) as session:
        if await session.scalar(text("PRAGMA auto_vacuum")) != 2 or not await session.scalar(
            text("PRAGMA freelist_count")
        ):
            return

    def reclaim(session: Session) -> None:
        # SQLite emits zero-column rows, one per step. SQLAlchemy closes
        # such results early; drain the cursor on the existing writer handle.
        driver = cast(sqlite3.Connection, session.connection().connection.driver_connection)
        with closing(driver.execute(f"PRAGMA incremental_vacuum({_INCREMENTAL_VACUUM_PAGES})")) as cursor:
            cursor.fetchall()

    try:
        await try_write_transaction(factory, reclaim)
    except OperationalError as exc:
        if not is_sqlite_busy(exc):
            raise
    except sqlite3.OperationalError as exc:
        if not _sqlite_busy(exc):
            raise


def is_sqlite_busy(error: OperationalError) -> bool:
    """Recognize SQLite contention, including extended BUSY and LOCKED codes."""
    return isinstance(error.orig, sqlite3.OperationalError) and _sqlite_busy(error.orig)


def _sqlite_busy(error: sqlite3.Error) -> bool:
    return getattr(error, "sqlite_errorcode", 0) & 0xFF in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED)


async def check_database(database: Database, *, timeout_seconds: float = 20.0) -> None:
    """Verify basic access and schema compatibility without scanning stored data."""

    with fail_after(timeout_seconds):
        async with database.engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
    path = Path(database.engine.url.database or "").resolve()
    await to_thread.run_sync(_run_protected, path, DatabaseMigrator(path).verify_current)


def _lifecycle_path(path: Path) -> Path:
    return path.with_name(f"{path.name}.lock")


def _acquire_lifecycle_gate(path: Path, *, exclusive: bool, timeout: float = 0) -> sqlite3.Connection:
    # A separate, permanently empty rollback-mode database provides OS-backed
    # shared/exclusive locks on all platforms SQLite supports. Never unlink it:
    # other Apps may already hold handles to this inode.
    gate = sqlite3.connect(_lifecycle_path(path), timeout=timeout, isolation_level=None)
    try:
        mode = gate.execute("PRAGMA journal_mode").fetchone()
        if mode != ("delete",):
            raise StoreIntegrityError("Invalid metadata lifecycle lock file.", code="database_lifecycle_lock_invalid")
        gate.execute("BEGIN EXCLUSIVE" if exclusive else "BEGIN")
        if not exclusive:
            gate.execute("SELECT name FROM sqlite_schema LIMIT 1").fetchone()
        return gate
    except BaseException as exc:
        gate.close()
        if isinstance(exc, sqlite3.Error) and _sqlite_busy(exc):
            message = (
                "The metadata database is in use. Stop all Harness UI instances before compacting it."
                if exclusive
                else "Metadata storage is being compacted. Wait for compaction to finish, then retry."
            )
            raise StoreConflictError(message, code="database_lifecycle_busy") from exc
        raise


def _protect_database_files(path: Path) -> LocalFileProtection:
    return protect_local_files(
        Path(f"{base}{suffix}") for base in (path, _lifecycle_path(path)) for suffix in ("", "-wal", "-shm", "-journal")
    )


def _run_protected(path: Path, operation: Callable[[], None]) -> None:
    # Direct asyncio Task.cancel() can abandon an AnyIO worker. Its SQLite
    # handles must stay protected until the operation actually closes them.
    with closing(_protect_database_files(path)), closing(_acquire_lifecycle_gate(path, exclusive=False)):
        operation()


def _create_engine(path: Path, settings: StorageSettings) -> AsyncEngine:
    url = URL.create("sqlite+aiosqlite", database=str(path.absolute()))
    engine = create_async_engine(url, pool_size=_POOL_SIZE, max_overflow=_MAX_OVERFLOW)
    _configure_engine(engine.sync_engine, settings)
    return engine


def _configure_engine(engine: Engine, settings: StorageSettings) -> None:
    busy_timeout_ms = int(settings.busy_timeout_seconds * 1000)

    @event.listens_for(engine, "connect")
    def configure_connection(dbapi_connection: object, _connection_record: object) -> None:
        cursor = cast(_Connection, dbapi_connection).cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute(f"PRAGMA busy_timeout={busy_timeout_ms}")
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA synchronous=NORMAL")
        finally:
            cursor.close()


__all__ = [
    "Database",
    "DatabaseCompaction",
    "DatabaseSessions",
    "check_database",
    "compact_database",
    "open_database",
    "short_session",
    "transaction",
    "write_transaction",
]
