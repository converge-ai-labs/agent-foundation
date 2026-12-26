"""Real admission/storage/ownership with a deterministic Envd boundary for update races."""

import asyncio
import json
from contextlib import asynccontextmanager
from dataclasses import replace
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import AsyncMock

import httpx2
import pytest
from a13n_envd_client import SessionSelector
from a13n_envd_client.eip import v1 as eip
from a13n_envd_client.errors import EIPMethodError
from a13n_harness.environment.models import EnvironmentError
from a13n_service.infra.db import short_session, transaction
from a13n_service.runs.attempts import LeaseLost
from a13n_service.runs.claim import claim
from a13n_service.runs.environments.egress import storage as credential_storage
from a13n_service.runs.environments.egress.synchronization import Synchronizer
from a13n_service.runs.environments.egress.tables import SessionCredentialRow
from a13n_service.runs.environments.tables import ThreadExecutionContextRow, ThreadSessionBindingRow
from a13n_service.runs.schemas import EnvironmentMount, Outcome
from a13n_service.runs.seal import seal
from a13n_service.runs.tables import AttemptRow, RunRow, ThreadRow, ToolExecutionRow
from sqlalchemy import select

from .environments_support import start, with_fake_providers
from .test_secret_stores import STORE, create_store, external_input, read_external
from .test_session_credentials import selection
from .test_vault_kv2 import vault_http as vault_http

pytestmark = pytest.mark.anyio


class Device:
    def __init__(self):
        self.descriptor = SimpleNamespace(device_id="device-test", generation=18446744073709551615)
        self.opens = self.attaches = 0
        self.session = None

    async def open_session(self, *, configuration, required_methods):
        self.opens += 1
        self.session = Session(self, configuration)
        return self.session

    async def attach_session(self, selector: SessionSelector):
        self.attaches += 1
        assert self.session is not None
        assert (selector.device_id, selector.generation, selector.session_id) == (
            self.session.descriptor.device_id,
            self.session.descriptor.generation,
            self.session.session_id,
        )
        if self.session.is_closed:
            raise EIPMethodError(
                eip.EIPError(
                    code=eip.EIP_ERROR_CODES[eip.ErrorType.SESSION_NOT_FOUND],
                    message="Session no longer exists",
                    data=eip.EIPErrorData(
                        error_type=eip.ErrorType.SESSION_NOT_FOUND,
                        retry_hint=eip.RetryHint.NEVER,
                        dispatch_stage=eip.DispatchStage.PRE_DISPATCH,
                        device_id=self.descriptor.device_id,
                        generation=self.descriptor.generation,
                    ),
                )
            )
        self.session.descriptor = self.session.descriptor.model_copy(update={"owner_epoch": selector.owner_epoch})
        return self.session


class Session:
    def __init__(self, device, configuration):
        self.client = self
        self.session_id = f"native-{device.opens}"
        self.is_closed = False
        self.detaches = 0
        self.updates = []
        self.after_update = None
        self.values = {item.env: item.value for item in configuration.egress.secrets}
        self.descriptor = eip.SessionDescriptor(
            device_id=device.descriptor.device_id,
            generation=device.descriptor.generation,
            session_id=self.session_id,
            owner_epoch=1,
            working_directory="/workspace",
            path_style="posix",
            system_info=eip.SystemInfo(os="linux"),
            available_methods=("egress.update",),
            limits=eip.EIPLimits(
                max_request_bytes=65536,
                max_response_bytes=65536,
                max_concurrent_operations=4,
                max_processes=4,
                max_operation_duration_ms=10000,
                max_output_preview_bytes=1024,
                max_output_bytes_per_stream=65536,
                max_transfer_frame_bytes=65536,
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
                egress="controlled",
                privilege_gain_blocked=True,
                backend="linux_bubblewrap",
                policy_digest="a" * 64,
            ),
            egress=eip.EgressStatus(
                revision=1,
                destinations=configuration.egress.destinations,
                secrets=tuple(
                    eip.EgressSecretStatus(env=item.env, sentinel="private-sentinel", inject_hosts=item.inject_hosts)
                    for item in configuration.egress.secrets
                ),
            ),
        )

    @asynccontextmanager
    async def use(self):
        yield

    async def describe(self):
        return self.descriptor

    async def detach(self):
        self.detaches += 1

    async def close(self):
        self.is_closed = True

    async def egress_update(self, params):
        status = self.descriptor.egress
        assert status is not None and params.expected_revision == status.revision
        self.updates.append(params)
        for name in params.remove_secrets:
            self.values.pop(name, None)
        self.values.update({item.env: item.value for item in params.set_secrets})
        status = status.model_copy(update={"revision": status.revision + 1})
        self.descriptor = self.descriptor.model_copy(update={"egress": status})
        if self.after_update is not None:
            callback, self.after_update = self.after_update, None
            await callback()
        return eip.EgressUpdateResult(egress=status)


@pytest.fixture
async def prepared(service, runs_kit):
    return await prepare(service, runs_kit)


async def prepare(service, runs_kit, *, other: str | None = None):
    await runs_kit.pause_sweeps(service)
    tasks = [task for task in service.runtime.tasks.services if task.get_name() == "session-credentials"]
    for task in tasks:
        task.cancel()
    await asyncio.gather(*tasks, return_exceptions=True)
    env = await with_fake_providers(service)
    created = await service.client.post(
        f"{service.api}/egress-credentials",
        json={
            "name": "GitHub",
            "allowed_hosts": ["api.github.com"],
            "value": "initial-private-token",
        },
    )
    assert created.status_code == 201, created.text
    configuration = selection(created.json()["id"])
    if other is not None:
        configuration["egress"]["secrets"].append(
            {"env": "BACKUP_TOKEN", "credential_id": other, "inject_hosts": ["api.github.com"]}
        )
    started = await start(
        env,
        options={
            "environment": {
                "mode": "fresh",
                "template_id": env.template["id"],
                "session_configuration": configuration,
            }
        },
    )
    assert started["run"] is not None, started
    (lease,) = await claim(service.runtime, worker_id="credential-worker", worker_build="test", limit=1)
    mount = EnvironmentMount.model_validate(started["run"]["environment_mounts"][0])
    borrower = await service.runtime.environment_contexts.get(lease, mount)
    device = Device()
    options = dict(
        target=mount.environment_id,
        expected_device_id=device.descriptor.device_id,
        configuration=eip.SessionConfiguration(),
        required_methods=frozenset(),
        expected_boundary=None,
    )
    return SimpleNamespace(
        service=service,
        credential=created.json(),
        lease=lease,
        mount=mount,
        borrower=borrower,
        device=device,
        options=options,
        synchronizer=Synchronizer(service.runtime),
    )


async def rotate(prepared, value):
    service = prepared.service
    path = f"{service.api}/egress-credentials/{prepared.credential['id']}"
    current = await service.client.get(path)
    response = await service.client.put(
        f"{path}/value", json={"value": value}, headers={"if-match": current.headers["etag"]}
    )
    assert response.status_code == 202, response.text
    return response.json()


async def applied(prepared):
    async with short_session(prepared.service.runtime.storage) as db:
        return (
            await db.scalars(
                select(SessionCredentialRow).where(
                    SessionCredentialRow.thread_id == prepared.lease.thread_id,
                )
            )
        ).one()


async def test_rotate_live_and_idle_then_attach_latest_without_recreating(prepared):
    p = prepared
    assert (await applied(p)).applied_credential_version is None
    async with p.borrower.borrow(p.device, **p.options) as session:
        native_id = session.session_id
        assert session.values == {"GH_TOKEN": "initial-private-token"}
        row = await applied(p)
        assert row.applied_credential_version == 1
        assert row.applied_device_generation == Decimal(18446744073709551615)
        await rotate(p, "live-private-token")
        assert await p.synchronizer.scan() == 1
        assert session.values == {"GH_TOKEN": "live-private-token"}
        assert (await applied(p)).applied_credential_version == 2
        async with short_session(p.service.runtime.storage) as db:
            binding = await db.get_one(ThreadSessionBindingRow, (p.lease.thread_id, p.mount.environment_id, "default"))
            saved = json.dumps(binding.head)
            assert "private-token" not in saved and "private-sentinel" not in saved
    calls = (p.device.opens, p.device.attaches, len(session.updates))
    await rotate(p, "idle-private-token")
    await rotate(p, "latest-private-token")
    assert await p.synchronizer.scan() == 0
    assert (p.device.opens, p.device.attaches, len(session.updates)) == calls
    async with p.borrower.borrow(p.device, **p.options) as restored:
        assert restored.session_id == native_id
        assert restored.values == {"GH_TOKEN": "latest-private-token"}
        assert (await applied(p)).applied_credential_version == 4
    assert p.device.opens == 1


async def test_rotation_during_update_records_only_sent_version_and_repairs_unknown_result(prepared):
    p = prepared
    async with p.borrower.borrow(p.device, **p.options) as session:
        await rotate(p, "second-token")

        async def rotate_again():
            await rotate(p, "third-token")

        session.after_update = rotate_again
        assert await p.synchronizer.scan() == 1
        assert (await applied(p)).applied_credential_version == 2
        assert session.values["GH_TOKEN"] == "second-token"
        assert await p.synchronizer.scan() == 1
        assert (await applied(p)).applied_credential_version == 3
        await rotate(p, "fourth-token")

        async def lost_response():
            raise TimeoutError

        session.after_update = lost_response
        assert await p.synchronizer.scan() == 0
        assert session.values["GH_TOKEN"] == "fourth-token"
        assert (await applied(p)).applied_credential_version == 3
        assert await p.synchronizer.scan() == 0  # Backoff does not claim success.
        assert await p.synchronizer.scan(force=True) == 1
        assert (await applied(p)).applied_credential_version == 4


async def test_idle_revocation_removes_on_attach_and_refuses_new_commands(prepared):
    p = prepared
    async with p.borrower.borrow(p.device, **p.options):
        pass
    path = f"{p.service.api}/egress-credentials/{p.credential['id']}"
    current = await p.service.client.get(path)
    response = await p.service.client.post(f"{path}/revoke", headers={"if-match": current.headers["etag"]})
    assert response.status_code == 202
    assert await p.synchronizer.scan() == 0 and p.device.attaches == 0
    with pytest.raises(EnvironmentError, match="revoked"):
        async with p.borrower.borrow(p.device, **p.options):
            pytest.fail("revoked credentials cannot prepare successfully")
    assert p.device.opens == 1 and p.device.attaches == 1
    assert p.device.session.values == {}
    assert (await applied(p)).applied_credential_version == 2


async def test_lost_owner_cannot_publish_applied_version(prepared):
    p = prepared
    async with p.borrower.borrow(p.device, **p.options) as session:
        await rotate(p, "new-token")

        async def transfer():
            async with transaction(p.service.runtime.storage) as db:
                row = await db.get_one(ThreadExecutionContextRow, p.lease.thread_id)
                row.generation += 1

        session.after_update = transfer
        assert await p.synchronizer.scan() == 0
        assert (await applied(p)).applied_credential_version == 1
        with pytest.raises(LeaseLost):
            async with p.borrower.borrow(p.device, **p.options):
                pytest.fail("stale owner must refuse new borrowers")


async def test_unknown_refresh_of_current_version_is_retried(prepared):
    p = prepared
    async with p.borrower.borrow(p.device, **p.options) as session:

        async def lost_response():
            raise TimeoutError("private transport details")

        session.after_update = lost_response
        with pytest.raises(TimeoutError):
            async with p.borrower.borrow(p.device, **p.options):
                pytest.fail("prepare must wait for a confirmed update")
        assert (await applied(p)).applied_credential_version == 1
        assert p.borrower.owner.sync_failed
        assert await p.synchronizer.scan() == 0
        assert await p.synchronizer.scan(force=True) == 1
        assert not p.borrower.owner.sync_failed


@pytest.mark.parametrize("new_generation", [False, True])
async def test_new_native_incarnation_cannot_inherit_previous_application_success(
    prepared, monkeypatch, new_generation
):
    p = prepared
    async with p.borrower.borrow(p.device, **p.options):
        original = p.device.session.session_id
    assert (await applied(p)).applied_credential_version == 1
    if new_generation:
        p.device.descriptor.generation -= 1
    else:
        await p.device.session.close()
    open_session = p.device.open_session

    async def lost_response():
        raise TimeoutError

    async def open_with_unknown_sync(**kwargs):
        session = await open_session(**kwargs)
        session.after_update = lost_response
        return session

    monkeypatch.setattr(p.device, "open_session", open_with_unknown_sync)
    with pytest.raises(TimeoutError):
        async with p.borrower.borrow(p.device, **p.options):
            pytest.fail("unconfirmed native application must refuse preparation")
    assert p.device.session.session_id != original
    row = await applied(p)
    assert row.applied_credential_version is None and row.applied_session_id is None
    async with p.borrower.borrow(p.device, **p.options) as restored:
        row = await applied(p)
        assert row.applied_session_id == restored.session_id
        assert row.applied_device_generation == Decimal(p.device.descriptor.generation)
        assert row.applied_credential_version == 1
        if new_generation:
            await rotate(p, "successor-token")
            assert await p.synchronizer.scan() == 1
            assert restored.values == {"GH_TOKEN": "successor-token"}
            path = f"{p.service.api}/egress-credentials/{p.credential['id']}"
            credential = await p.service.client.get(path)
            revoked = await p.service.client.post(f"{path}/revoke", headers={"if-match": credential.headers["etag"]})
            assert revoked.status_code == 202, revoked.text
            assert await p.synchronizer.scan() == 1
            assert restored.values == {}
            row = await applied(p)
            assert row.applied_credential_version == 3 and row.applied_session_id == restored.session_id


async def test_revision_conflict_reloads_latest_value(prepared, monkeypatch):
    p = prepared
    async with p.borrower.borrow(p.device, **p.options) as session:
        await rotate(p, "second-token")
        update = session.egress_update
        calls = 0

        async def competing_update(params):
            nonlocal calls
            calls += 1
            if calls == 1:
                await rotate(p, "third-token")
                raise EIPMethodError(
                    eip.EIPError(
                        code=-32060,
                        message="Concurrent egress update",
                        data=eip.EIPErrorData(
                            error_type=eip.ErrorType.CONFLICT, retry_hint="never", dispatch_stage="pre_dispatch"
                        ),
                    )
                )
            return await update(params)

        monkeypatch.setattr(session, "egress_update", competing_update)
        assert await p.synchronizer.scan() == 1
        assert calls == 2
        assert session.values == {"GH_TOKEN": "third-token"}
        assert (await applied(p)).applied_credential_version == 3


async def test_retained_tool_keeps_rotation_live_after_run_ends_then_applies_revoke(prepared):
    p = prepared
    async with p.borrower.borrow(p.device, **p.options) as session:
        current = datetime.now(UTC)
        async with transaction(p.service.runtime.storage) as db:
            run = await db.get_one(RunRow, p.lease.run_id)
            db.add(
                ToolExecutionRow(
                    id="exec-credential-background",
                    organization_id=run.organization_id,
                    workspace_id=run.workspace_id,
                    thread_id=run.thread_id,
                    run_id=run.id,
                    attempt_id=p.lease.attempt_id,
                    worker_id=p.lease.worker_id,
                    lease_token_hash="test-lease",
                    lease_expires_at=current + timedelta(seconds=60),
                    status="running",
                    created_at=current,
                    record={},
                    environment_mounts=run.environment_mounts,
                )
            )
            await seal(
                db,
                p.service.runtime,
                await db.get_one(ThreadRow, run.thread_id),
                run,
                await db.get_one(AttemptRow, p.lease.attempt_id),
                Outcome.cancelled(),
                at=current,
            )
        await rotate(p, "background-token")
        assert await p.synchronizer.scan() == 1
        assert session.values == {"GH_TOKEN": "background-token"}
        path = f"{p.service.api}/egress-credentials/{p.credential['id']}"
        credential = await p.service.client.get(path)
        revoked = await p.service.client.post(f"{path}/revoke", headers={"if-match": credential.headers["etag"]})
        assert revoked.status_code == 202, revoked.text
        assert await p.synchronizer.scan() == 1
        assert session.values == {}
        assert (await applied(p)).applied_credential_version == 3


async def test_borrow_loads_the_selection_once(prepared, monkeypatch):
    original = credential_storage.load
    calls = 0

    async def count(*args, **kwargs):
        nonlocal calls
        calls += 1
        return await original(*args, **kwargs)

    monkeypatch.setattr(credential_storage, "load", count)
    async with prepared.borrower.borrow(prepared.device, **prepared.options):
        assert calls == 1


@pytest.fixture
async def dual_prepared(service, runs_kit, vault_http):
    store = await create_store(service)
    created = await service.client.post(f"{service.api}/egress-credentials", json=external_input(store.json()["id"]))
    assert created.status_code == 201, created.text
    p = await prepare(service, runs_kit, other=created.json()["id"])
    p.external = created.json()["id"]
    p.store = store
    return p


async def test_revocation_is_applied_even_when_an_external_lookup_times_out(dual_prepared, vault_http, monkeypatch):
    p = dual_prepared
    owner = p.borrower.owner
    p.service.runtime.secret_resolver.cache.clear()
    async with p.borrower.borrow(p.device, **p.options) as session:
        assert session.values == {"GH_TOKEN": "initial-private-token", "BACKUP_TOKEN": "test-token"}
        path = f"{p.service.api}/egress-credentials/{p.credential['id']}"
        current = await p.service.client.get(path)
        revoked = await p.service.client.post(f"{path}/revoke", headers={"if-match": current.headers["etag"]})
        assert revoked.status_code == 202
        p.service.runtime.secret_resolver.cache.clear()
        monkeypatch.setattr(vault_http, "before_read", asyncio.Event().wait)
        assert await p.synchronizer.scan() == 0
        assert owner.sync_failed and session.values == {"BACKUP_TOKEN": "test-token"}
        assert session.updates[-1].remove_secrets == ("GH_TOKEN",)
        assert not session.updates[-1].set_secrets
        evidence = await p.service.client.get(f"{path}/sessions")
        assert evidence.json()["items"][0]["status"] == "applied"
        with pytest.raises(EnvironmentError):
            async with p.borrower.borrow(p.device, **p.options):
                pytest.fail("a timeout must refuse a new borrow")


async def test_lookup_failure_marks_only_the_affected_credential_retry(dual_prepared, vault_http, monkeypatch):
    p = dual_prepared
    async with p.borrower.borrow(p.device, **p.options) as session:

        async def raise_timeout():
            raise httpx2.ReadTimeout("fixture timeout")

        p.service.runtime.secret_resolver.cache.clear()
        monkeypatch.setattr(vault_http, "before_read", raise_timeout)
        owner = p.borrower.owner
        with pytest.raises(EnvironmentError, match="could not be resolved"):
            await owner.synchronize(force=True)
        assert session.values == {"GH_TOKEN": "initial-private-token", "BACKUP_TOKEN": "test-token"}
        base = f"{p.service.api}/egress-credentials"
        healthy = (await p.service.client.get(f"{base}/{p.credential['id']}/sessions")).json()["items"][0]
        failing = (await p.service.client.get(f"{base}/{p.external}/sessions")).json()["items"][0]
        assert healthy["status"] == "applied" and healthy["error_code"] is None
        assert failing["status"] == "retry" and failing["error_code"] == "credential_sync_timeout"


async def test_store_disable_and_reenable_reconcile_without_notifications(dual_prepared, monkeypatch):
    p = dual_prepared
    stores = f"{p.service.api}/secret-stores/{p.store.json()['id']}"
    sessions = f"{p.service.api}/egress-credentials/{p.external}/sessions"
    publish = AsyncMock(return_value=0)  # The committed wakeups reach no subscribers.
    monkeypatch.setattr(p.service.runtime.redis, "publish", publish)

    async def evidence():
        response = await p.service.client.get(sessions)
        assert response.status_code == 200, response.text
        return response.json()["items"][0]

    async with p.borrower.borrow(p.device, **p.options) as session:
        initial = await evidence()
        version = initial["credential_version"]
        assert initial["status"] == "applied" and initial["applied_credential_version"] == version
        assert session.values["BACKUP_TOKEN"] == "test-token"

        disabled = await p.service.client.patch(
            stores, headers={"if-match": p.store.headers["etag"]}, json={"enabled": False}
        )
        assert disabled.status_code == 200, disabled.text
        pending = await evidence()
        assert pending["status"] == "pending" and pending["credential_version"] == version + 1
        assert pending["applied_credential_version"] == version
        assert session.values["BACKUP_TOKEN"] == "test-token"

        assert await p.synchronizer.scan() == 1
        assert session.updates[-1].remove_secrets == ("BACKUP_TOKEN",)
        assert session.values == {"GH_TOKEN": "initial-private-token"}
        removed = await evidence()
        assert removed["status"] == "applied"
        assert (
            removed["applied_credential_version"]
            is removed["applied_session_id"]
            is removed["applied_device_generation"]
            is removed["applied_at"]
            is None
        )
        assert await Synchronizer(p.service.runtime).scan(force=True) == 0

        enabled = await p.service.client.patch(
            stores, headers={"if-match": disabled.headers["etag"]}, json={"enabled": True}
        )
        assert enabled.status_code == 200, enabled.text
        pending = await evidence()
        assert pending["status"] == "pending" and pending["credential_version"] == version + 2
        assert publish.await_count == 2
        assert not p.synchronizer.changed_stores

        assert await p.synchronizer.scan() == 1
        assert not session.updates[-1].remove_secrets
        assert session.values == {"GH_TOKEN": "initial-private-token", "BACKUP_TOKEN": "test-token"}
        restored = await evidence()
        assert restored["status"] == "applied" and restored["applied_credential_version"] == version + 2
        assert await p.synchronizer.scan() == 0


async def test_disable_waits_for_new_removal_after_unacknowledged_reenable(dual_prepared):
    p = dual_prepared
    stores = f"{p.service.api}/secret-stores/{p.store.json()['id']}"
    sessions = f"{p.service.api}/egress-credentials/{p.external}/sessions"

    async def set_enabled(enabled, etag):
        response = await p.service.client.patch(stores, headers={"if-match": etag}, json={"enabled": enabled})
        assert response.status_code == 200, response.text
        return response.headers["etag"]

    async def lose_acknowledgement():
        raise LeaseLost()

    async with p.borrower.borrow(p.device, **p.options) as session:
        disabled = await set_enabled(False, p.store.headers["etag"])
        assert await p.synchronizer.scan() == 1
        enabled = await set_enabled(True, disabled)
        session.after_update = lose_acknowledgement
        assert await p.synchronizer.scan() == 0
        assert "BACKUP_TOKEN" in session.values

        await set_enabled(False, enabled)
        pending = await p.service.client.get(sessions)
        assert pending.json()["items"][0]["status"] == "pending"
        assert await p.synchronizer.scan() == 1
        assert "BACKUP_TOKEN" not in session.values
        removed = await p.service.client.get(sessions)
        item = removed.json()["items"][0]
        assert item["status"] == "applied" and item["applied_credential_version"] is None


async def test_disabled_store_removal_survives_new_session_owner(dual_prepared):
    p = dual_prepared
    runtime = p.service.runtime
    path = f"{p.service.api}/secret-stores/{p.store.json()['id']}"
    async with p.borrower.borrow(p.device, **p.options) as session:
        assert "BACKUP_TOKEN" in session.values
        disabled = await p.service.client.patch(
            path, headers={"if-match": p.store.headers["etag"]}, json={"enabled": False}
        )
        assert disabled.status_code == 200, disabled.text
        assert await p.synchronizer.scan() == 1

    # A replacement process sees the persisted head and native Session, without the old owner's observations.
    restarted = replace(runtime)
    replacement = await restarted.environment_contexts.get(p.lease, p.mount)
    assert replacement.owner.observed(p.external) is None
    with pytest.raises(EnvironmentError, match="credential is unavailable"):
        async with replacement.borrow(p.device, **p.options):
            pytest.fail("A disabled credential must prevent borrowing")
    assert p.device.opens == 1 and p.device.attaches == 1
    assert "BACKUP_TOKEN" not in session.values
    assert await Synchronizer(restarted).scan() == 0
    evidence = await p.service.client.get(f"{p.service.api}/egress-credentials/{p.external}/sessions")
    assert evidence.status_code == 200, evidence.text
    item = evidence.json()["items"][0]
    assert item["status"] == "applied" and item["applied_credential_version"] is None


async def test_store_update_reprobes_an_evicted_credential_without_waiting_for_poll(dual_prepared, vault_http):
    p = dual_prepared
    path = f"{p.service.api}/egress-credentials/{p.external}"
    async with p.borrower.borrow(p.device, **p.options) as session:
        vault_http.destroyed = True
        assert (await p.service.client.post(f"{path}/refresh")).status_code == 202
        pending = (await p.service.client.get(f"{path}/sessions")).json()["items"][0]
        assert pending["status"] == "pending"
        assert await p.synchronizer.scan() == 1 and "BACKUP_TOKEN" not in session.values
        evicted = (await p.service.client.get(f"{path}/sessions")).json()["items"][0]
        assert evicted["status"] == "applied" and evicted["applied_credential_version"] is None

        vault_http.destroyed = False
        vault_http.value = "after-store-update"
        # Reconciliation preserves a known absence until the Store generation changes.
        await p.borrower.owner.synchronize(force=True)
        assert "BACKUP_TOKEN" not in session.values
        changed = await p.service.client.patch(
            f"{p.service.api}/secret-stores/{p.store.json()['id']}",
            headers={"if-match": p.store.headers["etag"]},
            json={"config": {"url": "https://other.example"}, "credential": STORE["credential"]},
        )
        assert changed.status_code == 200, changed.text
        assert await p.synchronizer.scan() == 1
        assert session.values["BACKUP_TOKEN"] == "after-store-update"
        assert vault_http.requests[-1].url.host == "other.example"


async def test_unchanged_poll_records_a_fresh_observation_without_waking_sessions(
    dual_prepared, vault_http, monkeypatch
):
    p = dual_prepared
    async with p.borrower.borrow(p.device, **p.options):
        row, _ = await read_external(p.service, p.external)
        redis = p.service.runtime.redis
        publish = AsyncMock(wraps=redis.publish)
        monkeypatch.setattr(redis, "publish", publish)
        await p.synchronizer.poll()
        after, _ = await read_external(p.service, p.external)
        assert after.external_observation_version == row.external_observation_version + 1
        assert after.credential_version == row.credential_version
        assert not p.synchronizer.changed.is_set() and not p.synchronizer.notified
        publish.assert_not_called()


async def test_external_poll_propagates_change_and_durable_absence_without_a_notification(dual_prepared, vault_http):
    p = dual_prepared
    # A separate synchronizer models a process observing only PostgreSQL, without the publisher's local wakeups.
    other = Synchronizer(p.service.runtime)
    await p.synchronizer.poll()
    assert await p.service.runtime.redis.exists(f"a13n:egress-refresh-gate:{p.external}") == 0
    async with p.borrower.borrow(p.device, **p.options) as session:
        vault_http.value = "external-twice"
        await p.synchronizer.poll()
        gate = f"a13n:egress-refresh-gate:{p.external}"
        assert await p.service.runtime.redis.ttl(gate) > 0
        before = len(vault_http.requests)
        await other.poll()
        assert len(vault_http.requests) == before
        assert await other.scan() == 1 and session.values["BACKUP_TOKEN"] == "external-twice"
        assert len(vault_http.requests) == before  # The changed observation seeded the new revision's cache key.
        await p.service.runtime.redis.delete(gate)
        p.synchronizer.local_gate.clear()
        vault_http.destroyed = True
        await p.synchronizer.poll()
        assert await other.scan() == 1
        assert "BACKUP_TOKEN" not in session.values
        async with short_session(p.service.runtime.storage) as db:
            row = (
                await db.scalars(select(SessionCredentialRow).where(SessionCredentialRow.credential_id == p.external))
            ).one()
            assert (
                row.applied_credential_version
                is row.applied_session_id
                is row.applied_device_generation
                is row.applied_at
                is None
            )
        path = f"{p.service.api}/egress-credentials/{p.external}"
        still_active = await p.service.client.get(path)
        assert still_active.json()["state"] == "active"
        vault_http.destroyed = False  # Reappears at the same plaintext as the last successful fetch.
        await p.service.runtime.redis.delete(gate)
        p.synchronizer.local_gate.clear()
        await p.synchronizer.poll()
        assert await other.scan() == 1 and session.values["BACKUP_TOKEN"] == "external-twice"
