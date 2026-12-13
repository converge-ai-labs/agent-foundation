"""Managed Browser identities, desired bindings and public observations."""

from datetime import datetime
from typing import Annotated, Literal

from a13n_harness.capabilities.browser.geometry import BrowserResizeResult, BrowserSize, DisplaySize, ViewportSize
from pydantic import AfterValidator, BaseModel, BeforeValidator, ConfigDict, Field, JsonValue, SecretStr

from a13n_service.infra.ids import ObjectId

type BrowserStatus = Literal[
    "reserved", "creating", "ready", "stopping", "stopped", "starting", "deleting", "deleted", "lost"
]
type ControlStatus = Literal["automation", "draining", "human", "returning"]


class BrowserCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    provider_id: ObjectId
    name: str = Field(min_length=1, max_length=200)
    recipe: dict[str, JsonValue] = Field(default_factory=dict)
    # Explicit prepare and first use share the same state machine.
    prepare: bool = False
    # Explicit legacy input keeps terminal idle-release semantics.
    idle_seconds: int | None = Field(default=None, ge=60, le=604800)
    stop_after_seconds: int | None = Field(default=1800, ge=60, le=604800)
    delete_after_seconds: int | None = Field(default=None, ge=60, le=604800)


class BrowserAttach(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    name: str = Field(min_length=1, max_length=200)
    cdp_url: SecretStr = Field(min_length=1, max_length=16384, repr=False)
    headers: dict[str, SecretStr] = Field(default_factory=dict, max_length=64, repr=False)
    prepare: bool = False
    idle_seconds: int | None = Field(default=None, ge=60, le=604800)


class BrowserBinding(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, from_attributes=True)
    browser_id: ObjectId
    tab_access: Literal["global", "thread"] = "thread"
    preparation: Literal["first_use", "run_start"] = "first_use"


def _normalize_binding(value: object) -> object:
    return {"browser_id": value} if isinstance(value, str) else value


type BrowserBindingInput = Annotated[
    BrowserBinding, BeforeValidator(_normalize_binding, json_schema_input_type=ObjectId | BrowserBinding)
]


def _unique_bindings(items: list[BrowserBinding]) -> list[BrowserBinding]:
    if len({item.browser_id for item in items}) != len(items):
        raise ValueError("Browser binding IDs must be unique")
    return items


type BrowserBindingsInput = Annotated[list[BrowserBindingInput], Field(max_length=16), AfterValidator(_unique_bindings)]


class BrowserBindingsUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    items: BrowserBindingsInput


class BrowserBindingsView(BaseModel):
    items: list[BrowserBinding]


class Browser(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    id: str
    organization_id: str
    workspace_id: str
    source: Literal["managed", "external_cdp"]
    provider_id: str | None
    supports_stop: bool = False
    supports_viewer: bool = False
    provider_availability: Literal["available", "app_disabled", "unavailable"] = "available"
    name: str
    status: BrowserStatus
    control: ControlStatus
    app_id: str | None = Field(default=None, json_schema_extra={"readOnly": True})
    generation: int
    display_size: BrowserSize | None = None
    desktop_resize_available: bool = False
    geometry_revision: int = 0
    episode: int
    control_expires_at: datetime | None
    idle_seconds: int | None
    stop_after_seconds: int | None
    delete_after_seconds: int | None
    expires_at: datetime | None
    failure: str | None
    version: int
    created_at: datetime
    updated_at: datetime


class BrowserPage(BaseModel):
    items: list[Browser]
    next_cursor: str | None = None


class BrowserTakeover(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    thread_id: ObjectId | None = None
    lease_seconds: int | None = Field(default=None, ge=1, strict=True)


class RenewControl(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    generation: int = Field(ge=1)
    episode: int = Field(ge=1)
    lease_seconds: int | None = Field(default=None, ge=1, strict=True)


class BrowserViewer(BaseModel):
    """Sensitive, authorized control response; excluded from ordinary Browser reads."""

    url: str = Field(repr=False)
    protocol: Literal["iframe", "vnc"] = "iframe"
    password: str | None = Field(default=None, repr=False)
    token: str | None = Field(default=None, repr=False)
    generation: int | None = None
    expires_at: datetime
    episode: int


class GeometryChange(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)
    generation: int = Field(ge=1, strict=True)
    episode: int = Field(ge=1, strict=True)
    mode: Literal["desktop", "viewport"]
    size: DisplaySize | ViewportSize


class GeometryResult(BaseModel):
    browser: Browser
    result: BrowserResizeResult
