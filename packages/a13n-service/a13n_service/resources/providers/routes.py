"""One workspace collection per provider kind, and the registered types."""

from fastapi import APIRouter, Request, Response

from a13n_service.infra.http import IfMatch, PageLimit, etag_responses, mcp_operation, tagged
from a13n_service.providers.registry import ProviderKind
from a13n_service.resources.providers import discovery, oauth, service, vercel_options
from a13n_service.resources.providers.oauth import (
    AuthorizationCallback,
    AuthorizationDisconnect,
    AuthorizationStart,
    AuthorizationStatus,
    ProviderAuthorizationRequest,
)
from a13n_service.resources.providers.schemas import (
    Provider,
    ProviderCreate,
    ProviderModel,
    ProviderPage,
    ProviderTest,
    ProviderTypePage,
    ProviderUpdate,
)
from a13n_service.resources.providers.tables import (
    BrowserProviderRow,
    ConnectorProviderRow,
    EnvironmentProviderRow,
    MemoryProviderRow,
    ModelProviderRow,
    ProviderRow,
    WebProviderRow,
)
from a13n_service.resources.requests import CurrentRuntime
from a13n_service.tenancy.requests import Actor, WorkspaceId

router = APIRouter(prefix="/api/v1", tags=["providers"])


def _add_routes(row_type: type[ProviderRow]) -> None:
    kind = row_type.PROVIDER_KIND
    collection = f"/{kind}-providers"
    item = collection + "/{provider_id}"

    # Every kind shares these handlers; the summary and operation name carry the kind.
    @router.post(
        collection,
        responses=etag_responses(201),
        response_model=Provider,
        status_code=201,
        summary=f"Create {kind} provider",
        name=f"create_{kind}_provider",
        openapi_extra=mcp_operation("write"),
    )
    async def create_provider(
        response: Response, workspace_id: WorkspaceId, body: ProviderCreate, actor: Actor, runtime: CurrentRuntime
    ) -> Provider:
        result = await service.create_provider(
            runtime.storage, actor, row_type, workspace_id, body, registry=runtime.registry, keys=runtime.keys
        )
        return tagged(response, result)

    @router.get(
        collection,
        response_model=ProviderPage,
        summary=f"List {kind} providers",
        name=f"list_{kind}_providers",
        openapi_extra=mcp_operation("read"),
    )
    async def list_providers(
        workspace_id: WorkspaceId,
        actor: Actor,
        runtime: CurrentRuntime,
        limit: PageLimit = 50,
        cursor: str | None = None,
    ) -> ProviderPage:
        return await service.list_providers(
            runtime.storage, actor, row_type, workspace_id, limit=limit, cursor=cursor, registry=runtime.registry
        )

    @router.get(
        item,
        responses=etag_responses(),
        response_model=Provider,
        summary=f"Get {kind} provider",
        name=f"get_{kind}_provider",
        openapi_extra=mcp_operation("read"),
    )
    async def get_provider(
        response: Response, workspace_id: WorkspaceId, provider_id: str, actor: Actor, runtime: CurrentRuntime
    ) -> Provider:
        result = await service.get_provider(
            runtime.storage, actor, row_type, workspace_id, provider_id, registry=runtime.registry
        )
        return tagged(response, result)

    @router.patch(
        item,
        responses=etag_responses(),
        response_model=Provider,
        summary=f"Update {kind} provider",
        name=f"update_{kind}_provider",
        openapi_extra=mcp_operation("write"),
    )
    async def update_provider(
        response: Response,
        workspace_id: WorkspaceId,
        provider_id: str,
        body: ProviderUpdate,
        actor: Actor,
        runtime: CurrentRuntime,
        if_match: IfMatch = None,
    ) -> Provider:
        """Omitted credentials and extra headers keep their saved values, including when `config` changes."""
        result = await service.update_provider(
            runtime.storage,
            actor,
            row_type,
            workspace_id,
            provider_id,
            body,
            if_match=if_match,
            registry=runtime.registry,
            keys=runtime.keys,
            policy=runtime.endpoint_policy,
            settings=runtime.settings.providers,
        )
        return tagged(response, result)

    @router.post(
        item + "/test",
        response_model=ProviderTest,
        summary=f"Test {kind} provider",
        name=f"test_{kind}_provider",
        openapi_extra=mcp_operation("write"),
    )
    async def test_provider(
        workspace_id: WorkspaceId, provider_id: str, actor: Actor, runtime: CurrentRuntime
    ) -> ProviderTest:
        return await service.test_provider(
            runtime.storage,
            actor,
            row_type,
            workspace_id,
            provider_id,
            registry=runtime.registry,
            keys=runtime.keys,
            policy=runtime.endpoint_policy,
            settings=runtime.settings.providers,
        )


for _row_type in (
    ModelProviderRow,
    EnvironmentProviderRow,
    ConnectorProviderRow,
    WebProviderRow,
    MemoryProviderRow,
    BrowserProviderRow,
):
    _add_routes(_row_type)


@router.get("/provider-types/{kind}", response_model=ProviderTypePage, openapi_extra=mcp_operation("read"))
async def list_provider_types(
    kind: ProviderKind, workspace_id: WorkspaceId, actor: Actor, runtime: CurrentRuntime
) -> ProviderTypePage:
    return await service.scoped_provider_types(runtime.storage, actor, workspace_id, runtime.registry, kind)


@router.get("/model-providers/{provider_id}/authorization", response_model=AuthorizationStatus)
async def model_authorization(
    workspace_id: WorkspaceId, provider_id: str, actor: Actor, runtime: CurrentRuntime
) -> AuthorizationStatus:
    return await oauth.status(
        runtime.storage, actor, workspace_id, provider_id, keys=runtime.keys, settings=runtime.settings.providers
    )


@router.post("/model-providers/{provider_id}/authorize", response_model=AuthorizationStart)
async def authorize_model(
    workspace_id: WorkspaceId,
    provider_id: str,
    body: ProviderAuthorizationRequest,
    actor: Actor,
    runtime: CurrentRuntime,
) -> AuthorizationStart:
    result = await oauth.authorize(
        runtime.storage,
        actor,
        workspace_id,
        provider_id,
        body,
        keys=runtime.keys,
        registry=runtime.registry,
        settings=runtime.settings.providers,
    )
    return result


@router.post("/model-providers/{provider_id}/authorization/callback", response_model=AuthorizationStatus)
async def complete_model_authorization(
    workspace_id: WorkspaceId, provider_id: str, body: AuthorizationCallback, actor: Actor, runtime: CurrentRuntime
) -> AuthorizationStatus:
    return await oauth.complete(
        runtime.storage,
        actor,
        workspace_id,
        provider_id,
        body,
        keys=runtime.keys,
        registry=runtime.registry,
        settings=runtime.settings.providers,
    )


@router.delete("/model-providers/{provider_id}/authorization", response_model=AuthorizationDisconnect)
async def disconnect_model_authorization(
    workspace_id: WorkspaceId, provider_id: str, actor: Actor, runtime: CurrentRuntime
) -> AuthorizationDisconnect:
    return await oauth.disconnect(
        runtime.storage,
        actor,
        workspace_id,
        provider_id,
        keys=runtime.keys,
    )


@router.get(
    "/model-providers/{provider_id}/models",
    response_model=list[ProviderModel],
    openapi_extra=mcp_operation("read"),
)
async def discover_model_provider_models(
    request: Request, workspace_id: WorkspaceId, provider_id: str, actor: Actor, runtime: CurrentRuntime
) -> list[ProviderModel]:
    return await discovery.discover_models(
        runtime.storage,
        actor,
        workspace_id,
        provider_id,
        registry=runtime.registry,
        keys=runtime.keys,
        policy=runtime.endpoint_policy,
        settings=runtime.settings.providers,
        catalog=request.app.state.model_catalog,
    )


@router.post(
    "/environment-provider-options/vercel",
    response_model=vercel_options.VercelOptions,
    openapi_extra=mcp_operation("read"),
)
async def vercel_provider_options(
    workspace_id: WorkspaceId, body: vercel_options.VercelOptionsRequest, actor: Actor, runtime: CurrentRuntime
) -> vercel_options.VercelOptions:
    """List accessible teams, or projects in a selected team, using an unsaved credential."""
    return await vercel_options.choices(runtime, actor, workspace_id, body)
