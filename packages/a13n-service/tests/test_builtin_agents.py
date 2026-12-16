"""Managed Agent edits keep user instructions in revisions and official guidance in Host capabilities."""

import json
from unittest.mock import AsyncMock, patch

import pytest
from a13n_service.resources.agents import composer, instructions
from a13n_service.resources.agents.schemas import AgentConfig
from a13n_service.runs.findings import preset as finding_preset

pytestmark = pytest.mark.anyio


async def historical_start(runs_kit, service, head, message):
    # These tests exercise accepted executions from before Finding's managed-entry cutover.
    with patch("a13n_service.runs.submit.require_message_source", new=AsyncMock()):
        return await runs_kit.start_thread(service, head, message)


async def prepared(service, endpoint):
    response = await service.client.post(f"{service.api}/{endpoint}")
    assert response.status_code == 200, response.text
    head = response.json()
    path = f"{service.api}/agents/{head['id']}"
    revision = await service.client.get(f"{path}/revisions/{head['default_revision_id']}")
    assert revision.status_code == 200, revision.text
    return response, path, revision.json()


@pytest.mark.parametrize("endpoint", ["agent-composer", "finding-agent"])
async def test_edit_saves_only_user_instructions_and_keeps_selected_version(
    service, scripted_model, runs_kit, endpoint
):
    model = await runs_kit.create_model(service, scripted_model)
    head, path, original = await prepared(service, endpoint)
    assert original["config"]["instructions"] == ""
    assert original["builtin_instructions"]
    started = await historical_start(runs_kit, service, head.json(), "Use the original revision")
    body = {
        "config": {
            **original["config"],
            "model": model,
            "model_settings": {"max_tokens": 2048, "temperature": 0.2},
            "instructions": "Answer in Chinese.",
        }
    }
    valid = await service.client.post(f"{service.api}/agents/validate", json={**body, "agent_id": head.json()["id"]})
    assert valid.status_code == 204, valid.text
    saved = await service.client.post(f"{path}/revisions", json=body, headers={"If-Match": head.headers["etag"]})
    assert saved.status_code == 201, saved.text
    edited = saved.json()
    assert edited["id"] != original["id"]
    assert edited["config"] == body["config"]
    assert edited["builtin_instructions"] == original["builtin_instructions"]
    # An accepted run still retains the supplement of its original revision.
    executed = await service.client.get(f"{service.api}/runs/{started['run']['id']}/agent")
    assert executed.status_code == 200, executed.text
    assert executed.json()["config"]["instructions"] == ""
    # The read never presents today's official text as a snapshot of a historical Run's prompt.
    assert executed.json()["revision"]["builtin_instructions"] is None
    again, _, latest = await prepared(service, endpoint)
    assert latest["id"] == edited["id"]
    stale = await service.client.post(f"{path}/revisions", json=body, headers={"If-Match": head.headers["etag"]})
    assert stale.status_code == 412
    repeated = await service.client.post(f"{path}/revisions", json=body, headers={"If-Match": again.headers["etag"]})
    assert repeated.json()["id"] == edited["id"]
    assert (await service.client.get(path)).headers["etag"] == again.headers["etag"]
    second = await service.client.post(
        f"{path}/revisions",
        json={"config": {**edited["config"], "instructions": "Be concise."}},
        headers={"If-Match": again.headers["etag"]},
    )
    assert second.status_code == 201, second.text
    assert second.json()["config"]["instructions"] == "Be concise."
    copied = await service.client.post(f"{path}/duplicate", json={"name": "Independent copy"})
    assert copied.status_code == 201, copied.text
    copy = copied.json()
    copied_revision = await service.client.get(
        f"{service.api}/agents/{copy['id']}/revisions/{copy['default_revision_id']}"
    )
    assert copied_revision.json()["config"]["instructions"] == original["builtin_instructions"] + "\n\nBe concise."
    assert copied_revision.json()["builtin_instructions"] is None
    current = await service.client.get(path)
    restored = await service.client.post(
        f"{path}/revisions/{original['id']}/set-default", headers={"If-Match": current.headers["etag"]}
    )
    assert restored.status_code == 200, restored.text
    _, _, latest = await prepared(service, endpoint)
    assert latest == original


@pytest.mark.parametrize("endpoint", ["agent-composer", "finding-agent"])
async def test_builtin_edit_rejects_protected_fields_and_server_metadata(service, scripted_model, runs_kit, endpoint):
    await runs_kit.create_model(service, scripted_model)
    head, path, original = await prepared(service, endpoint)
    for fields in (
        {"toolsets": {}},
        {"tool_search": {"groups": {"files": {"description": "Files", "capabilities": ["files"]}}}},
        {"user_questions": not original["config"]["user_questions"]},
        {"model_settings": {"extra_body": {"reasoning_effort": "high"}}},
        {"model_settings": {"parallel_tool_calls": False}},
        {"memory": {"enabled": not original["config"]["memory"]["enabled"]}},
    ):
        body = {"config": {**original["config"], **fields}}
        for url, payload in (
            (f"{path}/revisions", body),
            (f"{service.api}/agents/validate", {**body, "agent_id": head.json()["id"]}),
        ):
            denied = await service.client.post(url, json=payload, headers={"If-Match": head.headers["etag"]})
            assert denied.status_code == 400, denied.text
            assert denied.json()["error"]["code"] == "invalid_argument"
    for field, value in (("builtin_instructions", "Forged"), ("preset", {})):
        forged = await service.client.post(
            f"{path}/revisions",
            json={"config": original["config"], field: value},
            headers={"If-Match": head.headers["etag"]},
        )
        assert forged.status_code == 400, forged.text
    for method, suffix, body in (("patch", "", {"name": "New identity"}), ("post", "/archive", None)):
        denied = await getattr(service.client, method)(
            path + suffix, json=body, headers={"If-Match": head.headers["etag"]}
        )
        assert denied.status_code == 409, denied.text
    assert (await service.client.get(path)).headers["etag"] == head.headers["etag"]


@pytest.mark.parametrize(("endpoint", "attribute"), [("agent-composer", "COMPOSER"), ("finding-agent", "FINDING")])
async def test_official_guidance_comes_from_the_worker_without_revising_user_config(
    service, scripted_model, runs_kit, monkeypatch, endpoint, attribute
):
    await runs_kit.pause_sweeps(service)
    await runs_kit.create_model(service, scripted_model)
    monkeypatch.setattr(instructions, attribute, "Official policy before deployment.")
    head, path, original = await prepared(service, endpoint)
    saved = await service.client.post(
        f"{path}/revisions",
        json={"config": {**original["config"], "instructions": "My saved requirements."}},
        headers={"If-Match": head.headers["etag"]},
    )
    assert saved.status_code == 201, saved.text
    current = (await service.client.get(path)).json()
    accepted = await historical_start(runs_kit, service, current, "Inspect this")
    monkeypatch.setattr(instructions, attribute, "Official policy after deployment.")
    again, _, revision = await prepared(service, endpoint)
    assert revision["id"] == saved.json()["id"]
    assert revision["config"]["instructions"] == "My saved requirements."
    assert revision["builtin_instructions"] == "Official policy after deployment."
    assert again.json()["version"] == current["version"]
    scripted_model.say("Done")
    async with runs_kit.platform_runtime(service) as runtime:
        await (await runs_kit.attempt(service, runtime=runtime))
    assert (await runs_kit.get_run(service, accepted["run"]["id"]))["status"] == "completed"
    prompt = json.dumps((await scripted_model.request())["messages"])
    assert prompt.count("Official policy after deployment.") == 1
    assert prompt.count("My saved requirements.") == 1
    assert "Official policy before deployment." not in prompt


@pytest.mark.parametrize(("endpoint", "module"), [("agent-composer", composer), ("finding-agent", finding_preset)])
async def test_tool_definition_updates_are_automatic_for_finding_and_candidates_for_composer(
    skill_service, scripted_model, runs_kit, monkeypatch, endpoint, module
):
    service = skill_service
    await runs_kit.create_model(service, scripted_model)
    head, path, original = await prepared(service, endpoint)
    config = {**original["config"], "model_settings": {"max_tokens": 1536}, "instructions": "Keep this."}
    if endpoint == "agent-composer":
        config.update(
            default_environment_template_id=service.skill_template_id,
            lazy_environment="warmup",
            default_session_configuration={"working_directory": "/project"},
        )
    saved = await service.client.post(
        f"{path}/revisions",
        json={"config": config},
        headers={"If-Match": head.headers["etag"]},
    )
    assert saved.status_code == 201, saved.text
    definition = module.configuration
    monkeypatch.setattr(module, "configuration", lambda model: definition(model).model_copy(update={"summarize": True}))
    refreshed, _, current = await prepared(service, endpoint)
    if endpoint == "agent-composer":
        assert current == saved.json()
    else:
        assert current["id"] != saved.json()["id"]
        assert current["config"]["summarize"] is True
        assert current["config"]["instructions"] == "Keep this."
    versions = (await service.client.get(f"{path}/revisions")).json()["items"]
    assert len(versions) == 3
    candidate = versions[0]
    assert candidate["config"]["default_environment_template_id"] == config.get("default_environment_template_id")
    assert candidate["config"]["summarize"] is True
    assert candidate["config"]["lazy_environment"] == config["lazy_environment"]
    assert candidate["config"].get("default_session_configuration") == saved.json()["config"].get(
        "default_session_configuration"
    )
    if endpoint == "agent-composer":
        assert candidate["config"]["default_session_configuration"]["working_directory"] == "/project"
    assert candidate["config"]["model_settings"] == {"max_tokens": 1536}
    assert candidate["config"]["instructions"] == "Keep this."
    again, _, _ = await prepared(service, endpoint)
    assert again.headers["etag"] == refreshed.headers["etag"]
    adopted = await service.client.post(
        f"{path}/revisions/{candidate['id']}/set-default", headers={"If-Match": again.headers["etag"]}
    )
    assert adopted.status_code == 200, adopted.text
    _, _, current = await prepared(service, endpoint)
    assert current["id"] == candidate["id"]


async def test_composer_default_instance_requires_a_shared_target_and_can_be_cleared(
    skill_service, scripted_model, runs_kit
):
    from .test_environments_external import insert

    service = skill_service
    await runs_kit.create_model(service, scripted_model)
    head, path, original = await prepared(service, "agent-composer")
    private = await insert(service, "https://device.test")
    config = {**original["config"], "default_environment_id": private}
    refused = await service.client.post(
        f"{path}/revisions", json={"config": config}, headers={"If-Match": head.headers["etag"]}
    )
    assert refused.status_code == 400 and "workspace-shared" in refused.text
    instance = await service.client.post(f"{service.api}/environments", json={"template_id": service.skill_template_id})
    assert instance.status_code == 201, instance.text
    for selected in (instance.json()["id"], None):
        config["default_environment_id"] = selected
        version = (await service.client.get(path)).headers["etag"]
        saved = await service.client.post(f"{path}/revisions", json={"config": config}, headers={"If-Match": version})
        assert saved.status_code == 201, saved.text
        _, _, current = await prepared(service, "agent-composer")
        assert current["config"]["default_environment_id"] == selected

    version = (await service.client.get(path)).headers["etag"]
    saved = await service.client.post(
        f"{path}/revisions",
        json={
            "config": {
                **config,
                "default_environment_template_id": service.skill_template_id,
            }
        },
        headers={"If-Match": version},
    )
    assert saved.status_code == 201, saved.text
    template = f"{service.api}/environment-templates/{service.skill_template_id}"
    disabled = await service.client.patch(
        template, json={"enabled": False}, headers={"If-Match": (await service.client.get(template)).headers["etag"]}
    )
    assert disabled.status_code == 200, disabled.text
    official = composer.configuration
    with patch.object(
        composer,
        "configuration",
        side_effect=lambda model: official(model).model_copy(update={"summarize": True}),
    ):
        current, _, revision = await prepared(service, "agent-composer")
        assert revision["id"] == saved.json()["id"]
        skipped = await runs_kit.start_thread(
            service,
            current.json(),
            "Use platform tools",
            options={"environment": {"mode": "none"}, "overrides": {"instructions": "Be brief."}},
        )
        assert skipped["run"]["environment_mounts"] == []

    finding, path, original = await prepared(service, "finding-agent")
    for field, value in (
        ("default_environment_template_id", service.skill_template_id),
        ("lazy_environment", "warmup"),
        ("default_session_configuration", {"working_directory": "/project"}),
    ):
        refused = await service.client.post(
            f"{path}/revisions",
            json={"config": {**original["config"], field: value}},
            headers={"If-Match": finding.headers["etag"]},
        )
        assert refused.status_code == 400 and "read-only" in refused.text


async def test_waiting_resume_uses_current_official_guidance_and_frozen_supplement(
    service, scripted_model, runs_kit, monkeypatch
):
    await runs_kit.pause_sweeps(service)
    await runs_kit.create_model(service, scripted_model)
    monkeypatch.setattr(instructions, "COMPOSER", "Earlier official policy.")
    head, path, original = await prepared(service, "agent-composer")
    saved = await service.client.post(
        f"{path}/revisions",
        json={"config": {**original["config"], "instructions": "User policy."}},
        headers={"If-Match": head.headers["etag"]},
    )
    assert saved.status_code == 201, saved.text
    scripted_model.call("ask_user_question", {"questions": [runs_kit.QUESTION]}, call_id="question")
    started = await runs_kit.start_thread(service, (await service.client.get(path)).json(), "Choose")
    async with runs_kit.platform_runtime(service) as runtime:
        await (await runs_kit.attempt(service, runtime=runtime))
        waiting = await runs_kit.get_run(service, started["run"]["id"])
        assert waiting["status"] == "waiting", waiting
        assert "Earlier official policy." in json.dumps((await scripted_model.request())["messages"])
        monkeypatch.setattr(instructions, "COMPOSER", "Later official policy.")
        resumed = await service.client.post(
            f"{service.api}/runs/{waiting['id']}/resume",
            json={"approvals": {}, "calls": {"question": {"status": "returned", "value": {"response": "Blue"}}}},
            headers=runs_kit.fresh_key(),
        )
        assert resumed.status_code == 201, resumed.text
        scripted_model.say("Done")
        await (await runs_kit.attempt(service, runtime=runtime))
    assert (await runs_kit.get_run(service, resumed.json()["id"]))["status"] == "completed"
    prompt = json.dumps((await scripted_model.request())["messages"])
    assert "Later official policy." in prompt and "Earlier official policy." not in prompt
    assert "User policy." in prompt
    assert resumed.json()["agent_revision_id"] == waiting["agent_revision_id"]


async def test_inline_builtin_instructions_apply_only_to_the_builtin_child(
    service, scripted_model, runs_kit, monkeypatch
):
    await runs_kit.pause_sweeps(service)
    model = await runs_kit.create_model(service, scripted_model)
    monkeypatch.setattr(instructions, "COMPOSER", "Official child guidance.")
    head, path, original = await prepared(service, "agent-composer")
    saved = await service.client.post(
        f"{path}/revisions",
        json={"config": {**original["config"], "instructions": "Role: worker"}},
        headers={"If-Match": head.headers["etag"]},
    )
    assert saved.status_code == 201, saved.text
    parent = await runs_kit.add_agent(
        service,
        "coordinator",
        model,
        instructions="Role: coordinator",
        subagents={"mode": "inline", "named": {"helper": {"agent_id": head.json()["id"]}}},
    )
    scripted_model.call("delegate", {"subagent": "helper", "prompt": "compute"}, call_id="child", to="coordinator")
    scripted_model.say("42", to="worker")
    scripted_model.say("Done", to="coordinator")
    accepted = await runs_kit.start_thread(service, parent, "Ask the helper")
    async with runs_kit.platform_runtime(service) as runtime:
        await (await runs_kit.attempt(service, runtime=runtime))
    assert (await runs_kit.get_run(service, accepted["run"]["id"]))["status"] == "completed"
    parent_prompt = json.dumps((await scripted_model.request())["messages"])
    child_prompt = json.dumps((await scripted_model.request())["messages"])
    assert "Official child guidance." not in parent_prompt
    assert child_prompt.count("Official child guidance.") == 1
    assert "Role: worker" in child_prompt


def test_copy_materialization_preserves_instructions_within_bounds():
    from a13n_service.infra.errors import ServiceError

    config = AgentConfig(model="test", instructions="User")
    assert instructions.materialize(config, None) == config
    assert instructions.materialize(config, "Official").instructions == "Official\n\nUser"
    with pytest.raises(ServiceError):
        instructions.materialize(config, "x" * (256 * 1024))
