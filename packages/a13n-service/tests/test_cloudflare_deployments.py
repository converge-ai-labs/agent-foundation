"""Managed Cloudflare authority, lifecycle receipts, and the external gateway boundary."""

import asyncio
from contextlib import asynccontextmanager
from dataclasses import replace
from types import SimpleNamespace
from uuid import uuid4

import httpx2
import pytest
from a13n_harness.environment.errors import EnvironmentProviderErrorCategory, provider_error
from a13n_service.infra.db import now, short_session, transaction
from a13n_service.infra.ids import new_object_id
from a13n_service.providers.environment import probe as provider_probe
from a13n_service.resources.environment_templates.schemas import TemplateConfig, TemplateCreate
from a13n_service.resources.environment_templates.service import insert_template, validate_config
from a13n_service.resources.providers.schemas import ProviderCreate
from a13n_service.resources.providers.service import insert_provider, read_provider
from a13n_service.resources.providers.tables import EnvironmentProviderRow
from a13n_service.runs.cloudflare import reconcile
from a13n_service.runs.cloudflare import service as cloudflare_service
from a13n_service.runs.cloudflare.remote import IMAGE_MARKER, Cloud, CloudFailure
from a13n_service.runs.environments import lifecycle, renewal
from a13n_service.runs.environments.tables import EnvironmentRow
from a13n_service.settings import CloudflareProvisioning
from a13n_service.tenancy.authorize import BUILT_IN_ROLES, Grant, Principal, WorkspaceScope
from a13n_service.tenancy.cloudflare_deployments import DeploymentRow
from a13n_service.tenancy.requests import current_principal

pytestmark = pytest.mark.anyio
COLLECTION = "/api/v1/cloudflare-deployments"
PROVIDERS = "/api/v1/environment-providers"
INPUT = {"name": "Workspace sandbox", "account_id": "a" * 32, "api_token": "deployment-secret-fixture"}


async def test_disabled_service_has_no_manual_cloudflare_fallback(service):
    client = service.client
    assert (await client.get(COLLECTION)).json() == {"available": False, "items": [], "next_cursor": None}
    create = await client.post(COLLECTION, json={**INPUT, "request_id": str(uuid4())})
    assert create.status_code == 503
    external = await client.post(
        PROVIDERS,
        json={
            "type": "cloudflare",
            "name": "Already deployed",
            "config": {"endpoint": "https://gateway.example.com"},
            "credential": {"api_key": "gateway-only-secret"},
        },
    )
    assert external.status_code == 400, external.text
    assert external.json()["error"]["details"]["fields"][0]["field"] == "type"
    assert "gateway-only-secret" not in external.text
    assert (await client.get(PROVIDERS)).json()["items"] == []


async def test_type_discovery_keeps_recipe_without_manual_connection_inputs(service):
    response = await service.client.get("/api/v1/provider-types/environment")
    definition = next(item for item in response.json()["items"] if item["type"] == "cloudflare")
    assert definition["configuration_schema"] == {}
    assert definition["credential_schema"] is None
    assert definition["authentication"]["mode"] == "forbidden"
    assert definition["supports_test"] is True
    assert "network_egress" in definition["environment_schema"]["properties"]


async def test_saved_manual_provider_is_readable_but_cannot_be_used(service):
    runtime, tenant, client = service.runtime, service.tenant, service.client
    scope = WorkspaceScope(tenant.organization_id, tenant.workspace_id)
    async with transaction(runtime.storage) as session:
        legacy = await insert_provider(
            session,
            None,
            EnvironmentProviderRow,
            scope,
            ProviderCreate(
                type="cloudflare",
                name="Existing",
                config={"endpoint": "https://gateway.example.com"},
                credential={"api_key": "gateway-only-secret"},
            ),
            registry=runtime.registry,
            keys=runtime.keys,
        )
        template = await insert_template(
            session,
            None,
            scope,
            TemplateCreate(name="Legacy template", provider_id=legacy.id),
            config=validate_config(runtime.registry, "cloudflare", TemplateConfig()),
        )
        pending = EnvironmentRow(
            id=new_object_id("env"),
            organization_id=scope.organization_id,
            workspace_id=scope.workspace_id,
            provider_id=legacy.id,
            template_id=template.id,
            name="Legacy instance",
            created_by_id=tenant.principal_id,
            generation=0,
            status="reserved",
        )
        session.add(pending)
        await lifecycle.begin(session, pending, "creating")
        running = EnvironmentRow(
            id=new_object_id("env"),
            organization_id=scope.organization_id,
            workspace_id=scope.workspace_id,
            provider_id=legacy.id,
            template_id=template.id,
            name="Legacy allocated instance",
            created_by_id=tenant.principal_id,
            status="ready",
            handle={"recipe": template.config["recipe"]},
            renew_at=await now(session),
        )
        session.add(running)
    path = f"{PROVIDERS}/{legacy.id}"
    saved = await client.get(path)
    assert saved.json()["managed_deployment"] is False
    assert saved.json()["enabled"] is True
    headers = {"If-Match": saved.headers["etag"]}
    changed = await client.patch(path, json={"credential": {"api_key": "replacement"}}, headers=headers)
    assert changed.status_code == 409
    template_path = "/api/v1/environment-templates"
    saved_template = await client.get(f"{template_path}/{template.id}")
    assert saved_template.json()["provider_id"] == legacy.id
    for response in (
        await client.post(f"{path}/test"),
        await client.patch(path, json={"enabled": True}, headers=headers),
        await client.post(template_path, json={"name": "Another template", "provider_id": legacy.id}),
        await client.post("/api/v1/environments", json={"template_id": template.id}),
    ):
        assert response.status_code == 409, response.text
        assert response.json()["error"]["details"]["reason"] == "manual_cloudflare_provider_unsupported"
    assert (await client.delete(path, headers=headers)).status_code == 409

    assert await lifecycle.claim(runtime, pending.id, owner="test") is None
    assert await renewal.claim(runtime, running.id) is None
    async with short_session(runtime.storage) as session:
        row = await session.get(EnvironmentRow, pending.id)
        assert row is not None and row.failure is not None
        assert row.failure["code"] == "manual_cloudflare_provider_unsupported"
        assert row.failure["certainty"] == "not_dispatched"
        assert row.failure["permanent"] is True
        ready = await session.get(EnvironmentRow, running.id)
        assert ready is not None and ready.renew_at is None and ready.status == "ready"

    docker = await client.post(PROVIDERS, json={"type": "docker", "name": "Replacement provider"})
    assert docker.status_code == 201, docker.text
    replacement = await client.post(template_path, json={"name": "Replacement", "provider_id": docker.json()["id"]})
    assert replacement.status_code == 201, replacement.text
    actor = Principal(tenant.principal_id, "user", (Grant(tenant.organization_id, None, BUILT_IN_ROLES["admin"]),))
    async with transaction(runtime.storage) as session:
        reserved = await lifecycle.reserve(session, actor, scope, replacement.json()["id"], limit=1)
        assert reserved.status == "reserved"


@pytest.fixture
async def managed_service(serve, settings):
    config = settings.model_copy(
        update={
            "provisioning": settings.provisioning.model_copy(
                update={"cloudflare": CloudflareProvisioning(enabled=True)}
            )
        }
    )
    async with serve(settings=config) as served:
        yield served


async def test_publication_and_retirement_are_durable_and_keep_secrets_separate(managed_service, monkeypatch):
    runtime, client = managed_service.runtime, managed_service.client
    # The real sweep and test calls share the same durable protocol; prevent the
    # background fixture from connecting to Cloudflare during this test.
    original = reconcile.claim

    async def no_background_claim(runtime):
        return None

    monkeypatch.setattr(reconcile, "claim", no_background_claim)

    body = {**INPUT, "request_id": str(uuid4())}
    accepted = await client.post(COLLECTION, json=body)
    assert accepted.status_code == 202, accepted.text
    job = accepted.json()
    assert job["provider_id"] is None and job["status"] == "deploying"
    assert INPUT["api_token"] not in accepted.text
    assert (await client.post(COLLECTION, json=body)).json()["id"] == job["id"]
    mismatch = await client.post(COLLECTION, json={**body, "name": "Different target"})
    assert mismatch.status_code == 409
    async with short_session(runtime.storage) as session:
        row = await session.get_one(DeploymentRow, job["id"])
        assert INPUT["api_token"] not in str(row.deployment_token)
        assert reconcile.reveal(runtime, row, "deployment_token") == INPUT["api_token"]
        gateway = reconcile.reveal(runtime, row, "gateway_token")
        assert gateway != INPUT["api_token"]
    assert (await client.get(PROVIDERS)).json()["items"] == []

    events = []

    async def provision(runtime, row, cloud, resources, factory):
        events.append(row.stage)
        match row.stage:
            case "preflight":
                resources.update(
                    endpoint="https://gateway.example.com",
                    gateway_revision=reconcile.GATEWAY_REVISION,
                    worker_digest=reconcile.current_worker_digest(),
                )
                return "smoke"
            case "smoke":
                return "remove_smoke"
            case "remove_smoke":
                resources["removed_smoke"] = True
                return "publish"
        raise AssertionError(row.stage)

    monkeypatch.setattr(reconcile, "provision", provision)

    async def pass_once():
        caller = asyncio.current_task()

        async def claim_for_test(runtime):
            return await original(runtime) if asyncio.current_task() is caller else None

        with monkeypatch.context() as m:
            m.setattr(reconcile, "claim", claim_for_test)
            await reconcile.reconcile(runtime, lambda *_: None)

    for _ in range(3):
        await pass_once()
        assert (await client.get(PROVIDERS)).json()["items"] == []
    await pass_once()
    path = f"{COLLECTION}/{job['id']}"
    ready = await client.get(path)
    assert ready.json()["status"] == "ready"
    assert not ready.json()["worker_update_available"]
    assert events == ["preflight", "smoke", "remove_smoke"]
    provider = f"{PROVIDERS}/{ready.json()['provider_id']}"
    current = await client.get(provider)
    assert current.json()["managed_deployment"] and gateway not in current.text
    async with short_session(runtime.storage) as session:
        account = await read_provider(session, EnvironmentProviderRow, ready.json()["provider_id"])
        assert account.type == "cloudflare" and account.enabled

    def gateway_probe(request):
        assert request.method == "GET" and str(request.url) == "https://gateway.example.com/v1/environment"
        assert request.headers["x-a13n-environment"] == "a13n-probe"
        assert request.headers["authorization"] == "Bearer " + gateway
        return httpx2.Response(200, json={"status": "absent"})

    @asynccontextmanager
    async def probe_http(*args, **kwargs):
        async with httpx2.AsyncClient(transport=httpx2.MockTransport(gateway_probe)) as http:
            yield http

    monkeypatch.setattr(provider_probe, "open_http", probe_http)
    tested = await client.post(provider + "/test")
    assert tested.status_code == 200 and tested.json()["status"] == "succeeded", tested.text
    assert gateway not in tested.text

    headers = {"If-Match": current.headers["etag"]}
    assert (await client.patch(provider, headers=headers, json={"credential": None})).status_code == 409
    assert (await client.delete(provider, headers=headers)).status_code == 409
    queued = await client.post(path + "/retire", headers={"If-Match": ready.headers["etag"]})
    assert queued.status_code == 202, queued.text
    disabled = await client.get(provider)
    assert disabled.json()["enabled"] is False
    assert (
        await client.patch(provider, headers={"If-Match": disabled.headers["etag"]}, json={"enabled": True})
    ).status_code == 409
    for _ in range(6):
        await pass_once()  # only smoke was allocated by the simulated deployment
    retired = (await client.get(path)).json()
    assert retired["status"] == "retired" and retired["provider_id"] is None
    assert set(retired["cleanup"].values()) == {"removed", "not_created"}
    assert (await client.get(provider)).status_code == 404
    async with short_session(runtime.storage) as session:
        row = await session.get_one(DeploymentRow, job["id"])
        assert row.deployment_token is row.gateway_token is None


async def test_initial_worker_upload_recovers_lost_receipt_without_adopting_new_replica_build(
    managed_service, monkeypatch
):
    runtime, client = managed_service.runtime, managed_service.client
    real_claim = reconcile.claim
    old, new = "a" * 64, "b" * 64
    build = old
    caller = asyncio.current_task()

    async def claim_for_test(runtime):
        return await real_claim(runtime) if asyncio.current_task() is caller else None

    monkeypatch.setattr(reconcile, "claim", claim_for_test)
    monkeypatch.setattr(reconcile, "current_worker_digest", lambda: build)
    monkeypatch.setattr(cloudflare_service, "current_worker_digest", lambda: build)
    accepted = await client.post(COLLECTION, json={**INPUT, "request_id": str(uuid4())})
    assert accepted.status_code == 202, accepted.text
    deployment = accepted.json()["id"]
    build = new
    assert await real_claim(runtime) is None  # Preflight can allocate resources for the pinned build only.
    build = old
    async with transaction(runtime.storage) as session:
        row = await session.get_one(DeploymentRow, deployment)
        assert row.resources["pending_target_fingerprint"] == accepted.json()["target_fingerprint"]
        row.stage = "worker"
        row.resources = {**row.resources, "endpoint": "https://gateway.example.com", "image_digest": "sha256:old"}

    installed: list[str] = []

    async def worker_exists(*_):
        return bool(installed)

    async def namespace(*_):
        return "owned-namespace" if installed else None

    async def application(*_):
        return "owned-application" if installed else None

    async def request(_, method, path, **kwargs):
        assert (method, path.endswith("/subdomain"), kwargs) == ("GET", True, {"optional": True})
        return {"enabled": True}, {}

    async def upload(*_):
        assert not installed
        async with short_session(runtime.storage) as session:
            saved = await session.get_one(DeploymentRow, deployment)
            assert saved.resources["initial_upload_dispatched"] is True
            assert "worker_digest" not in saved.resources
        installed.append(build)
        raise CloudFailure("deployment_step_timed_out")

    for name, replacement in {
        "worker_exists": worker_exists,
        "namespace": namespace,
        "application": application,
        "request": request,
        "upload": upload,
    }.items():
        monkeypatch.setattr(Cloud, name, replacement)
    await reconcile.reconcile(runtime, lambda *_: None)
    assert installed == [old]
    async with transaction(runtime.storage) as session:
        row = await session.get_one(DeploymentRow, deployment)
        assert row.stage == "worker" and "worker_digest" not in row.resources
        row.due_at = await now(session)
    build = new
    assert await real_claim(runtime) is None
    build = old
    await reconcile.reconcile(runtime, lambda *_: None)
    async with transaction(runtime.storage) as session:
        row = await session.get_one(DeploymentRow, deployment)
        assert row.stage == "smoke" and row.resources["worker_digest"] == old
        row.stage, row.due_at = "publish", await now(session)
    build = new
    await reconcile.reconcile(runtime, lambda *_: None)
    response = await client.get(f"{COLLECTION}/{deployment}")
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "ready" and response.json()["worker_update_available"]
    async with short_session(runtime.storage) as session:
        row = await session.get_one(DeploymentRow, deployment)
        assert row.worker_digest == old and not any(key.startswith("pending_") for key in row.resources)


@pytest.mark.parametrize("stage", ["preflight", "image", "worker"])
async def test_pre_migration_deployment_without_worker_digest_can_resume(managed_service, monkeypatch, stage):
    runtime, client = managed_service.runtime, managed_service.client
    real_claim = reconcile.claim
    caller = asyncio.current_task()
    build = "a" * 64

    async def claim_for_test(runtime):
        return await real_claim(runtime) if asyncio.current_task() is caller else None

    monkeypatch.setattr(reconcile, "claim", claim_for_test)
    monkeypatch.setattr(reconcile, "current_worker_digest", lambda: build)
    monkeypatch.setattr(cloudflare_service, "current_worker_digest", lambda: build)
    accepted = await client.post(COLLECTION, json={**INPUT, "request_id": str(uuid4())})
    assert accepted.status_code == 202, accepted.text
    deployment = accepted.json()["id"]
    async with transaction(runtime.storage) as session:
        row = await session.get_one(DeploymentRow, deployment)
        row.stage, row.gateway_revision, row.worker_digest = stage, 1, None
        row.resources = {"endpoint": "https://gateway.example.com", "image_digest": "sha256:old"}
        original_target = row.source_image, row.service_origin

    if stage != "worker":
        job = await real_claim(runtime)
        assert job is not None and job.row.id == deployment
        assert job.row.worker_digest == build
        assert (job.row.source_image, job.row.service_origin) == original_target
        async with transaction(runtime.storage) as session:
            row = await session.get_one(DeploymentRow, deployment)
            row.claim = row.claim_until = None
            row.stage = "worker"
        build = "b" * 64
        assert await real_claim(runtime) is None
        return

    # The historical Worker may already have been installed, but there is no authoritative receipt for its build.
    async def worker_exists(*_):
        return True

    async def namespace(*_):
        return "owned-namespace"

    async def application(*_):
        return "owned-application"

    async def request(_, method, path, **kwargs):
        assert (method, path.endswith("/subdomain"), kwargs) == ("GET", True, {"optional": True})
        return {"enabled": True}, {}

    async def unexpected_upload(*_):
        pytest.fail("An already installed and owned Worker must not be uploaded again")

    for name, replacement in {
        "worker_exists": worker_exists,
        "namespace": namespace,
        "application": application,
        "request": request,
        "upload": unexpected_upload,
    }.items():
        monkeypatch.setattr(Cloud, name, replacement)
    await reconcile.reconcile(runtime, lambda *_: None)
    async with transaction(runtime.storage) as session:
        row = await session.get_one(DeploymentRow, deployment)
        assert row.stage == "smoke"
        assert row.worker_digest is None and "worker_digest" not in row.resources
        row.stage = "publish"
    await reconcile.reconcile(runtime, lambda *_: None)
    response = await client.get(f"{COLLECTION}/{deployment}")
    assert response.status_code == 200, response.text
    assert response.json()["status"] == "ready" and response.json()["worker_update_available"]
    async with short_session(runtime.storage) as session:
        assert (await session.get_one(DeploymentRow, deployment)).worker_digest is None


@pytest.mark.parametrize(
    "uploaded_version,available",
    [
        (None, True),
        ("0.8.5", True),
        ("0.12.0", True),
        ("0.12.1", True),
        ("1.0.0", True),
        ("1.1.0", True),
        ("1.2.0", False),
    ],
)
async def test_envd_upgrade_compares_the_uploaded_version_only_when_known(service, uploaded_version, available):
    runtime = service.runtime
    cloudflare = CloudflareProvisioning(image="ghcr.io/converge-ai-labs/a13n-sandbox:1.1.0-slim")
    provisioning = runtime.settings.provisioning.model_copy(update={"cloudflare": cloudflare})
    configured = replace(runtime, settings=runtime.settings.model_copy(update={"provisioning": provisioning}))
    row = DeploymentRow(
        gateway_revision=reconcile.GATEWAY_REVISION,
        resources={"uploaded_envd_version": uploaded_version},
    )
    assert cloudflare_service.upgrade_availability(configured, row)[1] is available


@pytest.mark.parametrize("annotation", [None, "another-deployment"])
async def test_registry_does_not_delete_unowned_tag(annotation):
    methods = []

    async def handle(request):
        methods.append(request.method)
        if request.method == "POST":
            return httpx2.Response(200, json={"result": {"password": "registry-secret"}, "success": True})
        return httpx2.Response(
            200,
            json={"annotations": {IMAGE_MARKER: annotation}},
            headers={"Docker-Content-Digest": "sha256:" + "d" * 64},
        )

    settings = CloudflareProvisioning()
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(handle)) as client:
        cloud = Cloud(client, settings, "a" * 32, "a13n-env-fixture", "cfd_fixture", settings.image, "cf-secret")
        with pytest.raises(CloudFailure, match="image_ownership_mismatch"):
            await cloud.remove_image()
    assert methods == ["POST", "GET"]


async def test_retry_pending_and_stop_during_claim(managed_service, monkeypatch):
    runtime, client = managed_service.runtime, managed_service.client
    real_claim = reconcile.claim

    async def no_claim(_runtime):
        return None

    monkeypatch.setattr(reconcile, "claim", no_claim)
    accepted = await client.post(COLLECTION, json={**INPUT, "request_id": str(uuid4())})
    assert accepted.status_code == 202
    deployment = accepted.json()["id"]
    path = f"{COLLECTION}/{deployment}"
    assert (
        await client.post(path + "/retry", json={}, headers={"If-Match": accepted.headers["etag"]})
    ).status_code == 409
    async with transaction(runtime.storage) as session:
        row = await session.get_one(DeploymentRow, deployment)
        row.stage = "smoke"
        row.resources = {"endpoint": "https://example.com", "smoke_id": "env_fixture"}

    class PendingProbe:
        async def create(self):
            return object()

    with monkeypatch.context() as patch:
        patch.setattr(reconcile, "claim", real_claim)
        await reconcile.reconcile(runtime, lambda *_: PendingProbe())
    pending = (await client.get(path)).json()
    assert pending["stage"] == "smoke" and pending["attempts"] == 0 and pending["error"] is None
    async with transaction(runtime.storage) as session:
        row = await session.get_one(DeploymentRow, deployment)
        assert row.resources["smoke_polls"] == 1
        assert row.due_at > await now(session)
        row.error, row.attempts = "smoke_gateway_unavailable", 1
    failed = await client.get(path)
    retried = await client.post(path + "/retry", json={}, headers={"If-Match": failed.headers["etag"]})
    assert retried.status_code == 202 and retried.json()["attempts"] == 0
    job = await real_claim(runtime)
    assert job is not None
    # A claimed attempt stays in flight until its own fenced completion.
    stopping = await client.post(path + "/retire", headers={"If-Match": retried.headers["etag"]})
    assert stopping.status_code == 202 and stopping.json()["cancel_requested"]
    assert await reconcile.cancelled(runtime, job)
    with monkeypatch.context() as patch:

        async def already_claimed(_runtime):
            return job

        async def cancelled(*_):
            raise reconcile.DeploymentCancelled

        patch.setattr(reconcile, "claim", already_claimed)
        patch.setattr(reconcile, "provision", cancelled)
        await reconcile.reconcile(runtime, lambda *_: PendingProbe())
    state = (await client.get(path)).json()
    assert state["status"] == "retiring" and not state["cancel_requested"] and not state["in_flight"]


async def test_explicit_retry_replaces_lost_smoke_after_exhausting_automatic_replacements(managed_service, monkeypatch):
    runtime, client = managed_service.runtime, managed_service.client
    real_claim, caller = reconcile.claim, asyncio.current_task()

    async def claim_for_test(runtime):
        return await real_claim(runtime) if asyncio.current_task() is caller else None

    monkeypatch.setattr(reconcile, "claim", claim_for_test)
    accepted = await client.post(COLLECTION, json={**INPUT, "request_id": str(uuid4())})
    assert accepted.status_code == 202
    deployment_id = accepted.json()["id"]
    path = f"{COLLECTION}/{deployment_id}"
    async with transaction(runtime.storage) as session:
        row = await session.get_one(DeploymentRow, deployment_id)
        row.stage = "smoke"
        row.resources = {"endpoint": "https://gateway.example.com", "smoke_id": new_object_id("env")}

    lose_smoke = True
    destroyed = []

    def smoke_backend(_endpoint, smoke_id, _token, _policy):
        started = False

        async def create():
            nonlocal started
            if started and lose_smoke:
                raise provider_error("cloudflare", "environment_lost", EnvironmentProviderErrorCategory.MISSING)
            started = True

        async def destroy():
            destroyed.append(smoke_id)

        async def inspect():
            return "absent"

        return SimpleNamespace(create=create, destroy=destroy, inspect=inspect)

    for _ in range(3):
        async with transaction(runtime.storage) as session:
            row = await session.get_one(DeploymentRow, deployment_id)
            row.due_at = await now(session)
        await reconcile.reconcile(runtime, smoke_backend)
    exhausted = await client.get(path)
    assert exhausted.json()["status"] == "needs_attention"
    assert exhausted.json()["error"] == "smoke_container_lost"
    assert len(destroyed) == 2
    async with short_session(runtime.storage) as session:
        row = await session.get_one(DeploymentRow, deployment_id)
        lost = row.resources["smoke_id"]
        assert row.resources["smoke_replacements"] == 2

    retried = await client.post(path + "/retry", json={}, headers={"If-Match": exhausted.headers["etag"]})
    assert retried.status_code == 202, retried.text
    async with short_session(runtime.storage) as session:
        row = await session.get_one(DeploymentRow, deployment_id)
        assert row.resources["smoke_id"] == lost
        assert row.resources["smoke_polls"] == row.resources["smoke_replacements"] == 0
    await reconcile.reconcile(runtime, smoke_backend)
    async with transaction(runtime.storage) as session:
        row = await session.get_one(DeploymentRow, deployment_id)
        replacement = row.resources["smoke_id"]
        assert replacement != lost and destroyed[-1] == lost
        row.due_at = await now(session)

    lose_smoke = False
    for _ in range(3):  # Smoke, remove the new scratch container, then publish.
        await reconcile.reconcile(runtime, smoke_backend)
    ready = (await client.get(path)).json()
    assert ready["status"] == "ready" and ready["provider_id"]
    assert destroyed[-2:] == [lost, replacement]


async def test_workspace_writer_can_edit_published_cloudflare_provider_until_retirement(managed_service, monkeypatch):
    runtime, client, tenant = managed_service.runtime, managed_service.client, managed_service.tenant

    async def no_claim(_runtime):
        return None

    monkeypatch.setattr(reconcile, "claim", no_claim)
    accepted = await client.post(COLLECTION, json={**INPUT, "request_id": str(uuid4())})
    assert accepted.status_code == 202
    deployment_id = accepted.json()["id"]
    async with transaction(runtime.storage) as session:
        row = await session.get_one(DeploymentRow, deployment_id)
        row.resources = {"endpoint": "https://gateway.example.com"}
        await reconcile.publish(runtime, session, row)
        provider_id = row.provider_id

    builder = Principal(
        tenant.principal_id, "user", (Grant(tenant.organization_id, tenant.workspace_id, BUILT_IN_ROLES["builder"]),)
    )
    monkeypatch.setitem(managed_service.app.dependency_overrides, current_principal, lambda: builder)
    assert (await client.get(COLLECTION)).status_code == 403
    path = f"{PROVIDERS}/{provider_id}"
    saved = await client.get(path)
    assert saved.status_code == 200 and saved.json()["enabled"]
    for status in ("upgrading", "needs_attention"):
        async with transaction(runtime.storage) as session:
            row = await session.get_one(DeploymentRow, deployment_id)
            row.operation, row.status, row.stage, row.upgrade_target = "upgrade", status, "smoke", "worker"
        name = f"Renamed in {status}"
        for enabled in (True, False, True):
            saved = await client.patch(
                path, json={"name": name, "enabled": enabled}, headers={"If-Match": saved.headers["etag"]}
            )
            assert saved.status_code == 200, saved.text
            assert (saved.json()["name"], saved.json()["enabled"]) == (name, enabled)

    for status in ("retiring", "needs_attention"):
        async with transaction(runtime.storage) as session:
            row = await session.get_one(DeploymentRow, deployment_id)
            row.operation, row.status, row.upgrade_target = "retire", status, None
            provider = await session.get_one(EnvironmentProviderRow, provider_id)
            provider.enabled = False
        saved = await client.get(path)
        response = await client.patch(path, json={"enabled": True}, headers={"If-Match": saved.headers["etag"]})
        assert response.status_code == 409, response.text
        assert response.json()["error"]["details"]["reason"] == "managed_cloudflare_provider"


async def test_deployment_inventory_pages_nonretired_rows(managed_service, monkeypatch):
    runtime, client = managed_service.runtime, managed_service.client

    async def no_claim(_runtime):
        return None

    monkeypatch.setattr(reconcile, "claim", no_claim)
    ids = []
    for i in range(3):
        created = await client.post(COLLECTION, json={**INPUT, "name": f"Provider {i}", "request_id": str(uuid4())})
        assert created.status_code == 202, created.text
        ids.append(created.json()["id"])
    async with transaction(runtime.storage) as session:
        retired = await session.get_one(DeploymentRow, ids[1])
        retired.operation, retired.status = "retire", "retired"
        retired.deployment_token = retired.gateway_token = None
    first = (await client.get(COLLECTION, params={"limit": 1})).json()
    assert first["available"] and first["next_cursor"] and [item["id"] for item in first["items"]] == [ids[2]]
    next_page = (await client.get(COLLECTION, params={"limit": 1, "cursor": first["next_cursor"]})).json()
    assert next_page["available"] and next_page["next_cursor"] is None
    assert [item["id"] for item in next_page["items"]] == [ids[0]]


async def test_upgrade_refuses_a_different_replica_image_with_the_same_display_versions(managed_service, monkeypatch):
    runtime, client = managed_service.runtime, managed_service.client

    async def no_claim(_runtime):
        return None

    monkeypatch.setattr(reconcile, "claim", no_claim)
    accepted = await client.post(COLLECTION, json={**INPUT, "request_id": str(uuid4())})
    assert accepted.status_code == 202, accepted.text
    deployment = accepted.json()["id"]
    path = f"{COLLECTION}/{deployment}"
    async with transaction(runtime.storage) as session:
        row = await session.get_one(DeploymentRow, deployment)
        row.resources = {"endpoint": "https://gateway.example.com", "image_digest": "old"}
        row.envd_version = None
        await reconcile.publish(runtime, session, row)

    def replica(digest: str):
        cloudflare = CloudflareProvisioning(
            enabled=True, image=f"ghcr.io/converge-ai-labs/a13n-sandbox@sha256:{digest}"
        )
        provisioning = runtime.settings.provisioning.model_copy(update={"cloudflare": cloudflare})
        return replace(runtime, settings=runtime.settings.model_copy(update={"provisioning": provisioning}))

    monkeypatch.setattr(managed_service.app.state, "runtime", replica("a" * 64))
    observed = await client.get(path)
    monkeypatch.setattr(managed_service.app.state, "runtime", replica("b" * 64))
    current = await client.get(path)
    assert observed.status_code == current.status_code == 200
    before, after = observed.json(), current.json()
    assert before["target_envd_version"] is after["target_envd_version"] is None
    assert before["target_gateway_revision"] == after["target_gateway_revision"]
    assert before["target_fingerprint"] != after["target_fingerprint"]
    assert observed.headers["etag"] == current.headers["etag"]
    headers = {"If-Match": observed.headers["etag"]}
    changed = await client.post(
        path + "/upgrade", headers=headers, json={"target": "envd", "target_fingerprint": before["target_fingerprint"]}
    )
    assert changed.status_code == 409, changed.text
    assert changed.json()["error"]["details"]["reason"] == "target_changed"
    assert (await client.get(path)).headers["etag"] == observed.headers["etag"]
    confirmed = await client.post(
        path + "/upgrade", headers=headers, json={"target": "envd", "target_fingerprint": after["target_fingerprint"]}
    )
    assert confirmed.status_code == 202, confirmed.text


async def test_cancelled_upgrade_retains_dispatched_digest_and_provider(managed_service, monkeypatch):
    runtime, client = managed_service.runtime, managed_service.client
    real_claim = reconcile.claim

    async def no_claim(_runtime):
        return None

    monkeypatch.setattr(reconcile, "claim", no_claim)
    accepted = await client.post(COLLECTION, json={**INPUT, "request_id": str(uuid4())})
    deployment = accepted.json()["id"]
    path = f"{COLLECTION}/{deployment}"
    async with transaction(runtime.storage) as session:
        row = await session.get_one(DeploymentRow, deployment)
        row.resources = {"endpoint": "https://gateway.example.com", "image_digest": "old"}
        row.envd_version = "0.8.3"
        row.worker_digest = "0" * 64  # Older bundle with the same revision.
        await reconcile.publish(runtime, session, row)
        provider = row.provider_id
    ready = await client.get(path)
    assert ready.json()["worker_update_available"] and ready.json()["envd_update_available"]
    headers = {"If-Match": ready.headers["etag"]}
    upgraded = await client.post(
        path + "/upgrade",
        headers=headers,
        json={"target": "all", "target_fingerprint": ready.json()["target_fingerprint"]},
    )
    assert upgraded.status_code == 202 and upgraded.json()["status"] == "upgrading"
    async with transaction(runtime.storage) as session:
        row = await session.get_one(DeploymentRow, deployment)
        row.stage = "worker"
        row.resources = {**row.resources, "pending_image_digest": "new"}
    job = await real_claim(runtime)
    assert job is not None and job.row.resources["image_digest"] == "new"
    claimed = await client.get(path)
    requested = await client.post(path + "/cancel-upgrade", headers={"If-Match": claimed.headers["etag"]})
    assert requested.status_code == 202 and requested.json()["cancel_requested"]
    with monkeypatch.context() as patch:

        async def already_claimed(_runtime):
            return job

        async def cancelled(*_):
            raise reconcile.DeploymentCancelled

        patch.setattr(reconcile, "claim", already_claimed)
        patch.setattr(reconcile, "provision", cancelled)
        await reconcile.reconcile(runtime, lambda *_: None)
    settled = (await client.get(path)).json()
    assert settled["status"] == "ready" and settled["envd_version"] == "0.8.3"
    assert settled["upgrade_target"] is None and not settled["cancel_requested"]
    assert (await client.get(f"{PROVIDERS}/{provider}")).json()["enabled"]
    async with short_session(runtime.storage) as session:
        row = await session.get_one(DeploymentRow, deployment)
        assert row.resources["image_digest"] == "new"
        assert row.resources["uploaded_gateway_revision"] == reconcile.GATEWAY_REVISION
        assert not any(key.startswith("pending_") for key in row.resources)


async def test_cancelled_command_stops_process_group(tmp_path, monkeypatch):
    import sys
    from pathlib import Path

    from a13n_service.runs.cloudflare import remote as remote_module
    from a13n_service.runs.cloudflare.remote import DeploymentCancelled, command

    real_wait = remote_module.asyncio.wait

    async def fast_wait(fs, *, timeout=None, **kwargs):
        if timeout is not None:
            timeout = min(timeout, 0.05)
        return await real_wait(fs, timeout=timeout, **kwargs)

    monkeypatch.setattr(remote_module.asyncio, "wait", fast_wait)
    checks = 0

    async def cancel():
        nonlocal checks
        checks += 1
        return checks == 2

    with pytest.raises(DeploymentCancelled):
        await command(
            Path(sys.executable),
            "-c",
            "import time; time.sleep(30)",
            cwd=tmp_path,
            env={},
            seconds=10,
            code="unexpected_timeout",
            cancelled=cancel,
        )
