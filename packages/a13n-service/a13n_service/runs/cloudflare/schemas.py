from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, SecretStr
from pydantic.experimental.missing_sentinel import MISSING


class DeploymentCreate(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    request_id: UUID
    name: str = Field(min_length=1, max_length=128)
    account_id: str = Field(pattern=r"^[a-f0-9]{32}$")
    api_token: SecretStr = Field(min_length=1, max_length=512, repr=False, json_schema_extra={"writeOnly": True})


class DeploymentRetry(BaseModel):
    model_config = ConfigDict(extra="forbid", hide_input_in_errors=True)
    api_token: SecretStr | None = Field(
        default=None, min_length=1, max_length=512, repr=False, json_schema_extra={"writeOnly": True}
    )


UpgradeTarget = Literal["worker", "envd", "all"]
DeploymentStatus = Literal["deploying", "ready", "upgrading", "retiring", "needs_attention", "retired"]
DeploymentOperation = Literal["deploy", "upgrade", "retire"]


class DeploymentUpgrade(DeploymentRetry):
    target: UpgradeTarget
    target_fingerprint: str | MISSING = Field(
        default=MISSING,
        pattern=r"^[a-f0-9]{64}$",
        description="The upgrade target fingerprint from the deployment view.",
    )


class Deployment(BaseModel):
    id: str
    version: int
    provider_id: str | None
    name: str
    account_id: str
    worker_name: str
    source_image: str
    status: DeploymentStatus
    operation: DeploymentOperation
    created_at: datetime
    updated_at: datetime
    attempts: int
    max_attempts: int
    due_at: datetime
    in_flight: bool
    envd_version: str | None
    target_envd_version: str | None
    envd_update_available: bool
    gateway_revision: int
    target_gateway_revision: int
    target_fingerprint: str = Field(description="Opaque fingerprint of the current upgrade target.")
    worker_update_available: bool
    upgrade_target: UpgradeTarget | None
    cancel_requested: bool
    stage: str
    endpoint: str | None
    error: str | None
    cleanup: dict[str, Literal["removed", "pending", "not_created"]]


class DeploymentList(BaseModel):
    available: bool
    items: list[Deployment]
    next_cursor: str | None
