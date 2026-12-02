from __future__ import annotations

import base64
import json
from datetime import UTC, datetime, timedelta
from pathlib import Path

import http_ece
import httpx2
import pytest
from a13n_harness_ui import web_push
from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.live import RootOperationNotice
from a13n_harness_ui.model_runtime import HarnessUiModelResolver
from a13n_harness_ui.notification_origin import notification_origin
from a13n_harness_ui.push_models import PushKeys, PushSubscriptionInput, decode_key
from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
from a13n_harness_ui.storage.database import open_database, transaction
from a13n_harness_ui.storage.models import WebPushSubscriptionRecord
from a13n_harness_ui.storage.push import PushRepository
from a13n_harness_ui.web_push import WebPush
from anyio import Event, create_task_group, fail_after
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import ec, utils
from pydantic import ValidationError
from pydantic_ai.models.function import FunctionModel

from .test_app import _write_configuration

pytestmark = pytest.mark.usefixtures("migrated_databases")


def encoded(value: bytes) -> str:
    return base64.urlsafe_b64encode(value).rstrip(b"=").decode()


def subscription(*, endpoint: str = "https://fcm.googleapis.com/fcm/send/test"):
    key = ec.generate_private_key(ec.SECP256R1())
    return key, PushSubscriptionInput(
        endpoint=endpoint,
        keys=PushKeys(
            p256dh=encoded(
                key.public_key().public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
            ),
            auth=encoded(b"test-auth-secret"),
        ),
        origin="https://anui.example.test:8090",
    )


@pytest.mark.parametrize(
    "endpoint",
    [
        "http://fcm.googleapis.com/send/test",
        "https://127.0.0.1/test",
        "https://fcm.googleapis.com.evil.test/push",
        "https://user:password@fcm.googleapis.com/push",
        "https://fcm.googleapis.com:123/push",
        "https://fcm.googleapis.com/push#fragment",
    ],
)
def test_subscription_rejects_non_browser_destinations(endpoint: str) -> None:
    with pytest.raises(ValidationError):
        subscription(endpoint=endpoint)


def test_subscription_validates_keys_and_origin() -> None:
    _, valid = subscription()
    for keys in ({"p256dh": "bad", "auth": valid.keys.auth}, {"p256dh": valid.keys.p256dh, "auth": "bad"}):
        with pytest.raises(ValidationError):
            PushKeys.model_validate(keys)
    for origin in (
        "http://remote.example",
        "https://example.test/path",
        "https://user@example.test",
        "https://example.test?q=1",
    ):
        with pytest.raises(ValidationError):
            PushSubscriptionInput.model_validate({**valid.model_dump(), "origin": origin})


@pytest.mark.anyio
async def test_webui_push_crud_enforces_auth_origin_and_validation(tmp_path: Path, monkeypatch) -> None:
    from unittest.mock import AsyncMock

    import httpx

    from .test_webui_access import AUTH, PUBLIC, webui

    provider = AsyncMock(side_effect=AssertionError("Subscription management must not call the push provider"))
    monkeypatch.setattr(httpx2.AsyncClient, "post", provider)
    async with (
        webui(tmp_path, [PUBLIC]) as (server, _),
        httpx.AsyncClient(transport=httpx.ASGITransport(app=server), base_url=PUBLIC) as client,
    ):
        config = "/api/push/configuration"
        assert (await client.get(config)).status_code == 401
        response = await client.get(config, headers=AUTH)
        assert response.status_code == 200
        assert len(decode_key(response.json()["public_key"])) == 65
        _, subscription_input = subscription()
        body = {**subscription_input.model_dump(mode="json"), "origin": PUBLIC}
        url = "/api/push/subscription"
        wrong_origin = {**AUTH, "Origin": "https://other.example"}
        assert (await client.put(url, json=body)).status_code == 401
        assert (await client.put(url, headers=wrong_origin, json=body)).status_code == 403
        invalid = await client.put(url, headers=AUTH, json={**body, "endpoint": "https://127.0.0.1/private"})
        assert invalid.status_code == 400
        saved = await client.put(url, headers=AUTH, json=body)
        assert saved.status_code == 200, saved.text
        repeated = await client.put(url, headers=AUTH, json=body)
        assert repeated.status_code == 200 and repeated.json() == saved.json()
        selected = f"/api/push/subscriptions/{saved.json()['subscription_id']}"
        assert (await client.post(f"{selected}/activity")).status_code == 401
        assert (await client.post(f"{selected}/activity", headers=wrong_origin)).status_code == 403
        assert (await client.post(f"{selected}/activity", headers=AUTH)).status_code == 204
        assert (await client.delete(selected, headers=AUTH)).status_code == 204
        assert (await client.delete(selected, headers=AUTH)).status_code == 204
        assert (await client.post(f"{selected}/activity", headers=AUTH)).status_code == 404
    provider.assert_not_awaited()


@pytest.mark.anyio
async def test_repository_persists_key_and_expires_unmaintained_subscriptions(tmp_path: Path) -> None:
    path = tmp_path / "metadata.sqlite3"
    settings = StorageSettings(data_root=tmp_path)
    _, device = subscription()
    async with open_database(path, settings) as first, open_database(path, settings) as second:
        one, two = PushRepository(first.sessions), PushRepository(second.sessions)
        keys: list[str] = []

        async def save_key(repo: PushRepository) -> None:
            keys.append(await repo.private_key())

        async with create_task_group() as tasks:
            tasks.start_soon(save_key, one)
            tasks.start_soon(save_key, two)
            tasks.start_soon(one.save, device)
            tasks.start_soon(two.save, device)
        assert len(set(keys)) == 1
        saved = await one.get(device.subscription_id)
        assert saved == device
        assert await two.recipients() == ()
        assert await one.mark_active(device.subscription_id)
        assert await two.recipients() == (device,)
        await one.remove(device.subscription_id, expected_auth="old-auth")
        assert await one.get(device.subscription_id) is not None
    async with open_database(path, settings) as reopened:
        repository = PushRepository(reopened.sessions)
        assert await repository.private_key() == keys[0]
        assert await repository.get(device.subscription_id) is not None
        async with transaction(reopened.sessions) as session:
            record = await session.get(WebPushSubscriptionRecord, device.subscription_id)
            assert record is not None
            record.updated_at = datetime.now(UTC) - timedelta(days=91)
        assert await repository.recipients() == ()
        assert await repository.get(device.subscription_id) is None


@pytest.mark.anyio
async def test_initialized_push_key_read_does_not_wait_for_an_unrelated_writer(tmp_path: Path) -> None:
    async with open_database(tmp_path / "metadata.sqlite3", StorageSettings(data_root=tmp_path)) as database:
        repository = PushRepository(database.sessions)
        key = await repository.private_key()
        entered, release = Event(), Event()

        async def hold_writer() -> None:
            async with transaction(database.sessions):
                entered.set()
                await release.wait()

        async with create_task_group() as tasks:
            tasks.start_soon(hold_writer)
            await entered.wait()
            try:
                with fail_after(2):
                    assert await repository.private_key() == key
                assert database.sessions.write_lock.locked()
            finally:
                release.set()


@pytest.mark.anyio
async def test_push_encrypts_preview_and_signs_valid_vapid_with_port(tmp_path: Path) -> None:
    receiver, device = subscription()
    requests: list[httpx2.Request] = []

    def accept(request: httpx2.Request) -> httpx2.Response:
        requests.append(request)
        return httpx2.Response(201)

    async with open_harness_ui_app(HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"))) as app:
        async with httpx2.AsyncClient(transport=httpx2.MockTransport(accept)) as client:
            push = WebPush(app._store, client)
            await push.repository.save(device)
            public = await push.configuration()
            assert (await push.test(device.subscription_id)).accepted
            request = requests[0]
            payload = json.loads(
                http_ece.decrypt(
                    request.content, private_key=receiver, auth_secret=decode_key(device.keys.auth), version="aes128gcm"
                )
            )
            assert payload["path"] == "/settings/notifications"
            assert payload["tag"] == "a13n-harness-ui.test"
            assert b"Harness UI" not in request.content
            assert request.headers["Content-Encoding"] == "aes128gcm"
            assert request.headers["TTL"] == "3600"
            assert len(request.headers["Topic"]) == 32
            token, public_header = request.headers["Authorization"].removeprefix("vapid t=").split(",k=")
            assert public_header == public.public_key
            header, claims, signature = token.split(".")
            claim = json.loads(decode_key(claims))
            assert claim["aud"] == "https://fcm.googleapis.com"
            assert claim["sub"] == device.origin
            assert datetime.now(UTC).timestamp() < claim["exp"] < datetime.now(UTC).timestamp() + 3601
            sig = decode_key(signature)
            der = utils.encode_dss_signature(int.from_bytes(sig[:32]), int.from_bytes(sig[32:]))
            ec.EllipticCurvePublicKey.from_encoded_point(ec.SECP256R1(), decode_key(public.public_key)).verify(
                der, f"{header}.{claims}".encode(), ec.ECDSA(hashes.SHA256())
            )


@pytest.mark.anyio
@pytest.mark.parametrize(
    "status,attempts,removed",
    [
        (201, 1, False),
        (410, 1, True),
        (404, 1, True),
        (403, 1, False),
        (429, 2, False),
        (503, 2, False),
        (307, 1, False),
    ],
)
async def test_provider_failures_are_bounded_and_expired_subscriptions_removed(
    tmp_path: Path, status: int, attempts: int, removed: bool, monkeypatch: pytest.MonkeyPatch
) -> None:
    _, device = subscription()
    requests = []
    backoffs = []

    async def backoff(seconds):
        backoffs.append(seconds)

    monkeypatch.setattr(web_push, "sleep", backoff)

    def respond(request):
        requests.append(request)
        return httpx2.Response(status, headers={"Location": "http://127.0.0.1/private"})

    async with open_harness_ui_app(HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"))) as app:
        async with httpx2.AsyncClient(transport=httpx2.MockTransport(respond)) as client:
            push = WebPush(app._store, client)
            await push.repository.save(device)
            assert (await push.test(device.subscription_id)).accepted is (status == 201)
            assert len(requests) == attempts
            assert backoffs == [1] * (attempts - 1)
            assert (await push.repository.get(device.subscription_id) is None) is removed
            await push.repository.remove(device.subscription_id)
            assert not await push._deliver(device, {"tag": "removed"})
            assert len(requests) == attempts


@pytest.mark.anyio
async def test_webui_run_push_does_not_need_any_browser_observer(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    configuration = _write_configuration(tmp_path)
    receiver, template = subscription()
    delivered = Event()
    payloads = []

    async def stream(messages, info):
        yield "Fixed **background delivery** without an open browser."

    async def resolve(self, context, model_id):
        return FunctionModel(stream_function=stream)

    async def post(self, url, **kwargs):
        # Mock the external boundary only; App, settlement, worker and crypto are real.
        payloads.append(
            json.loads(
                http_ece.decrypt(kwargs["content"], private_key=receiver, auth_secret=decode_key(template.keys.auth))
            )
        )
        delivered.set()
        return httpx2.Response(201)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    monkeypatch.setattr(httpx2.AsyncClient, "post", post)
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"))
    async with open_harness_ui_app(settings, configuration_path=configuration, host_mode="webui") as app:
        thread = await app.create_thread(title="Background work")
        browser_id = "browser_" + "a" * 32
        saved = await app.subscribe_push(template.model_copy(update={"only_browser_id": browser_id}))
        assert saved.subscription_id == template.subscription_id
        await app.record_push_activity(saved.subscription_id)
        with notification_origin(browser_id):
            receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Fix delivery")
        result = await app.wait_root_operation(receipt.receipt_id, timeout_seconds=10)
        assert result.status == "completed"
        with fail_after(5):
            await delivered.wait()
        assert payloads == [
            {
                "title": "Task completed · Background work",
                "body": "Fixed background delivery without an open browser.",
                "tag": f"a13n-harness-ui.{receipt.receipt_id}",
                "path": f"/threads/{thread.thread_id}",
            }
        ]
        await app.unsubscribe_push(saved.subscription_id)


def test_queue_capacity_does_not_block_settlement(tmp_path: Path) -> None:
    # Construct the queue without opening a network client or database.
    from types import SimpleNamespace
    from typing import Any, cast

    push = WebPush(cast(Any, SimpleNamespace(database=SimpleNamespace(sessions=None))), cast(Any, None))
    notice = RootOperationNotice(receipt_id="receipt-one", status="completed", brief="Done")
    for _ in range(200):
        push.enqueue("thread-one", notice)
    assert push._send.statistics().current_buffer_used == 128


@pytest.mark.anyio
async def test_activity_cutoff_is_strict_server_time_and_reconciliation_is_not_activity(tmp_path, monkeypatch):
    import a13n_harness_ui.storage.push as storage_push

    now = datetime(2026, 9, 18, 12, tzinfo=UTC)

    class Clock(datetime):
        @classmethod
        def now(cls, tz=None):
            return now

    monkeypatch.setattr(storage_push, "datetime", Clock)
    async with open_database(tmp_path / "metadata.sqlite3", StorageSettings(data_root=tmp_path)) as database:
        repository = PushRepository(database.sessions)
        devices = [subscription(endpoint=f"https://fcm.googleapis.com/fcm/send/{i}")[1] for i in range(4)]
        for device in devices:
            await repository.save(device)
        async with transaction(database.sessions) as session:
            for device, age in zip(
                devices[:3], [timedelta(hours=5), timedelta(hours=6), timedelta(hours=7)], strict=True
            ):
                record = await session.get(WebPushSubscriptionRecord, device.subscription_id)
                record.last_active_at = now - age
        assert await repository.recipients() == (devices[0],)
        # Saving keys/origin must not extend the activity window.
        await repository.save(devices[2])
        assert await repository.recipients() == (devices[0],)
        assert await repository.mark_active(devices[2].subscription_id)
        assert {d.subscription_id for d in await repository.recipients()} == {
            devices[0].subscription_id,
            devices[2].subscription_id,
        }
        async with transaction(database.sessions) as session:
            record = await session.get(WebPushSubscriptionRecord, devices[2].subscription_id)
            assert record.last_active_at == record.updated_at == now
        await repository.remove(devices[2].subscription_id)
        assert not await repository.mark_active(devices[2].subscription_id)
        assert await repository.get(devices[2].subscription_id) is None


@pytest.mark.parametrize(
    "language,title",
    [("en", "New message from Bot"), ("zh-CN", "Bot 给你发了消息"), ("hi", "Bot से नया संदेश")],
)
def test_bot_message_payload_identifies_the_message_and_preserves_preview(language, title):
    from a13n_harness_ui.bot_models import BOT_THREAD_ID
    from a13n_harness_ui.web_push import notice_payload

    notice = RootOperationNotice(
        receipt_id="same-run", message_id="message-one", status="completed", brief="Actual message"
    )
    payload = notice_payload(BOT_THREAD_ID, "Internal activity", notice, language=language)
    assert payload == {"title": title, "body": "Actual message", "path": "/bot", "tag": "a13n-harness-ui.message-one"}
    other = notice_payload(
        BOT_THREAD_ID, "Internal activity", notice.model_copy(update={"message_id": "message-two"}), language=language
    )
    assert other["tag"] != payload["tag"]
    attention = notice_payload(
        BOT_THREAD_ID,
        "Bot",
        RootOperationNotice(receipt_id="decision", status="suspended", brief="Approve changes?"),
        language=language,
    )
    assert (
        attention["title"]
        == {
            "en": "Bot needs your response",
            "zh-CN": "Bot 需要你的回应",
            "hi": "Bot को आपके जवाब की ज़रूरत है",
        }[language]
    )
    assert attention["path"] == f"/threads/{BOT_THREAD_ID}"


@pytest.mark.anyio
async def test_push_scope_is_per_device_and_rechecked_for_queued_delivery(tmp_path):
    from a13n_harness_ui.bot_models import BOT_THREAD_ID

    from .test_bot import _write_configuration as bot_configuration

    configuration = bot_configuration(tmp_path)
    async with open_harness_ui_app(
        HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data")),
        configuration_path=configuration,
        host_mode="webui",
    ) as app:
        ordinary = await app.create_thread(title="Work")
        await app._threads.bot_thread()
        sent = []
        delivered = Event()

        async def capture(request):
            sent.append(
                (
                    str(request.url),
                    json.loads(
                        http_ece.decrypt(
                            request.content, private_key=receiver, auth_secret=decode_key(bot_device.keys.auth)
                        )
                    ),
                )
            )
            if len(sent) == 3:
                delivered.set()
            return httpx2.Response(201)

        receiver, template = subscription()
        all_device = template.model_copy(update={"scope": "all"})
        bot_device = template.model_copy(
            update={"endpoint": "https://fcm.googleapis.com/fcm/send/bot", "scope": "bot", "language": "zh-CN"}
        )
        async with httpx2.AsyncClient(transport=httpx2.MockTransport(capture)) as client:
            push = WebPush(app._store, client)
            for device in (all_device, bot_device):
                await push.repository.save(device)
                await push.repository.mark_active(device.subscription_id)
            notice = RootOperationNotice(receipt_id="work", status="completed", brief="Done")
            push.enqueue(ordinary.thread_id, notice)
            push.enqueue(BOT_THREAD_ID, notice.model_copy(update={"message_id": "bot-message"}))
            async with create_task_group() as tasks:
                tasks.start_soon(push.run)
                with fail_after(5):
                    await delivered.wait()
                tasks.cancel_scope.cancel()
            assert len(sent) == 3
            bot_deliveries = [payload for endpoint, payload in sent if endpoint == bot_device.endpoint]
            assert len(bot_deliveries) == 1
            assert bot_deliveries[0]["title"] == "Bot 给你发了消息"
            assert bot_deliveries[0]["body"] == "Done"
            assert bot_deliveries[0]["path"] == "/bot"
            own_id = "browser_" + "a" * 32
            own_device = all_device.model_copy(update={"only_browser_id": own_id})
            await push.repository.save(own_device)
            await push.repository.save(all_device)  # legacy refresh omits the audience
            assert (await push.repository.get(own_device.subscription_id)).only_browser_id == own_id
            payload = {"path": "/threads/work", "tag": "queued"}
            for origin in (None, "browser_" + "b" * 32, own_id):
                event = notice.model_copy(update={"origin_browser_id": origin})
                assert await push._deliver(all_device, payload, (ordinary.thread_id, event)) is (origin == own_id)
            assert (await push.test(own_device.subscription_id)).accepted
            changed = all_device.model_copy(update={"scope": "bot", "only_browser_id": None})
            await push.repository.save(changed)
            saved = await push.repository.get(changed.subscription_id)
            assert saved.scope == "bot" and saved.only_browser_id is None
            assert not await push._deliver(all_device, {"path": f"/threads/{ordinary.thread_id}", "tag": "stale"})
            assert len(sent) == 5


@pytest.mark.parametrize("language", ["en", "zh-CN", "hi", "fr"])
def test_execution_payload_titles_are_localized_with_english_fallback(language):
    from a13n_harness_ui.web_push import notice_payload

    notice = RootOperationNotice(receipt_id="receipt", status="failed", brief="Stopped")
    payload = notice_payload("thread", None, notice, language=language)
    assert payload["title"] == {
        "en": "Task failed · Conversation",
        "zh-CN": "任务失败 · 聊天",
        "hi": "टास्क विफल · चैट",
    }.get(language, "Task failed · Conversation")
