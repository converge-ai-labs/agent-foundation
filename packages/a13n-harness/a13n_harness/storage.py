"""A run's use of its Host state store.

Exported state references what the store saved instead of holding it: each inline subagent state once its child
ends, and large binary content parts wherever the state holds them (its messages or a Capability's state, such as
retained steering input). Only parts that round-trip unchanged through both Pydantic AI's `BinaryContent` and the
stored placeholder are eligible. A saved content part stays where it was as binary content
without data, its reference under `vendor_metadata["a13n.stored"]`, and loads again when a run restores the state:
Capability state when the run's context is created, messages before the history reaches the model. Without a
store, new child states and content stay inline and existing references stay in the export's closure.
"""

from __future__ import annotations

import base64
import hashlib
from collections.abc import Iterator, Sequence
from typing import Any

from pydantic import ConfigDict, TypeAdapter, ValidationError
from pydantic_ai.messages import BinaryContent, ModelMessage, ModelMessagesTypeAdapter

from a13n_harness.errors import StateError
from a13n_harness.state import AgentContextStateSnapshot, HarnessState, StateStore, StoredRef

STORED = "a13n.stored"
# Binary content as Pydantic AI serializes it in messages.
_BINARY_CONTENTS = TypeAdapter(list[BinaryContent], config=ConfigDict(ser_json_bytes="base64", val_json_bytes="base64"))


class RunStorage:
    def __init__(self, store: StateStore | None) -> None:
        self.store = store
        # Content this run saved or loaded, by the SHA-256 of its bytes: a part is saved once, not at every export.
        self._contents: dict[str, StoredRef] = {}

    async def save_state(self, state: HarnessState) -> StoredRef | HarnessState:
        if self.store is None:
            return state
        return await self.store.save(state.model_dump_json().encode(), "subagent_state")

    async def load_state(self, stored: StoredRef | HarnessState) -> HarnessState:
        if isinstance(stored, HarnessState):
            return stored
        return HarnessState.model_validate_json(await self._require().load(stored))

    async def export(self, state: HarnessState) -> HarnessState:
        """`state` with eligible large binary content saved and referenced, and `refs` listing every saved value
        it needs: those its retained inline children need, and its saved contents."""
        from a13n_harness.capabilities.subagents import _inline_subagent_refs

        children = _inline_subagent_refs(state.agent_context_state)
        # Public constructors canonicalize these encoded fields. Without the
        # binary discriminator there cannot be a stored or externalizable content part.
        # Unknown envelope fields still take the full generic traversal path.
        encoded = (state.message_history_json, state.agent_context_state.entries_json, state.environment_states_json)
        if not state.model_extra and all(isinstance(value, bytes) and b'"binary"' not in value for value in encoded):
            return state._detached_copy(refs=children)
        value = state.model_dump(mode="json")
        changed = False
        refs = {ref.key: ref for ref in children}
        for part in _binary_parts(value):
            ref = _reference(part)
            if ref is None and self.store is not None and len(part["data"]) > self.store.content_threshold:
                metadata = part.get("vendor_metadata")
                # A placeholder would restore {} as None or overwrite the caller's own key.
                if isinstance(metadata, dict) and (not metadata or STORED in metadata):
                    continue
                data = _content(part)
                if data is not None and len(data) > self.store.content_threshold:
                    ref = await self._save_content(data)
                    changed = True
                    part["data"] = ""
                    part["vendor_metadata"] = {**(metadata or {}), STORED: ref.model_dump()}
            if ref is not None:
                refs[ref.key] = ref
        if not changed and not state.model_extra:
            return state._detached_copy(refs=tuple(refs.values()))
        return HarnessState.model_validate({**value, "refs": [ref.model_dump() for ref in refs.values()]})

    async def resolve_messages(
        self,
        messages: Sequence[ModelMessage],
        *,
        raw_json: bytes | None = None,
    ) -> tuple[ModelMessage, ...]:
        """The messages with every saved content part loaded again."""
        if raw_json is not None and b"a13n.stored" not in raw_json:
            return tuple(messages)
        value = ModelMessagesTypeAdapter.dump_python(list(messages), mode="json")
        if not await self._resolve(value):
            return tuple(messages)
        return tuple(ModelMessagesTypeAdapter.validate_python(value))

    async def resolve_context(self, snapshot: AgentContextStateSnapshot) -> AgentContextStateSnapshot:
        """The Capability state with every saved content part loaded again."""
        if isinstance(snapshot.entries_json, bytes) and b"a13n.stored" not in snapshot.entries_json:
            return snapshot
        value = snapshot.model_dump(mode="json")
        if not await self._resolve(value):
            return snapshot
        return AgentContextStateSnapshot.model_validate(value)

    async def _resolve(self, value: Any) -> bool:
        """Load every saved content part of a JSON value in place; whether it had any."""
        stored = [(part, ref) for part in _binary_parts(value) if (ref := _reference(part)) is not None]
        for part, ref in stored:
            part["data"] = base64.urlsafe_b64encode(await self._load_content(ref)).decode()
            metadata = {key: item for key, item in part["vendor_metadata"].items() if key != STORED}
            part["vendor_metadata"] = metadata or None
        return bool(stored)

    async def _save_content(self, data: bytes) -> StoredRef:
        digest = hashlib.sha256(data).hexdigest()
        if (ref := self._contents.get(digest)) is None:
            ref = self._contents[digest] = await self._require().save(data, "content")
        return ref

    async def _load_content(self, ref: StoredRef) -> bytes:
        data = await self._require().load(ref)
        self._contents[hashlib.sha256(data).hexdigest()] = ref
        return data

    def _require(self) -> StateStore:
        if self.store is None:
            raise StateError("State references saved values but no state store is bound.", code="state_store_missing")
        return self.store


def _binary_parts(value: Any) -> Iterator[dict[str, Any]]:
    """Every object of a JSON value shaped like serialized binary content, wherever it nests."""
    pending: list[Any] = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            if item.get("kind") == "binary" and isinstance(item.get("data"), str):
                yield item
            # A lookalike can wrap real content, even at the root of the envelope.
            pending.extend(item.values())
        elif isinstance(item, list):
            pending.extend(item)


def _content(part: dict[str, Any]) -> bytes | None:
    """The bytes of a binary content part, or None for a value Pydantic AI would not write back the same."""
    try:
        contents = _BINARY_CONTENTS.validate_python([part])
    except ValidationError:
        return None
    return contents[0].data if _BINARY_CONTENTS.dump_python(contents, mode="json") == [part] else None


def _reference(part: dict[str, Any]) -> StoredRef | None:
    """The saved content an exported part references."""
    metadata = part.get("vendor_metadata")
    stored = metadata.get(STORED) if isinstance(metadata, dict) else None
    if stored is None or part["data"] or _content(part) != b"":
        return None
    return StoredRef.model_validate(stored)
