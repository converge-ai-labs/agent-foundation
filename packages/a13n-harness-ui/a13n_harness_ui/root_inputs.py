"""Evidence for inputs that must not follow a root operation into a later turn."""

from __future__ import annotations

import asyncio
from collections.abc import Callable, Sequence
from dataclasses import dataclass
from typing import Literal
from uuid import uuid4

from a13n_harness import HarnessState
from a13n_harness.capabilities.steering import steering_input_ids, without_input
from a13n_harness.content import request_parts
from pydantic_ai.messages import ModelMessage, ModelRequest

InputDelivery = Literal["accepted", "not_delivered", "unknown"]


@dataclass(slots=True)
class InputOffer:
    native_id: str
    completion: asyncio.Future[InputDelivery]
    offered: bool = False
    notify: bool = True

    def settle(self, delivery: InputDelivery) -> None:
        if not self.completion.done():
            self.completion.set_result(delivery)


class StrictRootInputs:
    """Process-local offers; only a selected primary request can commit them."""

    def __init__(self, accepted: Callable[[str], None]) -> None:
        self._accepted = accepted
        self._prompt_source: str | None = None
        self._prompts: dict[int, str] = {}
        self._prompt_ids: set[str] = set()
        self.steers: dict[str, InputOffer] = {}
        self.closed = False

    def prompt(self, ids: Sequence[str]) -> str:
        self._prompt_source = f"input-{uuid4().hex}"
        self._prompts = dict(enumerate(ids))
        self._prompt_ids = set(ids)
        return self._prompt_source

    def offer(self, input_id: str, *, notify: bool = True) -> InputOffer | None:
        if self.closed or input_id in self._prompt_ids or len(self.steers) >= 256:
            return None
        offer = self.steers.get(input_id)
        if offer is None:
            offer = InputOffer(f"input-{uuid4().hex}", asyncio.get_running_loop().create_future(), notify=notify)
            self.steers[input_id] = offer
            return offer
        return None

    def prepare_cut(
        self, state: HarnessState, *, primary: bool = False, messages: Sequence[ModelMessage] | None = None
    ) -> tuple[HarnessState, tuple[str, ...]]:
        """Strip pending inputs from both native history and recovery ledgers.

        At a primary boundary a native delivery ID in history is evidence of
        incorporation. At any other cut only already committed IDs may survive.
        """
        if not self.steers:
            return state, ()
        incorporated = (
            set(steering_input_ids(state.message_history if messages is None else messages)) if primary else set()
        )
        committed = []
        for input_id, offer in tuple(self.steers.items()):
            if offer.completion.done() and offer.completion.result() == "accepted":
                continue
            if offer.native_id in incorporated:
                committed.append(input_id)
            elif offer.offered:
                state = without_input(state, input_id=offer.native_id, source_id=offer.native_id)
        return state, tuple(committed)

    def commit(
        self, state: HarnessState, steers: Sequence[str], *, messages: Sequence[ModelMessage] | None = None
    ) -> None:
        if self._prompts:
            for message in state.message_history if messages is None else messages:
                if isinstance(message, ModelRequest):
                    for _, items in request_parts(message):
                        for item in items or ():
                            if item.metadata.source_id != self._prompt_source:
                                continue
                            # An image has both a caption and a binary item at the same composer index.
                            namespace = (item.metadata.model_extra or {}).get("harness_ui", {})
                            index = namespace.get("composer", {}).get("index")
                            if isinstance(index, int) and (input_id := self._prompts.pop(index, None)) is not None:
                                self._accepted(input_id)
        for input_id in steers:
            self.settle_steer(input_id, "accepted")

    def settle_steer(self, input_id: str, delivery: InputDelivery) -> None:
        offer = self.steers[input_id]
        if not offer.completion.done():
            offer.settle(delivery)
            if delivery == "accepted" and offer.notify:
                self._accepted(input_id)

    def close(self, *, uncertain: bool = False) -> None:
        self.closed = True
        for offer in self.steers.values():
            offer.settle("unknown" if uncertain and offer.offered else "not_delivered")
