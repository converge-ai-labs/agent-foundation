"""Recorded Skill selection stays exact, bounded and consistent across trace query surfaces."""

import json
from types import SimpleNamespace

import httpx2
import pytest
from a13n_service.infra.errors import ServiceError
from a13n_service.providers.traces import SpanQuery, matches_skills
from a13n_service.providers.traces.search import matches_root
from a13n_service.runs import trace_search, trace_tools, traces

from . import test_traces as listing
from .mcp_support import call, client, key, rpc
from .test_trace_search import PARAMS, START, configure, metric, metrics_page, root, roots_page, scope

backend = listing.backend
pytestmark = pytest.mark.anyio
AVAILABLE = "a13n.skills.available"
ACCESSED = "a13n.skills.accessed"
NAME = 'plugin:review "quoted" \\ 界'


@pytest.mark.parametrize("provider_kind", ["langfuse", "logfire"])
async def test_skill_listing_combines_selectors_before_paging_and_keeps_legacy(service, backend, provider_kind):
    own = {**scope(service), "stage": "prod", AVAILABLE: ["other", NAME], ACCESSED: [NAME]}
    variants = [
        own,
        {**own, ACCESSED: [NAME + "-extra"]},
        {**own, ACCESSED: NAME},
        {**own, AVAILABLE: ["different"]},
        {**own, "a13n.observation.metadata.workspace_id": "foreign"},
        {**own, "stage": "dev"},
        {**own, ACCESSED: ["other"] * 16 + [NAME]},
        {key: value for key, value in own.items() if key not in (AVAILABLE, ACCESSED)},
    ]
    rows = [
        listing.langfuse_row(f"{i:016x}", {"attributes": attrs})
        if provider_kind == "langfuse"
        else listing.logfire_row(f"{i:016x}", attrs)
        for i, attrs in enumerate(variants, 1)
    ]
    response = httpx2.Response(200, json={"data": rows, "meta": {}})
    configure(service, backend, provider_kind)
    params = {"skill_available": NAME, "skill_accessed": NAME, "attribute": ["stage:prod"]}
    async with client(service, await key(service)) as http:
        for transport in ("http", "mcp", "native"):
            backend.answer(response)
            if transport == "mcp":
                tools = (await rpc(http, "tools/list")).json()["result"]["tools"]
                tool = next(tool for tool in tools if tool["name"] == "list_traces")
                assert {"skill_available", "skill_accessed"} <= tool["inputSchema"]["properties"].keys()
                value = await call(http, service, "GET", "/traces", **params)
                assert value["status"] == 200, value
                body = value["body"]
            elif transport == "native":
                ctx = SimpleNamespace(
                    runtime=service.app.state.runtime,
                    actor=listing.admin(service),
                    workspace_id=service.tenant.workspace_id,
                )
                body = (await trace_tools.list_traces(ctx, **params)).model_dump(mode="json")
            else:
                value = await service.client.get(f"{service.api}/traces", params=params)
                assert value.status_code == 200, value.text
                body = value.json()
            assert [item["id"] for item in body["items"]] == ["0000000000000001"]
    if provider_kind == "langfuse":
        filters = json.loads(backend.requests[0].url.params["filter"])
        for alias in ("skills_available", "skills_accessed"):
            assert {
                "type": "stringObject",
                "column": "metadata",
                "key": alias,
                "operator": "contains",
                "value": json.dumps(NAME),
            } in filters
    else:
        sql = json.loads(backend.requests[0].content)["sql"]
        assert f"json_get_str(attributes, '{ACCESSED}', 0)" in sql
        assert f"json_get_str(attributes, '{ACCESSED}', 15)" in sql
        assert f"json_get_str(attributes, '{ACCESSED}', 16)" not in sql
    backend.answer(response)
    legacy = await service.client.get(f"{service.api}/traces", params={"attribute": "stage:prod"})
    assert legacy.status_code == 200
    assert [item["id"] for item in legacy.json()["items"]] == [f"{i:016x}" for i in (1, 2, 3, 4, 7, 8)]


async def test_skill_cursor_binds_both_selectors_and_empty_provider_pages(service, backend):
    configure(service, backend)
    row = root(service, 1, **{AVAILABLE: [NAME], ACCESSED: [NAME]})
    nonmatching = root(service, 2, **{AVAILABLE: [NAME], ACCESSED: [NAME + "-extra"]})
    backend.answer(roots_page(nonmatching, cursor="next"), roots_page(row, cursor=None))
    params = {"skill_available": NAME, "skill_accessed": NAME}
    first = await service.client.get(f"{service.api}/traces", params=params)
    assert first.status_code == 200, first.text
    cursor = first.json()["next_cursor"]
    assert first.json()["items"] == []
    assert cursor
    for changed in ({"skill_available": NAME}, {"skill_available": NAME, "skill_accessed": "other"}, {}):
        refused = await service.client.get(f"{service.api}/traces", params={**changed, "cursor": cursor})
        assert (refused.status_code, refused.json()["error"]["code"]) == (400, "invalid_cursor")
    second = await service.client.get(f"{service.api}/traces", params={**params, "cursor": cursor})
    assert second.status_code == 200 and second.json()["next_cursor"] is None
    assert len(backend.requests) == 2


@pytest.mark.parametrize("transport", ["http", "mcp", "native"])
async def test_skill_search_filters_candidates_before_ranking_and_keeps_child_cost_scope(service, backend, transport):
    configure(service, backend)
    backend.answer(
        roots_page(
            root(service, 1, **{ACCESSED: [NAME]}), root(service, 2, **{ACCESSED: [NAME + "-extra"]}), root(service, 3)
        ),
        metrics_page(metric(1, "1")),
    )
    params = {**PARAMS, "skill_accessed": NAME, "order_by": "cost", "min_cost_usd": "0.1"}
    if transport == "mcp":
        async with client(service, await key(service)) as http:
            response = await call(http, service, "GET", "/traces/search", **params)
        assert response["status"] == 200, response
        body = response["body"]
    elif transport == "native":
        ctx = SimpleNamespace(
            runtime=service.app.state.runtime, actor=listing.admin(service), workspace_id=service.tenant.workspace_id
        )
        body = (await trace_tools.search_traces(ctx, filters=trace_search.TraceSearch(**params))).model_dump(
            mode="json"
        )
    else:
        response = await service.client.get(f"{service.api}/traces/search", params=params)
        assert response.status_code == 200, response.text
        body = response.json()
    assert body["total"] == 1 and body["items"][0]["root"]["trace_id"] == f"{1:032x}"
    filters = json.loads(backend.requests[-1].url.params["query"])["filters"]
    assert not any("skills" in value.get("key", "") for value in filters)
    assert any(value["column"] == "traceId" and value["value"] == [f"{1:032x}"] for value in filters)


async def test_skill_validation_and_authorization_precede_provider_calls(service, backend):
    configure(service, backend)
    for name in ("", "界" * 86, "bad\x00name", "Bearer private"):
        for path, params in (("/traces", {}), ("/traces/search", PARAMS)):
            response = await service.client.get(f"{service.api}{path}", params={**params, "skill_accessed": name})
            assert response.status_code == 400, response.text
    for path, params in (("/traces", {}), ("/traces/search", PARAMS)):
        response = await service.client.get(
            f"{service.api}{path}", params={**params, "attribute": f"{ACCESSED}:{NAME}"}
        )
        error = response.json()["error"]
        assert (response.status_code, error["code"]) == (400, "invalid_argument")
        assert "skill_available" in error["message"] and "skill_accessed" in error["message"]
    with pytest.raises(ServiceError) as refused:
        await traces.list_traces(
            service.runtime.storage,
            backend.langfuse(),
            listing.admin(service),
            "ws_" + "1" * 27,
            session_id=None,
            thread_id=None,
            run_id=None,
            attributes=(),
            skill_accessed=NAME,
            started_after=None,
            started_before=None,
            limit=1,
            cursor=None,
        )
    assert refused.value.code == "not_found"
    assert backend.requests == []


def test_skill_matching_never_treats_scalar_or_object_substrings_as_members():
    values = listing.logfire_row("1" * 16, {ACCESSED: [NAME]})
    from a13n_service.providers.traces.logfire import _span

    span = _span(values)
    query = SpanQuery(
        {}, span.started_at, span.started_at.replace(year=span.started_at.year + 1), 1, skills={ACCESSED: NAME}
    )
    assert matches_skills(span, query)
    assert matches_root(span, query)
    for value in (NAME, {NAME: True}, [NAME + "-extra"], None):
        assert not matches_skills(span.model_copy(update={"attributes": {ACCESSED: value}}), query)


async def test_skill_search_cursor_rejects_changed_or_removed_names(service, backend):
    configure(service, backend)
    backend.answer(
        roots_page(root(service, 1, **{ACCESSED: [NAME]}), root(service, 2, **{ACCESSED: [NAME]})),
        metrics_page(metric(1, "1")),
    )
    params = {**PARAMS, "skill_accessed": NAME, "limit": 1}
    response = await service.client.get(f"{service.api}/traces/search", params=params)
    assert response.status_code == 200, response.text
    token = response.json()["next_cursor"]
    assert token
    for changed in (PARAMS, {**PARAMS, "skill_accessed": "other"}, {**PARAMS, "skill_available": NAME}):
        refused = await service.client.get(
            f"{service.api}/traces/search", params={**changed, "limit": 1, "cursor": token}
        )
        assert (refused.status_code, refused.json()["error"]["code"]) == (400, "invalid_cursor")
    assert len(backend.requests) == 2


async def test_langfuse_filter_matches_the_harness_json_string_projection(backend):
    from a13n_harness._trace_details import SkillObservation

    attributes = {}
    span = SimpleNamespace(is_recording=lambda: True, set_attribute=attributes.__setitem__)
    observed = SkillObservation(span)
    observed.catalog([NAME + "-extra", NAME])
    observed.access(NAME + "-extra")
    backend.answer(roots_page())
    query = SpanQuery(
        {}, START, START.replace(hour=START.hour + 1), 1, roots=True, skills={AVAILABLE: NAME, ACCESSED: NAME}
    )
    await backend.langfuse().query(query)
    filters = json.loads(backend.requests[0].url.params["filter"])
    selected = {value["key"]: value["value"] for value in filters if value.get("operator") == "contains"}
    assert selected["skills_available"] in attributes["langfuse.observation.metadata.skills_available"]
    assert selected["skills_accessed"] not in attributes["langfuse.observation.metadata.skills_accessed"]
    observed.access(NAME)
    assert selected["skills_accessed"] in attributes["langfuse.observation.metadata.skills_accessed"]
