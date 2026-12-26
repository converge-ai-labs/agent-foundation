"""1Password Connect, with field selection shared by the native SDK worker."""

import base64
import json
import re
from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Annotated, Literal

from pydantic import AfterValidator, Field, SecretStr

from a13n_service.providers.secret_stores._http import (
    Model,
    Origin,
    Stateless,
    Token,
    allow_custom,
    check,
    object_field,
    object_json,
    request,
    text_field,
)
from a13n_service.providers.secret_stores._scope import container_scope, scope_container
from a13n_service.providers.secret_stores.definition import BackendContext, SecretSelector, SecretStoreError

ITEM_ID = re.compile(r"[a-z0-9]{26}")
ItemID = Annotated[str, Field(pattern=r"^[a-z0-9]{26}$")]
_CLOUD_ACCOUNT = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?\.1password\.(?:com|ca|eu)", re.I | re.A)


def _unique_token_object(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result: dict[str, object] = {}
    fields: set[str] = set()
    for name, value in pairs:
        field_name = name.casefold()
        if field_name in fields:
            raise ValueError("Duplicate service account token field")
        fields.add(field_name)
        result[name] = value
    return result


def _cloud_service_account(token: SecretStr) -> SecretStr:
    # The SDK uses the account address embedded in the token, even without a URL config field.
    value = token.get_secret_value()
    encoded = value.removeprefix("ops_")
    if encoded == value or len(encoded) % 4 == 1 or re.fullmatch(r"[A-Za-z0-9+/]+", encoded) is None:
        raise ValueError("Expected a 1Password cloud service account token")
    try:
        raw = base64.b64decode(encoded + "=" * (-len(encoded) % 4), validate=True)
        decoded = json.loads(raw.decode("utf-8"), object_pairs_hook=_unique_token_object)
    except (ValueError, RecursionError):
        raise ValueError("Expected a 1Password cloud service account token") from None
    address = decoded.get("signInAddress") if isinstance(decoded, dict) else None
    if not isinstance(address, str):
        raise ValueError("Expected a 1Password cloud account address")
    host = address.removeprefix("https://").removesuffix("/") if address.startswith("https://") else address
    if _CLOUD_ACCOUNT.fullmatch(host) is None:
        raise ValueError("Expected a 1Password cloud account address")
    return token


CloudServiceAccountToken = Annotated[Token, AfterValidator(_cloud_service_account)]


@dataclass(frozen=True, slots=True)
class ItemField:
    id: str
    label: str
    section_id: str | None
    kind: str
    value: object = field(repr=False)


def field_parts(field: str | None) -> tuple[str | None, str]:
    if field is None:
        raise SecretStoreError("secret_field_missing")
    parts = field.split(".")
    if len(parts) not in {1, 2} or any(not part or part != part.strip() or "/" in part for part in parts):
        raise SecretStoreError("secret_format_invalid")
    return (None if len(parts) == 1 else parts[0]), parts[-1]


def extract_field(selector: str | None, fields: Sequence[ItemField], sections: Mapping[str, str]) -> str:
    section, name = field_parts(selector)
    matches = [
        candidate
        for candidate in fields
        if name in (candidate.id, candidate.label)
        and (
            section is None
            or (
                candidate.section_id is not None
                and section
                in (
                    candidate.section_id,
                    sections.get(candidate.section_id),
                )
            )
        )
    ]
    if not matches:
        raise SecretStoreError("secret_field_missing")
    if len(matches) != 1 or matches[0].kind.casefold() in {"otp", "totp", "hotp"}:
        raise SecretStoreError("secret_format_invalid")
    return text_field(matches[0].value)


class OnePasswordConfig(Model):
    vault_id: ItemID | None = None


class OnePasswordConnectConfig(OnePasswordConfig):
    url: Origin


class OnePasswordToken(Model):
    mode: Literal["token"]
    token: Token


class OnePasswordDefinition:
    requires_field = True
    credential_model = OnePasswordToken

    def profile_scope(self, template: str | None, bindings: Mapping[str, str], workspace_id: str | None) -> str | None:
        return container_scope(template, bindings, workspace_id, ITEM_ID)

    def validate_selector(self, selector: SecretSelector) -> None:
        if ITEM_ID.fullmatch(selector.key) is None or selector.version is not None:
            raise SecretStoreError("secret_format_invalid")
        field_parts(selector.field)


class OnePasswordConnect(OnePasswordDefinition):
    type = "onepassword_connect"
    configuration_model = OnePasswordConnectConfig

    def validate_configuration(
        self, config: OnePasswordConnectConfig, credential: OnePasswordToken, context: BackendContext
    ) -> None:
        allow_custom(config.url, context)
        scope_container(config.vault_id, context)

    def open_backend(
        self, config: OnePasswordConnectConfig, credential: OnePasswordToken, context: BackendContext
    ) -> "ConnectBackend":
        self.validate_configuration(config, credential, context)
        return ConnectBackend(config, credential, context, self)


def _connect_fields(body: dict) -> tuple[list[ItemField], dict[str, str]]:
    raw_fields, raw_sections = body.get("fields"), body.get("sections", [])
    if not isinstance(raw_fields, list) or not isinstance(raw_sections, list):
        raise SecretStoreError("secret_format_invalid")
    fields = []
    for raw in raw_fields:
        item = object_field(raw)
        section = item.get("section")
        fields.append(
            ItemField(
                text_field(item.get("id")),
                text_field(item.get("label", "")),
                text_field(object_field(section).get("id")) if section is not None else None,
                text_field(item.get("type")),
                item.get("value"),
            )
        )
    sections = {
        text_field(section.get("id")): text_field(section.get("label", ""))
        for raw in raw_sections
        if (section := object_field(raw))
    }
    return fields, sections


class ConnectBackend(Stateless):
    def __init__(
        self,
        config: OnePasswordConnectConfig,
        credential: OnePasswordToken,
        context: BackendContext,
        definition: OnePasswordConnect,
    ):
        self.config, self.credential, self.context, self.definition = config, credential, context, definition
        self.vault = scope_container(config.vault_id, context)
        self.vault_path = f"/v1/vaults/{self.vault}"

    async def _call(self, path: str, *, lookup: bool = False) -> dict:
        response = await request(
            self.context,
            self.config.url,
            "GET",
            path,
            configured=True,
            headers={"Authorization": f"Bearer {self.credential.token.get_secret_value()}"},
        )
        check(response, lookup=lookup)
        return object_json(response.content)

    async def resolve(self, selector: SecretSelector) -> SecretStr:
        self.definition.validate_selector(selector)
        body = await self._call(f"{self.vault_path}/items/{selector.key}", lookup=True)
        if (
            object_field(body.get("vault")).get("id") != self.vault
            or body.get("id") != selector.key
            or body.get("state") in ("ARCHIVED", "DELETED")
        ):
            raise SecretStoreError("secret_not_found")
        fields, sections = _connect_fields(body)
        return SecretStr(extract_field(selector.field, fields, sections))

    async def probe(self) -> None:
        if (await self._call(self.vault_path)).get("id") != self.vault:
            raise SecretStoreError("secret_access_denied")
