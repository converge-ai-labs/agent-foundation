"""Secret-free account references and application-private OAuth bundles."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, Literal

from pydantic import BaseModel, ConfigDict, Field

from a13n_harness_ui.errors import HarnessUiError

if TYPE_CHECKING:
    from mcp.shared.auth import OAuthToken


def __getattr__(name: str) -> Any:
    if name in {"OAuthAccount", "OAuthBundle"}:
        from . import _bundle

        return getattr(_bundle, name)
    raise AttributeError(name)


class OAuthError(HarnessUiError):
    """A safe, actionable authorization error; never contains upstream response bodies."""


class OAuthBinding(BaseModel):
    """Account generation captured before publication; rotation does not change it."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    binding_id: str
    generation: str


def require_scopes(tokens: OAuthToken, requested: str | None) -> None:
    """An explicit scope is a ceiling; an omitted scope inherits the request."""
    if requested is not None:
        if tokens.scope is None:
            tokens.scope = requested
        if not set(tokens.scope.split()).issubset(requested.split()):
            raise OAuthError("The provider granted unexpected scopes; reconnect.", code="mcp_oauth_scope_mismatch")


class AuthorizationTarget(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["mcp", "connector"]
    id: str = Field(min_length=1, max_length=128)


class OAuthLoginStatus(BaseModel):
    attempt_id: str
    state: Literal["connecting", "waiting", "connected", "failed", "cancelled"]
    authorization_url: str | None = None
    error: str | None = None


class AuthorizationStatus(BaseModel):
    state: Literal["disconnected", "connected", "expired", "reconnect_required"]
    login: OAuthLoginStatus | None = None
    scopes: tuple[str, ...] = ()
    expires_at: float | None = None
