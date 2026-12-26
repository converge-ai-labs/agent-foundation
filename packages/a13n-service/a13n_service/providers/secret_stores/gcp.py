"""Google Secret Manager over its global REST API."""

import asyncio
import re
from base64 import b64decode
from collections.abc import Mapping
from time import time
from typing import Annotated, Literal

from pydantic import ConfigDict, Field, RootModel, SecretStr

from a13n_service.providers.secret_stores._http import (
    LoginCache,
    Model,
    Stateless,
    bearer,
    check,
    object_field,
    object_json,
    path_segment,
    request,
    select_value,
    text_field,
    token_duration,
)
from a13n_service.providers.secret_stores._identity import Metadata, metadata
from a13n_service.providers.secret_stores._scope import flat_name, flat_scope, scoped_flat
from a13n_service.providers.secret_stores.definition import BackendContext, SecretSelector, SecretStoreError

_API = "https://secretmanager.googleapis.com"
_OAUTH = "https://oauth2.googleapis.com"
_SCOPE = "https://www.googleapis.com/auth/cloud-platform"
_TOKEN_URI = "https://oauth2.googleapis.com/token"
Name = Annotated[str, Field(pattern=r"^[A-Za-z0-9_-]{1,255}$")]


class GcpConfig(Model):
    project: str = Field(pattern=r"^(?:[a-z][a-z0-9-]{4,28}[a-z0-9]|[0-9]{1,32})$")
    key_prefix: Name | None = None


class ServiceAccount(Model):
    # Accept the additional informational fields in Google's downloaded key document.
    model_config = ConfigDict(extra="ignore", frozen=True, hide_input_in_errors=True)
    type: Literal["service_account"]
    client_email: str = Field(pattern=r"^[A-Za-z0-9_.-]+@[a-z0-9.-]+\.gserviceaccount\.com$", max_length=256)
    private_key: SecretStr
    private_key_id: str | None = Field(default=None, pattern=r"^[A-Za-z0-9_-]{1,128}$")
    token_uri: Literal["https://oauth2.googleapis.com/token"] = _TOKEN_URI


class GcpKey(Model):
    mode: Literal["service_account"]
    service_account: ServiceAccount


class GcpAmbient(Model):
    mode: Literal["ambient"]


class GcpCredential(RootModel[Annotated[GcpKey | GcpAmbient, Field(discriminator="mode")]]):
    pass


def _assertion(account: ServiceAccount) -> str:
    import jwt

    now = int(time())
    try:
        return jwt.encode(
            {"iss": account.client_email, "scope": _SCOPE, "aud": _TOKEN_URI, "iat": now, "exp": now + 300},
            account.private_key.get_secret_value(),
            algorithm="RS256",
            headers={"kid": account.private_key_id} if account.private_key_id is not None else None,
        )
    except (jwt.PyJWTError, ValueError, TypeError):
        raise SecretStoreError("secret_format_invalid") from None


class GcpSecretManager:
    type = "gcp_secret_manager"
    configuration_model = GcpConfig
    credential_model = GcpCredential
    requires_field = False

    def __init__(self) -> None:
        self.cache: LoginCache[str] = LoginCache()

    def profile_scope(self, template: str | None, bindings: Mapping[str, str], workspace_id: str | None) -> str | None:
        return flat_scope(template, bindings, workspace_id)

    def validate_configuration(self, config: GcpConfig, credential: GcpCredential, context: BackendContext) -> None:
        if isinstance(credential.root, GcpAmbient) and context.profile_scope is None:
            raise SecretStoreError("secret_access_denied")
        scoped_flat("x", config.key_prefix, context.profile_scope)

    def validate_selector(self, selector: SecretSelector) -> None:
        flat_name(selector.key)
        if selector.version is not None and not re.fullmatch(r"(?:[1-9][0-9]*|latest)", str(selector.version)):
            raise SecretStoreError("secret_format_invalid")

    def open_backend(self, config: GcpConfig, credential: GcpCredential, context: BackendContext) -> "GcpBackend":
        self.validate_configuration(config, credential, context)
        return GcpBackend(config, credential.root, context, self)


class GcpBackend(Stateless):
    def __init__(
        self, config: GcpConfig, auth: GcpKey | GcpAmbient, context: BackendContext, definition: GcpSecretManager
    ):
        self.config, self.auth, self.context, self.definition = config, auth, context, definition
        self.project_path = f"/v1/projects/{config.project}/secrets"

    async def _login(self) -> tuple[str, float]:
        if isinstance(self.auth, GcpKey):
            assertion = await asyncio.to_thread(_assertion, self.auth.service_account)
            response = await request(
                self.context,
                _OAUTH,
                "POST",
                "/token",
                data={
                    "grant_type": "urn:ietf:params:oauth:grant-type:jwt-bearer",
                    "assertion": assertion,
                },
            )
            check(response)
            body = object_json(response.content)
        else:
            body = await metadata(
                self.context,
                Metadata.GCP,
                "/computeMetadata/v1/instance/service-accounts/default/token",
                headers={"Metadata-Flavor": "Google"},
            )
        return bearer(body.get("access_token")), token_duration(body.get("expires_in"))

    async def _call(self, path: str, *, lookup: bool = False, params: Mapping[str, str] | None = None) -> dict:
        token = await self.definition.cache.get(self.context, self._login)
        response = await request(
            self.context, _API, "GET", path, headers={"Authorization": f"Bearer {token}"}, params=params
        )
        if response.status_code in {401, 403}:
            self.definition.cache.invalidate(self.context, token)
        check(response, lookup=lookup)
        return object_json(response.content)

    async def resolve(self, selector: SecretSelector) -> SecretStr:
        self.definition.validate_selector(selector)
        name = scoped_flat(selector.key, self.config.key_prefix, self.context.profile_scope)
        version = path_segment(selector.version if selector.version is not None else "latest")
        body = await self._call(f"{self.project_path}/{path_segment(name)}/versions/{version}:access", lookup=True)
        data = text_field(object_field(body.get("payload")).get("data"))
        try:
            value = b64decode(data, validate=True).decode()
        except ValueError:
            raise SecretStoreError("secret_format_invalid") from None
        return select_value(value, selector.field)

    async def probe(self) -> None:
        await self._call(self.project_path, params={"pageSize": "1"})
