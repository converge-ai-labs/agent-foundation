"""Managed Browser metadata and explicit human control."""

from typing import Annotated

from fastapi import APIRouter, Body, Request, Response

from a13n_service.app_provenance import AppIdFilter
from a13n_service.infra.http import IfMatch, PageLimit, etag, etag_responses, mcp_operation, tagged
from a13n_service.runs.browsers import control, geometry, service, viewer
from a13n_service.runs.browsers.schemas import (
    Browser,
    BrowserAttach,
    BrowserBinding,
    BrowserBindingInput,
    BrowserBindingsUpdate,
    BrowserBindingsView,
    BrowserCreate,
    BrowserPage,
    BrowserTakeover,
    BrowserViewer,
    GeometryChange,
    GeometryResult,
    RenewControl,
)
from a13n_service.runs.requests import CurrentRuntime
from a13n_service.tenancy.requests import Actor, WorkspaceId

router = APIRouter(prefix="/api/v1", tags=["browsers"])


@router.post("/browsers", status_code=201, openapi_extra=mcp_operation("write"), responses=etag_responses(201))
async def create_browser(
    runtime: CurrentRuntime, response: Response, workspace_id: WorkspaceId, actor: Actor, body: BrowserCreate
) -> Browser:
    return tagged(response, await service.create(runtime, actor, workspace_id, body))


@router.post("/browsers/attach", status_code=201, openapi_extra=mcp_operation("write"), responses=etag_responses(201))
async def attach_browser(
    runtime: CurrentRuntime, response: Response, workspace_id: WorkspaceId, actor: Actor, body: BrowserAttach
) -> Browser:
    return tagged(response, await service.attach(runtime, actor, workspace_id, body))


@router.get("/browsers", openapi_extra=mcp_operation("read"))
async def list_browsers(
    runtime: CurrentRuntime,
    workspace_id: WorkspaceId,
    actor: Actor,
    limit: PageLimit = 50,
    cursor: str | None = None,
    app_id: AppIdFilter | None = None,
) -> BrowserPage:
    return await service.list_browsers(runtime, actor, workspace_id, limit=limit, cursor=cursor, app_id=app_id)


@router.get("/browsers/{browser_id}", openapi_extra=mcp_operation("read"), responses=etag_responses())
async def get_browser(
    runtime: CurrentRuntime, response: Response, workspace_id: WorkspaceId, actor: Actor, browser_id: str
) -> Browser:
    return tagged(response, await service.get(runtime, actor, workspace_id, browser_id))


@router.post("/browsers/{browser_id}/prepare", openapi_extra=mcp_operation("write"), responses=etag_responses())
async def prepare_browser(
    runtime: CurrentRuntime, response: Response, workspace_id: WorkspaceId, actor: Actor, browser_id: str
) -> Browser:
    return tagged(response, await service.prepare(runtime, actor, workspace_id, browser_id))


@router.post("/browsers/{browser_id}/stop", openapi_extra=mcp_operation("write"), responses=etag_responses())
async def stop_browser(
    runtime: CurrentRuntime,
    response: Response,
    workspace_id: WorkspaceId,
    actor: Actor,
    browser_id: str,
    if_match: IfMatch = None,
) -> Browser:
    return tagged(response, await service.stop(runtime, actor, workspace_id, browser_id, if_match=if_match))


@router.post("/browsers/{browser_id}/release", openapi_extra=mcp_operation("write"), responses=etag_responses())
async def release_browser(
    runtime: CurrentRuntime,
    response: Response,
    workspace_id: WorkspaceId,
    actor: Actor,
    browser_id: str,
    if_match: IfMatch = None,
) -> Browser:
    return tagged(response, await service.release(runtime, actor, workspace_id, browser_id, if_match=if_match))


@router.get("/threads/{thread_id}/browser", openapi_extra=mcp_operation("read"))
async def get_binding(
    runtime: CurrentRuntime, workspace_id: WorkspaceId, actor: Actor, thread_id: str
) -> BrowserBinding | None:
    items, _ = await service.bindings(runtime, actor, workspace_id, thread_id)
    return service.single_binding(thread_id, items)


@router.put("/threads/{thread_id}/browser", openapi_extra=mcp_operation("write"))
async def bind_browser(
    runtime: CurrentRuntime,
    workspace_id: WorkspaceId,
    actor: Actor,
    thread_id: str,
    body: Annotated[BrowserBindingInput | None, Body()] = None,
    if_match: IfMatch = None,
) -> BrowserBinding | None:
    await service.bind(
        runtime, actor, workspace_id, thread_id, [body] if body else [], if_match=if_match, singular=True
    )
    return body


@router.get("/threads/{thread_id}/browsers", openapi_extra=mcp_operation("read"), responses=etag_responses())
async def get_browser_bindings(
    runtime: CurrentRuntime, response: Response, workspace_id: WorkspaceId, actor: Actor, thread_id: str
) -> BrowserBindingsView:
    """List desired browser bindings in default-first order."""
    items, version = await service.bindings(runtime, actor, workspace_id, thread_id)
    response.headers["ETag"] = etag(thread_id, version)
    return BrowserBindingsView(items=items)


@router.put("/threads/{thread_id}/browsers", openapi_extra=mcp_operation("write"), responses=etag_responses())
async def replace_browser_bindings(
    runtime: CurrentRuntime,
    response: Response,
    workspace_id: WorkspaceId,
    actor: Actor,
    thread_id: str,
    body: BrowserBindingsUpdate,
    if_match: IfMatch = None,
) -> BrowserBindingsView:
    """Replace all desired browser bindings, with the default first."""
    version = await service.bind(runtime, actor, workspace_id, thread_id, body.items, if_match=if_match)
    response.headers["ETag"] = etag(thread_id, version)
    return BrowserBindingsView(items=body.items)


@router.post("/browsers/{browser_id}/takeover", responses=etag_responses())
async def takeover_browser(
    runtime: CurrentRuntime,
    response: Response,
    workspace_id: WorkspaceId,
    actor: Actor,
    browser_id: str,
    body: BrowserTakeover | None = None,
    if_match: IfMatch = None,
) -> Browser:
    return tagged(
        response,
        await control.takeover(runtime, actor, workspace_id, browser_id, body or BrowserTakeover(), if_match=if_match),
    )


@router.post("/browsers/{browser_id}/renew", responses=etag_responses())
async def renew_browser_control(
    runtime: CurrentRuntime,
    response: Response,
    workspace_id: WorkspaceId,
    actor: Actor,
    browser_id: str,
    body: RenewControl,
) -> Browser:
    return tagged(response, await control.renew(runtime, actor, workspace_id, browser_id, body))


@router.post("/browsers/{browser_id}/handback", responses=etag_responses())
async def handback_browser(
    runtime: CurrentRuntime,
    response: Response,
    workspace_id: WorkspaceId,
    actor: Actor,
    browser_id: str,
    if_match: IfMatch = None,
) -> Browser:
    return tagged(response, await control.handback(runtime, actor, workspace_id, browser_id, if_match=if_match))


@router.post("/browsers/{browser_id}/viewer")
async def browser_viewer(
    runtime: CurrentRuntime,
    request: Request,
    response: Response,
    workspace_id: WorkspaceId,
    actor: Actor,
    browser_id: str,
) -> BrowserViewer:
    response.headers["Cache-Control"] = "no-store"
    return viewer.public_viewer(request, browser_id, await control.viewer(runtime, actor, workspace_id, browser_id))


@router.post("/browsers/{browser_id}/geometry")
async def change_browser_geometry(
    runtime: CurrentRuntime,
    workspace_id: WorkspaceId,
    actor: Actor,
    browser_id: str,
    body: GeometryChange,
) -> GeometryResult:
    """Resize the managed browser during the current human control episode."""
    return await geometry.human_geometry(runtime, actor, workspace_id, browser_id, body)
