"""Azure Key Vault Secrets with fixed Azure Public Cloud origins."""

import os
import re
from collections.abc import Mapping
from typing import Annotated, Literal
from uuid import UUID

from pydantic import Field, RootModel, SecretStr

from a13n_service.providers.secret_stores._http import (
    LoginCache,
    Model,
    Stateless,
    bearer,
    check,
    error_object,
    object_field,
    object_json,
    path_segment,
    request,
    select_value,
    token_duration,
)
from a13n_service.providers.secret_stores._identity import Metadata, metadata, read_token_file
from a13n_service.providers.secret_stores._scope import flat_name, flat_scope, scoped_flat
from a13n_service.providers.secret_stores.definition import BackendContext, SecretSelector, SecretStoreError

_LOGIN = "https://login.microsoftonline.com"
_RESOURCE = "https://vault.azure.net"
_VERSION = r"[0-9a-fA-F]{32}"
AzureName = Annotated[str, Field(pattern=r"^[0-9a-zA-Z-]{1,127}$")]


class AzureConfig(Model):
    vault: str = Field(pattern=r"^[a-zA-Z0-9-]{3,24}$")
    key_prefix: AzureName | None = None


class AzureClientCredentials(Model):
    mode: Literal["client_credentials"]
    tenant_id: UUID
    client_id: UUID
    client_secret: SecretStr


class AzureAmbient(Model):
    mode: Literal["ambient"]
    client_id: UUID | None = None


class AzureCredential(RootModel[Annotated[AzureClientCredentials | AzureAmbient, Field(discriminator="mode")]]):
    pass


class AzureKeyVault:
    type = "azure_key_vault"
    configuration_model = AzureConfig
    credential_model = AzureCredential
    requires_field = False

    def __init__(self) -> None:
        self.cache: LoginCache[str] = LoginCache()

    def profile_scope(self, template: str | None, bindings: Mapping[str, str], workspace_id: str | None) -> str | None:
        return flat_scope(template, bindings, workspace_id, azure=True)

    def validate_configuration(self, config: AzureConfig, credential: AzureCredential, context: BackendContext) -> None:
        if isinstance(credential.root, AzureAmbient) and context.profile_scope is None:
            raise SecretStoreError("secret_access_denied")
        scoped_flat("x", config.key_prefix, context.profile_scope, azure=True)

    def validate_selector(self, selector: SecretSelector) -> None:
        flat_name(selector.key, azure=True)
        if selector.version is not None and not re.fullmatch(_VERSION, str(selector.version)):
            raise SecretStoreError("secret_format_invalid")

    def open_backend(self, config: AzureConfig, credential: AzureCredential, context: BackendContext) -> "AzureBackend":
        self.validate_configuration(config, credential, context)
        return AzureBackend(config, credential.root, context, self)


def _operator_id(value: str | None) -> str:
    try:
        if value is not None:
            return str(UUID(value))
    except ValueError:
        pass
    raise SecretStoreError("secret_access_denied")


class AzureBackend(Stateless):
    def __init__(
        self,
        config: AzureConfig,
        auth: AzureClientCredentials | AzureAmbient,
        context: BackendContext,
        definition: AzureKeyVault,
    ):
        self.config, self.auth, self.context, self.definition = config, auth, context, definition
        self.origin = f"https://{config.vault.lower()}.vault.azure.net"

    async def _entra(self, tenant_id: str, client_id: str, fields: dict[str, str]) -> dict:
        response = await request(
            self.context,
            _LOGIN,
            "POST",
            f"/{tenant_id}/oauth2/v2.0/token",
            data={
                "grant_type": "client_credentials",
                "scope": f"{_RESOURCE}/.default",
                "client_id": client_id,
                **fields,
            },
        )
        check(response)
        return object_json(response.content)

    async def _login(self) -> tuple[str, float]:
        auth = self.auth
        if isinstance(auth, AzureClientCredentials):
            body = await self._entra(
                str(auth.tenant_id), str(auth.client_id), {"client_secret": auth.client_secret.get_secret_value()}
            )
        elif file := os.getenv("AZURE_FEDERATED_TOKEN_FILE"):
            tenant_id = _operator_id(os.getenv("AZURE_TENANT_ID"))
            client_id = (
                str(auth.client_id) if auth.client_id is not None else _operator_id(os.getenv("AZURE_CLIENT_ID"))
            )
            body = await self._entra(
                tenant_id,
                client_id,
                {
                    "client_assertion_type": "urn:ietf:params:oauth:client-assertion-type:jwt-bearer",
                    "client_assertion": await read_token_file(file),
                },
            )
        else:
            params = {"api-version": "2018-02-01", "resource": _RESOURCE}
            if auth.client_id is not None:
                params["client_id"] = str(auth.client_id)
            body = await metadata(
                self.context,
                Metadata.AZURE,
                "/metadata/identity/oauth2/token",
                headers={"Metadata": "true"},
                params=params,
            )
        return bearer(body.get("access_token")), token_duration(body.get("expires_in"))

    async def _call(self, path: str, *, lookup: bool = False, params: Mapping[str, str] | None = None) -> dict:
        token = await self.definition.cache.get(self.context, self._login)
        response = await request(
            self.context,
            self.origin,
            "GET",
            path,
            headers={"Authorization": f"Bearer {token}"},
            params={"api-version": "7.4", **(params or {})},
            read_statuses=frozenset({403}) if lookup else frozenset(),
        )
        if lookup and response.status_code == 403:
            error = error_object(response).get("error")
            inner = error.get("innererror") if isinstance(error, dict) else None
            if isinstance(inner, dict) and inner.get("code") == "SecretDisabled":
                raise SecretStoreError("secret_not_found")
        if response.status_code in {401, 403}:
            self.definition.cache.invalidate(self.context, token)
        check(response, lookup=lookup)
        return object_json(response.content)

    async def resolve(self, selector: SecretSelector) -> SecretStr:
        self.definition.validate_selector(selector)
        name = scoped_flat(selector.key, self.config.key_prefix, self.context.profile_scope, azure=True)
        path = f"/secrets/{path_segment(name)}"
        if selector.version is not None:
            path += f"/{path_segment(selector.version)}"
        body = await self._call(path, lookup=True)
        attrs = object_field(body.get("attributes", {}))
        if attrs.get("enabled") is False:
            raise SecretStoreError("secret_not_found")
        return select_value(body.get("value"), selector.field)

    async def probe(self) -> None:
        await self._call("/secrets", params={"maxresults": "1"})
