"""Environment instances and thread mounts as the API accepts and returns them, and the stored handle/failure."""

from datetime import datetime
from typing import Annotated, Literal

from a13n_harness.environment.models import (
    FILE_EXECUTION_ACTIONS,
    EnvironmentAction,
    EnvironmentPermissionSet,
    EnvironmentState,
)
from a13n_harness.mount_names import MOUNT_NAME_PATTERN
from a13n_harness.providers.environment.boxd.shared import BoxdVolumes
from a13n_harness.providers.environment.daytona.shared import DaytonaVolumes
from a13n_harness.providers.environment.e2b.configuration import VolumeMounts
from a13n_harness.providers.environment.modal.shared import ModalVolumes
from pydantic import (
    AfterValidator,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    SecretStr,
    StringConstraints,
)
from pydantic.experimental.missing_sentinel import MISSING

from a13n_service.infra.crypto import Envelope
from a13n_service.infra.ids import ObjectId
from a13n_service.providers import envd
from a13n_service.providers.environment.management import EnvdOwner
from a13n_service.resources.environment_instances.session_configuration import (
    SessionConfiguration as SessionConfiguration,
)
from a13n_service.resources.environment_templates.schemas import IdlePolicy, Reclamation
from a13n_service.resources.metrics_data_sources.schemas import Labels

# Desired mounts one thread holds at most; a run freezes them, plus a primary sandbox its agent reserves.
MAX_MOUNTS = 32
DEFAULT_MOUNT_PERMISSIONS = EnvironmentPermissionSet(operations=FILE_EXECUTION_ACTIONS)
# The Harness mount-name rule; `workspace` is the primary mount.
MountName = Annotated[str, StringConstraints(pattern=MOUNT_NAME_PATTERN)]
SessionBindingName = Annotated[str, StringConstraints(pattern=r"^[a-z][a-z0-9-]{0,62}$")]


def _canonical_directory(value: str) -> str:
    """An absolute path inside the environment's own namespace, never a route out of it."""
    segments = value[1:].split("/") if value != "/" else []
    if len(value) > 1024 or not value.startswith("/") or "\x00" in value or {"", ".", ".."} & set(segments):
        raise ValueError("working_directory must be a canonical absolute path")
    return value


WorkingDirectory = Annotated[str, AfterValidator(_canonical_directory)]
EnvironmentName = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=128)]
EnvdEndpoint = Annotated[str, Field(min_length=1, max_length=2048), AfterValidator(envd.normalized_endpoint)]


def _envd_token(token: SecretStr) -> SecretStr:
    envd.checked_token(token.get_secret_value())
    return token


EnvdToken = Annotated[SecretStr, Field(min_length=1, max_length=4096), AfterValidator(_envd_token)]

type Certainty = Literal["not_dispatched", "known", "unknown"]


class OutboundBinding(BaseModel):
    """Private managed connection configuration, frozen before provisioning I/O."""

    device_id: str
    url: str
    credential: Envelope = Field(repr=False)
    token_hash: str = Field(repr=False)
    credential_version: int = 1


class Handle(BaseModel):
    """What reaches one managed instance: the recipe it was built from, which its provider state is bound to, that
    state, and the version of the provider credential that last reached it. A stateless provider has no state."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    recipe: dict[str, JsonValue]
    outbound: OutboundBinding | None = Field(default=None, repr=False, exclude_if=lambda value: value is None)
    state: EnvironmentState | None = None
    credential_version: str | None = None
    envd_version: str | None = None
    envd_target_version: str | None = None
    e2b_desktop_template: str | None = None
    modal_desktop_image: str | None = None
    daytona_desktop_snapshot: str | None = None
    vercel_desktop_snapshot: str | None = None

    @property
    def desktop_enabled(self) -> bool:
        """The instance's frozen opt-in for human desktop access."""
        return bool(self.recipe.get("desktop") and self.recipe.get("desktop_assistance"))


type DeleteReason = Literal["explicit", "idle", "preparation_failed", "replaced"]


class OperationProgress(BaseModel):
    """Durable hook, provider and managed Envd upgrade progress for an Environment operation."""

    hooks_completed: tuple[str, ...] = ()
    provider_completed: bool = False
    hook_blocked: bool = False
    hook_active: bool = False
    delete_reason: DeleteReason | None = None
    envd_upgrade_owner: Literal["unobserved"] | EnvdOwner | None = None


class EnvironmentFailure(BaseModel):
    """The last error of the outstanding operation or, on a ready instance, of its last renewal.

    `unknown` means the call may have taken effect: only the same operation may continue. `permanent` failures
    refuse new mounts and acceptance until the cause is fixed or the instance is deleted; `environment_lost` means
    the provider no longer has the sandbox.
    """

    model_config = ConfigDict(extra="forbid", frozen=True)
    code: str
    message: str
    certainty: Certainty
    permanent: bool
    operation_id: str | None
    at: datetime


class MetricsApplication(BaseModel):
    """The frozen sampler/exporter selection; applied_at confirms creation, not delivery."""

    model_config = ConfigDict(extra="forbid", frozen=True)
    source_id: str
    source_version: int
    collection: Literal["native", "proxy", "pull"]
    sample_interval_ms: int
    applied_at: datetime | None = None


class ClientConnectionObservation(BaseModel):
    state: Literal["offline", "connecting", "online", "unknown"]
    observed_at: datetime


class EnvironmentView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    app_id: str | None = Field(default=None, json_schema_extra={"readOnly": True})
    id: str
    kind: Literal["managed", "external_http", "external"]
    client_connection: ClientConnectionObservation | None = None
    desktop_preview: Literal["supported", "connection_unsupported", "not_configured"] = "not_configured"
    supports_stop: bool = False
    supports_destroy: bool = False
    provider_availability: Literal["available", "app_disabled", "unavailable"] = "available"
    organization_id: str
    workspace_id: str
    # NULL for an external target.
    provider_id: str | None
    template_id: str | None
    # An external target's native identity and the endpoint its daemon serves; NULL for a managed sandbox.
    device_id: str | None
    endpoint: str | None
    owner_principal_id: str | None
    name: str
    metrics_data_source_id: str | None = None
    metrics_labels: Labels = Field(default_factory=dict)
    metrics_application: MetricsApplication | None = None
    retirement_state: EnvironmentState | None = None
    reclamation: Reclamation | None = None
    idle_policy: IdlePolicy | None = None
    preparation_deadline: datetime | None = None
    preparation_failed_at: datetime | None = None
    debug_hold_until: datetime | None = None
    status: str
    operation_id: str | None
    operation_started_at: datetime | None
    failure: EnvironmentFailure | None
    last_used_at: datetime | None
    version: int
    created_by_id: str
    created_at: datetime
    updated_at: datetime


class EnvironmentPage(BaseModel):
    items: list[EnvironmentView]
    next_cursor: str | None


class RecipeOverrides(BaseModel):
    model_config = ConfigDict(extra="forbid")
    volume_mounts: VolumeMounts = Field(default_factory=dict)
    volumes: DaytonaVolumes | ModalVolumes | BoxdVolumes = Field(default_factory=list)


class ManagedEnvironmentCreate(BaseModel):
    """A workspace-managed sandbox reserved from a template, for threads to mount; maintenance creates it."""

    model_config = ConfigDict(extra="forbid")
    template_id: ObjectId
    recipe_overrides: RecipeOverrides = Field(default_factory=RecipeOverrides)
    metrics_data_source_id: ObjectId | None = None
    metrics_labels: Labels = Field(default_factory=dict)
    # Defaults to the template's name.
    name: EnvironmentName | None = None
    idle_policy: IdlePolicy | None = None


class InlineEnvironmentCreate(BaseModel):
    """A workspace-managed instance configured directly against a provider."""

    model_config = ConfigDict(extra="forbid")
    provider_id: ObjectId
    name: EnvironmentName
    recipe: dict[str, JsonValue] = Field(default_factory=dict)
    idle_policy: IdlePolicy | None = None
    reclamation: Reclamation | None = None
    metrics_data_source_id: ObjectId | None = None
    metrics_labels: Labels = Field(default_factory=dict)


class DebugHold(BaseModel):
    """Delay automatic retirement for at most one day; null clears the hold."""

    model_config = ConfigDict(extra="forbid")
    seconds: int | None = Field(ge=60, le=86400)


class ExternalTargetCreate(BaseModel):
    """An envd daemon someone runs, registered by its endpoint and the token it accepts."""

    model_config = ConfigDict(extra="forbid")
    endpoint: EnvdEndpoint
    token: EnvdToken
    metrics_data_source_id: ObjectId | None = None
    metrics_labels: Labels = Field(default_factory=dict)
    # Defaults to the device ID the daemon states.
    name: EnvironmentName | None = None


class EnvironmentUpdate(BaseModel):
    """Omitted fields stay unchanged. Null idle_policy restores template inheritance. A new external endpoint
    requires its token."""

    model_config = ConfigDict(extra="forbid")
    name: EnvironmentName | MISSING = MISSING
    endpoint: EnvdEndpoint | MISSING = MISSING
    token: EnvdToken | MISSING = MISSING
    idle_policy: IdlePolicy | MISSING | None = MISSING
    reclamation: Reclamation | MISSING = MISSING


class SessionBindingUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    configuration: SessionConfiguration


class SessionBindingView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    name: str
    environment_id: str
    configuration: SessionConfiguration
    version: int


class MountCreate(BaseModel):
    # Schedules also return this saved request; retain the established input schema name.
    model_config = ConfigDict(extra="forbid", json_schema_mode_override="validation")
    name: MountName
    environment_id: ObjectId
    session_binding: SessionBindingName = "default"
    # Omission selects the existing binding, or creates it with Device defaults.
    session_configuration: SessionConfiguration | None = None
    # The mount's default directory inside the environment and the root of its route.
    working_directory: WorkingDirectory | None = None
    permission_ceiling: EnvironmentPermissionSet = DEFAULT_MOUNT_PERMISSIONS


class MountUpdate(BaseModel):
    model_config = ConfigDict(extra="forbid")
    permission_ceiling: EnvironmentPermissionSet


class MountView(BaseModel):
    model_config = ConfigDict(from_attributes=True)
    desktop_enabled: bool = Field(
        description="Frozen instance configuration enables human desktop access; not authorization or a health check."
    )
    name: str
    environment_id: str
    session_binding: str
    working_directory: str | None
    permission_ceiling: EnvironmentPermissionSet = DEFAULT_MOUNT_PERMISSIONS


class MountPage(BaseModel):
    items: list[MountView]


class ComputerCheck(BaseModel):
    """A point-in-time capability probe, not an Agent or mount permission grant."""

    status: Literal["checked", "unsupported", "not_ready"]
    observe_ready: bool = False
    input_ready: bool = False
    display_count: int = 0
    operations: list[EnvironmentAction] = Field(default_factory=list)
