"""Typed, presentation-only records for owner transcript cards."""

from dataclasses import dataclass
from hashlib import sha256

from pydantic import BaseModel, ConfigDict, Field, JsonValue, ValidationError, model_validator
from pydantic_ai.messages import CapabilityEvent

from a13n_harness_ui.app_plugin_types import AppId

APP_CARD_EVENT = "a13n.app.card"


class AppCardAnchor(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    thread_id: str = Field(min_length=1, max_length=80)
    run_id: str = Field(min_length=1, max_length=80)


class AppCard(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, allow_inf_nan=False)

    id: str = Field(pattern=r"^appcard_[0-9a-f]{32}$")
    app_id: AppId
    kind: str = Field(pattern=r"^[a-z][a-z0-9_.-]{0,63}$")
    schema_version: int = Field(ge=1, le=2**31 - 1)
    anchor: AppCardAnchor
    payload: JsonValue

    @model_validator(mode="after")
    def _size(self) -> "AppCard":
        if len(self.model_dump_json().encode()) > 16 * 1024:
            raise ValueError("App cards must not exceed 16 KiB")
        return self

    @classmethod
    def create(
        cls, *, app_id: str, kind: str, schema_version: int, anchor: AppCardAnchor, key: str, payload: JsonValue
    ) -> "AppCard":
        if not key or len(key) > 128 or "\0" in key:
            raise ValueError("App card keys must contain 1 to 128 non-NUL characters")
        id = sha256(f"{app_id}\0{anchor.thread_id}\0{anchor.run_id}\0{key}".encode()).hexdigest()[:32]
        return cls(
            id=f"appcard_{id}", app_id=app_id, kind=kind, schema_version=schema_version, anchor=anchor, payload=payload
        )


@dataclass(kw_only=True)
class AppCardEvent(CapabilityEvent, namespace="a13n.app", name="card", dispatch="immediate"):
    card: AppCard


def parse_app_card(value: object) -> AppCard | None:
    event = value.get("event") if isinstance(value, dict) else None
    if not isinstance(event, dict):
        return None
    try:
        return AppCard.model_validate(event.get("card"))
    except ValidationError:
        return None
