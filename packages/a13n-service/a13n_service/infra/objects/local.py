"""Filesystem object store for development and single-host deployments."""

import os
from collections.abc import Iterator
from functools import partial
from itertools import islice
from pathlib import Path
from uuid import uuid4

from anyio import fail_after
from anyio.to_thread import run_sync

from a13n_service.infra.errors import ServiceError
from a13n_service.infra.objects.interface import ObjectRef, reference, validate_key


class LocalObjects:
    def __init__(self, root: Path, *, max_bytes: int, timeout: float):
        if max_bytes < 1 or timeout <= 0:
            raise ValueError("Object bounds must be positive")
        self.root = root.resolve()
        self.max_bytes = max_bytes
        self.timeout = timeout

    def _path(self, key: str) -> Path:
        return self.root / validate_key(key)

    def _put(self, key: str, data: bytes) -> None:
        path = self._path(key)
        path.parent.mkdir(parents=True, exist_ok=True)
        temporary = path.parent / f".{path.name}.{uuid4().hex}.tmp"
        try:
            with temporary.open("xb") as file:
                file.write(data)
                file.flush()
                os.fsync(file.fileno())
            # The rename publishes complete bytes atomically; only a repeat of this write can meet the key.
            temporary.replace(path)
            directory = os.open(path.parent, os.O_RDONLY)
            try:
                os.fsync(directory)
            finally:
                os.close(directory)
        finally:
            temporary.unlink(missing_ok=True)

    def _get(self, key: str) -> bytes | None:
        try:
            with self._path(key).open("rb") as file:
                data = file.read(self.max_bytes + 1)
        except FileNotFoundError:
            return None
        if len(data) > self.max_bytes:
            raise ServiceError("unavailable", "Stored object exceeds its byte limit", {"dependency": "objects"})
        return data

    def _keys(self, prefix: str, limit: int, after: str | None) -> list[str]:
        base = self._path(prefix)

        def walk(directory: Path | str, parent: str) -> Iterator[str]:
            try:
                with os.scandir(directory) as scanner:
                    entries = []
                    for entry in scanner:
                        is_directory = entry.is_dir()
                        if (is_directory and entry.is_symlink()) or (not is_directory and entry.name.startswith(".")):
                            continue
                        # A directory orders by its prefix with a trailing slash, not by its bare name.
                        key = f"{parent}/{entry.name}" + ("/" if is_directory else "")
                        if after is None or key > after or (is_directory and after.startswith(key)):
                            entries.append((key, entry.path, is_directory))
            except OSError:
                return  # Match os.walk's handling of unavailable directories.
            for key, path, is_directory in sorted(entries):
                if is_directory:
                    yield from walk(path, key[:-1])
                else:
                    yield key

        return list(islice(walk(base, prefix), max(0, limit)))

    def _delete(self, key: str) -> None:
        self._path(key).unlink(missing_ok=True)

    async def put(self, key: str, data: bytes, *, content_type: str) -> ObjectRef:
        if len(data) > self.max_bytes:
            raise ServiceError("payload_too_large", "Object exceeds its byte limit", {"limit": self.max_bytes})
        # Wait for mutations to settle: a cancelled caller must not outlive an unpublished write.
        with fail_after(self.timeout):
            await run_sync(partial(self._put, key, data))
        return reference(key, data, content_type)

    async def get(self, key: str) -> bytes | None:
        with fail_after(self.timeout):
            return await run_sync(partial(self._get, key), abandon_on_cancel=True)

    async def keys(self, prefix: str, *, limit: int, after: str | None = None) -> list[str]:
        with fail_after(self.timeout):
            return await run_sync(partial(self._keys, prefix, limit, after), abandon_on_cancel=True)

    async def delete(self, key: str) -> None:
        with fail_after(self.timeout):
            await run_sync(partial(self._delete, key))
