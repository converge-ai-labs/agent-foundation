"""Management authorization and external credential lifecycle against PostgreSQL."""

import asyncio
import json

import pytest
from a13n_service.infra.audit import AuditEventRow
from a13n_service.infra.db import short_session, transaction
from a13n_service.providers.secret_stores.definition import SecretStoreError
from a13n_service.resources.egress_credentials.external import resolve_external
from a13n_service.resources.egress_credentials.tables import CredentialRow
from a13n_service.resources.secret_stores.tables import SecretStoreRow
from a13n_service.settings import Secrets
from pydantic import ValidationError
from sqlalchemy import select, update

from .test_vault_kv2 import vault_http as vault_http

pytestmark = pytest.mark.anyio

STORE = {
    "name": "Vault",
    "type": "vault_kv2",
    "config": {"url": "https://vault.example"},
    "credential": {"mode": "token", "token": "fixture-auth-material"},
}


async def create_store(service):
    response = await service.client.post(f"{service.api}/secret-stores", json=STORE)
    assert response.status_code == 201, response.text
    return response


def external_input(store_id, key="private-secret-path"):
    return {
        "name": "GitHub",
        "allowed_hosts": ["api.github.com"],
        "secret_ref": {"store_id": store_id, "key": key, "field": "token"},
    }


async def read_external(service, credential_id):
    async with short_session(service.runtime.storage) as session:
        row = await session.get_one(CredentialRow, credential_id)
        store = await session.get_one(SecretStoreRow, row.secret_store_id)
    return row, store


async def test_store_crud_permissions_and_config_credential_atomicity(service, vault_http):
    created = await create_store(service)
    item = created.json()
    assert item["id"].startswith("sstore_") and "credential" not in item
    assert STORE["credential"]["token"] not in created.text
    path = f"{service.api}/secret-stores/{item['id']}"
    async with short_session(service.runtime.storage) as session:
        row = await session.get_one(SecretStoreRow, item["id"])
        assert STORE["credential"]["token"] not in json.dumps(row.credential)
    assert (await service.client.get(path)).json() == item
    assert (await service.client.get(f"{service.api}/secret-stores")).json()["items"] == [item]
    assert (await service.client.post(f"{path}/test")).status_code == 204
    assert (await service.client.patch(path, json={"name": "No condition"})).status_code == 428
    headers = {"if-match": created.headers["etag"]}
    assert (
        await service.client.patch(path, headers=headers, json={"config": {"url": "https://other.example"}})
    ).status_code == 400
    assert (await service.client.patch(path, headers=headers, json={"type": "another"})).status_code == 400
    assert (await service.client.patch(path, headers=headers, json={"profile": "another"})).status_code == 400
    changed = await service.client.patch(
        path, headers=headers, json={"config": {"url": "https://other.example"}, "credential": STORE["credential"]}
    )
    assert changed.status_code == 200 and changed.json()["version"] == 2, changed.text
    assert (await service.client.post(f"{path}/test")).status_code == 204
    assert vault_http.requests[-1].url.host == "other.example"
    assert (await service.client.delete(path, headers=headers)).status_code == 412
    assert (await service.client.delete(path, headers={"if-match": changed.headers["etag"]})).status_code == 204


async def test_store_and_its_external_reference_are_hidden_across_workspaces(service, vault_http):
    store = await create_store(service)
    store_id = store.json()["id"]
    other = await service.client.post(f"{service.organization}/workspaces", json={"name": "Other"})
    assert other.status_code == 201, other.text
    headers = {"x-workspace-id": other.json()["id"]}
    result = await service.client.get(f"{service.api}/secret-stores/{store_id}", headers=headers)
    assert result.status_code == 404
    result = await service.client.post(
        f"{service.api}/egress-credentials", headers=headers, json=external_input(store_id)
    )
    assert result.status_code == 404 and not vault_http.requests


async def test_external_switch_refresh_and_revoke_frees_store(service, vault_http):
    store = await create_store(service)
    store_id = store.json()["id"]
    base = f"{service.api}/egress-credentials"
    payload = external_input(store_id)
    for invalid in (
        {**payload, "value": "extra"},
        {key: value for key, value in payload.items() if key != "secret_ref"},
    ):
        assert (await service.client.post(base, json=invalid)).status_code == 400
    vault_http.value = "invalid\x00token"
    failure = await service.client.post(base, json=payload)
    assert failure.status_code == 400 and failure.json()["error"]["details"]["reason"] == "secret_format_invalid"
    assert "invalid" not in failure.text.replace("invalid_argument", "").replace("secret_format_invalid", "")
    vault_http.value = "initial-external"
    created = await service.client.post(base, json=payload)
    assert created.status_code == 201, created.text
    body = created.json()
    assert body["source"] == "external" and body["secret_store_id"] == store_id
    assert "secret_ref" not in body and "private-secret-path" not in created.text
    credential_id = body["id"]
    path = f"{base}/{credential_id}"
    row, stored = await read_external(service, credential_id)
    assert (
        row.value is None and row.external_tag is not None and "private-secret-path" not in json.dumps(row.secret_ref)
    )
    assert (
        await resolve_external(service.runtime.secret_stores, service.runtime.secret_resolver, row, stored)
    ).value.get_secret_value() == "initial-external"
    store_path = f"{service.api}/secret-stores/{store_id}"
    guarded = await service.client.delete(store_path, headers={"if-match": store.headers["etag"]})
    assert guarded.status_code == 409 and guarded.json()["error"]["details"]["reason"] == "secret_store_in_use"
    unchanged = await service.client.post(f"{path}/refresh")
    assert unchanged.status_code == 202 and unchanged.headers["etag"] == created.headers["etag"]
    assert (await service.client.post(f"{path}/sync")).json() == body
    vault_http.value = "rotated-external"
    refreshed = await service.client.post(f"{path}/refresh")
    assert refreshed.status_code == 202, refreshed.text
    assert refreshed.json()["credential_version"] == 2 and refreshed.headers["etag"] != unchanged.headers["etag"]
    changed, _ = await read_external(service, credential_id)
    assert changed.external_tag != row.external_tag
    async with short_session(service.runtime.storage) as session:
        audit = (
            await session.scalars(select(AuditEventRow).where(AuditEventRow.action == "egress_credential.refresh"))
        ).one()
        assert audit.target_id == credential_id and audit.details == {"credential_version": 2}
    inline = await service.client.put(
        f"{path}/value", headers={"if-match": refreshed.headers["etag"]}, json={"value": "inline-rotation"}
    )
    assert inline.status_code == 202 and inline.json()["source"] == "inline", inline.text
    assert (await service.client.post(f"{path}/refresh")).status_code == 409
    external = await service.client.put(
        f"{path}/value", headers={"if-match": inline.headers["etag"]}, json={"secret_ref": payload["secret_ref"]}
    )
    assert external.status_code == 202 and external.json()["source"] == "external", external.text
    revoked = await service.client.post(f"{path}/revoke", headers={"if-match": external.headers["etag"]})
    assert revoked.status_code == 202 and revoked.json()["secret_store_id"] is None
    assert (await service.client.post(f"{path}/refresh")).status_code == 409
    async with short_session(service.runtime.storage) as session:
        row = await session.get_one(CredentialRow, credential_id)
        assert row.secret_store_id is row.secret_ref is row.external_tag is row.value is None
    assert (await service.client.delete(store_path, headers={"if-match": store.headers["etag"]})).status_code == 204


async def test_refresh_cannot_commit_after_store_change(service, vault_http):
    store = await create_store(service)
    base = f"{service.api}/egress-credentials"
    created = await service.client.post(base, json=external_input(store.json()["id"]))
    assert created.status_code == 201, created.text
    path = f"{base}/{created.json()['id']}"
    reading, release = asyncio.Event(), asyncio.Event()

    async def in_flight():
        reading.set()
        await release.wait()

    vault_http.value = "new-external-value"
    vault_http.before_read = in_flight
    refreshing = asyncio.create_task(service.client.post(f"{path}/refresh"))
    await reading.wait()
    changed = await service.client.patch(
        f"{service.api}/secret-stores/{store.json()['id']}",
        headers={"if-match": store.headers["etag"]},
        json={"enabled": False},
    )
    assert changed.status_code == 200
    release.set()
    superseded = await refreshing
    assert (
        superseded.status_code == 409
        and superseded.json()["error"]["details"]["reason"] == "external_refresh_superseded"
    )
    current, _ = await read_external(service, created.json()["id"])
    assert current.credential_version == 2  # Store disable published its own version.
    assert current.external_tag is not None


async def test_concurrent_resolution_shares_one_read_and_failed_refresh_discards_the_cached_value(service, vault_http):
    store = await create_store(service)
    created = await service.client.post(f"{service.api}/egress-credentials", json=external_input(store.json()["id"]))
    assert created.status_code == 201, created.text
    row, store_row = await read_external(service, created.json()["id"])
    runtime = service.runtime
    vault_http.requests.clear()
    lookup_started = asyncio.Event()
    follower_started = asyncio.Event()
    release_lookup = asyncio.Event()

    async def pause_read():
        lookup_started.set()
        await release_lookup.wait()

    async def resolve(*, bypass_cache=False):
        return await resolve_external(
            runtime.secret_stores, runtime.secret_resolver, row, store_row, bypass_cache=bypass_cache
        )

    async def follow():
        follower_started.set()
        return await resolve()

    vault_http.before_read = pause_read
    async with asyncio.TaskGroup() as tasks:
        leader = tasks.create_task(resolve())
        await lookup_started.wait()
        follower = tasks.create_task(follow())
        await follower_started.wait()
        release_lookup.set()
    assert len(vault_http.requests) == 1
    assert leader.result() == follower.result() == await resolve()
    assert len(vault_http.requests) == 1

    vault_http.status = 503
    with pytest.raises(SecretStoreError, match="secret_store_unavailable"):
        await resolve(bypass_cache=True)
    with pytest.raises(SecretStoreError, match="secret_store_unavailable"):
        await resolve()
    assert len(vault_http.requests) == 3


async def test_external_tag_baseline_update_is_unversioned(service, vault_http):
    store = await create_store(service)
    response = await service.client.post(f"{service.api}/egress-credentials", json=external_input(store.json()["id"]))
    assert response.status_code == 201, response.text
    credential_id = response.json()["id"]
    async with transaction(service.runtime.storage) as session:
        await session.execute(update(CredentialRow).where(CredentialRow.id == credential_id).values(external_tag=None))
    current = await service.client.get(f"{service.api}/egress-credentials/{credential_id}")
    assert current.headers["etag"] == response.headers["etag"]
    assert current.json() == response.json()


@pytest.mark.parametrize(
    "scope", [{}, {"key_prefix_template": "shared"}, {"workspace_bindings": {"ws_a": "shared", "ws_b": "shared/child"}}]
)
def test_operator_profiles_fail_closed_without_disjoint_scope(scope):
    with pytest.raises(ValidationError):
        Secrets(
            profiles={
                "ambient": {"type": "vault_kv2", "config": STORE["config"], "credential": STORE["credential"], **scope}
            }
        )


async def test_profile_is_workspace_scoped_and_immutable(settings, serve, vault_http):
    profile = {"type": "vault_kv2", "config": STORE["config"], "credential": STORE["credential"]}
    settings = settings.model_copy(
        update={
            "secrets": Secrets(
                profiles={
                    "ambient": {**profile, "key_prefix_template": "workspace/{workspace_id}"},
                    "hidden": {**profile, "workspace_bindings": {"ws_other": "workspace/other"}},
                }
            )
        }
    )
    async with serve(settings=settings) as service:
        listed = await service.client.get(f"{service.api}/secret-store-types")
        assert listed.status_code == 200 and listed.json()[0]["profiles"] == ["ambient"], listed.text
        base = f"{service.api}/secret-stores"
        payload = {"type": "vault_kv2", "name": "Shared", "profile": "hidden"}
        assert (await service.client.post(base, json=payload)).status_code == 404
        result = await service.client.post(base, json={**payload, "profile": "ambient"})
        assert result.status_code == 201 and result.json()["config"] == {}, result.text
        headers = {"if-match": result.headers["etag"]}
        path = f"{base}/{result.json()['id']}"
        response = await service.client.patch(path, headers=headers, json={"credential": STORE["credential"]})
        assert (
            response.status_code == 409
            and response.json()["error"]["details"]["reason"] == "secret_store_profile_managed"
        )
        created = await service.client.post(
            f"{service.api}/egress-credentials", json=external_input(result.json()["id"])
        )
        assert created.status_code == 201, created.text
        assert f"/{result.json()['workspace_id']}/" in vault_http.requests[-1].url.path
        row, store = await read_external(service, created.json()["id"])
        vault_http.status = 404
        with pytest.raises(SecretStoreError, match="secret_not_found"):
            await resolve_external(
                service.runtime.secret_stores, service.runtime.secret_resolver, row, store, bypass_cache=True
            )
