"""Root checkpoint decoding, forward-only publication and owned-payload retention."""

from __future__ import annotations

import json
from collections import OrderedDict
from typing import Annotated, Any, Literal
from uuid import uuid4

from a13n_harness import HarnessState
from anyio import to_thread
from pydantic import Field, RootModel, model_serializer

from a13n_harness_ui.display_history import _STATE_KEY, DisplayHistory, detach_display_history
from a13n_harness_ui.errors import ObjectIntegrityError

from .contracts import Continuation, ContinuationMetadata, ReferencedContinuation, StoredContinuation, StoredContract
from .display import DisplayArchive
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


def _metadata(value: ContinuationMetadata) -> dict[str, Any]:
    # Transfer typed metadata without serializing native state or display. Opaque
    # additions survive upgrades, but retired representation fields do not.
    reserved = {"schema_version", "checkpoint_id", "harness_state", "native_state", "display", "display_loaded"}
    return {
        **{key: item for key, item in (value.model_extra or {}).items() if key not in reserved},
        **{name: getattr(value, name) for name in ContinuationMetadata.model_fields},
    }


async def read_continuation(
    objects: ImmutableObjectStore, reference: ObjectRef, *, include_display: bool = False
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
        if include_display and stored.display is not None:
            display = await objects.read_model(stored.display, ContinuationDisplay)
            _check_owner(stored.checkpoint_id, display.checkpoint_id)
            archive = display.archive.model_copy(
                update={"recent_prefix": display.recent_prefix, "sealed_prefixes": display.sealed_prefixes}
            )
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


async def read_conversation_json(objects: ImmutableObjectStore, reference: ObjectRef) -> str | None:
    """Resolve the recent view, falling back to the separate display tail for old manifests."""
    from a13n_harness_ui.display_projection import optional_conversation_window

    def project(history: DisplayHistory, offset: int = 0, prefix: str | None = None) -> str | None:
        page, _, _ = optional_conversation_window(history, offset, prefix)
        return page.model_dump_json() if page is not None else None

    stored = (await objects.read_model(reference, ContinuationPayload)).root
    if isinstance(stored, ReferencedContinuation):
        if stored.conversation_json is not None or stored.display is None:
            return stored.conversation_json
        display = await objects.read_model(stored.display, ContinuationDisplay)
        _check_owner(stored.checkpoint_id, display.checkpoint_id)
        archive = display.archive
        return await to_thread.run_sync(project, archive.tail, archive.entry_offset, display.recent_prefix)

    def inline_conversation() -> str | None:
        display_history = stored.display_history
        return project(display_history) if display_history is not None else None

    return await to_thread.run_sync(inline_conversation)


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
    conversation_json = None
    if archive is not None:
        from a13n_harness_ui.display_projection import optional_conversation_window

        def project() -> str | None:
            page, _, _ = optional_conversation_window(archive.tail, archive.entry_offset, archive.recent_prefix)
            return (
                page.model_copy(update={"sealed_prefixes": archive.sealed_prefixes}).model_dump_json()
                if page is not None
                else None
            )

        conversation_json = await to_thread.run_sync(project)
        display_ref = (
            await objects.publish_model(
                object_kind=ObjectKind.continuation_display,
                value=ContinuationDisplay(
                    checkpoint_id=checkpoint_id,
                    archive=archive,
                    recent_prefix=archive.recent_prefix,
                    sealed_prefixes=archive.sealed_prefixes,
                ),
            )
        ).ref
    manifest = ReferencedContinuation.model_validate(
        {
            **_metadata(value),
            "checkpoint_id": checkpoint_id,
            "native_state": native.ref,
            "display": display_ref,
            "conversation_json": conversation_json,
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
