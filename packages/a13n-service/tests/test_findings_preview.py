"""Live selection previews share admission rules without admitting execution."""

from dataclasses import replace
from unittest.mock import AsyncMock

import pytest
from a13n_service.infra.db import short_session
from a13n_service.infra.errors import ServiceError
from a13n_service.infra.ids import new_object_id
from a13n_service.providers.traces import SpanPage
from a13n_service.resources.agents.tables import AgentRow
from a13n_service.runs.findings import analysis
from a13n_service.runs.findings.schemas import AnalysisCreate
from a13n_service.runs.findings.tables import AnalysisRow
from a13n_service.runs.tables import RunRow, SessionRow, ThreadRow
from sqlalchemy import func, select

from .mcp_support import call, client, key, rpc
from .test_findings import TRACE, Backend, actor, target

pytestmark = pytest.mark.anyio
PATH = "/api/v1/finding-analyses/preview"


async def counts(service):
    async with short_session(service.runtime.storage) as session:
        return [
            await session.scalar(select(func.count()).select_from(row))
            for row in (AgentRow, AnalysisRow, RunRow, SessionRow, ThreadRow)
        ]


@pytest.mark.parametrize("transport", ["http", "mcp"])
async def test_preview_reads_without_creating_analyst_or_execution(
    service, scripted_model, runs_kit, monkeypatch, transport
):
    _, run = await target(service, scripted_model, runs_kit)
    backend = Backend(service, run["id"])
    service.app.state.runtime = replace(service.runtime, traces=backend)
    before = await counts(service)
    for owner, name in (
        (analysis, "accept"),
        (analysis.presets, "prepare_in_session"),
        (analysis.findings, "analysis_context"),
    ):
        monkeypatch.setattr(owner, name, AsyncMock(side_effect=AssertionError("preview must only select")))
    if transport == "mcp":
        async with client(service, await key(service)) as http:
            tools = (await rpc(http, "tools/list")).json()["result"]["tools"]
            assert any(tool["name"] == "preview_finding_analysis" for tool in tools)
            response = await call(http, service, "POST", "/finding-analyses/preview", request_body={"trace_id": TRACE})
        assert response["status"] == 200, response
        result = response["body"]
    else:
        response = await service.client.post(PATH, json={"trace_id": TRACE})
        assert response.status_code == 200, response.text
        result = response.json()
    assert result["selected_traces"] == [{"trace_id": TRACE, "run_id": run["id"]}]
    assert not result["selection_truncated"]
    assert result["collected_at"]
    assert await counts(service) == before


async def test_preview_is_live_and_submission_reselects_then_replays_frozen_targets(service, scripted_model, runs_kit):
    _, run = await target(service, scripted_model, runs_kit)
    backend = Backend(service, run["id"])
    service.app.state.runtime = replace(service.runtime, traces=backend)
    preview = await service.client.post(PATH, json={})
    assert preview.status_code == 200, preview.text
    result = preview.json()
    assert result["selection"]["started_after"] and result["selection"]["started_before"]
    assert result["selected_traces"][0]["trace_id"] == TRACE
    backend.root = backend.root.model_copy(update={"trace_id": "c" * 32})
    again = await service.client.post(PATH, json=result["selection"])
    assert again.json()["selected_traces"][0]["trace_id"] == "c" * 32
    headers = {"Idempotency-Key": "submit-after-preview"}
    accepted = await service.client.post("/api/v1/finding-analyses", json=result["selection"], headers=headers)
    assert accepted.status_code == 201, accepted.text
    assert accepted.json()["selected_traces"] == again.json()["selected_traces"]
    service.app.state.runtime = replace(service.runtime, traces=None)
    replay = await service.client.post("/api/v1/finding-analyses", json=result["selection"], headers=headers)
    assert replay.status_code == 200, replay.text
    assert replay.json() == accepted.json()


async def test_empty_preview_is_bounded_and_reports_truncation_without_starting(service):
    class EmptyBackend(Backend):
        async def query(self, query):
            self.requests.append(query)
            return SpanPage(items=[], next_cursor="more")

    backend = EmptyBackend(service, "unused")
    service.app.state.runtime = replace(service.runtime, traces=backend)
    before = await counts(service)
    response = await service.client.post(PATH, json={"attribute": ["order.id:absent"]})
    assert response.status_code == 200, response.text
    assert response.json()["selected_traces"] == []
    assert response.json()["selection_truncated"]
    assert len(backend.requests) == 5
    assert await counts(service) == before
    backend.requests.clear()
    backend.query = AsyncMock(return_value=SpanPage(items=[], next_cursor=None))
    empty = await service.client.post(PATH, json={})
    assert empty.status_code == 200
    assert empty.json()["selected_traces"] == []
    assert not empty.json()["selection_truncated"]


@pytest.mark.parametrize("role", ["viewer", "runner"])
async def test_preview_rejects_unauthorized_scope_before_provider_io(service, role):
    backend = Backend(service, "unused")
    runtime = replace(service.runtime, traces=backend)
    with pytest.raises(ServiceError) as denied:
        await analysis.preview(runtime, actor(service, role), service.tenant.workspace_id, AnalysisCreate())
    assert denied.value.code == "forbidden"
    with pytest.raises(ServiceError) as missing:
        await analysis.preview(runtime, actor(service), new_object_id("ws"), AnalysisCreate())
    assert missing.value.code == "not_found"
    assert backend.requests == []


@pytest.mark.parametrize("scope", ["workspace", "agent"])
@pytest.mark.parametrize("endpoint", [PATH, "/api/v1/finding-analyses"])
async def test_preview_provider_unavailability_is_explicit(service, scripted_model, runs_kit, scope, endpoint):
    body = {}
    if scope == "agent":
        agent = await runs_kit.create_agent(service, scripted_model)
        body["agent_id"] = agent["id"]
    service.app.state.runtime = replace(service.runtime, traces=None)
    before = await counts(service)
    response = await service.client.post(endpoint, json=body, headers={"Idempotency-Key": "unavailable"})
    assert response.status_code == 503, response.text
    assert response.json()["error"]["code"] == "unavailable"
    assert await counts(service) == before
