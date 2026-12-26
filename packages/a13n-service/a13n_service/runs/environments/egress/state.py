"""Nonsecret synchronization evidence and short-lived resolved credential snapshots."""

from dataclasses import dataclass, field
from datetime import datetime
from typing import Literal

from a13n_envd_client.eip.v1 import EgressSecret, EgressStatus, EgressUpdateParams
from a13n_harness.environment.models import EnvironmentError
from pydantic import BaseModel, ConfigDict, Field, SecretStr

from a13n_service.providers.secret_stores.definition import SecretStoreError
from a13n_service.resources.environment_instances.session_configuration import SessionConfiguration


class SyncState(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    session_id: str
    device_generation: int = Field(ge=1, le=18446744073709551615)
    revision: int | None = Field(default=None, ge=1, le=18446744073709551615)
    failures: int = Field(default=0, ge=0)
    retry_at: datetime | None = None
    error_code: str | None = None
    failed_credential_ids: tuple[str, ...] = Field(default=(), exclude_if=lambda ids: not ids)


Removal = Literal["revoked", "disabled", "not_found"]


@dataclass(frozen=True, slots=True)
class Credential:
    id: str
    version: int
    value: SecretStr | None = field(default=None, repr=False)
    store_version: int | None = None
    removal: Removal | None = None
    error: SecretStoreError | None = None

    @property
    def fingerprint(self) -> tuple[int, int | None]:
        return self.version, self.store_version


@dataclass(frozen=True, slots=True)
class Snapshot:
    configuration: SessionConfiguration
    credentials: dict[str, Credential] = field(repr=False)

    @property
    def error(self) -> SecretStoreError | None:
        return next((item.error for item in self.credentials.values() if item.error is not None), None)

    def require_usable(self) -> None:
        if any(item.removal == "revoked" for item in self.credentials.values()):
            raise EnvironmentError("A selected credential has been revoked", code="credential_revoked")
        if self.error is not None:
            raise EnvironmentError("A selected credential could not be resolved", code=self.error.code)
        if any(item.removal for item in self.credentials.values()):
            raise EnvironmentError("A selected credential is unavailable", code="credential_unavailable")

    def native_configuration(self):
        return self.configuration.resolve({key: value.value for key, value in self.credentials.items()})

    def confirmed(self) -> "Snapshot":
        # If any resolution failed, only apply confirmed removals; preserve the native values of other selections.
        only_removals = self.error is not None
        return Snapshot(
            self.configuration,
            {key: value for key, value in self.credentials.items() if value.removal is not None or not only_removals},
        )

    def update(self, status: EgressStatus) -> EgressUpdateParams:
        sets, removals = [], []
        for binding in self.configuration.credential_references:
            item = self.credentials.get(binding.credential_id)
            if item is None:
                continue
            if item.removal is not None:
                removals.append(binding.env)
            else:
                assert item.value is not None
                sets.append(
                    EgressSecret(
                        env=binding.env, value=item.value.get_secret_value(), inject_hosts=binding.inject_hosts
                    )
                )
        assert self.configuration.egress is not None
        return EgressUpdateParams(
            expected_revision=status.revision,
            destinations=self.configuration.egress.destinations,
            set_secrets=tuple(sets),
            remove_secrets=tuple(removals),
        )
