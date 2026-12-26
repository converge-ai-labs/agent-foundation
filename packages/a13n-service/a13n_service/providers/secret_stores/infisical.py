"""Infisical v4 shared secrets with imports and expansion disabled."""

import re
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, RootModel, SecretStr, field_validator

from a13n_service.providers.secret_stores._http import (
    LoginCache,
    Model,
    Origin,
    Stateless,
    Token,
    allow_custom,
    bearer,
    check,
    object_field,
    object_json,
    path_segment,
    request,
    select_value,
    token_duration,
)
from a13n_service.providers.secret_stores.definition import BackendContext, SecretSelector, SecretStoreError, safe_path

_CLOUD = frozenset({"https://app.infisical.com", "https://us.infisical.com", "https://eu.infisical.com"})
_FOLDER = re.compile(r"[A-Za-z0-9_-]{1,255}")


class InfisicalConfig(Model):
    url: Origin = "https://app.infisical.com"
    project_id: UUID
    environment: str = Field(pattern=r"^[A-Za-z0-9_-]{1,64}$")
    secret_path: str = Field(default="/", max_length=2048)

    @field_validator("secret_path")
    @classmethod
    def canonical_folder(cls, value: str) -> str:
        if value == "/" or (value.startswith("/") and all(_FOLDER.fullmatch(part) for part in value[1:].split("/"))):
            return value
        raise ValueError("Expected an absolute Infisical folder path")


class InfisicalUniversal(Model):
    mode: Literal["universal_auth"]
    client_id: UUID
    client_secret: SecretStr


class InfisicalToken(Model):
    mode: Literal["token"]
    token: Token


class InfisicalCredential(RootModel[Annotated[InfisicalUniversal | InfisicalToken, Field(discriminator="mode")]]):
    pass


class Infisical:
    type = "infisical"
    configuration_model = InfisicalConfig
    credential_model = InfisicalCredential
    requires_field = False

    def __init__(self) -> None:
        self.cache: LoginCache[str] = LoginCache()

    def validate_configuration(
        self, config: InfisicalConfig, credential: InfisicalCredential, context: BackendContext
    ) -> None:
        if config.url not in _CLOUD:
            allow_custom(config.url, context)
        if context.profile_scope is not None:
            try:
                profile = safe_path(context.profile_scope)
            except ValueError:
                raise SecretStoreError("secret_format_invalid") from None
            if not all(_FOLDER.fullmatch(part) for part in profile.split("/")):
                raise SecretStoreError("secret_format_invalid")

    def validate_selector(self, selector: SecretSelector) -> None:
        if "/" in selector.key or ":" in selector.key or len(selector.key) > 255:
            raise SecretStoreError("secret_format_invalid")
        if selector.version is not None and not re.fullmatch(r"[1-9][0-9]{0,15}", str(selector.version)):
            raise SecretStoreError("secret_format_invalid")

    def open_backend(
        self, config: InfisicalConfig, credential: InfisicalCredential, context: BackendContext
    ) -> "InfisicalBackend":
        self.validate_configuration(config, credential, context)
        return InfisicalBackend(config, credential.root, context, self)


class InfisicalBackend(Stateless):
    def __init__(
        self,
        config: InfisicalConfig,
        auth: InfisicalUniversal | InfisicalToken,
        context: BackendContext,
        definition: Infisical,
    ):
        self.config, self.auth, self.context, self.definition = config, auth, context, definition
        self.folder = (
            config.secret_path.rstrip("/") + "/" + context.profile_scope
            if context.profile_scope is not None
            else config.secret_path
        )

    async def _login(self) -> tuple[str, float]:
        auth = self.auth
        assert isinstance(auth, InfisicalUniversal)
        response = await request(
            self.context,
            self.config.url,
            "POST",
            "/api/v1/auth/universal-auth/login",
            configured="url" in self.config.model_fields_set,
            json_body={
                "clientId": str(auth.client_id),
                "clientSecret": auth.client_secret.get_secret_value(),
            },
        )
        check(response)
        body = object_json(response.content)
        return bearer(body.get("accessToken")), token_duration(body.get("expiresIn"))

    async def _call(self, path: str, *, lookup: bool = False, **params: str) -> dict:
        token = (
            self.auth.token.get_secret_value()
            if isinstance(self.auth, InfisicalToken)
            else await self.definition.cache.get(self.context, self._login)
        )
        response = await request(
            self.context,
            self.config.url,
            "GET",
            path,
            configured="url" in self.config.model_fields_set,
            headers={"Authorization": f"Bearer {token}"},
            params={
                "projectId": str(self.config.project_id),
                "environment": self.config.environment,
                "secretPath": self.folder,
                "includeImports": "false",
                "expandSecretReferences": "false",
                **params,
            },
        )
        if response.status_code in {401, 403}:
            self.definition.cache.invalidate(self.context, token)
        check(response, lookup=lookup)
        return object_json(response.content)

    async def resolve(self, selector: SecretSelector) -> SecretStr:
        self.definition.validate_selector(selector)
        version = {"version": str(selector.version)} if selector.version is not None else {}
        body = await self._call(f"/api/v4/secrets/{path_segment(selector.key)}", lookup=True, type="shared", **version)
        secret = object_field(body.get("secret"))
        if (
            secret.get("workspace"),
            secret.get("environment"),
            secret.get("secretPath"),
            secret.get("secretKey"),
            secret.get("type"),
        ) != (str(self.config.project_id), self.config.environment, self.folder, selector.key, "shared"):
            raise SecretStoreError("secret_not_found")
        if secret.get("secretValueHidden") is not False:
            raise SecretStoreError("secret_access_denied")
        return select_value(secret.get("secretValue"), selector.field)

    async def probe(self) -> None:
        await self._call(
            "/api/v4/secrets", viewSecretValue="false", recursive="false", includePersonalOverrides="false"
        )
