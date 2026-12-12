"""Workspace-admin Cloudflare account operations, outside the MCP management surface."""

from fastapi import APIRouter, Response

from a13n_service.infra.http import IfMatch, PageLimit, etag_responses, tagged
from a13n_service.runs.requests import CurrentRuntime
from a13n_service.tenancy.requests import Actor, WorkspaceId

from . import service
from .schemas import Deployment, DeploymentCreate, DeploymentList, DeploymentRetry, DeploymentUpgrade

router = APIRouter(prefix="/api/v1/cloudflare-deployments", tags=["cloudflare-deployments"])


@router.get("")
async def list_cloudflare_deployments(
    workspace_id: WorkspaceId, actor: Actor, runtime: CurrentRuntime, limit: PageLimit = 50, cursor: str | None = None
) -> DeploymentList:
    """List non-retired deployments and report whether managed provisioning is available."""
    return await service.list_deployments(runtime, actor, workspace_id, limit=limit, cursor=cursor)


@router.get("/{deployment_id}", responses=etag_responses())
async def get_cloudflare_deployment(
    response: Response, workspace_id: WorkspaceId, deployment_id: str, actor: Actor, runtime: CurrentRuntime
) -> Deployment:
    return tagged(response, await service.get_deployment(runtime, actor, workspace_id, deployment_id))


@router.post("", status_code=202, responses=etag_responses(202))
async def create_cloudflare_deployment(
    response: Response, workspace_id: WorkspaceId, body: DeploymentCreate, actor: Actor, runtime: CurrentRuntime
) -> Deployment:
    return tagged(response, await service.create(runtime, actor, workspace_id, body))


@router.post("/{deployment_id}/retry", status_code=202, responses=etag_responses(202))
async def retry_cloudflare_deployment(
    response: Response,
    workspace_id: WorkspaceId,
    deployment_id: str,
    body: DeploymentRetry,
    actor: Actor,
    runtime: CurrentRuntime,
    if_match: IfMatch = None,
) -> Deployment:
    return tagged(response, await service.retry(runtime, actor, workspace_id, deployment_id, body, if_match))


@router.post("/{deployment_id}/retire", status_code=202, responses=etag_responses(202))
async def retire_cloudflare_deployment(
    response: Response,
    workspace_id: WorkspaceId,
    deployment_id: str,
    actor: Actor,
    runtime: CurrentRuntime,
    if_match: IfMatch = None,
) -> Deployment:
    return tagged(response, await service.retire(runtime, actor, workspace_id, deployment_id, if_match))


@router.post("/{deployment_id}/upgrade", status_code=202, responses=etag_responses(202))
async def upgrade_cloudflare_deployment(
    response: Response,
    workspace_id: WorkspaceId,
    deployment_id: str,
    body: DeploymentUpgrade,
    actor: Actor,
    runtime: CurrentRuntime,
    if_match: IfMatch = None,
) -> Deployment:
    """Queue an upgrade for the selected components and check the observed target fingerprint when supplied."""
    return tagged(response, await service.upgrade(runtime, actor, workspace_id, deployment_id, body, if_match))


@router.post("/{deployment_id}/cancel-upgrade", status_code=202, responses=etag_responses(202))
async def cancel_cloudflare_deployment_upgrade(
    response: Response,
    workspace_id: WorkspaceId,
    deployment_id: str,
    actor: Actor,
    runtime: CurrentRuntime,
    if_match: IfMatch = None,
) -> Deployment:
    return tagged(response, await service.cancel_upgrade(runtime, actor, workspace_id, deployment_id, if_match))
