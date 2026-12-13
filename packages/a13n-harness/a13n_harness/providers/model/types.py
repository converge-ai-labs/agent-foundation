"""Typed connection inputs without host resource identities or execution state."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Annotated

from pydantic import BaseModel, ConfigDict, Field, JsonValue, StringConstraints

from a13n_harness.http import forward_context_headers_default
from a13n_harness.model_affinity import SessionAffinityHeader


class ProviderConfiguration(BaseModel):
    """Shared provider inputs, including forwarding policy consumed by the embedding Host.

    The Host applies ``forward_context_headers`` when binding a Run's request context.
    Provider adapters do not resolve Run context or enforce this forwarding policy.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)
    forward_context_headers: bool = Field(
        default_factory=forward_context_headers_default,
        description="Allow the Host to forward Run request context headers to this Provider.",
    )
    base_url: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=2048)] | None = Field(
        default=None, title="Base URL", description="Leave empty to use the Provider's default endpoint."
    )
    session_affinity_header: SessionAffinityHeader | None = Field(
        default=None,
        title="Session affinity header",
        description="Optional gateway header carrying a stable UUID derived by the host from its Thread ID.",
    )

    def normalized_configuration(self) -> dict[str, JsonValue]:
        """Keep explicit forwarding choices while leaving omitted ones to the Host default."""
        values = self.model_dump(mode="json", by_alias=True, exclude_defaults=True)
        if "forward_context_headers" in self.model_fields_set:
            values["forward_context_headers"] = self.forward_context_headers
        return values

    @property
    def authentication_headers(self) -> tuple[str, ...]:
        return ()


class ValidatedProviderConfiguration(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    configuration: dict[str, object]
    endpoint: str | None


@dataclass(frozen=True, slots=True)
class ModelConnection[C: ProviderConfiguration, K: BaseModel]:
    type: str
    configuration: C
    endpoint: str | None
    credential: K | None = field(repr=False)
    extra_headers: dict[str, str] = field(default_factory=dict, repr=False)
