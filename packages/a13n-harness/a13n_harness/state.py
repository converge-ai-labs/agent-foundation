"""Portable message and Capability continuation state."""

from __future__ import annotations

import asyncio
from abc import ABC, abstractmethod
from collections.abc import Callable, Mapping, Sequence
from functools import lru_cache
from typing import Annotated, Any, Literal, cast
from uuid import uuid4

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    GetCoreSchemaHandler,
    GetPydanticSchema,
    JsonValue,
    RootModel,
    TypeAdapter,
    computed_field,
    create_model,
    field_validator,
)
from pydantic_ai.messages import ModelMessage, ModelMessagesTypeAdapter
from pydantic_core import CoreSchema, core_schema

from a13n_harness._json import dump_json_bytes
from a13n_harness.environment.models import EnvironmentState
from a13n_harness.errors import StateError

_JSON_VALUE_ADAPTER = TypeAdapter(JsonValue)
_ENVIRONMENT_STATES_ADAPTER = TypeAdapter(dict[str, EnvironmentState])
_EMPTY_MESSAGES_JSON = ModelMessagesTypeAdapter.dump_json([])


def _new_thread_id() -> str:
    return f"thread_{uuid4().hex}"


def encode_messages(messages: Any) -> bytes:
    """Validate and encode a detached canonical Pydantic AI message sequence."""
    validated = ModelMessagesTypeAdapter.validate_python(messages)
    return ModelMessagesTypeAdapter.dump_json(validated)


def decode_messages(value: bytes) -> tuple[ModelMessage, ...]:
    """Decode a fresh message sequence from canonical bytes."""
    return tuple(ModelMessagesTypeAdapter.validate_json(value))


def clone_messages(messages: Any) -> tuple[ModelMessage, ...]:
    """Return a message sequence with no mutable aliases to the input."""
    return decode_messages(encode_messages(messages))


class CapabilityState(BaseModel):
    """Versioned JSON state owned by one stable Capability ID."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    version: str = Field(min_length=1)
    data_json: bytes | JsonValue = Field(alias="data", exclude=True, repr=False)

    @field_validator("data_json", mode="before")
    @classmethod
    def _encode_data(cls, value: Any) -> bytes:
        validated = _JSON_VALUE_ADAPTER.validate_python(value)
        try:
            return dump_json_bytes(validated, sort_keys=True)
        except (TypeError, ValueError) as exc:
            raise ValueError("Capability state must be finite canonical JSON.") from exc

    @computed_field
    @property
    def data(self) -> JsonValue:
        """Return a detached copy of the Capability-owned JSON value."""
        return _JSON_VALUE_ADAPTER.validate_json(cast(bytes, self.data_json))


class _SelectedCapabilityState(BaseModel):
    model_config = ConfigDict(extra="ignore", validate_by_name=False)

    entry: CapabilityState | None = None


@lru_cache(maxsize=128)
def _selected_capability_model(capability_id: str) -> type[_SelectedCapabilityState]:
    return create_model(
        "SelectedCapabilityState",
        __base__=_SelectedCapabilityState,
        entry=(CapabilityState | None, Field(default=None, alias=capability_id)),
    )


_CAPABILITY_ENTRIES_ADAPTER = TypeAdapter(dict[str, CapabilityState])
_EMPTY_ENTRIES_JSON = _CAPABILITY_ENTRIES_ADAPTER.dump_json({})


type StoredKind = Literal["subagent_state", "content"]


class StoredRef(BaseModel):
    """A Host reference to bytes its state store saved; opaque to the Harness."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    key: str = Field(min_length=1, max_length=1024)
    # SHA-256 of the saved bytes, for the Host to verify on load.
    digest: str = Field(pattern=r"^[0-9a-f]{64}$")
    size: int = Field(ge=0)


class StateStore(ABC):
    """Host storage for what exported state references instead of holding: inline subagent states and large binary
    content parts. Without a store, both stay inside the state."""

    def __init__(self, *, content_threshold: int = 65536) -> None:
        # Binary content parts larger than this many bytes are saved once and referenced from the state.
        self.content_threshold = content_threshold

    @abstractmethod
    async def save(self, data: bytes, kind: StoredKind) -> StoredRef: ...

    @abstractmethod
    async def load(self, ref: StoredRef) -> bytes: ...


class AgentContextStateSnapshot(BaseModel):
    """Immutable encoded copy of all Capability namespaces."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    entries_json: bytes | dict[str, CapabilityState] = Field(
        default=_EMPTY_ENTRIES_JSON,
        alias="entries",
        exclude=True,
        repr=False,
    )

    @field_validator("entries_json", mode="before")
    @classmethod
    def _encode_entries(cls, value: Any) -> bytes:
        entries = _CAPABILITY_ENTRIES_ADAPTER.validate_python(value)
        for capability_id in entries:
            if not capability_id.strip():
                raise ValueError("Capability state IDs must not be blank.")
        return _CAPABILITY_ENTRIES_ADAPTER.dump_json(entries)

    def get(self, capability_id: str) -> CapabilityState | None:
        """Decode one detached namespace without materializing unrelated payloads."""
        selected = _selected_capability_model(capability_id)
        return selected.model_validate_json(cast(bytes, self.entries_json)).entry

    @computed_field
    @property
    def entries(self) -> dict[str, CapabilityState]:
        """Return a detached copy of every Capability namespace."""
        return _CAPABILITY_ENTRIES_ADAPTER.validate_json(cast(bytes, self.entries_json))


def _portable_message_schema(_source: Any, handler: GetCoreSchemaHandler) -> CoreSchema:
    # Build message dataclasses in their own config scope: the envelope's extra="allow"
    # would otherwise propagate to upstream parts with init=False fields.
    model_schema = handler.resolve_ref_schema(handler.generate_schema(RootModel[ModelMessage]))
    return cast(core_schema.ModelSchema, model_schema)["schema"]


_PortableMessage = Annotated[ModelMessage, GetPydanticSchema(_portable_message_schema)]


class HarnessState(BaseModel):
    """The complete portable continuation value understood by the Harness. Fields it does not know, such as those a
    later Harness adds, are kept unchanged and never read."""

    model_config = ConfigDict(frozen=True, extra="allow")

    schema_version: Literal["1"]
    thread_id: str = Field(
        pattern=r"^(?:thread-[a-f0-9]{32}|[a-z][a-z0-9]*_[a-z0-9]+)$",
        max_length=256,
    )
    message_history_json: bytes | Sequence[_PortableMessage] = Field(
        default=_EMPTY_MESSAGES_JSON,
        alias="message_history",
        exclude=True,
        repr=False,
    )
    agent_context_state: AgentContextStateSnapshot = Field(default_factory=AgentContextStateSnapshot)
    environment_states_json: bytes | Mapping[str, EnvironmentState] = Field(
        default=b"{}",
        alias="environment_states",
        exclude=True,
        repr=False,
    )
    # Every value saved through a Host state store that this state needs, including those only saved subagent states
    # reference, so the Host knows what to keep without reading them.
    refs: tuple[StoredRef, ...] = ()

    @classmethod
    def new(
        cls,
        *,
        thread_id: str | None = None,
        message_history: Sequence[ModelMessage] = (),
        agent_context_state: AgentContextStateSnapshot | None = None,
        environment_states: Mapping[str, EnvironmentState] | None = None,
    ) -> HarnessState:
        """Create the initial continuation envelope for a new Thread."""
        return cls(
            schema_version="1",
            thread_id=thread_id if thread_id is not None else _new_thread_id(),
            message_history=message_history,
            agent_context_state=(
                agent_context_state if agent_context_state is not None else AgentContextStateSnapshot()
            ),
            environment_states=environment_states or {},
        )

    @field_validator("environment_states_json", mode="before")
    @classmethod
    def _encode_environment_states(cls, value: Any) -> bytes:
        validated = _ENVIRONMENT_STATES_ADAPTER.validate_python(value)
        try:
            return _ENVIRONMENT_STATES_ADAPTER.dump_json(validated)
        except (TypeError, ValueError) as exc:
            raise ValueError("Environment states must be finite canonical JSON.") from exc

    @field_validator("message_history_json", mode="before")
    @classmethod
    def _encode_message_history(cls, value: Any) -> bytes:
        try:
            return encode_messages(value)
        except Exception as exc:
            raise ValueError("Invalid Agent message history.") from exc

    @computed_field
    @property
    def message_history(self) -> tuple[_PortableMessage, ...]:
        """Return a detached copy of the continuation history."""
        return decode_messages(cast(bytes, self.message_history_json))

    @computed_field
    @property
    def environment_states(self) -> dict[str, EnvironmentState]:
        """Return detached portable state for each stateful Environment mount."""
        return _ENVIRONMENT_STATES_ADAPTER.validate_json(cast(bytes, self.environment_states_json))

    def to_json_bytes(self) -> bytes:
        """Serialize a state using its existing history bytes, without decoding or revalidating them.

        In-process callers must preserve the message type contract. Import external JSON with
        model_validate_json(); this method does not validate unchecked internal mutations.
        Subclasses retain their standard Pydantic serializer.
        """
        if type(self) is not HarnessState:
            return self.model_dump_json().encode()
        envelope = self.model_dump_json(exclude={"message_history"}).encode()
        return b"".join((envelope[:-1], b',"message_history":', cast(bytes, self.message_history_json), b"}"))

    def _detached_copy(self, **updates: Any) -> HarnessState:
        """Share immutable encodings, but detach mutable extras and subclass fields."""
        return self.model_copy(update=updates, deep=type(self) is not HarnessState or bool(self.model_extra))

    def fork(self, *, thread_id: str | None = None) -> HarnessState:
        """Copy portable continuation data into a distinct generated or Host-selected Thread."""
        from a13n_harness.capabilities.subagents import _fork_inline_subagent_state

        selected_thread_id = thread_id if thread_id is not None else _new_thread_id()
        if selected_thread_id == self.thread_id:
            raise ValueError("fork thread_id must differ from the source Thread")
        forked = HarnessState(
            schema_version="1",
            thread_id=selected_thread_id,
            agent_context_state=_fork_inline_subagent_state(self.agent_context_state),
            refs=self.refs,
            **(self.model_extra or {}),
        )
        return forked._detached_copy(message_history_json=self.message_history_json)


class AgentContextState:
    """Run-local mutable coordinator for isolated Capability namespaces."""

    def __init__(self, snapshot: AgentContextStateSnapshot | None = None) -> None:
        self._entries = snapshot.entries if snapshot is not None else {}
        self._encoded_entries = {key: self._encode_entry(key, entry) for key, entry in self._entries.items()}
        self._snapshot: AgentContextStateSnapshot | None = snapshot or AgentContextStateSnapshot()
        # Namespaces whose owner builds their value only when this state is read or exported.
        self._deferred: dict[str, tuple[Callable[[], BaseModel], str]] = {}
        self._lock = asyncio.Lock()

    @staticmethod
    def _encode_entry(key: str, entry: CapabilityState) -> bytes:
        # Both the key and payload have already passed their public validators.
        # Reuse the immutable canonical payload instead of decoding it to encode
        # all unchanged namespaces again at every snapshot.
        return (
            dump_json_bytes(key)
            + b':{"version":'
            + dump_json_bytes(entry.version)
            + b',"data":'
            + cast(bytes, entry.data_json)
            + b"}"
        )

    async def read[T: BaseModel](
        self,
        capability_id: str,
        state_type: type[T],
        *,
        version: str,
    ) -> T | None:
        """Read and validate one Capability's state without exposing shared bytes."""
        _validate_namespace(capability_id, version)
        async with self._lock:
            self._materialize(capability_id)
            entry = self._entries.get(capability_id)
            if entry is None:
                return None
            if entry.version != version:
                raise StateError(
                    "Capability state version is not supported.",
                    code="capability_state_version_unsupported",
                    details={
                        "capability_id": capability_id,
                        "expected_version": version,
                        "actual_version": entry.version,
                    },
                )
            value = entry.data
        try:
            return state_type.model_validate(value)
        except Exception as exc:
            raise StateError(
                "Capability state payload is invalid.",
                code="capability_state_invalid",
                details={"capability_id": capability_id},
            ) from exc

    async def write(
        self,
        capability_id: str,
        value: BaseModel,
        *,
        version: str,
    ) -> None:
        """Atomically replace one Capability's state namespace."""
        _validate_namespace(capability_id, version)
        entry = CapabilityState(version=version, data=value.model_dump(mode="json"))
        async with self._lock:
            self._deferred.pop(capability_id, None)
            self._store(capability_id, entry)

    def _defer(self, capability_id: str, produce: Callable[[], BaseModel], *, version: str) -> None:
        """Replace one namespace with the value `produce` returns when this state is next read or exported.

        `produce` runs at that read, so the namespace holds the owner's value at that moment, not at this call. Repeated
        calls before the next read or export coalesce into one build. A later `write` of the namespace supersedes the
        deferral. A failing `produce` stays deferred, so every later read or export fails the same way instead of
        returning an older value.
        """
        _validate_namespace(capability_id, version)
        # Synchronous with no await: no lock holder can observe a partial update.
        if capability_id not in self._deferred:
            # Cached snapshots predate the value this namespace will hold.
            self._snapshot = None
        self._deferred[capability_id] = (produce, version)

    def _materialize(self, capability_id: str | None = None) -> None:
        """Build deferred namespaces now; callers hold the lock."""
        for key in tuple(self._deferred) if capability_id is None else (capability_id,):
            if (deferred := self._deferred.get(key)) is not None:
                produce, version = deferred
                self._store(key, CapabilityState(version=version, data=produce().model_dump(mode="json")))
                del self._deferred[key]

    def _store(self, capability_id: str, entry: CapabilityState) -> None:
        if self._entries.get(capability_id) != entry:
            self._entries[capability_id] = entry
            self._encoded_entries[capability_id] = self._encode_entry(capability_id, entry)
            self._snapshot = None

    async def snapshot(self) -> AgentContextStateSnapshot:
        """Return a detached snapshot suitable for a HarnessState envelope."""
        async with self._lock:
            self._materialize()
            if self._snapshot is None:
                encoded = b"{" + b",".join(self._encoded_entries.values()) + b"}"
                self._snapshot = AgentContextStateSnapshot.model_construct(entries_json=encoded)
            return self._snapshot


def _validate_namespace(capability_id: str, version: str) -> None:
    if not capability_id.strip():
        raise StateError("Capability ID must not be blank.", code="capability_state_id_invalid")
    if not version.strip():
        raise StateError(
            "Capability state version must not be blank.",
            code="capability_state_version_invalid",
            details={"capability_id": capability_id},
        )
