"""Findings, managed analyst preparation, and bounded analysis commands."""

from fastapi import APIRouter, Response

from a13n_service.infra.http import IdempotencyKey, IfMatch, PageLimit, etag_responses, mcp_operation, tagged
from a13n_service.resources.agents import presets
from a13n_service.resources.agents.schemas import Agent
from a13n_service.runs.findings import analysis, automation, preset, recurrences, service
from a13n_service.runs.findings.schemas import (
    Analysis,
    AnalysisCreate,
    AnalysisPage,
    Assessment,
    AutomationConfig,
    AutomationDispatch,
    AutomationPolicy,
    AutomationStatus,
    Category,
    Finding,
    FindingCreate,
    FindingPage,
    FindingUpdate,
    RecurrencePage,
    Severity,
)
from a13n_service.runs.requests import CurrentRuntime
from a13n_service.tenancy.requests import Actor, OriginRun, WorkspaceId

router = APIRouter(prefix="/api/v1", tags=["findings"])


@router.post("/finding-agent", response_model=Agent, responses=etag_responses())
async def prepare_finding_agent(
    response: Response, runtime: CurrentRuntime, workspace_id: WorkspaceId, actor: Actor
) -> Agent:
    result = await presets.prepare(
        runtime.storage,
        actor,
        workspace_id,
        kind="finding",
        name=preset.NAME,
        description=preset.DESCRIPTION,
        configuration=preset.configuration,
        preferred=(),
        registry=runtime.registry,
        plugins=runtime.plugins,
        max_agent_skills=runtime.settings.control.max_agent_skills,
    )
    return tagged(response, result)


@router.post("/finding-analyses", response_model=Analysis, status_code=201)
async def start_analysis(
    response: Response,
    runtime: CurrentRuntime,
    workspace_id: WorkspaceId,
    actor: Actor,
    body: AnalysisCreate,
    key: IdempotencyKey,
) -> Analysis:
    result, created = await analysis.start(runtime, actor, workspace_id, body, request_key=key)
    response.status_code = 201 if created else 200
    return result


@router.get("/finding-analyses", response_model=AnalysisPage, openapi_extra=mcp_operation("read"))
async def list_finding_analyses(
    runtime: CurrentRuntime, workspace_id: WorkspaceId, actor: Actor, limit: PageLimit = 50, cursor: str | None = None
) -> AnalysisPage:
    return await analysis.list_analyses(runtime, actor, workspace_id, limit=limit, cursor=cursor)


@router.get("/finding-analyses/{analysis_id}", response_model=Analysis, openapi_extra=mcp_operation("read"))
async def get_finding_analysis(
    runtime: CurrentRuntime,
    workspace_id: WorkspaceId,
    actor: Actor,
    analysis_id: str,
) -> Analysis:
    """Read analysis scope, focus window, Run status and evidence counts."""
    return await analysis.get_analysis(runtime, actor, workspace_id, analysis_id)


@router.get(
    "/finding-automation",
    response_model=AutomationConfig,
    openapi_extra=mcp_operation("read"),
    responses=etag_responses(),
)
async def get_finding_automation(
    response: Response, runtime: CurrentRuntime, workspace_id: WorkspaceId, actor: Actor
) -> AutomationConfig:
    """Read the workspace investigation policy and its configuration ETag."""
    return tagged(response, await automation.get_config(runtime, actor, workspace_id))


@router.put("/finding-automation", response_model=AutomationConfig, responses=etag_responses())
async def configure_finding_automation(
    response: Response,
    runtime: CurrentRuntime,
    workspace_id: WorkspaceId,
    actor: Actor,
    body: AutomationPolicy,
    if_match: IfMatch = None,
) -> AutomationConfig:
    """Replace the policy under If-Match and delegate execution within the editor's current workspace authority."""
    return tagged(response, await automation.configure(runtime, actor, workspace_id, body, if_match=if_match))


@router.get("/finding-automation/status", response_model=AutomationStatus, openapi_extra=mcp_operation("read"))
async def get_finding_automation_status(
    runtime: CurrentRuntime, workspace_id: WorkspaceId, actor: Actor
) -> AutomationStatus:
    """Read the next check, completed watermark and latest automated analysis without changing the policy ETag."""
    return await automation.get_status(runtime, actor, workspace_id)


@router.post("/finding-automation/run", response_model=AutomationDispatch)
async def run_finding_automation(
    runtime: CurrentRuntime,
    workspace_id: WorkspaceId,
    actor: Actor,
    key: IdempotencyKey,
) -> AutomationDispatch:
    """Check the saved policy now. A quiet window does not create an analysis Run."""
    return await automation.run_now(runtime, actor, workspace_id, request_key=key)


@router.post(
    "/findings",
    response_model=Finding,
    status_code=201,
    openapi_extra=mcp_operation("write"),
    responses=etag_responses(201),
)
async def create_finding(
    response: Response,
    runtime: CurrentRuntime,
    workspace_id: WorkspaceId,
    actor: Actor,
    origin: OriginRun,
    body: FindingCreate,
) -> Finding:
    """Record an unconfirmed finding with evidence and a suggestion; a stable source_key makes a retry safe.
    A Run's own submission names that Run as its source; an analysis cites traces it has read."""
    return tagged(response, await service.create_finding(runtime, actor, workspace_id, body, source_run_id=origin))


@router.get("/findings", response_model=FindingPage, openapi_extra=mcp_operation("read"))
async def list_findings(
    runtime: CurrentRuntime,
    workspace_id: WorkspaceId,
    actor: Actor,
    agent_id: str | None = None,
    category: Category | None = None,
    severity: Severity | None = None,
    assessment: Assessment | None = None,
    closed: bool | None = None,
    limit: PageLimit = 50,
    cursor: str | None = None,
) -> FindingPage:
    return await service.list_findings(
        runtime.storage,
        actor,
        workspace_id,
        agent_id=agent_id,
        category=category,
        severity=severity,
        assessment=assessment,
        closed=closed,
        limit=limit,
        cursor=cursor,
    )


@router.get(
    "/findings/{finding_id}", response_model=Finding, openapi_extra=mcp_operation("read"), responses=etag_responses()
)
async def get_finding(
    response: Response, runtime: CurrentRuntime, workspace_id: WorkspaceId, actor: Actor, finding_id: str
) -> Finding:
    return tagged(response, await service.get_finding(runtime.storage, actor, workspace_id, finding_id))


@router.patch("/findings/{finding_id}", response_model=Finding, responses=etag_responses())
async def update_finding(
    response: Response,
    runtime: CurrentRuntime,
    workspace_id: WorkspaceId,
    actor: Actor,
    finding_id: str,
    body: FindingUpdate,
    if_match: IfMatch = None,
) -> Finding:
    return tagged(
        response,
        await service.update_finding(runtime.storage, actor, workspace_id, finding_id, body, if_match=if_match),
    )


@router.get(
    "/findings/{finding_id}/recurrences",
    response_model=RecurrencePage,
    openapi_extra=mcp_operation("read"),
)
async def list_finding_recurrences(
    runtime: CurrentRuntime,
    workspace_id: WorkspaceId,
    actor: Actor,
    finding_id: str,
    limit: PageLimit = 50,
    cursor: str | None = None,
) -> RecurrencePage:
    """List independently verified subsequent Runs for a Finding, newest first."""
    return await recurrences.list_recurrences(
        runtime.storage, actor, workspace_id, finding_id, limit=limit, cursor=cursor
    )
