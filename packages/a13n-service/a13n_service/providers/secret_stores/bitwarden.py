"""Bitwarden Secrets Manager backed by a project-scoped one-shot native client."""

import re
from collections.abc import Mapping
from typing import Annotated, Literal
from urllib.parse import urlsplit, urlunsplit
from uuid import UUID

from pydantic import AfterValidator, Field, SecretStr, model_validator

from a13n_service.providers.secret_stores._http import Model, Stateless, Token, allow_custom, text_field
from a13n_service.providers.secret_stores._scope import canonical_uuid, container_scope, scope_container
from a13n_service.providers.secret_stores._sdk_process import run_worker
from a13n_service.providers.secret_stores.definition import (
    BackendContext,
    SecretSelector,
    SecretStoreError,
    normalize_origin,
    safe_path,
)

_UUID = re.compile(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}")


def _origin(endpoint: str) -> str:
    parts = urlsplit(endpoint)
    return urlunsplit((parts.scheme, parts.netloc, "", "", ""))


def _endpoint(value: str) -> str:
    parsed = urlsplit(value)
    if parsed.scheme != "https" or "?" in value or "#" in value or any(char.isspace() for char in value):
        raise ValueError("Expected a Bitwarden HTTPS base URL without a query or fragment")
    origin = normalize_origin(_origin(value))
    path = parsed.path.removesuffix("/")
    return origin + ("/" + safe_path(path[1:]) if path else "")


BitwardenEndpoint = Annotated[str, Field(max_length=2048), AfterValidator(_endpoint)]


class BitwardenConfig(Model):
    organization_id: UUID
    project_id: UUID | None = None
    region: Literal["us", "eu"] = "us"
    api_url: BitwardenEndpoint | None = None
    identity_url: BitwardenEndpoint | None = None

    @model_validator(mode="after")
    def endpoints(self) -> "BitwardenConfig":
        if (self.api_url is None) != (self.identity_url is None):
            raise ValueError("Supply both Bitwarden origins to use a custom server")
        return self


class BitwardenToken(Model):
    mode: Literal["token"]
    token: Token


class BitwardenSM:
    type = "bitwarden_sm"
    configuration_model = BitwardenConfig
    credential_model = BitwardenToken
    requires_field = False

    def profile_scope(self, template: str | None, bindings: Mapping[str, str], workspace_id: str | None) -> str | None:
        return container_scope(template, bindings, workspace_id, _UUID)

    def validate_configuration(
        self, config: BitwardenConfig, credential: BitwardenToken, context: BackendContext
    ) -> None:
        scope_container(str(config.project_id) if config.project_id is not None else None, context)
        for endpoint in (config.api_url, config.identity_url):
            if endpoint is not None:
                allow_custom(_origin(endpoint), context, https=True)

    def validate_selector(self, selector: SecretSelector) -> None:
        canonical_uuid(selector.key)
        if selector.field is not None or selector.version is not None:
            raise SecretStoreError("secret_format_invalid")

    def open_backend(
        self, config: BitwardenConfig, credential: BitwardenToken, context: BackendContext
    ) -> "BitwardenBackend":
        self.validate_configuration(config, credential, context)
        return BitwardenBackend(config, credential, context, self)


class BitwardenBackend(Stateless):
    def __init__(
        self, config: BitwardenConfig, credential: BitwardenToken, context: BackendContext, definition: BitwardenSM
    ):
        self.config, self.credential, self.context, self.definition = config, credential, context, definition
        self.project = scope_container(str(config.project_id) if config.project_id is not None else None, context)
        suffix = "com" if config.region == "us" else "eu"
        self.origins = (
            config.api_url or f"https://api.bitwarden.{suffix}",
            config.identity_url or f"https://identity.bitwarden.{suffix}",
        )

    async def _call(self, item_id: str | None) -> str | None:
        api, identity = self.origins
        return await run_worker(
            self.context,
            {
                "backend": "bitwarden_sm",
                "token": self.credential.token.get_secret_value(),
                "api_url": api,
                "identity_url": identity,
                "organization_id": str(self.config.organization_id),
                "project_id": self.project,
                "item_id": item_id,
            },
            origins=(_origin(api), _origin(identity)),
            configured=self.config.api_url is not None,
        )

    async def resolve(self, selector: SecretSelector) -> SecretStr:
        self.definition.validate_selector(selector)
        return SecretStr(text_field(await self._call(selector.key)))

    async def probe(self) -> None:
        await self._call(None)
