"""Credential administration; writes are never admitted to Run platform tools."""

from fastapi import APIRouter, Response

from a13n_service.app_provenance import AppIdFilter
from a13n_service.infra.http import IfMatch, PageLimit, etag_responses, mcp_operation, tagged
from a13n_service.resources.egress_credentials import service
from a13n_service.resources.egress_credentials.schemas import (
    Credential,
    CredentialCreate,
    CredentialPage,
    CredentialRotation,
    CredentialUpdate,
    SecretOptions,
)
from a13n_service.resources.requests import CurrentRuntime
from a13n_service.tenancy.requests import Actor, WorkspaceId

router = APIRouter(prefix="/api/v1/egress-credentials", tags=["egress-credentials"])


@router.post("", responses=etag_responses(201), response_model=Credential, status_code=201)
async def create_egress_credential(
    response: Response, workspace_id: WorkspaceId, body: CredentialCreate, actor: Actor, runtime: CurrentRuntime
) -> Credential:
    return tagged(response, await service.create_credential(runtime.storage, runtime.keys, actor, workspace_id, body))


@router.get("", response_model=CredentialPage, openapi_extra=mcp_operation("read"))
async def list_egress_credentials(
    workspace_id: WorkspaceId,
    actor: Actor,
    runtime: CurrentRuntime,
    limit: PageLimit = 50,
    cursor: str | None = None,
    app_id: AppIdFilter | None = None,
) -> CredentialPage:
    return await service.list_credentials(
        runtime.storage, actor, workspace_id, limit=limit, cursor=cursor, app_id=app_id
    )


@router.get("/secret-options", response_model=SecretOptions)
async def list_egress_secret_options(
    response: Response, workspace_id: WorkspaceId, actor: Actor, runtime: CurrentRuntime
) -> SecretOptions:
    response.headers["Cache-Control"] = "private, no-store"
    return await service.secret_options(runtime.storage, actor, workspace_id)


@router.get(
    "/{credential_id}", responses=etag_responses(), response_model=Credential, openapi_extra=mcp_operation("read")
)
async def get_egress_credential(
    response: Response, workspace_id: WorkspaceId, credential_id: str, actor: Actor, runtime: CurrentRuntime
) -> Credential:
    return tagged(response, await service.get_credential(runtime.storage, actor, workspace_id, credential_id))


@router.patch("/{credential_id}", responses=etag_responses(), response_model=Credential)
async def update_egress_credential(
    response: Response,
    workspace_id: WorkspaceId,
    credential_id: str,
    body: CredentialUpdate,
    actor: Actor,
    runtime: CurrentRuntime,
    if_match: IfMatch = None,
) -> Credential:
    return tagged(
        response,
        await service.update_credential(runtime.storage, actor, workspace_id, credential_id, body, if_match=if_match),
    )


@router.put("/{credential_id}/value", responses=etag_responses(202), response_model=Credential, status_code=202)
async def rotate_egress_credential(
    response: Response,
    workspace_id: WorkspaceId,
    credential_id: str,
    body: CredentialRotation,
    actor: Actor,
    runtime: CurrentRuntime,
    if_match: IfMatch = None,
) -> Credential:
    return tagged(
        response,
        await service.rotate_credential(
            runtime.storage,
            runtime.keys,
            actor,
            workspace_id,
            credential_id,
            body,
            if_match=if_match,
            redis=runtime.redis,
        ),
    )


@router.post("/{credential_id}/revoke", responses=etag_responses(202), response_model=Credential, status_code=202)
async def revoke_egress_credential(
    response: Response,
    workspace_id: WorkspaceId,
    credential_id: str,
    actor: Actor,
    runtime: CurrentRuntime,
    if_match: IfMatch = None,
) -> Credential:
    return tagged(
        response,
        await service.revoke_credential(
            runtime.storage, actor, workspace_id, credential_id, if_match=if_match, redis=runtime.redis
        ),
    )


@router.post("/{credential_id}/sync", responses=etag_responses(), response_model=Credential)
async def sync_egress_credential(
    response: Response, workspace_id: WorkspaceId, credential_id: str, actor: Actor, runtime: CurrentRuntime
) -> Credential:
    return tagged(
        response,
        await service.request_sync(runtime.storage, actor, workspace_id, credential_id, redis=runtime.redis),
    )
