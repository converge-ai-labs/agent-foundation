"""Hard local ownership for retained executions, Envd bindings, and compaction."""

import os
import stat
from contextlib import suppress
from errno import EACCES, EAGAIN, EWOULDBLOCK
from hashlib import sha256
from io import FileIO
from pathlib import Path
from weakref import WeakValueDictionary

from anyio import CancelScope, Lock, to_thread
from filelock import Timeout, WindowsFileLock

if os.name == "posix":
    import fcntl


def _matches_path(path: Path, opened: os.stat_result) -> bool:
    try:
        return os.path.samestat(opened, path.stat(follow_symlinks=False))
    except FileNotFoundError:
        return False


def _lock_posix(path: Path, *, create: bool) -> int | None:
    flags = os.O_RDWR | os.O_NOFOLLOW | os.O_NONBLOCK
    if create:
        flags |= os.O_CREAT
    for _ in range(4):
        try:
            fd = os.open(path, flags, 0o600)
        except FileNotFoundError:
            if create:
                continue
            return None
        owned = False
        try:
            opened = os.fstat(fd)
            if not stat.S_ISREG(opened.st_mode) or opened.st_nlink > 1:
                return None
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except OSError as exc:
                if exc.errno in {EACCES, EAGAIN, EWOULDBLOCK}:
                    return None
                raise
            # A collector may have unlinked the inode after open but before flock.
            if _matches_path(path, opened):
                if create:
                    os.utime(fd, None)
                owned = True
                return fd
        finally:
            if not owned:
                os.close(fd)
    return None


def _acquire_file(path: Path) -> FileIO | WindowsFileLock | None:
    path.parent.mkdir(parents=True, exist_ok=True)
    if os.name == "posix":
        fd = _lock_posix(path, create=True)
        # Own the fd even if native task cancellation drops the worker result.
        return FileIO(fd) if fd is not None else None
    # WindowsFileLock opens without FILE_SHARE_DELETE. Its release can remove
    # the file only when no peer still has an ownership or acquisition handle.
    lock = WindowsFileLock(path, timeout=0, thread_local=False, mode=0o600)
    try:
        lock.acquire()
    except Timeout:
        return None
    return lock


def remove_stale_lock(path: Path, cutoff: float) -> None:
    """Remove an old, unlocked pathname; never create a file while sweeping."""
    with suppress(FileNotFoundError):
        candidate = path.stat(follow_symlinks=False)
        if not stat.S_ISREG(candidate.st_mode) or candidate.st_nlink != 1 or candidate.st_mtime >= cutoff:
            return
        if os.name != "posix":
            # Windows rejects unlink while any FileLock handle is open.
            with suppress(PermissionError):
                path.unlink()
            return
        fd = _lock_posix(path, create=False)
        if fd is None:
            return
        try:
            opened = os.fstat(fd)
            if opened.st_mtime < cutoff and _matches_path(path, opened):
                path.unlink()
        finally:
            os.close(fd)


class OwnershipLocks:
    """Hold OS locks until the owning scope joins; process death releases them."""

    def __init__(self, directory: Path) -> None:
        self.directory = directory
        self._held: dict[str, FileIO | WindowsFileLock] = {}
        self._key_locks: WeakValueDictionary[str, Lock] = WeakValueDictionary()

    def _lock_for(self, identity: str) -> Lock:
        lock = self._key_locks.get(identity)
        if lock is None:
            lock = Lock()
            self._key_locks[identity] = lock
        return lock

    async def acquire(self, identity: str, *, allow_owned: bool = True) -> bool:
        async with self._lock_for(identity):
            if identity in self._held:
                return allow_owned
            with CancelScope(shield=True):
                path = self.directory / f"{sha256(identity.encode()).hexdigest()}.lock"
                lock = await to_thread.run_sync(_acquire_file, path)
                if lock is None:
                    return False
                self._held[identity] = lock
            return True

    async def release(self, identity: str) -> None:
        with CancelScope(shield=True):
            async with self._lock_for(identity):
                lock = self._held.pop(identity, None)
                if isinstance(lock, FileIO):
                    await to_thread.run_sync(lock.close)
                elif lock is not None:
                    await to_thread.run_sync(lock.release)

    async def close(self) -> None:
        for identity in tuple(self._held):
            await self.release(identity)
