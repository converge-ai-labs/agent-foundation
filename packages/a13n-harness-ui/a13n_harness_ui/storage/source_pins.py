"""Coarse source roots for operations spanning multiple publication boundaries."""

import os
from collections.abc import AsyncIterator, Iterable
from contextlib import asynccontextmanager, suppress
from pathlib import Path
from uuid import uuid4

from anyio import CancelScope
from pydantic import TypeAdapter

from .objects import ObjectRef
from .ownership import OwnershipLocks

_PIN_REFS = TypeAdapter(tuple[ObjectRef, ...])


class SourcePins:
    def __init__(self, root: Path) -> None:
        self._directory = root / "object-source-pins"
        self._owners = OwnershipLocks(self._directory / "owners")

    @asynccontextmanager
    async def hold(self, references: Iterable[ObjectRef]) -> AsyncIterator[None]:
        """Register under the shared gate; release when the operation joins."""
        refs = tuple(dict.fromkeys(references))
        if not refs:
            yield
            return
        identity = uuid4().hex
        pin = self._directory / f"{identity}.json"
        stage = pin.with_suffix(".tmp")
        # A unique identity is never reused. Acquisition precedes visibility of
        # the pin, so a collector can only acquire an abandoned owner's lock.
        try:
            if not await self._owners.acquire(identity, allow_owned=False):
                raise RuntimeError("Could not acquire unique object source pin")
            with os.fdopen(os.open(stage, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as stream:
                stream.write(_PIN_REFS.dump_json(refs))
            os.replace(stage, pin)
            yield
        finally:
            with CancelScope(shield=True):
                try:
                    for path in (pin, stage):
                        try:
                            path.unlink()
                        except FileNotFoundError:
                            pass
                        except PermissionError as exc:
                            # A Windows inventory reader may still have the pin open.
                            # Leave its record for the next scan after releasing ownership.
                            if getattr(exc, "winerror", None) not in (5, 32):
                                raise
                finally:
                    await self._owners.release(identity)

    async def active(self) -> set[ObjectRef]:
        """Return OS-owned roots and reclaim only unlocked records."""
        active: set[ObjectRef] = set()
        try:
            entries = tuple(self._directory.iterdir())
        except FileNotFoundError:
            return active
        for pin in entries:
            if pin.suffix not in {".json", ".tmp"}:
                continue
            identity = pin.stem
            if await self._owners.acquire(identity, allow_owned=False):
                try:
                    with suppress(FileNotFoundError):
                        pin.unlink()
                finally:
                    await self._owners.release(identity)
            elif pin.suffix == ".json":
                with suppress(FileNotFoundError):
                    active.update(_PIN_REFS.validate_json(pin.read_bytes(), strict=True))
        return active
