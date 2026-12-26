"""HashiCorp Vault and OpenBao KV v2 over origin-pinned, bounded HTTP."""

from __future__ import annotations

import asyncio
import json
import os
import stat
from collections.abc import Awaitable, Callable
from pathlib import Path
from time import monotonic
from typing import Annotated, Any, Literal
from urllib.parse import quote

import httpx2
from a13n_harness.providers.endpoint_policy import EndpointPolicyError
from a13n_harness.providers.http_transport import EnvironmentProxyClient
from a13n_harness.providers.ssrf import PrivateNetworkError
from pydantic import BaseModel, ConfigDict, Field, RootModel, SecretStr, field_validator

from a13n_service.infra.errors import ServiceError
from a13n_service.infra.outbound import fetch_private, open_http
from a13n_service.infra.ttl_cache import TTLCache
from a13n_service.providers.secret_stores.definition import (
    BackendContext,
    SecretPath,
    SecretSelector,
    SecretStoreError,
    normalize_origin,
)

_MAX_RESPONSE_BYTES = 256 * 1024
_MAX_TOKEN_BYTES = 16 * 1024


class _Model(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", hide_input_in_errors=True)


class VaultConfig(_Model):
    url: str = Field(max_length=2048)
    mount: SecretPath = "secret"
    namespace: SecretPath | None = None
    key_prefix: SecretPath | None = None

    @field_validator("url")
    @classmethod
    def origin(cls, value: str) -> str:
        return normalize_origin(value)

    @field_validator("namespace")
    @classmethod
    def valid_header(cls, value: str | None) -> str | None:
        if value is not None and not value.isascii():
            raise ValueError("Vault namespaces must be ASCII")
        return value


class VaultToken(_Model):
    mode: Literal["token"]
    token: SecretStr

    @field_validator("token")
    @classmethod
    def valid_token(cls, value: SecretStr) -> SecretStr:
        if not _is_token(value.get_secret_value()):
            raise ValueError("Malformed Vault token")
        return value


class VaultAppRole(_Model):
    mode: Literal["approle"]
    role_id: SecretStr
    secret_id: SecretStr
    auth_mount: SecretPath = "approle"


class VaultKubernetes(_Model):
    mode: Literal["kubernetes"]
    role: str = Field(min_length=1, max_length=256)
    token_file: Path = Path("/var/run/secrets/kubernetes.io/serviceaccount/token")
    auth_mount: SecretPath = "kubernetes"

    @field_validator("token_file")
    @classmethod
    def absolute_token_path(cls, value: Path) -> Path:
        if not value.is_absolute():
            raise ValueError("Vault Kubernetes token file path must be absolute")
        return value


class VaultCredential(RootModel[Annotated[VaultToken | VaultAppRole | VaultKubernetes, Field(discriminator="mode")]]):
    model_config = ConfigDict(frozen=True, hide_input_in_errors=True)


def _is_token(value: str) -> bool:
    return 0 < len(value) <= _MAX_TOKEN_BYTES and all("!" <= c <= "~" for c in value)


def _read_token(path: Path) -> str:
    with open(path, "rb", opener=lambda name, flags: os.open(name, flags | os.O_NONBLOCK)) as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("Vault Kubernetes token file must be a regular file")
        return stream.read(_MAX_TOKEN_BYTES + 1).decode("ascii").strip()


class _LoginCache:
    """Small, per-process login cache. A new store version never reuses its previous login."""

    def __init__(self) -> None:
        self.tokens: TTLCache[str, tuple[int, str]] = TTLCache(maxsize=256, ttl=60)
        self.locks = tuple(asyncio.Lock() for _ in range(32))

    async def token(self, context: BackendContext, login: Callable[[], Awaitable[tuple[str, int]]]) -> str:
        key = context.store_id
        async with self.locks[hash(key) % len(self.locks)]:
            if (cached := self.tokens.get(key)) is not None and cached[0] == context.store_version:
                return cached[1]
            started = monotonic()
            value, duration = await login()
            ttl = min(duration - 1 - (monotonic() - started), 60)
            self.tokens.put(key, (context.store_version, value), ttl=ttl)
            return value

    def invalidate(self, context: BackendContext, value: str) -> None:
        if (cached := self.tokens.get(context.store_id)) and cached[0] == context.store_version and cached[1] == value:
            self.tokens.discard(context.store_id)


class VaultKV2:
    type = "vault_kv2"
    configuration_model = VaultConfig
    credential_model = VaultCredential
    requires_field = True

    def __init__(self) -> None:
        self._cache = _LoginCache()

    def validate_configuration(self, config: VaultConfig, credential: VaultCredential, context: BackendContext) -> None:
        try:
            context.endpoint_policy(config.url, configured=True).validate_syntax(config.url)
        except EndpointPolicyError:
            raise SecretStoreError("secret_store_endpoint_denied") from None
        if isinstance(credential.root, VaultKubernetes) and context.profile_scope is None:
            raise SecretStoreError("secret_access_denied")

    def validate_selector(self, selector: SecretSelector) -> None:
        if selector.field is None:
            raise SecretStoreError("secret_field_missing")
        if isinstance(selector.version, str) and (
            not selector.version.isascii() or not selector.version.isdecimal() or not 0 < int(selector.version) < 2**63
        ):
            raise SecretStoreError("secret_format_invalid")

    def open_backend(self, config: VaultConfig, credential: VaultCredential, context: BackendContext) -> VaultBackend:
        self.validate_configuration(config, credential, context)
        return VaultBackend(config, credential.root, context, self._cache)


class VaultBackend:
    def __init__(
        self,
        config: VaultConfig,
        credential: VaultToken | VaultAppRole | VaultKubernetes,
        context: BackendContext,
        cache: _LoginCache,
    ):
        self.config = config
        self.credential = credential
        self.context = context
        self.cache = cache

    async def _request(
        self,
        client: EnvironmentProxyClient,
        method: str,
        path: str,
        *,
        token: str | None = None,
        fields: dict[str, str] | None = None,
        version: int | None = None,
        secret_read: bool = False,
    ) -> Any:
        headers = {"X-Vault-Namespace": self.config.namespace} if self.config.namespace else {}
        if token is not None:
            headers["X-Vault-Token"] = token
        request = client.build_request(
            method,
            f"{self.config.url}/v1/{path}",
            headers=headers,
            json=fields,
            params={"version": str(version)} if version is not None else None,
        )
        response = await fetch_private(client, request)
        status = response.status_code
        if status in {401, 403}:
            if token is not None and not isinstance(self.credential, VaultToken):
                self.cache.invalidate(self.context, token)
            raise SecretStoreError("secret_access_denied")
        if status == 404 and secret_read:
            raise SecretStoreError("secret_not_found")
        if 300 <= status < 400:
            raise SecretStoreError("secret_store_endpoint_denied")
        if status >= 500 or status in {408, 429}:
            raise SecretStoreError("secret_store_unavailable", retryable=True)
        if not response.is_success:
            raise SecretStoreError("secret_access_denied")
        return json.loads(response.content)

    async def _token(self, client: EnvironmentProxyClient) -> str:
        credential = self.credential
        if isinstance(credential, VaultToken):
            return credential.token.get_secret_value()

        async def login() -> tuple[str, int]:
            if isinstance(credential, VaultAppRole):
                payload = {
                    "role_id": credential.role_id.get_secret_value(),
                    "secret_id": credential.secret_id.get_secret_value(),
                }
            else:
                try:
                    jwt = await asyncio.to_thread(_read_token, credential.token_file)
                except (OSError, ValueError):
                    raise SecretStoreError("secret_access_denied") from None
                if not _is_token(jwt):
                    raise SecretStoreError("secret_access_denied")
                payload = {"jwt": jwt, "role": credential.role}
            result = await self._request(client, "POST", f"auth/{quote(credential.auth_mount)}/login", fields=payload)
            auth = result["auth"]
            token = auth["client_token"]
            ttl = auth.get("lease_duration", 0)
            if not isinstance(token, str) or not _is_token(token) or type(ttl) is not int:
                raise SecretStoreError("secret_format_invalid")
            return token, ttl

        return await self.cache.token(self.context, login)

    async def _operation(self, selector: SecretSelector | None) -> SecretStr | None:
        policy = self.context.endpoint_policy(self.config.url, configured=True)
        timeout = self.context.operation_seconds
        try:
            async with (
                asyncio.timeout(timeout),
                open_http(
                    policy,
                    timeout=timeout,
                    max_bytes=_MAX_RESPONSE_BYTES,
                    origin=self.config.url,
                    direct_only=True,
                ) as client,
            ):
                token = await self._token(client)
                if selector is None:
                    await self._request(client, "GET", "auth/token/lookup-self", token=token)
                    return None
                key = "/".join(
                    part for part in (self.config.key_prefix, self.context.profile_scope, selector.key) if part
                )
                body = await self._request(
                    client,
                    "GET",
                    f"{quote(self.config.mount)}/data/{quote(key)}",
                    token=token,
                    version=int(selector.version) if selector.version is not None else None,
                    secret_read=True,
                )
                data = body["data"]
                metadata = data["metadata"]
                destroyed, deletion_time = metadata["destroyed"], metadata["deletion_time"]
                if type(destroyed) is not bool or not isinstance(deletion_time, str):
                    raise SecretStoreError("secret_format_invalid")
                if destroyed or deletion_time:
                    raise SecretStoreError("secret_not_found")
                fields = data["data"]
                if not isinstance(fields, dict):
                    raise SecretStoreError("secret_format_invalid")
                if selector.field not in fields:
                    raise SecretStoreError("secret_field_missing")
                value = fields[selector.field]
                if not isinstance(value, str):
                    raise SecretStoreError("secret_format_invalid")
                return SecretStr(value)
        except EndpointPolicyError:
            raise SecretStoreError("secret_store_endpoint_denied") from None
        except (TimeoutError, httpx2.TimeoutException):
            raise SecretStoreError("secret_store_timeout", retryable=True) from None
        except httpx2.ConnectError as exc:
            if isinstance(exc.__cause__, PrivateNetworkError):
                raise SecretStoreError("secret_store_endpoint_denied") from None
            raise SecretStoreError("secret_store_unavailable", retryable=True) from None
        except (KeyError, TypeError, ValueError, RecursionError, httpx2.DecodingError, ServiceError):
            raise SecretStoreError("secret_format_invalid") from None
        except httpx2.HTTPError:
            raise SecretStoreError("secret_store_unavailable", retryable=True) from None

    async def resolve(self, selector: SecretSelector) -> SecretStr:
        value = await self._operation(selector)
        assert value is not None
        return value

    async def probe(self) -> None:
        await self._operation(None)

    async def aclose(self) -> None:
        # Each bounded operation owns and closes its client.
        pass
