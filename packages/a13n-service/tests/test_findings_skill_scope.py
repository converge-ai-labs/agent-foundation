"""Manual Skill investigation conditions are frozen and identify prior investigation scope."""

import json
from dataclasses import replace

import pytest
from a13n_service.infra.errors import ServiceError
from a13n_service.runs.findings import analysis
from a13n_service.runs.findings.schemas import AnalysisCreate, AnalysisScope

from .test_findings import TRACE, Backend, actor, analysis_input

pytestmark = pytest.mark.anyio
PATH = "/api/v1/finding-analyses"
NAME = "plugin:review"


async def test_skill_scope_is_frozen_replayed_and_distinguishes_prior_success(service, scripted_model, runs_kit):
    await runs_kit.create_agent(service, scripted_model)
    backend = Backend(service, "unused")
    service.app.state.runtime = replace(service.runtime, traces=backend)
    body = {"skill_available": NAME, "skill_accessed": NAME, "attribute": ["deployment:prod", "region:west"]}
    headers = {"Idempotency-Key": "skill-scope"}
    first = await service.client.post(PATH, json=body, headers=headers)
    assert first.status_code == 201, first.text
    original = first.json()
    assert original["scope"]["skill_available"] == NAME
    assert original["scope"]["skill_accessed"] == NAME
    task = json.loads(await analysis_input(service, original["run_id"]))
    assert task["scope"] == original["scope"]
    assert task["previous_analysis_id"] is None
    history = (await service.client.get(PATH)).json()["items"]
    assert history[0]["scope"] == original["scope"]

    # Replays use the accepted snapshot, even when the trace backend becomes unavailable.
    runtime = service.app.state.runtime
    service.app.state.runtime = replace(runtime, traces=None)
    replay = await service.client.post(PATH, json=body, headers=headers)
    assert replay.status_code == 200, replay.text
    assert replay.json() == original
    changed = await service.client.post(PATH, json={**body, "skill_accessed": "other"}, headers=headers)
    assert changed.status_code == 409, changed.text
    service.app.state.runtime = runtime

    scripted_model.say("No matching trace evidence found.")
    async with runs_kit.platform_runtime(service, runtime) as executing:
        await (await runs_kit.attempt(service, runtime=executing))

    variants = [
        {**body, "skill_available": "other"},
        {**body, "skill_accessed": "other"},
        {**body, "skill_available": None},
        {**body, "skill_accessed": None},
        {"attribute": body["attribute"]},
    ]
    for index, request in enumerate(variants):
        result = await service.client.post(PATH, json=request, headers={"Idempotency-Key": f"different-skill-{index}"})
        assert result.status_code == 201, result.text
        assert result.json()["previous_analysis_id"] is None
    same = await service.client.post(
        PATH, json={**body, "attribute": list(reversed(body["attribute"]))}, headers={"Idempotency-Key": "same-skill"}
    )
    assert same.status_code == 201, same.text
    assert same.json()["previous_analysis_id"] == original["id"]
    followup = json.loads(await analysis_input(service, same.json()["run_id"]))
    assert followup["previous_run_id"] == original["run_id"]
    assert followup["previous_analysis_at"] == original["focus_before"]
    assert backend.requests == []


async def test_legacy_scope_keeps_its_wire_shape_and_null_skill_retry(service, scripted_model, runs_kit):
    await runs_kit.create_agent(service, scripted_model)
    backend = Backend(service, "unused")
    service.app.state.runtime = replace(service.runtime, traces=backend)
    assert AnalysisCreate().model_dump(mode="json") == {
        "presets": ["execution", "recovery", "answer"],
        "agent_id": None,
        "trace_id": None,
        "started_after": None,
        "started_before": None,
    }
    headers = {"Idempotency-Key": "legacy-scope"}
    first = await service.client.post(PATH, json={}, headers=headers)
    assert first.status_code == 201, first.text
    scope = first.json()["scope"]
    assert "skill_available" not in scope and "skill_accessed" not in scope
    assert AnalysisScope.model_validate(scope).model_dump(mode="json") == scope
    task = json.loads(await analysis_input(service, first.json()["run_id"]))
    assert task["scope"] == scope
    retry = await service.client.post(PATH, json={"skill_available": None, "skill_accessed": None}, headers=headers)
    assert retry.status_code == 200 and retry.json()["id"] == first.json()["id"]
    assert backend.requests == []


async def test_invalid_skill_scopes_do_not_read_provider_or_admit_analysis(service):
    backend = Backend(service, "unused")
    service.app.state.runtime = replace(service.runtime, traces=backend)
    invalid = [
        {"skill_accessed": ""},
        {"skill_available": "界" * 86},
        {"skill_accessed": "Bearer secret"},
        {"skill_available": "bad\x00name"},
        {"trace_id": TRACE, "skill_accessed": NAME},
        {"trace_id": TRACE, "skill_available": NAME},
    ]
    for index, body in enumerate(invalid):
        response = await service.client.post(PATH, json=body, headers={"Idempotency-Key": f"invalid-skill-{index}"})
        assert response.status_code == 400, response.text
    assert (await service.client.get(PATH)).json()["items"] == []
    assert backend.requests == []


@pytest.mark.parametrize("role", ["viewer", "runner"])
async def test_skill_scope_requires_run_and_write_before_provider_io(service, role):
    backend = Backend(service, "unused")
    runtime = replace(service.runtime, traces=backend)
    with pytest.raises(ServiceError) as denied:
        await analysis.start(
            runtime,
            actor(service, role),
            service.tenant.workspace_id,
            AnalysisCreate(skill_accessed=NAME),
            request_key="unauthorized-skill",
        )
    assert denied.value.code == "forbidden"
    assert backend.requests == []
