"""Verified immutable Zstandard object storage for Harness UI authority payloads."""

from __future__ import annotations

import hashlib
import json
import os
import re
from collections.abc import Generator, Iterable, Iterator, Mapping
from contextlib import suppress
from datetime import UTC, datetime
from enum import StrEnum
from functools import partial
from itertools import chain, islice
from pathlib import Path
from stat import S_ISDIR, S_ISREG
from threading import BoundedSemaphore, Lock
from time import sleep, time
from typing import TYPE_CHECKING, Annotated, TypeVar
from uuid import uuid4

import zstandard
from a13n_logging import get_logger
from anyio import to_thread
from filelock import FileLock, Timeout
from pydantic import BaseModel, ConfigDict, Field, JsonValue, TypeAdapter, ValidationError, field_validator

from a13n_harness_ui._json_chunks import iter_json_chunks
from a13n_harness_ui.errors import ObjectIntegrityError, StoreIntegrityError

from .layout import StorageLayout

if TYPE_CHECKING:
    from concurrent.futures import ThreadPoolExecutor

    from a13n_harness_ui.settings import StorageSettings

_SCHEMA_VERSION = Annotated[str, Field(min_length=1, max_length=64, pattern=r"^[A-Za-z0-9][A-Za-z0-9._-]*$")]
_DIGEST = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
_SUPPORTED_OBJECT_SCHEMA_VERSION = "1"
_SUPPORTED_PAYLOAD_CODEC_VERSIONS = frozenset({"1", "2"})
OBJECT_GRACE_SECONDS = 86400
_GC_FILENAME = re.compile(r"[0-9a-f]{64}\.json\.zst")
_REFERENCE_READ_AHEAD = 256  # One entry per possible two-digit digest prefix.
_SMALL_ENVELOPE_BYTES = 1024 * 1024
_PUBLICATION_BLOCK_BYTES = 1024 * 1024
_CHECKPOINT_REPLAY_BYTES = 16 * 1024 * 1024
_CHECKPOINT_REPLAY_SLOTS = BoundedSemaphore(4)
_ObjectModelT = TypeVar("_ObjectModelT", bound=BaseModel)
_PAYLOAD_ADAPTER = TypeAdapter(JsonValue)
_LOGGER = get_logger(__name__)


def _validation_diagnostics(error: ValidationError, model_type: type[BaseModel]) -> dict[str, object]:
    # Locations can contain arbitrary dictionary keys (including paths or secrets).
    # Only schema-owned field names and numeric positions belong in diagnostics.
    fields = set(model_type.model_fields)
    try:
        schema = model_type.model_json_schema()
    except (TypeError, ValueError):
        schema = {}
    pending = [schema]
    while pending:
        node = pending.pop()
        if isinstance(node, dict):
            properties = node.get("properties")
            if isinstance(properties, dict):
                fields.update(properties)
            pending.extend(node.values())
        elif isinstance(node, list):
            pending.extend(node)
    issues = error.errors(include_input=False, include_context=False, include_url=False)
    return {
        "validation_error_count": error.error_count(),
        "validation_errors": [
            {
                "location": ".".join(
                    str(part) if isinstance(part, int) or part in fields else "*" for part in issue["loc"][:16]
                ),
                "type": issue["type"],
            }
            for issue in issues[:8]
        ],
    }


class ObjectKind(StrEnum):
    """Immutable payload families owned by the Harness UI store."""

    configuration_generation = "configuration-generation"
    run_composition = "run-composition"
    thread_initial_state = "thread-initial-state"
    continuation = "continuation"
    continuation_state = "continuation-state"
    continuation_display = "continuation-display"
    display_segment = "display-segment"
    display_directory = "display-directory"
    display_page = "display-page"
    display_content = "display-content"
    live_transcript = "live-transcript"
    child_checkpoint = "child-checkpoint"
    environment_state = "environment-state"
    tool_execution = "tool-execution"
    mcp_app_resource = "mcp-app-resource"
    mcp_app_snapshot = "mcp-app-snapshot"


class ObjectRef(BaseModel):
    """Authority-neutral identity for one verified immutable object."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    object_kind: ObjectKind
    object_schema_version: _SCHEMA_VERSION
    logical_digest: _DIGEST

    @field_validator("object_schema_version")
    @classmethod
    def _require_supported_schema(cls, value: str) -> str:
        if value != _SUPPORTED_OBJECT_SCHEMA_VERSION:
            raise ValueError("object_schema_version is not supported")
        return value


class ObjectEnvelope(BaseModel):
    """Self-describing canonical content stored inside one Zstandard frame."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)

    object_kind: ObjectKind
    object_schema_version: _SCHEMA_VERSION
    logical_digest: _DIGEST
    created_at: datetime
    producer_release: str = Field(min_length=1, max_length=128)
    payload_codec_version: _SCHEMA_VERSION
    payload: JsonValue

    @field_validator("object_schema_version")
    @classmethod
    def _require_supported_schema(cls, value: str) -> str:
        if value != _SUPPORTED_OBJECT_SCHEMA_VERSION:
            raise ValueError("object_schema_version is not supported")
        return value

    @field_validator("payload_codec_version")
    @classmethod
    def _require_supported_payload_codec(cls, value: str) -> str:
        if value not in _SUPPORTED_PAYLOAD_CODEC_VERSIONS:
            raise ValueError("payload_codec_version is not supported")
        return value

    @field_validator("created_at")
    @classmethod
    def _require_aware_utc(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("created_at must include a UTC offset")
        return value.astimezone(UTC)

    @property
    def ref(self) -> ObjectRef:
        return ObjectRef(
            object_kind=self.object_kind,
            object_schema_version=self.object_schema_version,
            logical_digest=self.logical_digest,
        )


class ImmutableObjectStore:
    """Publish and verify content-addressed Harness UI payload files."""

    def __init__(self, layout: StorageLayout, settings: StorageSettings, *, producer_release: str) -> None:
        self._layout = layout
        self._settings = settings
        self._producer_release = producer_release
        self._count_delta = 0
        self._count_lock = Lock()
        self._gc_lock = layout.root / "objects.gc.lock"

    def record_publications(self, count: int) -> None:
        with self._count_lock:
            self._count_delta += count

    def take_count_delta(self) -> int:
        with self._count_lock:
            delta = self._count_delta
            self._count_delta = 0
            return delta

    async def publish(
        self,
        *,
        object_kind: ObjectKind,
        object_schema_version: str,
        payload: JsonValue,
        payload_codec_version: str | None = None,
        created_at: datetime | None = None,
    ) -> ObjectEnvelope:
        """Publish one verified object and return its detached envelope."""

        return await to_thread.run_sync(
            partial(
                self._publish,
                object_kind=object_kind,
                object_schema_version=object_schema_version,
                payload=payload,
                payload_codec_version=self._resolve_codec(object_kind, payload_codec_version),
                created_at=created_at,
            )
        )

    async def read(self, reference: ObjectRef) -> ObjectEnvelope:
        """Read and verify one exact object reference."""

        envelope, _ = await to_thread.run_sync(self._read_ref, reference)
        return envelope

    async def publish_model(
        self,
        *,
        object_kind: ObjectKind,
        value: BaseModel,
        object_schema_version: str = "1",
        payload_codec_version: str | None = None,
    ) -> ObjectEnvelope:
        """Validate and publish one typed immutable payload."""

        return await to_thread.run_sync(
            partial(
                self.publish_model_sync,
                object_kind=object_kind,
                value=value,
                object_schema_version=object_schema_version,
                payload_codec_version=payload_codec_version,
            )
        )

    def publish_model_sync(
        self,
        *,
        object_kind: ObjectKind,
        value: BaseModel,
        object_schema_version: str = "1",
        payload_codec_version: str | None = None,
        bounded_display_value: bool = False,
    ) -> ObjectEnvelope:
        """Publish inside an existing storage worker without another thread hop."""
        payload = value.model_dump(mode="json")
        return self._publish(
            object_kind=object_kind,
            object_schema_version=object_schema_version,
            payload=payload,
            payload_codec_version=self._resolve_codec(object_kind, payload_codec_version),
            created_at=None,
            trusted_payload=True,
            bounded_display_value=bounded_display_value,
        )

    @staticmethod
    def _resolve_codec(object_kind: ObjectKind, payload_codec_version: str | None) -> str:
        if payload_codec_version is not None:
            return payload_codec_version
        if object_kind in {
            ObjectKind.thread_initial_state,
            ObjectKind.continuation,
            ObjectKind.continuation_state,
            ObjectKind.continuation_display,
            ObjectKind.display_directory,
            ObjectKind.display_page,
            ObjectKind.display_content,
            ObjectKind.child_checkpoint,
        }:
            return "2"
        return "1"

    async def read_model(
        self,
        reference: ObjectRef,
        model_type: type[_ObjectModelT],
        *,
        context: dict[str, object] | None = None,
    ) -> _ObjectModelT:
        """Read an exact object and validate its typed payload contract."""

        return await to_thread.run_sync(self._read_model, reference, model_type, context)

    def _read_model(
        self, reference: ObjectRef, model_type: type[_ObjectModelT], context: dict[str, object] | None
    ) -> _ObjectModelT:
        envelope, serialized = self._read_ref(reference)
        codec = envelope.payload_codec_version
        try:
            # Large objects use streaming canonical verification. Bounded reads
            # can reuse the canonical bytes already used in both verification steps.
            if serialized is None:
                serialized = _PAYLOAD_ADAPTER.dump_json(envelope.payload)
            del envelope
            # Snapshots outlive their writer's schema. Retain unknown fields as
            # opaque data, including configuration extras used in content digests.
            return model_type.model_validate_json(serialized, strict=True, extra="allow", context=context)
        except (TypeError, ValueError) as exc:
            details: dict[str, object] = {
                "object_kind": reference.object_kind.value,
                "object_schema_version": reference.object_schema_version,
                "object_digest": reference.logical_digest,
                "payload_codec_version": codec,
                "payload_model": model_type.__name__,
            }
            if isinstance(exc, ValidationError):
                details.update(_validation_diagnostics(exc, model_type))
            else:
                details["validation_error_type"] = type(exc).__name__
            _LOGGER.warning("Immutable object payload is incompatible", extra=details)
            raise ObjectIntegrityError(
                "Immutable object payload does not match its expected contract.",
                code="object_payload_incompatible",
                details=details,
            ) from exc

    async def read_unverified_projection(self, reference: ObjectRef, model_type: type[_ObjectModelT]) -> _ObjectModelT:
        """Decode selected envelope fields for filtering, never as deletion or recovery authority.

        Size and frame checks still apply. Callers must use a verified read before
        acting on a match; ignored fields, canonical encoding and identity are not checked.
        """
        return await to_thread.run_sync(self._read_unverified_projection, reference, model_type)

    def _read_unverified_projection(self, reference: ObjectRef, model_type: type[_ObjectModelT]) -> _ObjectModelT:
        uncompressed = self._decompress_path(self._path_for(reference))
        try:
            return model_type.model_validate_json(uncompressed, strict=True, extra="ignore")
        except ValueError as exc:
            raise ObjectIntegrityError(
                "Immutable object projection is malformed or incompatible.", code="object_payload_incompatible"
            ) from exc

    async def older_than(self, reference: ObjectRef, cutoff: float) -> bool:
        def old_enough() -> bool:
            try:
                return self._path_for(reference).stat().st_mtime < cutoff
            except FileNotFoundError:
                return False

        return await to_thread.run_sync(old_enough)

    async def remove(self, reference: ObjectRef, *, mtime_before: float | None = None) -> bool:
        """Remove a released object, optionally checking orphan age immediately before unlink."""

        def remove() -> bool:
            path = self._path_for(reference)
            if mtime_before is None:
                if not _unlink_with_retry(path):
                    return False
            else:
                try:
                    if path.stat().st_mtime >= mtime_before:
                        return False
                    path.unlink()
                except FileNotFoundError:
                    return False
            with self._count_lock:
                self._count_delta -= 1
            return True

        return await to_thread.run_sync(remove)

    def remove_gc_batch(
        self, references: tuple[tuple[ObjectRef, int], ...], cutoff: float, helper: ThreadPoolExecutor
    ) -> int | None:
        """Join both unlink lanes before releasing the old-object reuse lock."""
        try:
            with FileLock(self._gc_lock, timeout=0):
                kind = references[0][0].object_kind
                # Keep family transitions and newest-first display chains ordered.
                if len(references) < 2 or kind != references[-1][0].object_kind or kind is ObjectKind.display_segment:
                    return self._unlink_gc_files(references, cutoff)
                partner = helper.submit(self._unlink_gc_files, references[::2], cutoff)
                try:
                    removed = self._unlink_gc_files(references[1::2], cutoff)
                finally:
                    other = partner.result()
                return removed + other
        except Timeout:
            return None

    def _unlink_gc_files(self, references: tuple[tuple[ObjectRef, int], ...], cutoff: float) -> int:
        removed = 0
        try:
            for ref, stamp in references:
                path = self._path_for(ref)
                try:
                    stat = path.stat(follow_symlinks=False)
                    if not S_ISREG(stat.st_mode) or stat.st_mtime_ns != stamp or stat.st_mtime >= cutoff:
                        continue
                    path.unlink()
                except FileNotFoundError:
                    continue
                except PermissionError as exc:
                    if getattr(exc, "winerror", None) in (5, 32):
                        continue
                    raise
                removed += 1
        finally:
            with self._count_lock:
                self._count_delta -= removed
        return removed

    async def references(self, kind: ObjectKind | None = None) -> tuple[ObjectRef, ...]:
        """List object files currently present in the local store."""

        return await to_thread.run_sync(self._references, kind)

    def _references(self, selected: ObjectKind | None = None) -> tuple[ObjectRef, ...]:
        references: list[ObjectRef] = []
        for path in self._layout.objects.glob(f"{selected.value if selected else '*'}/*/*/*.json.zst"):
            try:
                kind, version, prefix, filename = path.relative_to(self._layout.objects).parts
                reference = ObjectRef(
                    object_kind=ObjectKind(kind),
                    object_schema_version=version,
                    logical_digest=filename.removesuffix(".json.zst"),
                )
            except ValueError:
                continue
            if prefix == reference.logical_digest[:2] and self._path_for(reference) == path:
                references.append(reference)
        return tuple(references)

    def reference_entries(self, kind: ObjectKind) -> Generator[ObjectRef | None]:
        """Yield one item per entry, with bounded read-ahead at each directory level."""

        def scan(path: Path, parents: tuple[str, ...]) -> Generator[ObjectRef | None]:
            try:
                iterator = os.scandir(path)
            except FileNotFoundError:
                return
            with iterator:
                entries = tuple(islice(iterator, _REFERENCE_READ_AHEAD + 1))
                if len(entries) <= _REFERENCE_READ_AHEAD:
                    # The iterator reached EOF; don't keep a directory open over the next maintenance interval.
                    iterator.close()
                yield from visit(chain(entries, iterator), parents)

        def visit(entries: Iterator[os.DirEntry[str]], parents: tuple[str, ...]) -> Generator[ObjectRef | None]:
            for entry in entries:
                if len(parents) < 2:
                    yield None
                    if entry.is_dir(follow_symlinks=False):
                        yield from scan(Path(entry.path), (*parents, entry.name))
                    continue
                version, prefix = parents
                name = entry.name
                if not name.startswith(prefix) or not name.endswith(".json.zst"):
                    yield None
                    continue
                try:
                    reference = ObjectRef(
                        object_kind=kind,
                        object_schema_version=version,
                        logical_digest=name.removesuffix(".json.zst"),
                    )
                except ValueError:
                    yield None
                else:
                    yield reference if self._path_for(reference) == Path(entry.path) else None

        yield from scan(self._layout.objects / kind.value, ())

    def old_file_stamps(self, kind: ObjectKind, cutoff: float) -> Iterator[tuple[bytes, int]]:
        """Scan only regular, canonically named v1 files in the collector's family."""
        base = self._layout.objects / kind.value
        with suppress(FileNotFoundError):
            version = base / _SUPPORTED_OBJECT_SCHEMA_VERSION
            if not S_ISDIR(base.lstat().st_mode) or not S_ISDIR(version.lstat().st_mode):
                return
            with os.scandir(version) as prefixes:
                for prefix in prefixes:
                    if len(prefix.name) != 2 or not prefix.is_dir(follow_symlinks=False):
                        continue
                    with suppress(FileNotFoundError), os.scandir(prefix.path) as files:
                        for entry in files:
                            if not entry.name.startswith(prefix.name) or not _GC_FILENAME.fullmatch(entry.name):
                                continue
                            with suppress(FileNotFoundError):
                                info = entry.stat(follow_symlinks=False)
                                if S_ISREG(info.st_mode) and info.st_mtime < cutoff:
                                    yield bytes.fromhex(entry.name[:64]), info.st_mtime_ns

    async def count(self) -> int:
        """Count valid object files without instantiating Pydantic models per file."""

        return await to_thread.run_sync(self._count)

    def _count(self) -> int:
        root = self._layout.objects
        if not root.is_dir():
            return 0
        valid_kinds = {item.value for item in ObjectKind}
        total = 0
        try:
            with os.scandir(root) as kinds:
                for kind_entry in kinds:
                    if kind_entry.name not in valid_kinds or not kind_entry.is_dir(follow_symlinks=False):
                        continue
                    with os.scandir(kind_entry.path) as versions:
                        for ver_entry in versions:
                            if ver_entry.name != _SUPPORTED_OBJECT_SCHEMA_VERSION or not ver_entry.is_dir(
                                follow_symlinks=False
                            ):
                                continue
                            with os.scandir(ver_entry.path) as prefixes:
                                for prefix_entry in prefixes:
                                    prefix = prefix_entry.name
                                    if len(prefix) != 2 or not prefix_entry.is_dir(follow_symlinks=False):
                                        continue
                                    with os.scandir(prefix_entry.path) as files:
                                        for file_entry in files:
                                            name = file_entry.name
                                            if (
                                                len(name) == 73
                                                and name.endswith(".json.zst")
                                                and name.startswith(prefix)
                                            ):
                                                total += 1
        except FileNotFoundError:
            return total
        return total

    def _publish(
        self,
        *,
        object_kind: ObjectKind,
        object_schema_version: str,
        payload: JsonValue,
        payload_codec_version: str,
        created_at: datetime | None,
        trusted_payload: bool = False,
        bounded_display_value: bool = False,
    ) -> ObjectEnvelope:
        try:
            envelope = ObjectEnvelope(
                object_kind=object_kind,
                object_schema_version=object_schema_version,
                logical_digest="0" * 64,
                created_at=created_at or datetime.now(UTC),
                producer_release=self._producer_release,
                payload_codec_version=payload_codec_version,
                payload=None if trusted_payload else payload,
            )
            if trusted_payload:
                object.__setattr__(envelope, "payload", payload)
        except ValidationError as exc:
            raise StoreIntegrityError(
                "Immutable object envelope input is invalid.",
                code="object_payload_invalid",
                details={"object_kind": object_kind.value},
            ) from exc
        # Only retain blocks for this publication. Concurrent writers never wait
        # for memory, and the existing streaming path handles overflow.
        checkpoint = object_kind in {
            ObjectKind.continuation_state,
            ObjectKind.continuation_display,
            ObjectKind.display_content,
        }
        if trusted_payload and (
            object_kind in {ObjectKind.display_directory, ObjectKind.display_page} or bounded_display_value
        ):
            encoded = _canonical_json(payload, sort_keys=payload_codec_version == "1")
            return self._publish_envelope(envelope, encoded=encoded)
        if checkpoint and _CHECKPOINT_REPLAY_SLOTS.acquire(blocking=False):
            replay: list[bytes] = []
            try:
                return self._publish_envelope(envelope, replay=replay)
            finally:
                replay.clear()
                _CHECKPOINT_REPLAY_SLOTS.release()
        return self._publish_envelope(envelope)

    def _publish_envelope(
        self, envelope: ObjectEnvelope, *, encoded: bytes | None = None, replay: list[bytes] | None = None
    ) -> ObjectEnvelope:
        header_fields = _encoded_header_fields(envelope)
        sort_payload = envelope.payload_codec_version == "1"
        identity_payload = (
            _capture_payload(_iter_canonical_json(envelope.payload, sort_keys=sort_payload), replay)
            if replay is not None
            else encoded
        )
        identity_hasher = hashlib.sha256()
        identity_len = 0
        identity = _iter_canonical_envelope(
            header_fields, envelope.payload, sort_payload=sort_payload, identity=True, encoded_payload=identity_payload
        )
        for chunk in _publication_blocks(identity):
            identity_hasher.update(chunk)
            identity_len += len(chunk)
        digest = identity_hasher.hexdigest()
        envelope = envelope.model_copy(update={"logical_digest": digest})
        header_fields["logical_digest"] = _canonical_json(digest)
        target = self._path_for(envelope.ref)
        if target.exists() and (published := self._reuse(envelope.ref, target)) is not None:
            return published
        uncompressed_len = (
            identity_len
            + len(b',"created_at":')
            + len(header_fields["created_at"])
            + len(b',"logical_digest":')
            + len(header_fields["logical_digest"])
        )
        if uncompressed_len > self._settings.max_object_bytes:
            del header_fields
            raise StoreIntegrityError(
                f"Immutable object requires {uncompressed_len} uncompressed bytes; "
                f"the configured limit is {self._settings.max_object_bytes} bytes. "
                "Increase process.max_object_bytes and restart the application before retrying.",
                code="object_too_large",
                details={
                    "object_kind": envelope.object_kind.value,
                    "actual_bytes": uncompressed_len,
                    "max_object_bytes": self._settings.max_object_bytes,
                },
            )
        stage = self._layout.staging / f"{uuid4().hex}.json.zst.tmp"
        try:
            digests = self._write_stage_stream(
                stage,
                header_fields,
                envelope.payload,
                sort_payload=sort_payload,
                uncompressed_len=uncompressed_len,
                encoded_payload=replay or encoded,
            )
            del header_fields
            if not self._verify_stage_stream(stage, expected_size=uncompressed_len, digests=digests):
                raise ObjectIntegrityError(
                    "Staged immutable object did not verify to its source envelope.",
                    code="object_staging_mismatch",
                )
            return self._publish_stage(stage, envelope)
        finally:
            # Once linked, a reader of the published object may contend with this unlink.
            _unlink_with_retry(stage)

    def _write_stage_stream(
        self,
        path: Path,
        header_fields: Mapping[str, bytes],
        payload: JsonValue,
        *,
        sort_payload: bool,
        uncompressed_len: int,
        encoded_payload: bytes | Iterable[bytes] | None = None,
    ) -> tuple[bytes, bytes]:
        full_hasher = hashlib.sha256()
        frame_hasher = hashlib.sha256()
        compressor = zstandard.ZstdCompressor(level=1, write_checksum=True).compressobj(size=uncompressed_len)
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(descriptor, "wb", closefd=True) as stream:
            parts = _iter_canonical_envelope(
                header_fields, payload, sort_payload=sort_payload, encoded_payload=encoded_payload
            )
            for chunk in _publication_blocks(parts):
                full_hasher.update(chunk)
                compressed = compressor.compress(chunk)
                frame_hasher.update(compressed)
                stream.write(compressed)
            last = compressor.flush()
            frame_hasher.update(last)
            stream.write(last)
        return full_hasher.digest(), frame_hasher.digest()

    def _verify_stage_stream(self, path: Path, *, expected_size: int, digests: tuple[bytes, bytes]) -> bool:
        try:
            compressed_size = path.stat().st_size
            if compressed_size > self._settings.max_object_bytes * 2:
                return False
            with path.open("rb") as raw:
                # The streaming reader can accept a missing checksum footer or a
                # concatenated empty frame. Compare the exact frame we produced.
                if hashlib.file_digest(raw, "sha256").digest() != digests[1]:
                    return False
                raw.seek(0)
                header = raw.read(32)
                frame = zstandard.get_frame_parameters(header)
                if not frame.has_checksum:
                    return False
                if (
                    frame.content_size not in {zstandard.CONTENTSIZE_UNKNOWN, zstandard.CONTENTSIZE_ERROR}
                    and frame.content_size != expected_size
                ):
                    return False
                raw.seek(0)
                hasher = hashlib.sha256()
                total = 0
                block_size = min(_PUBLICATION_BLOCK_BYTES, expected_size)
                with zstandard.ZstdDecompressor().stream_reader(raw, read_size=block_size, closefd=False) as reader:
                    while chunk := reader.read(block_size):
                        total += len(chunk)
                        if total > expected_size:
                            return False
                        hasher.update(chunk)
                return total == expected_size and hasher.digest() == digests[0]
        except (OSError, zstandard.ZstdError):
            return False

    def _publish_stage(self, stage: Path, envelope: ObjectEnvelope) -> ObjectEnvelope:
        reference = envelope.ref
        target = self._path_for(reference)
        target.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        for _ in range(4):
            try:
                os.link(stage, target)
            except FileExistsError:
                if (published := self._reuse(reference, target)) is not None:
                    return published
                continue
            try:
                # Start grace at publication, not at the staging write.
                os.utime(target, None)
                if os.name != "nt":
                    target.chmod(0o600)
            except FileNotFoundError:
                continue
            self.record_publications(1)
            return envelope
        raise ObjectIntegrityError("Immutable object disappeared during publication.", code="object_unreadable")

    def _reuse(self, reference: ObjectRef, target: Path) -> ObjectEnvelope | None:
        try:
            if target.stat().st_mtime < time() - OBJECT_GRACE_SECONDS / 2:
                with FileLock(self._gc_lock):
                    os.utime(target, None)
            else:
                os.utime(target, None)
            published, _ = self._read_ref(reference)
        except FileNotFoundError:
            return None
        except ObjectIntegrityError as exc:
            if exc.code == "object_unreadable" and isinstance(exc.__cause__, FileNotFoundError):
                return None
            raise
        return published

    def _read_ref(self, reference: ObjectRef) -> tuple[ObjectEnvelope, bytes | None]:
        envelope, encoded = self._read_path(self._path_for(reference))
        if envelope.ref != reference:
            raise ObjectIntegrityError(
                "Immutable object identity does not match the selected reference.",
                code="object_reference_mismatch",
                details={"logical_digest": reference.logical_digest},
            )
        return envelope, encoded

    def _decompress_path(self, path: Path) -> bytes:
        try:
            compressed_size = path.stat().st_size
            if compressed_size > self._settings.max_object_bytes * 2:
                raise ObjectIntegrityError(
                    "Compressed immutable object exceeds its storage limit.",
                    code="object_compressed_too_large",
                )
            compressed = path.read_bytes()
            frame = zstandard.get_frame_parameters(compressed)
            if not frame.has_checksum:
                raise ObjectIntegrityError(
                    "Immutable object Zstandard frame has no checksum.",
                    code="object_checksum_missing",
                )
            if (
                frame.content_size not in {zstandard.CONTENTSIZE_UNKNOWN, zstandard.CONTENTSIZE_ERROR}
                and frame.content_size > self._settings.max_object_bytes
            ):
                raise ObjectIntegrityError(
                    f"Immutable object requires {frame.content_size} uncompressed bytes; "
                    f"the configured limit is {self._settings.max_object_bytes} bytes. "
                    "Increase process.max_object_bytes and restart the application before retrying.",
                    code="object_too_large",
                    details={
                        "actual_bytes": frame.content_size,
                        "max_object_bytes": self._settings.max_object_bytes,
                    },
                )
            uncompressed = zstandard.ZstdDecompressor().decompress(
                compressed,
                max_output_size=self._settings.max_object_bytes + 1,
                allow_extra_data=False,
            )
        except ObjectIntegrityError:
            raise
        except (OSError, zstandard.ZstdError) as exc:
            raise ObjectIntegrityError(
                "Immutable object is missing, unreadable, or not a complete Zstandard frame.",
                code="object_unreadable",
            ) from exc
        if len(uncompressed) > self._settings.max_object_bytes:
            raise ObjectIntegrityError(
                f"Immutable object requires {len(uncompressed)} uncompressed bytes; "
                f"the configured limit is {self._settings.max_object_bytes} bytes. "
                "Increase process.max_object_bytes and restart the application before retrying.",
                code="object_too_large",
                details={
                    "actual_bytes": len(uncompressed),
                    "max_object_bytes": self._settings.max_object_bytes,
                },
            )
        return uncompressed

    def _read_path(self, path: Path) -> tuple[ObjectEnvelope, bytes | None]:
        uncompressed = self._decompress_path(path)
        try:
            envelope = ObjectEnvelope.model_validate_json(uncompressed, strict=True)
        except ValueError as exc:
            raise ObjectIntegrityError(
                "Immutable object envelope is malformed or incompatible.",
                code="object_envelope_invalid",
            ) from exc
        header_fields = _encoded_header_fields(envelope)
        sort_payload = envelope.payload_codec_version == "1"
        # Bounded display reads can encode once with the same canonical encoder.
        # Native and large payloads retain streaming verification.
        encoded = (
            _canonical_json(envelope.payload, sort_keys=sort_payload)
            if len(uncompressed) <= _SMALL_ENVELOPE_BYTES
            and (
                (
                    envelope.object_kind == ObjectKind.continuation
                    and isinstance(envelope.payload, dict)
                    and envelope.payload.get("schema_version") == "2"
                )
                or envelope.object_kind
                in {
                    ObjectKind.continuation_display,
                    ObjectKind.display_directory,
                    ObjectKind.display_page,
                    ObjectKind.display_content,
                    ObjectKind.display_segment,
                    ObjectKind.child_checkpoint,
                }
            )
            else None
        )
        if not _matches_canonical_envelope(
            header_fields, envelope.payload, uncompressed, sort_payload=sort_payload, encoded_payload=encoded
        ):
            raise ObjectIntegrityError(
                "Immutable object content is not in canonical form.",
                code="object_not_canonical",
            )
        del uncompressed
        identity_hasher = hashlib.sha256()
        for chunk in _iter_canonical_envelope(
            header_fields, envelope.payload, sort_payload=sort_payload, identity=True, encoded_payload=encoded
        ):
            identity_hasher.update(chunk)
        expected = identity_hasher.hexdigest()
        if expected != envelope.logical_digest:
            raise ObjectIntegrityError(
                "Immutable object logical digest does not match its content.",
                code="object_digest_mismatch",
                details={"logical_digest": envelope.logical_digest},
            )
        return envelope, encoded

    def _path_for(self, reference: ObjectRef) -> Path:
        return (
            self._layout.objects
            / reference.object_kind.value
            / reference.object_schema_version
            / reference.logical_digest[:2]
            / f"{reference.logical_digest}.json.zst"
        )


def _unlink_with_retry(path: Path) -> bool:
    for delay in (0.01, 0.02, 0.04, 0.08, 0.16):
        try:
            path.unlink()
        except FileNotFoundError:
            return False
        except PermissionError as exc:
            # A Windows reader can block deletion (32), and a concurrent delete
            # can briefly report access denied (5). POSIX permission errors are final.
            if getattr(exc, "winerror", None) not in (5, 32):
                raise
            sleep(delay)
        else:
            return True
    try:
        path.unlink()
    except FileNotFoundError:
        return False
    return True


def _encoded_header_fields(envelope: ObjectEnvelope) -> dict[str, bytes]:
    """Encode non-payload envelope metadata once; payload streams in bounded chunks."""
    return {key: _canonical_json(value) for key, value in envelope.model_dump(mode="json", exclude={"payload"}).items()}


def _iter_canonical_json(value: object, *, sort_keys: bool = True) -> Iterator[bytes | memoryview]:
    try:
        yield from iter_json_chunks(value, sort_keys=sort_keys)
    except (TypeError, ValueError) as exc:
        raise StoreIntegrityError(
            "Immutable object payload is not finite canonical JSON.", code="object_payload_invalid"
        ) from exc


def _iter_canonical_envelope(
    header_fields: Mapping[str, bytes],
    payload: JsonValue,
    *,
    sort_payload: bool,
    identity: bool = False,
    encoded_payload: bytes | Iterable[bytes] | None = None,
) -> Iterator[bytes | memoryview]:
    # Codec 2 retains payload mapping order: providers render structured tool
    # results as text, so sorting a checkpoint would change the resumed prompt.
    # Envelope keys remain sorted under both codecs.
    # Only top-level publication metadata is excluded from logical identity.
    keys = sorted((*header_fields.keys(), "payload"))
    yield b"{"
    first = True
    for key in keys:
        if identity and key in {"logical_digest", "created_at"}:
            continue
        if not first:
            yield b","
        first = False
        yield _canonical_json(key)
        yield b":"
        if key == "payload":
            if isinstance(encoded_payload, bytes):
                yield encoded_payload
            elif encoded_payload is not None:
                yield from encoded_payload
            else:
                yield from _iter_canonical_json(payload, sort_keys=sort_payload)
        else:
            yield header_fields[key]
    yield b"}"


def _capture_payload(parts: Iterator[bytes | memoryview], replay: list[bytes]) -> Iterator[bytes]:
    # Only the payload is identical between the identity and stored envelopes.
    # On overflow, finish hashing this stream and re-encode for staging as usual.
    remaining = _CHECKPOINT_REPLAY_BYTES
    blocks = _publication_blocks(parts)
    for block in blocks:
        remaining -= len(block)
        if remaining < 0:
            replay.clear()
            yield block
            yield from blocks
            return
        replay.append(block)
        yield block


def _publication_blocks(parts: Iterator[bytes | memoryview]) -> Iterator[bytes]:
    # JSON yields individual keys and punctuation. Calling the compressor for each
    # token repeatedly hands off the GIL to competing Run threads. Buffer at most
    # one block plus the last bounded fragment, regardless of checkpoint size.
    block = bytearray()
    for part in parts:
        block.extend(part)
        if len(block) >= _PUBLICATION_BLOCK_BYTES:
            yield bytes(block)
            block.clear()
    if block:
        yield bytes(block)


def _matches_canonical_envelope(
    header_fields: Mapping[str, bytes],
    payload: JsonValue,
    target: bytes,
    *,
    sort_payload: bool,
    encoded_payload: bytes | None = None,
) -> bool:
    view = memoryview(target)
    offset = 0
    total = len(view)
    for chunk in _iter_canonical_envelope(
        header_fields, payload, sort_payload=sort_payload, encoded_payload=encoded_payload
    ):
        end = offset + len(chunk)
        if end > total or view[offset:end] != chunk:
            return False
        offset = end
    return offset == total


def _canonical_json(value: object, *, sort_keys: bool = True) -> bytes:
    try:
        return json.dumps(
            value,
            ensure_ascii=False,
            allow_nan=False,
            sort_keys=sort_keys,
            separators=(",", ":"),
        ).encode("utf-8")
    except (TypeError, ValueError) as exc:
        raise StoreIntegrityError(
            "Immutable object payload is not finite canonical JSON.",
            code="object_payload_invalid",
        ) from exc


__all__ = [
    "ImmutableObjectStore",
    "ObjectEnvelope",
    "ObjectKind",
    "ObjectRef",
]
