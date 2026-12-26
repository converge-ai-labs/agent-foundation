"""Strict, once-per-process configuration: one section per concern, environment overrides a TOML file.

Every limit is finite and visible here. `A13N_<SECTION>__<FIELD>` overrides a field; unknown keys fail.
"""

import json
import os
import re
import tomllib
from collections.abc import Mapping
from dataclasses import replace
from functools import cached_property
from pathlib import Path, PurePosixPath
from types import MappingProxyType
from typing import Annotated, Any, Literal, cast, get_args, get_origin
from urllib.parse import urlsplit

from a13n_envd_client.transport import MIN_RESPONSE_BYTES
from a13n_harness.configuration import PrivateNetworkAccess, RunConfiguration
from a13n_harness.http import (
    FORWARD_CONTEXT_HEADERS_ENV,
    OUTBOUND_TLS_VERIFY_ENV,
    forward_context_headers_default,
    outbound_tls_verify,
)
from a13n_harness.otlp import OTLP_TRACES_MAX_REQUEST_BYTES_ENV
from a13n_harness.providers.endpoint_policy import EndpointPolicy
from a13n_harness.providers.environment.kubernetes.configuration import ClusterProfile
from a13n_logging import LogFile, LogFormat
from pydantic import (
    BaseModel,
    BeforeValidator,
    ConfigDict,
    Field,
    Secret,
    SecretStr,
    StrictBool,
    field_validator,
    model_validator,
)
from pydantic_ai.exceptions import UserError
from pydantic_ai.providers.openai_chatgpt import OpenAIChatGPTOAuthFlow

from a13n_service.infra.outbox import OutboxKind, Policy
from a13n_service.providers.browser.kubernetes import Cluster as BrowserCluster
from a13n_service.providers.collectors import Configuration as CollectorConfiguration
from a13n_service.providers.collectors import Kind as CollectorKind
from a13n_service.providers.environment.envd_release import VERSION as ENVD_VERSION
from a13n_service.providers.metrics import Endpoint as MetricsEndpoint
from a13n_service.providers.model_settings import (
    AnthropicCacheRetention,
    AutoPromptCachePolicy,
    DefaultCacheRetention,
    OpenAICacheRetention,
)
from a13n_service.providers.secret_stores.definition import ProfileName, SecretPath, normalize_origin, safe_path
from a13n_service.providers.tools.mcp_catalog import McpServers
from a13n_service.providers.traces import TraceProvider
from a13n_service.providers.traces.langfuse import Langfuse
from a13n_service.providers.traces.logfire import Logfire

ProcessRole = Literal["all", "control", "worker"]
LOOPBACK_NAMES = ("localhost", "127.0.0.1")
DEFAULT_MAX_AGENT_SKILLS = 2048


def _structured(annotation: Any) -> bool:
    """Whether a field takes a list, map or section rather than a scalar."""
    while True:
        annotation = getattr(annotation, "__value__", annotation)  # a `type` alias
        if get_origin(annotation) is not Annotated:
            break
        annotation = get_args(annotation)[0]
    origin = get_origin(annotation) or annotation
    return origin in (tuple, list, dict) or (isinstance(origin, type) and issubclass(origin, BaseModel))


class Section(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    @model_validator(mode="before")
    @classmethod
    def decode_structured(cls, values: object) -> object:
        """Environment variables carry lists, maps and sections as JSON."""
        if not isinstance(values, dict):
            return values
        fields = cls.model_fields
        return {
            name: json.loads(value)
            if isinstance(value, str) and name in fields and _structured(fields[name].annotation)
            else value
            for name, value in values.items()
        }


class Server(Section):
    host: str = "127.0.0.1"
    port: int = Field(default=8000, ge=1, le=65535)
    # The externally reachable URL: links, browser redirects such as OAuth callbacks, and the origin browser
    # requests may change state from. Its scheme decides whether cookies are `Secure`.
    public_url: str = Field(default="http://127.0.0.1:8000", max_length=2048)
    # Trusted worker-to-control address for platform MCP; defaults to the public URL.
    control_url: str | None = Field(default=None, max_length=2048)
    # Proxy addresses (IPs or CIDRs) whose X-Forwarded-For and X-Forwarded-Proto headers are trusted, so client
    # addresses, which rate limits key on, are the real clients' behind a reverse proxy.
    trusted_proxies: tuple[str, ...] = ()
    request_bytes: int = Field(default=2 * 1024 * 1024, ge=1024, le=33554432)
    request_timeout: float = Field(default=10, gt=0, le=60)
    readiness_timeout: float = Field(default=2, gt=0, le=30)
    shutdown_timeout: int = Field(default=15, ge=1, le=300)
    tls_certificate: Path | None = None
    tls_key: Path | None = None

    @property
    def public_origin(self) -> str:
        """The origin of `public_url` as browsers send it in `Origin`: lowercase, default port omitted."""
        parts = urlsplit(self.public_url)
        default_port = {"http": ":80", "https": ":443"}.get(parts.scheme, "")
        return f"{parts.scheme}://{parts.netloc.lower().removesuffix(default_port)}"

    @property
    def public_origins(self) -> frozenset[str]:
        """The origins browsers reach the Service from: the public origin, and for a loopback `public_url` the same
        origin under the other loopback name, since `localhost` and `127.0.0.1` reach the same server."""
        parts = urlsplit(self.public_origin)
        if parts.hostname not in LOOPBACK_NAMES:
            return frozenset({self.public_origin})
        port = "" if parts.port is None else f":{parts.port}"
        return frozenset(f"{parts.scheme}://{name}{port}" for name in LOOPBACK_NAMES)

    @property
    def https(self) -> bool:
        """Whether browsers reach the Service over HTTPS, the only way its cookies can be `Secure`."""
        return urlsplit(self.public_url).scheme == "https"


class Database(Section):
    url: SecretStr = SecretStr("postgresql+psycopg://localhost/a13n_service")
    auto_migrate: bool = True
    auto_migrate_apps: bool = True
    pool_size: int = Field(default=32, ge=1, le=1024)
    connect_timeout: int = Field(default=5, ge=1, le=60)
    statement_timeout: int = Field(default=10, ge=1, le=300)
    migration_advisory_lock_timeout: int = Field(default=900, ge=1, le=3600)
    migration_lock_timeout: int = Field(default=3, ge=1, le=60)
    migration_statement_timeout: int = Field(default=900, ge=1, le=3600)
    migration_idle_transaction_timeout: int = Field(default=30, ge=1, le=300)

    @field_validator("url")
    @classmethod
    def postgres_only(cls, value: SecretStr) -> SecretStr:
        if not value.get_secret_value().startswith("postgresql+psycopg://"):
            raise ValueError("database.url must use postgresql+psycopg")
        return value


class Objects(Section):
    backend: Literal["local", "s3"] = "local"
    root: Path = Path("var/service/objects")
    bucket: str | None = None
    prefix: str = ""
    endpoint_url: str | None = None
    # S3-compatible stores that address buckets by path rather than by host name, such as MinIO.
    path_style: bool = False
    addressing_style: Literal["auto", "path", "virtual"] | None = None
    region: str | None = None
    access_key_id: SecretStr | None = None
    secret_access_key: SecretStr | None = None
    max_bytes: int = Field(default=16777216, ge=65536, le=67108864)
    max_pool_connections: int = Field(default=32, ge=1, le=1024)
    # Reserved for checkpoint reclamation in control/all processes.
    cleanup_max_pool_connections: int = Field(default=4, ge=1, le=1024)
    timeout: float = Field(default=5, gt=0, le=60)
    upload_bytes: int = Field(default=8 * 1024 * 1024, ge=1, le=33554432)
    upload_limit: int = Field(default=60, ge=1, le=1000)
    upload_window_seconds: int = Field(default=60, ge=1, le=3600)

    @model_validator(mode="after")
    def s3_bucket(self) -> "Objects":
        if self.backend == "s3" and not self.bucket:
            raise ValueError("objects.bucket is required for the s3 backend")
        if self.path_style and self.addressing_style not in (None, "path"):
            raise ValueError("objects.path_style=true conflicts with objects.addressing_style other than path")
        return self

    @property
    def upload_request_bytes(self) -> int:
        """File limit plus room for the multipart envelope."""
        return min(self.upload_bytes, self.max_bytes) + 2 * 1024 * 1024

    @property
    def effective_addressing_style(self) -> Literal["auto", "path", "virtual"]:
        return self.addressing_style or ("path" if self.path_style else "auto")


class ObjectStoreSettings(Section):
    """Retention of private Thread objects, independent of workspace Assets."""

    temporary_ttl_seconds: float = Field(default=86400, gt=0)
    max_temporary_objects: int = Field(default=32, ge=1)
    max_temporary_bytes: int = Field(default=64 * 1024 * 1024, ge=1)


class RedisSettings(Section):
    url: SecretStr = SecretStr("redis://127.0.0.1:6379/0")
    timeout: float = Field(default=2, gt=0, le=30)


class Mail(Section):
    """SMTP delivery of identity mail. Without a host, invitation links are returned once to the inviter and
    password reset and email change are unavailable; no link is ever written to logs."""

    smtp_host: str | None = Field(default=None, max_length=253)
    smtp_port: int = Field(default=587, ge=1, le=65535)
    smtp_security: Literal["starttls", "tls"] = "starttls"
    smtp_username: str | None = Field(default=None, max_length=320)
    smtp_password: SecretStr | None = None
    sender: str | None = Field(default=None, max_length=320)
    timeout: float = Field(default=10, gt=0, le=60)

    @model_validator(mode="after")
    def complete(self) -> "Mail":
        delivery = (self.smtp_username, self.smtp_password, self.sender)
        if self.smtp_host is None and any(value is not None for value in delivery):
            raise ValueError("auth.mail credentials and sender require smtp_host")
        if self.smtp_host is not None and not self.sender:
            raise ValueError("auth.mail.sender is required with smtp_host")
        if (self.smtp_username is None) != (self.smtp_password is None):
            raise ValueError("auth.mail.smtp_username and smtp_password are configured together")
        return self


type OIDCBrand = Literal[
    "generic",
    "google",
    "microsoft",
    "okta",
    "auth0",
    "github",
    "gitlab",
    "cloudflare",
    "authentik",
    "keycloak",
    "authelia",
    "zitadel",
]

_OIDC_BRAND_HOST_SUFFIXES: tuple[tuple[str, OIDCBrand], ...] = (
    (".okta.com", "okta"),
    (".oktapreview.com", "okta"),
    (".okta-emea.com", "okta"),
    (".auth0.com", "auth0"),
    (".cloudflareaccess.com", "cloudflare"),
    (".zitadel.cloud", "zitadel"),
)

_ENTRA_V2_ISSUER = re.compile(
    r"https://login\.microsoftonline\.com/[0-9a-fA-F]{8}(?:-[0-9a-fA-F]{4}){3}-[0-9a-fA-F]{12}/v2\.0"
)


def oidc_endpoint_policy(issuer: str, *, deployment: EndpointPolicy | None = None) -> EndpointPolicy:
    parts = urlsplit(issuer)
    hostname = parts.hostname or ""
    local = parts.scheme == "http" and (hostname in (*LOOPBACK_NAMES, "::1") or hostname.endswith(".localhost"))
    issuer_policy = EndpointPolicy.from_http_origins(
        require_https=True, http_origins=(f"http://{parts.netloc}",) if local else ()
    )
    if deployment is None:
        return issuer_policy
    return replace(deployment, require_https=True, allowed_http_origins=issuer_policy.allowed_http_origins)


# OAuth 2.0 scope-token excludes spaces, quotes and backslashes.
_OIDC_SCOPE = r"^[\x21\x23-\x5B\x5D-\x7E]+$"


class OIDCGrantSpec(Section):
    organization_id: str | None = Field(default=None, min_length=1, max_length=72)
    workspace_id: str | None = Field(default=None, min_length=1, max_length=72)
    role: str = Field(pattern=r"^[a-z][a-z0-9_]{0,31}$")

    @model_validator(mode="after")
    def one_scope(self) -> "OIDCGrantSpec":
        if (self.organization_id is None) == (self.workspace_id is None):
            raise ValueError("each OIDC grant requires exactly one of organization_id and workspace_id")
        return self


_OIDCClaim = Annotated[str, Field(min_length=1, max_length=512)]


class OIDCRoleRule(OIDCGrantSpec):
    match: dict[_OIDCClaim, _OIDCClaim | Annotated[list[_OIDCClaim], Field(min_length=1)]] = Field(min_length=1)

    @field_validator("match")
    @classmethod
    def printable_claims(cls, match: dict[str, str | list[str]]) -> dict[str, str | list[str]]:
        if any(not claim.isprintable() or claim.isspace() for claim in match):
            raise ValueError("claim must be a printable name")
        return match


class OIDCProvider(Section):
    label: str = Field(min_length=1, max_length=64)
    brand: OIDCBrand | None = None
    issuer: str = Field(min_length=1, max_length=1024)
    client_id: str = Field(min_length=1, max_length=512)
    client_secret: SecretStr = Field(min_length=1, max_length=4096)
    token_endpoint_auth_method: Literal["client_secret_basic", "client_secret_post"] = "client_secret_basic"
    require_email_verified: bool = True
    extra_scopes: list[Annotated[str, Field(min_length=1, max_length=256, pattern=_OIDC_SCOPE)]] = Field(
        default_factory=list, max_length=20
    )
    defaults: list[OIDCGrantSpec] | None = None
    role_rules: list[OIDCRoleRule] = Field(default_factory=list)

    @property
    def scopes(self) -> tuple[str, ...]:
        return tuple(dict.fromkeys(("openid", "profile", "email", *self.extra_scopes)))

    def sign_in_brand(self, provider_id: str = "") -> OIDCBrand:
        """A display hint only; never used to choose an endpoint or validate identity."""
        if self.brand is not None:
            return self.brand
        if self.issuer == "https://accounts.google.com":
            return "google"
        if _ENTRA_V2_ISSUER.fullmatch(self.issuer):
            return "microsoft"
        issuer = urlsplit(self.issuer)
        host = issuer.hostname or ""
        if host == "gitlab.com":
            return "gitlab"
        for suffix, brand in _OIDC_BRAND_HOST_SUFFIXES:
            if host.endswith(suffix):
                return brand
        if re.fullmatch(r"/application/o/[^/]+/?", issuer.path):
            return "authentik"
        if re.fullmatch(r"/(?:auth/)?realms/[^/]+", issuer.path):
            return "keycloak"
        for token in re.split(r"[\W_]+", f"{provider_id} {self.label}".casefold()):
            if token != "generic" and token in get_args(OIDCBrand.__value__):
                return cast(OIDCBrand, token)
        return "generic"

    @field_validator("issuer")
    @classmethod
    def valid_issuer(cls, value: str) -> str:
        if "?" in value or "#" in value or any(c.isspace() or c == "\\" for c in value):
            raise ValueError("issuer must be an absolute URL without a query or fragment")
        oidc_endpoint_policy(value).validate_syntax(value)
        return value


class OIDC(Section):
    providers: dict[Annotated[str, Field(pattern=r"^[a-z][a-z0-9-]{0,31}$")], OIDCProvider] = Field(
        default_factory=dict
    )
    defaults: list[OIDCGrantSpec] = Field(default_factory=list)
    session_seconds: int = Field(default=43200, ge=60, le=604800)
    start_limit: int = Field(default=30, ge=1, le=1000)
    start_window_seconds: int = Field(default=60, ge=1, le=3600)

    def defaults_for(self, provider: OIDCProvider) -> list[OIDCGrantSpec]:
        return self.defaults if provider.defaults is None else provider.defaults

    @model_validator(mode="after")
    def require_grants(self) -> "OIDC":
        for name, provider in self.providers.items():
            if not self.defaults_for(provider) and not provider.role_rules:
                raise ValueError(f"OIDC provider {name!r} requires effective defaults or role_rules")
        return self


class Authentication(Section):
    password_enabled: bool = True
    oidc: OIDC = Field(default_factory=OIDC)
    session_seconds: int = Field(default=43200, ge=60, le=604800)
    login_limit: int = Field(default=10, ge=1, le=1000)
    login_window_seconds: int = Field(default=60, ge=1, le=3600)
    invitation_seconds: int = Field(default=604800, ge=3600, le=2592000)
    # One-use password-reset and email-change links.
    link_seconds: int = Field(default=3600, ge=300, le=86400)
    expiry_scan_seconds: float = Field(default=60, gt=0, le=3600)
    mail: Mail = Field(default_factory=Mail)

    @model_validator(mode="after")
    def require_sign_in(self) -> "Authentication":
        if not self.password_enabled and not self.oidc.providers:
            raise ValueError("disabling passwords requires at least one OIDC provider")
        return self


class Encryption(Section):
    active_key_id: str | None = Field(default=None, min_length=1, max_length=128)
    keys: dict[str, SecretStr] = Field(default_factory=dict)
    # Instead of the two above: one key read from this file, which the first start generates when it is missing.
    # Suits a single host whose data volume persists the file; back it up with the database.
    key_file: Path | None = None

    @model_validator(mode="after")
    def one_source(self) -> "Encryption":
        if self.key_file is not None and (self.active_key_id is not None or self.keys):
            raise ValueError("encryption.key_file excludes encryption.active_key_id and encryption.keys")
        return self

    @property
    def configured(self) -> bool:
        return self.active_key_id is not None or self.key_file is not None


class IceServerConfig(Section):
    urls: str | tuple[str, ...]
    username: str | None = None
    credential: SecretStr | None = None


class Control(Section):
    realtime_ice_servers: tuple[IceServerConfig, ...] = ()
    update_notices_enabled: bool = True
    scan_seconds: float = Field(default=1, gt=0, le=60)
    sweep_batch: int = Field(default=100, ge=1, le=10000)
    inbox_count: int = Field(default=128, ge=1, le=10000)
    inbox_bytes: int = Field(default=2097152, ge=1024, le=16777216)
    # Browser-wide control intent includes draining; applications renew while human input is needed.
    browser_control_min_seconds: int = Field(default=60, ge=1)
    # Match the one-year bound used for other long-lived service durations.
    browser_control_max_seconds: int = Field(default=3600, ge=1, le=31536000)
    browser_control_seconds: int = Field(default=300, ge=1)
    # Starts only when viewer revocation and inventory synchronization complete successfully.
    browser_notice_seconds: int = Field(default=86400, ge=60, le=604800)
    desktop_control_min_seconds: int = Field(default=60, ge=1)
    desktop_control_max_seconds: int = Field(default=3600, ge=1, le=31536000)
    desktop_control_seconds: int = Field(default=300, ge=1)
    desktop_notice_seconds: int = Field(default=86400, ge=60, le=604800)
    # Per workspace; also bounds the subscriptions one transition stages deliveries for.
    subscriptions: int = Field(default=32, ge=1, le=1000)
    # Total workspace and built-in skills selected by each Agent configuration.
    max_agent_skills: int = Field(default=DEFAULT_MAX_AGENT_SKILLS, ge=1, le=10_000)
    # One whole webhook POST.
    webhook_timeout: float = Field(default=10, gt=0, le=30)
    # Each request of a GitHub skill import, including the repository archive download.
    import_timeout: float = Field(default=30, gt=0, le=120)
    # How stale a session stream's authority and thread states may become while no reader asks for a refresh.
    stream_refresh_seconds: float = Field(default=2, gt=0, le=60)

    @field_validator(
        "browser_control_min_seconds",
        "browser_control_max_seconds",
        "browser_control_seconds",
        "desktop_control_min_seconds",
        "desktop_control_max_seconds",
        "desktop_control_seconds",
        mode="before",
    )
    @classmethod
    def control_seconds_integer(cls, value: object) -> int:
        if isinstance(value, str) and value.isdecimal():
            return int(value)
        if isinstance(value, int) and not isinstance(value, bool):
            return value
        raise ValueError("control duration must be a positive integer")

    @model_validator(mode="after")
    def control_bounds(self) -> "Control":
        if not self.browser_control_min_seconds <= self.browser_control_seconds <= self.browser_control_max_seconds:
            raise ValueError(
                "control.browser_control_min_seconds must not exceed control.browser_control_seconds, "
                "which must not exceed control.browser_control_max_seconds"
            )
        if not self.desktop_control_min_seconds <= self.desktop_control_seconds <= self.desktop_control_max_seconds:
            raise ValueError(
                "control.desktop_control_min_seconds must not exceed control.desktop_control_seconds, "
                "which must not exceed control.desktop_control_max_seconds"
            )
        return self


class Schedules(Section):
    scan_seconds: float = Field(default=5, gt=0, le=300)
    batch: int = Field(default=100, ge=1, le=1000)
    max_per_workspace: int = Field(default=1000, ge=1, le=100000)
    dispatch_max_attempts: int = Field(default=5, ge=1, le=20)


class Outbox(Section):
    purge_interval_seconds: float = Field(default=60, gt=0, le=3600)
    purge_batch: int = Field(default=1000, ge=1, le=10000)
    purge_budget_seconds: float = Field(default=5, gt=0, le=60)
    defaults: Policy = Field(default_factory=Policy)
    # Only explicitly supplied fields override defaults, including when their value equals a built-in default.
    by_kind: dict[OutboxKind, Policy] = Field(default_factory=dict)

    @cached_property
    def policies(self) -> Mapping[OutboxKind, Policy]:
        policies = {}
        for kind in get_args(OutboxKind.__value__):
            override = self.by_kind[kind].model_dump(exclude_unset=True) if kind in self.by_kind else {}
            policies[kind] = Policy.model_validate(self.defaults.model_dump() | override)
        return MappingProxyType(policies)

    @model_validator(mode="after")
    def consistent(self) -> "Outbox":
        if self.purge_budget_seconds >= self.purge_interval_seconds:
            raise ValueError("outbox.purge_budget_seconds must stay below outbox.purge_interval_seconds")
        for kind, policy in self.policies.items():
            if policy.parallel > policy.batch:
                raise ValueError(f"outbox {kind}: parallel must not exceed batch")
        return self


class ToolExecutions(Section):
    max_active: int = Field(default=64, ge=1, le=1024)
    foreground_wait_seconds: float = Field(default=5, ge=0, le=300)
    delivered_retention_seconds: int = Field(default=3600, ge=1, le=31536000)
    max_retention_seconds: int = Field(default=86400, ge=1, le=31536000)
    shutdown_grace_seconds: float = Field(default=300, ge=0, le=3600)
    finalization_seconds: float = Field(default=10, gt=0, le=300)


class Worker(Section):
    realtime_slots: int = Field(default=8, ge=1, le=1024)
    realtime_max_duration_seconds: int = Field(default=1800, ge=30, le=14400)
    realtime_idle_seconds: int = Field(default=300, ge=0, le=3600)
    realtime_call_limit: int = Field(default=32, ge=1)
    realtime_pcm_limit: int = Field(default=8, ge=1)
    realtime_accepted_limit: int = Field(default=16, ge=1)
    realtime_ticket_limit: int = Field(default=128, ge=1)
    slots: int = Field(default=128, ge=1, le=1024)
    max_attempts: int = Field(default=3, ge=1, le=20)
    model_recovery_max_attempts: int = Field(default=8, ge=1, le=20)
    model_recovery_backoff_initial_seconds: float = Field(default=2.0, ge=0, le=300)
    model_recovery_backoff_max_seconds: float = Field(default=60.0, ge=0, le=600)
    lease_seconds: int = Field(default=30, ge=3, le=300)
    scan_seconds: float = Field(default=1, gt=0, le=30)
    authority_seconds: float = Field(default=1, gt=0, le=30)
    drain_seconds: float = Field(default=10, gt=0, le=300)
    post_run_concurrency: int = Field(default=16, ge=1, le=1024)
    post_run_seconds: float = Field(default=30, gt=0, le=300)
    # One boundary delivery batch of steers.
    delivery_count: int = Field(default=8, ge=1, le=128)
    delivery_bytes: int = Field(default=262144, ge=1024, le=16777216)
    output_bytes: int = Field(default=1048576, ge=1024, le=16777216)
    # A display history page holds this many items, or fewer that reach page_bytes.
    page_items: int = Field(default=256, ge=16, le=4096)
    page_bytes: int = Field(default=1048576, ge=65536, le=16777216)
    # Binary content parts of the Harness state larger than this are saved once as their own run objects.
    content_bytes: int = Field(default=65536, ge=1024, le=16777216)
    # The zstd level of every run object a worker writes.
    compression_level: int = Field(default=3, ge=1, le=19)
    # A thread's Redis stream's backstop cap. Coalesced text and reasoning append about ten entries a second, so one step
    # streams for about a quarter of an hour before the cap removes its start; boundaries trim covered entries first.
    stream_length: int = Field(default=10000, ge=16, le=100000)
    stream_ttl: int = Field(default=600, ge=1, le=86400)
    # Consecutive text, reasoning or tool-argument fragments within this window become one stream event; 0 streams
    # each fragment as it arrives.
    stream_coalesce_seconds: float = Field(default=0.1, ge=0, le=1)
    # How long entries a committed display covers stay in the stream, so a briefly disconnected reader resumes
    # without a gap; 0 removes them at the boundary.
    stream_trim_seconds: float = Field(default=10, ge=0, le=600)
    child_depth: int = Field(default=4, ge=0, le=16)
    child_count: int = Field(default=16, ge=0, le=256)

    @model_validator(mode="after")
    def model_recovery_backoff_order(self) -> "Worker":
        initial = self.model_recovery_backoff_initial_seconds
        maximum = self.model_recovery_backoff_max_seconds
        if maximum > 0 and initial > maximum:
            raise ValueError(
                "model_recovery_backoff_initial_seconds must not exceed model_recovery_backoff_max_seconds "
                "when both are positive"
            )
        return self


# A claim outlives its call deadline by this much, so its dispatcher can still publish what it observed.
PUBLISH_SECONDS = 10
# How long one renewal keeps a hosted sandbox at least: the Harness keepalive horizon, which the Service's E2B
# recipes cannot shorten. A renewal is due halfway to the expiry it reports.
RENEWAL_HORIZON_SECONDS = 300


class ClientEnvironments(Section):
    transfer_seconds: float = Field(default=120, gt=0, le=1800)
    # Each Control owns at most this many outbound client carriers.
    max_connections: int = Field(default=128, ge=1, le=10000)
    max_sessions: int = Field(default=256, ge=1, le=10000)
    initialization_seconds: float = Field(default=10, gt=0, le=60)
    # Renew connection ownership and recheck registration authority independently of tool calls.
    heartbeat_seconds: float = Field(default=5, gt=0, le=60)
    allow_loopback_ws: bool = False
    max_requests: int = Field(default=128, ge=1, le=10000)
    message_bytes: int = Field(default=4 * 1024 * 1024, ge=MIN_RESPONSE_BYTES, le=32 * 1024 * 1024)
    request_seconds: float = Field(default=60, gt=5, le=3600)
    response_margin_seconds: float = Field(default=2, gt=0, le=30)

    @model_validator(mode="after")
    def ordered_deadlines(self) -> "ClientEnvironments":
        if self.response_margin_seconds * 2 >= self.request_seconds:
            raise ValueError("Client request timeout must exceed two response margins")
        return self


class Environments(Section):
    # Existing Session owners compare credential versions without attaching idle Sessions.
    credential_sync_seconds: float = Field(default=10, gt=0, le=300)
    credential_sync_timeout_seconds: float = Field(default=10, gt=0, le=60)
    credential_sync_batch: int = Field(default=128, ge=1, le=1000)
    # Maintenance and renewal interval, and the batch of each; idle thresholds are template policy.
    scan_seconds: float = Field(default=5, gt=0, le=300)
    batch: int = Field(default=16, ge=1, le=1000)
    # The bound of one claimed provider lifecycle call.
    operation_seconds: float = Field(default=120, gt=0, le=3600)
    # The bound of one renewal of a hosted sandbox, far shorter so that renewals come in time.
    renewal_seconds: float = Field(default=20, gt=0, le=60)
    # How long an attempt waits for its mounted instances to become ready.
    wait_seconds: float = Field(default=300, gt=0, le=3600)
    # Managed instances one workspace holds at most, counting every one not deleted; reservations beyond it,
    # explicit or by a run's agent template, are refused.
    managed_count: int = Field(default=100, ge=1, le=100000)
    # The Docker engine an account naming none uses; unset, the Service process's own Docker environment. Tenants
    # may name only a remote engine the outbound endpoint policy allows.
    docker_host: str | None = Field(default=None, min_length=1, max_length=2048)
    # Host directories a Docker recipe may bind below; empty refuses host mounts. A writable mount lets its
    # environment plant links that a later mount below the same root follows, so allow only directories whose
    # contents every workspace may share.
    docker_mount_roots: tuple[PurePosixPath, ...] = Field(default=(), max_length=64)
    # Native Pod authoring uses these operator-approved profiles and cluster admission.
    # Empty disables the provider. Credentials and exec plugins never come from tenant input.
    kubernetes_clusters: dict[str, ClusterProfile] = Field(default_factory=dict)

    @field_validator("docker_mount_roots")
    @classmethod
    def absolute_roots(cls, roots: tuple[PurePosixPath, ...]) -> tuple[PurePosixPath, ...]:
        if any(not root.is_absolute() or ".." in root.parts or "\x00" in str(root) for root in roots):
            raise ValueError("Docker mount roots must be absolute normalized paths")
        return roots


class Browsers(Section):
    # Cancellation budget for one claimed browser lifecycle provider operation.
    operation_seconds: float = Field(default=120, gt=0, le=3600)
    # The operator owns this persistent identity/fence directory; recipes cannot choose host paths.
    root: Path | None = None
    native_enabled: bool = False
    native_chromium: str = "chromium"
    kubernetes_clusters: dict[str, BrowserCluster] = Field(default_factory=dict)
    docker_host: str | None = None

    @model_validator(mode="after")
    def explicit_root(self) -> "Browsers":
        if self.native_enabled and self.root is None:
            raise ValueError("browsers.root is required when Native is enabled")
        if self.root is not None and (not self.root.is_absolute() or ".." in self.root.parts):
            raise ValueError("browsers.root must be an absolute normalized path")
        return self


class LocalProvisioning(Section):
    # Local commands run under the Service account, without container isolation.
    enabled: bool = False
    root: Path | None = None

    @model_validator(mode="after")
    def explicit_root(self) -> "LocalProvisioning":
        if self.enabled and self.root is None:
            raise ValueError("provisioning.local.root is required when Local is enabled")
        if self.root is not None and (
            not self.root.is_absolute() or ".." in self.root.parts or "\x00" in str(self.root)
        ):
            raise ValueError("provisioning.local.root must be an absolute normalized path")
        return self


class DockerProvisioning(Section):
    enabled: bool = False
    image: str | None = Field(default=None, min_length=1, max_length=1024)
    pull_policy: Literal["never", "if_missing"] = "if_missing"


class CloudflareProvisioning(Section):
    enabled: bool = False
    wrangler: Path = Path("/usr/local/bin/wrangler")
    regctl: Path = Path("/usr/local/bin/regctl")
    # Resolve official version tags to a Linux/amd64 manifest before mirroring.
    image: str = Field(
        default=f"ghcr.io/converge-ai-labs/a13n-sandbox:{ENVD_VERSION}-slim",
        pattern=r"^ghcr\.io/converge-ai-labs/a13n-sandbox(@sha256:[0-9a-f]{64}|:[0-9]+\.[0-9]+\.[0-9]+(-rc\.[0-9]+)?-slim)$",
    )


class Provisioning(Section):
    local: LocalProvisioning = Field(default_factory=LocalProvisioning)
    docker: DockerProvisioning = Field(default_factory=DockerProvisioning)
    cloudflare: CloudflareProvisioning = Field(default_factory=CloudflareProvisioning)


class DefaultGuides(Section):
    # Unset keeps the guide built into the Harness; a memory's own guide overrides either.
    record: str | None = Field(default=None, max_length=65536)


class MemorySettings(Section):
    """Memory limits. Lowering a file limit keeps existing content readable; the next write to a file enforces it."""

    max_file_bytes: int = Field(default=65536, ge=1024, le=1048576)
    # Revisions kept per file, pruned oldest first at the file's next write.
    revisions_per_file: int = Field(default=10, ge=1, le=1000)
    # Current content plus history of one memory; history is pruned oldest first before a write fails.
    max_total_bytes: int = Field(default=33554432, ge=65536, le=1073741824)
    mounts_per_thread: int = Field(default=8, ge=1, le=32)
    # Owner-authored text only; built-in file presets do not consume this budget.
    guide_bytes: int = Field(default=16384, ge=256, le=65536)
    # All memory context of one run: always-loaded files, indexes and changes.
    context_bytes: int = Field(default=32768, ge=1024, le=1048576)
    # The always-loaded content of one memory, within `context_bytes`.
    always_load_bytes: int = Field(default=8192, ge=0, le=1048576)
    description_chars: int = Field(default=200, ge=1, le=1000)
    frontmatter_bytes: int = Field(default=2048, ge=128, le=16384)
    path_bytes: int = Field(default=256, ge=16, le=1024)
    # Re-reads after a lost compare-and-swap before a tool call reports the conflict.
    write_retries: int = Field(default=3, ge=0, le=10)
    # Records one record mount recalls into a run's first input, and the bytes of its recall block.
    recall_limit: int = Field(default=5, ge=1, le=50)
    recall_bytes: int = Field(default=8192, ge=512, le=65536)
    # How long a run's recall waits; record mounts recall in parallel, and a late one is skipped.
    recall_seconds: float = Field(default=2, gt=0, le=30)
    # One record's text; mem0 accepts at most 8000 characters.
    record_chars: int = Field(default=8000, ge=1, le=8000)
    default_guide: DefaultGuides = Field(default_factory=DefaultGuides)

    @model_validator(mode="after")
    def consistent(self) -> "MemorySettings":
        if self.always_load_bytes > self.context_bytes:
            raise ValueError("memory.always_load_bytes must not exceed memory.context_bytes")
        if self.frontmatter_bytes >= self.max_file_bytes:
            raise ValueError("memory.frontmatter_bytes must stay below memory.max_file_bytes")
        if self.max_file_bytes > self.max_total_bytes:
            raise ValueError("memory.max_file_bytes must not exceed memory.max_total_bytes")
        if self.default_guide.record is not None and len(self.default_guide.record.encode()) > self.guide_bytes:
            raise ValueError("memory.default_guide.record must fit memory.guide_bytes")
        return self


class Plugins(Section):
    # Installed Harness plugin factories agents may select, by entry-point key; nothing else is imported.
    keys: tuple[str, ...] = ()
    bootstrap_enabled_apps: tuple[str, ...] = Field(
        default=(), description="Installed App IDs to enable when the first organization is created."
    )


class Composer(Section):
    # Upstream model names, most preferred first, that Agent Composer runs on when the workspace has
    # them; otherwise it runs on the workspace's first usable model by key. A `vendor/` prefix is ignored.
    models: tuple[str, ...] = (
        "claude-opus-5-6",
        "claude-sonnet-5-6",
        "gpt-5.6-luna",
        "claude-sonnet-5-5",
        "claude-sonnet-5",
        "deepseek-v4.1-flash",
        "gemini-3.8-flash",
    )


class ConnectorEvents(Section):
    """Signed ingress bounds and durable event maintenance, owned by control."""

    public_url: str | None = Field(default=None, max_length=2048)
    body_bytes: int = Field(default=262144, ge=1024, le=1048576)
    pending_per_provider: int = Field(default=10000, ge=1, le=1000000)
    unmatched_per_provider: int = Field(default=100, ge=1, le=10000)
    unmatched_seconds: int = Field(default=300, ge=30, le=3600)
    scan_seconds: float = Field(default=1, gt=0, le=60)
    batch: int = Field(default=32, ge=1, le=256)
    max_attempts: int = Field(default=10, ge=1, le=100)
    payload_days: int = Field(default=7, ge=1, le=365)
    retention_days: int = Field(default=30, ge=1, le=3650)

    @model_validator(mode="after")
    def validate_events(self) -> "ConnectorEvents":
        if self.retention_days < self.payload_days:
            raise ValueError("connector_events.retention_days must cover payload_days")
        if self.public_url is not None:
            url = urlsplit(self.public_url)
            if url.scheme != "https" or not url.hostname or url.username or url.password or url.query or url.fragment:
                raise ValueError("connector_events.public_url must be an HTTPS base URL")
        return self


def _cache_switch(value: object) -> object:
    if value == "all":
        return True
    if value == "off":
        return False
    return value


type CacheSwitch = Literal["all", "off"]


def _cache_shorthand(value: object) -> object:
    return {"default": value} if isinstance(value, (bool, str)) else value


class AutoPromptCacheSettings(Section):
    """Default caching and optional provider-specific retention."""

    model_config = ConfigDict(strict=True)

    default: Annotated[
        StrictBool | Literal["5m", "30m", "1h", "12h"],
        BeforeValidator(_cache_switch, json_schema_input_type=DefaultCacheRetention | CacheSwitch),
    ] = Field(
        default=True, description="Enable provider defaults, disable automatic caching, or request a retention tier."
    )
    anthropic: Annotated[
        StrictBool | Literal["5m", "1h"] | None,
        BeforeValidator(_cache_switch, json_schema_input_type=AnthropicCacheRetention | CacheSwitch | None),
    ] = Field(
        default=None,
        description="Anthropic, OpenRouter Anthropic, and Bedrock Anthropic override. Null inherits default.",
    )
    openai: Annotated[
        StrictBool | Literal["30m", "12h"] | None,
        BeforeValidator(_cache_switch, json_schema_input_type=OpenAICacheRetention | CacheSwitch | None),
    ] = Field(default=None, description="OpenAI and Azure OpenAI override. Null inherits default.")

    def policy(self) -> AutoPromptCachePolicy:
        return AutoPromptCachePolicy(default=self.default, anthropic=self.anthropic, openai=self.openai)


class Providers(Section):
    """Outbound network policy, call bounds and browser authorization flows for every provider and connection."""

    auto_prompt_cache: Annotated[
        AutoPromptCacheSettings,
        BeforeValidator(
            _cache_shorthand, json_schema_input_type=AutoPromptCacheSettings | DefaultCacheRetention | CacheSwitch
        ),
    ] = Field(
        default_factory=AutoPromptCacheSettings, description="Automatic prompt caching and provider-specific retention."
    )
    forward_model_context_headers: bool = True
    forward_mcp_context_headers: bool = True
    # Exact service account ID -> connection ID -> original tool names allowed outside Agent runs.
    direct_tool_grants: dict[str, dict[str, tuple[str, ...]]] = Field(default_factory=dict)

    http_origins: tuple[str, ...] = ()
    require_https: bool = True
    private_network_access: PrivateNetworkAccess = "deny"
    # Exact URLs a browser authorization may return to after the connection callback, besides any page on the
    # origin of `server.public_url`, where the Console is served.
    return_urls: tuple[str, ...] = ()
    # Remote MCP servers suggested besides the packaged ones; an entry replaces the packaged one with its key.
    mcp_servers: McpServers = ()
    flow_seconds: int = Field(default=600, ge=30, le=1800)
    # Bounded provider operations, such as authorization steps and resource tests.
    operation_seconds: float = Field(default=10, ge=2, le=30)
    # How often connection operations whose owner vanished past their deadline are recovered.
    operation_scan_seconds: float = Field(default=30, gt=0, le=3600)
    discovery_ttl: int = Field(default=300, ge=1, le=86400)
    # One tool call to a connection, and each request it makes.
    tool_call_seconds: float = Field(default=60, gt=0, le=600)
    # Per-read timeout of one model exchange; reasoning models can stay silent for minutes.
    model_timeout: float = Field(default=300, gt=0, le=3600)
    response_bytes: int = Field(default=16777216, ge=65536, le=268435456)
    # Public ChatGPT registration and loopback callback.
    chatgpt_client_id: str | None = Field(default=None, min_length=1, max_length=256)
    chatgpt_redirect_uri: str = Field(default="http://127.0.0.1:1456/auth/callback", max_length=2048)

    google_ai_plan_client_id: str | None = Field(default=None, min_length=1, max_length=256)
    google_ai_plan_client_secret: SecretStr | None = Field(default=None, repr=False)
    google_ai_plan_redirect_uri: str = "http://127.0.0.1:1457/oauth2callback"

    @model_validator(mode="before")
    @classmethod
    def _normalize_cache_scalar(cls, values: object) -> object:
        if isinstance(values, dict) and isinstance(raw := values.get("auto_prompt_cache"), str):
            # Keep scalar strings out of the nested-section JSON decoder.
            raw = raw.strip()
            if not raw.startswith("{"):
                return {**values, "auto_prompt_cache": _cache_shorthand(raw)}
        return values

    @model_validator(mode="after")
    def model_oauth_callbacks(self) -> "Providers":
        if self.chatgpt_client_id is not None and (
            not self.chatgpt_client_id.strip() or self.chatgpt_client_id == "dynamic_agent_client"
        ):
            raise ValueError("providers.chatgpt_client_id must be an issued public client ID")
        try:
            OpenAIChatGPTOAuthFlow(app_name="Agent Foundation OSS", redirect_uri=self.chatgpt_redirect_uri)
        except UserError as error:
            raise ValueError(f"providers.chatgpt_redirect_uri: {error}") from None
        if (self.google_ai_plan_client_id is None) != (self.google_ai_plan_client_secret is None):
            raise ValueError("Google AI Plan requires both the approved client ID and secret")
        from a13n_harness.providers.model.oauth.google_ai_plan import validate_redirect_uri

        validate_redirect_uri(self.google_ai_plan_redirect_uri)
        return self

    @property
    def endpoint_policy(self) -> EndpointPolicy:
        return replace(
            EndpointPolicy.from_http_origins(http_origins=self.http_origins, require_https=self.require_https),
            configuration=RunConfiguration(private_network_access=self.private_network_access),
            private_network_ceiling=self.private_network_access,
        )


class Telemetry(Section):
    """Logs, metrics, and the one trace backend Harness spans are exported to and trace queries read."""

    log_level: Literal["DEBUG", "INFO", "WARNING", "ERROR"] = "INFO"
    # The format of stdout; the log file is always JSON.
    log_format: LogFormat = LogFormat.json
    log_stdout: bool = True
    # A size-rotated log file owned by this process; processes must not share one path.
    log_file: Path | None = None
    log_file_max_mb: int = Field(default=100, ge=1, le=10240)
    # Rotated files kept besides the active one; rotation needs at least one.
    log_file_backups: int = Field(default=5, ge=1, le=100)
    # Serves Prometheus metrics at /metrics on `server.host` and this port; unset turns metrics off.
    metrics_port: int | None = Field(default=None, ge=1, le=65535)
    trace_backend: Literal["none", "langfuse", "logfire"] = "none"
    # The backend's API origin, such as https://cloud.langfuse.com or https://logfire-us.pydantic.dev.
    trace_url: str | None = Field(default=None, max_length=2048, pattern=r"^https?://[^\s?#@]+$")
    trace_environment: str | None = Field(default=None, max_length=256, pattern=r"\S")
    trace_release: str | None = Field(default=None, max_length=256, pattern=r"\S")
    langfuse_project_id: str | None = Field(default=None, max_length=256, pattern=r"^\S+$")
    langfuse_public_key: str | None = Field(default=None, max_length=256, pattern=r"^\S+$")
    langfuse_secret_key: SecretStr | None = None
    logfire_write_token: SecretStr | None = None
    logfire_read_token: SecretStr | None = None
    # Whether prompts, outputs and tool payloads leave the deployment with the spans.
    trace_content: Literal["none", "standard", "full"] = "standard"
    trace_query_timeout: float = Field(default=10, gt=0, le=60)

    @model_validator(mode="after")
    def complete(self) -> "Telemetry":
        if not self.log_stdout and self.log_file is None:
            raise ValueError("telemetry.log_stdout = false requires telemetry.log_file")
        self.trace_config()
        return self

    def log_output(self) -> LogFile | None:
        """The rotating log file, when configured."""
        if self.log_file is None:
            return None
        return LogFile(path=self.log_file, max_bytes=self.log_file_max_mb * 1024 * 1024, backups=self.log_file_backups)

    def trace_config(self, policy: EndpointPolicy | None = None) -> TraceProvider | None:
        """The selected backend, for export and query; None when disabled. Each backend checks its own keys."""
        url = self.trace_url.rstrip("/") if self.trace_url else None
        timeout = self.trace_query_timeout
        policy = policy or EndpointPolicy()
        match self.trace_backend:
            case "none":
                return None
            case "langfuse":
                return Langfuse.configure(
                    url,
                    self.langfuse_public_key,
                    self.langfuse_secret_key,
                    project_id=self.langfuse_project_id,
                    timeout=timeout,
                    policy=policy,
                )
            case "logfire":
                return Logfire.configure(
                    url,
                    self.logfire_write_token,
                    self.logfire_read_token,
                    timeout=timeout,
                    policy=policy,
                )


class MonitoringPreset(Section):
    """Operator-offered pull source, explicitly confirmed by an allowlisted workspace admin."""

    name: str = Field(default="Deployment metrics", min_length=1, max_length=128)
    collector: CollectorKind = "vmagent"
    query_endpoint: MetricsEndpoint
    workspace_ids: list[str] = Field(default_factory=list, max_length=1024)


class Monitoring(Section):
    """Small-deployment Device monitoring; external export and history query are independent."""

    enabled: bool = True
    allow_loopback_ws: bool = False
    max_devices: int = Field(default=64, ge=1, le=512)
    poll_seconds: float = Field(default=10, ge=5, le=60)
    request_seconds: float = Field(default=5, ge=1, le=30)
    query_concurrency: int = Field(default=8, ge=1, le=64)
    query_seconds: float = Field(default=5, ge=1, le=30)
    query_bytes: int = Field(default=4194304, ge=65536, le=16777216)
    deployment_preset: MonitoringPreset | None = None
    deployment_query_bearer_token: SecretStr | None = Field(default=None, repr=False)
    collectors: dict[CollectorKind, CollectorConfiguration] = Field(default_factory=dict)
    collector_seconds: float = Field(default=30, ge=10, le=300)
    collector_targets: int = Field(default=512, ge=1, le=4096)

    @field_validator("deployment_preset", mode="before")
    @classmethod
    def decode_preset(cls, value: object) -> object:
        return json.loads(value) if isinstance(value, str) else value

    @field_validator("deployment_query_bearer_token")
    @classmethod
    def valid_token(cls, value: SecretStr | None) -> SecretStr | None:
        if value is not None:
            token = value.get_secret_value()
            if not token or any(char.isspace() or ord(char) < 32 or ord(char) > 126 for char in token):
                raise ValueError("Query bearer token must be a nonempty ASCII token without whitespace")
        return value

    @model_validator(mode="after")
    def collector_receivers(self) -> "Monitoring":
        for kind, collector in self.collectors.items():
            if kind == "alloy" and collector.receiver is None:
                raise ValueError("Alloy requires an operator-owned receiver")
            if kind == "vmagent" and collector.receiver is not None:
                raise ValueError("vmagent delivery is configured through its remoteWrite flags")
        return self


class RunSearch(Section):
    """UTF-8 excerpt budgets and stripped PostgreSQL vector retention limits."""

    user_head_bytes: int = Field(default=6144, ge=256, le=6144)
    user_tail_bytes: int = Field(default=2048, ge=256, le=2048)
    assistant_head_bytes: int = Field(default=4096, ge=256, le=4096)
    assistant_tail_bytes: int = Field(default=12288, ge=256, le=12288)
    vector_bytes: int = Field(default=524288, ge=393216, le=786432)
    target_bytes: int = Field(default=393216, ge=327680, le=655360)
    # Identical messages do not grow the vector, but still need a bounded retention ledger.
    messages: int = Field(default=512, ge=8, le=4096)

    @model_validator(mode="after")
    def target_below_limit(self) -> "RunSearch":
        if self.target_bytes >= self.vector_bytes:
            raise ValueError("run_search.target_bytes must be below vector_bytes")
        return self


class SecretProfile(Section):
    """Operator-owned configuration and mandatory workspace scope."""

    type: str = Field(pattern=r"^[a-z][a-z0-9_]{0,63}$")
    config: dict[str, Any]
    credential: Secret[dict[str, Any]]
    key_prefix_template: str | None = None
    workspace_bindings: dict[str, SecretPath] = Field(default_factory=dict)

    @model_validator(mode="after")
    def workspace_scope(self) -> "SecretProfile":
        template = self.key_prefix_template
        if (template is not None) == bool(self.workspace_bindings):
            raise ValueError("Secret profile requires exactly one of key_prefix_template or workspace_bindings")
        if template is not None:
            if "{workspace_id}" not in template:
                raise ValueError("Secret profile template must contain {workspace_id}")
            scope = template.replace("{workspace_id}", "ws_placeholder")
            if "{" in scope or "}" in scope:
                raise ValueError("Secret profile template contains an unknown placeholder")
            safe_path(scope)
        else:
            scopes = set(self.workspace_bindings.values())
            if len(scopes) != len(self.workspace_bindings) or any(
                "/".join(scope.split("/")[:i]) in scopes for scope in scopes for i in range(1, len(scope.split("/")))
            ):
                raise ValueError("Secret profile workspace scopes must not overlap")
        return self

    def scope(self, workspace_id: str) -> str | None:
        if self.key_prefix_template is not None:
            return self.key_prefix_template.replace("{workspace_id}", safe_path(workspace_id))
        return self.workspace_bindings.get(workspace_id)


class Secrets(Section):
    """Outbound secret-store trust, operator profiles and refresh cadence."""

    allowed_origins: tuple[str, ...] = ()
    profiles: dict[ProfileName, SecretProfile] = Field(default_factory=dict)
    refresh_seconds: float | None = Field(default=300.0, ge=1, allow_inf_nan=False)
    burst_cache_seconds: float = Field(default=5.0, ge=0, allow_inf_nan=False)
    operation_seconds: float = Field(default=5.0, ge=1, le=60)

    @field_validator("refresh_seconds", mode="before")
    @classmethod
    def disable_polling(cls, value: Any) -> Any:
        return None if isinstance(value, str) and value.strip() in {"", "null"} else value

    @field_validator("allowed_origins")
    @classmethod
    def exact_origins(cls, origins: tuple[str, ...]) -> tuple[str, ...]:
        return tuple(dict.fromkeys(normalize_origin(origin) for origin in origins))


class Settings(Section):
    server: Server = Field(default_factory=Server)
    database: Database = Field(default_factory=Database)
    objects: Objects = Field(default_factory=Objects)
    object_store: ObjectStoreSettings = Field(default_factory=ObjectStoreSettings)
    redis: RedisSettings = Field(default_factory=RedisSettings)
    auth: Authentication = Field(default_factory=Authentication)
    encryption: Encryption = Field(default_factory=Encryption)
    control: Control = Field(default_factory=Control)
    schedules: Schedules = Field(default_factory=Schedules)
    outbox: Outbox = Field(default_factory=Outbox)
    worker: Worker = Field(default_factory=Worker)
    tool_executions: ToolExecutions = Field(default_factory=ToolExecutions)
    run_search: RunSearch = Field(default_factory=RunSearch)
    environments: Environments = Field(default_factory=Environments)
    client_environments: ClientEnvironments = Field(default_factory=ClientEnvironments)
    browsers: Browsers = Field(default_factory=Browsers)
    provisioning: Provisioning = Field(default_factory=Provisioning)
    memory: MemorySettings = Field(default_factory=MemorySettings)
    providers: Providers = Field(default_factory=Providers)
    secrets: Secrets = Field(default_factory=Secrets)
    connector_events: ConnectorEvents = Field(default_factory=ConnectorEvents)
    plugins: Plugins = Field(default_factory=Plugins)
    composer: Composer = Field(default_factory=Composer)
    telemetry: Telemetry = Field(default_factory=Telemetry)
    monitoring: Monitoring = Field(default_factory=Monitoring)
    # Sections a distribution declares, validated by their own types.
    extensions: dict[str, Any] = Field(default_factory=dict)

    @model_validator(mode="after")
    def oidc_requires_secure_origin(self) -> "Settings":
        if self.auth.oidc.providers:
            url = urlsplit(self.server.public_url)
            if url.path not in ("", "/") or url.query or url.fragment:
                raise ValueError("OIDC requires server.public_url to be an origin")
            oidc_endpoint_policy(self.server.public_url).validate_syntax(self.server.public_url)
        return self

    @model_validator(mode="after")
    def metrics_port_is_free(self) -> "Settings":
        if self.telemetry.metrics_port == self.server.port:
            raise ValueError("telemetry.metrics_port must differ from server.port")
        return self

    @model_validator(mode="after")
    def mail_is_encrypted(self) -> "Settings":
        if self.auth.mail.smtp_host is not None and not self.encryption.configured:
            raise ValueError("auth.mail requires an encryption key: queued mail carries encrypted links")
        return self

    @model_validator(mode="after")
    def bounds_nest(self) -> "Settings":
        """Each bound must fit inside the one that contains it, or valid-looking values break every call."""
        worker, control = self.worker, self.control
        nested = (
            # A blocking Redis read must return before the client's socket timeout cuts it off.
            ("worker.scan_seconds", worker.scan_seconds, "redis.timeout", self.redis.timeout),
            ("session stream block (1 s)", 1, "redis.timeout", self.redis.timeout),
            # An attempt survives one failed renewal, and still has room to write an object before it expires.
            ("worker.authority_seconds", 3 * worker.authority_seconds, "worker.lease_seconds", worker.lease_seconds),
            ("objects.timeout", 3 * self.objects.timeout, "worker.lease_seconds", worker.lease_seconds),
            # A sender finishes and settles within its outbox claim.
            (
                "control.webhook_timeout",
                2 * control.webhook_timeout,
                "outbox webhook lease_seconds",
                self.outbox.policies["webhook"].lease_seconds,
            ),
            (
                "auth.mail.timeout",
                2 * self.auth.mail.timeout,
                "outbox email lease_seconds",
                self.outbox.policies["email"].lease_seconds,
            ),
            # A memory namespace purge is one bounded provider operation.
            (
                "providers.operation_seconds",
                2 * self.providers.operation_seconds,
                "outbox memory_purge lease_seconds",
                self.outbox.policies["memory_purge"].lease_seconds,
            ),
            (
                "objects.timeout",
                2 * self.objects.timeout,
                "outbox checkpoint_cleanup lease_seconds",
                self.outbox.policies["checkpoint_cleanup"].lease_seconds,
            ),
            # Draining workers hand off before shutdown stops waiting for them.
            ("worker.drain_seconds", worker.drain_seconds, "server.shutdown_timeout", self.server.shutdown_timeout),
            # A child result, its output plus the envelope naming it, always fits the parent's empty inbox.
            ("worker.output_bytes", worker.output_bytes + 65536, "control.inbox_bytes", control.inbox_bytes),
            # A renewal due halfway to a hosted sandbox's expiry finishes before it: the pass that just missed it may
            # still be renewing others, then the next waits one interval, calls and publishes.
            (
                "environments.scan_seconds + 2 * environments.renewal_seconds",
                self.environments.scan_seconds + 2 * self.environments.renewal_seconds + PUBLISH_SECONDS,
                "half the renewal horizon",
                RENEWAL_HORIZON_SECONDS / 2,
            ),
        )
        for inner, inner_value, outer, outer_value in nested:
            if inner_value >= outer_value:
                raise ValueError(f"{inner} (with its margin: {inner_value}) must stay below {outer} ({outer_value})")
        return self


def load_settings(path: Path | None = None, *, extensions: Mapping[str, type[Section]] = {}) -> Settings:
    outbound_tls_verify()
    forward_context_headers_default()
    selected = path or (Path(os.environ["A13N_SETTINGS_FILE"]) if "A13N_SETTINGS_FILE" in os.environ else None)
    values: dict[str, Any] = tomllib.loads(selected.read_text()) if selected else {}
    known = set(Settings.model_fields) - {"extensions"}
    if shadowed := known & set(extensions):
        raise ValueError(f"Distribution settings sections shadow core sections: {sorted(shadowed)}")
    for name, value in os.environ.items():
        if not name.startswith("A13N_") or name in {
            "A13N_SETTINGS_FILE",
            "A13N_GOOGLE_AI_PLAN_CLIENT_ID",
            "A13N_GOOGLE_AI_PLAN_CLIENT_SECRET",
            OUTBOUND_TLS_VERIFY_ENV,
            FORWARD_CONTEXT_HEADERS_ENV,
            OTLP_TRACES_MAX_REQUEST_BYTES_ENV,
        }:
            continue
        parts = name.removeprefix("A13N_").lower().split("__")
        if len(parts) != 2 or parts[0] not in known | set(extensions):
            raise ValueError(f"Unknown Service setting: {name}")
        section = values.setdefault(parts[0], {})
        if not isinstance(section, dict):
            raise ValueError(f"Invalid configuration section: {parts[0]}")
        # A scalar Boolean in the environment is spelled without JSON quotes.
        if parts == ["providers", "auto_prompt_cache"] and value.strip() in ("true", "false"):
            section[parts[1]] = value.strip() == "true"
        else:
            section[parts[1]] = value
    # Shared Harness defaults only supply a complete deployment registration; do not mix sources.
    provider_settings = values.get("providers", {})
    google_fields = ("google_ai_plan_client_id", "google_ai_plan_client_secret")
    if isinstance(provider_settings, dict) and not any(field in provider_settings for field in google_fields):
        for field in google_fields:
            if (value := os.environ.get(f"A13N_{field.upper()}")) is not None:
                values.setdefault("providers", {})[field] = value
    unknown = set(values) - known - set(extensions)
    if unknown:
        raise ValueError(f"Unknown Service settings sections: {sorted(unknown)}")
    declared = {name: kind.model_validate(values.pop(name, {})) for name, kind in extensions.items()}
    return Settings.model_validate({**values, "extensions": declared})
