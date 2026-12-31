"""Models: keys, creation and updates, the provider of their workspace, resolution and execution."""

import asyncio
from decimal import Decimal

import pytest
from a13n_harness import builder as harness_builder
from a13n_harness.pricing import ModelPricingEntry, PricingCatalog
from a13n_service.infra.db import short_session, transaction
from a13n_service.infra.errors import ServiceError
from a13n_service.infra.ids import new_object_id
from a13n_service.resources.agents.routes import router as agents_router
from a13n_service.resources.models import pricing as model_pricing
from a13n_service.resources.models.routes import router as models_router
from a13n_service.resources.models.runtime import open_model
from a13n_service.resources.models.schemas import ModelConfig, ModelCreate, ModelUpdate
from a13n_service.resources.models.service import create_model, resolve_model, update_model
from a13n_service.resources.models.tables import ModelRow
from a13n_service.resources.providers.routes import router as providers_router
from a13n_service.runs.tables import UsageRecordRow
from a13n_service.tenancy.authorize import BUILT_IN_ROLES, ExecutionAuthority, Grant, Principal, WorkspaceScope
from a13n_service.tenancy.tables import WorkspaceRow
from pydantic_ai.models.openai import OpenAIResponsesModel
from sqlalchemy import select

from .conftest import ScriptedModel, domain_http, listening

pytestmark = pytest.mark.anyio


@pytest.fixture
async def model_http(runtime):
    async with domain_http(runtime, models_router, providers_router, agents_router) as service:
        yield service


SECRET = "sk-model-secret"


def etag(resource: dict) -> str:
    """A provider's ETag names its ID, a model's its key."""
    return f'"{resource["id"] if "id" in resource else resource["key"]}:{resource["version"]}"'


async def post(service, path: str, body: dict, status: int = 201, workspace_id: str | None = None) -> dict:  # type: ignore[no-untyped-def]
    """`workspace_id` names another workspace than the session's own."""
    headers = {"x-workspace-id": workspace_id} if workspace_id else {}
    response = await service.client.post(service.api + path, json=body, headers=headers)
    assert response.status_code == status, response.text
    return response.json()


async def provider(service, workspace_id: str | None = None, **changes: object) -> dict:  # type: ignore[no-untyped-def]
    body = {"type": "openai", "name": "OpenAI", "credential": {"api_key": SECRET}}
    return await post(service, "/model-providers", {**body, **changes}, workspace_id=workspace_id)


def manual(provider_id: str, key: str, **config: object) -> dict:
    return {
        "provider_id": provider_id,
        "key": key,
        "name": key,
        "config": {"model_name": key, "model_api": "openai.chat_completions", **config},
    }


def price(model: str, provider: str = "openai", input_mtok: str = "5") -> dict:
    prices = [{"price_key": "input_mtok", "price": input_mtok}, {"price_key": "output_mtok", "price": "30"}]
    return {
        "provider": provider,
        "model": model,
        "rules": [{"rule_id": "standard", "prices": prices}],
        "source": "models.dev",
        "source_revision": "2026-05-01",
    }


async def add_workspace(service) -> str:  # type: ignore[no-untyped-def]
    workspace_id = new_object_id("ws")
    async with transaction(service.runtime.storage) as session:
        session.add(WorkspaceRow(id=workspace_id, organization_id=service.tenant.organization_id, name="Second"))
    return workspace_id


def admin(service) -> Principal:  # type: ignore[no-untyped-def]
    return Principal(
        service.tenant.principal_id, "user", (Grant(service.tenant.organization_id, None, BUILT_IN_ROLES["admin"]),)
    )


async def test_models_are_created_with_their_configuration_and_the_catalog_model_they_started_from(model_http) -> None:  # type: ignore[no-untyped-def]
    service = model_http
    account = await provider(service)
    body = {
        **manual(account["id"], "gpt-5-5", model_name="gpt-5.5", characteristics={"context_window_tokens": 1050000}),
        "pricing": {**price("gpt-5.5"), "context_window_tokens": 1_050_000},
        "catalog_ref": {"provider": "openai", "model": "gpt-5.5"},
    }
    created = await post(service, "/models", body)
    assert created["workspace_id"] == service.tenant.workspace_id and "id" not in created
    assert created["config"]["model_name"] == "gpt-5.5"
    assert created["config"]["characteristics"]["context_window_tokens"] == 1050000
    assert created["pricing"]["model"] == "gpt-5.5"
    assert created["pricing"]["context_window_tokens"] == 1_050_000
    assert "context_window" not in created["pricing"]
    assert created["catalog_ref"] == {"provider": "openai", "model": "gpt-5.5"}

    # The reference is provenance, checked for shape only: the catalog may list the model no more, or never have.
    unlisted = {**body, "key": "gateway", "catalog_ref": {"provider": "openrouter", "model": "vendor/unlisted"}}
    gateway = await post(service, "/models", unlisted)
    assert gateway["catalog_ref"] == unlisted["catalog_ref"]
    await post(
        service, "/models", {**body, "key": "bad-ref", "catalog_ref": {"provider": "Open AI", "model": "x"}}, 400
    )
    await post(service, "/models", {**body, "key": "catalog-key", "catalog_key": "openai:gpt-5.5"}, status=400)
    await post(service, "/models", {key: value for key, value in body.items() if key != "config"}, status=400)

    plain = await post(service, "/models", manual(account["id"], "custom"))
    assert plain["pricing"] is None and plain["catalog_ref"] is None
    unsupported = await post(
        service, "/models", manual(account["id"], "messages", model_api="anthropic.messages"), status=400
    )
    assert unsupported["error"]["details"]["fields"][0]["field"] == "config.model_api"

    listed = (await service.client.get(f"{service.api}/models")).json()
    assert [item["key"] for item in listed["items"]] == ["custom", "gateway", "gpt-5-5"]


async def test_a_model_key_defaults_to_its_provider_type_and_upstream_name(model_http) -> None:  # type: ignore[no-untyped-def]
    account = await provider(model_http)
    config = {"model_name": "anthropic/Claude Opus_5.1", "model_api": "openai.chat_completions"}
    keyless = {"provider_id": account["id"], "name": "Opus", "config": config}
    # Every run of characters a key cannot hold becomes `-`; dots stay.
    defaulted = await post(model_http, "/models", keyless)
    assert defaulted["key"] == "openai-anthropic-claude-opus-5.1"
    assert (await post(model_http, "/models", {**keyless, "key": "opus.fast"}))["key"] == "opus.fast"
    duplicate = await post(model_http, "/models", keyless, status=409)
    assert duplicate["error"]["code"] == "already_exists"
    for key in ("Opus", "opus_fast", "-opus", "x" * 129):
        await post(model_http, "/models", {**keyless, "key": key}, status=400)

    key = defaulted["key"]
    item = f"{model_http.api}/models/{key}"
    read = await model_http.client.get(item)
    assert read.status_code == 200 and read.headers["etag"] == etag(defaulted) == f'"{key}:1"'
    stale = await model_http.client.patch(item, json={"name": "Claude"}, headers={"if-match": f'"{key}:0"'})
    assert stale.status_code == 412
    renamed = await model_http.client.patch(item, json={"name": "Claude"}, headers={"if-match": etag(defaulted)})
    assert renamed.status_code == 200 and renamed.headers["etag"] == f'"{key}:2"', renamed.text
    # The key is immutable.
    rekeyed = await model_http.client.patch(item, json={"key": "opus"}, headers={"if-match": renamed.headers["etag"]})
    assert rekeyed.status_code == 400
    assert (await model_http.client.get(f"{model_http.api}/models/opus")).status_code == 404


async def test_model_lists_page_through_keys_of_every_valid_length(model_http) -> None:  # type: ignore[no-untyped-def]
    account = await provider(model_http)
    keys = ["a" * 128, "b" * 128, "c"]
    for key in keys:
        await post(model_http, "/models", manual(account["id"], key))
    listed, cursor = [], None
    while True:
        params = {"limit": 1, **({"cursor": cursor} if cursor else {})}
        page = await model_http.client.get(f"{model_http.api}/models", params=params)
        assert page.status_code == 200, page.text
        listed += [item["key"] for item in page.json()["items"]]
        if not (cursor := page.json()["next_cursor"]):
            break
    assert listed == keys


async def test_a_model_is_served_by_a_provider_of_its_workspace(model_http) -> None:  # type: ignore[no-untyped-def]
    first, second = model_http.tenant.workspace_id, await add_workspace(model_http)
    own = await provider(model_http)
    elsewhere = await provider(model_http, second)
    hidden = await post(model_http, "/models", manual(elsewhere["id"], "model"), status=404)
    assert hidden["error"]["details"] == {"kind": "model_provider", "id": elsewhere["id"]}
    await post(model_http, "/models", manual(own["id"], "model"))
    # Keys are unique per workspace only, and a key names the model of the request's workspace.
    assert (await post(model_http, "/models", manual(elsewhere["id"], "model"), workspace_id=second))["key"] == "model"
    item, in_second = f"{model_http.api}/models/model", {"x-workspace-id": second}
    theirs = await model_http.client.get(item, headers=in_second)
    assert theirs.json()["provider_id"] == elsewhere["id"]
    renamed = await model_http.client.patch(
        item, json={"name": "Theirs"}, headers={"if-match": theirs.headers["etag"], **in_second}
    )
    assert renamed.status_code == 200, renamed.text
    mine = (await model_http.client.get(item)).json()
    assert (mine["provider_id"], mine["name"]) == (own["id"], "model")

    disabled = await provider(model_http, name="Disabled")
    patched = await model_http.client.patch(
        f"{model_http.api}/model-providers/{disabled['id']}",
        json={"enabled": False},
        headers={"if-match": etag(disabled)},
    )
    assert patched.status_code == 200, patched.text
    refused = await post(model_http, "/models", manual(disabled["id"], "paused"), status=422)
    assert refused["error"]["details"] == {"kind": "model_provider", "id": disabled["id"]}

    # A model spends its provider's credential, so only the workspace's writers configure one.
    storage, organization_id, registry = (
        model_http.runtime.storage,
        model_http.tenant.organization_id,
        model_http.runtime.registry,
    )

    def member(role: str) -> Principal:
        return Principal(model_http.tenant.principal_id, "user", (Grant(organization_id, first, BUILT_IN_ROLES[role]),))

    body = ModelCreate.model_validate(manual(own["id"], "built"))
    with pytest.raises(ServiceError, match="cannot perform"):
        await create_model(storage, member("runner"), first, body, registry=registry)
    built = await create_model(storage, member("builder"), first, body, registry=registry)
    assert built.workspace_id == first
    config = ModelConfig.model_validate({**built.config.model_dump(), "max_tokens": 1024})
    with pytest.raises(ServiceError, match="cannot perform"):
        await update_model(
            storage,
            member("runner"),
            first,
            "built",
            ModelUpdate(config=config),
            if_match=f'"built:{built.version}"',
            registry=registry,
        )
    updated = await update_model(
        storage,
        member("builder"),
        first,
        "built",
        ModelUpdate(config=config),
        if_match=f'"built:{built.version}"',
        registry=registry,
    )
    assert updated.config.max_tokens == 1024


async def test_models_resolve_for_execution_only_while_enabled_and_in_scope(model_http) -> None:  # type: ignore[no-untyped-def]
    organization_id, workspace_id = model_http.tenant.organization_id, model_http.tenant.workspace_id
    scope = WorkspaceScope(organization_id, workspace_id)
    account = await provider(model_http)
    model = await post(model_http, "/models", manual(account["id"], "gpt", max_tokens=1024))
    item = f"{model_http.api}/models/gpt"

    assert (await model_http.client.patch(item, json={"enabled": False})).status_code == 428
    disabled = await model_http.client.patch(
        item, json={"enabled": False, "name": "Paused"}, headers={"if-match": etag(model)}
    )
    assert disabled.status_code == 200, disabled.text
    assert disabled.json()["enabled"] is False and disabled.json()["name"] == "Paused"
    storage, actor = model_http.runtime.storage, admin(model_http)
    async with short_session(storage) as session:
        with pytest.raises(ServiceError) as refused:
            await resolve_model(session, actor, scope, "gpt")
    assert refused.value.code == "disabled"

    enabled = await model_http.client.patch(
        item, json={"enabled": True}, headers={"if-match": disabled.headers["etag"]}
    )
    assert enabled.status_code == 200, enabled.text
    async with short_session(storage) as session:
        resolved = await resolve_model(session, actor, scope, "gpt")
    assert resolved.key == "gpt" and resolved.config.max_tokens == 1024 and resolved.provider.id == account["id"]
    assert resolved.provider.reveal_credential(model_http.runtime.keys) == {"api_key": SECRET}
    assert SECRET not in repr(resolved)

    # Execution authority narrows what the run's principal may use.
    reader = ExecutionAuthority(
        principal_id=actor.id, organization_id=organization_id, workspace_id=workspace_id, verbs=frozenset({"read"})
    )
    elsewhere = await add_workspace(model_http)
    await post(
        model_http, "/models", manual((await provider(model_http, elsewhere))["id"], "confined"), workspace_id=elsewhere
    )
    async with short_session(storage) as session:
        with pytest.raises(ServiceError, match="delegation"):
            await resolve_model(session, actor, scope, "gpt", authority=reader)
        with pytest.raises(ServiceError) as hidden:
            await resolve_model(session, actor, scope, "confined")
    assert hidden.value.code == "not_found"

    provider_item = f"{model_http.api}/model-providers/{account['id']}"
    current = (await model_http.client.get(provider_item)).headers["etag"]
    response = await model_http.client.patch(provider_item, json={"enabled": False}, headers={"if-match": current})
    assert response.status_code == 200, response.text
    async with short_session(storage) as session:
        with pytest.raises(ServiceError) as refused:
            await resolve_model(session, actor, scope, "gpt")
    assert refused.value.details == {"kind": "model_provider", "id": account["id"]}


async def test_model_updates_validate_the_api_and_replace_pricing_and_catalog_ref(model_http) -> None:  # type: ignore[no-untyped-def]
    account = await provider(model_http)
    body = {
        **manual(account["id"], "gpt", model_name="gpt-5.5", model_api="openai.responses"),
        "pricing": price("gpt-5.5"),
        "catalog_ref": {"provider": "openai", "model": "gpt-5.5"},
    }
    model = await post(model_http, "/models", body)
    item = f"{model_http.api}/models/gpt"
    config = {**model["config"], "model_api": "anthropic.messages"}
    refused = await model_http.client.patch(item, json={"config": config}, headers={"if-match": etag(model)})
    assert refused.status_code == 400 and refused.json()["error"]["details"]["fields"][0]["field"] == "config.model_api"

    config["model_api"] = "openai.chat_completions"
    updated = await model_http.client.patch(
        item, json={"config": config, "pricing_mode": "none", "pricing": None}, headers={"if-match": etag(model)}
    )
    assert updated.status_code == 200, updated.text
    assert updated.json()["config"]["model_api"] == "openai.chat_completions" and updated.json()["pricing"] is None
    assert updated.json()["catalog_ref"] == body["catalog_ref"] and updated.json()["version"] == model["version"] + 1

    compatible = {"provider": "deepseek", "model": "deepseek-v4-pro"}
    replaced = await model_http.client.patch(
        item, json={"catalog_ref": compatible}, headers={"if-match": updated.headers["etag"]}
    )
    assert replaced.status_code == 200 and replaced.json()["catalog_ref"] == compatible
    removed = await model_http.client.patch(
        item, json={"catalog_ref": None}, headers={"if-match": replaced.headers["etag"]}
    )
    assert removed.status_code == 200 and removed.json()["catalog_ref"] is None


async def test_models_carry_a_description_and_may_start_disabled(model_http) -> None:  # type: ignore[no-untyped-def]
    account = await provider(model_http)
    body = {**manual(account["id"], "draft"), "description": "Staged rollout", "enabled": False}
    model = await post(model_http, "/models", body)
    assert (model["description"], model["enabled"]) == ("Staged rollout", False)
    # Created disabled, it is never usable by runs before it is reviewed and enabled.
    scope = WorkspaceScope(model_http.tenant.organization_id, model_http.tenant.workspace_id)
    async with short_session(model_http.runtime.storage) as session:
        with pytest.raises(ServiceError) as refused:
            await resolve_model(session, admin(model_http), scope, "draft")
    assert refused.value.code == "disabled"

    item = f"{model_http.api}/models/draft"
    described = await model_http.client.patch(item, json={"description": "Ready"}, headers={"if-match": etag(model)})
    assert described.status_code == 200 and described.json()["description"] == "Ready"
    too_long = await model_http.client.patch(
        item, json={"description": "x" * 2049}, headers={"if-match": described.headers["etag"]}
    )
    assert too_long.status_code == 400
    assert (await post(model_http, "/models", manual(account["id"], "plain")))["description"] == ""


async def test_move_requires_an_enabled_compatible_provider_in_the_same_workspace(model_http):
    current = await provider(model_http)
    model = await post(model_http, "/models", manual(current["id"], "move"))
    elsewhere = await provider(model_http, await add_workspace(model_http))
    incompatible = await provider(model_http, type="anthropic")
    disabled = await provider(model_http, name="Disabled")
    disabled_item = f"{model_http.api}/model-providers/{disabled['id']}"
    paused = await model_http.client.patch(disabled_item, json={"enabled": False}, headers={"if-match": etag(disabled)})
    assert paused.status_code == 200, paused.text

    item = f"{model_http.api}/models/move"
    for target, status, code in (
        (elsewhere, 404, "not_found"),
        (disabled, 422, "disabled"),
        (incompatible, 400, "invalid_argument"),
    ):
        refused = await model_http.client.patch(
            item, json={"provider_id": target["id"]}, headers={"if-match": etag(model)}
        )
        assert refused.status_code == status, refused.text
        assert refused.json()["error"]["code"] == code
    unchanged = await model_http.client.get(item)
    assert unchanged.headers["etag"] == etag(model)
    assert unchanged.json()["provider_id"] == current["id"]


async def test_model_provider_move_affects_the_next_attempt_without_retargeting_an_in_flight_attempt(
    executing, scripted_model, runs_kit
):
    old = await provider(executing, name="Original", config={"base_url": scripted_model.url})
    model = await post(executing, "/models", {**manual(old["id"], "move"), "pricing": price("move")})
    agent = await runs_kit.add_agent(executing, "provider move", model["key"])
    replacement = ScriptedModel()
    async with listening(replacement.app) as url:
        new = await provider(executing, name="Replacement", config={"base_url": f"{url}/v1"})
        gate = asyncio.Event()
        scripted_model.say("Original endpoint", gate=gate)
        first = (await runs_kit.start_thread(executing, agent, "Before move"))["run"]["id"]
        try:
            await scripted_model.request()
            item = f"{executing.api}/models/{model['key']}"
            moved = await executing.client.patch(
                item, json={"provider_id": new["id"]}, headers={"if-match": etag(model)}
            )
            assert moved.status_code == 200, moved.text
            updated = moved.json()
            assert (updated["key"], updated["provider_id"]) == (model["key"], new["id"])
            assert moved.headers["etag"] == etag(updated) != etag(model)
            assert updated["config"] == model["config"] and updated["pricing"] == model["pricing"]
            deleted = await executing.client.delete(
                f"{executing.api}/model-providers/{old['id']}", headers={"if-match": etag(old)}
            )
            assert deleted.status_code == 204, deleted.text
        finally:
            gate.set()
        sealed = await runs_kit.sealed(executing, first)
        assert (sealed["status"], sealed["output"]) == ("completed", "Original endpoint"), sealed
        replacement.say("Replacement endpoint")
        second = (await runs_kit.start_thread(executing, agent, "After move"))["run"]["id"]
        sealed = await runs_kit.sealed(executing, second)
        assert (sealed["status"], sealed["output"]) == ("completed", "Replacement endpoint"), sealed


async def test_calls_are_attributed_to_the_model_they_select_whatever_upstream_model_answers(
    executing, scripted_model, runs_kit
) -> None:  # type: ignore[no-untyped-def]
    """A parent and its inline child call the same upstream model through two provider accounts, and the endpoint
    answers under another model name, as a dated snapshot would. Each call is admitted, attributed and priced as
    the model that selected it; the record keeps the reported name as information."""
    endpoint = {"config": {"base_url": scripted_model.url}, "credential": {"api_key": "sk-scripted"}}
    for key, input_mtok in (("parent", "5"), ("child", "10")):
        account = await provider(executing, name=key, **endpoint)
        await post(
            executing,
            "/models",
            {
                **manual(account["id"], key, model_name="gpt-5.4"),
                "pricing": price("gpt-5.4", input_mtok=input_mtok),
            },
        )
    child = await runs_kit.add_agent(executing, "child", "child", instructions="Role: child")
    parent = await runs_kit.add_agent(
        executing,
        "parent",
        "parent",
        instructions="Role: parent",
        subagents={"mode": "inline", "named": {"helper": {"agent_id": child["id"], "description": "Computes answers"}}},
    )
    scripted_model.call("delegate", {"subagent": "helper", "prompt": "compute"}, call_id="call_d", to="parent")
    scripted_model.say("42", to="child")
    scripted_model.say("The helper said 42", to="parent")
    run = await runs_kit.sealed(executing, (await runs_kit.start_thread(executing, parent, "ask"))["run"]["id"])
    assert run["status"] == "completed" and run["output"] == "The helper said 42", run

    usage = await executing.client.get(f"{executing.api}/usage", params={"run_id": run["id"]})
    used = {item["model"]: (item["requests"], Decimal(str(item["cost"]))) for item in usage.json()["models"]}
    # 12 input and 5 output tokens per call, at 5 (parent) or 10 (child) and 30 USD per million.
    assert used == {"parent": (2, Decimal("0.00042")), "child": (1, Decimal("0.00027"))}
    async with transaction(executing.runtime.storage) as session:
        records = (
            await session.scalars(
                select(UsageRecordRow).where(
                    UsageRecordRow.run_id == run["id"], UsageRecordRow.record["kind"].astext == "model"
                )
            )
        ).all()
    assert {record.record["model_name"] for record in records} == {"scripted"}


async def test_a_tool_review_is_a_call_of_the_reviewer_model(skill_executing, scripted_model, runs_kit, monkeypatch):
    """The reviewer's request spends the reviewer model's credential: it is recorded, attributed and priced as that
    model, like the agent's own requests."""
    executing = skill_executing
    endpoint = {"config": {"base_url": scripted_model.url}, "credential": {"api_key": "sk-scripted"}}
    for key in ("agent", "reviewer"):
        account = await provider(executing, name=key, **endpoint)
        override = {"pricing": price("gpt-5.4", input_mtok="10")} if key == "reviewer" else {}
        await post(executing, "/models", {**manual(account["id"], key, model_name="gpt-5.4"), **override})
    revision, input_rate, snapshots = "r1", "5", []

    def capture():
        snapshots.append(revision)
        rate = ModelPricingEntry.model_validate(
            {**price("gpt-5.4", input_mtok=input_rate), "source_revision": revision}
        )
        return PricingCatalog({rate.key: rate})

    monkeypatch.setattr(model_pricing, "get_current_pricing_catalog", capture)
    monkeypatch.setattr(harness_builder, "get_current_pricing_catalog", capture)
    agent = await runs_kit.add_agent(
        executing,
        "reviewed",
        "agent",
        instructions="Role: agent",
        builtin_skills=["platform-operations"],
        toolsets={"files": {"tools": {"view": {"permission": "review"}}}, "shell": {"enabled": False}},
        reviewer={"model": "reviewer"},
    )
    gate = asyncio.Event()
    runs_kit.lookup(scripted_model, call_id="call_find", to="Role: agent", gate=gate)
    scripted_model.call("submit_tool_review", {"risk": "low"}, call_id="call_review", to="submit_tool_review")
    scripted_model.say("Found them", to="Role: agent")
    first = await runs_kit.start_thread(executing, agent, "find models")
    await scripted_model.request()
    assert snapshots == ["r1"]
    revision, input_rate = "r2", "20"
    gate.set()
    run = await runs_kit.sealed(executing, first["run"]["id"])
    assert run["status"] == "completed" and run["output"] == "Found them", run

    usage = await executing.client.get(f"{executing.api}/usage", params={"run_id": run["id"]})
    used = {item["model"]: (item["requests"], Decimal(str(item["cost"]))) for item in usage.json()["models"]}
    # 12 input and 5 output tokens per call, at 5 (agent) or 10 (reviewer) and 30 USD per million.
    assert used == {"agent": (2, Decimal("0.00042")), "reviewer": (1, Decimal("0.00027"))}
    async with transaction(executing.runtime.storage) as session:
        records = (
            await session.scalars(
                select(UsageRecordRow).where(
                    UsageRecordRow.run_id == run["id"], UsageRecordRow.record["kind"].astext == "model"
                )
            )
        ).all()
        reviewer = await session.scalar(select(ModelRow.id).where(ModelRow.key == "reviewer"))
    [review] = [record for record in records if record.record["source"] == "tool.review"]
    assert (review.record["kind"], review.model_id) == ("model", reviewer)
    assert review.record["tool_call_id"] == "call_find"
    assert review.record["cost_source"] == "custom"
    assert {r.record["cost_source"] for r in records if r is not review} == {"catalog"}
    assert {r.price_snapshot["source_revision"] for r in records if r is not review} == {"r1"}

    scripted_model.say("New attempt", to="Role: agent")
    second = await runs_kit.start_thread(executing, agent, "another request")
    assert (await runs_kit.sealed(executing, second["run"]["id"]))["status"] == "completed"
    assert snapshots == ["r1", "r2"]
    async with short_session(executing.runtime.storage) as session:
        [new] = (
            await session.scalars(
                select(UsageRecordRow).where(
                    UsageRecordRow.run_id == second["run"]["id"],
                    UsageRecordRow.record["kind"].astext == "model",
                )
            )
        ).all()
    assert new.record["cost_source"] == "catalog" and new.price_snapshot["source_revision"] == "r2"
    historical = await executing.client.get(f"{executing.api}/usage", params={"run_id": run["id"]})
    assert historical.json()["models"] == usage.json()["models"]


async def test_a_compaction_is_a_call_of_the_agent_model(skill_executing, scripted_model, runs_kit) -> None:  # type: ignore[no-untyped-def]
    """Compaction asks the agent's own model for a summary: that call is admitted, attributed and priced as the
    agent's model, like the requests it summarizes."""
    executing = skill_executing
    endpoint = {"config": {"base_url": scripted_model.url}, "credential": {"api_key": "sk-scripted"}}
    account = await provider(executing, name="compacting", **endpoint)
    await post(
        executing,
        "/models",
        {**manual(account["id"], "compacting", model_name="gpt-5.4"), "pricing": price("gpt-5.4")},
    )
    # The 17 tokens of the first answer pass half of a 20-token window, so the next request compacts first.
    characteristics = {"context_window_tokens": 20, "compact_threshold": 0.5}
    agent = await runs_kit.add_agent(
        executing,
        "compacting",
        "compacting",
        model_characteristics=characteristics,
        **runs_kit.LOOKUP,
    )
    runs_kit.lookup(scripted_model, call_id="call_find")
    scripted_model.say("Found models so far.", to="compact continuation summary")
    scripted_model.say("Done")
    run = await runs_kit.sealed(executing, (await runs_kit.start_thread(executing, agent, "find models"))["run"]["id"])
    assert run["status"] == "completed" and run["output"] == "Done", run

    usage = await executing.client.get(f"{executing.api}/usage", params={"run_id": run["id"]})
    [used] = usage.json()["models"]
    # Three calls, the compaction included, of 12 input and 5 output tokens at 5 and 30 USD per million.
    assert (used["model"], used["requests"], Decimal(str(used["cost"]))) == ("compacting", 3, Decimal("0.00063"))


async def test_a_model_price_applies_to_its_own_calls_whatever_the_entry_names(
    executing, scripted_model, runs_kit
) -> None:  # type: ignore[no-untyped-def]
    """Execution prices each call by the model it selected; the entry's provider and model record only where the
    prices came from. Both models call the scripted endpoint: a compatible catalog pick under an `openai`
    provider, and a `moonshot` provider."""
    for type_, key, source in (
        ("openai", "compatible", price("MiniMax-M3", provider="minimax")),
        ("moonshot", "kimi", price("kimi-k3", provider="moonshot")),
    ):
        endpoint = {"config": {"base_url": scripted_model.url}, "credential": {"api_key": "sk-scripted"}}
        created = await provider(executing, type=type_, name=key, **endpoint)
        model = await post(
            executing, "/models", {**manual(created["id"], key, model_name="scripted"), "pricing": source}
        )
        assert (model["pricing"]["provider"], model["pricing"]["model"]) == (source["provider"], source["model"])
        agent = await runs_kit.add_agent(executing, key, key)
        scripted_model.say("Done")
        run = await runs_kit.sealed(executing, (await runs_kit.start_thread(executing, agent, "hi"))["run"]["id"])
        assert run["status"] == "completed", run
        usage = await executing.client.get(f"{executing.api}/usage", params={"run_id": run["id"]})
        [used] = usage.json()["models"]
        # 12 input and 5 output tokens at 5 and 30 USD per million.
        assert (used["model"], Decimal(str(used["cost"]))) == (key, Decimal("0.00021"))


async def test_unused_media_and_cache_prices_reach_saved_run_spend(executing, scripted_model, runs_kit) -> None:  # type: ignore[no-untyped-def]
    source = price("gemini-test", provider="google-vertex")
    source["rules"][0]["prices"].extend(
        {"price_key": key, "price": "1"}
        for key in ("cache_read_mtok", "input_audio_mtok", "input_image_mtok", "input_video_mtok")
    )
    account = await provider(executing, config={"base_url": scripted_model.url}, credential={"api_key": "sk-scripted"})
    await post(executing, "/models", {**manual(account["id"], "multimodal"), "pricing": source})
    agent = await runs_kit.add_agent(executing, "priced", "multimodal")
    scripted_model.say("Done")
    run = await runs_kit.sealed(executing, (await runs_kit.start_thread(executing, agent, "hi"))["run"]["id"])
    assert run["status"] == "completed", run
    response = await executing.client.get(f"{executing.api}/usage", params={"run_id": run["id"]})
    assert response.status_code == 200
    [used] = response.json()["models"]
    assert (used["model"], Decimal(used["cost"])) == ("multimodal", Decimal("0.00021"))
    async with short_session(executing.runtime.storage) as session:
        [record] = (
            await session.scalars(
                select(UsageRecordRow).where(
                    UsageRecordRow.run_id == run["id"], UsageRecordRow.record["kind"].astext == "model"
                )
            )
        ).all()
        assert record.record["pricing_status"] == "applied"
        assert record.record["cost_source"] == "custom"
        assert {item["price_key"] for item in record.price_snapshot["rules"][0]["prices"]} == {
            item["price_key"] for item in source["rules"][0]["prices"]
        }


async def test_open_model_builds_the_native_model_with_the_revealed_secrets(model_http) -> None:  # type: ignore[no-untyped-def]
    runtime = model_http.runtime
    # Building makes no request; a loopback endpoint keeps the endpoint policy independent of local DNS.
    account = await provider(
        model_http, config={"base_url": "http://127.0.0.1:9/v1"}, extra_headers={"x-gateway-key": "gw-secret"}
    )
    created = await post(
        model_http,
        "/models",
        manual(
            account["id"],
            "gpt",
            model_name="gpt-5.5",
            model_api="openai.responses",
            characteristics={"media_profile": {"supported_image_media_types": [], "supports_video_input": False}},
        ),
    )
    assert created["config"]["characteristics"]["media_profile"]["supported_image_media_types"] == []
    scope = WorkspaceScope(model_http.tenant.organization_id, model_http.tenant.workspace_id)
    async with short_session(runtime.storage) as session:
        resolved = await resolve_model(session, admin(model_http), scope, "gpt")
    async with open_model(
        resolved,
        registry=runtime.registry,
        keys=runtime.keys,
        policy=runtime.endpoint_policy,
        settings=runtime.settings.providers,
    ) as native:
        assert isinstance(native, OpenAIResponsesModel)
        assert native.model_name == "gpt-5.5"
        assert native.profile["supported_image_media_types"] == frozenset()
        assert native.profile["supports_video_input"] is False
        assert native.client.api_key == SECRET
        assert native.client.default_headers["x-gateway-key"] == "gw-secret"
        assert str(native.client.base_url) == "http://127.0.0.1:9/v1/"


async def test_agents_reference_models_through_model_resolution(model_http) -> None:  # type: ignore[no-untyped-def]
    service = model_http
    account = await provider(service)
    model = await post(service, "/models", manual(account["id"], "gpt"))
    agents = f"{service.api}/agents"
    created = await service.client.post(agents, json={"name": "Helper", "config": {"model": "gpt"}})
    assert created.status_code == 201, created.text

    # A model of another workspace is unknown here.
    elsewhere = await add_workspace(service)
    await post(service, "/models", manual((await provider(service, elsewhere))["id"], "other"), workspace_id=elsewhere)
    hidden = await service.client.post(agents, json={"name": "Hidden", "config": {"model": "other"}})
    assert hidden.status_code == 400 and hidden.json()["error"]["details"]["fields"][0]["field"] == "model", hidden.text
    assert hidden.json()["error"]["details"]["kind"] == "model"

    await service.client.patch(f"{service.api}/models/gpt", json={"enabled": False}, headers={"if-match": etag(model)})
    refused = await service.client.post(agents, json={"name": "Late", "config": {"model": "gpt"}})
    assert refused.status_code == 400 and refused.json()["error"]["details"]["kind"] == "model"


async def test_native_model_settings_roundtrip_and_api_validation(model_http) -> None:  # type: ignore[no-untyped-def]
    account = await provider(model_http)
    settings = {"thinking": "medium", "openai_store": False, "openai_reasoning_summary": "detailed", "max_tokens": 8192}
    created = await post(
        model_http, "/models", manual(account["id"], "reasoning", model_api="openai.responses", settings=settings)
    )
    path = f"{model_http.api}/models/{created['key']}"
    read = await model_http.client.get(path)
    assert read.json()["config"]["settings"] == settings
    renamed = await model_http.client.patch(path, json={"name": "Renamed"}, headers={"if-match": read.headers["etag"]})
    assert renamed.status_code == 200
    assert renamed.json()["config"]["settings"] == settings
    changed = await model_http.client.patch(
        path,
        json={"config": {**created["config"], "settings": {**settings, "openai_store": True}}},
        headers={"if-match": renamed.headers["etag"]},
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["config"]["settings"]["openai_store"] is True
    for rejected in (
        {"openai_store": "false"},
        {"typo": True},
        {"timeout": 10},
        {"openai_previous_response_id": "resp_other"},
        {"extra_body": {"store": True}},
        {"extra_headers": {"Authorization": "secret"}},
        {"extra_headers": {"X-Duplicate": "a", "x-duplicate": "b"}},
    ):
        await post(
            model_http,
            "/models",
            manual(account["id"], "invalid", model_api="openai.responses", settings=rejected),
            status=400,
        )
    switched = await model_http.client.patch(
        path,
        json={"config": {**changed.json()["config"], "model_api": "openai.chat_completions"}},
        headers={"if-match": changed.headers["etag"]},
    )
    assert switched.status_code == 400  # Responses summary does not silently survive an API change.


async def test_model_api_round_trips_shared_image_input_policy(model_http):
    account = await provider(model_http)
    policies = [
        None,
        {},
        {"support_gif": False, "max_images": 4, "max_image_bytes": 1234567, "image_retention_ratio": 0.75},
    ]
    for index, policy in enumerate(policies):
        name = f"images-{index}"
        created = await post(
            model_http, "/models", manual(account["id"], name, characteristics={"image_input": policy})
        )
        traits = created["config"]["characteristics"]
        if policy is None:
            assert traits["image_input"] is None
        elif policy == {}:
            assert "image_input" not in traits
        else:
            assert all(traits["image_input"][key] == value for key, value in policy.items())
            assert traits["image_input"]["split_large_images"] is True
        response = await model_http.client.get(f"{model_http.api}/models/{name}")
        assert response.status_code == 200
        assert response.json()["config"]["characteristics"] == traits
        response = await model_http.client.patch(
            f"{model_http.api}/models/{name}",
            headers={"If-Match": response.headers["ETag"]},
            json={"config": {**created["config"], "characteristics": {**traits, "image_input": None}}},
        )
        assert response.status_code == 200, response.text
        assert response.json()["config"]["characteristics"]["image_input"] is None


async def test_pricing_modes_and_legacy_http_fields(model_http):
    account = await provider(model_http)
    body = manual(account["id"], "pricing")
    catalog = await post(model_http, "/models", body)
    assert (catalog["pricing_mode"], catalog["pricing"]) == ("catalog", None)
    off = await post(model_http, "/models", {**body, "key": "off", "pricing": None})
    assert (off["pricing_mode"], off["pricing"]) == ("none", None)
    override = price("model", input_mtok="3")
    custom = await post(model_http, "/models", {**body, "key": "override", "pricing": override})
    assert custom["pricing_mode"] == "custom" and custom["pricing"]["model"] == "model"
    for invalid in (
        {"pricing_mode": None},
        {"pricing_mode": "custom"},
        {"pricing_mode": "custom", "pricing": None},
        {"pricing_mode": "catalog", "pricing": override},
        {"pricing_mode": "none", "pricing": override},
    ):
        await post(model_http, "/models", {**body, "key": "invalid", **invalid}, status=400)

    url = f"{model_http.api}/models/pricing"
    version = etag(catalog)

    async def patch(values, status=200):
        nonlocal version
        response = await model_http.client.patch(url, json=values, headers={"if-match": version})
        assert response.status_code == status, response.text
        if status == 200:
            version = response.headers["etag"]
        return response.json()

    await patch({"pricing_mode": "custom"}, status=400)
    configured = await patch({"pricing": override, "catalog_ref": {"provider": "other", "model": "missing"}})
    assert configured["pricing_mode"] == "custom"
    unchanged = await patch({"pricing_mode": "custom", "description": "edited"})
    assert unchanged["pricing"] == configured["pricing"]
    retained = await patch({"name": "renamed"})
    assert (retained["pricing_mode"], retained["pricing"]) == ("custom", configured["pricing"])
    copied = await post(model_http, "/models/pricing/duplicate", {"key": "copy"})
    assert {k: copied[k] for k in ("pricing_mode", "pricing", "catalog_ref")} == {
        k: retained[k] for k in ("pricing_mode", "pricing", "catalog_ref")
    }
    await patch({"pricing_mode": "custom", "pricing": None}, status=400)
    await patch({"pricing_mode": "none", "pricing": override}, status=400)
    switched = await patch({"pricing_mode": "catalog"})
    assert (switched["pricing_mode"], switched["pricing"]) == ("catalog", None)
    await patch({"pricing": None}, status=400)
    off = await patch({"pricing_mode": "none", "pricing": None})
    assert (off["pricing_mode"], off["pricing"]) == ("none", None)


async def test_pricing_reads_are_page_scoped_and_keep_model_etags_pure(model_http, monkeypatch):
    account = await provider(model_http)
    catalog_model = await post(
        model_http,
        "/models",
        {
            **manual(account["id"], "a", model_name="exact"),
            "enabled": False,
            "catalog_ref": {"provider": "other", "model": "something-else"},
        },
    )
    await post(model_http, "/models", manual(account["id"], "b", model_name="missing"))
    await post(model_http, "/models", {**manual(account["id"], "c"), "pricing": None})
    await post(model_http, "/models", {**manual(account["id"], "d"), "pricing": price("copied")})
    calls, revision = 0, "first"

    def lookup():
        nonlocal calls
        calls += 1
        exact = ModelPricingEntry.model_validate({**price("exact"), "provider": "openai", "source_revision": revision})
        return PricingCatalog({exact.key: exact})

    monkeypatch.setattr(model_pricing, "get_current_pricing_catalog", lookup)
    client, base = model_http.client, model_http.api
    detail = await client.get(f"{base}/models/a")
    page = (await client.get(f"{base}/models", params={"limit": 2})).json()
    assert calls == 0 and "pricing_status_by_key" not in page
    with_status = await client.get(f"{base}/models", params={"limit": 2, "include_pricing_status": True})
    assert calls == 1 and "etag" not in with_status.headers
    assert with_status.json() == {**page, "pricing_status_by_key": {"a": "priced", "b": "missing"}}
    second = await client.get(
        f"{base}/models", params={"limit": 2, "cursor": page["next_cursor"], "include_pricing_status": True}
    )
    assert calls == 2 and second.json()["pricing_status_by_key"] == {"c": "off", "d": "priced"}
    priced = await client.get(f"{base}/models/a/pricing")
    assert "etag" not in priced.headers and priced.json()["source"] == "catalog"
    assert priced.json()["effective_pricing"]["source_revision"] == "first"
    revision = "second"
    preview = await client.get(
        f"{base}/model-providers/{account['id']}/catalog-pricing",
        params={"model_name": "exact", "model_api": "openai.chat_completions"},
    )
    assert preview.status_code == 200 and "etag" not in preview.headers, preview.text
    assert preview.json()["effective_pricing"]["source_revision"] == "second"
    refreshed = await client.get(f"{base}/models/a/pricing")
    assert refreshed.json() == preview.json()
    assert (await client.get(f"{base}/models/b/pricing")).json() == {
        "status": "missing",
        "effective_pricing": None,
        "source": None,
    }
    assert (await client.get(f"{base}/models/c/pricing")).json()["status"] == "off"
    assert (await client.get(f"{base}/models/d/pricing")).json()["source"] == "custom"
    reread = await client.get(f"{base}/models/a")
    assert reread.json() == detail.json() == catalog_model
    assert reread.headers["etag"] == detail.headers["etag"] == etag(catalog_model)

    elsewhere = await provider(model_http, await add_workspace(model_http))
    hidden = await client.get(
        f"{base}/model-providers/{elsewhere['id']}/catalog-pricing", params={"model_name": "exact"}
    )
    assert hidden.status_code == 404


async def test_realtime_catalog_preview_accepts_matching_apis_without_claiming_a_rate(model_http, monkeypatch):
    account = await provider(model_http)
    model_name = "gpt-realtime-test"
    rate = ModelPricingEntry.model_validate(price(model_name))
    monkeypatch.setattr(model_pricing, "get_current_pricing_catalog", lambda: PricingCatalog({rate.key: rate}))
    client, base = model_http.client, model_http.api
    preview_url = f"{base}/model-providers/{account['id']}/catalog-pricing"
    ordinary = await client.get(preview_url, params={"model_name": model_name, "model_api": "openai.responses"})
    assert ordinary.status_code == 200 and ordinary.json()["status"] == "priced", ordinary.text

    missing = {"status": "missing", "effective_pricing": None, "source": None}
    for model_api in ("openai.realtime", "openai.live"):
        actual = await client.get(preview_url, params={"model_name": model_name, "model_api": model_api})
        assert actual.status_code == 200 and actual.json() == missing, actual.text
    mismatch = await client.get(preview_url, params={"model_name": model_name, "model_api": "google.realtime"})
    assert mismatch.status_code == 400, mismatch.text
    assert mismatch.json()["error"]["details"]["fields"][0]["field"] == "config.model_api"

    saved = await post(
        model_http, "/models", manual(account["id"], "live", model_name=model_name, model_api="openai.realtime")
    )
    assert saved["pricing_mode"] == "catalog"
    detail = await client.get(f"{base}/models/live/pricing")
    assert detail.status_code == 200 and detail.json() == missing, detail.text
    page = await client.get(f"{base}/models", params={"include_pricing_status": True})
    assert page.status_code == 200 and page.json()["pricing_status_by_key"] == {"live": "missing"}, page.text


async def test_model_patch_distinguishes_omission_and_null(model_http) -> None:
    account = await provider(model_http)
    body = {**manual(account["id"], "patch-model"), "description": "Keep this until cleared"}
    created = await post(model_http, "/models", body)
    item = f"{model_http.api}/models/{created['key']}"
    preserved = await model_http.client.patch(item, json={}, headers={"If-Match": etag(created)})
    assert preserved.status_code == 200 and preserved.json()["description"] == body["description"]
    refused = await model_http.client.patch(
        item, json={"enabled": None}, headers={"If-Match": preserved.headers["etag"]}
    )
    assert refused.status_code == 400
    assert refused.json()["error"]["code"] == "invalid_argument"
    assert [issue["field"] for issue in refused.json()["error"]["details"]["fields"]] == ["body.enabled"]
    cleared = await model_http.client.patch(
        item, json={"description": None}, headers={"If-Match": preserved.headers["etag"]}
    )
    assert cleared.status_code == 200 and cleared.json()["description"] == ""


async def test_model_pricing_rejects_the_storage_field_on_public_writes(model_http) -> None:
    account = await provider(model_http)
    body = manual(account["id"], "pricing-wire")
    legacy = {**price("upstream"), "context_window": 200_000}
    rejected = await post(model_http, "/models", {**body, "pricing": legacy}, status=400)
    assert {"field": "body.pricing.context_window", "reason": "extra_forbidden"} in rejected["error"]["details"][
        "fields"
    ]
    created = await post(
        model_http, "/models", {**body, "pricing": {**price("upstream"), "context_window_tokens": 200_000}}
    )
    path = f"{model_http.api}/models/{created['key']}"
    refused = await model_http.client.patch(path, json={"pricing": legacy}, headers={"If-Match": etag(created)})
    assert refused.status_code == 400, refused.text
    assert {"field": "body.pricing.context_window", "reason": "extra_forbidden"} in refused.json()["error"]["details"][
        "fields"
    ]
    async with short_session(model_http.runtime.storage) as session:
        stored = (await session.scalars(select(ModelRow).where(ModelRow.key == created["key"]))).one()
        assert stored.pricing is not None and stored.pricing["context_window"] == 200_000
        assert "context_window_tokens" not in stored.pricing
    read = await model_http.client.get(path)
    assert read.status_code == 200 and read.json()["pricing"]["context_window_tokens"] == 200_000


async def test_models_round_trip_audio_input_policy_without_emitting_default(model_http):
    account = await provider(model_http)
    body = manual(account["id"], "audio-policy", characteristics={"audio_input": {"max_audio_bytes": 4096}})
    created = await post(model_http, "/models", body)
    assert created["config"]["characteristics"]["audio_input"] == {"max_audio_bytes": 4096}
    url = f"{model_http.api}/models/audio-policy"
    read = await model_http.client.get(url)
    assert read.json()["config"]["characteristics"] == created["config"]["characteristics"]
    patched = await model_http.client.patch(
        url,
        headers={"If-Match": read.headers["ETag"]},
        json={"config": {**created["config"], "characteristics": {"audio_input": {}}}},
    )
    assert patched.status_code == 200, patched.text
    assert "audio_input" not in patched.json()["config"]["characteristics"]


@pytest.mark.anyio
@pytest.mark.parametrize(
    "provider_type,provider_config,api,name,catalog_ref",
    [
        ("openrouter", {}, "openrouter.chat_completions", "openai/gpt-6.3-astra", None),
        (
            "cloudflare_ai_gateway",
            {"account_id": "a" * 32},
            "openai.chat_completions",
            "google/gemini-3.8-flash",
            {"provider": "cloudflare-ai-gateway", "model": "google/gemini-3.8-flash"},
        ),
    ],
)
async def test_model_writes_preserve_explicit_media_capabilities(
    model_http, provider_type, provider_config, api, name, catalog_ref
):
    account = await provider(model_http, type=provider_type, config=provider_config)
    characteristics = {
        "capabilities": ["audio_understanding", "video_understanding"],
        "audio_input": {"max_audio_bytes": 9999996},
    }
    body = manual(account["id"], "authored-media", model_name=name, model_api=api, characteristics=characteristics)
    created = await post(model_http, "/models", {**body, "catalog_ref": catalog_ref})
    saved = created["config"]["characteristics"]
    assert saved["capabilities"] == characteristics["capabilities"]
    assert saved["audio_input"] == characteristics["audio_input"]

    url = f"{model_http.api}/models/{created['key']}"
    current = await model_http.client.get(url)
    patched = await model_http.client.patch(
        url,
        json={"config": {**created["config"], "characteristics": {"capabilities": ["audio_understanding"]}}},
        headers={"If-Match": current.headers["ETag"]},
    )
    assert patched.status_code == 200, patched.text
    assert patched.json()["config"]["characteristics"]["capabilities"] == ["audio_understanding"]
    duplicate = await post(model_http, f"/models/{created['key']}/duplicate", {"key": "media-copy"})
    assert duplicate["config"]["characteristics"] == patched.json()["config"]["characteristics"]
