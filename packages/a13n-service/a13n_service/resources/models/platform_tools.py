"""Explicit internal business operations; HTTP admission does not expand this surface."""

from typing import Annotated, Literal

from a13n_harness.pricing import ModelPricingEntry as HarnessModelPricingEntry
from pydantic import Field
from pydantic.experimental.missing_sentinel import MISSING

from a13n_service.infra import reads
from a13n_service.infra.errors import invalid
from a13n_service.infra.http import PageLimit
from a13n_service.infra.ids import ObjectId
from a13n_service.platform_tools import ToolContext as PlatformContext
from a13n_service.platform_tools import definition
from a13n_service.resources.models import media, read_views, service
from a13n_service.resources.models.catalog import ModelsDevCatalog, read_scoped_catalog
from a13n_service.resources.models.schemas import (
    CatalogRef,
    MediaDefaults,
    Model,
    ModelCatalog,
    ModelConfig,
    ModelConfigurationChanges,
    ModelCreate,
    ModelDuplicate,
    ModelPage,
    ModelPricing,
    ModelPricingEntry,
    ModelUpdate,
    PricingMode,
)
from a13n_service.resources.runtime import Runtime

type ToolContext = PlatformContext[Runtime]


class ModelCreation(ModelConfig):
    provider_id: ObjectId
    key: Annotated[str | None, Field(pattern=r"^[a-z0-9][a-z0-9.-]{0,127}$")] = None
    name: Annotated[str, Field(min_length=1, max_length=128)]
    description: Annotated[str, Field(max_length=2048)] = ""
    pricing_mode: PricingMode | MISSING = MISSING
    pricing: HarnessModelPricingEntry | None = None
    catalog_ref: CatalogRef | None = None
    enabled: bool = True


class ModelEdit(ModelConfigurationChanges):
    name: Annotated[str | MISSING, Field(min_length=1, max_length=128)] = MISSING
    description: Annotated[str | MISSING, Field(max_length=2048)] = MISSING
    pricing_mode: PricingMode | MISSING = MISSING
    pricing: HarnessModelPricingEntry | None = None
    catalog_ref: CatalogRef | None = None
    enabled: bool | MISSING = MISSING


async def duplicate_model(ctx: ToolContext, *, source_key: str, body: ModelDuplicate) -> Model:
    """Duplicate a Model under a new workspace key."""
    return await service.duplicate_model(
        ctx.runtime.storage, ctx.actor, ctx.workspace_id, source_key, body, registry=ctx.runtime.registry
    )


async def create_model(ctx: ToolContext, *, body: ModelCreation) -> Model:
    """Create a model with direct settings and complete typed advanced configuration."""
    metadata = body.model_dump(include=set(ModelCreate.model_fields) - {"config"}, exclude_unset=True)
    if "pricing" in metadata:
        metadata["pricing"] = ModelPricingEntry.from_pricing(body.pricing)
    config = ModelConfig.model_validate(body.model_dump(include=set(ModelConfig.model_fields)))
    return await service.create_model(
        ctx.runtime.storage,
        ctx.actor,
        ctx.workspace_id,
        ModelCreate.model_validate({**metadata, "config": config}),
        registry=ctx.runtime.registry,
    )


async def list_models(
    ctx: ToolContext, *, limit: PageLimit = 50, cursor: str | None = None, include_pricing_status: bool = False
) -> ModelPage:
    """List workspace model configurations with pagination; use the returned key when selecting an Agent model."""
    return await service.list_models(
        ctx.runtime.storage,
        ctx.actor,
        ctx.workspace_id,
        limit=limit,
        cursor=cursor,
        include_pricing_status=include_pricing_status,
    )


async def get_model(ctx: ToolContext, *, key: str) -> Model:
    """Read a configured model by key, including its settings, provider and version before editing."""
    return await service.get_model(ctx.runtime.storage, ctx.actor, ctx.workspace_id, key)


async def get_model_pricing(ctx: ToolContext, *, key: str) -> ModelPricing:
    """Read current pricing for a configured model by key."""
    return await service.get_model_pricing(ctx.runtime.storage, ctx.actor, ctx.workspace_id, key)


async def preview_model_catalog_pricing(
    ctx: ToolContext,
    *,
    provider_id: ObjectId,
    model_name: Annotated[str, Field(min_length=1, max_length=256)],
    model_api: Annotated[str | None, Field(pattern=r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+$", max_length=96)] = None,
) -> ModelPricing:
    """Preview the catalog price on the provider's exact channel for a proposed model."""
    return await service.preview_model_catalog_pricing(
        ctx.runtime.storage,
        ctx.actor,
        ctx.workspace_id,
        provider_id,
        model_name,
        model_api,
        registry=ctx.runtime.registry,
    )


async def update_model(ctx: ToolContext, *, key: str, expected_version: str, body: ModelEdit) -> Model:
    """Change specified model fields against the version read; preserve all omitted settings.

    Supplied native settings, pricing, characteristics, headers and raw-body sections
    replace those sections whole. Set `pricing_mode` to `none` to turn off pricing or to `catalog`
    to use catalog pricing. A null `pricing` without an explicit mode cannot clear a custom price.
    """
    values = body.model_dump(exclude_unset=True)
    if "pricing" in values:
        values["pricing"] = ModelPricingEntry.from_pricing(body.pricing)
    config_changes = ModelConfigurationChanges.model_validate(
        {name: value for name, value in values.items() if name in ModelConfig.model_fields}
    )
    metadata = ModelUpdate.model_validate(
        {name: value for name, value in values.items() if name not in ModelConfig.model_fields}
    )
    return await service.update_model(
        ctx.runtime.storage,
        ctx.actor,
        ctx.workspace_id,
        key,
        metadata,
        if_match=expected_version,
        registry=ctx.runtime.registry,
        config_changes=config_changes,
    )


async def get_model_catalog(
    ctx: ToolContext,
    *,
    provider: Annotated[
        str | None,
        Field(pattern="^[a-z0-9][a-z0-9_-]{0,127}$", description="Exact catalog channel ID, such as openrouter."),
    ] = None,
    model: Annotated[
        str | None,
        Field(min_length=1, max_length=256, description="Exact, case-sensitive model ID within the catalog channel."),
    ] = None,
    view: reads.View = "compact",
    query: reads.IndexQuery = None,
    capability: Annotated[str | None, Field(max_length=64)] = None,
    limit: Annotated[int | None, Field(ge=1, le=100)] = None,
    cursor: str | None = None,
    section: Literal["all", "characteristics", "pricing"] | None = None,
    offset: reads.Offset = 0,
    text_limit: reads.TextLimit = 4000,
    version: reads.Version = None,
) -> ModelCatalog | read_views.ModelCatalogPage | reads.TextRead:
    """Read public model metadata and prices. Filter by provider and model to avoid a large full-catalog response.

    Both filters match exactly and combine with AND; omitted filters leave that dimension unrestricted.
    No match returns empty items with the catalog status. Refreshes always fetch the full catalog when due.
    Select characteristics and catalog provenance here. Models follow their exact Harness pricing channel by default.
    """
    request = ctx.request
    catalog: ModelsDevCatalog = request.app.state.model_catalog
    result = await read_scoped_catalog(
        ctx.runtime.storage, ctx.actor, ctx.workspace_id, ctx.runtime.registry, catalog, provider=provider, model=model
    )
    if section is not None:
        return read_views.detail(result, section, offset=offset, limit=text_limit, version=version, query=query)
    if offset or version:
        raise invalid("section", "Select a section for fragment parameters")
    if view == "detailed" and query is None and (capability is None) and (limit is None) and (cursor is None):
        return result
    return read_views.select(
        result,
        view=view,
        query=query,
        capability=capability,
        limit=limit,
        cursor=cursor,
        provider=provider,
        model=model,
    )


async def get_media_defaults(ctx: ToolContext) -> MediaDefaults:
    """Read the deployment media-processing defaults available when authoring Agent input and output behavior."""
    return await media.get_media_defaults(ctx.runtime.storage, ctx.actor, ctx.workspace_id)


TOOLS = (
    definition(duplicate_model, group="models", effect="write"),
    definition(create_model, group="models", effect="write"),
    definition(list_models, group="models", effect="read"),
    definition(get_model, group="models", effect="read"),
    definition(get_model_pricing, group="models", effect="read"),
    definition(preview_model_catalog_pricing, group="models", effect="read"),
    definition(update_model, group="models", effect="write"),
    definition(get_model_catalog, group="models", effect="read"),
    definition(get_media_defaults, group="models", effect="read"),
)
