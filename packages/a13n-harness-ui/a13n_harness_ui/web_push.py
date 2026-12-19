"""App-owned Web Push transport, independent of browser connections and Runs."""

from __future__ import annotations

import base64
import json
import time
from hashlib import sha256
from urllib.parse import quote, urlsplit

import http_ece
import httpx2
from a13n_logging import get_logger
from anyio import CapacityLimiter, WouldBlock, create_memory_object_stream, create_task_group, sleep
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec
from py_vapid import Vapid

from a13n_harness_ui.bot_models import BOT_THREAD_ID
from a13n_harness_ui.errors import HarnessUiError
from a13n_harness_ui.live import InboxNotice, RootOperationNotice
from a13n_harness_ui.push_models import PushConfiguration, PushSubscriptionInput, PushTestResult, decode_key
from a13n_harness_ui.storage import LocalStore
from a13n_harness_ui.storage.push import PushRepository

_LOG = get_logger("a13n_harness_ui.web_push")

# Notification text per supported display language; English is the fallback.
_TEXT: dict[str, dict[str, str]] = {
    "en": {
        "bot_message": "New message from Bot",
        "inbox": "New in Inbox",
        "bot_attention": "Bot needs your response",
        "completed": "Task completed",
        "failed": "Task failed",
        "suspended": "Your input is needed",
        "goal_verified": "Goal verified by the Agent",
        "goal_incomplete": "Goal not verified",
        "conversation": "Conversation",
        "test_title": "Harness UI test notification",
        "test_body": "Background notifications can reach this device even when WebUI is closed.",
    },
    "zh-CN": {
        "bot_message": "Bot 给你发了消息",
        "inbox": "收件箱新消息",
        "bot_attention": "Bot 需要你的回应",
        "completed": "任务已完成",
        "failed": "任务失败",
        "suspended": "需要你的输入",
        "goal_verified": "Agent 已验证目标",
        "goal_incomplete": "目标未验证",
        "conversation": "聊天",
        "test_title": "Harness UI 测试通知",
        "test_body": "WebUI 关闭后仍可向此设备发送后台通知。",
    },
    "hi": {
        "bot_message": "Bot से नया संदेश",
        "inbox": "Inbox में नया",
        "bot_attention": "Bot को आपके जवाब की ज़रूरत है",
        "completed": "टास्क पूरा हुआ",
        "failed": "टास्क विफल",
        "suspended": "आपके इनपुट की ज़रूरत है",
        "goal_verified": "Agent ने लक्ष्य की पुष्टि की",
        "goal_incomplete": "लक्ष्य की पुष्टि नहीं हुई",
        "conversation": "चैट",
        "test_title": "Harness UI टेस्ट सूचना",
        "test_body": "WebUI बंद होने पर भी इस डिवाइस पर बैकग्राउंड सूचनाएँ भेजी जा सकती हैं।",
    },
    "ja": {
        "bot_message": "Bot から新しいメッセージ",
        "inbox": "受信トレイに新着あり",
        "bot_attention": "Bot が返信を待っています",
        "completed": "タスクが完了しました",
        "failed": "タスクが失敗しました",
        "suspended": "入力が必要です",
        "goal_verified": "エージェントが目標の達成を確認しました",
        "goal_incomplete": "目標の達成は確認できていません",
        "conversation": "会話",
        "test_title": "Harness UI のテスト通知",
        "test_body": "WebUI を閉じていても、この端末でバックグラウンド通知を受け取れます。",
    },
    "ko": {
        "bot_message": "봇이 새 메시지를 보냈습니다",
        "inbox": "받은 알림에 새 항목이 있습니다",
        "bot_attention": "봇이 답변을 기다리고 있습니다",
        "completed": "작업 완료",
        "failed": "작업 실패",
        "suspended": "입력이 필요합니다",
        "goal_verified": "에이전트가 목표 달성을 확인했습니다",
        "goal_incomplete": "목표 달성이 확인되지 않았습니다",
        "conversation": "대화",
        "test_title": "Harness UI 테스트 알림",
        "test_body": "WebUI를 닫아도 이 기기에서 백그라운드 알림을 받을 수 있습니다.",
    },
    "es": {
        "bot_message": "Nuevo mensaje de Bot",
        "inbox": "Novedad en la bandeja de entrada",
        "bot_attention": "Bot espera tu respuesta",
        "completed": "Tarea completada",
        "failed": "La tarea falló",
        "suspended": "Se necesita tu intervención",
        "goal_verified": "El agente verificó el objetivo",
        "goal_incomplete": "Objetivo sin verificar",
        "conversation": "Conversación",
        "test_title": "Notificación de prueba de Harness UI",
        "test_body": "Este dispositivo puede recibir notificaciones en segundo plano aunque WebUI esté cerrada.",
    },
    "pt-BR": {
        "bot_message": "Nova mensagem do Bot",
        "inbox": "Novidade na caixa de entrada",
        "bot_attention": "O Bot aguarda sua resposta",
        "completed": "Tarefa concluída",
        "failed": "A tarefa falhou",
        "suspended": "Sua intervenção é necessária",
        "goal_verified": "O agente verificou o objetivo",
        "goal_incomplete": "Objetivo não verificado",
        "conversation": "Conversa",
        "test_title": "Notificação de teste do Harness UI",
        "test_body": "Este dispositivo pode receber notificações em segundo plano mesmo com a WebUI fechada.",
    },
    "de": {
        "bot_message": "Neue Nachricht vom Bot",
        "inbox": "Neu im Posteingang",
        "bot_attention": "Der Bot wartet auf deine Antwort",
        "completed": "Aufgabe abgeschlossen",
        "failed": "Aufgabe fehlgeschlagen",
        "suspended": "Deine Eingabe ist erforderlich",
        "goal_verified": "Der Agent hat das Ziel überprüft",
        "goal_incomplete": "Ziel noch nicht bestätigt",
        "conversation": "Unterhaltung",
        "test_title": "Testbenachrichtigung von Harness UI",
        "test_body": "Dieses Gerät kann auch bei geschlossener WebUI Hintergrundbenachrichtigungen empfangen.",
    },
    "fr": {
        "bot_message": "Nouveau message du Bot",
        "inbox": "Nouveau dans la boîte de réception",
        "bot_attention": "Le Bot attend votre réponse",
        "completed": "Tâche terminée",
        "failed": "La tâche a échoué",
        "suspended": "Votre intervention est nécessaire",
        "goal_verified": "L'agent a vérifié l'objectif",
        "goal_incomplete": "Objectif non vérifié",
        "conversation": "Conversation",
        "test_title": "Notification de test de Harness UI",
        "test_body": "Cet appareil peut recevoir des notifications en arrière-plan même quand la WebUI est fermée.",
    },
}


def _text(language: str) -> dict[str, str]:
    return _TEXT.get(language, _TEXT["en"])


def inbox_path(thread_id: str, item_id: str) -> str:
    """Open the posting conversation at the item's location."""
    base = "/bot" if thread_id == BOT_THREAD_ID else f"/threads/{quote(thread_id, safe='')}"
    return f"{base}?inbox={quote(item_id, safe='')}"


_BOT_PATHS = {"/bot", f"/threads/{BOT_THREAD_ID}", "/settings/notifications"}


def in_scope(
    scope: str, thread_id: str, notice: RootOperationNotice | InboxNotice, only_browser_id: str | None = None
) -> bool:
    if only_browser_id is not None and notice.origin_browser_id != only_browser_id:
        return False
    if scope == "inbox":
        return isinstance(notice, InboxNotice)
    if scope == "bot":
        return thread_id == BOT_THREAD_ID
    return True


def notice_payload(
    thread_id: str, thread_title: str | None, notice: RootOperationNotice | InboxNotice, *, language: str
) -> dict[str, str]:
    """Present messages as messages, keeping execution outcomes distinct."""
    text = _text(language)
    if isinstance(notice, InboxNotice):
        return {
            "title": f"{text['inbox']} · {notice.title[:80]}",
            "body": notice.brief[:180],
            "tag": f"a13n-harness-ui.{notice.item_id}",
            "path": inbox_path(thread_id, notice.item_id),
        }
    bot = thread_id == BOT_THREAD_ID
    origin = notice.schedule_origin
    path = (
        f"/schedules/{quote(origin.schedule_id, safe='')}/runs/{quote(origin.occurrence_id, safe='')}"
        if origin is not None
        else "/bot"
        if bot and notice.message_id is not None
        else f"/threads/{quote(thread_id, safe='')}"
    )
    if bot and notice.message_id is not None:
        title = text["bot_message"]
    elif bot and notice.status == "suspended":
        title = text["bot_attention"]
    else:
        title = text[notice.status]
        title += f" · {(thread_title or text['conversation'])[:80]}"
    return {
        "title": title,
        "body": notice.brief[:180],
        "tag": f"a13n-harness-ui.{notice.message_id or notice.receipt_id}",
        "path": path,
    }


class WebPush:
    def __init__(self, store: LocalStore, client: httpx2.AsyncClient) -> None:
        self.repository = PushRepository(store.database.sessions)
        self._store = store
        self._client = client
        self._send, self._receive = create_memory_object_stream[tuple[str, RootOperationNotice | InboxNotice]](128)
        self._limiter = CapacityLimiter(4)

    async def _key(self) -> ec.EllipticCurvePrivateKey:
        key = serialization.load_pem_private_key((await self.repository.private_key()).encode(), password=None)
        if not isinstance(key, ec.EllipticCurvePrivateKey):
            raise HarnessUiError("Stored Web Push key is invalid.", code="push_key_invalid")
        return key

    async def configuration(self) -> PushConfiguration:
        public_key = (
            (await self._key())
            .public_key()
            .public_bytes(serialization.Encoding.X962, serialization.PublicFormat.UncompressedPoint)
        )
        return PushConfiguration(public_key=base64.urlsafe_b64encode(public_key).rstrip(b"=").decode())

    def enqueue(self, thread_id: str, notice: RootOperationNotice | InboxNotice) -> None:
        # A full queue loses a reminder, never blocks or fails a Run settlement.
        try:
            self._send.send_nowait((thread_id, notice))
        except WouldBlock:
            _LOG.warning("Web Push queue full; notification omitted")

    async def run(self) -> None:
        async with self._send, self._receive:
            async for thread_id, notice in self._receive:
                try:
                    thread = await self._store.threads.get(thread_id)
                    if thread is None or thread.archived:
                        continue
                    async with create_task_group() as deliveries:
                        for subscription in await self.repository.recipients():
                            if not in_scope(subscription.scope, thread_id, notice, subscription.only_browser_id):
                                continue
                            payload = notice_payload(thread_id, thread.title, notice, language=subscription.language)
                            deliveries.start_soon(self._deliver, subscription, payload, (thread_id, notice))
                except Exception:
                    # Provider failures are diagnostics, not execution failures.
                    # Never log exception strings containing endpoints or payloads.
                    _LOG.warning("Web Push notification could not be prepared")

    async def test(self, subscription_id: str) -> PushTestResult:
        subscription = await self.repository.get(subscription_id)
        if subscription is None:
            raise HarnessUiError("Enable background notifications again.", code="push_subscription_missing")
        text = _text(subscription.language)
        accepted = await self._deliver(
            subscription,
            {
                "title": text["test_title"],
                "body": text["test_body"],
                "tag": "a13n-harness-ui.test",
                "path": "/settings/notifications",
            },
        )
        return PushTestResult(accepted=accepted)

    async def _deliver(
        self,
        subscription: PushSubscriptionInput,
        payload: dict[str, str],
        source: tuple[str, RootOperationNotice | InboxNotice] | None = None,
    ) -> bool:
        async with self._limiter:
            # Do not deliver a queued snapshot after its subscription was removed.
            current = await self.repository.get(subscription.subscription_id)
            if current is None or current.keys != subscription.keys:
                return False
            if source is not None and not in_scope(current.scope, *source, only_browser_id=current.only_browser_id):
                # Scope may change while this delivery waits for capacity.
                return False
            if source is None and current.scope == "bot" and payload["path"] not in _BOT_PATHS:
                # A test or replayed payload has no notice; its path carries the scope.
                return False
            try:
                key = await self._key()
                endpoint = urlsplit(subscription.endpoint)
                # The library's legacy subject regex rejects valid HTTPS URIs
                # with ports. Our input model validates the complete origin.
                subject = (
                    subscription.origin if subscription.origin.startswith("https://") else "mailto:webpush@localhost"
                )
                headers = Vapid(private_key=key, conf={"no-strict": True}).sign(
                    {
                        "aud": f"{endpoint.scheme}://{endpoint.netloc}",
                        "sub": subject,
                        "exp": int(time.time()) + 3600,
                    }
                )
                content = http_ece.encrypt(
                    json.dumps(payload, ensure_ascii=False).encode(),
                    private_key=ec.generate_private_key(ec.SECP256R1()),
                    dh=decode_key(subscription.keys.p256dh),
                    auth_secret=decode_key(subscription.keys.auth),
                    version="aes128gcm",
                )
                headers.update(
                    {
                        "Content-Encoding": "aes128gcm",
                        "Content-Type": "application/octet-stream",
                        "TTL": "3600",
                        "Urgency": "high",
                        "Topic": sha256(payload["tag"].encode()).hexdigest()[:32],
                    }
                )
                for attempt in range(2):
                    try:
                        response = await self._client.post(
                            subscription.endpoint, content=content, headers=headers, timeout=10, follow_redirects=False
                        )
                    except httpx2.TransportError:
                        if attempt == 0:
                            await sleep(1)
                            continue
                        raise
                    if response.status_code in {404, 410}:
                        await self.repository.remove(subscription.subscription_id, expected_auth=subscription.keys.auth)
                        return False
                    if 200 <= response.status_code < 300:
                        return True
                    if attempt == 0 and (response.status_code == 429 or response.status_code >= 500):
                        await sleep(1)
                        continue
                    _LOG.warning("Web Push service rejected notification", extra={"status_code": response.status_code})
                    return False
            except Exception:
                _LOG.warning("Web Push delivery failed")
            return False
