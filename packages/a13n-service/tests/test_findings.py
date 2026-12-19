"""Finding provenance, human review, preset separation and bounded ordinary-run analysis."""

import json
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from typing import get_args

import pytest
from a13n_service.api_tools import tool_name
from a13n_service.infra.errors import ServiceError
from a13n_service.infra.ids import new_object_id
from a13n_service.infra.platform import PLATFORM_GROUPS, PLATFORM_TOOLS
from a13n_service.infra.telemetry import correlation_attributes
from a13n_service.providers.traces import Span, SpanPage
from a13n_service.resources.agents.routes import router as agents_router
from a13n_service.resources.models.routes import router as models_router
from a13n_service.resources.providers.routes import router as providers_router
from a13n_service.runs.findings import analysis, preset
from a13n_service.runs.findings.routes import router as findings_router
from a13n_service.runs.findings.schemas import Category
from a13n_service.runs.routes import router as runs_router
from a13n_service.tenancy.authorize import BUILT_IN_ROLES, Grant, Principal
from a13n_service.tenancy.organization_routes import router as organizations_router

from .conftest import domain_http

pytestmark = pytest.mark.anyio
TRACE = "a" * 32


@pytest.fixture
async def findings_http(runtime):
    async with domain_http(
        runtime, agents_router, models_router, providers_router, runs_router, findings_router, organizations_router
    ) as served:
        yield served


def actor(service, role="admin"):
    return Principal(
        service.tenant.principal_id, "user", (Grant(service.tenant.organization_id, None, BUILT_IN_ROLES[role]),)
    )


class Backend:
    type = "logfire"

    def __init__(self, service, run_id):
        self.requests = []
        now = datetime.now(UTC)
        self.root = Span(
            trace_id=TRACE,
            id="b" * 16,
            parent_id=None,
            name="harness.run",
            kind="agent",
            started_at=now - timedelta(seconds=2),
            ended_at=now,
            status="error",
            status_message="tool unavailable",
            level="error",
            model=None,
            usage={},
            cost_usd=None,
            input={"text": "search"},
            output="done",
            attributes=correlation_attributes(
                service.tenant.organization_id, service.tenant.workspace_id, run_id=run_id
            ),
            resource_attributes={},
            scope=None,
            events=[],
            links=[],
            source_url=None,
        )

    async def query(self, query):
        self.requests.append(query)
        return SpanPage(items=[self.root] if query.trace_id in (None, TRACE) else [], next_cursor=None)


async def target(service, scripted_model, runs_kit):
    agent = await runs_kit.create_agent(service, scripted_model)
    scripted_model.say("Done")
    run = (await runs_kit.start_thread(service, agent, "ambiguous request"))["run"]
    await (await runs_kit.attempt(service))
    return agent, run


def finding(agent, run):
    return {
        "agent_id": agent["id"],
        "agent_revision_id": agent["default_revision_id"],
        "title": "Unverified completion",
        "category": "answer_quality",
        "severity": "critical",
        "explanation": "The execution evidence does not establish completion.",
        "suggestion": "Verify tool success before reporting completion.",
        "evidence": [{"run_id": run["id"], "trace_id": TRACE}],
        "source_key": "external-1",
    }


async def test_external_submission_review_retries_and_workspace_scope(findings_http, scripted_model, runs_kit):
    service = findings_http
    agent, run = await target(service, scripted_model, runs_kit)
    body = finding(agent, run)
    created = await service.client.post("/api/v1/findings", json=body)
    assert created.status_code == 201, created.text
    row = created.json()
    assert row["assessment"] == "unreviewed" and row["analysis_id"] is None
    replay = await service.client.post("/api/v1/findings", json=body)
    assert replay.json()["id"] == row["id"]
    conflict = await service.client.post("/api/v1/findings", json={**body, "title": "Changed"})
    assert conflict.status_code == 409
    path = f"/api/v1/findings/{row['id']}"
    reviewed = await service.client.patch(
        path, json={"assessment": "confirmed", "closed": True}, headers=runs_kit.if_match(row)
    )
    assert reviewed.status_code == 200, reviewed.text
    assert reviewed.json()["closed"] and reviewed.json()["assessment"] == "confirmed"
    stale = await service.client.patch(path, json={"closed": False}, headers=runs_kit.if_match(row))
    assert stale.status_code == 412
    replay = await service.client.post("/api/v1/findings", json=body)
    assert replay.json()["assessment"] == "confirmed"
    wrong = await service.client.post(
        "/api/v1/findings", json={**body, "source_key": "wrong", "agent_revision_id": new_object_id("apr")}
    )
    assert wrong.status_code == 400, wrong.text
    # A workspace selector never exposes findings belonging to another workspace.
    workspace = await service.client.post(
        f"/api/v1/organizations/{service.tenant.organization_id}/workspaces", json={"name": "Other"}
    )
    assert workspace.status_code == 201, workspace.text
    hidden = await service.client.get(path, headers={"x-workspace-id": workspace.json()["id"]})
    assert hidden.status_code == 404


async def test_categories_validate_persist_filter_and_bind_pagination(findings_http, scripted_model, runs_kit):
    service = findings_http
    from a13n_service.infra.db import short_session
    from a13n_service.runs.findings.tables import FindingRow
    from sqlalchemy import update
    from sqlalchemy.exc import IntegrityError

    agent, run = await target(service, scripted_model, runs_kit)
    body = finding(agent, run)
    for category in get_args(Category.__value__):
        response = await service.client.post(
            "/api/v1/findings", json={**body, "category": category, "source_key": category}
        )
        assert response.status_code == 201, response.text
        assert response.json()["category"] == category
    for invalid in ("execution", "other", "Tool execution", ""):
        response = await service.client.post(
            "/api/v1/findings", json={**body, "category": invalid, "source_key": "invalid"}
        )
        assert response.status_code == 400, response.text
        assert (await service.client.get("/api/v1/findings", params={"category": invalid})).status_code == 400
    second = await service.client.post(
        "/api/v1/findings", json={**body, "category": "tool_execution", "source_key": "second-execution"}
    )
    assert second.status_code == 201
    query = {"category": "tool_execution", "assessment": "unreviewed", "limit": 1}
    first = (await service.client.get("/api/v1/findings", params=query)).json()
    assert first["items"][0]["id"] == second.json()["id"] and first["next_cursor"]
    page = await service.client.get("/api/v1/findings", params={**query, "cursor": first["next_cursor"]})
    assert page.status_code == 200 and len(page.json()["items"]) == 1
    assert page.json()["items"][0]["category"] == "tool_execution"
    changed = await service.client.get(
        "/api/v1/findings", params={**query, "category": "answer_quality", "cursor": first["next_cursor"]}
    )
    assert changed.status_code == 400
    with pytest.raises(IntegrityError):
        async with short_session(service.runtime.storage) as session:
            await session.execute(
                update(FindingRow).where(FindingRow.id == second.json()["id"]).values(category="other")
            )
            await session.commit()


async def test_presets_coexist_and_finder_writes_only_findings(service, scripted_model, runs_kit):
    await runs_kit.create_model(service, scripted_model)
    composer = await service.client.post("/api/v1/agent-composer")
    finder = await service.client.post("/api/v1/finding-agent")
    assert finder.status_code == composer.status_code == 200
    assert composer.json()["preset_kind"] == "composer" and finder.json()["preset_kind"] == "finding"
    assert composer.json()["id"] != finder.json()["id"]
    selected = await service.client.get("/api/v1/agents", params={"source": "builtin", "preset_kind": "composer"})
    assert [row["id"] for row in selected.json()["items"]] == [composer.json()["id"]]
    revision = await service.client.get(
        f"/api/v1/agents/{finder.json()['id']}/revisions/{finder.json()['default_revision_id']}"
    )
    config = revision.json()["config"]
    selected = {
        key: tool["permission"] for key, tool in config["toolsets"]["execution"]["tools"].items() if tool["enabled"]
    }
    assert selected == dict.fromkeys(preset.TOOLS, "allow")
    others = ("files", "shell", "memory", *(group for group in PLATFORM_GROUPS if group != "execution"))
    assert not any(config["toolsets"][key]["enabled"] for key in others)
    writes = {tool.key for tool in PLATFORM_TOOLS if tool.key in selected and tool.effect == "write"}
    assert writes == {"create_finding", "record_finding_recurrence"}
    again = await service.client.post("/api/v1/finding-agent")
    assert again.json()["default_revision_id"] == finder.json()["default_revision_id"]


async def test_builtin_models_are_selected_initially_and_never_silently_replaced(service, scripted_model, runs_kit):
    endpoints = ("/api/v1/finding-agent", "/api/v1/agent-composer")
    for prepare in endpoints:
        refused = await service.client.post(prepare)
        assert refused.status_code == 409 and refused.json()["error"]["details"]["reason"] == "model_required"
    fallback = await runs_kit.create_model(service, scripted_model)
    original = (await service.client.get(f"/api/v1/models/{fallback}")).json()

    async def add_model(key):
        added = await service.client.post(
            "/api/v1/models",
            json={
                "key": key,
                "name": key.title(),
                "provider_id": original["provider_id"],
                "config": original["config"],
            },
        )
        assert added.status_code == 201, added.text

    model = "alternative"
    await add_model(model)
    prepared_by_endpoint = {}
    for prepare in endpoints:
        prepared = await service.client.post(prepare)
        assert prepared.status_code == 200, prepared.text
        head = prepared.json()
        path = f"/api/v1/agents/{head['id']}"
        revision_path = f"{path}/revisions/{head['default_revision_id']}"
        revision = (await service.client.get(revision_path)).json()
        assert revision["config"]["model"] == model
        prepared_by_endpoint[prepare] = (prepared, path, revision)

    selected = await service.client.get(f"/api/v1/models/{model}")
    backup = "aardvark"  # Would win initial selection over alternative.
    await add_model(backup)
    for prepare, (prepared, _, _) in prepared_by_endpoint.items():
        repeated = await service.client.post(prepare)
        assert repeated.status_code == 200, repeated.text
        assert repeated.json()["default_revision_id"] == prepared.json()["default_revision_id"]
        assert repeated.headers["etag"] == prepared.headers["etag"]

    disabled = await service.client.patch(
        f"/api/v1/models/{model}", json={"enabled": False}, headers={"If-Match": selected.headers["etag"]}
    )
    assert disabled.status_code == 200, disabled.text
    for prepare, (prepared, path, revision) in prepared_by_endpoint.items():
        refreshed = await service.client.post(prepare)
        assert refreshed.status_code == 200, refreshed.text
        assert refreshed.json()["version"] == prepared.json()["version"]
        assert refreshed.headers["etag"] == prepared.headers["etag"]
        current_revision = (
            await service.client.get(f"{path}/revisions/{refreshed.json()['default_revision_id']}")
        ).json()
        assert current_revision["id"] == revision["id"]
        assert current_revision["config"]["model"] == model
        assert current_revision["config"]["model_settings"] == {}
        denied = await service.client.post(f"{path}/archive", headers={"If-Match": refreshed.headers["etag"]})
        assert denied.status_code == 409
        changed = await service.client.post(
            f"{path}/revisions",
            json={"config": {**revision["config"], "model": backup}},
            headers={"If-Match": refreshed.headers["etag"]},
        )
        assert changed.status_code == 201, changed.text
        assert changed.json()["config"]["model"] == backup


async def test_native_analysis_validates_evidence_and_derives_counts(service, scripted_model, runs_kit):
    agent, run = await target(service, scripted_model, runs_kit)
    backend = Backend(service, run["id"])
    runtime = replace(service.runtime, traces=backend)
    service.app.state.runtime = runtime
    # Starting analysis initializes the analyst without a separate preparation request.
    body = {"trace_id": TRACE, "instructions": "Focus on unsupported success claims."}
    headers = {"Idempotency-Key": "analyze-1"}
    created = await service.client.post("/api/v1/finding-analyses", json=body, headers=headers)
    assert created.status_code == 201, created.text
    result = created.json()
    assert result["instructions"] == body["instructions"]
    assert result["agent_id"] == agent["id"]
    assert result["scope"]["trace_id"] == TRACE
    assert result["finding_count"] == result["cited_trace_count"] == 0
    assert "reported" not in result and "limitations" not in result
    assert (await service.client.post("/api/v1/finding-analyses", json=body, headers=headers)).status_code == 200
    assert (
        await service.client.post(
            "/api/v1/finding-analyses", json={**body, "instructions": "Different instructions"}, headers=headers
        )
    ).status_code == 409
    from a13n_service.runs.findings.schemas import FindingCreate
    from a13n_service.runs.findings.service import create_finding

    with pytest.raises(ServiceError):
        await create_finding(
            runtime,
            actor(service),
            service.tenant.workspace_id,
            FindingCreate.model_validate(finding(agent, run)),
            source_run_id=result["run_id"],
        )
    read_trace, submit = "get_trace", "create_finding"
    # A missing additional trace gets an ordinary backend miss, not a selection fence.
    scripted_model.call(read_trace, {"trace_id": "c" * 32}, call_id="unselected")
    scripted_model.call(read_trace, {"trace_id": TRACE}, call_id="read-1")
    submitted = finding(agent, run)
    submitted["source_key"] = result["id"] + ":execution"
    # Invalid categories produce ordinary tool validation feedback; a corrected call can succeed.
    scripted_model.call(submit, {**submitted, "category": "other"}, call_id="bad-category")
    scripted_model.call(submit, submitted, call_id="submit-1")
    # Two distinct diagnoses citing one trace count as two findings and one cited trace.
    scripted_model.call(submit, {**submitted, "source_key": result["id"] + ":answer"}, call_id="submit-2")
    scripted_model.say("One unconfirmed issue reported.")
    async with runs_kit.platform_runtime(service, runtime) as served:
        await (await runs_kit.attempt(service, runtime=served))
    rows = (await service.client.get("/api/v1/findings")).json()["items"]
    assert len(rows) == 2 and all(row["analysis_id"] == result["id"] for row in rows)
    assert rows[0]["source_run_id"] == result["run_id"]
    status = (await service.client.get("/api/v1/finding-analyses")).json()["items"][0]
    assert status["instructions"] == body["instructions"]
    assert status["read_trace_ids"] == [TRACE]
    assert status["finding_count"] == 2 and status["cited_trace_count"] == 1
    assert (status["session_id"], status["thread_id"]) == (result["session_id"], result["thread_id"])
    assert status["run_status"] == "completed"
    while not scripted_model.requests.empty():
        last_request = scripted_model.requests.get_nowait()
    assert body["instructions"] in json.dumps(last_request["messages"])
    tools = {tool["function"]["name"]: tool["function"] for tool in last_request["tools"]}
    operations = {tool.key for tool in PLATFORM_TOOLS}
    assert set(tools) & operations == preset.TOOLS
    # Check the guidance as delivered to the model, after MCP expands and serializes each input schema.
    for name, field, term in (
        (submit, "evidence", "get_trace"),
        ("list_tool_executions", "run_id", "Run"),
        ("search_traces", "session_id", "Session"),
        ("search_traces", "min_duration_seconds", "seconds"),
        ("read_content", "reference", "continuation"),
    ):
        assert term in tools[name]["parameters"]["properties"][field]["description"]
    assert all(f'"{category}"' in json.dumps(tools[submit]["parameters"]) for category in get_args(Category.__value__))
    results = {
        message["tool_call_id"]: message["content"] for message in last_request["messages"] if message["role"] == "tool"
    }
    assert "outside the analysis selection" not in results["unselected"]
    assert any(query.trace_id == "c" * 32 for query in backend.requests)
    assert "category" in results["bad-category"]


async def test_analysis_credential_uses_workspace_trace_authority(service, scripted_model, runs_kit):
    from a13n_service.runs.claim import claim
    from a13n_service.runs.platform_tokens import issue

    from .mcp_support import client

    agent, run = await target(service, scripted_model, runs_kit)
    backend = Backend(service, run["id"])
    service.app.state.runtime = replace(service.runtime, traces=backend)
    await service.client.post("/api/v1/finding-agent")
    created = await service.client.post(
        "/api/v1/finding-analyses", json={"trace_id": TRACE}, headers={"Idempotency-Key": "credential"}
    )
    assert created.status_code == 201, created.text
    (lease,) = await claim(service.runtime, worker_id="finding-test", worker_build="test", limit=1)
    assert lease.run_id == created.json()["run_id"]
    # A Host that offered more tools than the Finding Agent selects would still meet these route rules.
    token = await issue(service.runtime, lease, frozenset({"execution"}))
    async with client(service, {"secret": token}) as http:

        async def invoke(name, **arguments):
            response = await http.post(
                "/api/v1/platform-tools/",
                json={
                    "jsonrpc": "2.0",
                    "id": 1,
                    "method": "tools/call",
                    "params": {"name": name, "arguments": arguments},
                },
            )
            assert response.status_code == 200, response.text
            return response.json()["result"]["structuredContent"]

        listed = await invoke("list_traces")
        assert listed["items"][0]["trace_id"] == TRACE, listed
        selected = await invoke("get_trace", trace_id=TRACE)
        assert selected["summary"]["trace_id"] == TRACE, selected
        # Additional same-workspace evidence is readable, independently of the initial selection.
        backend.root = backend.root.model_copy(update={"trace_id": "c" * 32})
        original_query = backend.query

        async def additional(query):
            if query.trace_id == "c" * 32:
                backend.requests.append(query)
                return SpanPage(items=[backend.root], next_cursor=None)
            return await original_query(query)

        backend.query = additional
        unselected = await invoke("get_trace", trace_id="c" * 32)
        assert unselected["summary"]["trace_id"] == "c" * 32, unselected
        unselected_span = await invoke("get_trace_span", trace_id="c" * 32, span_id="b" * 16)
        assert unselected_span["summary"]["trace_id"] == "c" * 32, unselected_span
        submitted = finding(agent, run)
        submitted["evidence"] = [{"run_id": run["id"], "trace_id": "c" * 32}]
        recorded = await invoke("create_finding", **submitted)
        assert recorded["analysis_id"] == created.json()["id"], recorded
        assert recorded["source_run_id"] == created.json()["run_id"]

    status = (await service.client.get("/api/v1/finding-analyses")).json()["items"][0]
    assert status["read_trace_ids"] == [TRACE, "c" * 32]
    assert status["finding_count"] == status["cited_trace_count"] == 1


async def test_analysis_needs_a_trace_backend(findings_http, scripted_model, runs_kit):
    service = findings_http
    agent, _ = await target(service, scripted_model, runs_kit)
    await service.client.post("/api/v1/finding-agent")
    unavailable = await service.client.post(
        "/api/v1/finding-analyses", json={"agent_id": agent["id"]}, headers={"Idempotency-Key": "missing-backend"}
    )
    assert unavailable.status_code == 503


async def test_composer_reads_durable_finding_without_changing_the_target(service, scripted_model, runs_kit):
    agent, run = await target(service, scripted_model, runs_kit)
    created = await service.client.post("/api/v1/findings", json=finding(agent, run))
    assert created.status_code == 201, created.text
    composer = await service.client.post("/api/v1/agent-composer")
    assert composer.status_code == 200, composer.text
    scripted_model.call(
        "discover_tools", {"group": "agents", "query": "update_agent_configuration", "limit": 1}, call_id="find-update"
    )
    scripted_model.call(
        "call_tool",
        {"group": "execution", "tool": "get_finding", "arguments": {"finding_id": created.json()["id"]}},
        call_id="read-finding",
    )
    scripted_model.say("Review the suggestion before approving a change.")
    started = await runs_kit.start_thread(service, composer.json(), "Review " + created.json()["id"])
    async with runs_kit.platform_runtime(service) as served:
        await (await runs_kit.attempt(service, runtime=served))
    assert (await runs_kit.get_run(service, started["run"]["id"]))["status"] == "completed"
    while not scripted_model.requests.empty():
        request = scripted_model.requests.get_nowait()
    names = {tool["function"]["name"] for tool in request["tools"]}
    assert {"call_tool", "discover_tools", "view"} <= names
    assert "get_finding" not in names and "update_agent_configuration" not in names
    [discovered] = [
        message["content"]
        for message in request["messages"]
        if message["role"] == "tool" and message["tool_call_id"] == "find-update"
    ]
    assert '"tool":"update_agent_configuration"' in discovered.replace(" ", "")
    assert finding(agent, run)["suggestion"] in str(request["messages"])
    unchanged = (await service.client.get(f"/api/v1/agents/{agent['id']}")).json()
    assert unchanged["default_revision_id"] == agent["default_revision_id"]


async def reviewed(service, runs_kit, body, assessment="false_positive", note="The tool recovered successfully."):
    created = await service.client.post("/api/v1/findings", json=body)
    assert created.status_code == 201, created.text
    response = await service.client.patch(
        f"/api/v1/findings/{created.json()['id']}",
        json={"assessment": assessment, "assessment_note": note, "closed": True},
        headers=runs_kit.if_match(created.json()),
    )
    assert response.status_code == 200, response.text
    return response.json()


async def analysis_input(service, run_id):
    from a13n_service.infra.db import short_session
    from a13n_service.runs.tables import InboxEntryRow
    from sqlalchemy import select

    async with short_session(service.runtime.storage) as session:
        entry = await session.scalar(select(InboxEntryRow).where(InboxEntryRow.assigned_run_id == run_id))
        task = next(part["value"] for part in entry.input["content"] if part["type"] == "json")
        assert task["kind"] == "finding_analysis"
        return json.dumps(task, ensure_ascii=False)


async def test_reviewer_notes_atomic_clear_redaction_and_immutable_diagnosis(service, scripted_model, runs_kit):
    agent, run = await target(service, scripted_model, runs_kit)
    body = finding(agent, run)
    row = await reviewed(service, runs_kit, body, note="Recovered; Authorization: Bearer sk-super-secret-fixture")
    assert row["assessment"] == "false_positive" and row["closed"]
    assert "sk-super-secret-fixture" not in row["assessment_note"]
    path = f"/api/v1/findings/{row['id']}"
    original = {key: row[key] for key in body}
    reopened = await service.client.patch(path, json={"closed": False}, headers=runs_kit.if_match(row))
    assert reopened.json()["assessment_note"] == row["assessment_note"]
    stale = await service.client.patch(path, json={"assessment_note": "stale"}, headers=runs_kit.if_match(row))
    assert stale.status_code == 412
    row = reopened.json()
    changed = await service.client.patch(path, json={"assessment": "confirmed"}, headers=runs_kit.if_match(row))
    assert changed.json()["assessment_note"] == ""
    row = changed.json()
    saved = await service.client.patch(
        path, json={"assessment_note": "Verified evidence"}, headers=runs_kit.if_match(row)
    )
    row = saved.json()
    unchanged = await service.client.patch(path, json={"assessment": "confirmed"}, headers=runs_kit.if_match(row))
    assert unchanged.json()["assessment_note"] == "Verified evidence"
    cleared = await service.client.patch(path, json={"assessment_note": None}, headers=runs_kit.if_match(row))
    row = cleared.json()
    assert row["assessment_note"] == ""
    assert {key: row[key] for key in body} == original
    for bad in ({"assessment": None}, {"closed": None}, {"assessment_note": "x" * 2049}, {"explanation": "overwrite"}):
        response = await service.client.patch(path, json=bad, headers=runs_kit.if_match(row))
        assert response.status_code == 400, response.text


async def test_findings_mcp_reads_preserve_review_filters_history_and_workspace_confinement(
    service, scripted_model, runs_kit
):

    from .mcp_support import call, client, key, rpc

    agent, run = await target(service, scripted_model, runs_kit)
    row = await reviewed(service, runs_kit, finding(agent, run))
    runtime = replace(service.runtime, traces=Backend(service, run["id"]))
    service.app.state.runtime = runtime
    await service.client.post("/api/v1/finding-agent")
    result = await service.client.post(
        "/api/v1/finding-analyses", json={"trace_id": TRACE}, headers={"Idempotency-Key": "mcp-history"}
    )
    assert result.status_code == 201, result.text
    credential = await key(service)
    async with client(service, credential) as http:
        names = {item["name"] for item in (await rpc(http, "tools/list")).json()["result"]["tools"]}
        operations = service.app.openapi()["paths"]
        assert tool_name(operations["/api/v1/findings"]["get"]["operationId"]) in names
        assert tool_name(operations["/api/v1/findings"]["post"]["operationId"]) in names
        listed = await call(http, service, "GET", "/findings", assessment="false_positive", closed=True, limit=1)
        assert [item["id"] for item in listed["body"]["items"]] == [row["id"]]
        read = await call(http, service, "GET", "/findings/{finding_id}", finding_id=row["id"])
        assert read["body"]["assessment_note"] == row["assessment_note"]
        assert read["headers"]["etag"] == f'"{row["id"]}:{row["version"]}"'
        history = await call(http, service, "GET", "/finding-analyses", limit=1)
        assert history["body"]["items"][0]["id"] == result.json()["id"]
        detail = await call(http, service, "GET", "/finding-analyses/{analysis_id}", analysis_id=result.json()["id"])
        assert detail["body"]["scope"] == result.json()["scope"]
        assert (await call(http, service, "GET", "/findings/{finding_id}/recurrences", finding_id=row["id"]))["body"][
            "items"
        ] == []
        assert (await call(http, service, "GET", "/finding-automation"))["body"]["enabled"] is False
        assert (await call(http, service, "GET", "/finding-automation/status"))["body"]["watermark"] is None
    other = await service.client.post(f"{service.organization}/workspaces", json={"name": "MCP other"})
    async with client(service, await key(service, other.json()["id"])) as http:
        hidden = await call(http, service, "GET", "/findings/{finding_id}", finding_id=row["id"])
        assert hidden["status"] == 404
        empty = await call(http, service, "GET", "/finding-analyses")
        assert empty["body"]["items"] == []


async def test_analysis_metadata_rejects_invalid_selectors_even_without_candidate_runs(
    findings_http, scripted_model, runs_kit
):
    service = findings_http
    agent = await runs_kit.create_agent(service, scripted_model)
    backend = Backend(service, "unused")
    service.app.state.runtime = replace(service.runtime, traces=backend)
    refused = [
        ["no-separator"],
        [":value"],
        ["k" * 129 + ":value"],
        ["key:" + "v" * 257],
        ["key:one", "key:two"],
        ["a13n.skill.name:example"],
        ["a13n.observation.metadata.workspace_id:other"],
        ["http.request.header.authorization:secret"],
        ["note:Bearer abc123"],
    ]
    for selectors in refused:
        result = await service.client.post(
            "/api/v1/finding-analyses",
            json={"agent_id": agent["id"], "attribute": selectors},
            headers={"Idempotency-Key": "invalid-metadata"},
        )
        assert result.status_code == 400, result.text
        assert result.json()["error"]["details"]["fields"][0]["field"] == "attribute"
    too_many = await service.client.post(
        "/api/v1/finding-analyses",
        json={"attribute": [f"key{index}:value" for index in range(9)]},
        headers={"Idempotency-Key": "too-many-metadata"},
    )
    assert too_many.status_code == 400, too_many.text
    mixed = await service.client.post(
        "/api/v1/finding-analyses",
        json={"trace_id": TRACE, "attribute": ["order.id:123"]},
        headers={"Idempotency-Key": "mixed-metadata"},
    )
    assert mixed.status_code == 400, mixed.text
    assert backend.requests == []
    assert (await service.client.get("/api/v1/finding-analyses")).json()["items"] == []


async def test_broad_admission_freezes_scope_and_prior_success_without_provider_reads(
    service, scripted_model, runs_kit
):
    await runs_kit.create_agent(service, scripted_model)
    backend = Backend(service, "unused")
    service.app.state.runtime = replace(service.runtime, traces=backend)
    body = {"attribute": ["deployment:production", "region:west"], "instructions": "Compare deployments."}
    first = await service.client.post("/api/v1/finding-analyses", json=body, headers={"Idempotency-Key": "first"})
    assert first.status_code == 201, first.text
    assert not backend.requests
    original = first.json()
    assert original["scope"]["attribute"] == body["attribute"]
    assert original["trigger"] == "manual"
    assert original["focus_before"] == original["scope"]["started_before"]
    task = json.loads(await analysis_input(service, original["run_id"]))
    assert task["scope"] == original["scope"]
    assert set(task) == {
        "kind",
        "analysis_id",
        "scope",
        "trigger",
        "focus_after",
        "focus_before",
        "previous_analysis_id",
        "previous_run_id",
        "previous_analysis_at",
        "trace_queryable_since",
        "presets",
        "requirements",
        "auto_reopen",
    }
    scripted_model.say("No traces in the focus window.")
    async with runs_kit.platform_runtime(service, service.app.state.runtime) as runtime:
        await (await runs_kit.attempt(service, runtime=runtime))
    reordered = {**body, "attribute": list(reversed(body["attribute"]))}
    conflict = await service.client.post(
        "/api/v1/finding-analyses", json=reordered, headers={"Idempotency-Key": "first"}
    )
    assert conflict.status_code == 409, conflict.text
    second = await service.client.post(
        "/api/v1/finding-analyses", json=reordered, headers={"Idempotency-Key": "second"}
    )
    assert second.status_code == 201, second.text
    assert second.json()["previous_analysis_id"] == original["id"]
    assert second.json()["thread_id"] != original["thread_id"]
    followup = json.loads(await analysis_input(service, second.json()["run_id"]))
    assert followup["previous_run_id"] == original["run_id"]
    assert followup["previous_analysis_at"] == original["focus_before"]
    missing = await service.client.post(
        "/api/v1/finding-analyses", json={"trace_id": "c" * 32}, headers={"Idempotency-Key": "missing"}
    )
    assert missing.status_code == 404, missing.text
    assert [q.trace_id for q in backend.requests] == ["c" * 32]


async def test_seal_window_summary_and_keyset(service, scripted_model, runs_kit):
    before = datetime.now(UTC) - timedelta(minutes=1)
    agent, first = await target(service, scripted_model, runs_kit)
    scripted_model.say("Second task.")
    second = (await runs_kit.start_thread(service, agent, "second"))["run"]
    await (await runs_kit.attempt(service))
    service.app.state.runtime = replace(service.runtime, traces=Backend(service, first["id"]))
    fresh = await service.client.post(
        "/api/v1/finding-analyses", json={}, headers={"Idempotency-Key": "sealed-finding"}
    )
    assert fresh.status_code == 201, fresh.text
    scripted_model.say("Analysis completed.")
    async with runs_kit.platform_runtime(service, service.app.state.runtime) as runtime:
        await (await runs_kit.attempt(service, runtime=runtime))
    bounds = {"sealed_after": before.isoformat(), "sealed_before": datetime.now(UTC).isoformat()}
    response = await service.client.get("/api/v1/runs/summary", params=bounds)
    assert response.status_code == 200, response.text
    summary = response.json()
    assert (summary["total"], summary["completed"], summary["failed"], summary["retried"]) == (2, 2, 0, 0)
    assert summary["omitted_groups"] == 0
    group = summary["groups"][0]
    assert group["agent_name"] == agent["name"]
    assert group["samples"] == [{"run_id": second["id"], "kind": "completed"}]
    assert (
        await service.client.get("/api/v1/runs/summary", params={"sealed_after": before.isoformat()})
    ).json() == summary
    filtered = {**bounds, "agent_revision_id": agent["default_revision_id"], "limit": 1}
    one = (await service.client.get("/api/v1/runs", params=filtered)).json()
    two = (await service.client.get("/api/v1/runs", params={**filtered, "cursor": one["next_cursor"]})).json()
    assert [one["items"][0]["id"], two["items"][0]["id"]] == [second["id"], first["id"]]
    assert two["next_cursor"] is None

    first_seal = (await runs_kit.get_run(service, first["id"]))["sealed_at"]
    second_seal = (await runs_kit.get_run(service, second["id"]))["sealed_at"]
    exact = {"sealed_after": first_seal, "sealed_before": second_seal}
    listed = await service.client.get("/api/v1/runs", params=exact)
    assert [run["id"] for run in listed.json()["items"]] == [first["id"]]
    summarized = await service.client.get("/api/v1/runs/summary", params=exact)
    assert summarized.json()["groups"][0]["samples"] == [{"run_id": second["id"], "kind": "completed"}]


async def test_summary_caps_groups_but_counts_all_runs_and_prioritizes_failures_and_retries(
    service, scripted_model, runs_kit
):
    from a13n_service.runs.claim import claim
    from a13n_service.runs.schemas import Failure, Outcome
    from a13n_service.runs.seal import release_attempt, seal_attempt

    await runs_kit.pause_sweeps(service)
    before = datetime.now(UTC) - timedelta(minutes=1)
    model = await runs_kit.create_model(service, scripted_model)
    priority = await runs_kit.add_agent(service, "priority group", model)
    for index in range(12):
        agent = await runs_kit.add_agent(service, f"sample group {index}", model)
        scripted_model.say("Completed normally.")
        await runs_kit.start_thread(service, agent, "ordinary run")
        await (await runs_kit.attempt(service))

    failed = (await runs_kit.start_thread(service, priority, "failed run"))["run"]
    (lease,) = await claim(service.runtime, worker_id="summary-test", worker_build="test", limit=1)
    assert lease.run_id == failed["id"]
    await seal_attempt(service.runtime, lease, Outcome.failed("test_failure", "Run failed"))
    retried = (await runs_kit.start_thread(service, priority, "retried run"))["run"]
    (lease,) = await claim(service.runtime, worker_id="summary-test", worker_build="test", limit=1)
    assert lease.run_id == retried["id"]
    await release_attempt(
        service.runtime,
        lease,
        status="failed",
        failure=Failure(code="temporary_failure", message="Worker lost provider"),
    )
    scripted_model.say("Completed after retry.")
    await (await runs_kit.attempt(service))

    scripted_model.say("Completed normally.")
    normal = (await runs_kit.start_thread(service, priority, "ordinary run"))["run"]
    await (await runs_kit.attempt(service))
    bounds = {"sealed_after": before.isoformat(), "sealed_before": datetime.now(UTC).isoformat()}
    response = await service.client.get("/api/v1/runs/summary", params=bounds)
    assert response.status_code == 200, response.text
    summary = response.json()
    assert (summary["total"], summary["completed"], summary["failed"], summary["retried"]) == (15, 14, 1, 1)
    assert len(summary["groups"]) == 12 and summary["omitted_groups"] == 1
    assert summary["groups"][0]["samples"] == [
        {"run_id": failed["id"], "kind": "failed"},
        {"run_id": retried["id"], "kind": "recovered"},
        {"run_id": normal["id"], "kind": "completed"},
    ]
    peers = [group["agent_id"] for group in summary["groups"][1:]]
    assert peers == sorted(peers)
    assert (await service.client.get("/api/v1/runs/summary", params=bounds)).json() == summary


async def enable_automation(service):
    config = await service.client.get("/api/v1/finding-automation")
    assert config.status_code == 200, config.text
    assert config.json()["enabled"] is False
    saved = await service.client.put(
        "/api/v1/finding-automation",
        json={"enabled": True, "cadence_seconds": 3600},
        headers={"If-Match": config.headers["ETag"]},
    )
    assert saved.status_code == 200, saved.text
    return saved.headers["ETag"]


async def test_automation_preserves_version_across_authority_verb_orders(service):
    from a13n_service.infra.db import transaction
    from a13n_service.runs.findings.tables import FindingAutomationRow

    etag = await enable_automation(service)
    async with transaction(service.runtime.storage) as session:
        row = await session.get_one(FindingAutomationRow, service.tenant.workspace_id)
        row.authority = {**row.authority, "verbs": row.authority["verbs"][::-1]}
    replay = await service.client.put(
        "/api/v1/finding-automation",
        json={"enabled": True, "cadence_seconds": 3600},
        headers={"If-Match": etag},
    )
    assert replay.status_code == 200, replay.text
    assert replay.headers["ETag"] == etag


async def test_automation_watermark_single_active_and_quiet_replay(service, scripted_model, runs_kit):
    import asyncio

    from a13n_service.runs.findings import automation

    runtime = replace(service.runtime, traces=Backend(service, "unused"))
    service.app.state.runtime = runtime
    endpoint = "/api/v1/finding-automation"
    etag = await enable_automation(service)
    initial = (await service.client.get(f"{endpoint}/status")).json()["watermark"]
    assert (
        timedelta(hours=23, minutes=59)
        < datetime.now(UTC) - datetime.fromisoformat(initial)
        < timedelta(hours=24, minutes=1)
    )
    stale = await service.client.put(
        endpoint, json={"enabled": False}, headers={"If-Match": f'"{service.tenant.workspace_id}:0"'}
    )
    assert stale.status_code == 412, stale.text

    async def run_now(key):
        return await service.client.post(f"{endpoint}/run", headers={"Idempotency-Key": key})

    quiet = await run_now("quiet")
    assert quiet.json() == {"outcome": "no_new_runs", "analysis": None}
    await target(service, scripted_model, runs_kit)
    assert (await run_now("quiet")).json() == quiet.json()
    results = await asyncio.gather(run_now("now-a"), run_now("now-b"))
    assert sorted(value.status_code for value in results) == [200, 409]
    index = next(i for i, value in enumerate(results) if value.status_code == 200)
    accepted = results[index].json()["analysis"]
    assert accepted["trigger"] == "run_now" and accepted["focus_after"] == initial
    assert accepted["auto_reopen"] is True
    assert (await run_now(("now-a", "now-b")[index])).json()["analysis"]["id"] == accepted["id"]
    assert not runtime.traces.requests
    scripted_model.say("Inspection complete, no new findings.")
    async with runs_kit.platform_runtime(service, runtime) as served:
        await (await runs_kit.attempt(service, runtime=served))
    await automation.sweep(runtime)
    status = (await service.client.get(f"{endpoint}/status")).json()
    assert status["watermark"] == accepted["focus_before"]
    assert status["last_successful_analysis_id"] == accepted["id"]
    assert status["last_analysis"]["read_trace_ids"] == []
    assert "ETag" not in (await service.client.get(f"{endpoint}/status")).headers
    assert (await service.client.get(endpoint)).headers["ETag"] == etag
    assert (await run_now("quiet-after")).json()["outcome"] == "no_new_runs"


async def test_sweep_keeps_earliest_due_policy_ahead_of_future_settlement(service, scripted_model, runs_kit):
    from a13n_service.infra.db import now, transaction
    from a13n_service.runs.findings import automation
    from a13n_service.runs.findings.schemas import AutomationPolicy
    from a13n_service.runs.findings.tables import FindingAutomationRow

    await runs_kit.pause_sweeps(service)
    _, ordinary = await target(service, scripted_model, runs_kit)
    runtime = replace(service.runtime, traces=Backend(service, ordinary["id"]))
    control = runtime.settings.control.model_copy(update={"sweep_batch": 1})
    runtime = replace(runtime, settings=runtime.settings.model_copy(update={"control": control}))
    principal, workspace = actor(service), service.tenant.workspace_id
    await enable_automation(service)
    accepted = await automation.run_now(runtime, principal, workspace, request_key="settle-later")
    assert accepted.analysis is not None
    scripted_model.say("Inspection complete.")
    async with runs_kit.platform_runtime(service, runtime) as served:
        await (await runs_kit.attempt(service, runtime=served))

    other = await service.client.post(f"{service.organization}/workspaces", json={"name": "Earlier due"})
    assert other.status_code == 201, other.text
    earlier = other.json()["id"]
    await automation.configure(runtime, principal, earlier, AutomationPolicy(enabled=True), if_match=f'"{earlier}:0"')
    async with transaction(runtime.storage) as session:
        (await session.get_one(FindingAutomationRow, earlier)).next_due_at = await now(session) - timedelta(seconds=1)

    await automation.sweep(runtime)
    assert (await automation.get_status(runtime, principal, earlier)).last_dispatch_outcome == "no_new_runs"
    assert (await automation.get_status(runtime, principal, workspace)).last_successful_analysis_id is None
    await automation.sweep(runtime)
    assert (
        await automation.get_status(runtime, principal, workspace)
    ).last_successful_analysis_id == accepted.analysis.id


async def test_run_now_uses_callers_authority_and_preserves_cadence_on_failure(
    service, scripted_model, runs_kit, monkeypatch
):
    from a13n_service.infra.db import transaction
    from a13n_service.runs.findings import automation
    from a13n_service.runs.findings.tables import AnalysisRow
    from a13n_service.runs.tables import RunRow
    from a13n_service.tenancy import grants
    from a13n_service.tenancy.access import principal_for
    from a13n_service.tenancy.authorize import WorkspaceScope
    from a13n_service.tenancy.tables import PrincipalRow

    await runs_kit.pause_sweeps(service)
    _, ordinary = await target(service, scripted_model, runs_kit)
    runtime = replace(service.runtime, traces=Backend(service, ordinary["id"]))
    await enable_automation(service)  # The workspace admin saves the policy.
    admin = actor(service)
    workspace = service.tenant.workspace_id
    scope = WorkspaceScope(service.tenant.organization_id, workspace)
    caller_id = new_object_id("usr")
    async with transaction(runtime.storage) as session:
        member = PrincipalRow(id=caller_id, kind="user", name="Run now caller", email="run-now-caller@example.test")
        session.add(member)
        await session.flush()
        await grants.add_grant(session, member, scope, "builder", actor_id=admin.id)
        caller = await principal_for(session, runtime.access, caller_id, confinement=scope)

    scheduled = (await automation.get_status(runtime, caller, workspace)).next_due_at
    unavailable = await automation.run_now(replace(runtime, traces=None), caller, workspace, request_key="offline")
    assert unavailable.outcome == "trace_unavailable"
    assert (await automation.get_status(runtime, caller, workspace)).next_due_at == scheduled

    async def fail_admission(*args, **kwargs):
        raise ServiceError("unavailable", "Finding Agent temporarily unavailable")

    with monkeypatch.context() as failure:
        failure.setattr(analysis, "admit", fail_admission)
        refused = await automation.run_now(runtime, caller, workspace, request_key="admission-failed")
        assert refused.outcome == "admission_failed"
        assert (await automation.get_status(runtime, caller, workspace)).next_due_at == scheduled

    result = await automation.run_now(runtime, caller, workspace, request_key="as-caller")
    assert result.outcome == "admitted" and result.analysis is not None
    async with transaction(runtime.storage) as session:
        row = await session.get_one(AnalysisRow, result.analysis.id)
        run = await session.get_one(RunRow, row.run_id)
        assert row.created_by_id == run.principal_id == run.authority["principal_id"] == caller_id
        assert set(run.authority["verbs"]) == {"read", "run", "write"}


async def make_automation_due(service):
    from a13n_service.infra.db import now, transaction
    from a13n_service.runs.findings.tables import FindingAutomationRow

    async with transaction(service.runtime.storage) as session:
        policy = await session.get_one(FindingAutomationRow, service.tenant.workspace_id)
        policy.next_due_at = await now(session) - timedelta(seconds=1)


@pytest.mark.parametrize("terminal", ["failed", "cancelled", "waiting"])
async def test_sweep_releases_noncompleted_analysis_without_advancing_watermark(
    service, scripted_model, runs_kit, terminal
):
    import asyncio
    from contextlib import suppress

    from a13n_service.runs.attempts import AttemptControl, LeaseLost
    from a13n_service.runs.claim import claim
    from a13n_service.runs.execute import execute
    from a13n_service.runs.findings import automation
    from a13n_service.runs.schemas import Outcome, Pending, PendingCall
    from a13n_service.runs.seal import seal_attempt

    await runs_kit.pause_sweeps(service)
    _, ordinary = await target(service, scripted_model, runs_kit)
    runtime = replace(service.runtime, traces=Backend(service, ordinary["id"]))
    service.app.state.runtime = runtime
    await enable_automation(service)
    endpoint = "/api/v1/finding-automation/status"
    initial = (await service.client.get(endpoint)).json()["watermark"]
    await make_automation_due(service)
    await automation.sweep(runtime)
    last = (await service.client.get(endpoint)).json()["last_analysis"]
    assert last["trigger"] == "scheduled" and last["focus_after"] == initial
    (lease,) = await claim(runtime, worker_id="automated-review", worker_build="test", limit=1)
    assert lease.run_id == last["run_id"]
    if terminal == "waiting":
        gate = asyncio.Event()
        scripted_model.say("Model held at its first checkpoint", gate=gate)
        control = AttemptControl(deadline=asyncio.get_running_loop().time() + runtime.settings.worker.lease_seconds)
        async with runs_kit.platform_runtime(service, runtime) as served:
            worker = asyncio.create_task(execute(served, lease, control))
            try:
                await runs_kit.checkpointed(service, lease.run_id)
                pending = Pending(
                    approvals=(), calls=(PendingCall(tool_call_id="call_test", tool_name="lookup", arguments={}),)
                )
                await seal_attempt(served, lease, Outcome(status="waiting", pending=pending))
            finally:
                gate.set()
                with suppress(LeaseLost):  # This test sealed the worker's Run above.
                    await worker
    else:
        outcome = (
            Outcome.failed("test_failure", "Review could not finish") if terminal == "failed" else Outcome.cancelled()
        )
        await seal_attempt(runtime, lease, outcome)
    assert (await runs_kit.get_run(service, lease.run_id))["status"] == terminal
    await make_automation_due(service)
    await automation.sweep(runtime)
    result = (await service.client.get(endpoint)).json()
    assert result["watermark"] == initial and result["last_successful_analysis_id"] is None
    successor = result["last_analysis"]
    assert successor["id"] != last["id"] and successor["focus_after"] == initial
    assert successor["trigger"] == "scheduled"


async def test_sweep_uses_current_editor_grants_without_widening_saved_authority(service, scripted_model, runs_kit):
    from a13n_service.infra.db import transaction
    from a13n_service.runs.findings import automation
    from a13n_service.runs.findings.schemas import AutomationPolicy
    from a13n_service.runs.tables import RunRow
    from a13n_service.tenancy import grants
    from a13n_service.tenancy.access import WorkspacePath, principal_for
    from a13n_service.tenancy.authorize import WorkspaceScope
    from a13n_service.tenancy.schemas import GrantUpdate
    from a13n_service.tenancy.tables import PrincipalRow

    await runs_kit.pause_sweeps(service)
    _, ordinary = await target(service, scripted_model, runs_kit)
    runtime = replace(service.runtime, traces=Backend(service, ordinary["id"]))
    service.app.state.runtime = runtime
    admin = actor(service)
    workspace = service.tenant.workspace_id
    scope = WorkspaceScope(service.tenant.organization_id, workspace)
    editor_id = new_object_id("usr")
    async with transaction(runtime.storage) as session:
        editor = PrincipalRow(id=editor_id, kind="user", name="Policy editor", email="policy-editor@example.test")
        session.add(editor)
        await session.flush()
        grant = await grants.add_grant(session, editor, scope, "builder", actor_id=admin.id)
        grant_id = grant.id
        principal = await principal_for(session, runtime.access, editor_id)
    await automation.configure(
        runtime, principal, workspace, AutomationPolicy(enabled=True), if_match=f'"{workspace}:0"'
    )
    initial = (await automation.get_status(runtime, admin, workspace)).watermark
    path = WorkspacePath(workspace)
    downgraded = await grants.change_role(
        runtime.storage, runtime.access, admin, path, grant_id, GrantUpdate(role="viewer")
    )
    await make_automation_due(service)
    await automation.sweep(runtime)
    denied = await automation.get_status(runtime, admin, workspace)
    assert denied.last_dispatch_outcome == "authority_invalid" and denied.last_analysis is None
    assert denied.watermark == initial
    await grants.change_role(runtime.storage, runtime.access, admin, path, downgraded.id, GrantUpdate(role="admin"))
    await make_automation_due(service)
    await automation.sweep(runtime)
    restored = await automation.get_status(runtime, admin, workspace)
    assert restored.last_dispatch_outcome == "admitted" and restored.last_analysis is not None
    async with transaction(runtime.storage) as session:
        run = await session.get_one(RunRow, restored.last_analysis.run_id)
        assert run.authority["principal_id"] == editor_id
        assert set(run.authority["verbs"]) == {"read", "run", "write"}


@pytest.mark.parametrize("after_close", [True, False], ids=["new-evidence", "old-evidence"])
async def test_recurrence_records_once_and_preserves_human_review(service, scripted_model, runs_kit, after_close):
    from a13n_service.runs.claim import claim
    from a13n_service.runs.findings import recurrences
    from a13n_service.runs.findings.schemas import Evidence

    agent, original = await target(service, scripted_model, runs_kit)

    async def review(assessment):
        return await reviewed(
            service,
            runs_kit,
            {**finding(agent, original), "source_key": f"review-{assessment}"},
            assessment=assessment,
            note="Human note",
        )

    rows = (
        [await review(assessment) for assessment in ("confirmed", "expected", "false_positive", "unreviewed")]
        if after_close
        else []
    )
    scripted_model.say("Again.")
    evidence_run = (await runs_kit.start_thread(service, agent, "new occurrence"))["run"]
    await (await runs_kit.attempt(service))
    if not after_close:
        rows.append(await review("confirmed"))
    assert all(row["closed_at"] is not None for row in rows)
    other_revision_run = None
    if after_close:
        base = f"/api/v1/agents/{agent['id']}"
        prior = (await service.client.get(f"{base}/revisions/{agent['default_revision_id']}")).json()
        created = await service.client.post(
            f"{base}/revisions",
            json={"config": {**prior["config"], "instructions": "A different revision"}, "make_default": True},
            headers=runs_kit.if_match(agent),
        )
        assert created.status_code == 201, created.text
        scripted_model.say("Sealed on the new revision.")
        other_revision_run = (await runs_kit.start_thread(service, agent, "new revision"))["run"]
        assert other_revision_run["agent_revision_id"] == created.json()["id"]
        await (await runs_kit.attempt(service))
    backend = Backend(service, evidence_run["id"])
    runtime = replace(service.runtime, traces=backend)
    service.app.state.runtime = runtime
    await enable_automation(service)
    response = await service.client.post("/api/v1/finding-automation/run", headers={"Idempotency-Key": "recurrence"})
    assert response.status_code == 200, response.text
    investigation = response.json()["analysis"]
    (lease,) = await claim(runtime, worker_id="recurrence-test", worker_build="test", limit=1)
    assert lease.run_id == investigation["run_id"]
    workspace = service.tenant.workspace_id
    evidence = Evidence(run_id=evidence_run["id"], trace_id=TRACE)

    async def record(row, evidence):
        return await recurrences.record_recurrence(
            runtime,
            actor(service),
            workspace,
            row["id"],
            evidence,
            note="Verified again",
            reopen=True,
            source_run_id=lease.run_id,
        )

    with pytest.raises(ServiceError, match="read a trace"):
        await record(rows[0], evidence)
    await analysis.record_read(runtime, actor(service), workspace, lease.run_id, TRACE)
    with pytest.raises(ServiceError, match="named Run"):
        await record(rows[0], Evidence(run_id=original["id"], trace_id=TRACE))
    if other_revision_run is not None:
        root = backend.root
        backend.root = Backend(service, other_revision_run["id"]).root
        with pytest.raises(ServiceError, match="same Agent revision"):
            await record(rows[0], Evidence(run_id=other_revision_run["id"], trace_id=TRACE))
        backend.root = root
    for row in rows:
        assessment = row["assessment"]
        result = await record(row, evidence)
        reopened = assessment == "confirmed" and after_close
        assert result.created and result.reopened == reopened
        assert result.reopen_skipped_reason == (
            None if reopened else "not_confirmed" if after_close else "evidence_predates_close"
        )
        replay = await record(row, evidence)
        assert replay.recurrence == result.recurrence and not replay.created
        current = (await service.client.get(f"/api/v1/findings/{row['id']}")).json()
        assert current["assessment_note"] == row["assessment_note"] and current["assessment"] == assessment
        assert current["closed"] == (not reopened)
        assert current["closed_at"] == (None if reopened else row["closed_at"])
        assert current["version"] == row["version"] + int(reopened)
        history = (await service.client.get(f"/api/v1/findings/{row['id']}/recurrences")).json()
        assert [item["id"] for item in history["items"]] == [result.recurrence.id]

    detail = (await service.client.get(f"/api/v1/finding-analyses/{investigation['id']}")).json()
    assert (detail["finding_count"], detail["recurrence_count"], detail["cited_trace_count"]) == (0, len(rows), 1)
