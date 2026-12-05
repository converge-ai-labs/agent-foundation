"""Developer inventory is metadata-only and cleanup targets explicitly reviewed UIDs."""

import argparse
import json
import tomllib
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
from a13n_harness.providers.environment.kubernetes.configuration import (
    LABEL_PREFIX,
    ClusterProfile,
    KubernetesConnectionConfiguration,
    Resource,
)
from a13n_harness.providers.environment.kubernetes.runtime import KubernetesRuntime
from a13n_service.settings import Settings

from dev.service import kubernetes
from dev.service.checkout import Checkout


@pytest.fixture
def anyio_backend():
    return "asyncio"


pytestmark = pytest.mark.anyio


def runtime() -> KubernetesRuntime:
    connection = KubernetesConnectionConfiguration(cluster="local", namespace="sandboxes")
    connection._cluster = ClusterProfile(namespaces=("sandboxes",), ownership_id="dev-one")
    return KubernetesRuntime(connection, AsyncMock())


def item(name: str = "test", uid: str = "uid", owner: str = "dev-one") -> dict:
    return {
        "metadata": {
            "name": name,
            "uid": uid,
            "labels": {LABEL_PREFIX + "owner": owner, LABEL_PREFIX + "instance": "pod"},
        },
        "data": {"token": "secret"},
    }


async def test_inventory_paginates_and_exports_no_secret_bodies() -> None:
    native = runtime()
    native.api.call_api.side_effect = [
        {"items": [item()], "metadata": {"continue": "next"}},
        {"items": [item(owner="other")], "metadata": {}},
        *[{"items": [], "metadata": {}} for _ in range(3)],
    ]
    records = await kubernetes.inventory(native)
    assert len(records) == 1 and records[0]["uid"] == "uid"
    assert "secret" not in json.dumps(records)
    assert ("continue", "next") in native.api.call_api.call_args_list[1].kwargs["query_params"]
    assert all(
        ("labelSelector", LABEL_PREFIX + "owner=dev-one") in call.kwargs["query_params"]
        for call in native.api.call_api.call_args_list
    )


async def test_cleanup_preview_and_exact_uid_delete() -> None:
    native = runtime()
    native.api.call_api.return_value = item()
    selected = [Resource(kind="Pod", name="test", uid="uid")]
    assert (await kubernetes.cleanup(native, selected, delete_storage=False, confirmed=False))[0]["result"] == "preview"
    assert all(call.args[1] == "GET" for call in native.api.call_api.call_args_list)
    result = await kubernetes.cleanup(native, selected, delete_storage=False, confirmed=True)
    assert result[0]["result"] == "requested"
    assert native.api.call_api.call_args.kwargs["body"]["preconditions"] == {"uid": "uid"}


@pytest.mark.parametrize("changed", [item(uid="replacement"), item(owner="other")])
async def test_cleanup_refuses_changed_identity_before_any_deletion(changed: dict) -> None:
    native = runtime()
    native.api.call_api.side_effect = [item(), changed]
    with pytest.raises(ValueError, match="Ownership or UID"):
        await kubernetes.cleanup(
            native,
            [Resource(kind="Pod", name=name, uid="uid") for name in ("test", "second")],
            delete_storage=False,
            confirmed=True,
        )
    assert all(call.args[1] == "GET" for call in native.api.call_api.call_args_list)


async def test_cleanup_requires_separate_storage_consent_and_never_deletes_borrowed_configmaps() -> None:
    native = runtime()
    with pytest.raises(ValueError, match="--delete-storage"):
        await kubernetes.cleanup(
            native,
            [Resource(kind="PersistentVolumeClaim", name="data", uid="uid")],
            delete_storage=False,
            confirmed=True,
        )
    with pytest.raises(ValueError, match="owned Kind"):
        await kubernetes.cleanup(
            native, [Resource(kind="ConfigMap", name="settings", uid="uid")], delete_storage=True, confirmed=True
        )
    native.api.call_api.assert_not_called()


def test_configured_profile_survives_settings_rewrites(checkout_root: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    checkout = Checkout.resolve(checkout_root)
    monkeypatch.setattr(Checkout, "resolve", lambda: checkout)
    kubernetes.configure(
        argparse.Namespace(
            kubeconfig=checkout_root / "kubeconfig",
            context="kind-test",
            namespace="sandboxes",
            service_account="sandbox",
        )
    )
    for _ in range(2):
        settings = Settings.model_validate(
            tomllib.loads(checkout.write_settings({"trace_backend": "none"}).read_text())
        )
        profile = settings.environments.kubernetes_clusters["local"]
        assert profile.ownership_id == f"dev-{checkout.id}"
        assert profile.context == "kind-test" and profile.allow_port_forward
        assert profile.sandbox_service_account == "sandbox"


@pytest.mark.parametrize("present", [False, True])
async def test_finalizer_changes_retry_only_conflicts_with_current_uid_and_version(present, monkeypatch):
    from kubernetes_asyncio.client.exceptions import ApiException

    monkeypatch.setattr(kubernetes.asyncio, "sleep", AsyncMock())
    native = runtime()
    finalizer = "e2e.a13n.dev/hold"
    current = ["other"] if present else ["other", finalizer]
    wanted = ["other", finalizer] if present else ["other"]
    native.api.call_api.side_effect = [
        {"metadata": {"uid": "uid", "resourceVersion": version, "finalizers": current}} for version in ("1", "2")
    ]
    patch = AsyncMock(side_effect=[ApiException(status=409), None])
    monkeypatch.setattr("kubernetes_asyncio.client.CoreV1Api.patch_namespaced_pod", patch)
    assert await kubernetes.set_pod_finalizer(
        native, Resource(kind="Pod", name="test", uid="uid"), finalizer, present=present
    )
    assert [entry.args[2]["metadata"] for entry in patch.await_args_list] == [
        {"uid": "uid", "resourceVersion": version, "finalizers": wanted} for version in ("1", "2")
    ]


@pytest.mark.parametrize("status", [404, 409, 403])
async def test_finalizer_does_not_retry_ambiguous_errors_or_patch_a_replacement(status, monkeypatch):
    from kubernetes_asyncio.client.exceptions import ApiException

    monkeypatch.setattr(kubernetes.asyncio, "sleep", AsyncMock())
    native = runtime()
    native.api.call_api.side_effect = [
        {"metadata": {"uid": "uid", "resourceVersion": "1"}},
        {"metadata": {"uid": "replacement", "resourceVersion": "2"}},
    ]
    patch = AsyncMock(side_effect=ApiException(status=status))
    monkeypatch.setattr("kubernetes_asyncio.client.CoreV1Api.patch_namespaced_pod", patch)
    update = kubernetes.set_pod_finalizer(
        native, Resource(kind="Pod", name="test", uid="uid"), "e2e.a13n.dev/hold", present=True
    )
    if status == 403:
        with pytest.raises(ApiException, match="403"):
            await update
    else:
        assert not await update
    patch.assert_awaited_once()
    assert native.api.call_api.await_count == (2 if status == 409 else 1)
