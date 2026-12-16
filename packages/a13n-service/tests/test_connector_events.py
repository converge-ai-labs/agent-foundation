"""Signed connector acceptance and native admission against real PostgreSQL."""

import asyncio
import base64
import hmac
import json
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from a13n_harness.providers.connector.composio.events import ComposioEvents
from a13n_harness.providers.connector.contracts import ConnectorProviderError
from a13n_harness.providers.connector.events import Event as SourceEvent
from a13n_harness.providers.connector.events import EventType, EventWebhook
from a13n_service.distribution import OSS
from a13n_service.infra.db import now, short_session, transaction
from a13n_service.infra.errors import ServiceError
from a13n_service.providers.registry import ProviderTypeRef
from a13n_service.resources.connections.credentials import AccountSecret, protect
from a13n_service.resources.connections.tables import ConnectionRow
from a13n_service.resources.connector_providers.webhooks import location, secret
from a13n_service.resources.providers.tables import ConnectorProviderRow
from a13n_service.runs.connector_events import dispatch, ingress, maintenance
from a13n_service.runs.connector_events.tables import EventRow
from a13n_service.runs.connector_events.triggers.operations import perform
from a13n_service.runs.connector_events.triggers.tables import TriggerRow
from a13n_service.runs.tables import InboxEntryRow, SessionRow, ThreadRow
from pydantic import SecretStr
from sqlalchemy import func, select

from .conftest import _signed_in, domain_http
from .test_app_plugin_providers import APP, CORE, installed, set_app_enabled
from .test_connections import composio_connection

pytestmark = pytest.mark.anyio


@pytest.fixture
async def service(runtime):
    async with domain_http(runtime, *OSS.routers) as served:
        yield served


SECRET = "fixture-event-signing-secret"
DEFINITION = EventType(
    key="GITHUB_ISSUE",
    app="github",
    name="New issue",
    version="20261127_00",
    config_schema={"type": "object", "properties": {"repo": {"type": "string"}}, "required": ["repo"]},
    payload_schema={"type": "object", "required": ["number"], "properties": {"number": {"type": "integer"}}},
)


def tag(row):
    return f'"{row["id"]}:{row["version"]}"'


@pytest.fixture
async def source(service, monkeypatch, runs_kit):
    async with provisioned_source(service, monkeypatch, runs_kit) as source:
        yield source


@pytest.fixture
async def app_source(settings, service_app, monkeypatch, runs_kit):
    definition = replace(CORE[ProviderTypeRef(kind="connector", type="composio")], type="testing_connector")
    app = service_app(role="control", settings=settings, apps=(installed(definition),))
    async with app.router.lifespan_context(app), _signed_in(app, app.state.runtime) as service:
        await set_app_enabled(service, True)
        async with provisioned_source(service, monkeypatch, runs_kit, provider_type=definition.type) as source:
            yield source


@asynccontextmanager
async def provisioned_source(service, monkeypatch, runs_kit, *, provider_type="composio"):
    await runs_kit.pause_sweeps(service)
    async with composio_connection(service, monkeypatch, actions=(), provider_type=provider_type) as (_, connection):
        provider_id = connection["connector_provider_id"]
        async with transaction(service.runtime.storage) as db:
            row = await db.get_one(ConnectionRow, connection["id"])
            row.credential = protect(
                service.runtime.keys,
                row.organization_id,
                row.id,
                "credential",
                AccountSecret(account_ref="ca_fixture", correlation=row.id),
            )
            row.status = "ready"
            provider = await db.get_one(ConnectorProviderRow, provider_id)
            provider.event_webhook_id = "wh_fixture"
            provider.event_secret = service.runtime.keys.protect(SECRET.encode(), location(provider)).model_dump(
                mode="json"
            )
            provider.event_config = {
                "url": "https://events.example/api/v1/connector-webhooks/" + provider_id,
                "secret_version": 1,
            }
            await db.flush()
            provider_version = provider.version
        monkeypatch.setattr(ComposioEvents, "event_type", AsyncMock(return_value=DEFINITION))
        monkeypatch.setattr(ComposioEvents, "instances", AsyncMock(return_value=[]))
        monkeypatch.setattr(ComposioEvents, "upsert", AsyncMock(return_value="ti_fixture"))
        monkeypatch.setattr(
            ComposioEvents,
            "webhook",
            AsyncMock(
                return_value=EventWebhook(
                    id="wh_fixture",
                    url="https://events.example/api/v1/connector-webhooks/" + provider_id,
                    secret=SecretStr(SECRET),
                )
            ),
        )
        monkeypatch.setattr(ComposioEvents, "transition", AsyncMock())
        yield SimpleNamespace(
            service=service, provider_id=provider_id, provider_version=provider_version, connection_id=connection["id"]
        )


async def create(source, *, target=None, key="create"):
    service = source.service
    response = await service.client.post(
        service.api + "/connector-triggers",
        headers={"Idempotency-Key": key},
        json={
            "name": "Issues",
            "connection_id": source.connection_id,
            "event_type": DEFINITION.key,
            "parameters": {"repo": "example"},
            "target": target or {"mode": "store_only"},
        },
    )
    assert response.status_code in (200, 201), response.text
    return response.json()


def event(source, source_id="msg_fixture", **changes):
    return SourceEvent.model_validate(
        {
            "source_id": source_id,
            "instance_id": "ti_fixture",
            "account_id": "ca_fixture",
            "user_id": source.connection_id,
            "event_type": DEFINITION.key,
            "occurred_at": "2026-11-27T00:00:00Z",
            "payload": {"number": 1},
            **changes,
        }
    )


async def receive(source, value=None):
    return await ingress.accept(
        source.service.runtime, source.provider_id, source.provider_version, value or event(source)
    )


def signed_callback(source, source_id="msg_fixture"):
    raw = json.dumps(
        {
            "id": source_id,
            "type": "composio.trigger.message",
            "timestamp": "2026-11-27T00:00:00Z",
            "metadata": {
                "trigger_id": "ti_fixture",
                "trigger_slug": DEFINITION.key,
                "connected_account_id": "ca_fixture",
                "user_id": source.connection_id,
            },
            "data": {"number": 1},
        }
    ).encode()
    timestamp = str(int(datetime.now(UTC).timestamp()))
    signature = base64.b64encode(
        hmac.digest(SECRET.encode(), source_id.encode() + b"." + timestamp.encode() + b"." + raw, "sha256")
    ).decode()
    return raw, {"webhook-id": source_id, "webhook-timestamp": timestamp, "webhook-signature": "v1," + signature}


async def new_thread_target(source, runs_kit, scripted_model):
    service = source.service
    agent = await runs_kit.create_agent(service, scripted_model)
    response = await service.client.post(service.workspace + "/service-accounts", json={"name": "Event runner"})
    assert response.status_code == 201, response.text
    principal_id = response.json()["id"]
    response = await service.client.post(service.api + "/sessions", json={"title": "Connector events"})
    assert response.status_code == 201, response.text
    return {
        "mode": "new_thread",
        "principal_id": principal_id,
        "agent_id": agent["id"],
        "session_id": response.json()["id"],
    }


async def test_duplicate_signed_acceptance_and_conflict(source):
    trigger = await create(source)
    await perform(source.service.runtime, trigger["id"])
    ids = await asyncio.gather(*[receive(source) for _ in range(8)])
    assert len(set(ids)) == 1
    with pytest.raises(ServiceError, match="source id reused"):
        await receive(source, event(source, payload={"number": 2}))
    async with short_session(source.service.runtime.storage) as db:
        row = await db.get_one(EventRow, ids[0])
        assert row.state == "stored" and row.payload == {"number": 1}
        assert await db.scalar(select(func.count()).select_from(EventRow)) == 1


async def test_app_disable_keeps_existing_receipt_but_rejects_new_events(app_source):
    source = app_source
    trigger = await create(source)
    await perform(source.service.runtime, trigger["id"])
    service = source.service
    path = f"{service.api}/connector-webhooks/{source.provider_id}"
    body, headers = signed_callback(source)
    accepted = await service.client.post(path, content=body, headers=headers)
    assert accepted.status_code == 204, accepted.text
    async with short_session(service.runtime.storage) as db:
        [event_id] = (await db.scalars(select(EventRow.id))).all()

    await set_app_enabled(service, False)
    duplicate = await service.client.post(path, content=body, headers=headers)
    assert duplicate.status_code == 204, duplicate.text
    assert await receive(source) == event_id
    body, headers = signed_callback(source, "msg_new")
    rejected = await service.client.post(path, content=body, headers=headers)
    assert rejected.status_code == 422, rejected.text
    assert rejected.json()["error"]["code"] == "disabled"
    assert rejected.json()["error"]["details"] == {"app_id": APP}
    async with short_session(source.service.runtime.storage) as db:
        assert (await db.scalars(select(EventRow.id))).all() == [event_id]


@pytest.mark.parametrize("queued", ["create", "enable"])
async def test_app_disable_refuses_queued_connector_operations(app_source, queued):
    source = app_source
    service, runtime = source.service, source.service.runtime
    trigger_id = (await create(source))["id"]
    path = f"{service.api}/connector-triggers/{trigger_id}"

    async def request_transition(action):
        current = await service.client.get(path)
        response = await service.client.post(path + "/" + action, headers={"If-Match": current.headers["etag"]})
        assert response.status_code == 200, response.text

    if queued == "enable":
        await perform(runtime, trigger_id)
        await request_transition("pause")
        await perform(runtime, trigger_id)
        await request_transition("enable")
    ComposioEvents.upsert.reset_mock()
    ComposioEvents.transition.reset_mock()

    await set_app_enabled(service, False)
    await perform(runtime, trigger_id)
    ComposioEvents.upsert.assert_not_awaited()
    ComposioEvents.transition.assert_not_awaited()
    current = (await service.client.get(path)).json()
    assert current["failure"] == "provider_disabled"
    async with short_session(runtime.storage) as db:
        assert (await db.get_one(TriggerRow, trigger_id)).operation_due_at is None
    if queued == "enable":
        await request_transition("retire")
        await perform(runtime, trigger_id)
        ComposioEvents.transition.assert_awaited_once_with("ti_fixture", "retired")


async def test_app_disabled_connection_patch_allows_only_downgrades(app_source):
    service = app_source.service
    path = f"{service.api}/connections/{app_source.connection_id}"
    await set_app_enabled(service, False)
    current = await service.client.get(path)
    for changes in ({"name": "Rename"}, {"enabled": True}, {"archived": False}, {"archived": True, "name": "Rename"}):
        rejected = await service.client.patch(path, json=changes, headers={"If-Match": current.headers["etag"]})
        assert rejected.status_code == 422, rejected.text
        assert rejected.json()["error"]["code"] == "disabled"
        assert rejected.json()["error"]["details"]["app_id"] == APP
    downgrade = await service.client.patch(
        path, json={"enabled": False, "archived": True}, headers={"If-Match": current.headers["etag"]}
    )
    assert downgrade.status_code == 200, downgrade.text
    assert not downgrade.json()["enabled"] and downgrade.json()["archived"]


async def test_remote_identity_cannot_choose_local_authority(source):
    trigger = await create(source)
    await perform(source.service.runtime, trigger["id"])
    for change in ({"account_id": "ca_other"}, {"user_id": "conn_other"}, {"event_type": "OTHER"}):
        with pytest.raises(ServiceError, match="event source mismatch"):
            await receive(source, event(source, **change))
    async with short_session(source.service.runtime.storage) as db:
        assert await db.scalar(select(func.count()).select_from(EventRow)) == 0


async def test_concurrent_dispatch_ignores_trigger_pause_and_uses_snapshot(source, runs_kit, scripted_model):
    target = await new_thread_target(source, runs_kit, scripted_model)
    trigger = await create(source, target=target)
    assert trigger["target"]["agent_revision_id"]
    await perform(source.service.runtime, trigger["id"])
    event_id = await receive(source)
    path = source.service.api + "/connector-triggers/" + trigger["id"]
    current = await source.service.client.get(path)
    paused = await source.service.client.post(path + "/pause", headers={"If-Match": current.headers["etag"]})
    assert paused.status_code == 200, paused.text
    await asyncio.gather(*[dispatch.deliver(source.service.runtime, event_id) for _ in range(4)])
    async with short_session(source.service.runtime.storage) as db:
        row = await db.get_one(EventRow, event_id)
        assert row.state == "submitted", row.failure
        thread = await db.get_one(ThreadRow, row.thread_id)
        assert thread.app_id is None
        assert (
            await db.scalar(
                select(func.count()).select_from(InboxEntryRow).where(InboxEntryRow.thread_id == row.thread_id)
            )
            == 1
        )
    later = await receive(source, event(source, "msg_later"))
    incompatible = await receive(source, event(source, "msg_ignored_schema", payload={"number": "invalid"}))
    async with short_session(source.service.runtime.storage) as db:
        assert (await db.get_one(EventRow, later)).state == "ignored"
        assert (await db.get_one(EventRow, incompatible)).state == "ignored"
    assert await receive(source) == event_id


async def test_callback_before_create_response_uses_provisioning_target(source, runs_kit, scripted_model):
    target = await new_thread_target(source, runs_kit, scripted_model)
    trigger = await create(source, target=target)
    event_id = await receive(source)
    await perform(source.service.runtime, trigger["id"])
    path = source.service.api + "/connector-triggers/" + trigger["id"]
    current = await source.service.client.get(path)
    changed = await source.service.client.patch(
        path, headers={"If-Match": current.headers["etag"]}, json={"target": {"mode": "store_only"}}
    )
    assert changed.status_code == 200, changed.text
    await maintenance.associate(source.service.runtime)
    await dispatch.deliver(source.service.runtime, event_id)
    async with short_session(source.service.runtime.storage) as db:
        row = await db.get_one(EventRow, event_id)
        assert row.state == "submitted", row.failure
        assert row.snapshot["target"]["principal_id"] == target["principal_id"]


async def test_revoked_service_account_cannot_use_saved_authority(source, runs_kit, scripted_model):
    target = await new_thread_target(source, runs_kit, scripted_model)
    trigger = await create(source, target=target)
    await perform(source.service.runtime, trigger["id"])
    event_id = await receive(source)
    path = source.service.workspace + "/service-accounts/" + target["principal_id"]
    current = await source.service.client.get(path)
    response = await source.service.client.patch(
        path, json={"status": "disabled"}, headers={"If-Match": current.headers["etag"]}
    )
    assert response.status_code == 200, response.text
    await dispatch.deliver(source.service.runtime, event_id)
    async with short_session(source.service.runtime.storage) as db:
        row = await db.get_one(EventRow, event_id)
        assert row.state == "failed" and row.inbox_id is None


async def test_inbox_failure_rolls_back_thread_and_event_receipt(source, runs_kit, scripted_model, monkeypatch):
    from a13n_service.runs import submit

    target = await new_thread_target(source, runs_kit, scripted_model)
    trigger = await create(source, target=target)
    await perform(source.service.runtime, trigger["id"])
    event_id = await receive(source)
    original = submit.create_thread_in_transaction

    async def fail(*args, **kwargs):
        await original(*args, **kwargs)
        raise TimeoutError("commit interrupted")

    monkeypatch.setattr(submit, "create_thread_in_transaction", fail)
    await dispatch.deliver(source.service.runtime, event_id)
    async with short_session(source.service.runtime.storage) as db:
        row = await db.get_one(EventRow, event_id)
        assert row.state == "pending" and row.inbox_id is None
        assert await db.scalar(select(func.count()).select_from(ThreadRow)) == 0
    monkeypatch.setattr(submit, "create_thread_in_transaction", original)
    async with transaction(source.service.runtime.storage) as db:
        row = await db.get_one(EventRow, event_id)
        row.due_at = await now(db)
    await dispatch.deliver(source.service.runtime, event_id)
    async with short_session(source.service.runtime.storage) as db:
        assert (await db.get_one(EventRow, event_id)).state == "submitted"


@pytest.mark.parametrize("credential", ["unrelated", "run"])
async def test_http_signature_rejects_tampering_stale_timestamp_and_bearer_confusion(
    source, scripted_model, runs_kit, credential
):
    trigger = await create(source)
    await perform(source.service.runtime, trigger["id"])
    raw, headers = signed_callback(source)
    token = "this-is-not-a-service-key"
    if credential == "run":
        from a13n_service.infra.platform import PLATFORM_GROUPS
        from a13n_service.runs.platform_tokens import issue

        from .test_platform_tools import lease_for

        lease, _, _ = await lease_for(source.service, scripted_model, runs_kit)
        token = await issue(source.service.runtime, lease, frozenset(PLATFORM_GROUPS))
    headers["Authorization"] = "Bearer " + token
    path = source.service.api + "/connector-webhooks/" + source.provider_id
    unsigned = await source.service.client.post(path, content=raw, headers={"Authorization": "Bearer " + token})
    assert unsigned.status_code == 401, unsigned.text
    async with short_session(source.service.runtime.storage) as db:
        assert await db.scalar(select(func.count()).select_from(EventRow)) == 0
    result = await source.service.client.post(path, content=raw, headers=headers)
    assert result.status_code == 204, result.text
    assert (await source.service.client.post(path, content=raw + b" ", headers=headers)).status_code == 401
    assert (
        await source.service.client.post(path, content=raw, headers={**headers, "webhook-timestamp": "1"})
    ).status_code == 401
    assert (await source.service.client.get(path, headers=headers)).status_code == (403 if credential == "run" else 401)


async def test_payload_failure_is_saved_and_not_submitted(source):
    trigger = await create(source)
    await perform(source.service.runtime, trigger["id"])
    event_id = await receive(source, event(source, payload={"number": "wrong"}))
    async with short_session(source.service.runtime.storage) as db:
        row = await db.get_one(EventRow, event_id)
        assert row.state == "failed" and row.failure == "event_payload_schema_mismatch"


async def test_retention_keeps_deduplication_after_payload_expiry(source, monkeypatch):
    trigger = await create(source)
    await perform(source.service.runtime, trigger["id"])
    event_id = await receive(source)
    monkeypatch.setattr(maintenance, "now", AsyncMock(return_value=datetime.now(UTC) + timedelta(days=8)))
    await maintenance.cleanup(source.service.runtime)
    assert await receive(source) == event_id
    async with short_session(source.service.runtime.storage) as db:
        row = await db.get_one(EventRow, event_id)
        assert row.payload is None and row.digest


async def test_create_replay_and_duplicate_subscription(source):
    first = await create(source)
    assert (await create(source))["id"] == first["id"]
    response = await source.service.client.post(
        source.service.api + "/connector-triggers",
        headers={"Idempotency-Key": "second"},
        json={
            "name": "Other",
            "connection_id": source.connection_id,
            "event_type": DEFINITION.key,
            "parameters": {"repo": "example"},
        },
    )
    assert response.status_code == 409, response.text


@pytest.mark.parametrize(
    "error",
    [
        TimeoutError(),
        ConnectorProviderError("provider_unavailable", retryable=True, outcome_unknown=True, http_status=503),
        ValueError("invalid creation response"),
    ],
)
async def test_unknown_upstream_creation_cannot_adopt_a_matching_subscription(source, monkeypatch, error):
    from a13n_harness.providers.connector.events import EventInstance

    trigger = await create(source)
    unknown = AsyncMock(side_effect=error)
    monkeypatch.setattr(ComposioEvents, "upsert", unknown)
    await perform(source.service.runtime, trigger["id"])
    monkeypatch.setattr(
        ComposioEvents,
        "instances",
        AsyncMock(
            return_value=[
                EventInstance(
                    id="ti_fixture",
                    account_id="ca_fixture",
                    user_id=source.connection_id,
                    event_type=DEFINITION.key,
                    config={"repo": "example"},
                    disabled=False,
                    version=DEFINITION.version,
                )
            ]
        ),
    )
    async with transaction(source.service.runtime.storage) as db:
        row = await db.get_one(TriggerRow, trigger["id"])
        row.operation_due_at = await now(db)
    await perform(source.service.runtime, trigger["id"])
    assert unknown.await_count == 1
    async with short_session(source.service.runtime.storage) as db:
        row = await db.get_one(TriggerRow, trigger["id"])
        assert row.remote_id is None and row.failure == "subscription_creation_unconfirmed"
    ComposioEvents.transition.assert_not_awaited()
    path = source.service.api + "/connector-triggers/" + trigger["id"]
    current = await source.service.client.get(path)
    assert not current.json()["retryable"]
    retry = await source.service.client.post(path + "/reconcile", headers={"If-Match": current.headers["etag"]})
    assert retry.status_code == 409
    retired = await source.service.client.post(path + "/retire", headers={"If-Match": current.headers["etag"]})
    assert retired.status_code == 200
    await perform(source.service.runtime, trigger["id"])
    ComposioEvents.transition.assert_not_awaited()


async def test_pause_during_create_preserves_remote_cleanup_and_accepted_event(source, monkeypatch):
    trigger = await create(source)
    entered, finish = asyncio.Event(), asyncio.Event()

    async def upsert(*args):
        entered.set()
        await finish.wait()
        return "ti_fixture"

    monkeypatch.setattr(ComposioEvents, "upsert", upsert)
    task = asyncio.create_task(perform(source.service.runtime, trigger["id"]))
    await entered.wait()
    path = source.service.api + "/connector-triggers/" + trigger["id"]
    current = await source.service.client.get(path)
    response = await source.service.client.post(path + "/pause", headers={"If-Match": current.headers["etag"]})
    assert response.status_code == 200, response.text
    finish.set()
    await task
    await perform(source.service.runtime, trigger["id"])
    ComposioEvents.transition.assert_awaited_once_with("ti_fixture", "paused")
    current = (await source.service.client.get(path)).json()
    assert current["state"] == "paused" and current["operation_kind"] is None


async def test_api_key_rotation_proves_same_webhook_and_preserves_signing_key(source, monkeypatch):
    path = source.service.api + "/connector-providers/" + source.provider_id
    before = await source.service.client.get(path)
    result = await source.service.client.patch(
        path, headers={"If-Match": before.headers["etag"]}, json={"credential": {"api_key": "rotated-project-key"}}
    )
    assert result.status_code == 200, result.text
    async with short_session(source.service.runtime.storage) as db:
        provider = await db.get_one(ConnectorProviderRow, source.provider_id)
        assert secret(source.service.runtime, provider) == SECRET
    monkeypatch.setattr(
        ComposioEvents,
        "webhook",
        AsyncMock(
            return_value=EventWebhook(id="wh_other_project", url="https://events.example", secret=SecretStr("other"))
        ),
    )
    rejected = await source.service.client.patch(
        path, headers={"If-Match": result.headers["etag"]}, json={"credential": {"api_key": "other-project-key"}}
    )
    assert rejected.status_code == 409, rejected.text
    assert rejected.json()["error"]["details"]["reason"] == "event_project_changed"


async def test_remote_retry_is_bounded_and_manually_recoverable(source, monkeypatch):
    trigger = await create(source)
    monkeypatch.setattr(ComposioEvents, "instances", AsyncMock(side_effect=TimeoutError))
    limit = source.service.runtime.settings.connector_events.max_attempts
    for _ in range(limit + 1):
        async with transaction(source.service.runtime.storage) as db:
            row = await db.get_one(TriggerRow, trigger["id"])
            row.operation_due_at = await now(db)
        await perform(source.service.runtime, trigger["id"])
    assert ComposioEvents.instances.await_count == limit
    ComposioEvents.upsert.assert_not_awaited()
    path = source.service.api + "/connector-triggers/" + trigger["id"]
    current = await source.service.client.get(path)
    retry = await source.service.client.post(path + "/reconcile", headers={"If-Match": current.headers["etag"]})
    assert retry.status_code == 200, retry.text
    assert retry.json()["operation_kind"] == "create"


async def test_event_immutability_and_payload_cleanup(source):
    from sqlalchemy.exc import DBAPIError

    trigger = await create(source)
    await perform(source.service.runtime, trigger["id"])
    event_id = await receive(source)
    for changes in (
        {"payload": {"number": 2}},
        {"source_id": "forged"},
        {"snapshot": {"target": {"mode": "new_thread"}}},
    ):
        with pytest.raises(DBAPIError, match="immutable"):
            async with transaction(source.service.runtime.storage) as db:
                row = await db.get_one(EventRow, event_id)
                for key, value in changes.items():
                    setattr(row, key, value)
                await db.flush()


async def test_etag_required_and_event_body_bound(source):
    trigger = await create(source)
    path = source.service.api + "/connector-triggers/" + trigger["id"]
    response = await source.service.client.post(path + "/pause")
    assert response.status_code == 428, response.text
    response = await source.service.client.patch(path, headers={"If-Match": '"stale:1"'}, json={"name": "changed"})
    assert response.status_code == 412, response.text
    response = await source.service.client.post(
        source.service.api + "/connector-webhooks/" + source.provider_id,
        content=b"x" * (source.service.runtime.settings.connector_events.body_bytes + 1),
    )
    assert response.status_code == 413, response.text


async def test_disconnected_account_pauses_subscription(source):
    from a13n_service.runs.connector_events.triggers.operations import check_bindings

    trigger = await create(source)
    await perform(source.service.runtime, trigger["id"])
    async with transaction(source.service.runtime.storage) as db:
        row = await db.get_one(ConnectionRow, source.connection_id)
        row.credential = None
        row.status = "pending"
    await check_bindings(source.service.runtime)
    async with short_session(source.service.runtime.storage) as db:
        row = await db.get_one(TriggerRow, trigger["id"])
        assert row.state == "paused" and row.failure == "connection_changed"


async def test_management_scope_and_unmatched_visibility(source):
    from a13n_service.runs.connector_events import service as history
    from a13n_service.runs.connector_events.triggers import service as triggers
    from a13n_service.runs.connector_events.triggers.schemas import TriggerUpdate
    from a13n_service.tenancy.authorize import BUILT_IN_ROLES, Grant, Principal

    service = source.service
    trigger = await create(source)
    viewer = Principal(
        service.tenant.principal_id,
        "user",
        (Grant(service.tenant.organization_id, service.tenant.workspace_id, BUILT_IN_ROLES["viewer"]),),
    )
    assert (await triggers.get(service.runtime, viewer, service.tenant.workspace_id, trigger["id"])).id == trigger["id"]
    with pytest.raises(ServiceError) as denied:
        await triggers.update(
            service.runtime,
            viewer,
            service.tenant.workspace_id,
            trigger["id"],
            TriggerUpdate(name="changed"),
            if_match=tag(trigger),
        )
    assert denied.value.code == "forbidden"
    event_id = await receive(source)
    with pytest.raises(ServiceError) as hidden:
        await history.get(service.runtime, viewer, service.tenant.workspace_id, event_id)
    assert hidden.value.code == "forbidden"
    listing = await history.list_events(
        service.runtime, viewer, service.tenant.workspace_id, trigger_id=None, cursor=None, limit=10
    )
    assert listing.items == []


async def test_backlog_capacity_and_unmatched_deadline(source, monkeypatch):
    original = source.service.runtime
    config = original.settings.connector_events.model_copy(update={"unmatched_per_provider": 1})
    runtime = replace(original, settings=original.settings.model_copy(update={"connector_events": config}))
    event_id = await ingress.accept(runtime, source.provider_id, source.provider_version, event(source))
    with pytest.raises(ServiceError) as full:
        await ingress.accept(runtime, source.provider_id, source.provider_version, event(source, "msg_second"))
    assert full.value.code == "rate_limited"
    monkeypatch.setattr(maintenance, "now", AsyncMock(return_value=datetime.now(UTC) + timedelta(minutes=10)))
    await maintenance.associate(source.service.runtime)
    async with short_session(source.service.runtime.storage) as db:
        row = await db.get_one(EventRow, event_id)
        assert row.state == "failed" and row.failure == "trigger_mapping_unavailable"


async def test_rotation_timeout_recovers_current_key_without_second_rotation(source, monkeypatch):
    from a13n_service.resources.connector_providers import webhooks

    from .test_connections import admin

    runtime = source.service.runtime
    config = runtime.settings.connector_events.model_copy(update={"public_url": "https://events.example"})
    runtime = replace(runtime, settings=runtime.settings.model_copy(update={"connector_events": config}))
    remote = AsyncMock(side_effect=TimeoutError)
    monkeypatch.setattr(ComposioEvents, "configure_webhook", remote)
    with pytest.raises(ServiceError) as failure:
        await webhooks.configure(
            runtime,
            admin(source.service),
            source.service.tenant.workspace_id,
            source.provider_id,
            if_match=f'"{source.provider_id}:{source.provider_version}"',
            rotate=True,
        )
    assert failure.value.code == "unavailable"
    async with transaction(runtime.storage) as db:
        provider = await db.get_one(ConnectorProviderRow, source.provider_id)
        provider.event_operation = {**provider.event_operation, "deadline": datetime.now(UTC).isoformat()}
    recovered = AsyncMock(
        return_value=EventWebhook(
            id="wh_fixture",
            url="https://events.example/api/v1/connector-webhooks/" + source.provider_id,
            secret=SecretStr("rotated-after-timeout"),
        )
    )
    monkeypatch.setattr(ComposioEvents, "configure_webhook", recovered)
    await webhooks.recover(runtime)
    assert recovered.await_args.kwargs == {"rotate": False}
    async with short_session(runtime.storage) as db:
        provider = await db.get_one(ConnectorProviderRow, source.provider_id)
        assert provider.event_operation is None
        assert secret(runtime, provider) == "rotated-after-timeout"


async def test_history_paginates_newest_first_and_binds_filter(source):
    trigger = await create(source)
    await perform(source.service.runtime, trigger["id"])
    first = await receive(source, event(source, source_id="msg_first"))
    second = await receive(source, event(source, source_id="msg_second"))
    client, api = source.service.client, source.service.api
    response = await client.get(api + "/connector-events", params={"limit": 1, "trigger_id": trigger["id"]})
    assert response.status_code == 200, response.text
    page = response.json()
    assert [item["id"] for item in page["items"]] == [second]
    response = await client.get(
        api + "/connector-events", params={"limit": 1, "trigger_id": trigger["id"], "cursor": page["next_cursor"]}
    )
    assert response.status_code == 200, response.text
    assert [item["id"] for item in response.json()["items"]] == [first]
    assert response.json()["next_cursor"] is None
    response = await client.get(api + "/connector-events", params={"cursor": page["next_cursor"]})
    assert response.status_code == 400


@pytest.mark.parametrize("manual", [False, True])
async def test_query_failure_never_authorizes_adopting_an_existing_subscription(source, monkeypatch, manual):
    from a13n_harness.providers.connector.events import EventInstance

    trigger = await create(source)
    remote = EventInstance(
        id="ti_owned_elsewhere",
        account_id="ca_fixture",
        user_id=source.connection_id,
        event_type=DEFINITION.key,
        config={"repo": "example"},
        disabled=True,
        version=DEFINITION.version,
    )
    monkeypatch.setattr(ComposioEvents, "instances", AsyncMock(side_effect=[TimeoutError(), [remote]]))
    await perform(source.service.runtime, trigger["id"])
    path = source.service.api + "/connector-triggers/" + trigger["id"]
    current = await source.service.client.get(path)
    if manual:
        response = await source.service.client.post(path + "/reconcile", headers={"If-Match": current.headers["etag"]})
        assert response.status_code == 200, response.text
        assert response.json()["operation_kind"] == "create"
    else:
        async with transaction(source.service.runtime.storage) as db:
            row = await db.get_one(TriggerRow, trigger["id"])
            row.operation_due_at = await now(db)
    await perform(source.service.runtime, trigger["id"])
    current = await source.service.client.get(path)
    assert current.json()["remote_id"] is None
    assert current.json()["failure"] == "subscription_owned_elsewhere"
    assert not current.json()["retryable"]
    response = await source.service.client.post(path + "/retire", headers={"If-Match": current.headers["etag"]})
    assert response.status_code == 200, response.text
    await perform(source.service.runtime, trigger["id"])
    ComposioEvents.upsert.assert_not_awaited()
    ComposioEvents.transition.assert_not_awaited()


@pytest.mark.parametrize("command,reenable", [("pause", False), ("retire", False), ("pause", True)])
async def test_creation_callbacks_respect_local_stop_time(
    source, monkeypatch, runs_kit, scripted_model, command, reenable
):
    target = await new_thread_target(source, runs_kit, scripted_model)
    trigger = await create(source, target=target)
    entered, finish = asyncio.Event(), asyncio.Event()

    async def upsert(*args):
        entered.set()
        await finish.wait()
        return "ti_fixture"

    monkeypatch.setattr(ComposioEvents, "upsert", upsert)
    runtime = source.service.runtime
    task = asyncio.create_task(perform(runtime, trigger["id"]))
    try:
        await asyncio.wait_for(entered.wait(), 10)
        before = await receive(source, event(source, "msg_before_stop"))
        path = source.service.api + "/connector-triggers/" + trigger["id"]
        current = await source.service.client.get(path)
        stopped = await source.service.client.post(path + "/" + command, headers={"If-Match": current.headers["etag"]})
        assert stopped.status_code == 200, stopped.text
        after = await receive(source, event(source, "msg_after_stop"))
    finally:
        finish.set()
        await task
    await perform(runtime, trigger["id"])
    if reenable:
        current = await source.service.client.get(path)
        enabled = await source.service.client.post(path + "/enable", headers={"If-Match": current.headers["etag"]})
        assert enabled.status_code == 200, enabled.text
        await perform(runtime, trigger["id"])
    await maintenance.associate(runtime)
    await dispatch.deliver(runtime, before)
    await dispatch.deliver(runtime, after)
    async with short_session(runtime.storage) as db:
        accepted = await db.get_one(EventRow, before)
        ignored = await db.get_one(EventRow, after)
        row = await db.get_one(TriggerRow, trigger["id"])
        assert accepted.created_at < row.provisioning_stopped_at <= ignored.created_at
        assert accepted.state == "submitted" and accepted.thread_id is not None
        assert ignored.state == "ignored" and ignored.thread_id is None


@pytest.mark.parametrize("sweep_first", [False, True])
async def test_cancelled_final_attempt_is_visible_and_recoverable(source, monkeypatch, sweep_first):
    from a13n_service.runs.connector_events.triggers.operations import maintain

    trigger = await create(source)
    runtime = source.service.runtime
    await perform(runtime, trigger["id"])
    path = source.service.api + "/connector-triggers/" + trigger["id"]
    current = await source.service.client.get(path)
    response = await source.service.client.post(path + "/pause", headers={"If-Match": current.headers["etag"]})
    assert response.status_code == 200
    async with transaction(runtime.storage) as db:
        row = await db.get_one(TriggerRow, trigger["id"])
        row.operation_attempts = runtime.settings.connector_events.max_attempts - 1
        row.failure = "old_failure"
    monkeypatch.setattr(ComposioEvents, "transition", AsyncMock(side_effect=asyncio.CancelledError))
    with pytest.raises(asyncio.CancelledError):
        await perform(runtime, trigger["id"])
    current = await source.service.client.get(path)
    assert current.json()["failure"] is None and not current.json()["retryable"]
    blocked = await source.service.client.post(path + "/reconcile", headers={"If-Match": current.headers["etag"]})
    assert blocked.status_code == 409
    async with transaction(runtime.storage) as db:
        row = await db.get_one(TriggerRow, trigger["id"])
        row.operation_due_at = await now(db) - timedelta(seconds=1)
    if sweep_first:
        await maintain(runtime)
    current = await source.service.client.get(path)
    assert current.json()["retryable"]
    if sweep_first:
        assert current.json()["failure"] == "upstream_operation_unconfirmed"
    response = await source.service.client.post(path + "/reconcile", headers={"If-Match": current.headers["etag"]})
    assert response.status_code == 200, response.text
    monkeypatch.setattr(ComposioEvents, "transition", AsyncMock())
    await perform(runtime, trigger["id"])
    current = await source.service.client.get(path)
    assert current.json()["operation_kind"] is None
    ComposioEvents.transition.assert_awaited_once_with("ti_fixture", "paused")


async def test_interrupted_creation_becomes_unconfirmed_without_reissuing_request(source, monkeypatch):
    from a13n_service.runs.connector_events.triggers.operations import maintain

    trigger = await create(source)
    runtime = source.service.runtime
    monkeypatch.setattr(ComposioEvents, "upsert", AsyncMock(side_effect=asyncio.CancelledError))
    with pytest.raises(asyncio.CancelledError):
        await perform(runtime, trigger["id"])
    async with transaction(runtime.storage) as db:
        row = await db.get_one(TriggerRow, trigger["id"])
        assert row.operation_kind == "create_unconfirmed" and row.failure is None
        row.operation_due_at = await now(db)
    await maintain(runtime)
    await maintain(runtime)
    current = await source.service.client.get(source.service.api + "/connector-triggers/" + trigger["id"])
    assert current.json()["failure"] == "subscription_creation_unconfirmed"
    assert current.json()["remote_id"] is None and not current.json()["retryable"]
    assert ComposioEvents.upsert.await_count == 1
    ComposioEvents.transition.assert_not_awaited()


async def test_webhook_final_attempt_must_expire_before_manual_recovery(source, monkeypatch):
    from a13n_service.resources.connector_providers import webhooks

    from .test_connections import admin

    original = source.service.runtime
    config = original.settings.connector_events.model_copy(
        update={"public_url": "https://events.example", "max_attempts": 1}
    )
    runtime = replace(original, settings=original.settings.model_copy(update={"connector_events": config}))
    actor = admin(source.service)
    workspace_id = source.service.tenant.workspace_id
    remote = AsyncMock(side_effect=asyncio.CancelledError)
    monkeypatch.setattr(ComposioEvents, "configure_webhook", remote)
    with pytest.raises(asyncio.CancelledError):
        await webhooks.configure(
            runtime,
            actor,
            workspace_id,
            source.provider_id,
            if_match=f'"{source.provider_id}:{source.provider_version}"',
            rotate=True,
        )
    current = await webhooks.get(runtime, actor, workspace_id, source.provider_id)
    assert not current.retryable
    with pytest.raises(ServiceError, match="operation in progress"):
        await webhooks.configure(
            runtime, actor, workspace_id, source.provider_id, if_match=f'"{source.provider_id}:{current.version}"'
        )
    async with transaction(runtime.storage) as db:
        row = await db.get_one(ConnectorProviderRow, source.provider_id)
        row.event_operation = {**row.event_operation, "deadline": (await now(db) - timedelta(seconds=1)).isoformat()}
    await webhooks.recover(runtime)
    current = await webhooks.get(runtime, actor, workspace_id, source.provider_id)
    assert current.retryable and current.failure == "upstream_operation_unconfirmed"
    remote.side_effect = None
    remote.return_value = EventWebhook(id="wh_fixture", url=current.url, secret=SecretStr(SECRET))
    recovered = await webhooks.configure(
        runtime,
        actor,
        workspace_id,
        source.provider_id,
        if_match=f'"{source.provider_id}:{current.version}"',
        rotate=True,
    )
    assert recovered.failure is None and recovered.operation is None
    assert remote.await_args.kwargs == {"rotate": False}


@pytest.mark.parametrize("retryable,manual", [(True, False), (True, True), (False, True)])
async def test_definite_creation_rejection_preserves_safe_recovery(source, monkeypatch, retryable, manual):
    runtime = source.service.runtime
    trigger = await create(source)
    rejected = ConnectorProviderError(
        "rate_limited" if retryable else "provider_rejected",
        retryable=retryable,
        outcome_unknown=False,
        retry_after_seconds=30 if retryable else None,
        http_status=429 if retryable else 400,
    )
    upsert = AsyncMock(side_effect=[rejected, "ti_fixture"])
    monkeypatch.setattr(ComposioEvents, "upsert", upsert)
    await perform(runtime, trigger["id"])
    path = source.service.api + "/connector-triggers/" + trigger["id"]
    current = await source.service.client.get(path)
    assert current.json()["failure"] == rejected.code
    assert current.json()["operation_kind"] == "create" and current.json()["retryable"]
    async with short_session(runtime.storage) as db:
        row = await db.get_one(TriggerRow, trigger["id"])
        assert row.remote_id is None
        if retryable:
            assert row.operation_attempts == 1
            assert row.operation_due_at >= row.updated_at + timedelta(seconds=29)
        else:
            assert row.operation_attempts == runtime.settings.connector_events.max_attempts
            assert row.operation_due_at is None
    await perform(runtime, trigger["id"])
    assert upsert.await_count == 1
    if manual:
        recovered = await source.service.client.post(path + "/reconcile", headers={"If-Match": current.headers["etag"]})
        assert recovered.status_code == 200, recovered.text
        assert recovered.json()["operation_kind"] == "create"
    else:
        async with transaction(runtime.storage) as db:
            row = await db.get_one(TriggerRow, trigger["id"])
            row.operation_due_at = await now(db)
    await perform(runtime, trigger["id"])
    current = await source.service.client.get(path)
    assert current.json()["remote_id"] == "ti_fixture" and current.json()["operation_kind"] is None
    assert upsert.await_count == 2 and ComposioEvents.instances.await_count == 2


async def test_creation_rejection_retry_still_checks_for_another_owner(source, monkeypatch):
    from a13n_harness.providers.connector.events import EventInstance

    trigger = await create(source)
    runtime = source.service.runtime
    monkeypatch.setattr(
        ComposioEvents, "upsert", AsyncMock(side_effect=ConnectorProviderError("rate_limited", retryable=True))
    )
    await perform(runtime, trigger["id"])
    monkeypatch.setattr(
        ComposioEvents,
        "instances",
        AsyncMock(
            return_value=[
                EventInstance(
                    id="ti_other_owner",
                    account_id="ca_fixture",
                    user_id=source.connection_id,
                    event_type=DEFINITION.key,
                    config={"repo": "example"},
                    disabled=True,
                    version=DEFINITION.version,
                )
            ]
        ),
    )
    async with transaction(runtime.storage) as db:
        row = await db.get_one(TriggerRow, trigger["id"])
        row.operation_due_at = await now(db)
    await perform(runtime, trigger["id"])
    async with short_session(runtime.storage) as db:
        row = await db.get_one(TriggerRow, trigger["id"])
        assert row.remote_id is None and row.failure == "subscription_owned_elsewhere"
    assert ComposioEvents.upsert.await_count == 1
    ComposioEvents.transition.assert_not_awaited()


async def test_error_after_acknowledged_creation_cannot_make_it_repeatable(source, monkeypatch):
    from contextlib import asynccontextmanager

    from a13n_service.runs.connector_events.triggers import operations

    original = operations.open_events

    @asynccontextmanager
    async def fail_on_close(*args):
        async with original(*args) as adapter:
            yield adapter
        raise ConnectorProviderError("rate_limited", retryable=True, outcome_unknown=False)

    monkeypatch.setattr(operations, "open_events", fail_on_close)
    trigger = await create(source)
    await perform(source.service.runtime, trigger["id"])
    async with short_session(source.service.runtime.storage) as db:
        row = await db.get_one(TriggerRow, trigger["id"])
        assert row.operation_kind == "create_unconfirmed"
        assert row.failure == "subscription_creation_unconfirmed" and row.operation_due_at is None
    assert ComposioEvents.upsert.await_count == 1


async def existing_thread_target(source, runs_kit, scripted_model):
    target = await new_thread_target(source, runs_kit, scripted_model)
    receipt = await runs_kit.start_thread(
        source.service, {"id": target["agent_id"]}, "Existing conversation", session_id=target.pop("session_id")
    )
    return {**target, "mode": "thread", "thread_id": receipt["thread"]["id"]}


async def test_new_threads_share_explicit_session(source, runs_kit, scripted_model):
    target = await new_thread_target(source, runs_kit, scripted_model)
    trigger = await create(source, target=target)
    await perform(source.service.runtime, trigger["id"])
    ids = [await receive(source, event(source, f"msg_{i}")) for i in range(2)]
    await asyncio.gather(*(dispatch.deliver(source.service.runtime, id) for id in ids))
    async with short_session(source.service.runtime.storage) as db:
        events = list(await db.scalars(select(EventRow).where(EventRow.id.in_(ids))))
        assert all(row.state == "submitted" for row in events)
        assert len({row.thread_id for row in events}) == 2
        threads = list(await db.scalars(select(ThreadRow)))
        assert {row.session_id for row in threads} == {target["session_id"]}
        assert await db.scalar(select(func.count()).select_from(SessionRow)) == 1
        entries = list(await db.scalars(select(InboxEntryRow)))
        assert all(row.delivery == "next_run" for row in entries)


async def test_existing_thread_queues_each_event_once_and_keeps_original_target(source, runs_kit, scripted_model):
    target = await existing_thread_target(source, runs_kit, scripted_model)
    trigger = await create(source, target=target)
    await perform(source.service.runtime, trigger["id"])
    ids = [await receive(source, event(source, f"msg_{i}")) for i in range(2)]
    path = source.service.api + "/connector-triggers/" + trigger["id"]
    current = await source.service.client.get(path)
    changed = await source.service.client.patch(
        path, headers={"If-Match": current.headers["etag"]}, json={"target": {"mode": "store_only"}}
    )
    assert changed.status_code == 200, changed.text
    await asyncio.gather(*(dispatch.deliver(source.service.runtime, id) for id in ids * 3))
    async with short_session(source.service.runtime.storage) as db:
        events = list(await db.scalars(select(EventRow).where(EventRow.id.in_(ids))))
        assert all(row.state == "submitted" and row.thread_id == target["thread_id"] for row in events)
        assert len({row.inbox_id for row in events}) == 2
        entries = list(
            await db.scalars(select(InboxEntryRow).where(InboxEntryRow.id.in_([e.inbox_id for e in events])))
        )
        assert all(row.delivery == "next_run" and row.assigned_run_id is None for row in entries)
        assert await db.scalar(select(func.count()).select_from(ThreadRow)) == 1
        assert await db.scalar(select(func.count()).select_from(SessionRow)) == 1


async def test_existing_thread_delivery_rollback_and_manual_retry(source, runs_kit, scripted_model, monkeypatch):
    from a13n_service.runs import submit
    from a13n_service.runs.connector_events import service as events

    target = await existing_thread_target(source, runs_kit, scripted_model)
    trigger = await create(source, target=target)
    await perform(source.service.runtime, trigger["id"])
    event_id = await receive(source)
    original = submit.submit_message_in_transaction

    async def fail(*args, **kwargs):
        await original(*args, **kwargs)
        raise TimeoutError("commit interrupted")

    monkeypatch.setattr(submit, "submit_message_in_transaction", fail)
    await dispatch.deliver(source.service.runtime, event_id)
    async with transaction(source.service.runtime.storage) as db:
        row = await db.get_one(EventRow, event_id)
        assert row.state == "pending" and row.inbox_id is None
        assert await db.scalar(select(func.count()).select_from(InboxEntryRow)) == 1
        # Exhaustion remains manually recoverable for either execution mode.
        row.state = "failed"
        await db.flush()
        assert events.retryable(row)
        version = row.version
    monkeypatch.setattr(submit, "submit_message_in_transaction", original)
    result = await source.service.client.post(
        source.service.api + f"/connector-events/{event_id}/retry",
        headers={"If-Match": f'"{event_id}:{version}"'},
    )
    assert result.status_code == 200, result.text
    await dispatch.deliver(source.service.runtime, event_id)
    async with short_session(source.service.runtime.storage) as db:
        row = await db.get_one(EventRow, event_id)
        assert row.state == "submitted" and row.thread_id == target["thread_id"]
        assert await db.scalar(select(func.count()).select_from(InboxEntryRow)) == 2


async def test_execution_targets_require_explicit_existing_destination(source, runs_kit, scripted_model):
    base_target = await new_thread_target(source, runs_kit, scripted_model)
    base_target.pop("session_id")
    client, path = source.service.client, source.service.api + "/connector-triggers"
    for mode in ("new_thread", "thread"):
        target = {**base_target, "mode": mode}
        body = {
            "name": "Invalid target",
            "connection_id": source.connection_id,
            "event_type": DEFINITION.key,
            "parameters": {"repo": "example"},
            "target": target,
        }
        response = await client.post(path, headers={"Idempotency-Key": f"missing-target-{mode}"}, json=body)
        assert response.status_code == 400, response.text
        field = "session_id" if mode == "new_thread" else "thread_id"
        target[field] = "sess_missing" if mode == "new_thread" else "thr_missing"
        response = await client.post(path, headers={"Idempotency-Key": f"missing-destination-{mode}"}, json=body)
        assert response.status_code == 404, response.text
        target["thread_id" if mode == "new_thread" else "session_id"] = "unexpected"
        response = await client.post(path, headers={"Idempotency-Key": f"conflicting-target-{mode}"}, json=body)
        assert response.status_code == 400, response.text


async def test_archived_thread_rejected_at_save_and_delivery(source, runs_kit, scripted_model):
    target = await existing_thread_target(source, runs_kit, scripted_model)
    trigger = await create(source, target=target)
    await perform(source.service.runtime, trigger["id"])
    event_id = await receive(source)
    async with transaction(source.service.runtime.storage) as db:
        thread = await db.get_one(ThreadRow, target["thread_id"])
        thread.archived_at = await now(db)
    path = source.service.api + "/connector-triggers/" + trigger["id"]
    current = await source.service.client.get(path)
    response = await source.service.client.patch(
        path, headers={"If-Match": current.headers["etag"]}, json={"target": target}
    )
    assert response.status_code == 409, response.text
    await dispatch.deliver(source.service.runtime, event_id)
    async with short_session(source.service.runtime.storage) as db:
        row = await db.get_one(EventRow, event_id)
        assert row.state == "failed" and row.inbox_id is None
        assert await db.scalar(select(func.count()).select_from(InboxEntryRow)) == 1


async def test_legacy_target_remains_readable_and_deliverable(source, runs_kit, scripted_model):
    target = await new_thread_target(source, runs_kit, scripted_model)
    trigger = await create(source, target=target)
    await perform(source.service.runtime, trigger["id"])
    async with transaction(source.service.runtime.storage) as db:
        row = await db.get_one(TriggerRow, trigger["id"])
        row.target = {key: value for key, value in row.target.items() if key != "session_id"}
        row.initial_target = row.target
    path = source.service.api + "/connector-triggers/" + trigger["id"]
    response = await source.service.client.get(path)
    assert response.status_code == 200, response.text
    assert response.json()["target"]["session_id"] is None
    event_id = await receive(source)
    await dispatch.deliver(source.service.runtime, event_id)
    async with short_session(source.service.runtime.storage) as db:
        row = await db.get_one(EventRow, event_id)
        assert row.state == "submitted", row.failure
        assert "session_id" not in row.snapshot["target"]
        thread = await db.get_one(ThreadRow, row.thread_id)
        assert thread.session_id != target["session_id"]


async def test_fixed_thread_capacity_retries_without_losing_event(source, runs_kit, scripted_model):
    target = await existing_thread_target(source, runs_kit, scripted_model)
    trigger = await create(source, target=target)
    await perform(source.service.runtime, trigger["id"])
    event_id = await receive(source)
    original = source.service.runtime
    control = original.settings.control.model_copy(update={"inbox_count": 1})
    bounded = replace(original, settings=original.settings.model_copy(update={"control": control}))
    await dispatch.deliver(bounded, event_id)
    async with transaction(original.storage) as db:
        row = await db.get_one(EventRow, event_id)
        assert row.state == "pending" and row.failure == "rate_limited" and row.inbox_id is None
        assert row.attempts == 1
        row.due_at = await now(db)
    await dispatch.deliver(original, event_id)
    async with short_session(original.storage) as db:
        row = await db.get_one(EventRow, event_id)
        assert row.state == "submitted" and row.thread_id == target["thread_id"]


@pytest.mark.parametrize("mode", ["new_thread", "thread"])
async def test_target_cannot_cross_workspace(source, runs_kit, scripted_model, mode):
    target = await new_thread_target(source, runs_kit, scripted_model)
    service = source.service
    workspace = await service.client.post(service.organization + "/workspaces", json={"name": "Other workspace"})
    assert workspace.status_code == 201, workspace.text
    other_id = workspace.json()["id"]
    headers = {"x-workspace-id": other_id}
    response = await service.client.post(service.api + "/sessions", headers=headers, json={"title": "Other"})
    assert response.status_code == 201, response.text
    other_session = response.json()["id"]
    if mode == "new_thread":
        target["session_id"] = other_session
    else:
        from a13n_service.runs.threads import new_thread

        async with transaction(service.runtime.storage) as db:
            owner = await db.get_one(SessionRow, other_session)
            thread = new_thread(owner, mcp_headers={})
            db.add(thread)
            await db.flush()
            target.pop("session_id")
            target.update(mode="thread", thread_id=thread.id)
    response = await service.client.post(
        service.api + "/connector-triggers",
        headers={"Idempotency-Key": "cross-workspace"},
        json={
            "name": "Scope check",
            "connection_id": source.connection_id,
            "event_type": DEFINITION.key,
            "parameters": {"repo": "example"},
            "target": target,
        },
    )
    assert response.status_code == 404, response.text


@pytest.mark.parametrize("mode", ["new_thread", "thread"])
async def test_acceptance_errors_use_shared_submission_policy(source, runs_kit, scripted_model, mode):
    service = source.service
    target = await new_thread_target(source, runs_kit, scripted_model)
    if mode == "thread":
        # Create an idle Thread; the event will go through actual acceptance rather than merely queue.
        agent = {"id": target["agent_id"]}
        thread = await runs_kit.start_thread(service, agent, "first")
        scripted_model.say("Done")
        await (await runs_kit.attempt(service))
        target = {**target, "mode": "thread", "thread_id": thread["thread"]["id"]}
        del target["session_id"]
    trigger = await create(source, target=target)
    await perform(service.runtime, trigger["id"])
    inbox_before = int(mode == "thread")
    for code in ("internal", "rate_limited", "request_timeout"):
        event_id = await receive(source, event(source, f"msg_{code}"))
        admission = AsyncMock()
        admission.accept.side_effect = ServiceError(code, "private input", {"retry_after_seconds": 600})
        runtime = replace(service.runtime, admission=admission)
        await dispatch.deliver(runtime, event_id)
        async with transaction(service.runtime.storage) as db:
            row = await db.get_one(EventRow, event_id)
            assert row.state == ("failed" if code == "internal" else "pending")
            assert row.failure == code and row.attempts == 1 and row.inbox_id is None
            assert (await db.get_one(TriggerRow, trigger["id"])).state == "enabled"
            assert await db.scalar(select(func.count()).select_from(InboxEntryRow)) == inbox_before
            if code != "internal":
                assert row.due_at > await now(db) + timedelta(seconds=590)
                row.due_at = await now(db)
        await dispatch.deliver(service.runtime, event_id)
        async with short_session(service.runtime.storage) as db:
            row = await db.get_one(EventRow, event_id)
            assert row.state == ("failed" if code == "internal" else "submitted")
        if code != "internal":
            inbox_before += 1
            if mode == "thread":
                scripted_model.say("Done")
                await (await runs_kit.attempt(service))


async def test_unexpected_event_failure_stops_automatic_retry(source, runs_kit, scripted_model, monkeypatch):
    from a13n_service.runs import submit

    target = await new_thread_target(source, runs_kit, scripted_model)
    trigger = await create(source, target=target)
    await perform(source.service.runtime, trigger["id"])
    event_id = await receive(source)
    prepare = AsyncMock(side_effect=RuntimeError("private input"))
    monkeypatch.setattr(submit, "create_thread_in_transaction", prepare)
    await dispatch.deliver(source.service.runtime, event_id)
    await dispatch.deliver(source.service.runtime, event_id)
    assert prepare.await_count == 1
    async with short_session(source.service.runtime.storage) as db:
        row = await db.get_one(EventRow, event_id)
        assert row.state == "failed" and row.failure == "internal" and row.attempts == 1
        assert row.inbox_id is None


@pytest.mark.parametrize("blocked", ["provider", "connection"])
async def test_ingress_and_late_remote_creation_check_current_authority(source, monkeypatch, blocked):
    runtime = source.service.runtime
    trigger = await create(source)

    async def became_unusable(*args):
        async with transaction(runtime.storage) as db:
            if blocked == "provider":
                row = await db.get_one(ConnectorProviderRow, source.provider_id)
                row.enabled = False
            else:
                row = await db.get_one(ConnectionRow, source.connection_id)
                row.status = "pending"
                row.credential = None
        return []

    monkeypatch.setattr(ComposioEvents, "instances", became_unusable)
    await perform(runtime, trigger["id"])
    ComposioEvents.upsert.assert_not_awaited()
    async with short_session(runtime.storage) as db:
        provider = await db.get_one(ConnectorProviderRow, source.provider_id)
        saved = await db.get_one(TriggerRow, trigger["id"])
        assert saved.failure == ("provider_disabled" if blocked == "provider" else "connection_changed")
        version = provider.version
    with pytest.raises(ServiceError) as rejected:
        await ingress.accept(runtime, source.provider_id, version, event(source))
    assert rejected.value.code == ("disabled" if blocked == "provider" else "conflict")
    async with short_session(runtime.storage) as db:
        assert await db.scalar(select(func.count()).select_from(EventRow)) == 0


async def test_blocked_remote_enable_preserves_concurrent_pause(source, monkeypatch):
    service = source.service
    runtime = service.runtime
    trigger = await create(source)
    trigger_id = trigger["id"]
    path = f"{service.api}/connector-triggers/{trigger_id}"

    async def transition(action):
        current = await service.client.get(path)
        response = await service.client.post(path + "/" + action, headers={"If-Match": current.headers["etag"]})
        assert response.status_code == 200, response.text

    await perform(runtime, trigger_id)
    await transition("pause")
    await perform(runtime, trigger_id)
    ComposioEvents.transition.reset_mock()
    await transition("enable")

    webhook = ComposioEvents.webhook

    async def disable_during_preflight(*args):
        async with transaction(runtime.storage) as db:
            provider = await db.get_one(ConnectorProviderRow, source.provider_id)
            provider.enabled = False
        await transition("pause")
        return await webhook(*args)

    with monkeypatch.context() as patch:
        patch.setattr(ComposioEvents, "webhook", disable_during_preflight)
        await perform(runtime, trigger_id)
    ComposioEvents.transition.assert_not_awaited()
    await perform(runtime, trigger_id)
    ComposioEvents.transition.assert_awaited_once_with("ti_fixture", "paused")
    current = (await service.client.get(path)).json()
    assert current["state"] == "paused" and current["operation_kind"] is None


async def test_paused_unprovisioned_trigger_cannot_enable_without_a_remote_subscription(source):
    service, runtime = source.service, source.service.runtime
    trigger = await create(source)
    trigger_id = trigger["id"]
    path = f"{service.api}/connector-triggers/{trigger_id}"
    async with transaction(runtime.storage) as db:
        provider = await db.get_one(ConnectorProviderRow, source.provider_id)
        provider.enabled = False
    await perform(runtime, trigger_id)
    current = await service.client.get(path)
    assert current.json()["failure"] == "provider_disabled"
    paused = await service.client.post(path + "/pause", headers={"if-match": current.headers["etag"]})
    assert paused.status_code == 200, paused.text
    await perform(runtime, trigger_id)
    async with transaction(runtime.storage) as db:
        provider = await db.get_one(ConnectorProviderRow, source.provider_id)
        provider.enabled = True
    current = await service.client.get(path)
    enabled = await service.client.post(path + "/enable", headers={"if-match": current.headers["etag"]})
    assert enabled.status_code == 409, enabled.text
    details = enabled.json()["error"]["details"]
    assert (details["reason"], details["next_action"]) == ("subscription_not_provisioned", "retire_and_recreate")
    await perform(runtime, trigger_id)
    ComposioEvents.upsert.assert_not_awaited()
    ComposioEvents.transition.assert_not_awaited()
    async with short_session(runtime.storage) as db:
        row = await db.get_one(TriggerRow, trigger_id)
        assert row.state == "paused" and row.operation_id is None and row.remote_id is None
        assert row.provisioning_stopped_at is not None

    retired = await service.client.post(path + "/retire", headers={"if-match": current.headers["etag"]})
    assert retired.status_code == 200, retired.text
    await perform(runtime, trigger_id)
    replacement = await create(source, key="replacement")
    await perform(runtime, replacement["id"])
    ComposioEvents.upsert.assert_awaited_once()
    async with short_session(runtime.storage) as db:
        row = await db.get_one(TriggerRow, replacement["id"])
        assert row.state == "enabled" and row.remote_id == "ti_fixture" and row.operation_id is None


async def test_webhook_rotation_opens_adapter_once_before_claiming(source, monkeypatch):
    from a13n_service.resources.connector_providers import webhooks

    service, runtime = source.service, source.service.runtime
    config = runtime.settings.connector_events.model_copy(update={"public_url": "https://events.example"})
    service.app.state.runtime = replace(
        runtime, settings=runtime.settings.model_copy(update={"connector_events": config})
    )
    open_events = webhooks.open_events
    opens = 0

    @asynccontextmanager
    async def open_once(*args):
        nonlocal opens
        opens += 1
        if opens != 2:
            raise TimeoutError("adapter initialization failed")
        async with open_events(*args) as adapter:
            yield adapter

    path = f"{service.api}/connector-providers/{source.provider_id}/event-webhook"
    callback = f"https://events.example/api/v1/connector-webhooks/{source.provider_id}"
    rotate = AsyncMock(return_value=EventWebhook(id="wh_fixture", url=callback, secret=SecretStr("rotated")))
    monkeypatch.setattr(webhooks, "open_events", open_once)
    monkeypatch.setattr(ComposioEvents, "configure_webhook", rotate)
    headers = {"if-match": f'"{source.provider_id}:{source.provider_version}"'}
    failed = await service.client.post(path, params={"rotate": "true"}, headers=headers)
    assert failed.status_code == 503, failed.text
    rotate.assert_not_awaited()
    async with short_session(runtime.storage) as db:
        row = await db.get_one(ConnectorProviderRow, source.provider_id)
        assert row.event_operation is None and row.version == source.provider_version
        assert row.event_config["secret_version"] == 1 and secret(runtime, row) == SECRET

    configured = await service.client.post(path, params={"rotate": "true"}, headers=headers)
    assert configured.status_code == 200, configured.text
    assert opens == 2 and configured.json()["secret_version"] == 2
    rotate.assert_awaited_once_with(callback, "wh_fixture", rotate=True)


async def test_webhook_clear_requires_current_provider_version_and_retired_triggers(source):
    service = source.service
    runtime = service.runtime
    provider_path = f"{service.api}/connector-providers/{source.provider_id}"
    path = provider_path + "/event-webhook"
    tag = (await service.client.get(provider_path)).headers["etag"]
    assert (await service.client.delete(path)).status_code == 428
    assert (await service.client.delete(path, headers={"if-match": '"stale:1"'})).status_code == 412
    trigger = await create(source)
    await perform(runtime, trigger["id"])
    trigger_path = f"{service.api}/connector-triggers/{trigger['id']}"
    current = await service.client.get(trigger_path)
    paused = await service.client.post(trigger_path + "/pause", headers={"if-match": current.headers["etag"]})
    assert paused.status_code == 200, paused.text
    await perform(runtime, trigger["id"])
    blocked = await service.client.delete(path, headers={"if-match": tag})
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["error"]["details"]["reason"] == "event_webhook_in_use"

    current = await service.client.get(trigger_path)
    retired = await service.client.post(trigger_path + "/retire", headers={"if-match": current.headers["etag"]})
    assert retired.status_code == 200 and retired.json()["state"] == "retired", retired.text
    blocked = await service.client.delete(path, headers={"if-match": tag})
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["error"]["details"]["reason"] == "event_webhook_in_use"
    await perform(runtime, trigger["id"])
    upstream_calls = ComposioEvents.webhook.await_count
    cleared = await service.client.delete(path, headers={"if-match": tag})
    assert cleared.status_code == 204 and not cleared.content, cleared.text
    assert cleared.headers["etag"] != tag
    assert cleared.headers["etag"] == (await service.client.get(provider_path)).headers["etag"]
    async with short_session(runtime.storage) as db:
        row = await db.get_one(ConnectorProviderRow, source.provider_id)
        assert (row.event_webhook_id, row.event_secret, row.event_config, row.event_operation) == (None,) * 4
    assert ComposioEvents.webhook.await_count == upstream_calls


@pytest.mark.parametrize("retain_unmatched", [False, True])
async def test_clearing_webhook_allows_provider_deletion_unless_events_remain(service, runs_kit, retain_unmatched):
    await runs_kit.pause_sweeps(service)
    created = await service.client.post(
        service.api + "/connector-providers",
        json={"type": "composio", "name": "Unused", "credential": {"api_key": "fixture"}},
    )
    assert created.status_code == 201, created.text
    provider_id = created.json()["id"]
    provider_path = f"{service.api}/connector-providers/{provider_id}"
    async with transaction(service.runtime.storage) as db:
        row = await db.get_one(ConnectorProviderRow, provider_id)
        row.event_webhook_id = "wh_unused"
        row.event_secret = service.runtime.keys.protect(SECRET.encode(), location(row)).model_dump(mode="json")
        row.event_config = {
            "url": "https://events.example/api/v1/connector-webhooks/" + provider_id,
            "secret_version": 1,
        }
        await db.flush()
        version = row.version
    if retain_unmatched:
        unbound = SimpleNamespace(connection_id="unmatched_connector_user")
        event_id = await ingress.accept(service.runtime, provider_id, version, event(unbound))
        async with short_session(service.runtime.storage) as db:
            accepted = await db.get_one(EventRow, event_id)
            assert accepted.state == "unmatched" and accepted.trigger_id is None
    tag = (await service.client.get(provider_path)).headers["etag"]
    blocked = await service.client.delete(provider_path, headers={"if-match": tag})
    assert blocked.status_code == 409, blocked.text
    assert blocked.json()["error"]["details"]["reason"] == "event_webhook_in_use"
    cleared = await service.client.delete(provider_path + "/event-webhook", headers={"if-match": tag})
    assert cleared.status_code == 204, cleared.text
    removed = await service.client.delete(provider_path, headers={"if-match": cleared.headers["etag"]})
    if retain_unmatched:
        assert removed.status_code == 409, removed.text
        assert removed.json()["error"]["details"]["reason"] == "provider_in_use"
    else:
        assert removed.status_code == 204, removed.text
        assert (await service.client.get(provider_path)).status_code == 404


async def test_unsupported_event_webhook_never_claims_configuration(source, monkeypatch):
    service = source.service
    runtime = service.runtime
    config = runtime.settings.connector_events.model_copy(update={"public_url": "https://events.example"})
    service.app.state.runtime = replace(
        runtime, settings=runtime.settings.model_copy(update={"connector_events": config})
    )
    lookup = runtime.registry.get
    monkeypatch.setattr(
        type(runtime.registry),
        "get",
        lambda self, kind, key: (
            replace(lookup(kind, key), verify_event=None) if kind == "connector" else lookup(kind, key)
        ),
    )
    response = await service.client.post(
        f"{service.api}/connector-providers/{source.provider_id}/event-webhook",
        headers={"If-Match": f'"{source.provider_id}:{source.provider_version}"'},
    )
    assert response.status_code == 409 and response.json()["error"]["details"]["reason"] == "events_unsupported", (
        response.text
    )
    async with short_session(runtime.storage) as db:
        row = await db.get_one(ConnectorProviderRow, source.provider_id)
        assert row.event_operation is None and row.version == source.provider_version


@pytest.mark.parametrize("retention", ["payload_days", "retention_days"])
async def test_event_retention_skips_a_failed_event_locked_for_retry(source, monkeypatch, retention):
    trigger = await create(source)
    runtime = source.service.runtime
    await perform(runtime, trigger["id"])
    event_id = await receive(source)
    async with transaction(runtime.storage) as session:
        row = await session.get_one(EventRow, event_id)
        row.state = "failed"
        row.failure = "test retry"
    age = timedelta(days=getattr(runtime.settings.connector_events, retention), seconds=1)
    monkeypatch.setattr(maintenance, "now", AsyncMock(return_value=datetime.now(UTC) + age))
    # Emulate the retry transaction after it locks and updates the row but before it commits.
    async with transaction(runtime.storage) as session:
        row = await session.get_one(EventRow, event_id, with_for_update=True)
        payload = row.payload
        assert payload is not None
        row.state, row.failure = "pending", None
        await session.flush()
        await asyncio.wait_for(maintenance.cleanup(runtime), 3)
    async with short_session(runtime.storage) as session:
        row = await session.get_one(EventRow, event_id)
        assert row.state == "pending" and row.payload == payload


@pytest.mark.parametrize("mode", ["new_thread", "thread"])
async def test_periodic_budget_rolls_back_connector_submission(source, runs_kit, scripted_model, mode):
    from a13n_service.runs.claim import claim
    from a13n_service.runs.usage import ingest_delta

    from .test_budgets import create_budget, usage

    service = source.service
    target = await new_thread_target(source, runs_kit, scripted_model)
    agent = {"id": target["agent_id"]}
    started = await runs_kit.start_thread(service, agent, "usage producer")
    if mode == "thread":
        target = {
            "mode": mode,
            "thread_id": started["thread"]["id"],
            "principal_id": target["principal_id"],
            "agent_id": agent["id"],
        }
    trigger = await create(source, target=target)
    await perform(service.runtime, trigger["id"])
    event_id = await receive(source)
    [lease] = await claim(service.runtime, worker_id="test", worker_build="test", limit=1)
    budget = await create_budget(service, metric="tokens", limit_amount=1)
    assert budget.status_code == 201, budget.text
    await ingest_delta(service.runtime.storage, lease.run_id, lease.attempt_id, usage("connector-budget", 1), {})
    await dispatch.deliver(service.runtime, event_id)
    async with short_session(service.runtime.storage) as db:
        row = await db.get_one(EventRow, event_id)
        assert (row.state, row.failure, row.inbox_id) == ("failed", "conflict:budget_exceeded", None)
        assert await db.scalar(select(func.count()).select_from(ThreadRow)) == 1
        assert await db.scalar(select(func.count()).select_from(InboxEntryRow)) == 1
