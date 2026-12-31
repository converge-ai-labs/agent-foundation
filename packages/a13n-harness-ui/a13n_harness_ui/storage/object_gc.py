"""Bounded checkpoint collection from durable roots and two age observations."""

import asyncio
from collections import OrderedDict
from collections.abc import Callable, Iterator
from concurrent.futures import ThreadPoolExecutor
from contextlib import suppress
from dataclasses import dataclass, field, replace
from functools import partial
from pathlib import Path
from stat import S_ISREG
from time import monotonic, time
from typing import Any, Literal

from a13n_logging import get_logger
from anyio import to_thread
from filelock import FileLock, Timeout
from pydantic import BaseModel, FiniteFloat, TypeAdapter
from sqlalchemy import func, select, text

from a13n_harness_ui.errors import ObjectIntegrityError
from a13n_harness_ui.restart_models import RestartBatch

from ._workers import settle_worker
from .continuations import ContinuationDisplayV2, ContinuationDisplayV3, ContinuationPayload, DisplayPayload
from .contracts import ReferencedContinuation, StoredChildCheckpoint
from .database import DatabaseSessions, short_session
from .display_directory import DirectoryPage
from .display_index import DisplayIndex, live_sidecars
from .display_pages import DisplayPage
from .models import ChildExecutionRecord, PlannedRestartRecord, ScheduleOccurrenceRecord, ThreadRecord
from .objects import OBJECT_GRACE_SECONDS, ImmutableObjectStore, ObjectKind, ObjectRef

_SWEEP_SECONDS = 30
_BATCH_SIZE = 64
_EDGE_CACHE_SIZE = 4096

# Unlink outer manifests before their payload families. Within the display
# chain, visit newer files first without opening any unreachable object.
_MANAGED = (
    ObjectKind.continuation,
    ObjectKind.child_checkpoint,
    ObjectKind.continuation_display,
    ObjectKind.continuation_state,
    ObjectKind.display_segment,
    ObjectKind.display_directory,
    ObjectKind.display_page,
    ObjectKind.display_content,
)
_LEAVES = {
    ObjectKind.continuation_state,
    ObjectKind.thread_initial_state,
    ObjectKind.run_composition,
    ObjectKind.display_content,
}
_OBSERVATIONS = TypeAdapter(dict[str, tuple[int, FiniteFloat]])
_FAMILY_ORDER = {kind: index for index, kind in enumerate(_MANAGED)}

type _ObjectKey = tuple[ObjectKind, bytes]
type _FileIdentity = tuple[int, int, int, int, int]


def _object_key(ref: ObjectRef) -> _ObjectKey:
    return ref.object_kind, bytes.fromhex(ref.logical_digest)


def _reference(key: _ObjectKey) -> ObjectRef:
    kind, digest = key
    return ObjectRef(object_kind=kind, object_schema_version="1", logical_digest=digest.hex())


class _SegmentEdges(BaseModel):
    display: dict[str, Any]
    previous: ObjectRef | None = None


@dataclass(frozen=True, slots=True)
class SweepResult:
    status: Literal["complete", "incomplete", "busy", "roots_changed", "bounded"] = "complete"
    roots: int = 0
    reachable: int = 0
    candidates: int = 0
    verified_reads: int = 0
    cache_hits: int = 0
    reclaimed: int = 0
    failure: str | None = None


@dataclass(slots=True)
class _Mark:
    candidates: dict[_ObjectKey, int] = field(default_factory=dict)
    verified: set[_ObjectKey] = field(default_factory=set)
    reads: int = 0
    hits: int = 0
    eligible: list[tuple[_ObjectKey, int]] | None = None
    roots: int = 0
    reclaimed: int = 0

    def report(self) -> SweepResult:
        return SweepResult(
            roots=self.roots,
            reachable=len(self.verified),
            candidates=len(self.candidates),
            verified_reads=self.reads,
            cache_hits=self.hits,
            reclaimed=self.reclaimed,
        )


def _failure(stage: str, exc: Exception) -> str:
    detail = type(exc).__name__
    if isinstance(exc, ObjectIntegrityError):
        detail += f" code={exc.code}"
    elif isinstance(exc, OSError):
        detail += f" errno={exc.errno}"
    return f"stage={stage} error={detail}"


def _snapshot_refs(rows: tuple[Any, ...], *, include_sidecars: bool = True) -> Iterator[ObjectRef]:
    initial, selected, completion, children, outcomes, occurrences, restart, sidecars = rows
    if include_sidecars:
        for digest, _, _ in sidecars:
            yield ObjectRef(
                object_kind=ObjectKind.continuation_display, object_schema_version="1", logical_digest=digest
            )
    for kind, pairs in (
        (ObjectKind.thread_initial_state, initial),
        (ObjectKind.continuation, selected),
        (ObjectKind.continuation, completion),
        (ObjectKind.child_checkpoint, children),
        (ObjectKind.continuation_display, outcomes),
        (ObjectKind.continuation, occurrences),
    ):
        for version, digest in pairs:
            yield ObjectRef(object_kind=kind, object_schema_version=version, logical_digest=digest)
    if restart is not None:
        for item in RestartBatch.model_validate_json(restart).items:
            yield _require(
                item.checkpoint, ObjectKind.child_checkpoint if item.execution_id else ObjectKind.continuation
            )
            yield _require(item.composition, ObjectKind.run_composition)
            if item.parent_composition is not None:
                yield _require(item.parent_composition, ObjectKind.run_composition)


def _require(ref: ObjectRef, kind: ObjectKind) -> ObjectRef:
    if ref.object_kind != kind:
        raise ValueError("Unexpected checkpoint reference kind")
    return ref


async def _mutate[R, **P](operation: Callable[P, R], *args: P.args, **kwargs: P.kwargs) -> R:
    worker = asyncio.create_task(to_thread.run_sync(partial(operation, *args, **kwargs)))
    try:
        return await asyncio.shield(worker)
    except asyncio.CancelledError:
        with suppress(Exception):
            await settle_worker(worker)
        raise


def _edge_key(key: _ObjectKey) -> str:
    kind, digest = key
    return f"{kind.value}:1:{digest.hex()}"


class CheckpointPruner:
    def __init__(
        self,
        sessions: DatabaseSessions,
        objects: ImmutableObjectStore,
        root: Path,
        *,
        unreferenced_grace_seconds: float = 3600,
        clock: Callable[[], float] = time,
    ) -> None:
        self._sessions = sessions
        self._objects = objects
        self._pass_lock = root / "objects.gc.pass.lock"
        self._ledger = root / "cache" / "gc-candidates.json"
        self._grace = unreferenced_grace_seconds
        self._clock = clock
        self._edges: OrderedDict[_ObjectKey, tuple[_FileIdentity, tuple[_ObjectKey, ...]]] = OrderedDict()

    async def _roots(self) -> tuple[Any, ...]:
        async with short_session(self._sessions) as session:
            await session.execute(text("BEGIN"))
            initial, selected, completion, children, occurrences = set(), set(), set(), set(), set()
            for iv, initial_digest, sv, digest, done in await session.execute(
                select(
                    ThreadRecord.initial_state_schema_version,
                    ThreadRecord.initial_state_digest,
                    ThreadRecord.continuation_schema_version,
                    ThreadRecord.continuation_digest,
                    ThreadRecord.completion_digest,
                )
            ):
                initial.add((iv, initial_digest))
                if sv is not None or digest is not None:
                    selected.add((sv, digest))
                if done is not None:
                    completion.add(("1", done))
            for version, digest in await session.execute(
                select(
                    ChildExecutionRecord.selected_checkpoint_schema_version,
                    ChildExecutionRecord.selected_checkpoint_digest,
                )
            ):
                if version is not None or digest is not None:
                    children.add((version, digest))
            outcomes = set(
                (version, digest)
                for version, digest in await session.execute(
                    select(
                        func.json_extract(ChildExecutionRecord.outcome_json, "$.display.object_schema_version"),
                        func.json_extract(ChildExecutionRecord.outcome_json, "$.display.logical_digest"),
                    ).where(ChildExecutionRecord.outcome_json.is_not(None))
                )
            )
            for digest in await session.scalars(
                select(ScheduleOccurrenceRecord.continuation_digest).where(
                    ScheduleOccurrenceRecord.finished_at.is_(None),
                    ScheduleOccurrenceRecord.continuation_digest.is_not(None),
                )
            ):
                occurrences.add(("1", digest))
            restart = await session.scalar(select(PlannedRestartRecord.payload))
            sidecars = frozenset(await session.execute(live_sidecars()))
        return initial, selected, completion, children, outcomes, occurrences, restart, sidecars

    async def _changed_snapshot(
        self, snapshot: tuple[Any, ...], checked: dict[object, tuple[int, int]]
    ) -> tuple[Any, ...] | None:
        # data_version tracks commits from other connections; total_changes covers
        # writes through this pooled connection. Neither is comparable across handles.
        async with short_session(self._sessions) as session:
            connection = await session.connection()
            driver = (await connection.get_raw_connection()).driver_connection
            version, changes = (
                await session.execute(text("SELECT data_version, total_changes() FROM pragma_data_version"))
            ).one()
        stamp = (version, changes)
        if checked.get(driver) == stamp:
            return None
        # Sample before reading the snapshot: a concurrent commit must invalidate
        # the next check, even if the current read did not yet see it.
        current = await self._roots()
        changed = current != snapshot
        if changed:
            checked.clear()
        checked[driver] = stamp
        return current if changed else None

    def _mark(self, roots: set[ObjectRef], mark: _Mark) -> dict[ObjectRef, str]:
        # Retain every observed reference, but share a traversal with other
        # roots only after all of its dependencies have verified.
        # A full cache can evict its own upcoming hits in a stable traversal.
        # Keep a bounded view of its previous entries for the duration of this mark.
        prior = dict(self._edges) if len(self._edges) == _EDGE_CACHE_SIZE else {}
        failures = {}
        mark.roots = len(roots)
        for root in roots:
            root_key = _object_key(root)
            if root_key in mark.verified:
                continue
            seen = {root_key}
            pending = [root_key]
            while pending:
                key = pending.pop()
                ref = _reference(key)
                mark.candidates.pop(key, None)
                try:
                    info = self._objects._path_for(ref).stat(follow_symlinks=False)
                    if not S_ISREG(info.st_mode):
                        raise ValueError("Checkpoint reference is not a regular file")
                    if ref.object_kind in _LEAVES:
                        continue
                    identity = (info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns)
                    old = self._edges.get(key) or prior.get(key)
                    if old is not None and old[0] == identity:
                        children = old[1]
                        mark.hits += 1
                    else:
                        children = tuple(_object_key(child) for child in self._read_edges(ref))
                        mark.reads += 1
                    self._edges[key] = identity, children
                    self._edges.move_to_end(key)
                    if len(self._edges) > _EDGE_CACHE_SIZE:
                        self._edges.popitem(last=False)
                except (OSError, ValueError, ObjectIntegrityError) as exc:
                    failures[root] = f"{_failure('mark', exc)} root={root.object_kind} object={ref.object_kind}"
                    continue
                for child in children:
                    if child not in mark.verified and child not in seen:
                        seen.add(child)
                        pending.append(child)
            if root not in failures:
                mark.verified.update(seen)
        return failures

    def _read_edges(self, ref: ObjectRef) -> tuple[ObjectRef, ...]:
        read = self._objects._read_model
        match ref.object_kind:
            case ObjectKind.continuation:
                data = read(ref, ContinuationPayload, None).root
                composition = _require(data.run_composition, ObjectKind.run_composition)
                if isinstance(data, ReferencedContinuation):
                    native = _require(data.native_state, ObjectKind.continuation_state)
                    return (
                        (composition, native)
                        if data.display is None
                        else (composition, native, _require(data.display, ObjectKind.continuation_display))
                    )
                return (composition,)
            case ObjectKind.child_checkpoint:
                child = read(ref, StoredChildCheckpoint, None)
                composition = _require(child.run_composition, ObjectKind.run_composition)
                edges = (composition,)
                if child.authority is not None:
                    edges += (_require(child.authority.parent_composition, ObjectKind.run_composition),)
                if child.display_ref is not None:
                    edges += (_require(child.display_ref, ObjectKind.continuation_display),)
                return edges
            case ObjectKind.continuation_display:
                display = read(ref, DisplayPayload, None).root
                if isinstance(display, ContinuationDisplayV2 | ContinuationDisplayV3):
                    return display.dependencies()
                previous = display.archive.prefix
            case ObjectKind.display_directory:
                page = read(ref, DirectoryPage, None)
                return tuple(chunk.ref for part in page.parts for chunk in part.chunks)
            case ObjectKind.display_page:
                return read(ref, DisplayPage, None).dependencies()
            case ObjectKind.display_segment:
                envelope, _ = self._objects._read_ref(ref)
                payload = envelope.payload
                previous = _SegmentEdges.model_validate(payload, strict=False).previous
            case _:
                raise ValueError("Unknown checkpoint edge kind")
        return () if previous is None else (_require(previous, ObjectKind.display_segment),)

    def _old_files(self, cutoff: float) -> dict[_ObjectKey, int]:
        return {
            (kind, digest): stamp for kind in _MANAGED for digest, stamp in self._objects.old_file_stamps(kind, cutoff)
        }

    def _observe(self, candidates: dict[_ObjectKey, int], now: float) -> list[tuple[_ObjectKey, int]]:
        try:
            old = _OBSERVATIONS.validate_json(self._ledger.read_bytes())
        except (FileNotFoundError, ValueError):
            old = {}
        entries = {}
        eligible = []
        for ref, stamp in candidates.items():
            key = _edge_key(ref)
            prior = old.get(key)
            if prior is not None and prior[0] == stamp and 0 < prior[1] <= now:
                entries[key] = prior
                if now - prior[1] >= self._grace:
                    eligible.append((ref, stamp))
            else:
                entries[key] = (stamp, now)
        if entries != old:
            self._ledger.parent.mkdir(parents=True, exist_ok=True)
            stage = self._ledger.with_suffix(".tmp")
            try:
                stage.write_bytes(_OBSERVATIONS.dump_json(entries))
                stage.replace(self._ledger)
            finally:
                stage.unlink(missing_ok=True)
        eligible.sort(key=lambda item: (-_FAMILY_ORDER[item[0][0]], item[1], item[0][1]), reverse=True)
        return eligible

    def _advance(self, roots: set[ObjectRef], mark: _Mark, now: float) -> dict[ObjectRef, str]:
        previous = len(mark.candidates)
        failures = self._mark(roots, mark)
        if mark.eligible is None:
            if not failures:
                mark.eligible = self._observe(mark.candidates, now)
        elif len(mark.candidates) != previous:
            # A refresh can only withdraw candidates. Never promote a first
            # observation to an eligible file within the same pass.
            self._observe(mark.candidates, now)
        return failures

    async def _revoke_sidecars(self, snapshot: tuple[Any, ...], failures: dict[ObjectRef, str]) -> None:
        index = DisplayIndex(self._sessions)
        broken = {ref.logical_digest for ref in failures}
        for digest, thread_id, source_id in snapshot[-1]:
            if digest in broken:
                await index.revoke_sidecar(thread_id, source_id, digest)

    async def prune(self, *, limit: int | None = None) -> int:
        result = await self.sweep(limit=limit)
        if result.status == "incomplete":
            get_logger(__name__).warning(
                "Checkpoint collection incomplete: %s; %d reclaimed in completed batches",
                result.failure,
                result.reclaimed,
            )
        else:
            get_logger(__name__).info(
                "Checkpoint collection: %s, %d candidates, %d reclaimed",
                result.status,
                result.candidates,
                result.reclaimed,
            )
        return result.reclaimed

    async def sweep(self, *, limit: int | None = None, dry_run: bool = False) -> SweepResult:
        if limit is not None and limit <= 0 and not dry_run:
            return SweepResult(status="bounded")
        try:
            with FileLock(self._pass_lock, timeout=0):
                return await self._collect(limit, dry_run=dry_run)
        except Timeout:
            return SweepResult(status="busy")
        except (OSError, ValueError, ObjectIntegrityError) as exc:
            return SweepResult(status="incomplete", failure=_failure("lock", exc))

    async def _collect(self, limit: int | None, *, dry_run: bool) -> SweepResult:
        mark = _Mark()
        stage = "scan"
        try:
            now = self._clock()
            cutoff = now - OBJECT_GRACE_SECONDS
            mark.candidates = await to_thread.run_sync(self._old_files, cutoff)
            if not mark.candidates and not dry_run:
                stage = "ledger"
                await _mutate(self._observe, {}, now)
                return SweepResult()
            stage = "roots"
            snapshot = await self._roots()
            roots = set(_snapshot_refs(snapshot))
            if dry_run:
                failures = await to_thread.run_sync(self._mark, roots, mark)
                if failures:
                    return SweepResult(status="incomplete", failure=next(iter(failures.values())))
                return mark.report()

            stage = "ledger"
            failures = await _mutate(self._advance, roots, mark, now)
            checked: dict[object, tuple[int, int]] = {}
            offset = 0
            deadline = monotonic() + _SWEEP_SECONDS
            with ThreadPoolExecutor(max_workers=1, thread_name_prefix="checkpoint-unlink") as helper:
                while monotonic() < deadline:
                    stage = "roots"
                    current = await self._changed_snapshot(snapshot, checked)
                    if failures:
                        # Same-Run selection can immediately unlink the old checkpoint.
                        # Only failures still rooted in SQLite block the next batch.
                        durable = _snapshot_refs(current or snapshot, include_sidecars=False)
                        failure = next((failures[root] for root in durable if root in failures), None)
                        if failure is not None:
                            if mark.eligible is not None:
                                # A new unreadable parent could hide any candidate.
                                stage = "ledger"
                                await _mutate(self._observe, {}, now)
                            return replace(mark.report(), status="incomplete", failure=failure)
                        if current is None:
                            stage = "sidecar"
                            await self._revoke_sidecars(snapshot, failures)
                            return replace(mark.report(), status="roots_changed")
                    if current is not None:
                        snapshot = current
                        roots = set(_snapshot_refs(snapshot))
                        stage = "ledger"
                        failures = await _mutate(self._advance, roots, mark, now)
                        continue
                    eligible = mark.eligible
                    assert eligible is not None
                    end = len(eligible) if limit is None else min(len(eligible), limit)
                    batch = tuple(
                        (_reference(key), stamp)
                        for key, stamp in eligible[offset : min(end, offset + _BATCH_SIZE)]
                        if key in mark.candidates
                    )
                    if batch:
                        stage = "unlink"
                        removed = await _mutate(self._objects.remove_gc_batch, batch, cutoff, helper)
                        if removed is None:
                            return replace(mark.report(), status="busy")
                        mark.reclaimed += removed
                    offset += _BATCH_SIZE
                    if offset >= end:
                        return replace(mark.report(), status="bounded") if end < len(eligible) else mark.report()
            return replace(mark.report(), status="bounded")
        except (OSError, ValueError, ObjectIntegrityError) as exc:
            return replace(mark.report(), status="incomplete", failure=_failure(stage, exc))
