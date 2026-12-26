"""Bind stored or operator-supplied authentication to detached backend inputs."""

import json
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

from pydantic import BaseModel, ValidationError

from a13n_service.infra.crypto import Envelope, KeyRing, SecretLocation
from a13n_service.infra.errors import ServiceError, invalid
from a13n_service.providers.secret_stores.definition import (
    BackendContext,
    Definition,
    ProfileScopePolicy,
    SecretSelector,
    SecretStoreError,
    SecretStoreRegistry,
)
from a13n_service.resources.secret_stores.schemas import SecretStoreType
from a13n_service.resources.secret_stores.tables import SecretStoreRow
from a13n_service.settings import SecretProfile, Secrets


def upstream_error(error: SecretStoreError, field: str) -> ServiceError:
    if error.retryable:
        return ServiceError("unavailable", "Secret store did not respond successfully", {"reason": error.code})
    return invalid(field, error.code, details={"reason": error.code})


def credential_location(row: SecretStoreRow) -> SecretLocation:
    return SecretLocation(row.organization_id, "secret_stores", "credential", row.id)


@dataclass(frozen=True, slots=True)
class BoundSecretStore:
    context: BackendContext
    definition: Definition
    config: BaseModel = field(repr=False)
    credential: BaseModel | None = field(default=None, repr=False)
    envelope: Envelope | None = field(default=None, repr=False)
    location: SecretLocation | None = None

    def validate_selector(self, selector: SecretSelector) -> None:
        if self.definition.requires_field and selector.field is None:
            raise SecretStoreError("secret_field_missing")
        self.definition.validate_selector(selector)

    @asynccontextmanager
    async def backend(self, keys: KeyRing):
        credential = self.credential
        if credential is None:
            assert self.envelope is not None and self.location is not None
            try:
                credential = self.definition.credential_model.model_validate_json(
                    keys.reveal(self.envelope, self.location)
                )
            except ValidationError:
                raise SecretStoreError("secret_format_invalid") from None
        backend = self.definition.open_backend(self.config, credential, self.context)
        try:
            yield backend
        finally:
            await backend.aclose()


@dataclass(frozen=True, slots=True)
class _Profile:
    definition: Definition
    source: SecretProfile = field(repr=False)
    config: BaseModel = field(repr=False)
    credential: BaseModel = field(repr=False)

    def scope(self, workspace_id: str | None) -> str | None:
        if isinstance(self.definition, ProfileScopePolicy):
            return self.definition.profile_scope(
                self.source.key_prefix_template, self.source.workspace_bindings, workspace_id
            )
        return self.source.scope(workspace_id) if workspace_id is not None else None

    def startup_scopes(self) -> tuple[str | None, ...]:
        if isinstance(self.definition, ProfileScopePolicy):
            return (self.scope(None),)
        if self.source.key_prefix_template is not None:
            return (self.source.scope("ws_" + "0" * 20),)
        return tuple(self.source.workspace_bindings.values())


class SecretStores:
    def __init__(self, registry: SecretStoreRegistry, settings: Secrets):
        self.registry = registry
        self.settings = settings
        profiles: dict[str, _Profile] = {}
        for name, profile in settings.profiles.items():
            try:
                definition = registry.definitions[profile.type]
                cfg = definition.configuration_model.model_validate(profile.config)
                cred = definition.credential_model.model_validate(profile.credential.get_secret_value())
                bound = _Profile(definition, profile, cfg, cred)
                for scope in bound.startup_scopes():
                    definition.validate_configuration(cfg, cred, self._context(profile_scope=scope))
            except (KeyError, ValidationError, SecretStoreError):
                raise ValueError(f"Invalid secret store profile: {name}") from None
            profiles[name] = bound
        self.profiles = profiles

    def _context(self, row: SecretStoreRow | None = None, *, profile_scope: str | None = None) -> BackendContext:
        return BackendContext(
            store_id=row.id if row is not None else "",
            store_version=row.version if row is not None else 0,
            profile_scope=profile_scope,
            allowed_origins=self.settings.allowed_origins,
            organization_id=row.organization_id if row is not None else "",
            workspace_id=row.workspace_id if row is not None else "",
            operation_seconds=self.settings.operation_seconds,
        )

    def types(self, workspace_id: str) -> list[SecretStoreType]:
        return [
            SecretStoreType(
                type=definition.type,
                configuration_schema=definition.configuration_model.model_json_schema(),
                credential_schema=definition.credential_model.model_json_schema(),
                requires_field=definition.requires_field,
                profiles=tuple(
                    name
                    for name, profile in sorted(self.profiles.items())
                    if profile.definition is definition and profile.scope(workspace_id) is not None
                ),
            )
            for definition in self.registry.definitions.values()
        ]

    def profile(self, name: str, workspace_id: str, store_type: str) -> tuple[_Profile, str] | None:
        profile = self.profiles.get(name)
        if profile is not None and profile.definition.type == store_type:
            if (scope := profile.scope(workspace_id)) is not None:
                return profile, scope
        return None

    def validate(self, store_type: str, config: dict[str, Any], credential: dict[str, Any]) -> dict[str, Any]:
        definition = self.registry.definitions.get(store_type)
        if definition is None:
            raise invalid("type", "unknown_secret_store_type")
        try:
            cfg = definition.configuration_model.model_validate(config)
        except ValidationError:
            raise invalid("config", "invalid_secret_store_configuration") from None
        try:
            cred = definition.credential_model.model_validate(credential)
        except ValidationError:
            raise invalid("credential", "invalid_secret_store_credential") from None
        try:
            definition.validate_configuration(cfg, cred, self._context())
        except SecretStoreError as exc:
            raise upstream_error(exc, "config") from None
        return cfg.model_dump(mode="json")

    def bind(self, row: SecretStoreRow) -> BoundSecretStore:
        if row.profile is not None:
            selected = self.profile(row.profile, row.workspace_id, row.type)
            if selected is None:
                raise SecretStoreError("secret_access_denied")
            profile, scope = selected
            return BoundSecretStore(
                self._context(row, profile_scope=scope),
                profile.definition,
                profile.config,
                credential=profile.credential,
            )
        try:
            definition = self.registry.definitions[row.type]
            return BoundSecretStore(
                self._context(row),
                definition,
                definition.configuration_model.model_validate(row.config),
                envelope=Envelope.model_validate(row.credential),
                location=credential_location(row),
            )
        except (KeyError, ValidationError):
            raise SecretStoreError("secret_format_invalid") from None

    @staticmethod
    def protect(keys: KeyRing, row: SecretStoreRow, data: dict[str, Any]) -> dict:
        return keys.protect(
            json.dumps(data, ensure_ascii=True, allow_nan=False).encode(), credential_location(row)
        ).model_dump(mode="json")
