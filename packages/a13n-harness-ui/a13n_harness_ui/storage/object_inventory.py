"""Read-only reachability census for checkpoint object families."""

from __future__ import annotations

import os
from collections import defaultdict
from collections.abc import Iterable, Iterator
from dataclasses import dataclass, field, replace
from hashlib import sha256
from itertools import islice
from pathlib import Path
from stat import S_ISREG
from time import time
from typing import Literal

from anyio import to_thread
from pydantic import BaseModel, ConfigDict, ValidationError
from sqlalchemy import select, text
from sqlalchemy.dialects.sqlite import insert
from sqlalchemy.orm import Session

from a13n_harness_ui.composition.models import ResolvedRunComposition
from a13n_harness_ui.errors import ObjectIntegrityError
from a13n_harness_ui.restart_models import RestartBatch

from .continuations import ContinuationDisplay, ContinuationPayload, ContinuationState
from .contracts import ReferencedContinuation, StoredChildCheckpoint, StoredThreadInitialState
from .database import DatabaseSessions, short_session, write_transaction
from .display import DisplaySegment
from .layout import StorageLayout
from .models import ChildExecutionRecord, ObjectEdgeRecord, PlannedRestartRecord, ScheduleOccurrenceRecord, ThreadRecord
from .objects import ImmutableObjectStore, ObjectKind, ObjectRef
from .publish_gate import PublishGate
from .source_pins import SourcePins

OBJECT_GRACE_SECONDS = 24 * 60 * 60
_WRITE_BATCH = 256
# Initial states and recipes are verified boundary nodes. They are retained by
# their owners; this inventory does not nominate unused recipes for collection.
_TRACKED = frozenset(
    {
        ObjectKind.continuation,
        ObjectKind.continuation_state,
        ObjectKind.continuation_display,
        ObjectKind.display_segment,
        ObjectKind.child_checkpoint,
    }
)
_VERIFIED = _TRACKED | {ObjectKind.thread_initial_state, ObjectKind.run_composition}
_CHECKPOINT_PAYLOADS = frozenset({ObjectKind.continuation_state, ObjectKind.continuation_display})
_Bucket = Literal["reachable", "candidate", "grace", "unknown"]
type EdgeCacheKey = tuple[str, str, str]
type ObjectKey = tuple[ObjectKind, str, str]


@dataclass(slots=True)
class ObjectUsage:
    objects: int = 0
    apparent_bytes: int = 0
    allocated_bytes: int | None = 0

    def add(self, item: ObjectFile) -> None:
        self.objects += 1
        self.apparent_bytes += item.apparent_bytes
        self.allocated_bytes = (
            self.allocated_bytes + item.allocated_bytes
            if self.allocated_bytes is not None and item.allocated_bytes is not None
            else None
        )


@dataclass(slots=True)
class KindInventory:
    reachable: ObjectUsage = field(default_factory=ObjectUsage)
    candidate: ObjectUsage = field(default_factory=ObjectUsage)
    grace: ObjectUsage = field(default_factory=ObjectUsage)
    unknown: ObjectUsage = field(default_factory=ObjectUsage)

    def add(self, bucket: _Bucket, item: ObjectFile) -> None:
        match bucket:
            case "reachable":
                self.reachable.add(item)
            case "candidate":
                self.candidate.add(item)
            case "grace":
                self.grace.add(item)
            case "unknown":
                self.unknown.add(item)


@dataclass(slots=True)
class InventoryReport:
    by_kind: dict[str, KindInventory]
    roots: int
    graph_complete: bool
    unresolved_references: int
    cache_hits: int
    verified_reads: int


@dataclass(frozen=True, slots=True)
class ObjectFile:
    path: Path
    ref: ObjectRef | None
    kind: ObjectKind
    mtime: float
    apparent_bytes: int
    allocated_bytes: int | None
    fingerprint: str
    edge_cache_key: EdgeCacheKey | None = None

    def restat(self) -> ObjectFile:
        return _object_file(self.path, self.kind, self.ref)


@dataclass(slots=True)
class ObjectMark:
    report: InventoryReport
    reachable: set[ObjectRef]
    candidates: dict[ObjectRef, ObjectFile]
    parents: dict[ObjectRef, set[ObjectRef]]
    absent_edges: list[EdgeCacheKey]


@dataclass(slots=True)
class NoSweepCandidates:
    absent_edges: list[EdgeCacheKey]


def _absent_edges(files: list[ObjectFile], keys: Iterable[EdgeCacheKey]) -> list[EdgeCacheKey]:
    present = {(item.ref.object_kind.value, item.ref.logical_digest) for item in files if item.ref is not None}
    return list(islice((key for key in keys if key[0] in _TRACKED and key[:2] not in present), _WRITE_BATCH))


def object_key(ref: ObjectRef) -> ObjectKey:
    return ref.object_kind, ref.object_schema_version, ref.logical_digest


def _reference(kind: ObjectKind, version: str, digest: str) -> ObjectRef:
    return ObjectRef(object_kind=kind, object_schema_version=version, logical_digest=digest)


def _object_file(path: Path, kind: ObjectKind, ref: ObjectRef | None) -> ObjectFile:
    info = path.stat(follow_symlinks=False)
    blocks = getattr(info, "st_blocks", None)
    return ObjectFile(
        path,
        ref if S_ISREG(info.st_mode) else None,
        kind,
        info.st_mtime,
        info.st_size,
        None if blocks is None else blocks * 512,
        f"1:{info.st_dev}:{info.st_ino}:{info.st_mode}:{info.st_size}:{info.st_mtime_ns}:{info.st_ctime_ns}",
    )


def _paths(directory: Path, depth: int = 2) -> Iterator[Path]:
    if directory.is_symlink() or directory.is_junction():
        raise OSError("Checkpoint object directories must be local to the store")
    try:
        entries = os.scandir(directory)
    except FileNotFoundError:
        if depth == 2:  # An object kind with no publications yet has no directory.
            return
        raise
    with entries:
        for entry in entries:
            if depth > 0 and (entry.is_dir(follow_symlinks=False) or entry.is_symlink()):
                yield from _paths(Path(entry.path), depth - 1)
            elif depth == 0 and entry.name.endswith(".json.zst"):
                yield Path(entry.path)


def _scan(layout: StorageLayout) -> tuple[list[ObjectFile], bool]:
    files: list[ObjectFile] = []
    complete = True
    try:
        if layout.objects.is_symlink() or layout.objects.is_junction():
            return files, False
    except OSError:
        return files, False
    for kind in sorted(_VERIFIED):
        directory = layout.objects / kind.value
        try:
            for path in _paths(directory):
                version, prefix, name = path.relative_to(directory).parts
                digest = name.removesuffix(".json.zst")
                ref = None
                if prefix == digest[:2]:
                    try:
                        ref = _reference(kind, version, digest)
                    except ValidationError:
                        pass
                try:
                    files.append(_object_file(path, kind, ref))
                except FileNotFoundError:
                    continue  # Another owner removed the file while listing.
        except OSError:
            complete = False
    return files, complete


class _Verified(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    children: tuple[ObjectRef, ...]
    checkpoint_id: str | None

    def matches_kind(self, kind: ObjectKind) -> bool:
        edges = tuple(ref.object_kind for ref in self.children)
        composition = ObjectKind.run_composition
        segment = ObjectKind.display_segment
        match kind:
            case ObjectKind.continuation:
                if self.checkpoint_id is None:
                    return edges == (composition,)
                state = (composition, ObjectKind.continuation_state)
                return bool(self.checkpoint_id) and edges in (state, (*state, ObjectKind.continuation_display))
            case ObjectKind.continuation_display:
                return bool(self.checkpoint_id) and edges in ((), (segment,))
            case ObjectKind.continuation_state:
                return bool(self.checkpoint_id) and not edges
            case ObjectKind.display_segment:
                return self.checkpoint_id is None and edges in ((), (segment,))
            case ObjectKind.child_checkpoint:
                return self.checkpoint_id is None and edges in ((composition,), (composition, composition))
            case ObjectKind.thread_initial_state | ObjectKind.run_composition:
                return self.checkpoint_id is None and not edges
            case _:
                return False


def _cache_fingerprint(fingerprint: str, edges_json: str) -> str:
    return f"{fingerprint}:{sha256(edges_json.encode()).hexdigest()}"


async def _verify_object(objects: ImmutableObjectStore, reference: ObjectRef) -> _Verified:
    # Extend this explicit decoder when display pages and content enter the
    # checkpoint graph. Arbitrary application payloads are not edge declarations.
    match reference.object_kind:
        case ObjectKind.continuation:
            manifest = (await objects.read_model(reference, ContinuationPayload)).root
            edges = [manifest.run_composition]
            checkpoint_id = None
            if isinstance(manifest, ReferencedContinuation):
                checkpoint_id = manifest.checkpoint_id
                edges.append(manifest.native_state)
                if manifest.display is not None:
                    edges.append(manifest.display)
            return _Verified(children=tuple(edges), checkpoint_id=checkpoint_id)
        case ObjectKind.continuation_display:
            display = await objects.read_model(reference, ContinuationDisplay)
            return _Verified(children=_prefix_edge(display.archive.prefix), checkpoint_id=display.checkpoint_id)
        case ObjectKind.display_segment:
            segment = await objects.read_model(reference, DisplaySegment)
            return _Verified(children=_prefix_edge(segment.previous), checkpoint_id=None)
        case ObjectKind.child_checkpoint:
            child = await objects.read_model(reference, StoredChildCheckpoint)
            refs = (child.run_composition,)
            if child.authority is not None:
                if child.authority.parent_composition.object_kind is not ObjectKind.run_composition:
                    raise ValueError("Invalid child checkpoint parent composition")
                refs += (child.authority.parent_composition,)
            return _Verified(children=refs, checkpoint_id=None)
        case ObjectKind.continuation_state:
            native = await objects.read_model(reference, ContinuationState)
            return _Verified(children=(), checkpoint_id=native.checkpoint_id)
        case ObjectKind.thread_initial_state:
            await objects.read_model(reference, StoredThreadInitialState)
        case ObjectKind.run_composition:
            await objects.read_model(reference, ResolvedRunComposition)
        case _:
            raise ValueError("Unaudited checkpoint object kind")
    return _Verified(children=(), checkpoint_id=None)


def _prefix_edge(ref: ObjectRef | None) -> tuple[ObjectRef, ...]:
    if ref is None:
        return ()
    if ref.object_kind != ObjectKind.display_segment:
        raise ValueError("Invalid display segment reference")
    return (ref,)


async def _durable_roots(sessions: DatabaseSessions) -> tuple[set[ObjectKey], bool]:
    async with short_session(sessions) as session:
        await session.execute(text("BEGIN"))
        threads = (
            await session.execute(
                select(
                    ThreadRecord.initial_state_schema_version,
                    ThreadRecord.initial_state_digest,
                    ThreadRecord.continuation_schema_version,
                    ThreadRecord.continuation_digest,
                    ThreadRecord.completion_digest,
                )
            )
        ).all()
        children = (
            await session.execute(
                select(
                    ChildExecutionRecord.selected_checkpoint_schema_version,
                    ChildExecutionRecord.selected_checkpoint_digest,
                    ChildExecutionRecord.run_composition_schema_version,
                    ChildExecutionRecord.run_composition_digest,
                )
            )
        ).all()
        occurrences = (
            await session.scalars(
                select(ScheduleOccurrenceRecord.continuation_digest).where(
                    ScheduleOccurrenceRecord.finished_at.is_(None),
                )
            )
        ).all()
        restart = await session.scalar(select(PlannedRestartRecord.payload))

    roots: set[ObjectKey] = set()
    complete = True

    def add(kind: ObjectKind, version: str | None, digest: str | None) -> None:
        nonlocal complete
        if version is not None and digest is not None:
            roots.add((kind, version, digest))
        elif version is not None or digest is not None:
            complete = False

    for initial_version, initial_digest, version, digest, completion in threads:
        add(ObjectKind.thread_initial_state, initial_version, initial_digest)
        add(ObjectKind.continuation, version, digest)
        if completion is not None:
            add(ObjectKind.continuation, "1", completion)
    for version, digest, composition_version, composition_digest in children:
        add(ObjectKind.child_checkpoint, version, digest)
        add(ObjectKind.run_composition, composition_version, composition_digest)
    for digest in occurrences:
        if digest is not None:
            add(ObjectKind.continuation, "1", digest)
    if restart is not None:
        try:
            batch = RestartBatch.model_validate_json(restart)
        except ValidationError:
            complete = False
        else:
            for item in batch.items:
                kind = ObjectKind.continuation if item.execution_id is None else ObjectKind.child_checkpoint
                for ref, expected in (
                    (item.checkpoint, kind),
                    (item.composition, ObjectKind.run_composition),
                    (item.parent_composition, ObjectKind.run_composition),
                ):
                    if ref is not None:
                        if ref.object_kind != expected:
                            complete = False
                        else:
                            roots.add(object_key(ref))
    return roots, complete


class ObjectInventory:
    def __init__(
        self,
        sessions: DatabaseSessions,
        layout: StorageLayout,
        objects: ImmutableObjectStore,
        gate: PublishGate,
        pins: SourcePins,
        *,
        max_object_bytes: int,
    ) -> None:
        self._sessions = sessions
        self._layout = layout
        self._objects = objects
        self._gate = gate
        self._pins = pins
        self._verification_profile = f"2:{max_object_bytes}"

    async def read_root_keys(self) -> tuple[set[ObjectKey], bool]:
        """Detach SQL roots before consulting pin files. The caller holds the gate."""
        roots, complete = await _durable_roots(self._sessions)
        try:
            roots.update(object_key(ref) for ref in await self._pins.active())
        except (OSError, ValidationError):
            complete = False
        return roots, complete

    async def run(self, *, now: float | None = None) -> InventoryReport:
        """Report usage from the same verified mark used by maintenance."""
        return (await self.mark(now=now)).report

    async def mark_for_sweep(self, *, now: float) -> ObjectMark | NoSweepCandidates:
        cutoff = now - OBJECT_GRACE_SECONDS
        files, complete = await to_thread.run_sync(_scan, self._layout)
        if complete and not any(
            item.kind in _TRACKED and item.ref is not None and item.mtime < cutoff for item in files
        ):
            # A metadata-only scan proves there is nothing old enough to unlink.
            # Still recover edge rows left by a previously interrupted pass.
            async with short_session(self._sessions) as session:
                rows = (
                    await session.execute(
                        select(
                            ObjectEdgeRecord.parent_kind, ObjectEdgeRecord.parent_digest, ObjectEdgeRecord.fingerprint
                        )
                    )
                ).all()
            return NoSweepCandidates(_absent_edges(files, ((kind, digest, key) for kind, digest, key in rows)))
        return await self._mark(files, complete, cutoff)

    async def mark(self, *, now: float | None = None) -> ObjectMark:
        cutoff = (time() if now is None else now) - OBJECT_GRACE_SECONDS
        files, complete = await to_thread.run_sync(_scan, self._layout)
        return await self._mark(files, complete, cutoff)

    async def _mark(self, files: list[ObjectFile], scan_complete: bool, cutoff: float) -> ObjectMark:
        async with self._gate.shared():
            keys, complete = await self.read_root_keys()
        roots: set[ObjectRef] = set()
        for key in keys:
            try:
                roots.add(_reference(*key))
            except ValidationError:
                complete = False
        complete = complete and scan_complete
        async with short_session(self._sessions) as session:
            cached = {
                (kind, digest): (fingerprint, children)
                for kind, digest, fingerprint, children in (
                    await session.execute(
                        select(
                            ObjectEdgeRecord.parent_kind,
                            ObjectEdgeRecord.parent_digest,
                            ObjectEdgeRecord.fingerprint,
                            ObjectEdgeRecord.verified_edges_json,
                        )
                    )
                ).all()
            }

        verified: dict[ObjectRef, _Verified] = {}
        fingerprints: dict[ObjectRef, str] = {}
        pending: list[dict[str, str]] = []
        hits = reads = 0
        for item in files:
            if (ref := item.ref) is None:
                continue
            key = ref.object_kind.value, ref.logical_digest
            fingerprint = f"{self._verification_profile}:{item.fingerprint}"
            if (
                (entry := cached.get(key)) is not None
                and isinstance(entry[1], str)
                and entry[0] == _cache_fingerprint(fingerprint, entry[1])
            ):
                try:
                    fact = _Verified.model_validate_json(entry[1])
                except ValidationError:
                    pass
                else:
                    if fact.matches_kind(ref.object_kind):
                        verified[ref] = fact
                        fingerprints[ref] = entry[0]
                        hits += 1
                        continue
            reads += 1
            try:
                fact = await _verify_object(self._objects, ref)
                current = await to_thread.run_sync(_object_file, item.path, item.kind, ref)
            except (ObjectIntegrityError, OSError, ValueError):
                continue
            if current.fingerprint != item.fingerprint or not fact.matches_kind(ref.object_kind):
                continue
            verified[ref] = fact
            edges_json = fact.model_dump_json()
            fingerprints[ref] = _cache_fingerprint(fingerprint, edges_json)
            pending.append(
                dict(
                    parent_kind=key[0],
                    parent_digest=key[1],
                    fingerprint=fingerprints[ref],
                    verified_edges_json=edges_json,
                )
            )
            if len(pending) >= _WRITE_BATCH:
                await self._save_edges(pending)
                pending.clear()
        if pending:
            await self._save_edges(pending)

        invalid = {
            ref
            for ref, fact in verified.items()
            if ref.object_kind == ObjectKind.continuation
            and any(
                child not in verified or fact.checkpoint_id != verified[child].checkpoint_id
                for child in fact.children
                if child.object_kind in _CHECKPOINT_PAYLOADS
            )
        }

        reachable: set[ObjectRef] = set()
        unresolved: set[ObjectRef] = set()
        queue = list(roots)
        while queue:
            ref = queue.pop()
            if ref in reachable or ref in unresolved:
                continue
            fact = verified.get(ref)
            if fact is None or ref in invalid:
                unresolved.add(ref)
            else:
                reachable.add(ref)
                queue.extend(fact.children)
        complete = complete and not unresolved
        by_kind: dict[str, KindInventory] = defaultdict(KindInventory)
        candidates: dict[ObjectRef, ObjectFile] = {}
        for item in files:
            ref = item.ref
            bucket: _Bucket
            if ref in reachable:
                bucket = "reachable"
            elif not complete or ref is None or ref not in verified or ref in invalid or item.kind not in _TRACKED:
                bucket = "unknown"
            elif item.mtime < cutoff:
                bucket = "candidate"
                edge_key = (ref.object_kind.value, ref.logical_digest, fingerprints[ref])
                candidates[ref] = replace(item, edge_cache_key=edge_key)
            else:
                bucket = "grace"
            by_kind[item.kind.value].add(bucket, item)
        # Keep known edges even from a malformed or grace-window parent. Its
        # presence still prevents reclamation of any of its observed children.
        parents: dict[ObjectRef, set[ObjectRef]] = defaultdict(set)
        if candidates:
            for ref, fact in verified.items():
                for child in fact.children:
                    if child in candidates:
                        parents[child].add(ref)
        absent_edges = _absent_edges(files, ((*key, entry[0]) for key, entry in cached.items())) if complete else []
        report = InventoryReport(dict(by_kind), len(roots), complete, len(unresolved), hits, reads)
        return ObjectMark(report, reachable, candidates, parents, absent_edges)

    async def _save_edges(self, pending: list[dict[str, str]]) -> None:
        def write(session: Session) -> None:
            statement = insert(ObjectEdgeRecord)
            session.execute(
                statement.on_conflict_do_update(
                    index_elements=["parent_kind", "parent_digest"],
                    set_={
                        "fingerprint": statement.excluded.fingerprint,
                        "verified_edges_json": statement.excluded.verified_edges_json,
                    },
                ),
                pending,
            )

        await write_transaction(self._sessions, write)
