"""Environment instances of a workspace, and a thread's desired mounts under the thread's `If-Match`."""

from typing import Annotated

from fastapi import APIRouter, Query, Response

from a13n_service.app_provenance import AppIdFilter
from a13n_service.infra.http import IfMatch, PageLimit, etag, etag_responses, mcp_operation, tagged
from a13n_service.providers.environment.kubernetes import LogQuery, Logs
from a13n_service.providers.metrics import QueryResult
from a13n_service.runs.environments import (
    bindings,
    desktop_preview,
    e2b_creation,
    kubernetes,
    mounts,
    project_files,
    service,
)
from a13n_service.runs.environments.monitoring.bindings import Selection
from a13n_service.runs.environments.monitoring.proxy import LocalResult
from a13n_service.runs.environments.monitoring.query import (
    CollectorStatus,
    EnvironmentQuery,
    collector_status,
    query_environment,
)
from a13n_service.runs.environments.schemas import (
    ComputerCheck,
    DebugHold,
    EnvironmentPage,
    EnvironmentUpdate,
    EnvironmentView,
    ExternalTargetCreate,
    InlineEnvironmentCreate,
    ManagedEnvironmentCreate,
    MountCreate,
    MountPage,
    MountUpdate,
    MountView,
    SessionBindingUpdate,
    SessionBindingView,
)
from a13n_service.runs.environments.tables import STATUSES
from a13n_service.runs.requests import CurrentRuntime
from a13n_service.tenancy.requests import Actor, WorkspaceId

router = APIRouter(prefix="/api/v1", tags=["environments"])


@router.get("/environments", response_model=EnvironmentPage, openapi_extra=mcp_operation("read"))
async def list_environments(
    runtime: CurrentRuntime,
    workspace_id: WorkspaceId,
    actor: Actor,
    status: Annotated[str | None, Query(pattern=f"^({'|'.join(STATUSES)})$")] = None,
    app_id: AppIdFilter | None = None,
    limit: PageLimit = 50,
    cursor: str | None = None,
) -> EnvironmentPage:
    return await service.list_environments(
        runtime, actor, workspace_id, status=status, limit=limit, cursor=cursor, app_id=app_id
    )


@router.post(
    "/environments",
    responses=etag_responses(201),
    response_model=EnvironmentView,
    status_code=201,
    openapi_extra=mcp_operation("write"),
)
async def create_environment(
    runtime: CurrentRuntime,
    response: Response,
    workspace_id: WorkspaceId,
    body: ManagedEnvironmentCreate | InlineEnvironmentCreate | ExternalTargetCreate,
    actor: Actor,
) -> EnvironmentView:
    """Create a managed instance from a template or provider recipe, or register an external envd target."""
    match body:
        case ManagedEnvironmentCreate() | InlineEnvironmentCreate():
            result = await service.reserve_environment(runtime, actor, workspace_id, body)
        case ExternalTargetCreate():
            result = await service.register_external(runtime, actor, workspace_id, body)
    return tagged(response, result)


@router.get(
    "/environments/{environment_id}",
    responses=etag_responses(),
    response_model=EnvironmentView,
    openapi_extra=mcp_operation("read"),
)
async def get_environment(
    runtime: CurrentRuntime, response: Response, workspace_id: WorkspaceId, environment_id: str, actor: Actor
) -> EnvironmentView:
    result = await service.get_environment(runtime, actor, workspace_id, environment_id)
    if result.client_connection is not None:
        response.headers["cache-control"] = "no-store"
    return tagged(response, result)


@router.get(
    "/environments/{environment_id}/kubernetes/diagnostics",
    response_model=kubernetes.InstanceDiagnostics,
    openapi_extra=mcp_operation("read"),
)
async def get_kubernetes_environment_diagnostics(
    runtime: CurrentRuntime,
    workspace_id: WorkspaceId,
    environment_id: str,
    actor: Actor,
) -> kubernetes.InstanceDiagnostics:
    return await kubernetes.inspect(runtime, actor, workspace_id, environment_id)


@router.get(
    "/environments/{environment_id}/kubernetes/logs",
    response_model=Logs,
    openapi_extra=mcp_operation("read"),
)
async def get_kubernetes_environment_logs(
    runtime: CurrentRuntime,
    workspace_id: WorkspaceId,
    environment_id: str,
    actor: Actor,
    query: Annotated[LogQuery, Query()],
) -> Logs:
    return await kubernetes.logs(runtime, actor, workspace_id, environment_id, query)


@router.patch(
    "/environments/{environment_id}",
    responses=etag_responses(),
    response_model=EnvironmentView,
    openapi_extra=mcp_operation("write"),
)
async def update_environment(
    runtime: CurrentRuntime,
    response: Response,
    workspace_id: WorkspaceId,
    environment_id: str,
    body: EnvironmentUpdate,
    actor: Actor,
    if_match: IfMatch = None,
) -> EnvironmentView:
    result = await service.update_environment(runtime, actor, workspace_id, environment_id, body, if_match=if_match)
    return tagged(response, result)


@router.post(
    "/environments/{environment_id}/metrics/query",
    response_model=QueryResult | LocalResult,
)
async def query_environment_metrics(
    runtime: CurrentRuntime, workspace_id: WorkspaceId, environment_id: str, body: EnvironmentQuery, actor: Actor
) -> QueryResult | LocalResult:
    return await query_environment(runtime, actor, workspace_id, environment_id, body)


@router.get(
    "/environments/{environment_id}/metrics/collector",
    response_model=CollectorStatus,
)
async def get_collector_status(
    runtime: CurrentRuntime, workspace_id: WorkspaceId, environment_id: str, actor: Actor
) -> CollectorStatus:
    return await collector_status(runtime, actor, workspace_id, environment_id)


@router.put(
    "/environments/{environment_id}/metrics-binding",
    responses=etag_responses(),
    response_model=EnvironmentView,
)
async def select_metrics_source(
    runtime: CurrentRuntime,
    response: Response,
    workspace_id: WorkspaceId,
    environment_id: str,
    body: Selection,
    actor: Actor,
    if_match: IfMatch = None,
) -> EnvironmentView:
    return tagged(
        response,
        await service.select_metrics_source(
            runtime,
            actor,
            workspace_id,
            environment_id,
            body,
            if_match=if_match,
        ),
    )


@router.put(
    "/environments/{environment_id}/debug-hold",
    responses=etag_responses(),
    response_model=EnvironmentView,
    openapi_extra=mcp_operation("write"),
)
async def set_environment_debug_hold(
    runtime: CurrentRuntime,
    response: Response,
    workspace_id: WorkspaceId,
    environment_id: str,
    body: DebugHold,
    actor: Actor,
    if_match: IfMatch = None,
) -> EnvironmentView:
    return tagged(
        response,
        await service.set_debug_hold(
            runtime,
            actor,
            workspace_id,
            environment_id,
            body,
            if_match=if_match,
        ),
    )


@router.post(
    "/environments/{environment_id}/stop",
    responses=etag_responses(202),
    response_model=EnvironmentView,
    status_code=202,
    openapi_extra=mcp_operation("write"),
)
async def stop_environment(
    runtime: CurrentRuntime,
    response: Response,
    workspace_id: WorkspaceId,
    environment_id: str,
    actor: Actor,
    if_match: IfMatch = None,
) -> EnvironmentView:
    result = await service.stop_environment(runtime, actor, workspace_id, environment_id, if_match=if_match)
    return tagged(response, result)


@router.post(
    "/environments/{environment_id}/start",
    responses=etag_responses(202),
    response_model=EnvironmentView,
    status_code=202,
    openapi_extra=mcp_operation("write"),
)
async def start_environment(
    runtime: CurrentRuntime,
    response: Response,
    workspace_id: WorkspaceId,
    environment_id: str,
    actor: Actor,
    if_match: IfMatch = None,
) -> EnvironmentView:
    result = await service.start_environment(runtime, actor, workspace_id, environment_id, if_match=if_match)
    return tagged(response, result)


@router.delete(
    "/environments/{environment_id}",
    responses=etag_responses(202),
    response_model=EnvironmentView,
    status_code=202,
    openapi_extra=mcp_operation("write"),
)
async def delete_environment(
    runtime: CurrentRuntime,
    response: Response,
    workspace_id: WorkspaceId,
    environment_id: str,
    actor: Actor,
    if_match: IfMatch = None,
) -> EnvironmentView:
    result = await service.delete_environment(runtime, actor, workspace_id, environment_id, if_match=if_match)
    return tagged(response, result)


@router.get(
    "/threads/{thread_id}/environments",
    responses=etag_responses(),
    response_model=MountPage,
    openapi_extra=mcp_operation("read"),
)
async def list_environment_mounts(
    runtime: CurrentRuntime, response: Response, workspace_id: WorkspaceId, thread_id: str, actor: Actor
) -> MountPage:
    page, version = await mounts.list_mounts(runtime.storage, actor, workspace_id, thread_id)
    response.headers["ETag"] = etag(thread_id, version)
    return page


@router.post(
    "/threads/{thread_id}/environments",
    responses=etag_responses(201),
    response_model=MountView,
    status_code=201,
    openapi_extra=mcp_operation("write"),
)
async def add_environment_mount(
    runtime: CurrentRuntime,
    response: Response,
    workspace_id: WorkspaceId,
    thread_id: str,
    body: MountCreate,
    actor: Actor,
    if_match: IfMatch = None,
) -> MountView:
    mount, version = await mounts.add_mount(
        runtime.storage, actor, workspace_id, thread_id, body, if_match=if_match, registry=runtime.registry
    )
    response.headers["ETag"] = etag(thread_id, version)
    return mount


@router.delete(
    "/threads/{thread_id}/environments/{mount_name}",
    responses=etag_responses(204),
    status_code=204,
    openapi_extra=mcp_operation("write"),
)
async def remove_environment_mount(
    runtime: CurrentRuntime,
    workspace_id: WorkspaceId,
    thread_id: str,
    mount_name: str,
    actor: Actor,
    if_match: IfMatch = None,
) -> Response:
    version = await mounts.remove_mount(runtime.storage, actor, workspace_id, thread_id, mount_name, if_match=if_match)
    return Response(status_code=204, headers={"ETag": etag(thread_id, version)})


@router.patch(
    "/threads/{thread_id}/environments/{mount_name}",
    responses=etag_responses(),
    response_model=MountView,
    openapi_extra=mcp_operation("write"),
)
async def update_environment_mount(
    runtime: CurrentRuntime,
    response: Response,
    workspace_id: WorkspaceId,
    thread_id: str,
    mount_name: str,
    body: MountUpdate,
    actor: Actor,
    if_match: IfMatch = None,
) -> MountView:
    mount, version = await mounts.update_mount(
        runtime.storage, actor, workspace_id, thread_id, mount_name, body, if_match=if_match
    )
    response.headers["ETag"] = etag(thread_id, version)
    return mount


@router.get(
    "/threads/{thread_id}/session-bindings/{environment_id}/{name}",
    responses=etag_responses(),
    response_model=SessionBindingView,
    openapi_extra=mcp_operation("read"),
)
async def get_session_binding(
    runtime: CurrentRuntime,
    response: Response,
    workspace_id: WorkspaceId,
    thread_id: str,
    environment_id: str,
    name: str,
    actor: Actor,
) -> SessionBindingView:
    binding, version = await bindings.get_binding(runtime.storage, actor, workspace_id, thread_id, environment_id, name)
    response.headers["ETag"] = etag(thread_id, version)
    return binding


@router.put(
    "/threads/{thread_id}/session-bindings/{environment_id}/{name}",
    responses=etag_responses(),
    response_model=SessionBindingView,
    openapi_extra=mcp_operation("write"),
)
async def update_session_binding(
    runtime: CurrentRuntime,
    response: Response,
    workspace_id: WorkspaceId,
    thread_id: str,
    environment_id: str,
    name: str,
    body: SessionBindingUpdate,
    actor: Actor,
    if_match: IfMatch = None,
) -> SessionBindingView:
    binding, version = await bindings.update_binding(
        runtime.storage,
        actor,
        workspace_id,
        thread_id,
        environment_id,
        name,
        body.configuration,
        if_match=if_match,
    )
    response.headers["ETag"] = etag(thread_id, version)
    return binding


@router.post(
    "/environments/{environment_id}/computer/check",
    response_model=ComputerCheck,
    openapi_extra=mcp_operation("read"),
)
async def check_computer(
    runtime: CurrentRuntime, workspace_id: WorkspaceId, environment_id: str, actor: Actor
) -> ComputerCheck:
    """Probe desktop readiness without capturing the screen, sending input or starting the instance."""
    return await service.check_computer(runtime, actor, workspace_id, environment_id)


@router.get(
    "/environments/{environment_id}/creation",
    response_model=e2b_creation.CreationProgress | None,
    openapi_extra=mcp_operation("read"),
)
async def get_environment_creation(
    runtime: CurrentRuntime, workspace_id: WorkspaceId, environment_id: str, actor: Actor, response: Response
) -> e2b_creation.CreationProgress | None:
    response.headers["Cache-Control"] = "no-store"
    return await e2b_creation.progress(runtime, actor, workspace_id, environment_id)


@router.post(
    "/environments/{environment_id}/retry-creation",
    responses=etag_responses(202),
    response_model=EnvironmentView,
    status_code=202,
    openapi_extra=mcp_operation("write"),
)
async def retry_environment_creation(
    runtime: CurrentRuntime,
    workspace_id: WorkspaceId,
    environment_id: str,
    actor: Actor,
    response: Response,
    if_match: IfMatch = None,
) -> EnvironmentView:
    return tagged(response, await e2b_creation.retry(runtime, actor, workspace_id, environment_id, if_match=if_match))


@router.get(
    "/environments/{environment_id}/desktop-preview",
    response_class=Response,
    responses={200: {"content": {"image/png": {}, "image/jpeg": {}}}},
)
async def get_environment_desktop_preview(
    runtime: CurrentRuntime, workspace_id: WorkspaceId, environment_id: str, actor: Actor
) -> Response:
    screenshot = await desktop_preview.capture(runtime, actor, workspace_id, environment_id)
    return Response(
        content=screenshot.data,
        media_type=screenshot.observation.mime_type,
        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"},
    )


@router.post("/environments/{environment_id}/files")
async def access_instance_files(
    runtime: CurrentRuntime,
    workspace_id: WorkspaceId,
    actor: Actor,
    environment_id: str,
    body: project_files.Browse | project_files.Locate | project_files.Read | project_files.Write,
) -> project_files.Directory | project_files.Document | project_files.FileLocation:
    source = project_files.instance_files(runtime, actor, workspace_id, environment_id, body)
    return await project_files.operate(runtime, environment_id, body, source)


@router.post("/threads/{thread_id}/environments/{mount_name}/files")
async def access_mounted_files(
    runtime: CurrentRuntime,
    workspace_id: WorkspaceId,
    actor: Actor,
    thread_id: str,
    mount_name: str,
    body: project_files.Browse | project_files.Locate | project_files.Read | project_files.Write,
) -> project_files.Directory | project_files.Document | project_files.FileLocation:
    source = project_files.mounted_files(runtime, actor, workspace_id, thread_id, mount_name, body)
    return await project_files.operate(runtime, mount_name, body, source)
