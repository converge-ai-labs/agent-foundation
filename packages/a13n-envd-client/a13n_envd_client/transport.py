from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Protocol, runtime_checkable

from a13n_envd_client.eip.v1 import DataFrame


@dataclass(frozen=True, slots=True)
class ControlFrame:
    payload: bytes


EIPTransportFrame = ControlFrame | DataFrame
type TransferDirection = Literal["read", "write", "screen"]


@runtime_checkable
class HttpTransferLifecycle(Protocol):
    def register_transfer(self, session_id: str, handle: str, direction: TransferDirection) -> None: ...

    def unregister_transfer(self, session_id: str, handle: str) -> None: ...


@runtime_checkable
class ControlRequestLimit(Protocol):
    @property
    def max_request_bytes(self) -> int:
        """The current local ceiling for one encoded control request."""
        ...


class EIPTransport(Protocol):
    @property
    def max_response_bytes(self) -> int:
        """The current local ceiling for one encoded control response."""
        ...

    async def send(self, frame: EIPTransportFrame) -> None: ...

    async def receive(self) -> EIPTransportFrame: ...

    async def close(self) -> None: ...

    def set_limits(
        self,
        *,
        max_request_bytes: int,
        max_response_bytes: int,
        max_transfer_frame_bytes: int,
    ) -> None: ...
