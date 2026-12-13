"""Bounded, read-only Environment account probes."""

from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass
from typing import Literal

from a13n_harness.providers.endpoint_policy import EndpointPolicy
from httpx2 import AsyncClient
from pydantic import BaseModel

from a13n_service.infra.outbound import open_http

type ProbeStatus = Literal["succeeded", "failed", "unsupported"]

# Reserved test identity; it names neither an Environment nor a Memory namespace in use.
PROBE_NAMESPACE = "a13n-probe"


@dataclass(frozen=True, slots=True)
class ProbeResult:
    status: ProbeStatus
    # Fixed, safe text or a classified code. Never include upstream bodies or inputs.
    message: str | None = None


@dataclass(frozen=True, slots=True)
class EnvironmentProbeContext[C: BaseModel, K: BaseModel]:
    configuration: C
    credential: K | None
    endpoint: str | None
    policy: EndpointPolicy
    timeout: float
    max_bytes: int

    def open_http(self) -> AbstractAsyncContextManager[AsyncClient]:
        return open_http(self.policy, timeout=self.timeout, max_bytes=self.max_bytes)
