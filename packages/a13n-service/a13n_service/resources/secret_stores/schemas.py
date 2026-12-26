"""Secret store inputs and nonsecret management views."""

from datetime import datetime
from typing import Annotated, Any

from pydantic import BaseModel, ConfigDict, Field, JsonValue, StringConstraints, model_validator
from pydantic.experimental.missing_sentinel import MISSING

from a13n_service.infra.errors import PublicInputError

StoreType = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9_]{0,63}$")]
ProfileName = Annotated[str, StringConstraints(pattern=r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")]
StoreId = Annotated[str, StringConstraints(pattern=r"^sstore_[0-9a-f]{32}$")]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
Description = Annotated[str, StringConstraints(max_length=2048)]


class SecretStoreCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    name: Name
    description: Description = ""
    type: StoreType
    profile: ProfileName | None = None
    config: dict[str, JsonValue] | MISSING = MISSING
    credential: dict[str, JsonValue] | MISSING = Field(
        default=MISSING, repr=False, json_schema_extra={"writeOnly": True}
    )
    enabled: bool = True

    @model_validator(mode="after")
    def authentication_source(self):
        if self.profile is not None:
            if self.config is not MISSING or self.credential is not MISSING:
                raise PublicInputError("An operator profile supplies configuration and authentication", "profile")
        elif self.config is MISSING or self.credential is MISSING:
            raise PublicInputError("Configuration and a complete credential are required", "credential")
        return self


class SecretStoreUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)

    name: Name | MISSING = MISSING
    description: Description | MISSING = MISSING
    config: dict[str, JsonValue] | MISSING = MISSING
    credential: dict[str, JsonValue] | MISSING = Field(
        default=MISSING, repr=False, json_schema_extra={"writeOnly": True}
    )
    enabled: bool | MISSING = MISSING


class SecretStore(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    organization_id: str
    workspace_id: str
    name: str
    description: str
    type: str
    profile: str | None
    config: dict[str, JsonValue]
    enabled: bool
    version: int
    created_by_id: str
    updated_by_id: str
    created_at: datetime
    updated_at: datetime


class SecretStorePage(BaseModel):
    items: list[SecretStore]
    next_cursor: str | None


class SecretStoreType(BaseModel):
    type: str
    configuration_schema: dict[str, Any]
    credential_schema: dict[str, Any]
    requires_field: bool
    profiles: tuple[str, ...]
