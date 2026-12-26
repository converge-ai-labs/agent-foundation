"""Read a raw, unexpanded Doppler secret from one project and config."""

import re
from collections.abc import Mapping
from typing import Annotated, Literal

from pydantic import Field, SecretStr

from a13n_service.providers.secret_stores._http import (
    Model,
    Stateless,
    Token,
    check,
    object_field,
    object_json,
    request,
    select_value,
)
from a13n_service.providers.secret_stores._scope import container_scope, scope_container
from a13n_service.providers.secret_stores.definition import BackendContext, SecretSelector, SecretStoreError

_API = "https://api.doppler.com"
_CONFIG = r"[a-z0-9][a-z0-9_-]{0,127}"
Slug = Annotated[str, Field(pattern=f"^{_CONFIG}$")]


class DopplerConfig(Model):
    project: Slug
    config: Slug | None = None


class DopplerCredential(Model):
    mode: Literal["token"]
    token: Token


class Doppler:
    type = "doppler"
    configuration_model = DopplerConfig
    credential_model = DopplerCredential
    requires_field = False

    def profile_scope(self, template: str | None, bindings: Mapping[str, str], workspace_id: str | None) -> str | None:
        return container_scope(template, bindings, workspace_id, re.compile(_CONFIG))

    def validate_configuration(
        self, config: DopplerConfig, credential: DopplerCredential, context: BackendContext
    ) -> None:
        scope_container(config.config, context)

    def validate_selector(self, selector: SecretSelector) -> None:
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]{0,254}", selector.key) or selector.version is not None:
            raise SecretStoreError("secret_format_invalid")

    def open_backend(
        self, config: DopplerConfig, credential: DopplerCredential, context: BackendContext
    ) -> "DopplerBackend":
        return DopplerBackend(config.project, scope_container(config.config, context), credential, context, self)


class DopplerBackend(Stateless):
    def __init__(
        self, project: str, config: str, credential: DopplerCredential, context: BackendContext, definition: Doppler
    ):
        self.project, self.config, self.credential, self.context, self.definition = (
            project,
            config,
            credential,
            context,
            definition,
        )

    async def _call(self, path: str, *, name: str | None = None) -> dict:
        params = {"project": self.project, "config": self.config}
        if name is not None:
            params["name"] = name
        response = await request(
            self.context,
            _API,
            "GET",
            path,
            params=params,
            headers={"Authorization": f"Bearer {self.credential.token.get_secret_value()}"},
        )
        check(response, lookup=name is not None)
        return object_json(response.content)

    async def resolve(self, selector: SecretSelector) -> SecretStr:
        self.definition.validate_selector(selector)
        body = await self._call("/v3/configs/config/secret", name=selector.key)
        if body.get("name") != selector.key:
            raise SecretStoreError("secret_not_found")
        if body.get("rawVisibility") in ("restricted", "masked"):
            raise SecretStoreError("secret_access_denied")
        return select_value(object_field(body.get("value")).get("raw"), selector.field)

    async def probe(self) -> None:
        await self._call("/v3/configs/config")
