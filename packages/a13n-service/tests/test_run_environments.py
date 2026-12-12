"""Run-only primary selection preserves Thread mounts and accepted instance identities."""

import asyncio
from types import SimpleNamespace
from uuid import uuid4

import pytest
from a13n_service.runs.environments.schemas import MountCreate
from a13n_service.runs.schemas import ExistingRunEnvironment
from pydantic import ValidationError

from .environments_support import act, environment, interrupt, reserve, start, with_fake_providers

pytestmark = pytest.mark.anyio


@pytest.fixture
async def env(service) -> SimpleNamespace:  # type: ignore[no-untyped-def]
    return await with_fake_providers(service)


def primary(run: dict) -> str:
    return next(mount["environment_id"] for mount in run["environment_mounts"] if mount["name"] == "workspace")


def test_mount_names_and_session_binding_names_are_independent() -> None:
    environment_id = "env_" + "0" * 20
    alias = "3d_engine.v2"
    assert MountCreate(name=alias, environment_id=environment_id, session_binding="existing-").name == alias
    assert (
        ExistingRunEnvironment(
            mode="existing", environment_id=environment_id, session_binding="existing-"
        ).session_binding
        == "existing-"
    )
    with pytest.raises(ValidationError, match="session_binding"):
        MountCreate(name=alias, environment_id=environment_id, session_binding=alias)
    with pytest.raises(ValidationError, match="session_binding"):
        ExistingRunEnvironment(mode="existing", environment_id=environment_id, session_binding=alias)
    with pytest.raises(ValidationError, match="name"):
        MountCreate(name="data-", environment_id=environment_id)


async def test_run_allocation_preserves_desired_mounts_and_allocates_for_each_new_input(env) -> None:  # type: ignore[no-untyped-def]
    original = await start(env)
    thread_id = original["thread"]["id"]
    desired = await env.client.get(f"{env.api}/threads/{thread_id}/environments")
    await interrupt(env, original["run"]["id"])
    options = {"environment": {"mode": "fresh", "template_id": env.template["id"]}}
    body = {"agent_id": env.agent["id"], "input": {"content": [{"type": "text", "text": "next"}]}, "options": options}
    ids = {primary(original["run"])}
    for _ in range(2):
        response = await env.client.post(
            f"{env.api}/threads/{thread_id}/inbox", json=body, headers={"idempotency-key": uuid4().hex}
        )
        assert response.status_code == 201, response.text
        run = response.json()["run"]
        assert primary(run) not in ids
        ids.add(primary(run))
        assert (await environment(env, primary(run)))["status"] == "reserved"
        assert (await env.client.get(f"{env.api}/threads/{thread_id}/environments")).json() == desired.json()
        await interrupt(env, run["id"])
    # Omitting a Run-only selection returns to the persistent Thread mount.
    del body["options"]
    response = await env.client.post(
        f"{env.api}/threads/{thread_id}/inbox", json=body, headers={"idempotency-key": uuid4().hex}
    )
    assert primary(response.json()["run"]) == primary(original["run"])


async def test_skip_primary_preserves_named_mounts_and_returns_to_thread_default(env, runs_kit):
    named = await reserve(env, env.template["id"])
    alias = "3d_engine.v2"
    skip = {"environment": {"mode": "none"}}
    first = await start(env, environments=[{"name": alias, "environment_id": named["id"]}], options=skip)
    assert [m["name"] for m in first["run"]["environment_mounts"]] == [alias]
    assert len((await env.client.get(f"{env.api}/environments")).json()["items"]) == 1
    thread = first["thread"]["id"]
    await interrupt(env, first["run"]["id"])
    inherited = (await runs_kit.submit(env, thread, runs_kit.message(env.agent, "Inherit"))).json()["run"]
    assert primary(inherited) != named["id"]
    await interrupt(env, inherited["id"])
    omitted = (await runs_kit.submit(env, thread, runs_kit.message(env.agent, "Skip again", options=skip))).json()[
        "run"
    ]
    assert [m["name"] for m in omitted["environment_mounts"]] == [alias]
    desired = (await env.client.get(f"{env.api}/threads/{thread}/environments")).json()["items"]
    assert {m["environment_id"] for m in desired} == {primary(inherited), named["id"]}


async def test_fresh_allocation_is_idempotent_and_does_not_install_a_thread_mount(env) -> None:  # type: ignore[no-untyped-def]
    body = {
        "agent_id": env.agent["id"],
        "input": {"content": [{"type": "text", "text": "fresh"}]},
        "options": {"environment": {"mode": "fresh", "template_id": env.template["id"]}},
    }
    headers = {"idempotency-key": uuid4().hex}
    responses = await asyncio.gather(
        *(env.client.post(f"{env.api}/threads", json=body, headers=headers) for _ in range(2))
    )
    assert all(response.status_code in {200, 201} for response in responses), [response.text for response in responses]
    first, replay = [response.json() for response in responses]
    assert first["run"]["id"] == replay["run"]["id"]
    assert primary(first["run"]) == primary(replay["run"])
    assert len((await env.client.get(f"{env.api}/environments")).json()["items"]) == 1
    assert (await env.client.get(f"{env.api}/threads/{first['thread']['id']}/environments")).json()["items"] == []


async def test_explicit_instance_selection_never_allocates_a_replacement(env) -> None:  # type: ignore[no-untyped-def]
    selected = await reserve(env, env.template["id"])
    options = {"environment": {"mode": "existing", "environment_id": selected["id"]}}
    first = await start(env, options=options)
    assert primary(first["run"]) == selected["id"]
    await interrupt(env, first["run"]["id"])
    assert (await act(env, "DELETE", selected["id"]))[0] == 202
    refused = await start(env, options=options)
    assert refused["run"] is None
    assert refused["entry"]["failure"]["code"] == "environment_deleted"
    options["environment"]["environment_id"] = f"env_{uuid4().hex}"
    missing = await start(env, options=options)
    assert missing["run"] is None and missing["entry"]["failure"]["code"] == "not_found"
    assert (await env.client.get(f"{env.api}/environments")).json()["items"] == []
    assert len((await env.client.get(f"{env.api}/environments?status=deleted")).json()["items"]) == 1


async def test_run_only_selection_inherits_named_policy_and_refuses_conflicting_configuration(env, runs_kit):
    selected = await reserve(env, env.template["id"])
    first = await start(
        env,
        environments=[
            {
                "name": "data",
                "environment_id": selected["id"],
                "session_binding": "analysis",
                "session_configuration": {"working_directory": "/analysis", "commands": False},
            }
        ],
    )
    thread_id = first["thread"]["id"]
    desired = (await env.client.get(f"{env.api}/threads/{thread_id}/environments")).json()
    await interrupt(env, first["run"]["id"])
    selection = {"mode": "existing", "environment_id": selected["id"], "session_binding": "analysis"}
    body = runs_kit.message(env.agent, "Use the named policy", options={"environment": selection})
    response = await runs_kit.submit(env, thread_id, body)
    assert response.status_code == 201, response.text
    run = response.json()["run"]
    assert run is not None, response.text
    data, workspace = run["environment_mounts"]
    assert data["name"] == "data" and workspace == {**data, "name": "workspace"}
    assert workspace["session_binding"] == "analysis" and workspace["session_version"] == 1
    assert workspace["session_configuration"]["working_directory"] == "/analysis"
    assert workspace["session_configuration"]["commands"] is False
    await interrupt(env, run["id"])
    selection["session_configuration"] = {"working_directory": "/different"}
    response = await runs_kit.submit(
        env, thread_id, runs_kit.message(env.agent, "Conflicting policy", options={"environment": selection})
    )
    refused = response.json()
    assert refused["run"] is None, refused
    assert refused["entry"]["failure"]["code"] == "session_configuration_conflict"
    assert (await env.client.get(f"{env.api}/threads/{thread_id}/environments")).json() == desired
    assert (await env.client.get(f"{env.api}/runs/{run['id']}")).json()["environment_mounts"] == run[
        "environment_mounts"
    ]


async def test_run_policy_override_preserves_desired_binding_and_next_run_returns_to_it(env, runs_kit):
    first = await start(env)
    thread_id, environment_id = first["thread"]["id"], primary(first["run"])
    binding_path = f"{env.api}/threads/{thread_id}/session-bindings/{environment_id}/default"
    desired = (await env.client.get(binding_path)).json()
    await interrupt(env, first["run"]["id"])
    response = await runs_kit.submit(
        env,
        thread_id,
        runs_kit.message(
            env.agent,
            "Temporary policy",
            options={
                "environment": {
                    "mode": "existing",
                    "environment_id": environment_id,
                    "session_configuration": {"commands": False},
                }
            },
        ),
    )
    assert response.status_code == 201, response.text
    temporary = response.json()["run"]
    assert temporary is not None, response.text
    assert temporary["environment_mounts"][0]["session_configuration"]["commands"] is False
    assert (await env.client.get(binding_path)).json() == desired
    await interrupt(env, temporary["id"])
    response = await runs_kit.submit(env, thread_id, runs_kit.message(env.agent, "Default policy"))
    assert response.status_code == 201, response.text
    restored = response.json()["run"]
    assert restored is not None, response.text
    assert (
        restored["environment_mounts"][0]["session_configuration"]
        == first["run"]["environment_mounts"][0]["session_configuration"]
    )
    assert restored["environment_mounts"][0]["session_version"] > temporary["environment_mounts"][0]["session_version"]
    assert (await env.client.get(binding_path)).json() == desired


@pytest.mark.parametrize("mode", ["fresh", "none"])
async def test_resume_reuses_the_run_only_primary(env, scripted_model, runs_kit, mode) -> None:  # type: ignore[no-untyped-def]
    review = {"name": "review", "description": "Review", "parameters_json_schema": {"type": "object"}}
    agent = await runs_kit.create_agent(env, scripted_model, client_tools=[review])
    started = await runs_kit.start_thread(
        env,
        agent,
        "review",
        options={"environment": {"mode": mode, **({"template_id": env.template["id"]} if mode == "fresh" else {})}},
    )
    scripted_model.call("review", {}, call_id="review")
    await (await runs_kit.attempt(env))
    await scripted_model.request()
    assert (await runs_kit.get_run(env, started["run"]["id"]))["status"] == "waiting"
    response = await env.client.post(
        f"{env.api}/runs/{started['run']['id']}/resume",
        json={"approvals": {}, "calls": {"review": {"status": "returned", "value": "ok"}}},
        headers=runs_kit.fresh_key(),
    )
    assert response.status_code == 201, response.text
    assert response.json()["environment_mounts"] == started["run"]["environment_mounts"]
    assert len((await env.client.get(f"{env.api}/environments")).json()["items"]) == (1 if mode == "fresh" else 0)
