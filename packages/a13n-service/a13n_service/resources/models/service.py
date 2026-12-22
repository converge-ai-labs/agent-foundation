"""Workspace models, addressed by key, and their resolution for execution and for referencing resources.

A model is served by a model provider of its own workspace and spends that provider's credential, so creating
one or changing its configuration needs `write` on the provider too. Models are never deleted, so a key always
names the same model.
"""

import re
from collections.abc import Mapping
from dataclasses import dataclass
from typing import cast

from a13n_harness import ModelCapability
from a13n_harness.media_profile import apply_media_profile
from a13n_harness.pricing import ModelCostQuoteSource, PricingCatalog
from a13n_harness.pricing import ModelPricingEntry as HarnessModelPricingEntry
from a13n_harness.providers.model.apis import MODEL_APIS
from a13n_harness.providers.model.definition import ModelProviderDefinition
from a13n_harness.toolsets.file_media import NativeInputMediaKind
from pydantic import BaseModel, JsonValue
from pydantic.experimental.missing_sentinel import MISSING
from pydantic_ai.profiles import ModelProfile
from pydantic_ai.settings import ModelSettings
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from a13n_service.app_plugins import AppActivation
from a13n_service.infra import cursors
from a13n_service.infra.db import Storage, assign, short_session, transaction, unique_key
from a13n_service.infra.errors import disabled, invalid, not_found
from a13n_service.infra.http import require_match
from a13n_service.infra.ids import KEY_MAX_LENGTH, new_object_id
from a13n_service.providers.model_settings import check_request_headers, effective_settings
from a13n_service.providers.nexus_live import split_name
from a13n_service.providers.realtime import PROTOCOLS
from a13n_service.providers.registry import Registry
from a13n_service.resources.models.pricing import catalog_price, current_catalog, default_pricing_mode, pricing_status
from a13n_service.resources.models.schemas import (
    Model,
    ModelConfig,
    ModelConfigurationChanges,
    ModelCreate,
    ModelDuplicate,
    ModelPage,
    ModelPricing,
    ModelPricingEntry,
    ModelUpdate,
)
from a13n_service.resources.models.tables import ModelRow
from a13n_service.resources.providers.service import ResolvedProvider, resolve_provider
from a13n_service.resources.providers.tables import ModelProviderRow
from a13n_service.resources.rows import audit_row, copy_name, find_row, given, record_update
from a13n_service.tenancy.access import refuse_archived, workspace_scope
from a13n_service.tenancy.authorize import ExecutionAuthority, Principal, Verb, WorkspaceScope, authorize
from a13n_service.tenancy.provider_access import require_provider_access
from a13n_service.tenancy.tables import WorkspaceRow

# Characters a key cannot hold; a derived key replaces each run of them with `-`.
_NOT_KEY = re.compile(r"[^a-z0-9.-]+")


@dataclass(frozen=True, slots=True)
class ResolvedModel:
    """A model as execution uses it; its provider's credential stays encrypted until the model is opened."""

    id: str
    key: str
    version: int
    config: ModelConfig
    pricing: HarnessModelPricingEntry | None
    provider: ResolvedProvider
    pricing_source: ModelCostQuoteSource = "custom"


async def resolve_model(
    session: AsyncSession,
    actor: Principal,
    scope: WorkspaceScope,
    key: str,
    *,
    verb: Verb = "run",
    authority: ExecutionAuthority | None = None,
    catalog: PricingCatalog | None = None,
    registry: Registry | None = None,
    activation: AppActivation | None = None,
) -> ResolvedModel:
    """An enabled model of an enabled provider of the workspace, read in the caller's short session."""
    row = await session.scalar(select(ModelRow).where(ModelRow.workspace_id == scope.workspace_id, ModelRow.key == key))
    if row is None:
        raise not_found(ModelRow.KIND, key)
    authorize(actor, scope, verb, authority=authority)
    if not row.enabled:
        raise disabled(ModelRow.KIND, key)
    provider = await resolve_provider(
        session,
        actor,
        ModelProviderRow,
        scope,
        row.provider_id,
        verb=verb,
        authority=authority,
        registry=registry,
        activation=activation,
    )
    config = ModelConfig.model_validate(row.config)
    price: HarnessModelPricingEntry | None = _pricing(row)
    source: ModelCostQuoteSource = "custom"
    if row.pricing_mode == "catalog" and catalog is not None:
        price = catalog_price(catalog, provider.type, provider.config, config)
        source = "catalog"
    return ResolvedModel(
        id=row.id,
        key=row.key,
        version=row.version,
        config=config,
        pricing=price,
        provider=provider,
        pricing_source=source,
    )


async def resolve_media_model(
    session: AsyncSession,
    actor: Principal,
    scope: WorkspaceScope,
    kind: NativeInputMediaKind,
    key: str,
    *,
    verb: Verb = "run",
    authority: ExecutionAuthority | None = None,
    registry: Registry | None = None,
    activation: AppActivation | None = None,
) -> ResolvedModel:
    """`resolve_model` for a model that describes `kind` media, which it must declare it understands."""
    model = await resolve_model(
        session, actor, scope, key, verb=verb, authority=authority, registry=registry, activation=activation
    )
    require_understanding(model, kind)
    return model


def require_request_model(model: ResolvedModel, *, field: str) -> None:
    if model.config.model_api in PROTOCOLS:
        raise invalid(field, "This selection requires a non-realtime model")


def require_understanding(model: ResolvedModel, kind: NativeInputMediaKind) -> None:
    require_request_model(model, field=f"media_understanding.{kind}")
    if ModelCapability(f"{kind}_understanding") not in model.config.characteristics.capabilities:
        raise invalid("model", f"does not declare {kind}_understanding")


def default_key(provider_type: str, model_name: str) -> str:
    """The key a model created without one takes: `{provider type}-{upstream name}`, lowercased, with every run of
    characters a key cannot hold replaced by `-`."""
    key = _NOT_KEY.sub("-", f"{provider_type}-{model_name}".lower()).strip(".-")
    return key[:KEY_MAX_LENGTH].rstrip(".-")


async def create_model(
    storage: Storage, actor: Principal, workspace_id: str, body: ModelCreate, *, registry: Registry
) -> Model:
    async with transaction(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "write")
        return await _insert_model(session, actor, scope, body, registry=registry)


async def duplicate_model(
    storage: Storage, actor: Principal, workspace_id: str, key: str, body: ModelDuplicate, *, registry: Registry
) -> Model:
    async with transaction(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "write")
        source = await _find(session, actor, scope, key, "read")
        original = _view(source)
        copy = ModelCreate(
            key=body.key,
            name=body.name or copy_name(source.name, 128),
            description=source.description if body.description is None else body.description,
            provider_id=source.provider_id,
            config=original.config,
            pricing_mode=original.pricing_mode,
            pricing=original.pricing,
            catalog_ref=original.catalog_ref,
            enabled=source.enabled,
        )
        return await _insert_model(session, actor, scope, copy, registry=registry, source=source)


def transport_profile(config: ModelConfig, definition: ModelProviderDefinition) -> ModelProfile:
    """Resolve a request transport's file limits without opening a provider connection."""
    provider_profile = definition.model_profile(config.model_name) if definition.model_profile is not None else None
    return MODEL_APIS[config.model_api].transport_media_profile(
        apply_media_profile({}, config.characteristics.media_profile), provider_profile=provider_profile
    )


async def _insert_model(
    session: AsyncSession,
    actor: Principal,
    scope: WorkspaceScope,
    body: ModelCreate,
    *,
    registry: Registry,
    source: ModelRow | None = None,
) -> Model:
    provider = await find_row(session, actor, ModelProviderRow, scope, body.provider_id, "write")
    await require_provider_access(session, registry, scope.organization_id, "model", provider.type)
    if not provider.enabled:
        raise disabled(provider.KIND, provider.id)
    model_settings(body.config, provider, {}, registry=registry, field="config")
    key = body.key or default_key(provider.type, body.config.model_name)
    mode = body.pricing_mode
    if mode is MISSING:
        if "pricing" in body.model_fields_set:
            mode = "custom" if body.pricing is not None else "none"
        else:
            mode = default_pricing_mode(provider.type)
    row = ModelRow(
        id=new_object_id("mdl"),
        organization_id=scope.organization_id,
        workspace_id=scope.workspace_id,
        provider_id=provider.id,
        key=key,
        name=body.name,
        description=body.description,
        config=body.config.model_dump(mode="json"),
        pricing_mode=mode,
        pricing=_dump_pricing(body.pricing),
        catalog_ref=_dump(body.catalog_ref),
        enabled=body.enabled,
        created_by_id=actor.id,
        updated_by_id=actor.id,
    )
    session.add(row)
    with unique_key(ModelRow.KIND, "uq_models_workspace_id_key", key):
        await session.flush()
    if source is None:
        audit_row(session, actor, row, "create", {"key": key})
    else:
        audit_row(session, actor, row, "duplicate", {"key": key, "source_id": source.id})
    return _view(row)


async def get_model(storage: Storage, actor: Principal, workspace_id: str, key: str) -> Model:
    async with short_session(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "read")
        return _view(await _find(session, actor, scope, key, "read"))


async def list_models(
    storage: Storage,
    actor: Principal,
    workspace_id: str,
    *,
    limit: int,
    cursor: str | None,
    include_pricing_status: bool = False,
) -> ModelPage:
    catalog = await current_catalog() if include_pricing_status else None
    statuses = None
    async with short_session(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "read")
        rows, next_cursor = await cursors.id_page(
            session,
            select(ModelRow).where(ModelRow.workspace_id == scope.workspace_id),
            ModelRow.key,
            kind="models",
            owner=scope.workspace_id,
            cursor=cursor,
            limit=limit,
            max_length=KEY_MAX_LENGTH,
        )
        if catalog is not None:
            providers = {}
            catalog_provider_ids = {row.provider_id for row in rows if row.pricing_mode == "catalog"}
            if catalog_provider_ids:
                providers = {
                    provider_id: (provider_type, config)
                    for provider_id, provider_type, config in await session.execute(
                        select(ModelProviderRow.id, ModelProviderRow.type, ModelProviderRow.config).where(
                            ModelProviderRow.workspace_id == scope.workspace_id,
                            ModelProviderRow.id.in_(catalog_provider_ids),
                        )
                    )
                }
            statuses = {}
            for row in rows:
                if row.pricing_mode == "catalog":
                    provider_type, config = providers[row.provider_id]
                    price = catalog_price(catalog, provider_type, config, ModelConfig.model_validate(row.config))
                    statuses[row.key] = pricing_status(row.pricing_mode, price)
                else:
                    statuses[row.key] = "priced" if row.pricing_mode == "custom" else "off"
    return ModelPage(items=[_view(row) for row in rows], next_cursor=next_cursor, pricing_status_by_key=statuses)


async def get_model_pricing(storage: Storage, actor: Principal, workspace_id: str, key: str) -> ModelPricing:
    catalog = await current_catalog()
    async with short_session(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "read")
        row = await _find(session, actor, scope, key, "read")
        price: HarnessModelPricingEntry | None = _pricing(row)
        mode = row.pricing_mode
        if mode == "catalog":
            provider = await find_row(
                session, actor, ModelProviderRow, scope, row.provider_id, "read", require_active=False
            )
            price = catalog_price(catalog, provider.type, provider.config, ModelConfig.model_validate(row.config))
    source = mode if mode != "none" and price is not None else None
    return ModelPricing(
        status=pricing_status(mode, price), effective_pricing=ModelPricingEntry.from_pricing(price), source=source
    )


async def preview_model_catalog_pricing(
    storage: Storage,
    actor: Principal,
    workspace_id: str,
    provider_id: str,
    model_name: str,
    model_api: str | None,
    *,
    registry: Registry,
) -> ModelPricing:
    catalog = await current_catalog()
    async with short_session(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "read")
        provider = await find_row(session, actor, ModelProviderRow, scope, provider_id, "read", require_active=False)
        await require_provider_access(session, registry, scope.organization_id, "model", provider.type)
        realtime = model_api is not None and _check_realtime_api(provider.type, model_api)
        mode = default_pricing_mode(provider.type)
        if mode == "none":
            return ModelPricing(status="off", effective_pricing=None, source=None)
        definition = registry.get("model", provider.type)
        model = ModelConfig(model_name=model_name, model_api=model_api or definition.supported_model_apis[0])
        if not realtime:
            _check_api(definition, model)
        price = catalog_price(catalog, provider.type, provider.config, model)
    return ModelPricing(
        status=pricing_status(mode, price),
        effective_pricing=ModelPricingEntry.from_pricing(price),
        source="catalog" if price else None,
    )


async def update_model(
    storage: Storage,
    actor: Principal,
    workspace_id: str,
    key: str,
    body: ModelUpdate,
    *,
    if_match: str | None,
    registry: Registry,
    config_changes: ModelConfigurationChanges | None = None,
) -> Model:
    async with transaction(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "read")
        row = await _find(session, actor, scope, key, "write", lock=True)
        require_match(if_match, row.key, row.version)
        if config_changes is not None:
            merged = {**row.config, **config_changes.model_dump(exclude_unset=True, mode="json")}
            body = body.model_copy(update={"config": ModelConfig.model_validate(merged)})
        values = given(body, "name", "description", "enabled")
        if "description" in values and values["description"] is None:
            values["description"] = ""
        provider_id = row.provider_id if body.provider_id is MISSING else body.provider_id
        moving = provider_id != row.provider_id
        config_updated = body.config is not MISSING and body.config.model_dump(mode="json") != row.config
        downgrade = config_changes is None and body.enabled is False and body.model_fields_set == {"enabled"}
        if not downgrade and not (moving or config_updated) and registry.app_owners:
            current = await session.get_one(ModelProviderRow, row.provider_id)
            await require_provider_access(session, registry, scope.organization_id, "model", current.type)
        if moving or config_updated:
            # The model spends its provider's credential. Lock a new provider against disable/delete.
            provider = await find_row(session, actor, ModelProviderRow, scope, provider_id, "write", lock=moving)
            await require_provider_access(session, registry, scope.organization_id, "model", provider.type)
            if moving and not provider.enabled:
                raise disabled(provider.KIND, provider.id)
            config = ModelConfig.model_validate(row.config) if body.config is MISSING else body.config
            model_settings(config, provider, {}, registry=registry, field="config")
            values["provider_id"] = provider.id
            if config_updated:
                values["config"] = config.model_dump(mode="json")
        mode = body.pricing_mode
        if mode is MISSING and body.pricing is not MISSING:
            if body.pricing is None:
                raise invalid("pricing_mode", "Select catalog or none explicitly to clear custom pricing")
            mode = "custom"
        if mode is not MISSING:
            values["pricing_mode"] = mode
            if mode == "custom":
                price = row.pricing if body.pricing is MISSING else _dump_pricing(body.pricing)
                if price is None:
                    raise invalid("pricing", "Custom pricing mode requires a price entry")
                values["pricing"] = price
            else:
                values["pricing"] = None
        if body.catalog_ref is not MISSING:
            values["catalog_ref"] = _dump(body.catalog_ref)
        changed = assign(row, values)
        if record_update(session, actor, row, changed):
            await session.flush()
        return _view(row)


async def _find(
    session: AsyncSession, actor: Principal, scope: WorkspaceScope, key: str, verb: Verb, *, lock: bool = False
) -> ModelRow:
    query = select(ModelRow).where(ModelRow.workspace_id == scope.workspace_id, ModelRow.key == key)
    if lock:
        query = query.with_for_update().execution_options(populate_existing=True)
    row = await session.scalar(query)
    if row is None:
        raise not_found(ModelRow.KIND, key)
    authorize(actor, scope, verb)
    if verb != "read":
        refuse_archived(await session.get_one(WorkspaceRow, scope.workspace_id))
    return row


def _dump(value: BaseModel | None) -> dict | None:
    return None if value is None else value.model_dump(mode="json")


def _view(row: ModelRow) -> Model:
    fields = {name: getattr(row, name) for name in Model.model_fields if name != "pricing"}
    return Model.model_validate({**fields, "pricing": ModelPricingEntry.from_pricing(_pricing(row))})


def _dump_pricing(value: ModelPricingEntry | None) -> dict | None:
    # Store the Harness declaration; the public Service DTO has its own wire names.
    return None if value is None else value.to_pricing().model_dump(mode="json")


def _pricing(row: ModelRow) -> HarnessModelPricingEntry | None:
    return None if row.pricing is None else HarnessModelPricingEntry.model_validate(row.pricing)


def model_settings(
    config: ModelConfig,
    provider: ResolvedProvider | ModelProviderRow,
    settings: Mapping[str, JsonValue],
    *,
    registry: Registry,
    field: str,
) -> ModelSettings:
    """Compose and check the settings of one live Model/Provider, without revealing any secrets."""
    definition = registry.get("model", provider.type)
    if config.model_api == "nexushub.live":
        try:
            split_name(config.model_name)
        except ValueError as exc:
            raise invalid("config.model_name", str(exc)) from None
    if _check_realtime_api(definition.type, config.model_api):
        return cast(
            ModelSettings,
            registry.check_model_settings(config.model_api, {**config.defaults(), **settings}, field=field),
        )
    _check_api(definition, config)
    effective = registry.check_model_settings(
        config.model_api,
        effective_settings(
            config.model_api,
            config.defaults(),
            settings,
            auto_prompt_cache=registry.auto_prompt_cache,
            model_name=config.model_name,
        ),
        field=field,
    )
    if "extra_headers" in effective:
        check_request_headers(
            definition,
            provider.config,
            cast(dict[str, str], effective["extra_headers"]),
            credential_configured=provider.credential is not None,
            static_names=tuple(provider.extra_headers),
            field=f"{field}.extra_headers",
        )
    return cast(ModelSettings, effective)


def _check_realtime_api(provider_type: str, model_api: str) -> bool:
    if (protocol := PROTOCOLS.get(model_api)) is None:
        return False
    if protocol.provider != provider_type:
        raise invalid("config.model_api", f"{model_api} requires a {protocol.provider} provider")
    return True


def _check_api(definition: ModelProviderDefinition, config: ModelConfig) -> None:
    if config.model_api in PROTOCOLS and config.characteristics.media_profile is not None:
        raise invalid("config.characteristics.media_profile", "Realtime APIs do not accept a native media profile")
    if config.model_api not in definition.supported_model_apis:
        raise invalid("config.model_api", f"{definition.type} supports {', '.join(definition.supported_model_apis)}")
