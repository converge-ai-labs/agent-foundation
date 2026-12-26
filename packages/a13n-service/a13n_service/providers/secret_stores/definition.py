"""Typed contracts shared by distribution-owned secret backends."""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from ipaddress import ip_address
from types import MappingProxyType
from typing import Annotated, Any, Literal, Protocol, Self, runtime_checkable
from unicodedata import category
from urllib.parse import urlsplit

from a13n_harness.configuration import RunConfiguration
from a13n_harness.providers.endpoint_policy import EndpointPolicy
from pydantic import AfterValidator, BaseModel, ConfigDict, Field, SecretStr


def safe_path(value: str) -> str:
    if (
        not value
        or value != value.strip()
        or any(c in "\\%" or category(c) == "Cc" for c in value)
        or any(part in {"", ".", ".."} or part != part.strip() for part in value.split("/"))
    ):
        raise ValueError("Invalid secret selector or scope")
    return value


ProfileName = Annotated[str, Field(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")]
SecretPath = Annotated[str, Field(strict=True, min_length=1, max_length=2048), AfterValidator(safe_path)]
SecretVersion = (
    Annotated[int, Field(strict=True, gt=0, le=2**63 - 1)]
    | Annotated[str, Field(strict=True, max_length=256), AfterValidator(safe_path)]
)


class SecretSelector(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    key: SecretPath
    field: SecretPath | None = None
    version: SecretVersion | None = None


class SecretBackend(Protocol):
    async def resolve(self, selector: SecretSelector) -> SecretStr: ...
    async def probe(self) -> None: ...
    async def aclose(self) -> None: ...


SecretErrorCode = Literal[
    "secret_not_found",
    "secret_field_missing",
    "secret_format_invalid",
    "secret_access_denied",
    "secret_store_endpoint_denied",
    "secret_store_timeout",
    "secret_store_unavailable",
]


class SecretStoreError(Exception):
    def __init__(self, code: SecretErrorCode, *, retryable: bool = False):
        self.code = code
        self.retryable = retryable
        super().__init__(code)


def normalize_origin(value: str) -> str:
    if any(c.isspace() or category(c) == "Cc" or c in "\\%?#" for c in value):
        raise ValueError("Expected an exact HTTPS origin or an HTTP loopback origin")
    parsed = urlsplit(value)
    if parsed.path not in {"", "/"} or parsed.port == 0 or parsed.netloc.endswith(":"):
        raise ValueError("Expected an exact HTTPS origin or an HTTP loopback origin")
    normalized, host, _ = EndpointPolicy().validate_syntax(value)
    if parsed.scheme == "http" and host != "localhost":
        try:
            if ip_address(host).is_loopback:
                return normalized.rstrip("/")
        except ValueError:
            pass
        raise ValueError("HTTP secret stores require an explicitly allowed loopback origin")
    return normalized.rstrip("/")


@dataclass(frozen=True, slots=True)
class BackendContext:
    store_id: str
    store_version: int
    profile_scope: str | None
    allowed_origins: tuple[str, ...]
    organization_id: str = ""
    workspace_id: str = ""
    operation_seconds: float = 5.0

    def trusts_origin(self, origin: str, *, configured: bool = False) -> bool:
        return origin in self.allowed_origins or (configured and self.profile_scope is not None)

    def endpoint_policy(self, origin: str, *, configured: bool = False) -> EndpointPolicy:
        trusted = self.trusts_origin(origin, configured=configured)
        return EndpointPolicy(
            configuration=RunConfiguration(private_network_access="allow_local" if trusted else "deny"),
            require_https=True,
            allowed_http_origins=frozenset((origin,)) if trusted and origin.startswith("http://") else frozenset(),
        )


class SecretStoreDefinition[C: BaseModel, K: BaseModel](Protocol):
    type: str
    configuration_model: type[C]
    credential_model: type[K]
    requires_field: bool

    def validate_configuration(self, config: C, credential: K, context: BackendContext) -> None: ...
    def validate_selector(self, selector: SecretSelector) -> None: ...
    def open_backend(self, config: C, credential: K, context: BackendContext) -> SecretBackend: ...


@runtime_checkable
class ProfileScopePolicy(Protocol):
    def profile_scope(self, template: str | None, bindings: Mapping[str, str], workspace_id: str | None) -> str | None:
        """Validate profile scopes and return the native scope; a missing workspace is startup validation."""
        ...


type Definition = SecretStoreDefinition[Any, Any]
type DefinitionFactory = type[Definition]


class SecretStoreRegistry:
    def __init__(self, definitions: Iterable[Definition] = ()):
        by_type: dict[str, Definition] = {}
        for definition in definitions:
            if definition.type in by_type:
                raise ValueError(f"Duplicate secret store type: {definition.type}")
            by_type[definition.type] = definition
        self.definitions: Mapping[str, Definition] = MappingProxyType(by_type)

    @classmethod
    def from_factories(cls, factories: Iterable[DefinitionFactory]) -> Self:
        return cls(factory() for factory in factories)
