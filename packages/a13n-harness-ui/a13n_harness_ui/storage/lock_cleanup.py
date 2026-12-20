"""Bounded maintenance of released ownership locks and retired lock directories."""

import errno
import os
import time
from collections.abc import Generator
from itertools import islice
from pathlib import Path

from a13n_logging import get_logger
from anyio import to_thread

from .ownership import remove_stale_lock

logger = get_logger(__name__)

# The three nested roots stored at most one directory level of per-Thread locks.
_RETIRED = {
    "thread-file-locks": 1,
    "draft-file-locks": 1,
    "checkpoint-locks": 0,
    "tool-execution-files/checkpoint-locks": 0,
    "locks/compaction/users": 1,
}
_ACTIVE = (
    "execution-locks",
    "completion-locks",
    "envd-session-locks",
    "runtimes/local-envd-owners",
    "locks/compaction",
    "schedule-run-locks",
    "object-source-pins/owners",
)


class LockCleanup:
    def __init__(self, root: Path, *, grace_seconds: float = 600) -> None:
        self._root = root
        self._grace_seconds = grace_seconds
        self._scan: Generator[Path | None] | None = None

    @property
    def has_backlog(self) -> bool:
        return self._scan is not None

    async def prune(self, *, limit: int = 4096) -> int:
        """Visit at most `limit` entries, retaining just the current directory iterators."""
        return await to_thread.run_sync(self._prune, limit)

    def _prune(self, limit: int) -> int:
        if self._scan is None:
            self._scan = self._entries()
        cutoff = time.time() - self._grace_seconds
        visited = 0
        for path in islice(self._scan, limit):
            visited += 1
            if path is not None:
                try:
                    remove_stale_lock(path, cutoff)
                except OSError:
                    logger.debug("Could not remove stale lock file", exc_info=True)
        if visited < limit:
            self._scan = None
        return visited

    def _entries(self) -> Generator[Path | None]:
        for name, depth in _RETIRED.items():
            yield from _walk(self._root / name, retired=True, depth=depth)
        for name in _ACTIVE:
            yield from _walk(self._root / name, retired=False, depth=0)

    async def close(self) -> None:
        if self._scan is not None:
            await to_thread.run_sync(self._scan.close)
            self._scan = None


def _walk(path: Path, *, retired: bool, depth: int) -> Generator[Path | None]:
    try:
        if not path.is_dir() or path.is_symlink() or path.is_junction():
            return
        with os.scandir(path) as entries:
            for entry in entries:
                if entry.name.endswith(".lock"):
                    yield Path(entry.path)
                else:
                    yield None
                    if depth and entry.is_dir(follow_symlinks=False):
                        yield from _walk(Path(entry.path), retired=retired, depth=depth - 1)
        if retired:
            path.rmdir()
    except FileNotFoundError:
        pass
    except OSError as exc:
        if exc.errno not in {errno.ENOTEMPTY, errno.EEXIST}:
            logger.debug("Could not scan or remove lock directory", exc_info=True)
