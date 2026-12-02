"""Synchronized explicit CodeAct values shared by foreground and detached calls."""

from __future__ import annotations

import asyncio
from copy import deepcopy
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from a13n_harness._json import dump_json_text
from a13n_harness.codeact.config import CodeActConfig
from a13n_harness.codeact.values import JsonLimitExceeded, bounded_json_size
from a13n_harness.state import AgentContextStateSnapshot

CODEACT_STATE_ID = "a13n.codeact"
CODEACT_STATE_VERSION = "1"
type StateKey = Annotated[str, Field(min_length=1, max_length=256)]


class CodeActStoredValues(BaseModel):
    """Portable data only; interpreter bindings and tool authority remain live."""

    model_config = ConfigDict(extra="forbid")
    values: dict[StateKey, JsonValue] = Field(default_factory=dict)


def validate_stored_values(state: CodeActStoredValues, config: CodeActConfig) -> None:
    if len(state.values) > config.max_state_entries:
        raise ValueError(f"CodeAct stored values exceed max_state_entries={config.max_state_entries}")
    try:
        bounded_json_size({"values": state.values}, config.max_state_bytes)
    except JsonLimitExceeded as exc:
        raise ValueError(f"CodeAct stored values exceed max_state_bytes={config.max_state_bytes}") from exc


class CodeActStateOwner:
    """Host-held Thread namespace; late writes never mutate exported snapshots."""

    def __init__(self) -> None:
        self._thread_id: str | None = None
        self._state = CodeActStoredValues()
        self._revision = 0
        self._lock = asyncio.Lock()

    @property
    def revision(self) -> int:
        return self._revision

    @property
    def is_empty(self) -> bool:
        return not self._state.values

    async def initialize(self, thread_id: str, state: CodeActStoredValues) -> None:
        async with self._lock:
            if self._thread_id is None:
                self._thread_id = thread_id
                self._state = state.model_copy(deep=True)
            elif self._thread_id != thread_id:
                raise ValueError("CodeAct state owner belongs to another Thread")

    async def snapshot(self) -> CodeActStoredValues:
        async with self._lock:
            return self._state.model_copy(deep=True)

    async def checkpoint_revision(self, checkpoint: AgentContextStateSnapshot) -> int | None:
        """Return the live revision only if its values equal this exact saved cut."""
        # Mutations replace _state, so the captured object is stable during worker comparison.
        revision, state = self._revision, self._state

        def matches() -> bool:
            saved = checkpoint.get(CODEACT_STATE_ID)
            return (
                saved is not None
                and saved.version == CODEACT_STATE_VERSION
                and dump_json_text(saved.data, sort_keys=True)
                == dump_json_text({"values": state.values}, sort_keys=True)
            )

        return revision if await asyncio.to_thread(matches) else None

    async def keys(self) -> list[str]:
        async with self._lock:
            return sorted(self._state.values)

    async def load(self, key: StateKey) -> JsonValue:
        async with self._lock:
            return deepcopy(self._state.values[key])

    async def store(self, key: StateKey, value: JsonValue, config: CodeActConfig) -> None:
        async with self._lock:
            values = {**self._state.values, key: value}
            candidate = self._state.model_copy(update={"values": values})
            validate_stored_values(candidate, config)
            # Existing entries stay private and unchanged. Copy only the new value,
            # after validation so rejected writes do not allocate a detached tree.
            values[key] = deepcopy(value)
            self._state = candidate
            self._revision += 1

    async def forget(self, key: StateKey) -> bool:
        async with self._lock:
            if key not in self._state.values:
                return False
            values = self._state.values.copy()
            del values[key]
            self._state = self._state.model_copy(update={"values": values})
            self._revision += 1
            return True
