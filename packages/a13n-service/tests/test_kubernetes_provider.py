"""Native resource reconciliation contracts; real cluster coverage lives in the kind workflow."""

import json
from copy import deepcopy
from importlib import import_module
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock

import pytest
from a13n_harness.environment.errors import EnvironmentProviderError
from a13n_harness.providers.environment.kubernetes.configuration import (
    CREDENTIAL_FILE,
    CREDENTIAL_VOLUME,
    ClusterProfile,
    KubernetesConnectionConfiguration,
    KubernetesState,
)
from a13n_harness.providers.environment.kubernetes.runtime import KubernetesRuntime
from a13n_service.providers.environment.management import Completed, Pending
from a13n_service.providers.environment.recipes.kubernetes import KubernetesRecipe
from a13n_service.providers.environments.kubernetes import kubernetes
from a13n_service.providers.environments.kubernetes.management import KubernetesManagement
from a13n_service.providers.environments.kubernetes.render import initial, render
from kubernetes_asyncio.client.exceptions import ApiException
from pydantic import SecretStr, ValidationError

pytestmark = pytest.mark.anyio


def recipe(**updates):
    return KubernetesRecipe.model_validate(
        {
            "execution_container": "agent",
            "pod_template": {"spec": {"containers": [{"name": "agent", "image": "sandbox:test"}]}},
            **updates,
        }
    )


@pytest.fixture
def native():
    account = KubernetesConnectionConfiguration(cluster="test", namespace="sandboxes")
    account._cluster = ClusterProfile(namespaces=("sandboxes",), ownership_id="test-suite", allow_plaintext_envd=True)
    account._bootstrap = SecretStr("private-test-token")
    objects = {}
    requests = []
    behavior = SimpleNamespace(fail_after_create=False, finalizers=False)

    async def call(path, method, **kwargs):
        requests.append((method, path, deepcopy(kwargs.get("body"))))
        if method == "GET":
            if path.endswith("/events"):
                return {"items": [], "metadata": {}}
            if path not in objects:
                raise ApiException(status=404)
            return deepcopy(objects[path])
        if method == "POST":
            body = deepcopy(kwargs["body"])
            key = path + "/" + body["metadata"]["name"]
            if key in objects:
                raise ApiException(status=409)
            body["metadata"]["uid"] = "uid-" + str(len(requests))
            if body["kind"] == "Pod":
                body["status"] = {"phase": "Pending"}
            objects[key] = body
            if behavior.fail_after_create:
                behavior.fail_after_create = False
                raise TimeoutError
            return deepcopy(body)
        if method == "DELETE":
            if path not in objects:
                raise ApiException(status=404)
            assert kwargs["body"]["preconditions"]["uid"] == objects[path]["metadata"]["uid"]
            if behavior.finalizers:
                objects[path]["metadata"].update(deletionTimestamp="now", finalizers=["third-party/protect"])
            else:
                del objects[path]
            return {}
        raise AssertionError(method)

    runtime = KubernetesRuntime(account, SimpleNamespace(call_api=call, close=AsyncMock()))
    return SimpleNamespace(
        runtime=runtime, manager=KubernetesManagement(runtime), objects=objects, requests=requests, behavior=behavior
    )


async def step(native, config, state=None):
    return await native.manager.create(config, environment_id="env_test", operation_id="operation_test", state=state)


async def allocated(native, config):
    outcome = await step(native, config)
    for _ in range(20):
        assert isinstance(outcome, Pending)
        state = KubernetesState.model_validate(outcome.state.state)
        if state.pod_uid:
            return state
        outcome = await step(native, config, outcome.state)
    raise AssertionError("Resources did not converge")


def test_native_recipe_preserves_settings_and_injects_only_owned_bindings(native):
    config = recipe(
        envd={"limits": {"max_concurrent_file_transfers": 32}},
        pod_template={
            "metadata": {"labels": {"app": "agent"}},
            "spec": {
                "nodeSelector": {"gpu": "true"},
                "securityContext": {"runAsUser": 0},
                "initContainers": [{"name": "prepare", "image": "busybox", "command": ["true"]}],
                "containers": [
                    {
                        "name": "agent",
                        "image": "sandbox:test",
                        "envFrom": [{"secretRef": {"name": "input"}}],
                        "resources": {"limits": {"nvidia.com/gpu": "1"}},
                    },
                    {"name": "sidecar", "image": "helper"},
                ],
                "volumes": [{"name": "temporary", "emptyDir": {"medium": "Memory"}}],
            },
        },
    )
    before = config.model_dump()
    state = initial(config, native.runtime.connection, "env_test")
    pod = render(config, native.runtime.profile, state, state.resources[-1])
    assert pod["spec"]["nodeSelector"] == {"gpu": "true"}
    variables = {entry["name"]: entry["value"] for entry in pod["spec"]["containers"][0]["env"]}
    assert json.loads(variables["A13N_ENVD_CONFIG_JSON"]) == config.envd.overrides()
    assert pod["spec"]["containers"][0]["resources"]["limits"]["nvidia.com/gpu"] == "1"
    assert pod["spec"]["containers"][1] == {"name": "sidecar", "image": "helper"}
    assert pod["spec"]["automountServiceAccountToken"] is False
    assert pod["spec"]["volumes"][-1]["secret"]["defaultMode"] == 0o400
    assert pod["spec"]["containers"][0]["volumeMounts"][-1] == {
        "name": CREDENTIAL_VOLUME,
        "mountPath": "/var/lib/a13n-envd/credential/token",
        "subPath": "token",
        "readOnly": True,
    }
    assert any(r.kind == "Secret" and r.disposition == "borrowed" and r.name == "input" for r in state.resources)
    assert config.model_dump() == before
    assert "private-test-token" not in str(pod) + state.model_dump_json() + config.model_dump_json()


@pytest.mark.parametrize(
    "spec",
    [
        {"serviceAccountName": "manager"},
        {"volumes": [{"name": CREDENTIAL_VOLUME, "emptyDir": {}}]},
        {"containers": [{"name": "agent", "image": "test", "workingDir": "/tmp"}]},
        {"containers": [{"name": "agent", "env": [{"name": "A13N_ENVD_DEVICE_ID", "value": "wrong"}]}]},
        {"containers": [{"name": "agent", "volumeMounts": [{"name": "data", "mountPath": "/var"}]}]},
    ],
)
def test_reserved_pod_bindings_are_refused(spec):
    with pytest.raises(ValidationError):
        recipe(pod_template={"spec": {"containers": [{"name": "agent", "image": "test"}], **spec}})


@pytest.mark.parametrize(
    "spec",
    [
        {"containers": [{"name": []}]},
        {"initContainers": None},
        {"volumes": [{"name": "data", "secret": []}]},
        {"volumes": [{"name": "data", "projected": {"sources": "bad"}}]},
        {"containers": [{"name": "agent", "volumeMounts": [{}]}]},
        {"containers": [{"name": "agent", "env": [{"name": 1}]}]},
        {"containers": [{"name": "agent", "envFrom": [{"secretRef": "bad"}]}]},
    ],
)
def test_invalid_native_shapes_fail_recipe_validation(spec):
    with pytest.raises(ValidationError):
        recipe(pod_template={"spec": {"containers": [{"name": "agent", "image": "test"}], **spec}})


async def test_operational_profile_edits_preserve_identity_but_creation_defaults_do_not(native):
    target = await allocated(native, recipe())
    native.runtime.profile = native.runtime.profile.model_copy(
        update={"request_timeout_seconds": 25, "kubectl": "/usr/bin/kubectl", "allow_port_forward": True}
    )
    native.runtime.validate(target)
    native.runtime.profile = native.runtime.profile.model_copy(update={"sandbox_service_account": "different"})
    with pytest.raises(EnvironmentProviderError) as changed:
        native.runtime.validate(target)
    assert changed.value.code == "kubernetes_profile_changed"


async def test_borrowed_identity_and_shared_directory_survive_retirement(native):
    config = recipe(
        storage=[{"name": "data", "mount_path": "/data", "existing_claim": "shared", "shared_directory": True}],
        pod_template={
            "spec": {
                "containers": [
                    {
                        "name": "agent",
                        "image": "test",
                        "envFrom": [{"secretRef": {"name": "optional", "optional": True}}],
                    }
                ]
            }
        },
    )
    path = native.runtime.path("PersistentVolumeClaim", "shared")
    native.objects[path] = {"metadata": {"name": "shared", "uid": "borrowed-uid"}}
    target = await allocated(native, config)
    borrowed = next(r for r in target.resources if r.name == "shared")
    assert borrowed.uid == "borrowed-uid" and borrowed.sub_paths == (target.pod_name,)
    outcome = await native.manager.destroy(
        config, environment_id="env_test", operation_id="delete", state=target.envelope()
    )
    for _ in range(10):
        if isinstance(outcome, Completed):
            break
        outcome = await native.manager.destroy(
            config, environment_id="env_test", operation_id="delete", state=outcome.state
        )
    assert isinstance(outcome, Completed)
    final = KubernetesState.model_validate(outcome.state.state)
    assert borrowed in final.resources and path in native.objects
    assert not any(method == "DELETE" and target_path == path for method, target_path, _ in native.requests)


def test_operator_profile_is_not_tenant_authentication(native):
    definition = kubernetes({"test": native.runtime.profile})
    definition.validate_domain()
    assert definition.supports_destroy and not definition.supports_stop and not definition.requires_keepalive
    account = definition.configuration_model.model_validate({"cluster": "test", "namespace": "sandboxes"})
    assert account._cluster == native.runtime.profile
    schema = account.model_json_schema()
    assert "kubeconfig" not in str(schema)
    assert schema["properties"]["cluster"]["enum"] == ["test"]
    assert "test: sandboxes" in schema["properties"]["namespace"]["description"]
    with pytest.raises(ValidationError):
        definition.configuration_model.model_validate({"cluster": "test", "namespace": "other"})


async def test_create_freezes_names_before_dispatch_then_waits_for_envd(native, monkeypatch):
    config = recipe()
    first = await step(native, config)
    assert isinstance(first, Pending) and first.settled and native.requests == []
    target = await allocated(native, config)
    assert len(native.objects) == 2
    pending = await step(native, config, target.envelope())
    assert pending.state.state["stage"] == "pod_pending"
    pod = native.objects[native.runtime.path("Pod", target.pod_name)]
    pod["status"] = {"phase": "Running", "podIP": "10.1.2.3"}
    binding = SimpleNamespace(open=AsyncMock(), close=AsyncMock())
    monkeypatch.setattr(
        import_module("a13n_service.providers.environments.kubernetes.management"), "execution", lambda *args: binding
    )
    pending = await step(native, config, pending.state)
    binding.open.assert_not_awaited()
    done = await step(native, config, pending.state)
    assert isinstance(done, Completed) and done.state.state["stage"] == "ready"
    binding.open.assert_awaited_once()
    binding.close.assert_awaited_once()
    assert [r[0] for r in native.requests].count("POST") == 2


async def test_ambiguous_create_reconciles_same_uid_and_token(native):
    config = recipe()
    first = await step(native, config)
    native.behavior.fail_after_create = True
    with pytest.raises(EnvironmentProviderError) as caught:
        await step(native, config, first.state)
    assert caught.value.certainty == "unknown"
    secret = next(iter(native.objects.values()))
    resumed = await step(native, config, first.state)
    assert resumed.state.state["resources"][0]["uid"] == secret["metadata"]["uid"]
    assert secret["stringData"]["token"] == "private-test-token"
    assert [r[0] for r in native.requests].count("POST") == 1


async def test_confirmed_pod_loss_never_recreates_or_deletes_replacement(native):
    config = recipe()
    target = await allocated(native, config)
    path = native.runtime.path("Pod", target.pod_name)
    replacement = native.objects[path]
    replacement["metadata"]["uid"] = "replacement"
    with pytest.raises(EnvironmentProviderError) as caught:
        await step(native, config, target.envelope())
    assert caught.value.category == "missing"
    assert (await native.manager.inspect(config, environment_id="env_test", state=target.envelope())).status == "absent"
    result = await native.manager.destroy(
        config, environment_id="env_test", operation_id="delete", state=target.envelope()
    )
    assert isinstance(result, Pending)
    assert path in native.objects and native.objects[path]["metadata"]["uid"] == "replacement"
    assert not any(method == "DELETE" and name == path for method, name, _ in native.requests)


async def test_claim_before_consumer_does_not_wait_for_bound_and_retention_is_independent(native):
    config = recipe(
        storage=[
            {
                "name": "keep",
                "mount_path": "/data",
                "claim_template": {
                    "spec": {
                        "storageClassName": "wait-for-consumer",
                        "accessModes": ["ReadWriteOnce"],
                        "resources": {"requests": {"storage": "1Gi"}},
                    }
                },
            },
            {
                "name": "discard",
                "mount_path": "/scratch",
                "disposition": "delete",
                "claim_template": {
                    "spec": {"accessModes": ["ReadWriteOnce"], "resources": {"requests": {"storage": "1Gi"}}}
                },
            },
            {"name": "shared", "mount_path": "/shared", "existing_claim": "team-data", "shared_directory": True},
        ]
    )
    target = await allocated(native, config)
    created = [body["kind"] for method, _, body in native.requests if method == "POST"]
    assert created == ["Secret", "PersistentVolumeClaim", "PersistentVolumeClaim", "Pod"]
    pod = native.objects[native.runtime.path("Pod", target.pod_name)]
    assert pod["spec"]["containers"][0]["volumeMounts"][-1]["subPath"] == target.pod_name
    state = target.envelope()
    for _ in range(10):
        result = await native.manager.destroy(config, environment_id="env_test", operation_id="delete", state=state)
        state = result.state
        if isinstance(result, Completed):
            break
    assert isinstance(result, Completed)
    assert len(native.objects) == 1
    assert next(iter(native.objects.values()))["metadata"]["name"].endswith("-keep")
    assert any(r["disposition"] == "retain" and r["uid"] for r in state.state["resources"])
    assert not any("team-data" in path and method != "GET" for method, path, _ in native.requests)


@pytest.mark.parametrize("metadata", ["labels", "annotations"])
@pytest.mark.parametrize("disposition,known_uid", [("retain", True), ("retain", False), ("delete", True)])
async def test_retained_claim_metadata_does_not_block_retirement(native, metadata, disposition, known_uid):
    config = recipe(
        storage=[
            {
                "name": "data",
                "mount_path": "/data",
                "disposition": disposition,
                "claim_template": {
                    "spec": {"accessModes": ["ReadWriteOnce"], "resources": {"requests": {"storage": "1Gi"}}}
                },
            }
        ]
    )
    target = await allocated(native, config)
    claim = next(r for r in target.resources if r.kind == "PersistentVolumeClaim")
    path = native.runtime.path(claim.kind, claim.name)
    native.objects[path]["metadata"][metadata] = {}
    if not known_uid:
        target = target.model_copy(
            update={
                "resources": tuple(r.model_copy(update={"uid": None}) if r == claim else r for r in target.resources)
            }
        )
    state = target.envelope()
    # The consumer is removed first, regardless of the claim's disposition.
    result = await native.manager.destroy(config, environment_id="env_test", operation_id="delete", state=state)
    assert isinstance(result, Pending)
    state = result.state
    if disposition == "delete" or not known_uid:
        with pytest.raises(EnvironmentProviderError) as caught:
            await native.manager.destroy(config, environment_id="env_test", operation_id="delete", state=state)
        assert caught.value.category == "conflict"
    else:
        for _ in range(3):
            result = await native.manager.destroy(config, environment_id="env_test", operation_id="delete", state=state)
            state = result.state
            if isinstance(result, Completed):
                break
        assert isinstance(result, Completed)
        assert claim in KubernetesState.model_validate(state.state).resources
        assert set(native.objects) == {path}
    assert not any(method == "DELETE" and name == path for method, name, _ in native.requests)


@pytest.mark.parametrize("host", ["10.1.2.3", "fd00::1"])
@pytest.mark.parametrize("port", [80, 8888])
async def test_private_http_origin_normalization_preserves_run_policy(native, monkeypatch, host, port):
    from contextlib import asynccontextmanager

    from a13n_harness.configuration import RunConfiguration
    from a13n_harness.providers.endpoint_policy import EndpointPolicy, EndpointPolicyError
    from a13n_harness.providers.environment.kubernetes import http

    config = recipe(envd_port=port)
    target = await allocated(native, config)
    native.objects[native.runtime.path("Pod", target.pod_name)]["status"] = {"phase": "Running", "podIP": host}
    original = EndpointPolicy.from_http_origins(require_https=True, http_origins=["http://existing.test"]).for_run(
        RunConfiguration(allowed_hosts={host, "existing.test", "other.test"})
    )
    native.runtime.connection._endpoint_policy = original

    @asynccontextmanager
    async def carrier(**kwargs):
        policy = kwargs["endpoint_policy"]
        address = kwargs["connection"].endpoint
        await policy.validate(address)
        assert policy.configuration is original.configuration
        assert policy.require_https and "http://existing.test" in policy.allowed_http_origins
        with pytest.raises(EndpointPolicyError):
            await policy.validate("http://other.test")
        with pytest.raises(EndpointPolicyError):
            await policy.validate("https://blocked.test")
        yield None

    monkeypatch.setattr(http, "managed_http_runtime", carrier)
    async with http.http_runtime(native.runtime, target, config):
        pass
    assert native.runtime.connection._endpoint_policy is original


async def test_finalizers_hold_deletion_and_are_never_removed(native):
    config = recipe()
    target = await allocated(native, config)
    native.behavior.finalizers = True
    for _ in range(3):
        result = await native.manager.destroy(
            config, environment_id="env_test", operation_id="delete", state=target.envelope()
        )
        assert isinstance(result, Pending)
    assert [method for method, _, _ in native.requests].count("DELETE") == 1
    assert len(native.objects) == 2  # Secret remains while the consumer Pod is terminating.


@pytest.mark.parametrize(
    "status,category,certainty", [(403, "denied", "known"), (500, "unavailable", "unknown"), (422, "invalid", "known")]
)
async def test_api_errors_preserve_certainty_and_never_infer_absence(native, status, category, certainty):
    native.runtime.api.call_api = AsyncMock(side_effect=ApiException(status=status, reason="private server detail"))
    with pytest.raises(EnvironmentProviderError) as caught:
        await native.runtime.create("Pod", {})
    assert (caught.value.category, caught.value.certainty) == (category, certainty)
    assert "private server detail" not in str(caught.value)
    with pytest.raises(EnvironmentProviderError):
        await native.runtime.get("Pod", "missing")


async def test_sdk_raw_response_and_auth_refresh_contract(native):
    from kubernetes_asyncio.client import ApiClient, Configuration

    settings = Configuration()
    settings.host = "https://cluster.example"
    settings.api_key["BearerToken"] = "Bearer initial"
    refresh = AsyncMock(side_effect=lambda config: config.api_key.update({"BearerToken": "Bearer refreshed"}))
    settings.refresh_api_key_hook = refresh
    async with ApiClient(settings) as client:
        response = SimpleNamespace(
            status=200,
            data=b'{"metadata":{"uid":"exact"}}',
            getheaders=lambda: {},
            getheader=lambda name: "application/json",
        )
        client.request = AsyncMock(return_value=response)
        native.runtime.api = client
        assert await native.runtime.get("Pod", "sandbox") == {"metadata": {"uid": "exact"}}
        refresh.assert_awaited_once()
        assert client.request.call_args.kwargs["headers"]["authorization"] == "Bearer refreshed"
        assert client.request.call_args.kwargs["_request_timeout"] == native.runtime.profile.request_timeout_seconds


async def test_inline_kubernetes_reservations_require_reclamation(service, native):
    from dataclasses import replace

    from a13n_service.distribution import OSS
    from a13n_service.providers.registry import Registry
    from a13n_service.resources.environment_templates.schemas import Reclamation

    from .conftest import pause_sweeps

    await pause_sweeps(service)
    definition = kubernetes({"test": native.runtime.profile})
    service.runtime = replace(
        service.runtime,
        registry=Registry.of((*[p for p in OSS.providers if p.type != "kubernetes"], definition)),
    )
    service.app.state.runtime = service.runtime
    provider = await service.client.post(
        f"{service.api}/environment-providers",
        json={"type": "kubernetes", "name": "Cluster", "config": {"cluster": "test", "namespace": "sandboxes"}},
    )
    assert provider.status_code == 201, provider.text
    url = f"{service.api}/environments"
    body = {"name": "Pod", "provider_id": provider.json()["id"], "recipe": recipe().model_dump(mode="json")}
    refused = await service.client.post(url, json=body | {"idle_policy": {"stop_after_seconds": None}})
    assert refused.status_code == 400, refused.text
    assert refused.json()["error"]["details"] == {
        "fields": [{"field": "idle_policy", "reason": "Kubernetes environments use reclamation"}],
    }

    accepted = await service.client.post(url, json=body)
    assert accepted.status_code == 201, accepted.text
    assert accepted.json()["idle_policy"] is None
    assert accepted.json()["reclamation"] == Reclamation().model_dump(mode="json")
    assert native.requests == []


async def test_service_freezes_private_bootstrap_retries_and_retirement_receipt(service, native, monkeypatch):
    from dataclasses import replace

    from a13n_service.distribution import OSS
    from a13n_service.infra.db import transaction
    from a13n_service.providers.registry import Registry
    from a13n_service.runs.environments import bootstrap, lifecycle
    from a13n_service.runs.environments.tables import EnvironmentRow

    from .environments_support import act, environment, reserve, with_fake_providers

    env = await with_fake_providers(service)
    definition = kubernetes({"test": native.runtime.profile})
    env.runtime = replace(
        env.runtime,
        registry=Registry.of((*[p for p in OSS.providers if p.type != "kubernetes"], definition)),
    )
    env.app.state.runtime = env.runtime
    opened_tokens = []

    async def open_native(*, configuration, credential):
        assert credential is None
        assert configuration._bootstrap is not None
        opened_tokens.append(configuration._bootstrap.get_secret_value())
        return KubernetesRuntime(configuration, native.runtime.api)

    monkeypatch.setattr(import_module("a13n_service.providers.environments.kubernetes"), "open_runtime", open_native)
    monkeypatch.setattr(
        import_module("a13n_service.providers.environments.kubernetes.management"),
        "execution",
        lambda *args: SimpleNamespace(open=AsyncMock(), close=AsyncMock()),
    )
    response = await env.client.post(
        f"{env.api}/environment-providers",
        json={"type": "kubernetes", "name": "Cluster", "config": {"cluster": "test", "namespace": "sandboxes"}},
    )
    assert response.status_code == 201, response.text
    config = recipe(
        storage=[
            {
                "name": "data",
                "mount_path": "/data",
                "disposition": "retain",
                "claim_template": {
                    "spec": {"accessModes": ["ReadWriteOnce"], "resources": {"requests": {"storage": "1Gi"}}}
                },
            }
        ]
    )
    response = await env.client.post(
        f"{env.api}/environment-templates",
        json={
            "name": "Pod",
            "provider_id": response.json()["id"],
            "config": {"recipe": config.model_dump(mode="json")},
        },
    )
    assert response.status_code == 201, response.text
    instance = await reserve(env, response.json()["id"])
    identifier = instance["id"]

    async def claim_next():
        async with transaction(env.runtime.storage) as session:
            row = await session.get_one(EnvironmentRow, identifier)
            row.next_operation_at = None
        operation = await lifecycle.claim(env.runtime, identifier, owner="worker")
        assert operation is not None
        return operation

    operation = await claim_next()
    token = operation.target.bootstrap.get_secret_value()
    assert token not in repr(operation.target)
    async with transaction(env.runtime.storage) as session:
        row = await session.get_one(EnvironmentRow, identifier)
        sealed = deepcopy(row.envd_bootstrap)
        assert token not in str(row.handle) + str(sealed)
        assert bootstrap.restore(env.runtime.keys, row).get_secret_value() == token
    outcome = await lifecycle.perform(env.runtime, operation)
    assert outcome.pending and native.requests == []
    await lifecycle.publish(env.runtime, operation, outcome)
    native.behavior.fail_after_create = True
    operation = await claim_next()
    failed = await lifecycle.perform(env.runtime, operation)
    assert failed.fault is not None and failed.fault.certainty == "unknown"
    await lifecycle.publish(env.runtime, operation, failed)
    # A denied reconciliation read proves nothing about the prior create.
    call_api = native.runtime.api.call_api
    native.runtime.api.call_api = AsyncMock(side_effect=ApiException(status=403))
    denied = await claim_next()
    await lifecycle.publish(env.runtime, denied, await lifecycle.perform(env.runtime, denied))
    unknown = await environment(env, identifier)
    assert unknown["failure"]["certainty"] == "unknown" and not unknown["failure"]["permanent"]
    assert (await act(env, "DELETE", identifier))[0] == 409
    native.runtime.api.call_api = call_api
    retry = await claim_next()
    assert retry.operation_id == operation.operation_id and retry.target.bootstrap.get_secret_value() == token
    await lifecycle.publish(env.runtime, retry, await lifecycle.perform(env.runtime, retry))

    for _ in range(12):
        for value in native.objects.values():
            if value["kind"] == "Pod":
                value["status"] = {"phase": "Running", "podIP": "10.1.2.3"}
        if (await environment(env, identifier))["status"] == "ready":
            break
        operation = await claim_next()
        result = await lifecycle.perform(env.runtime, operation)
        assert result.fault is None
        await lifecycle.publish(env.runtime, operation, result)
    ready = await environment(env, identifier)
    assert ready["status"] == "ready"
    assert "envd_bootstrap" not in ready and token not in str(ready)
    assert len([r for r in native.requests if r[0] == "POST" and r[2]["kind"] == "Secret"]) == 1
    diagnostic = await env.client.get(f"{env.api}/environments/{identifier}/kubernetes/diagnostics")
    assert diagnostic.status_code == 200, diagnostic.text
    assert diagnostic.json()["native"]["pod_uid"]
    assert diagnostic.json()["native"]["envd"] == "previously_ready"
    assert token not in diagnostic.text
    assert (await environment(env, identifier))["last_used_at"] == ready["last_used_at"]
    logs_url = f"{env.api}/environments/{identifier}/kubernetes/logs"
    missing = await env.client.get(logs_url, params={"container": "does-not-exist"})
    assert missing.status_code == 400 and missing.json()["error"]["code"] == "invalid_argument"
    pod = next(value for value in native.objects.values() if value["kind"] == "Pod")
    with monkeypatch.context() as patch:
        patch.setitem(pod["metadata"], "uid", "replacement")
        changed = await env.client.get(logs_url)
    assert changed.status_code == 409 and changed.json()["error"]["details"]["reason"] == "kubernetes_uid_changed"
    schema = env.app.openapi()["paths"]
    assert schema["/api/v1/environments/{environment_id}/kubernetes/diagnostics"]["get"]["x-a13n-mcp"]
    assert schema["/api/v1/environments/{environment_id}/kubernetes/logs"]["get"]["x-a13n-mcp"]
    # Authorization must finish before opening a cluster client, for both native surfaces.
    accounts = f"{env.workspace}/service-accounts"
    viewer = await env.client.post(accounts, json={"name": "Observer", "role": "viewer"})
    assert viewer.status_code == 201
    key = await env.client.post(f"{accounts}/{viewer.json()['id']}/keys", json={"name": "Observation"})
    assert key.status_code == 201
    unrelated = await env.client.post(
        f"{env.api}/organizations/{env.tenant.organization_id}/workspaces", json={"name": "Unrelated"}
    )
    assert unrelated.status_code == 201
    with monkeypatch.context() as denied:
        opening = AsyncMock(side_effect=AssertionError("unauthorized native I/O"))
        denied.setattr(import_module("a13n_service.runs.environments.kubernetes"), "open_provider", opening)
        for surface in ("diagnostics", "logs"):
            path = f"{env.api}/environments/{identifier}/kubernetes/{surface}"
            response = await env.client.get(path, headers={"authorization": "Bearer " + key.json()["secret"]})
            assert response.status_code == 403, response.text
            response = await env.client.get(path, headers={"x-workspace-id": unrelated.json()["id"]})
            assert response.status_code == 404, response.text
        opening.assert_not_awaited()
    async with transaction(env.runtime.storage) as session:
        row = await session.get_one(EnvironmentRow, identifier)
        assert row.envd_bootstrap == sealed
    status, deleted = await act(env, "DELETE", identifier)
    assert status == 202 and deleted["status"] == "deleting"
    for _ in range(12):
        operation = await claim_next()
        result = await lifecycle.perform(env.runtime, operation)
        assert result.fault is None
        await lifecycle.publish(env.runtime, operation, result)
        if not result.pending:
            break
    retired = await environment(env, identifier)
    assert retired["status"] == "deleted"
    receipt = KubernetesState.model_validate(retired["retirement_state"]["state"])
    assert any(r.kind == "PersistentVolumeClaim" and r.disposition == "retain" and r.uid for r in receipt.resources)
    assert [v["kind"] for v in native.objects.values()] == ["PersistentVolumeClaim"]
    async with transaction(env.runtime.storage) as session:
        row = await session.get_one(EnvironmentRow, identifier)
        assert row.handle is None and row.envd_bootstrap is None
    assert set(opened_tokens) == {token}


async def test_session_recovery_uses_pod_identity_not_forwarded_port(native, monkeypatch):
    from contextlib import asynccontextmanager

    from a13n_envd_client import SessionSelector
    from a13n_envd_client.eip import v1 as eip
    from a13n_harness.environment.session_recovery import EnvdSessionRecovery
    from a13n_harness.providers.environment.kubernetes import http
    from a13n_harness.providers.environment.remote_envd.configuration import (
        HttpEnvdConnectionConfiguration,
        HttpEnvdCredential,
    )
    from a13n_harness.providers.environment.remote_envd.http import HttpEnvdProviderRuntime

    config = recipe(connection="port_forward")
    native.runtime.profile = native.runtime.profile.model_copy(update={"allow_port_forward": True})
    native.runtime.connection._cluster = native.runtime.profile
    target = await allocated(native, config)
    descriptor = eip.SessionDescriptor(
        device_id=target.environment_id,
        generation=1,
        session_id="original-session",
        owner_epoch=1,
        working_directory="/",
        path_style=eip.PathStyle.POSIX,
        system_info=eip.SystemInfo(os=eip.OperatingSystem.LINUX),
        available_methods=tuple(sorted(http.REQUIRED_METHODS)),
        limits=eip.EIPLimits(
            max_request_bytes=65536,
            max_response_bytes=65536,
            max_concurrent_operations=4,
            max_processes=1,
            max_operation_duration_ms=1000,
            max_output_preview_bytes=1024,
            max_output_bytes_per_stream=65536,
            max_transfer_frame_bytes=131072,
            max_concurrent_file_transfers=2,
            max_file_transfer_bytes=65536,
            max_file_bytes=65536,
        ),
        execution_features=eip.ExecutionFeatures(
            process_count_limit=False,
            memory_bytes_limit=False,
            cpu_time_limit=False,
            signal_interrupt=False,
            signal_terminate=False,
        ),
        lifecycle=eip.SessionLifecyclePolicy(idle_timeout_ms=30000),
        boundary=eip.ExecutionBoundary(
            sandbox=eip.DisabledSandbox(mode="disabled"),
            egress=eip.EgressMode.INHERIT,
            privilege_gain_blocked=False,
            backend=eip.ExecutionBackend.NATIVE,
            policy_digest="a" * 64,
        ),
    )
    opened = AsyncMock()
    opened.descriptor = descriptor
    opened.session_id = descriptor.session_id
    opened.__aenter__.return_value = opened
    opened.use = Mock(return_value=opened)

    async def attach(selector: SessionSelector):
        opened.descriptor = descriptor.model_copy(update={"owner_epoch": selector.owner_epoch})
        return opened

    device = SimpleNamespace(
        descriptor=SimpleNamespace(device_id=target.environment_id, generation=1, boundary=descriptor.boundary),
        open_session=AsyncMock(return_value=opened),
        attach_session=AsyncMock(side_effect=attach),
    )
    addresses = iter(("http://127.0.0.1:41001", "http://127.0.0.1:41002"))

    @asynccontextmanager
    async def carrier(*args, **kwargs):
        runtime = HttpEnvdProviderRuntime(
            HttpEnvdConnectionConfiguration(endpoint=next(addresses), allow_plaintext_private_link=True),
            HttpEnvdCredential(token="test-token"),
        )
        yield runtime

    monkeypatch.setattr(HttpEnvdProviderRuntime, "acquire_device", AsyncMock(return_value=device))
    monkeypatch.setattr(http, "http_runtime", carrier)
    first = EnvdSessionRecovery()
    async with http.session(native.runtime, target, config, session_recovery=first):
        checkpoint = first.state
        assert checkpoint is not None and target.pod_uid in checkpoint.target
        assert "127.0.0.1" not in checkpoint.target
    resumed = EnvdSessionRecovery(checkpoint)
    async with http.session(native.runtime, target, config, session_recovery=resumed):
        assert resumed.state.descriptor.session_id == "original-session"
    device.open_session.assert_awaited_once()
    device.attach_session.assert_awaited_once_with(SessionSelector(target.environment_id, 1, "original-session", 2))
    assert opened.use.call_count == 2
    assert opened.detach.await_count == 2


@pytest.mark.parametrize("exit_path", ["normal", "cancel", "uid_change", "failure", "timeout"])
async def test_port_forward_owns_process_through_failure_and_cancellation(native, monkeypatch, exit_path):
    import asyncio
    import sys
    from pathlib import Path

    import anyio
    from a13n_harness.environment.errors import EnvironmentProviderErrorCategory as Category
    from a13n_harness.environment.errors import provider_error
    from a13n_harness.providers.environment.kubernetes.http import port_forward

    target = await allocated(native, recipe())
    native.runtime.profile = ClusterProfile(
        authentication="kubeconfig",
        kubeconfig=Path("/trusted/config"),
        context="explicit",
        namespaces=("sandboxes",),
        ownership_id="test",
        allow_port_forward=True,
        request_timeout_seconds=0.1 if exit_path == "timeout" else 5,
    )
    check = AsyncMock(return_value={})
    if exit_path == "uid_change":
        check.side_effect = [{}, provider_error("kubernetes", "kubernetes_uid_changed", Category.MISSING)]
    monkeypatch.setattr(native.runtime, "pod", check)
    launch = asyncio.create_subprocess_exec
    processes = []
    commands = []

    async def start_process(*args, **kwargs):
        commands.append(args)
        program = "import time; print('Forwarding from 127.0.0.1:41001 -> 8888', flush=True); time.sleep(60)"
        if exit_path == "failure":
            program = "raise SystemExit(1)"
        elif exit_path == "timeout":
            program = "import time; time.sleep(60)"
        process = await launch(sys.executable, "-c", program, **kwargs)
        processes.append(process)
        return process

    monkeypatch.setattr(asyncio, "create_subprocess_exec", start_process)
    if exit_path in {"failure", "uid_change", "timeout"}:
        with pytest.raises((EnvironmentProviderError, TimeoutError)):
            async with port_forward(native.runtime, target, 8888):
                pytest.fail("Failed preparation must not publish an endpoint")
    else:
        with anyio.CancelScope() as scope:
            async with port_forward(native.runtime, target, 8888) as address:
                assert address == "http://127.0.0.1:41001"
                assert processes[0].returncode is None
                if exit_path == "cancel":
                    scope.cancel()
                    await anyio.sleep(0)
    assert len(processes) == 1 and processes[0].returncode is not None
    assert commands[0][-4:] == ("--address", "127.0.0.1", f"pod/{target.pod_name}", ":8888")
    assert "--context" in commands[0] and "--kubeconfig" in commands[0]


async def test_diagnostics_are_read_only_redacted_and_distinguish_absence(native):
    from a13n_service.providers.environments.kubernetes.diagnostics import inspect

    config = recipe(
        pod_template={
            "metadata": {"annotations": {"private": "annotation-value"}},
            "spec": {
                "containers": [
                    {
                        "name": "agent",
                        "image": "sandbox:test",
                        "args": ["literal-argument"],
                        "env": [{"name": "TOKEN", "value": "literal-environment"}],
                    }
                ],
            },
        }
    )
    target = await allocated(native, config)
    path = native.runtime.path("Pod", target.pod_name)
    native.objects[path]["status"] = {
        "phase": "Pending",
        "conditions": [
            {
                "type": "PodScheduled",
                "status": "False",
                "reason": "Unschedulable",
                "message": "private-test-token cannot schedule",
            }
        ],
    }
    native.objects[path]["metadata"].update(deletionTimestamp="2026-11-04T00:00:00Z", finalizers=["example/protect"])
    native.requests.clear()
    result = await inspect(native.runtime, config, target)
    assert result.resources[-1].status["phase"] == "Pending"
    assert result.resources[-1].finalizers == ["example/protect"]
    assert result.envd == "not_verified"
    for secret in ("private-test-token", "literal-argument", "literal-environment", "annotation-value"):
        assert secret not in result.model_dump_json()
    assert all(method == "GET" for method, _, _ in native.requests)
    del native.objects[path]
    assert (await inspect(native.runtime, config, target)).resources[-1].observation == "absent"


async def test_diagnostics_denied_is_not_absent_and_events_are_uid_scoped(native):
    from a13n_service.providers.environments.kubernetes.diagnostics import inspect

    config = recipe()
    target = await allocated(native, config)
    call = native.runtime.api.call_api

    async def api(path, method, **kwargs):
        if path.endswith("/events"):
            assert dict(kwargs["query_params"])["fieldSelector"] == f"involvedObject.uid={target.pod_uid}"
            return {
                "metadata": {"continue": "next"},
                "items": [
                    {
                        "involvedObject": {"uid": target.pod_uid},
                        "reason": "FailedMount",
                        "message": "private-test-token",
                    },
                    {"involvedObject": {"uid": "unrelated"}, "message": "do-not-return"},
                ],
            }
        return await call(path, method, **kwargs)

    native.runtime.api.call_api = api
    result = await inspect(native.runtime, config, target)
    assert result.events_truncated
    assert len(result.events) == 1 and result.events[0].reason == "FailedMount"
    assert result.events[0].message == "[redacted]"
    native.runtime.api.call_api = AsyncMock(side_effect=ApiException(status=403))
    result = await inspect(native.runtime, config, target)
    assert all(item.observation == "unknown" for item in result.resources)


async def test_logs_are_bounded_redacted_and_reject_replacement(native):
    from a13n_service.providers.environments.kubernetes.diagnostics import LogQuery, logs

    config = recipe()
    target = await allocated(native, config)
    call = native.runtime.api.call_api
    replace = False

    async def api(path, method, **kwargs):
        if path.endswith("/log"):
            params = dict(kwargs["query_params"])
            assert params["limitBytes"] == 65536 and params["tailLines"] == 25
            assert params["previous"] == "true"
            assert kwargs["header_params"]["Accept"] == "*/*"
            assert kwargs["response_types_map"][200] == "str"
            if replace:
                native.objects[native.runtime.path("Pod", target.pod_name)]["metadata"]["uid"] = "replacement"
            return "startup private-test-token\n"
        return await call(path, method, **kwargs)

    native.runtime.api.call_api = api
    query = LogQuery(tail_lines=25, previous=True)
    result = await logs(native.runtime, config, target, query)
    assert result.text == "startup [redacted]\n" and result.pod_uid == target.pod_uid
    with pytest.raises(EnvironmentProviderError) as missing:
        await logs(native.runtime, config, target, LogQuery(container="other"))
    assert missing.value.code == "kubernetes_container_not_found"
    replace = True
    with pytest.raises(EnvironmentProviderError) as replaced:
        await logs(native.runtime, config, target, query)
    assert replaced.value.code == "kubernetes_uid_changed"


@pytest.mark.parametrize("allow_plaintext", [True, False])
async def test_provider_preflight_allocates_nothing_and_closes_client(native, monkeypatch, allow_plaintext):
    from a13n_harness.providers.endpoint_policy import EndpointPolicy
    from a13n_service.providers.registry import Registry
    from a13n_service.resources.providers.probe import probe

    native.runtime.profile = native.runtime.profile.model_copy(update={"allow_plaintext_envd": allow_plaintext})
    api = AsyncMock(return_value={"items": [], "metadata": {}})
    native.runtime.api.call_api = api
    monkeypatch.setattr(
        import_module("a13n_harness.providers.environment.kubernetes.runtime"),
        "open_runtime",
        AsyncMock(return_value=native.runtime),
    )
    registry = Registry.of((kubernetes({"test": native.runtime.profile}),))
    kwargs = dict(
        config={"cluster": "test", "namespace": "sandboxes"},
        credential=None,
        extra_headers={},
        policy=EndpointPolicy(),
        timeout=5,
        max_bytes=65536,
    )
    result = await probe(registry, "environment", "kubernetes", **kwargs)
    if not allow_plaintext:
        assert result.status == "failed" and "allow_plaintext_envd" in result.message
        assert "kubernetesEnvironments.allowPlaintextEnvd" in result.message
        api.assert_not_awaited()
        native.runtime.api.close.assert_awaited_once()
        return
    assert result.status == "succeeded" and "smoke environment" in result.message
    assert api.call_args.args == (native.runtime.path("Pod"), "GET")
    assert api.call_args.kwargs["query_params"] == [("limit", 1)]
    native.runtime.api.close.assert_awaited_once()
    api.side_effect = ApiException(status=403, reason="private-upstream-detail")
    result = await probe(registry, "environment", "kubernetes", **kwargs)
    assert result.status == "failed" and result.message == "kubernetes_api_failed"
    assert native.runtime.api.close.await_count == 2
    api.side_effect = ApiException(status=404, reason="private-upstream-detail")
    result = await probe(registry, "environment", "kubernetes", **kwargs)
    assert result.status == "failed" and result.message == "kubernetes_namespace_unavailable"
    assert native.runtime.api.close.await_count == 3


async def test_native_auth_setup_failure_is_classified_without_configuration_details(native, monkeypatch):
    from a13n_harness.providers.environment.kubernetes.runtime import open_runtime
    from kubernetes_asyncio.config.config_exception import ConfigException

    monkeypatch.setattr(
        "kubernetes_asyncio.config.load_incluster_config",
        lambda **kwargs: (_ for _ in ()).throw(ConfigException("private-file-path")),
    )
    with pytest.raises(EnvironmentProviderError) as failure:
        await open_runtime(configuration=native.runtime.connection, credential=None)
    assert failure.value.code == "kubernetes_authentication_unavailable"
    assert "private-file-path" not in str(failure.value)


def test_kubernetes_catalog_starters_are_valid_native_recipes():
    definition = kubernetes({})
    for name, value in definition.environment_model.model_json_schema()["x-environment-presets"].items():
        recipe = definition.environment_model.model_validate(value)
        assert recipe.connection == name
        assert recipe.envd_launcher == "non_root"
        assert recipe.pod_template.spec["containers"][0]["image"] == "a13n-sandbox:local"


@pytest.mark.parametrize("launcher", [None, "root", "non_root"])
def test_envd_launch_modes_preserve_native_configuration(native, launcher):
    config = recipe(envd_launcher=launcher, envd={"limits": {"max_concurrent_file_transfers": 12}})
    state = initial(config, native.runtime.connection, "env_startup")
    pod = render(config, native.runtime.profile, state, state.resources[-1])["spec"]
    container = pod["containers"][0]
    env = {entry["name"]: entry["value"] for entry in container["env"]}
    assert "command" not in container
    assert json.loads(env["A13N_ENVD_CONFIG_JSON"])["limits"]["max_concurrent_file_transfers"] == 12
    assert env["A13N_ENVD_HTTP_CREDENTIAL_FILE"] == CREDENTIAL_FILE
    assert container["volumeMounts"][-1] == {
        "name": CREDENTIAL_VOLUME,
        "mountPath": CREDENTIAL_FILE,
        "subPath": "token",
        "readOnly": True,
    }
    assert pod["volumes"][-1]["secret"]["defaultMode"] == (0o444 if launcher == "non_root" else 0o400)
    if launcher is None:
        assert "envd_launcher" not in config.model_dump()
        omitted = recipe(envd=config.envd)
        assert initial(omitted, native.runtime.connection, "env_startup").recipe_fingerprint == state.recipe_fingerprint
        assert "securityContext" not in pod and "securityContext" not in container
        assert len(pod["volumes"]) == 1
    elif launcher == "root":
        assert container["securityContext"] == {"runAsNonRoot": False, "runAsUser": 0, "runAsGroup": 0}
        assert "A13N_ENVD_EXECUTION_UID" not in env
        assert "A13N_ENVD_EGRESS_MODE" not in env
        assert len(pod["volumes"]) == 1
    else:
        assert "securityContext" not in pod
        assert container["securityContext"] == {
            "runAsNonRoot": True,
            "runAsUser": 1000,
            "runAsGroup": 1000,
            "allowPrivilegeEscalation": False,
            "privileged": False,
            "capabilities": {"drop": ["ALL"]},
            "seccompProfile": {"type": "RuntimeDefault"},
        }
        assert pod["volumes"][0] == {"name": "a13n-envd-data", "emptyDir": {}}
        assert container["volumeMounts"][0] == {"name": "a13n-envd-data", "mountPath": "/var/lib/a13n-envd"}
        assert env["A13N_ENVD_EXECUTION_UID"] == env["A13N_ENVD_EXECUTION_GID"] == "1000"
        assert env["A13N_ENVD_EGRESS_MODE"] == "inherit"
        assert env["A13N_ENVD_ALLOW_SUDO"] == env["A13N_ENVD_COMPUTER_USE"] == "false"
        assert env["A13N_ENVD_STATE_DIR"] == "/var/lib/a13n-envd/state"
        assert env["A13N_ENVD_RUNTIME_DIR"] == "/var/lib/a13n-envd/runtime"


@pytest.mark.parametrize(
    ("launcher", "security", "field"),
    [
        ("non_root", {"runAsUser": 42}, "runAsUser"),
        ("non_root", {"capabilities": {"add": ["NET_ADMIN"]}}, "capabilities"),
        ("root", {"runAsNonRoot": True}, "runAsNonRoot"),
        ("root", {"runAsUser": False}, "runAsUser"),
    ],
)
def test_explicit_envd_launcher_rejects_conflicting_container_security(launcher, security, field):
    template = {"spec": {"containers": [{"name": "agent", "image": "sandbox:test", "securityContext": security}]}}
    assert recipe(pod_template=template).pod_template.spec == template["spec"]
    with pytest.raises(ValidationError, match=rf"securityContext\.{field} conflicts with envd_launcher"):
        recipe(envd_launcher=launcher, pod_template=template)


def test_non_root_preserves_authored_volume_and_container_policy(native):
    pod_security = {"fsGroup": 2300, "fsGroupChangePolicy": "OnRootMismatch"}
    container = {
        "name": "agent",
        "image": "sandbox:test",
        "securityContext": {"runAsUser": 1000, "readOnlyRootFilesystem": True},
    }
    config = recipe(
        envd_launcher="non_root", pod_template={"spec": {"securityContext": pod_security, "containers": [container]}}
    )
    state = initial(config, native.runtime.connection, "env_startup")
    pod = render(config, native.runtime.profile, state, state.resources[-1])["spec"]
    assert pod["securityContext"] == pod_security
    assert pod["containers"][0]["securityContext"]["readOnlyRootFilesystem"] is True


def test_only_non_root_reserves_envd_data_bindings():
    storage = [{"name": "application", "mount_path": "/var/lib/a13n-envd/state", "existing_claim": "data"}]
    assert recipe(storage=storage).storage
    with pytest.raises(ValidationError, match="overlap the Envd data directory"):
        recipe(envd_launcher="non_root", storage=storage)
    with pytest.raises(ValidationError, match="data volume name is platform-owned"):
        recipe(envd_launcher="non_root", storage=[{**storage[0], "name": "a13n-envd-data", "mount_path": "/data"}])
    for container_list in ("containers", "initContainers"):
        spec: dict[str, object] = {"containers": [{"name": "agent", "image": "sandbox:test"}]}
        helper = {
            "name": "helper",
            "image": "helper:test",
            "volumeMounts": [{"name": "a13n-envd-data", "mountPath": "/shared"}],
        }
        if container_list == "containers":
            spec["containers"] = [*spec["containers"], helper]
        else:
            spec["initContainers"] = [helper]
        with pytest.raises(ValidationError, match="Only the execution container receives the Envd data volume"):
            recipe(envd_launcher="non_root", pod_template={"spec": spec})


@pytest.mark.parametrize("bootstrap", [False, True])
def test_headless_ready_image_or_authored_shared_volume_preserves_startup(native, bootstrap):
    mount = {"name": "envd-assets", "mountPath": "/opt/envd"}
    agent = {"name": "agent", "image": "sandbox:slim", "command": ["/usr/local/bin/a13n-envd"]}
    spec = {"containers": [agent], "restartPolicy": "OnFailure"}
    if bootstrap:
        spec.update(
            volumes=[{"name": "envd-assets", "emptyDir": {}}],
            initContainers=[
                {
                    "name": "prepare",
                    "image": "envd-assets:test",
                    "command": ["sh", "-c", "cp /usr/local/bin/a13n-envd /opt/envd/a13n-envd"],
                    "volumeMounts": [mount],
                }
            ],
        )
        agent.update(
            image="compatible-base:test", command=["/opt/envd/a13n-envd"], volumeMounts=[mount | {"readOnly": True}]
        )
    config = recipe(pod_template={"spec": spec})
    state = initial(config, native.runtime.connection, "env_test")
    rendered = render(config, native.runtime.profile, state, state.resources[-1])["spec"]
    execution = rendered["containers"][0]
    assert execution["image"] == agent["image"]
    assert execution["command"] == agent["command"]
    assert rendered["restartPolicy"] == "OnFailure"
    assert rendered.get("initContainers", []) == spec.get("initContainers", [])
    assert rendered["volumes"][:-1] == spec.get("volumes", [])
    assert execution["volumeMounts"][:-1] == agent.get("volumeMounts", [])
    assert execution["volumeMounts"][-1]["name"] == CREDENTIAL_VOLUME
    assert config.pod_template.spec == spec


def test_documented_headless_bootstrap_shares_binary_without_exposing_credential(native):
    from pathlib import Path

    import yaml

    root = Path(__file__).resolve().parents[3]
    config = KubernetesRecipe.model_validate(
        yaml.safe_load((root / "deploy/kubernetes/examples/headless-bootstrap-recipe.yaml").read_text())
    )
    state = initial(config, native.runtime.connection, "env_bootstrap")
    pod = render(config, native.runtime.profile, state, state.resources[-1])
    spec = pod["spec"]
    init = spec["initContainers"][0]
    execution = spec["containers"][0]
    assert spec["restartPolicy"] == "OnFailure"
    assert init == config.pod_template.spec["initContainers"][0]
    assert "cp /usr/local/bin/a13n-envd /prepared/a13n-envd" in init["command"][-1]
    assert execution["command"] == config.pod_template.spec["containers"][0]["command"]
    assert "python" not in str(execution["command"])
    assert execution["volumeMounts"][0] == {"name": "envd-binary", "mountPath": "/opt/a13n/bin", "readOnly": True}
    assert all(mount["name"] != CREDENTIAL_VOLUME for mount in init["volumeMounts"])
    assert execution["volumeMounts"][-1]["name"] == CREDENTIAL_VOLUME
    assert {resource.kind for resource in state.resources} == {"Pod", "Secret"}
