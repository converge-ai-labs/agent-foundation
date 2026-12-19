"""Application-private persisted MCP SDK state and its owning account."""

from mcp.shared.auth import OAuthClientInformationFull, OAuthMetadata, OAuthToken, ProtectedResourceMetadata
from pydantic import BaseModel, ConfigDict, Field

from .models import OAuthBinding


class OAuthBundle(BaseModel):
    """Private durable SDK state, committed as one unit with rotated credentials."""

    model_config = ConfigDict(extra="forbid")
    resource_url: str
    issuer: str
    metadata: OAuthMetadata
    resource_metadata: ProtectedResourceMetadata | None = None
    protocol_version: str | None = None
    client: OAuthClientInformationFull
    tokens: OAuthToken | None = None
    expires_at: float | None = None
    requested_scope: str | None = None


class OAuthAccount(BaseModel):
    model_config = ConfigDict(extra="forbid")
    binding: OAuthBinding
    owner: str
    configuration_digest: str
    credential_version: int = 0
    refresh_pending: bool = False
    bundle: OAuthBundle | None = Field(default=None, repr=False)
