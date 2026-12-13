"""The one implementation of provider resources; a kind is its row class (table, registry kind, ID prefix).

`config` and `credential` are validated by the registered definition for `type`. The credential, and each
extra header value a model provider sends, is encrypted for its exact row and column (a header also for its
name) and never returned; views expose only whether a credential is configured and which header names are.
Updates preserve omitted credentials and header values, including when the configuration changes. The
updated configuration still validates the retained credential's presence and every header name.
"""

import json
from collections.abc import Collection, Mapping
from dataclasses import dataclass, field, replace

import anyio
from a13n_harness.providers.authentication import Authentication, CredentialMode
from a13n_harness.providers.connector.events import HasEvents
from a13n_harness.providers.endpoint_policy import EndpointPolicy
from a13n_harness.providers.model.apis import MODEL_APIS
from a13n_harness.providers.model.definition import ModelProviderDefinition
from a13n_harness.providers.model.oauth.google_ai_plan import SCHEME as GOOGLE_SCHEME
from a13n_harness.providers.model.types import ProviderConfiguration
from a13n_harness.providers.web.definition import WebProviderDefinition
from pydantic import JsonValue, ValidationError
from pydantic.experimental.missing_sentinel import MISSING
from sqlalchemy import ColumnElement, SQLColumnExpression, select
from sqlalchemy.ext.asyncio import AsyncSession

from a13n_service.app_plugins import AppActivation, AppPolicy
from a13n_service.infra import cursors
from a13n_service.infra.crypto import Envelope, KeyRing, SecretLocation
from a13n_service.infra.db import Storage, assign, short_session, transaction
from a13n_service.infra.errors import conflict, invalid, not_found
from a13n_service.infra.http import require_match
from a13n_service.infra.ids import new_object_id
from a13n_service.infra.schema import model_schema
from a13n_service.providers.browser.definition import BrowserProviderDefinition
from a13n_service.providers.endpoints import configured_docker_host
from a13n_service.providers.environment.definition import EnvironmentManagementDefinition
from a13n_service.providers.realtime import PROTOCOLS
from a13n_service.providers.registry import ProviderKind, RegisteredProvider, Registry, web_operations
from a13n_service.providers.tools.connectors import open_connector
from a13n_service.providers.tools.discovery import unavailable
from a13n_service.resources.providers.probe import probe, supports_probe
from a13n_service.resources.providers.schemas import (
    Credential,
    Provider,
    ProviderAvailability,
    ProviderCreate,
    ProviderPage,
    ProviderTest,
    ProviderType,
    ProviderTypePage,
    ProviderUpdate,
)
from a13n_service.resources.providers.tables import (
    ConnectorProviderRow,
    EnvironmentProviderRow,
    ModelProviderOAuthRow,
    ModelProviderRow,
    ProviderRow,
)
from a13n_service.resources.rows import audit_row, find_row, given, record_update, usable_row
from a13n_service.settings import Providers
from a13n_service.tenancy.access import workspace_scope
from a13n_service.tenancy.authorize import ExecutionAuthority, Principal, Verb, WorkspaceScope
from a13n_service.tenancy.cloudflare_deployments import DeploymentRow
from a13n_service.tenancy.provider_access import (
    organization_policy,
    provider_available,
    require_provider_access,
    require_provider_available,
)

CORE_ONLY = AppPolicy()

MANUAL_CLOUDFLARE_UNSUPPORTED = "manual_cloudflare_provider_unsupported"


@dataclass(frozen=True, slots=True)
class ResolvedProvider:
    """A provider as execution uses it: plain values, with its secrets encrypted until revealed."""

    id: str
    version: int
    type: str
    config: Mapping[str, JsonValue]
    enabled: bool
    credential: Envelope | None = field(repr=False)
    extra_headers: Mapping[str, Envelope] = field(repr=False)
    location: SecretLocation = field(repr=False)

    def reveal_credential(self, keys: KeyRing) -> JsonValue:
        return None if self.credential is None else json.loads(keys.reveal(self.credential, self.location))

    def reveal_headers(self, keys: KeyRing) -> dict[str, str]:
        return {
            name: keys.reveal(envelope, _header_location(self.location, name)).decode()
            for name, envelope in self.extra_headers.items()
        }


def provider_view(
    row: ProviderRow, *, registry: Registry | None = None, app_policy: AppPolicy = CORE_ONLY, managed: bool = False
) -> Provider:
    kind = row.PROVIDER_KIND
    owner = None if registry is None else registry.owner_app_id(kind, row.type)
    availability: ProviderAvailability = "available"
    if owner is not None and owner not in app_policy.enabled:
        availability = "app_disabled"
    elif registry is not None and row.type not in registry.catalog(kind):
        availability = "unavailable"
    return Provider(
        owner_app_id=owner,
        availability=availability,
        id=row.id,
        organization_id=row.organization_id,
        workspace_id=row.workspace_id,
        type=row.type,
        name=row.name,
        config=row.config,
        credential_configured=row.credential is not None,
        managed_deployment=managed,
        header_names=sorted(row.extra_headers),
        enabled=row.enabled,
        version=row.version,
        created_by_id=row.created_by_id,
        updated_by_id=row.updated_by_id,
        created_at=row.created_at,
        updated_at=row.updated_at,
    )


async def create_provider[R: ProviderRow](
    storage: Storage,
    actor: Principal,
    row_type: type[R],
    workspace_id: str,
    body: ProviderCreate,
    *,
    registry: Registry,
    keys: KeyRing,
) -> Provider:
    async with transaction(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "write")
        if row_type.PROVIDER_KIND == "environment" and body.type == "cloudflare":
            raise invalid("type", "Cloudflare providers are created through /api/v1/cloudflare-deployments")
        row = await insert_provider(session, actor, row_type, scope, body, registry=registry, keys=keys)
        return provider_view(
            row, registry=registry, app_policy=await organization_policy(session, scope.organization_id)
        )


async def insert_provider[R: ProviderRow](
    session: AsyncSession,
    actor: Principal | None,
    row_type: type[R],
    scope: WorkspaceScope,
    body: ProviderCreate,
    *,
    registry: Registry,
    keys: KeyRing,
) -> R:
    """Validate, encrypt, insert and audit in the caller's authorized transaction; None is the system actor."""
    await require_provider_access(session, registry, scope.organization_id, row_type.PROVIDER_KIND, body.type)
    definition = registry.get(row_type.PROVIDER_KIND, body.type)
    config = _validated_config(
        definition, body.config, body.credential, stored_credential=False, header_names=body.extra_headers.keys()
    )
    row = row_type(
        id=new_object_id(row_type.ID_PREFIX),
        organization_id=scope.organization_id,
        workspace_id=scope.workspace_id,
        type=body.type,
        name=body.name,
        config=config,
        extra_headers={},
        enabled=body.enabled,
        created_by_id=None if actor is None else actor.id,
        updated_by_id=None if actor is None else actor.id,
    )
    row.credential = None if body.credential is None else _protect(keys, row, body.credential)
    row.extra_headers = _updated_headers(keys, row, body.extra_headers)
    session.add(row)
    await session.flush()
    audit_row(session, actor, row, "create")
    return row


async def get_provider[R: ProviderRow](
    storage: Storage,
    actor: Principal,
    row_type: type[R],
    workspace_id: str,
    provider_id: str,
    *,
    registry: Registry | None = None,
) -> Provider:
    async with short_session(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "read")
        row = await find_row(session, actor, row_type, scope, provider_id, "read")
        managed = (
            isinstance(row, EnvironmentProviderRow)
            and row.type == "cloudflare"
            and bool(await session.scalar(select(DeploymentRow.id).where(DeploymentRow.provider_id == row.id)))
        )
        selection = (
            await organization_policy(session, scope.organization_id)
            if registry and registry.app_owners
            else AppPolicy()
        )
        return provider_view(row, registry=registry, app_policy=selection, managed=managed)


async def list_providers[R: ProviderRow](
    storage: Storage,
    actor: Principal,
    row_type: type[R],
    workspace_id: str,
    *,
    limit: int,
    cursor: str | None,
    registry: Registry | None = None,
) -> ProviderPage:
    async with short_session(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "read")
        rows, next_cursor = await cursors.id_page(
            session,
            select(row_type).where(row_type.workspace_id == scope.workspace_id),
            row_type.id,
            kind=row_type.KIND,
            owner=scope.workspace_id,
            cursor=cursor,
            limit=limit,
        )
        candidates = [row.id for row in rows if isinstance(row, EnvironmentProviderRow) and row.type == "cloudflare"]
        managed = (
            set(
                await session.scalars(
                    select(DeploymentRow.provider_id).where(DeploymentRow.provider_id.in_(candidates))
                )
            )
            if candidates
            else set()
        )
        selection = (
            await organization_policy(session, scope.organization_id)
            if registry and registry.app_owners
            else AppPolicy()
        )
        return ProviderPage(
            items=[
                provider_view(row, registry=registry, app_policy=selection, managed=row.id in managed) for row in rows
            ],
            next_cursor=next_cursor,
        )


async def update_provider[R: ProviderRow](
    storage: Storage,
    actor: Principal,
    row_type: type[R],
    workspace_id: str,
    provider_id: str,
    body: ProviderUpdate,
    *,
    if_match: str | None,
    registry: Registry,
    keys: KeyRing,
    policy: EndpointPolicy | None = None,
    settings: Providers | None = None,
) -> Provider:
    replaces_credential = body.credential is not MISSING
    supplied_credential = None if body.credential is MISSING else body.credential
    downgrade = bool(body.model_fields_set) and (
        body.name is MISSING
        and body.config is MISSING
        and (body.enabled is MISSING or body.enabled is False)
        and (body.credential is MISSING or body.credential is None)
        and (body.extra_headers is MISSING or all(value is None for value in body.extra_headers.values()))
    )
    kind = row_type.PROVIDER_KIND
    verified_version = None
    provider = None
    binding = None
    if row_type is ConnectorProviderRow and (replaces_credential or body.config is not MISSING):
        async with short_session(storage) as session:
            scope = await workspace_scope(session, actor, workspace_id, "write")
            row = await find_row(session, actor, row_type, scope, provider_id, "write")
            require_match(if_match, row.id, row.version)
            selection = (
                await organization_policy(session, scope.organization_id) if registry.app_owners else AppPolicy()
            )
            available = provider_available(registry, kind, row.type, selection)
            if not downgrade:
                require_provider_available(registry, kind, row.type, selection)
            if available and row.event_webhook_id is not None:
                await workspace_scope(session, actor, workspace_id, "admin")
                if policy is None or settings is None:
                    raise conflict(row.KIND, row.id, "event_binding_verification_required")
                provider = await _resolve_row(session, row)
                binding = row.event_webhook_id, (row.event_config or {}).get("url")
                verified_version = row.version
        if verified_version is not None:
            assert policy is not None and settings is not None and provider is not None
            config = provider.config if body.config is MISSING else body.config
            credential = provider.reveal_credential(keys) if not replaces_credential else supplied_credential
            try:
                with anyio.fail_after(settings.tool_call_seconds):
                    async with open_connector(
                        registry.get("connector", provider.type),
                        config,
                        credential,
                        policy=policy,
                        timeout=settings.operation_seconds,
                        max_bytes=settings.response_bytes,
                    ) as opened:
                        webhook = await opened.events.webhook() if isinstance(opened, HasEvents) else None
            except Exception as error:
                raise unavailable(f"connector:{provider.type}", error) from None
            if webhook is None or (webhook.id, webhook.url) != binding:
                raise conflict("connector_provider", provider_id, "event_project_changed")
    async with transaction(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "read")
        row = await find_row(session, actor, row_type, scope, provider_id, "write", lock=True)
        require_match(if_match, row.id, row.version)
        selection = await organization_policy(session, scope.organization_id) if registry.app_owners else AppPolicy()
        available = provider_available(registry, kind, row.type, selection)
        if not downgrade:
            require_provider_available(registry, kind, row.type, selection)
        if verified_version is not None and row.version != verified_version:
            raise conflict(row.KIND, row.id, "provider_changed")
        if isinstance(row, ConnectorProviderRow) and row.event_operation is not None:
            raise conflict(row.KIND, row.id, "event_operation_in_progress")
        if (
            isinstance(row, ConnectorProviderRow)
            and available
            and row.event_webhook_id is not None
            and (replaces_credential or body.config is not MISSING)
            and verified_version is None
        ):
            raise conflict(row.KIND, row.id, "provider_changed")
        updates = {} if body.extra_headers is MISSING else body.extra_headers
        managed = None
        if isinstance(row, EnvironmentProviderRow) and row.type == "cloudflare":
            managed = await session.scalar(select(DeploymentRow.operation).where(DeploymentRow.provider_id == row.id))
            if body.config is not MISSING or replaces_credential or updates:
                raise conflict(row.KIND, row.id, "cloudflare_connection_is_read_only")
            if body.enabled is True:
                _require_managed_cloudflare(row, managed_deployment=managed is not None)
                if managed == "retire":
                    raise conflict(row.KIND, row.id, "managed_cloudflare_provider")
        headers = _updated_headers(keys, row, updates)
        config = row.config if body.config is MISSING else body.config
        if available and (body.config is not MISSING or replaces_credential or updates):
            config = _validated_config(
                registry.get(row_type.PROVIDER_KIND, row.type),
                config,
                supplied_credential,
                stored_credential=not replaces_credential and row.credential is not None,
                header_names=headers.keys(),
            )
        # Only a configuration the body sets is compared: the stored one stays as it was normalized.
        changed = [] if body.config is MISSING else assign(row, {"config": config})
        config_changed = bool(changed)
        if replaces_credential and (supplied_credential is not None or row.credential is not None):
            row.credential = None if supplied_credential is None else _protect(keys, row, supplied_credential)
            changed.append("credential")
        if isinstance(row, ModelProviderRow) and (definition := registry.models.get(row.type)) is not None:
            oauth = definition.oauth
            # Google Provider config is inference-only. Its OAuth registration is a separate credential.
            if oauth is not None and (replaces_credential or (config_changed and oauth.scheme != GOOGLE_SCHEME)):
                oauth_row = await session.get(ModelProviderOAuthRow, row.id, with_for_update=True)
                if oauth_row is not None:
                    oauth_row.pending = None
                    oauth_row.pending_id = None
                    oauth_row.login_claim = None
                    if "credential" in changed and oauth.scheme == GOOGLE_SCHEME:
                        oauth_row.tokens = None
                        oauth_row.subject = oauth_row.email = oauth_row.client_id = None
                        oauth_row.expires_at = None
                        oauth_row.refresh_claim = None
                        oauth_row.refresh_started_at = None
                        oauth_row.refresh_blocked = False
        changed += assign(row, {"extra_headers": headers, **given(body, "name", "enabled")})
        if record_update(session, actor, row, changed):
            await session.flush()
        return provider_view(row, registry=registry, app_policy=selection, managed=managed is not None)


async def test_provider[R: ProviderRow](
    storage: Storage,
    actor: Principal,
    row_type: type[R],
    workspace_id: str,
    provider_id: str,
    *,
    registry: Registry,
    keys: KeyRing,
    policy: EndpointPolicy,
    settings: Providers,
) -> ProviderTest:
    """One non-billable probe of the current configuration, outside any transaction; changes nothing."""
    async with short_session(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "read")
        row = await find_row(session, actor, row_type, scope, provider_id, "run")
        await require_provider_access(session, registry, scope.organization_id, row_type.PROVIDER_KIND, row.type)
        provider = await _resolve_row(session, row)
    result = await probe(
        registry,
        row_type.PROVIDER_KIND,
        provider.type,
        config=provider.config,
        credential=provider.reveal_credential(keys),
        extra_headers=provider.reveal_headers(keys),
        policy=policy,
        timeout=settings.operation_seconds,
        max_bytes=settings.response_bytes,
    )
    return ProviderTest(
        provider_id=provider.id, provider_version=provider.version, status=result.status, message=result.message
    )


async def resolve_provider[R: ProviderRow](
    session: AsyncSession,
    actor: Principal,
    row_type: type[R],
    scope: WorkspaceScope,
    provider_id: str,
    *,
    verb: Verb = "run",
    authority: ExecutionAuthority | None = None,
    registry: Registry | None = None,
    activation: AppActivation | None = None,
) -> ResolvedProvider:
    """An enabled provider of the workspace, read in the caller's short session."""
    row = await usable_row(
        session,
        actor,
        row_type,
        scope,
        provider_id,
        verb=verb,
        authority=authority,
        key_share=row_type.PROVIDER_KIND in {"web", "environment"},
    )
    if registry is not None:
        await require_provider_access(
            session, registry, scope.organization_id, row_type.PROVIDER_KIND, row.type, activation=activation
        )
    return await _resolve_row(session, row)


async def read_provider[R: ProviderRow](session: AsyncSession, row_type: type[R], provider_id: str) -> ResolvedProvider:
    """The current provider of existing work, enabled or not; lifecycle maintenance acts for no principal."""
    row = await session.get(row_type, provider_id)
    if row is None:
        raise not_found(row_type.KIND, provider_id)
    return await _resolve_row(session, row)


async def _resolve_row(session: AsyncSession, row: ProviderRow) -> ResolvedProvider:
    managed = (
        isinstance(row, EnvironmentProviderRow)
        and row.type == "cloudflare"
        and await session.scalar(select(DeploymentRow.id).where(DeploymentRow.provider_id == row.id)) is not None
    )
    return resolved_provider(row, managed_deployment=managed)


def list_provider_types(registry: Registry, kind: ProviderKind, policy: AppPolicy = CORE_ONLY) -> ProviderTypePage:
    return ProviderTypePage(
        items=[
            _describe(registry, definition).model_copy(
                update={"owner_app_id": registry.owner_app_id(kind, definition.type)}
            )
            for definition in registry.types(kind)
            if provider_available(registry, kind, definition.type, policy)
        ]
    )


async def scoped_provider_types(
    storage: Storage, actor: Principal, workspace_id: str, registry: Registry, kind: ProviderKind
) -> ProviderTypePage:
    async with short_session(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "read")
        selection = await organization_policy(session, scope.organization_id)
    return list_provider_types(registry, kind, selection)


def _validated_config(
    definition: RegisteredProvider,
    config: Mapping[str, JsonValue],
    credential: Credential | None,
    *,
    stored_credential: bool,
    header_names: Collection[str],
) -> dict[str, JsonValue]:
    """The normalized configuration to store, after checking it, the credential and the names of the extra
    headers the provider will send against the type.

    `stored_credential` keeps an existing credential: only its presence is checked against the new configuration.
    """
    try:
        parsed = definition.configuration_model.model_validate(config)
    except ValidationError as error:
        raise invalid("config", rejection_reason(error)) from None
    try:
        if credential is None and stored_credential:
            definition.authentication.validate_presence(parsed, True)
        else:
            definition.parse_credential(parsed, credential)
    except ValueError as error:
        raise invalid("credential", rejection_reason(error)) from None
    if isinstance(parsed, ProviderConfiguration):
        normalized = parsed.normalized_configuration()
    else:
        normalized = parsed.model_dump(mode="json", by_alias=True, exclude_defaults=True)
        if (docker_host := configured_docker_host(parsed)) is not None:
            normalized["docker_host"] = docker_host
    if header_names:
        credential_configured = stored_credential or credential is not None
        _check_header_names(definition, normalized, header_names, credential_configured=credential_configured)
    return normalized


def _check_header_names(
    definition: RegisteredProvider,
    config: Mapping[str, JsonValue],
    names: Collection[str],
    *,
    credential_configured: bool,
) -> None:
    """Only a model provider sends extra headers, never under a name its authentication or protocol owns."""
    if not isinstance(definition, ModelProviderDefinition):
        raise invalid("extra_headers", f"{definition.type} sends no extra headers")
    try:
        definition.validate_configuration(
            config, credential_configured=credential_configured, header_names=tuple(names)
        )
    except ValueError as error:
        raise invalid("extra_headers", rejection_reason(error)) from None


def rejection_reason(error: ValueError) -> str:
    """Why a type's schema refused a value: its locations and the validators' own messages, never the input, which
    can be a credential."""
    if isinstance(error, ValidationError):
        return "; ".join(
            f"{'.'.join(map(str, item['loc'])) or 'value'}: {item['msg']}"
            for item in error.errors(include_input=False, include_url=False)[:5]
        )
    return str(error)


def manual_cloudflare_provider(provider_id: SQLColumnExpression[str | None]) -> ColumnElement[bool]:
    """The saved Cloudflare account has no Service deployment to operate it."""
    deployed = select(DeploymentRow.id).where(DeploymentRow.provider_id == EnvironmentProviderRow.id).exists()
    return (
        select(EnvironmentProviderRow.id)
        .where(EnvironmentProviderRow.id == provider_id, EnvironmentProviderRow.type == "cloudflare", ~deployed)
        .correlate_except(EnvironmentProviderRow)
        .exists()
    )


def _require_managed_cloudflare(row: ProviderRow, *, managed_deployment: bool) -> None:
    if isinstance(row, EnvironmentProviderRow) and row.type == "cloudflare" and not managed_deployment:
        raise conflict(row.KIND, row.id, MANUAL_CLOUDFLARE_UNSUPPORTED)


def resolved_provider(row: ProviderRow, *, managed_deployment: bool) -> ResolvedProvider:
    """Resolve an account for use with deployment ownership established in the same session."""
    _require_managed_cloudflare(row, managed_deployment=managed_deployment)
    return ResolvedProvider(
        id=row.id,
        version=row.version,
        type=row.type,
        config=dict(row.config),
        enabled=row.enabled,
        credential=None if row.credential is None else Envelope.model_validate(row.credential),
        extra_headers={name: Envelope.model_validate(value) for name, value in row.extra_headers.items()},
        location=_location(row),
    )


def _location(row: ProviderRow) -> SecretLocation:
    return SecretLocation(row.organization_id, row.__tablename__, "credential", row.id)


def _header_location(location: SecretLocation, name: str) -> SecretLocation:
    """A header value is bound to its row and its own name, so one can never be revealed as another."""
    return replace(location, column=f"extra_headers.{name}")


def _protect(keys: KeyRing, row: ProviderRow, credential: Credential) -> dict[str, JsonValue]:
    plaintext = json.dumps(credential, separators=(",", ":"), allow_nan=False).encode()
    return keys.protect(plaintext, _location(row)).model_dump(mode="json")


def _updated_headers(keys: KeyRing, row: ProviderRow, updates: Mapping[str, str | None]) -> dict[str, JsonValue]:
    """The row's header envelopes after `updates`: a value is encrypted and replaces the stored one, `None`
    removes the header, and names left out keep theirs."""
    headers: dict[str, JsonValue] = dict(row.extra_headers)
    for name, value in updates.items():
        if value is None:
            headers.pop(name, None)
        else:
            envelope = keys.protect(value.encode(), _header_location(_location(row), name))
            headers[name] = envelope.model_dump(mode="json")
    return headers


def _describe(registry: Registry, definition: RegisteredProvider) -> ProviderType:
    credential = definition.credential_model
    described = ProviderType(
        type=definition.type,
        display_name=definition.display_name,
        configuration_schema=model_schema(definition.configuration_model),
        credential_schema=None if credential is None else model_schema(credential),
        authentication=definition.authentication,
        setup_url=definition.setup_url,
        setup_label=definition.setup_label,
        supports_test=supports_probe(definition),
    )
    if isinstance(definition, ModelProviderDefinition):
        described.supports_model_discovery = definition.supports_model_discovery
        described.oauth_scheme = definition.oauth.scheme if definition.oauth else None
        apis = definition.supported_model_apis
        described.model_apis = list(apis)
        # The Harness calls through the first API when a model selects none.
        described.default_model_api = apis[0]
        described.model_api_labels = {api: MODEL_APIS[api].display_name for api in apis}
        described.settings_schemas = {api: dict(registry.model_settings[api]) for api in apis}
        described.realtime_model_apis = []
        for api, protocol in PROTOCOLS.items():
            if protocol.provider == definition.type:
                described.realtime_model_apis.append(api)
                described.model_apis.append(api)
                described.model_api_labels[api] = protocol.label
                described.settings_schemas[api] = dict(registry.model_settings[api])
        described.catalog_providers = list(definition.catalog_providers)
    elif isinstance(definition, WebProviderDefinition):
        described.operations = list(web_operations(definition))
        described.supports_restricted_scrape = definition.supports_restricted_scrape
    elif isinstance(definition, EnvironmentManagementDefinition):
        if definition.type == "cloudflare":
            # Deployment owns these inputs; clients only need the Environment recipe.
            described.configuration_schema = {}
            described.credential_schema = None
            described.authentication = Authentication(mode=CredentialMode.forbidden)
        described.environment_schema = model_schema(definition.environment_model)
        described.supports_stop = definition.supports_stop
        described.supports_destroy = definition.supports_destroy
    elif isinstance(definition, BrowserProviderDefinition):
        described.browser_recipe_schema = model_schema(definition.recipe_model)
        described.supports_viewer = definition.supports_viewer
        described.supports_stop = definition.supports_stop
    return described
