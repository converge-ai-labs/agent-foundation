"""Cross-process coordination for immutable publication and sweep admission."""

import sqlite3
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager, closing
from pathlib import Path

from a13n_harness.providers.environment.direct_local.protected_files import LocalFileProtection, protect_local_files
from anyio import sleep

from a13n_harness_ui.errors import StoreIntegrityError


class PublishGate:
    def __init__(self, root: Path) -> None:
        self._path = root / "objects.publish.lock"

    def protect(self) -> LocalFileProtection:
        """Keep ordinary local readers away from these inodes for the store lifetime."""
        return protect_local_files((self._path, self._path.with_name(f"{self._path.name}-journal")))

    def _try_acquire(self, *, exclusive: bool) -> sqlite3.Connection | None:
        # The empty rollback-mode file gives us SQLite's portable OS locks,
        # independently of metadata transactions. Its pathname is permanent.
        lock = sqlite3.connect(self._path, timeout=0, isolation_level=None)
        try:
            if lock.execute("PRAGMA journal_mode").fetchone() != ("delete",):
                raise StoreIntegrityError("Invalid object publication lock.", code="object_publish_lock_invalid")
            lock.execute("BEGIN EXCLUSIVE" if exclusive else "BEGIN")
            if not exclusive:
                lock.execute("SELECT name FROM sqlite_schema LIMIT 1").fetchone()
            return lock
        except BaseException as exc:
            lock.close()
            if isinstance(exc, sqlite3.OperationalError) and exc.sqlite_errorcode & 0xFF in {
                sqlite3.SQLITE_BUSY,
                sqlite3.SQLITE_LOCKED,
            }:
                return None
            raise

    @asynccontextmanager
    async def shared(self) -> AsyncIterator[None]:
        lock = self._try_acquire(exclusive=False)
        while lock is None:
            await sleep(0.01)
            lock = self._try_acquire(exclusive=False)
        with closing(lock):
            yield

    @asynccontextmanager
    async def try_exclusive(self) -> AsyncIterator[bool]:
        lock = self._try_acquire(exclusive=True)
        if lock is None:
            yield False
        else:
            with closing(lock):
                yield True
