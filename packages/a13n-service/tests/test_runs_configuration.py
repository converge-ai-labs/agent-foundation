"""Accepted Run configuration is durable, independent of Agent revisions and immutable under steering."""

import asyncio
import re
from types import SimpleNamespace
from urllib.parse import urlsplit

import pytest
from a13n_harness import RunError
from a13n_harness.providers.endpoint_policy import EndpointPolicyError
from a13n_service.runs.execute import _deterministic, _own
from a13n_service.runs.inbox import Request
from a13n_service.runs.schemas import Message

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize("grouped", [False, True])
def test_wrapped_endpoint_refusals_keep_the_safe_reason(grouped):
    refusal = EndpointPolicyError("endpoint must use HTTPS")
    wrapped = RunError("Agent execution failed.", code="agent_run_failed")
    wrapped.__cause__ = refusal
    error = ExceptionGroup("monitors", [ExceptionGroup("stream", [wrapped])]) if grouped else wrapped
    outcome = _deterministic(_own(error))
    assert outcome is not None and outcome.failure is not None
    assert outcome.failure.model_dump() == {
        "code": "provider_endpoint_denied",
        "message": "endpoint must use HTTPS",
    }


async def test_model_endpoint_refusal_is_visible_without_retrying(serve, settings, runs_kit):
    providers = settings.providers.model_copy(update={"require_https": True, "http_origins": ()})
    cases = [
        ("http://model.example/v1", "endpoint must use HTTPS"),
        ("https://model bad.example/v1", "allowed hosts must be exact DNS hostnames or IP literals"),
        ("https://user:private-secret@model.example/v1", "endpoint must not contain user information"),
        ("https://model.example/v1?api_key=private-secret", "endpoint query contains a sensitive parameter"),
    ]
    async with serve(settings=settings.model_copy(update={"providers": providers})) as service:
        for index, (base_url, reason) in enumerate(cases):
            provider = await service.client.post(
                f"{service.api}/model-providers",
                json={
                    "type": "openai",
                    "name": f"Denied-{index}",
                    "config": {"base_url": base_url},
                    "credential": {"api_key": "sk-scripted"},
                },
            )
            assert provider.status_code == 201, provider.text
            model = await service.client.post(
                f"{service.api}/models",
                json={
                    "provider_id": provider.json()["id"],
                    "key": f"denied-{index}",
                    "name": f"Denied-{index}",
                    "config": {"model_name": "scripted", "model_api": "openai.chat_completions"},
                },
            )
            assert model.status_code == 201, model.text
            agent = await runs_kit.add_agent(service, f"helper-{index}", model.json()["key"])
            run_id = (await runs_kit.start_thread(service, agent, "hi"))["run"]["id"]
            await (await runs_kit.attempt(service))
            run = await runs_kit.get_run(service, run_id)
            assert run["status"] == "failed" and run["attempts"] == 1, run
            assert run["failure"] == {"code": "provider_endpoint_denied", "message": reason}
            assert "private-secret" not in str(run["failure"])


@pytest.mark.parametrize("status_code", [400, 401, 422])
async def test_model_http_failure_preserves_status_without_exposing_the_response(
    service, runs_kit, listen, status_code
):
    from fastapi import FastAPI
    from fastapi.responses import JSONResponse

    app = FastAPI()
    requests = []

    @app.post("/v1/chat/completions")
    async def rejected():
        requests.append(True)
        error_type = "authentication_error" if status_code == 401 else "invalid_request_error"
        return JSONResponse(
            {"error": {"message": "private-secret upstream details", "type": error_type}}, status_code=status_code
        )

    async with listen(app) as url:
        agent = await runs_kit.create_agent(service, SimpleNamespace(url=f"{url}/v1"))
        run_id = (await runs_kit.start_thread(service, agent, "hi"))["run"]["id"]
        await (await runs_kit.attempt(service))
        run = await runs_kit.get_run(service, run_id)
    assert run["status"] == "failed" and run["attempts"] == 1, run
    assert run["failure"]["code"] == "agent_run_failed"
    message = run["failure"]["message"]
    attribution = (
        "The model provider rejected authentication or authorization."
        if status_code == 401
        else "The model provider rejected the request."
    )
    assert message.startswith(attribution)
    assert message.endswith(f"Model provider returned HTTP {status_code}.")
    assert message.count(f"HTTP {status_code}") == 1
    assert "private-secret" not in str(run["failure"])
    assert requests == [True]


def test_configuration_has_canonical_idempotency_digest():
    base = {"agent_id": "agt_000000000000000000000000", "input": {"content": [{"type": "text", "text": "hi"}]}}
    first = Message.model_validate({**base, "options": {"configuration": {"allowed_hosts": ["B.test", "a.test."]}}})
    second = Message.model_validate(
        {**base, "options": {"configuration": {"allowed_hosts": ["a.test", "b.test", "a.test"]}}}
    )
    legacy_digest = "e6db76b9120b054bb726e6c8d1449177d33492407bc0292e8bad4fb12fd396d4"
    assert Request.of("key", "message", "thread", first).digest == legacy_digest
    assert Request.of("key", "message", "thread", second).digest == legacy_digest
    local = Message.model_validate(
        {
            **base,
            "options": {
                "configuration": {"allowed_hosts": ["a.test", "b.test"], "private_network_access": "allow_local"}
            },
        }
    )
    assert Request.of("key", "message", "thread", local).digest != legacy_digest
    empty = Message.model_validate({**base, "options": {"configuration": {"allowed_hosts": []}}})
    assert Request.of("key", "message", "thread", empty).digest != legacy_digest
    denied = Message.model_validate(
        {
            **base,
            "options": {
                "configuration": {
                    "allowed_hosts": ["a.test", "b.test"],
                    "private_network_access": "deny",
                }
            },
        }
    )
    assert denied.options.model_dump(mode="json")["configuration"]["private_network_access"] == "deny"
    assert Request.of("key", "message", "thread", denied).digest != legacy_digest


@pytest.mark.parametrize("use_regex", [True])
async def test_steering_retains_or_matches_the_accepted_configuration(
    skill_service, scripted_model, runs_kit, use_regex
):
    service = skill_service
    await runs_kit.pause_sweeps(service)
    agent = await runs_kit.create_agent(service, scripted_model, execution={"steering": "boundary"}, **runs_kit.LOOKUP)
    host = urlsplit(scripted_model.url).hostname
    rule = f"regex:{re.escape(host)}" if use_regex else host
    configuration = {
        "allowed_hosts": [rule],
        "extensions": {"example.filter": {"images": ["keep"]}},
        "private_network_access": "allow_local",
    }
    host_options = {key: value for key, value in configuration.items() if key != "private_network_access"}
    gate = asyncio.Event()
    # Keep the first turn open for submissions, then let its tool call create the
    # boundary where the worker picks up the equal-config steer.
    runs_kit.lookup(scripted_model, call_id="lookup", gate=gate)
    scripted_model.say("Done")
    started = await runs_kit.start_thread(service, agent, "start", options={"configuration": configuration})
    thread_id = started["thread"]["id"]
    run_id = started["run"]["id"]
    assert started["run"]["options"]["configuration"] == configuration
    # Edit while the worker has not started: a gated model response does not stop its initial checkpoint
    # from assigning steers, and assigned entries correctly refuse editing before configuration validation.
    omitted = await runs_kit.submit(service, thread_id, runs_kit.message(agent, "omitted config"))
    assert omitted.status_code == 201, omitted.text
    assert omitted.json()["entry"]["status"] == "pending"
    thread = await runs_kit.get_thread(service, thread_id)
    edited = await service.client.patch(
        f"{service.api}/threads/{thread_id}/inbox/{omitted.json()['entry']['id']}",
        json={"options": {"configuration": {"allowed_hosts": []}}},
        headers=runs_kit.if_match(thread),
    )
    assert edited.status_code == 409, edited.text
    assert "steer_incompatible" in edited.text

    running = await runs_kit.attempt(service)
    try:
        await scripted_model.request()
        for value in (
            {"allowed_hosts": []},
            {"allowed_hosts": None},
            {"allowed_hosts": ["different.test"]},
            {**configuration, "private_network_access": "deny"},
        ):
            body = runs_kit.message(agent, "change", options={"configuration": value})
            response = await runs_kit.submit(service, thread_id, body)
            assert response.status_code == 409, response.text
            assert "steer_incompatible" in response.text
        equal = await runs_kit.submit(
            service, thread_id, runs_kit.message(agent, "same config", options={"configuration": configuration})
        )
        assert equal.status_code == 201, equal.text
        partial = await runs_kit.submit(
            service, thread_id, runs_kit.message(agent, "inherited network", options={"configuration": host_options})
        )
        assert partial.status_code == 201, partial.text
        assert "private_network_access" not in partial.json()["entry"]["options"]["configuration"]
        gate.set()
        following = runs_kit.user_texts(await scripted_model.request())
        assert all(text in str(following) for text in ("omitted config", "same config", "inherited network"))
        await running
    finally:
        gate.set()
        if not running.done():
            running.cancel()
        await asyncio.gather(running, return_exceptions=True)
    entries = {entry["id"]: entry for entry in await runs_kit.inbox(service, thread_id)}
    for submitted in (omitted, equal, partial):
        entry = entries[submitted.json()["entry"]["id"]]
        assert (entry["status"], entry["assigned_run_id"]) == ("consumed", run_id)
    run = await runs_kit.get_run(service, run_id)
    assert run["status"] == "completed"
    assert run["options"]["configuration"] == configuration


async def test_async_child_inherits_the_parent_configuration(service, scripted_model, runs_kit):
    await runs_kit.pause_sweeps(service)
    coordinator = await runs_kit.delegating(
        service, scripted_model, "async", edge={"usage_limits": {"request_limit": 5}}
    )
    configuration = {
        "allowed_hosts": [urlsplit(scripted_model.url).hostname],
        "extensions": {"example.filter": {"image": "keep"}},
        "private_network_access": "allow_local",
    }
    scripted_model.call(
        "delegate", {"subagent_name": "helper", "prompt": "compute"}, call_id="call_d", to="Role: coordinator"
    )
    scripted_model.say("Delegated", to="Role: coordinator")
    started = await runs_kit.start_thread(service, coordinator, "delegate", options={"configuration": configuration})
    await (await runs_kit.attempt(service))
    # The parent reports the durable child Run receipt.
    from .test_runs_children import _child_run

    child = await _child_run(service, started["run"]["id"])
    assert child.options["configuration"] == configuration
    assert child.options["max_usage"] == {"requests": 5}
    scripted_model.say("42", to="Role: worker")
    await (await runs_kit.attempt(service))
    assert (await runs_kit.get_run(service, child.id))["options"]["configuration"] == configuration


async def test_initial_url_input_is_denied_before_any_request(service, scripted_model, runs_kit, listen):
    from fastapi import FastAPI

    called = []
    app = FastAPI()

    @app.get("/input")
    async def read_input():
        called.append(True)
        return {"text": "must not be read"}

    agent = await runs_kit.create_agent(service, scripted_model)
    # Input preparation must authorize its URL before making any HTTP or Model request.
    configuration = {
        "allowed_hosts": [urlsplit(scripted_model.url).hostname],
        "private_network_access": "allow_local",
    }
    async with listen(app) as url:
        message = runs_kit.message(agent, "start", options={"configuration": configuration})
        denied_url = url.replace("127.0.0.1", "localhost")
        message["input"] = {"content": [{"type": "url", "url": f"{denied_url}/input"}]}
        response = await service.client.post(f"{service.api}/threads", json=message, headers=runs_kit.fresh_key())
        assert response.status_code == 201, response.text
        await (await runs_kit.attempt(service))
        run = await runs_kit.get_run(service, response.json()["run"]["id"])
    assert run["status"] == "failed", run
    assert run["failure"]["code"] == "invalid_argument"
    assert called == []


async def test_private_network_access_precedence_and_session_clear(service, scripted_model, runs_kit):
    agent = await runs_kit.create_agent(service, scripted_model, private_network_access="allow_local")
    created = await service.client.post(f"{service.api}/sessions", json={"private_network_access": "deny"})
    assert created.status_code == 201, created.text
    owner = created.json()

    async def start(**fields):
        receipt = await runs_kit.start_thread(service, agent, "admit", session_id=owner["id"], **fields)
        return receipt["run"]["options"]["configuration"]

    assert (await start(options={"configuration": {"allowed_hosts": ["127.0.0.1"]}})) == {
        "allowed_hosts": ["127.0.0.1"],
        "extensions": {},
    }
    assert (await start(options={"configuration": {"private_network_access": "allow_local"}}))[
        "private_network_access"
    ] == "allow_local"
    path = f"{service.api}/sessions/{owner['id']}"
    current = await service.client.get(path)
    patch = await service.client.patch(path, json={"title": "Keep override"}, headers=runs_kit.if_match(current.json()))
    assert patch.status_code == 200 and patch.json()["private_network_access"] == "deny", patch.text
    clear = await service.client.patch(
        path, json={"private_network_access": None}, headers=runs_kit.if_match(patch.json())
    )
    assert clear.status_code == 200 and clear.json().get("private_network_access") is None, clear.text
    assert (await start())["private_network_access"] == "allow_local"
    assert (await start(options={"configuration": {}}))["private_network_access"] == "allow_local"


@pytest.mark.parametrize("requested", [None, "deny"])
async def test_host_allowlist_inherits_deployment_network_policy_unless_explicitly_denied(
    service, scripted_model, runs_kit, requested
):
    await runs_kit.pause_sweeps(service)
    agent = await runs_kit.create_agent(service, scripted_model)
    hosts = {"allowed_hosts": ["127.0.0.1"], "extensions": {"example.filter": {"enabled": True}}}
    configuration = hosts if requested is None else {**hosts, "private_network_access": requested}
    scripted_model.say("Connected")
    receipt = await runs_kit.start_thread(service, agent, "admit", options={"configuration": configuration})
    assert receipt["entry"]["options"]["configuration"] == configuration
    expected = {**hosts, "private_network_access": "allow_local"} if requested is None else hosts
    assert receipt["run"]["options"]["configuration"] == expected
    await (await runs_kit.attempt(service))
    run = await runs_kit.get_run(service, receipt["run"]["id"])
    assert run["options"]["configuration"] == expected
    if requested is None:
        assert run["status"] == "completed", run
        assert not scripted_model.requests.empty()
    else:
        assert run["status"] == "failed", run
        assert scripted_model.requests.empty()


async def test_operator_ceiling_rejects_new_admissions_and_tightens_old_snapshots(
    serve, settings, scripted_model, runs_kit
):
    from a13n_harness import RunConfiguration
    from a13n_harness.providers.ssrf import PrivateNetworkError
    from a13n_service.infra.outbound import open_http

    providers = settings.providers.model_copy(update={"private_network_access": "deny"})
    async with serve(settings=settings.model_copy(update={"providers": providers})) as service:
        agent = await runs_kit.create_agent(service, scripted_model, private_network_access="allow_local")
        for options in ({}, {"configuration": {}}, {"configuration": {"private_network_access": "allow_local"}}):
            response = await service.client.post(
                f"{service.api}/threads",
                json=runs_kit.message(agent, "admit", options=options),
                headers=runs_kit.fresh_key(),
            )
            assert response.status_code == 201, response.text
            receipt = response.json()
            assert receipt["run"] is None and receipt["entry"]["status"] == "failed"
            assert receipt["entry"]["failure"] == {
                "code": "invalid_argument",
                "message": "The Service operator does not allow Runs to connect directly to private networks.",
            }
        await runs_kit.start_thread(
            service, agent, "restrict", options={"configuration": {"private_network_access": "deny"}}
        )

    snapshot = RunConfiguration(private_network_access="allow_local")
    policy = providers.endpoint_policy.for_run(snapshot)
    async with open_http(policy, timeout=2, max_bytes=256) as client:
        with pytest.raises(PrivateNetworkError):
            await client.get(scripted_model.url)
    assert snapshot.private_network_access == "allow_local"
    assert policy.configuration.private_network_access == "deny"


def test_schedule_configuration_keeps_legacy_digest_when_network_policy_is_omitted():
    from a13n_service.runs.schedules.schemas import ScheduleCreate
    from a13n_service.runs.schedules.service import request_digest

    def body(configuration):
        return ScheduleCreate.model_validate(
            {
                "name": "Example",
                "schedule": {"expression": "0 * * * *", "timezone": "UTC"},
                "invocation": {
                    "agent_id": "agt_000000000000000000000000",
                    "agent_revision_id": None,
                    "payload": {"content": [{"type": "text", "text": "hi"}]},
                    "options": {"configuration": configuration},
                },
            }
        ).model_dump(mode="json")

    default = body({})
    assert default["invocation"]["options"]["configuration"] == {"allowed_hosts": None, "extensions": {}}
    baseline = request_digest("schedule.create", "workspace", default)
    assert request_digest("schedule.create", "workspace", body({"private_network_access": None})) == baseline
    assert request_digest("schedule.create", "workspace", body({"private_network_access": "deny"})) != baseline
    assert request_digest("schedule.create", "workspace", body({"private_network_access": "allow_local"})) != baseline
