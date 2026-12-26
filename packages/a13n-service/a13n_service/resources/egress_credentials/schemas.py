"""Write-only credential inputs and nonsecret resource views."""

import ipaddress
import re
from datetime import datetime
from typing import Annotated, Literal

from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    SecretStr,
    StringConstraints,
    field_validator,
    model_validator,
)
from pydantic.experimental.missing_sentinel import MISSING

from a13n_service.infra.errors import PublicInputError
from a13n_service.infra.ids import ObjectId
from a13n_service.providers.secret_stores.definition import SecretSelector
from a13n_service.resources.secret_stores.schemas import StoreId
from a13n_service.resources.secret_stores.value import secret_value


def hostname(value: str) -> str:
    """Envd injection accepts exact ASCII DNS names, never IPs, URLs or patterns."""
    if not value.isascii():
        raise ValueError("Expected an ASCII DNS hostname")
    value = value.removesuffix(".").lower()
    if not 1 <= len(value) <= 253 or not all(
        re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", label) for label in value.split(".")
    ):
        raise ValueError("Expected an exact DNS hostname")
    try:
        ipaddress.ip_address(value)
    except ValueError:
        return value
    raise ValueError("Credential injection requires a DNS hostname, not an IP address")


type Hosts = Annotated[
    tuple[Annotated[str, AfterValidator(hostname)], ...],
    Field(min_length=1, max_length=256),
    AfterValidator(lambda values: tuple(sorted(set(values)))),
]
type CredentialValue = Annotated[SecretStr, AfterValidator(secret_value)]
type Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
type Description = Annotated[str, StringConstraints(max_length=2048)]


class SecretReference(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    env: str = Field(pattern=r"^[A-Za-z_][A-Za-z0-9_]*$", max_length=128)
    credential_id: ObjectId
    inject_hosts: Hosts

    @field_validator("env")
    @classmethod
    def unreserved_name(cls, value: str) -> str:
        if value.upper().startswith(("A13N_ENVD_", "EIP_")) or value in {
            "PATH",
            "SSL_CERT_FILE",
            "SSL_CERT_DIR",
            "REQUESTS_CA_BUNDLE",
            "CURL_CA_BUNDLE",
            "NODE_EXTRA_CA_CERTS",
        }:
            raise ValueError("Credential variables cannot replace Envd transport or trust configuration")
        return value


class CredentialDefinition(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name
    description: Description = ""
    allowed_hosts: Hosts


class ExternalSecretRef(SecretSelector):
    store_id: StoreId

    def selector(self) -> SecretSelector:
        return SecretSelector(key=self.key, field=self.field, version=self.version)


def _secret_choice(schema: dict) -> None:
    schema["oneOf"] = [{"required": ["value"]}, {"required": ["secret_ref"]}]


class CredentialRotation(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True, json_schema_extra=_secret_choice)

    value: CredentialValue | MISSING = Field(default=MISSING, repr=False, json_schema_extra={"writeOnly": True})
    secret_ref: ExternalSecretRef | MISSING = Field(default=MISSING, repr=False, json_schema_extra={"writeOnly": True})

    @model_validator(mode="after")
    def one_secret(self):
        if (self.value is MISSING) == (self.secret_ref is MISSING):
            raise PublicInputError("Supply exactly one inline value or external secret reference", "secret_ref")
        return self


class CredentialCreate(CredentialDefinition, CredentialRotation):
    pass


class CredentialUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: Name | MISSING = MISSING
    description: Description | MISSING | None = MISSING


class Credential(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    organization_id: str
    workspace_id: str
    name: str
    description: str
    allowed_hosts: tuple[str, ...]
    app_id: str | None = Field(default=None, json_schema_extra={"readOnly": True})
    source: Literal["inline", "external"]
    secret_store_id: str | None
    state: Literal["active", "revoked"]
    credential_version: int
    version: int
    created_by_id: str
    updated_by_id: str
    created_at: datetime
    updated_at: datetime
    revoked_at: datetime | None


class CredentialPage(BaseModel):
    items: list[Credential]
    next_cursor: str | None
