"""Root checkpoint decoding, forward-only publication and owned-payload retention."""

from __future__ import annotations

import json
from collections import OrderedDict
from typing import Annotated, Any, Literal
from uuid import uuid4

from a13n_harness import HarnessState
from anyio import to_thread
from pydantic import Field, RootModel, model_serializer, model_validator

from a13n_harness_ui.display_history import _STATE_KEY, detach_display_history
from a13n_harness_ui.errors import ObjectIntegrityError

from .contracts import Continuation, ContinuationMetadata, ReferencedContinuation, StoredContinuation, StoredContract
from .display import DisplayArchive, display_counts, index_inputs, migrate_display
from .display_directory import DIRECTORY_TURNS, DirectoryRef, DisplayDirectory, append_directory
from .display_pages import DisplayPageRef, DisplaySpan, DisplayTail, read_page, read_span, read_value, write_tail
from .objects import ImmutableObjectStore, ObjectKind, ObjectRef


class ContinuationPayload(
    RootModel[Annotated[StoredContinuation | ReferencedContinuation, Field(discriminator="schema_version")]]
):
    """Decode either released inline state or the referenced manifest."""


class ContinuationState(StoredContract):
    schema_version: Literal["1"] = "1"
    checkpoint_id: str
    harness_state: HarnessState

    @model_serializer(mode="plain")
    def _serialize(self) -> dict[str, Any]:
        state = self.harness_state
        if (
            type(state) is not HarnessState
            or not isinstance(state.message_history_json, bytes)
            or not isinstance(state.environment_states_json, bytes)
        ):
            state_payload = state.model_dump(mode="json")
        else:
            state_payload = state.model_dump(mode="json", exclude={"message_history", "environment_states"})
            state_payload["message_history"] = json.loads(state.message_history_json)
            state_payload["environment_states"] = json.loads(state.environment_states_json)
        return {
            **(self.model_extra or {}),
            "schema_version": self.schema_version,
            "checkpoint_id": self.checkpoint_id,
            "harness_state": state_payload,
        }


class ContinuationDisplay(StoredContract):
    schema_version: Literal["1"] = "1"
    checkpoint_id: str
    archive: DisplayArchive
    recent_prefix: str | None = None
    sealed_prefixes: dict[str, int] = Field(default_factory=dict)


class ContinuationDisplayV2(StoredContract):
    schema_version: Literal["2"] = "2"
    checkpoint_id: str
    seals: tuple[DisplaySpan, ...] = ()
    tail: DisplayTail
    next_ordinal: int = Field(ge=1)
    sealed_prefixes: dict[str, int] = Field(default_factory=dict)

    @property
    def entry_offset(self) -> int:
        return sum(s.entry_count for s in self.seals)

    @property
    def turn_offset(self) -> int:
        return sum(s.turn_count for s in self.seals)

    def view(self, objects: ImmutableObjectStore) -> DisplayDirectory:
        return DisplayDirectory(objects, (), (*self.seals, self.tail))

    def pages(self) -> tuple[DisplayPageRef, ...]:
        return (*[page for span in self.seals for page in span.chunks], *self.tail.chunks)

    def dependencies(self) -> tuple[ObjectRef, ...]:
        pages = tuple(page.ref for page in self.pages())
        return pages if self.tail.parser_ref is None else (*pages, self.tail.parser_ref)

    @model_validator(mode="after")
    def validate_directory(self) -> ContinuationDisplayV2:
        ordinal = 1
        for page in self.pages():
            if page.first_ordinal != ordinal:
                raise ValueError("Non-contiguous display page directory")
            ordinal = page.last_ordinal + 1
        if any(not span.chunks for span in self.seals) or self.next_ordinal != ordinal:
            raise ValueError("Inconsistent display cut")
        return self


class ContinuationDisplayV3(StoredContract):
    schema_version: Literal["3"] = "3"
    checkpoint_id: str
    directory: tuple[DirectoryRef, ...]
    entry_offset: int = Field(ge=0)
    turn_offset: int = Field(ge=0)
    anchor: str | None
    tail: DisplayTail
    tail_directory: tuple[DirectoryRef, ...] = ()
    next_ordinal: int = Field(ge=1)
    sealed_prefixes: dict[str, int] = Field(default_factory=dict)

    def view(self, objects: ImmutableObjectStore) -> DisplayDirectory:
        return DisplayDirectory(
            objects, self.directory + self.tail_directory, (self.tail,), row=self.entry_offset, turn=self.turn_offset
        )

    async def expanded_tail(self, objects: ImmutableObjectStore) -> ContinuationDisplayV3:
        if not self.tail_directory:
            return self
        span = await anext(DisplayDirectory(objects, self.tail_directory).seals())
        tail = self.tail.model_copy(
            update={
                "chunks": span.chunks,
                "turns": span.turns,
                "input_keys": span.input_keys,
                "input_ordinals": span.input_ordinals,
            }
        )
        return self.model_copy(update={"tail": tail, "tail_directory": ()})

    def dependencies(self) -> tuple[ObjectRef, ...]:
        refs = tuple(b.ref for b in self.directory + self.tail_directory) + tuple(c.ref for c in self.tail.chunks)
        return refs if self.tail.parser_ref is None else (*refs, self.tail.parser_ref)

    @model_validator(mode="after")
    def validate_directory(self) -> ContinuationDisplayV3:
        ordinal = 1
        if self.tail_directory and (self.tail.chunks or self.tail.turns):
            raise ValueError("Duplicate tail directory")
        for block in (*self.directory, *self.tail_directory, *self.tail.chunks):
            if block.last_ordinal:
                if block.first_ordinal != ordinal or block.last_ordinal < ordinal:
                    raise ValueError("Non-contiguous display directory")
                ordinal = block.last_ordinal + 1
        if self.next_ordinal != ordinal:
            raise ValueError("Inconsistent display cut")
        return self


PagedDisplay = ContinuationDisplayV2 | ContinuationDisplayV3


class DisplayPayload(RootModel[Annotated[ContinuationDisplay | PagedDisplay, Field(discriminator="schema_version")]]):
    pass


async def read_display_payload(
    objects: ImmutableObjectStore, stored: ReferencedContinuation
) -> ContinuationDisplay | PagedDisplay | None:
    if stored.display is None:
        return None
    if stored.display.object_kind != ObjectKind.continuation_display:
        raise ObjectIntegrityError("Invalid checkpoint display reference.", code="object_payload_incompatible")
    display = (await objects.read_model(stored.display, DisplayPayload)).root
    _check_owner(stored.checkpoint_id, display.checkpoint_id)
    return display


async def restore_archive(objects: ImmutableObjectStore, display: PagedDisplay) -> DisplayArchive:
    if isinstance(display, ContinuationDisplayV3):
        display = await display.expanded_tail(objects)
    return DisplayArchive(
        directory=display.directory if isinstance(display, ContinuationDisplayV3) else (),
        directory_anchor=display.anchor if isinstance(display, ContinuationDisplayV3) else None,
        seals=display.seals if isinstance(display, ContinuationDisplayV2) else (),
        tail=await read_span(objects, display.tail),
        entry_offset=display.entry_offset,
        turn_offset=display.turn_offset,
        sealed_prefixes=display.sealed_prefixes,
    )


async def _publish_display(
    objects: ImmutableObjectStore, archive: DisplayArchive, tail: DisplayTail, checkpoint_id: str
) -> tuple[ObjectRef, ContinuationDisplayV3]:
    archive = await archive.packed(objects)
    next_ordinal = tail.chunks[-1].last_ordinal + 1 if tail.chunks else archive.next_ordinal
    tail_directory = ()
    if len(tail.turns) > DIRECTORY_TURNS or len(tail.chunks) > 128 or len(tail.model_dump_json().encode()) > 64 * 1024:
        tail_directory = await append_directory(objects, (), (tail,), archive.entry_offset, archive.turn_offset)
        tail = tail.model_copy(update={"chunks": (), "turns": (), "input_keys": (), "input_ordinals": ()})
    payload = ContinuationDisplayV3(
        checkpoint_id=checkpoint_id,
        directory=archive.directory,
        anchor=archive.anchor,
        entry_offset=archive.entry_offset,
        turn_offset=archive.turn_offset,
        tail=tail,
        tail_directory=tail_directory,
        next_ordinal=next_ordinal,
        sealed_prefixes=archive.sealed_prefixes,
    )
    ref = (await objects.publish_model(object_kind=ObjectKind.continuation_display, value=payload)).ref
    return ref, payload


async def upgrade_display(
    objects: ImmutableObjectStore, display: ContinuationDisplayV2, checkpoint_id: str
) -> tuple[ObjectRef, ContinuationDisplayV3]:
    """Reuse v2 body pages, recovering missing tail counts before indexing row ranges."""
    from a13n_harness_ui.display_history import DisplayHistory

    tail = display.tail
    if tail.chunks and not tail.entry_count:
        # Early v2 writers counted seals but left tail counts at their defaults.
        entries, turns = await to_thread.run_sync(display_counts, await read_span(objects, tail))
        tail = tail.model_copy(update={"entry_count": entries, "turn_count": turns})
    archive = DisplayArchive(
        tail=DisplayHistory(),
        seals=display.seals,
        entry_offset=display.entry_offset,
        turn_offset=display.turn_offset,
        sealed_prefixes=display.sealed_prefixes,
    )
    return await _publish_display(objects, archive, tail, checkpoint_id)


async def write_display_payload(
    objects: ImmutableObjectStore, archive: DisplayArchive, *, checkpoint_id: str
) -> tuple[ObjectRef, ContinuationDisplayV3]:
    archive = await migrate_display(objects, archive)
    tail = await write_tail(
        objects,
        archive.tail,
        first_ordinal=archive.next_ordinal,
        anchor=archive.anchor,
        row_offset=archive.entry_offset,
    )
    tail = await to_thread.run_sync(index_inputs, archive.tail, tail)
    return await _publish_display(objects, archive, tail, checkpoint_id)


def _metadata(value: ContinuationMetadata) -> dict[str, Any]:
    # Transfer typed metadata without serializing native state or display. Opaque
    # additions survive upgrades, but retired representation fields do not.
    reserved = {
        "schema_version",
        "checkpoint_id",
        "harness_state",
        "native_state",
        "display",
        "display_loaded",
        "conversation_json",
    }
    return {
        **{key: item for key, item in (value.model_extra or {}).items() if key not in reserved},
        **{name: getattr(value, name) for name in ContinuationMetadata.model_fields},
    }


async def read_continuation(
    objects: ImmutableObjectStore,
    reference: ObjectRef,
    *,
    include_display: bool = False,
    sidecar: ObjectRef | None = None,
    verify_sidecar: bool = False,
) -> Continuation:
    """Resolve an exact checkpoint; callers protect replaceable heads with the Thread lock."""
    stored = (await objects.read_model(reference, ContinuationPayload)).root
    if isinstance(stored, StoredContinuation):
        state, display = await to_thread.run_sync(detach_display_history, stored.harness_state)
        archive = DisplayArchive(tail=display) if display is not None and include_display else None
    else:
        native = await objects.read_model(stored.native_state, ContinuationState)
        _check_owner(stored.checkpoint_id, native.checkpoint_id)
        state = native.harness_state
        archive = None
        if include_display and sidecar is None:
            display = await read_display_payload(objects, stored)
            if isinstance(display, PagedDisplay):
                archive = await restore_archive(objects, display)
            elif isinstance(display, ContinuationDisplay):
                archive = display.archive.model_copy(update={"sealed_prefixes": display.sealed_prefixes})
    if include_display and sidecar is not None:
        sidecar_display = await read_sidecar(objects, reference, sidecar)
        if verify_sidecar:
            # Durable checkpoints can only adopt a complete disposable prefix.
            # restore_archive already verifies and hydrates the entire tail.
            verified = set()
            view = (
                DisplayDirectory(objects, sidecar_display.directory)
                if isinstance(sidecar_display, ContinuationDisplayV3)
                else DisplayDirectory(objects, (), sidecar_display.seals)
            )
            # A body page can cover turns in the next directory page. Verify
            # metadata-only fragments too, even when they own no body pages.
            async for span in view.cuts():
                for pointer in span.chunks:
                    page = await read_page(objects, pointer)
                    for fields in page.fields.values():
                        for edge in fields:
                            key = (edge.ref, edge.purpose)
                            if key not in verified:
                                await read_value(objects, edge)
                                verified.add(key)
        archive = await restore_archive(objects, sidecar_display)
    return Continuation.model_validate(
        {**_metadata(stored), "harness_state": state, "display": archive, "display_loaded": include_display},
        extra="allow",
    )


def _check_owner(expected: str, actual: str) -> None:
    if actual != expected:
        raise ObjectIntegrityError(
            "Checkpoint payload belongs to another checkpoint.", code="object_payload_incompatible"
        )


_RECENT_MANIFEST_REFS: OrderedDict[ObjectRef, tuple[ObjectRef, ObjectRef | None]] = OrderedDict()
_MAX_CACHED_MANIFESTS = 512


async def read_sidecar(objects: ImmutableObjectStore, source: ObjectRef, sidecar: ObjectRef) -> PagedDisplay:
    payload = (await objects.read_model(sidecar, DisplayPayload)).root
    if not isinstance(payload, PagedDisplay):
        raise ObjectIntegrityError("Invalid sidecar display.", code="object_payload_incompatible")
    _check_owner(source.logical_digest, payload.checkpoint_id)
    return payload


async def publish_continuation(objects: ImmutableObjectStore, value: Continuation) -> ObjectRef:
    """Publish owned state and display before the manifest; selection remains the caller's CAS."""
    if not value.display_loaded:
        raise ValueError("Load display before publishing a continuation")
    entries_raw = value.harness_state.agent_context_state.entries_json
    if not isinstance(entries_raw, bytes) or _STATE_KEY.encode() in entries_raw or bool(value.harness_state.refs):
        state, legacy_display = await to_thread.run_sync(detach_display_history, value.harness_state)
    else:
        state, legacy_display = value.harness_state, None
    archive = value.display
    if archive is None and legacy_display is not None:
        archive = DisplayArchive(tail=legacy_display)
    checkpoint_id = uuid4().hex
    native = await objects.publish_model(
        object_kind=ObjectKind.continuation_state,
        value=ContinuationState(checkpoint_id=checkpoint_id, harness_state=state),
    )
    display_ref = None
    if archive is not None:
        display_ref, _ = await write_display_payload(objects, archive, checkpoint_id=checkpoint_id)
    manifest = ReferencedContinuation.model_validate(
        {
            **_metadata(value),
            "checkpoint_id": checkpoint_id,
            "native_state": native.ref,
            "display": display_ref,
        },
        extra="allow",
    )
    manifest_ref = (await objects.publish_model(object_kind=ObjectKind.continuation, value=manifest)).ref
    _RECENT_MANIFEST_REFS[manifest_ref] = (native.ref, display_ref)
    if len(_RECENT_MANIFEST_REFS) > _MAX_CACHED_MANIFESTS:
        _RECENT_MANIFEST_REFS.popitem(last=False)
    return manifest_ref


async def remove_continuation(objects: ImmutableObjectStore, reference: ObjectRef) -> None:
    """Release a superseded checkpoint under its Thread lock, never shared prefix segments."""
    cached = _RECENT_MANIFEST_REFS.pop(reference, None)
    if cached is not None:
        native_ref, display_ref = cached
        await objects.remove(reference)
        await objects.remove(native_ref)
        if display_ref is not None:
            await objects.remove(display_ref)
        return
    stored = (await objects.read_model(reference, ContinuationPayload)).root
    await objects.remove(reference)
    if isinstance(stored, ReferencedContinuation):
        await objects.remove(stored.native_state)
        if stored.display is not None:
            await objects.remove(stored.display)
