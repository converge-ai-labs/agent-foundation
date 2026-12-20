"""Bounded cross-process reclamation of verified checkpoint objects."""

import asyncio
from collections import Counter, defaultdict
from collections.abc import Iterator
from contextlib import suppress
from contextvars import copy_context
from dataclasses import dataclass, field
from heapq import heapify, heappop, heappush
from itertools import islice
from time import monotonic, time
from typing import Literal

from a13n_logging import get_logger
from anyio import sleep
from sqlalchemy import delete, tuple_
from sqlalchemy.orm import Session

from ._workers import settle_worker
from .database import DatabaseSessions, write_transaction
from .models import ObjectEdgeRecord
from .object_inventory import (
    OBJECT_GRACE_SECONDS,
    EdgeCacheKey,
    NoSweepCandidates,
    ObjectInventory,
    ObjectMark,
    ObjectUsage,
    object_key,
)
from .objects import ObjectKind, ObjectRef
from .publish_gate import PublishGate

_LOGGER = get_logger(__name__)
_BATCH_SIZE = 64
_MAX_OBJECTS = 4096
_SWEEP_SECONDS = 2.0
_ORDER = {
    ObjectKind.continuation: 0,
    ObjectKind.continuation_state: 1,
    ObjectKind.continuation_display: 2,
    ObjectKind.display_segment: 3,
    ObjectKind.child_checkpoint: 4,
}


@dataclass(slots=True)
class SweepResult:
    reclaimed: ObjectUsage = field(default_factory=ObjectUsage)
    status: Literal["complete", "incomplete", "busy", "roots_changed", "bounded"] = "complete"


class CheckpointPruner:
    def __init__(self, sessions: DatabaseSessions, inventory: ObjectInventory, gate: PublishGate) -> None:
        self._sessions = sessions
        self._inventory = inventory
        self._gate = gate

    async def prune(self, *, limit: int = _MAX_OBJECTS) -> int:
        """Return the number of objects reclaimed on this maintenance pass."""
        return (await self.sweep(limit=limit)).reclaimed.objects

    async def sweep(self, *, limit: int = _MAX_OBJECTS) -> SweepResult:
        if limit <= 0:
            return SweepResult(status="bounded")
        now = time()
        mark = await self._inventory.mark_for_sweep(now=now)
        if isinstance(mark, NoSweepCandidates):
            if mark.absent_edges:
                await self._forget_edges(mark.absent_edges)
            return SweepResult()
        if not mark.report.graph_complete:
            return SweepResult(status="incomplete")
        cutoff = now - OBJECT_GRACE_SECONDS
        # Detached SQL keys can be compared directly to the already verified
        # identities without parsing every retained checkpoint on every batch.
        reachable = {object_key(ref) for ref in mark.reachable}
        ordered = _parent_first(mark)
        # All graph work is detached; only rechecking roots and unlinking a
        # small batch require exclusive access.
        removed: set[ObjectRef] = set()
        result = SweepResult()
        deadline = monotonic() + _SWEEP_SECONDS
        remaining = min(limit, _MAX_OBJECTS)
        while batch := tuple(islice(ordered, min(remaining, _BATCH_SIZE))):
            if monotonic() >= deadline:
                result.status = "bounded"
                return result
            async with self._gate.try_exclusive() as acquired:
                if not acquired:
                    result.status = "busy"
                    return result
                roots, complete = await self._inventory.read_root_keys()
                if not complete or not roots <= reachable:
                    result.status = "incomplete" if not complete else "roots_changed"
                    return result
                # A plain executor Future tracks the thread even when loop shutdown cancels every Task.
                worker = asyncio.get_running_loop().run_in_executor(
                    None, copy_context().run, _sweep_batch, mark, batch, cutoff, removed, result.reclaimed
                )
                try:
                    absent = await asyncio.shield(worker)
                except asyncio.CancelledError:
                    # Native Task.cancel() must not release the gate while a worker can still unlink.
                    with suppress(Exception):
                        await settle_worker(worker)
                    raise
            if absent:
                await self._forget_edges(absent)
            remaining -= len(batch)
            await sleep(0)
        if next(ordered, None) is not None:
            result.status = "bounded"
        if mark.absent_edges:
            # Recover cache entries left by process loss or same-Run replacement.
            await self._forget_edges(mark.absent_edges)
        return result

    async def _forget_edges(self, keys: list[EdgeCacheKey]) -> None:
        def forget(session: Session) -> None:
            # Match the marked cache row: another App may already have verified
            # a newly published file under the same content identity.
            session.execute(
                delete(ObjectEdgeRecord).where(
                    tuple_(
                        ObjectEdgeRecord.parent_kind, ObjectEdgeRecord.parent_digest, ObjectEdgeRecord.fingerprint
                    ).in_(keys)
                )
            )

        await write_transaction(self._sessions, forget)


def _parent_first(mark: ObjectMark) -> Iterator[ObjectRef]:
    children: dict[ObjectRef, list[ObjectRef]] = defaultdict(list)
    pending: Counter[ObjectRef] = Counter()
    for ref, parents in mark.parents.items():
        pending[ref] = len(parents)
        for parent in parents:
            children[parent].append(ref)

    def key(ref: ObjectRef) -> tuple[int, str]:
        return _ORDER[ref.object_kind], ref.logical_digest

    refs = {key(ref): ref for ref in mark.candidates}
    ready = [identity for identity, ref in refs.items() if not pending[ref]]
    heapify(ready)
    while ready:
        ref = refs[heappop(ready)]
        yield ref
        for child in children[ref]:
            pending[child] -= 1
            if not pending[child]:
                heappush(ready, key(child))


def _sweep_batch(
    mark: ObjectMark, refs: tuple[ObjectRef, ...], cutoff: float, removed: set[ObjectRef], reclaimed: ObjectUsage
) -> list[EdgeCacheKey]:
    absent: list[EdgeCacheKey] = []
    for ref in refs:
        if not mark.parents.get(ref, set()) <= removed:
            continue
        item = mark.candidates[ref]
        try:
            current = item.restat()
            if current.mtime >= cutoff or current.fingerprint != item.fingerprint:
                continue
            item.path.unlink()
        except FileNotFoundError:
            pass  # A prior pass or another collector already unlinked it.
        except OSError as exc:
            if not isinstance(exc, PermissionError) or getattr(exc, "winerror", None) not in (5, 32):
                _LOGGER.warning("Could not sweep checkpoint object", extra={"error_type": type(exc).__name__})
            continue
        else:
            reclaimed.add(current)
        if item.edge_cache_key is not None:
            absent.append(item.edge_cache_key)
        removed.add(ref)
    return absent
