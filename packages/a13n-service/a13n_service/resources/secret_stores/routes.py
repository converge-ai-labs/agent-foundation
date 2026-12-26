"""Secret store management and bounded connection probes."""

from fastapi import APIRouter, Response

from a13n_service.infra.http import IfMatch, PageLimit, etag_responses, mcp_operation, tagged
from a13n_service.resources.secret_stores import service
from a13n_service.resources.secret_stores.requests import CurrentSecretRuntime
from a13n_service.resources.secret_stores.schemas import (
    SecretStore,
    SecretStoreCreate,
    SecretStorePage,
    SecretStoreType,
    SecretStoreUpdate,
    StoreId,
)
from a13n_service.tenancy.requests import Actor, WorkspaceId

router = APIRouter(prefix="/api/v1", tags=["secret-stores"])


@router.get("/secret-store-types", openapi_extra=mcp_operation("read"))
async def list_secret_store_types(
    workspace_id: WorkspaceId, actor: Actor, runtime: CurrentSecretRuntime
) -> list[SecretStoreType]:
    """List registered secret store types and operator profiles available to the workspace."""
    return await service.list_types(runtime.storage, runtime.secret_stores, actor, workspace_id)


@router.post("/secret-stores", responses=etag_responses(201), status_code=201)
async def create_secret_store(
    response: Response, workspace_id: WorkspaceId, body: SecretStoreCreate, actor: Actor, runtime: CurrentSecretRuntime
) -> SecretStore:
    """Register a workspace secret store using supplied credentials or an operator profile."""
    return tagged(
        response,
        await service.create_store(runtime.storage, runtime.secret_stores, runtime.keys, actor, workspace_id, body),
    )


@router.get("/secret-stores", openapi_extra=mcp_operation("read"))
async def list_secret_stores(
    workspace_id: WorkspaceId,
    actor: Actor,
    runtime: CurrentSecretRuntime,
    limit: PageLimit = 50,
    cursor: str | None = None,
) -> SecretStorePage:
    """List secret stores in the selected workspace."""
    return await service.list_stores(runtime.storage, actor, workspace_id, limit=limit, cursor=cursor)


@router.get("/secret-stores/{store_id}", responses=etag_responses(), openapi_extra=mcp_operation("read"))
async def get_secret_store(
    response: Response, workspace_id: WorkspaceId, store_id: StoreId, actor: Actor, runtime: CurrentSecretRuntime
) -> SecretStore:
    """Get secret store metadata without its authentication material."""
    return tagged(response, await service.get_store(runtime.storage, actor, workspace_id, store_id))


@router.patch("/secret-stores/{store_id}", responses=etag_responses())
async def update_secret_store(
    response: Response,
    workspace_id: WorkspaceId,
    store_id: StoreId,
    body: SecretStoreUpdate,
    actor: Actor,
    runtime: CurrentSecretRuntime,
    if_match: IfMatch = None,
) -> SecretStore:
    """Update a secret store. Replacing the configuration requires a complete replacement credential."""
    return tagged(
        response,
        await service.update_store(
            runtime.storage,
            runtime.secret_stores,
            runtime.keys,
            runtime.redis,
            actor,
            workspace_id,
            store_id,
            body,
            if_match=if_match,
        ),
    )


@router.delete("/secret-stores/{store_id}", status_code=204)
async def delete_secret_store(
    workspace_id: WorkspaceId, store_id: StoreId, actor: Actor, runtime: CurrentSecretRuntime, if_match: IfMatch = None
) -> None:
    """Delete a secret store that no egress credential references."""
    await service.delete_store(runtime.storage, actor, workspace_id, store_id, if_match=if_match)


@router.post("/secret-stores/{store_id}/test", status_code=204)
async def test_secret_store(
    workspace_id: WorkspaceId, store_id: StoreId, actor: Actor, runtime: CurrentSecretRuntime
) -> None:
    """Probe the secret store's authentication without accessing a selected secret."""
    await service.test_store(runtime.storage, runtime.secret_stores, runtime.keys, actor, workspace_id, store_id)
