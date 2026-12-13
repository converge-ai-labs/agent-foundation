"""Workspace models by key, the model catalog they start from and the workspace's media-understanding defaults."""

from typing import Annotated, Literal

from fastapi import APIRouter, Query, Request, Response

from a13n_service.infra import reads
from a13n_service.infra.errors import invalid
from a13n_service.infra.http import IfMatch, PageLimit, etag_responses, key_tagged, mcp_operation, tagged
from a13n_service.resources.models import media, read_views, service
from a13n_service.resources.models.catalog import ModelsDevCatalog, read_scoped_catalog
from a13n_service.resources.models.schemas import (
    MediaDefaults,
    MediaUnderstandingSelection,
    Model,
    ModelCatalog,
    ModelCreate,
    ModelDuplicate,
    ModelPage,
    ModelPricing,
    ModelUpdate,
)
from a13n_service.resources.requests import CurrentRuntime
from a13n_service.tenancy.requests import Actor, WorkspaceId

router = APIRouter(prefix="/api/v1", tags=["models"])


@router.post(
    "/models",
    responses=etag_responses(201),
    response_model=Model,
    status_code=201,
    openapi_extra=mcp_operation("write"),
)
async def create_model(
    response: Response, workspace_id: WorkspaceId, body: ModelCreate, actor: Actor, runtime: CurrentRuntime
) -> Model:
    """Needs `write` on the workspace and on the model's provider, whose credential the model spends."""
    result = await service.create_model(runtime.storage, actor, workspace_id, body, registry=runtime.registry)
    return key_tagged(response, result)


@router.get("/models", response_model=ModelPage, openapi_extra=mcp_operation("read"))
async def list_models(
    workspace_id: WorkspaceId,
    actor: Actor,
    runtime: CurrentRuntime,
    limit: PageLimit = 50,
    cursor: str | None = None,
    include_pricing_status: bool = False,
) -> ModelPage:
    return await service.list_models(
        runtime.storage, actor, workspace_id, limit=limit, cursor=cursor, include_pricing_status=include_pricing_status
    )


@router.get("/models/{key}", responses=etag_responses(), response_model=Model, openapi_extra=mcp_operation("read"))
async def get_model(
    response: Response, workspace_id: WorkspaceId, key: str, actor: Actor, runtime: CurrentRuntime
) -> Model:
    return key_tagged(response, await service.get_model(runtime.storage, actor, workspace_id, key))


@router.get("/models/{key}/pricing", response_model=ModelPricing, openapi_extra=mcp_operation("read"))
async def get_model_pricing(workspace_id: WorkspaceId, key: str, actor: Actor, runtime: CurrentRuntime) -> ModelPricing:
    """Read the current pricing policy and price entry for a configured model."""
    return await service.get_model_pricing(runtime.storage, actor, workspace_id, key)


@router.get(
    "/model-providers/{provider_id}/catalog-pricing",
    response_model=ModelPricing,
    openapi_extra=mcp_operation("read"),
)
async def preview_model_catalog_pricing(
    workspace_id: WorkspaceId,
    provider_id: str,
    actor: Actor,
    runtime: CurrentRuntime,
    model_name: Annotated[str, Query(min_length=1, max_length=256)],
    model_api: Annotated[str | None, Query(pattern=r"^[a-z][a-z0-9_]*(?:\.[a-z][a-z0-9_]*)+$", max_length=96)] = None,
) -> ModelPricing:
    """Preview the catalog price on the provider's exact channel for a proposed model."""
    return await service.preview_model_catalog_pricing(
        runtime.storage, actor, workspace_id, provider_id, model_name, model_api, registry=runtime.registry
    )


@router.post(
    "/models/{key}/duplicate",
    responses=etag_responses(201),
    response_model=Model,
    status_code=201,
    openapi_extra=mcp_operation("write"),
)
async def duplicate_model(
    response: Response, workspace_id: WorkspaceId, key: str, body: ModelDuplicate, actor: Actor, runtime: CurrentRuntime
) -> Model:
    result = await service.duplicate_model(runtime.storage, actor, workspace_id, key, body, registry=runtime.registry)
    return key_tagged(response, result)


@router.patch("/models/{key}", responses=etag_responses(), response_model=Model, openapi_extra=mcp_operation("write"))
async def update_model(
    response: Response,
    workspace_id: WorkspaceId,
    key: str,
    body: ModelUpdate,
    actor: Actor,
    runtime: CurrentRuntime,
    if_match: IfMatch = None,
) -> Model:
    """A configuration change also needs `write` on the model's provider."""
    result = await service.update_model(
        runtime.storage, actor, workspace_id, key, body, if_match=if_match, registry=runtime.registry
    )
    return key_tagged(response, result)


@router.get(
    "/model-catalog",
    response_model=ModelCatalog | read_views.ModelCatalogPage | reads.TextRead,
    openapi_extra=mcp_operation("read"),
)
async def get_model_catalog(
    request: Request,
    workspace_id: WorkspaceId,
    actor: Actor,
    runtime: CurrentRuntime,
    provider: Annotated[
        str | None,
        Query(pattern=r"^[a-z0-9][a-z0-9_-]{0,127}$", description="Exact catalog channel ID, such as openrouter."),
    ] = None,
    model: Annotated[
        str | None,
        Query(min_length=1, max_length=256, description="Exact, case-sensitive model ID within the catalog channel."),
    ] = None,
    view: reads.View = "detailed",
    query: reads.IndexQuery = None,
    capability: Annotated[str | None, Query(max_length=64)] = None,
    limit: Annotated[int | None, Query(ge=1, le=100)] = None,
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
    catalog: ModelsDevCatalog = request.app.state.model_catalog
    result = await read_scoped_catalog(
        runtime.storage, actor, workspace_id, runtime.registry, catalog, provider=provider, model=model
    )
    if section is not None:
        return read_views.detail(result, section, offset=offset, limit=text_limit, version=version, query=query)
    if offset or version:
        raise invalid("section", "Select a section for fragment parameters")
    if view == "detailed" and query is None and capability is None and limit is None and cursor is None:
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


@router.get(
    "/media-understanding-defaults",
    responses=etag_responses(),
    response_model=MediaDefaults,
    openapi_extra=mcp_operation("read"),
)
async def get_media_defaults(
    response: Response, workspace_id: WorkspaceId, actor: Actor, runtime: CurrentRuntime
) -> MediaDefaults:
    return tagged(response, await media.get_media_defaults(runtime.storage, actor, workspace_id))


@router.put(
    "/media-understanding-defaults",
    responses=etag_responses(),
    response_model=MediaDefaults,
    openapi_extra=mcp_operation("write"),
)
async def replace_media_defaults(
    response: Response,
    workspace_id: WorkspaceId,
    body: MediaUnderstandingSelection,
    actor: Actor,
    runtime: CurrentRuntime,
    if_match: IfMatch = None,
) -> MediaDefaults:
    """Replaces all three kinds; each model must declare it understands its kind. Requires workspace admin."""
    replaced = await media.replace_media_defaults(
        runtime.storage, runtime.access, actor, workspace_id, body, if_match=if_match, registry=runtime.registry
    )
    return tagged(response, replaced)
