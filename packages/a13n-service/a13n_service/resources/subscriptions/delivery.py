"""Webhook delivery: staging a transition's deliveries in the outbox, and the sender that settles each claim.

Deliveries follow the Standard Webhooks scheme: `webhook-signature` is `v1,<base64 HMAC-SHA256>` over
"<delivery id>.<timestamp>." and the body, keyed by the base64-decoded signing secret without its `whsec_`
prefix. Receivers verify it with a Standard Webhooks library and deduplicate by `webhook-id`: a retry after an
uncertain result can deliver twice, and deliveries are not ordered.
"""

import base64
import hashlib
import hmac
import json
import time
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import anyio
import httpx2
from a13n_harness.providers.endpoint_policy import EndpointPolicy
from a13n_logging import exception_details, get_logger
from pydantic import JsonValue
from sqlalchemy import Integer, String, column, func, or_, select, true, values
from sqlalchemy.dialects.postgresql import ARRAY
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import aliased

from a13n_service.infra.crypto import Envelope, KeyRing, secret_hash
from a13n_service.infra.db import Storage, short_session, transaction
from a13n_service.infra.errors import ServiceError
from a13n_service.infra.ids import new_object_id
from a13n_service.infra.outbound import open_http
from a13n_service.infra.outbox import Claim, OutboxRow, Undelivered, enqueue_batch, prepare, secret_location, settle
from a13n_service.resources.subscriptions.schemas import (
    SECRET_UNAVAILABLE,
    LifecycleKind,
    WebhookTarget,
    signing_key,
)
from a13n_service.resources.subscriptions.service import signing_location
from a13n_service.resources.subscriptions.tables import SubscriptionRow

logger = get_logger(__name__)

DELIVERY_HEADER = "webhook-id"
TIMESTAMP_HEADER = "webhook-timestamp"
SIGNATURE_HEADER = "webhook-signature"


@dataclass(frozen=True, slots=True)
class Subject:
    """The identities available on a lifecycle event for subscription filtering."""

    workspace_id: str
    agent_id: str | None = None
    session_id: str | None = None
    thread_id: str | None = None
    schedule_id: str | None = None


def webhook_target(keys: KeyRing, subscription: SubscriptionRow, delivery_id: str) -> dict[str, JsonValue]:
    """The outbox target of one delivery; the secret is re-encrypted for the outbox row `delivery_id`.

    A secret that is not a Standard Webhooks key, such as one stored before that scheme, raises `ValueError`.
    """
    secret = keys.reveal(Envelope.model_validate(subscription.signing_secret), signing_location(subscription))
    signing_key(secret.decode())
    protected = keys.protect(secret, secret_location(subscription.organization_id, delivery_id, "target"))
    return WebhookTarget(url=subscription.url, signing_secret=protected).model_dump(mode="json")


async def stage_webhooks(
    session: AsyncSession,
    keys: KeyRing,
    subject: Subject,
    kinds: Sequence[LifecycleKind],
    payload: Mapping[str, JsonValue],
    *,
    limit: int,
) -> None:
    """Stage one delivery of `payload` per matching subscription and lifecycle kind in the caller's transaction.

    The subscription read here is the selection point; later edits affect only later transitions. `limit` is the
    workspace subscription cap, so it only drops subscriptions left over after the cap was lowered, and says so.
    Each delivery adds its own `id` and `type` to `payload`. A subscription whose signing secret cannot be
    decrypted gets dead deliveries instead, so it never fails the transition.
    """
    await enqueue_batch(
        session, await prepare_webhooks(session, keys, [Transition(subject, kinds, payload)], limit=limit)
    )


@dataclass(frozen=True, slots=True)
class Transition:
    subject: Subject
    kinds: Sequence[LifecycleKind]
    payload: Mapping[str, JsonValue]


async def prepare_webhooks(
    session: AsyncSession, keys: KeyRing, transitions: Sequence[Transition], *, limit: int
) -> list[OutboxRow]:
    """Select subscriptions once for the batch, applying filters and the cap separately to each subject."""
    if not transitions:
        return []
    facts = values(
        column("ordinal", Integer),
        column("workspace_id", String),
        column("agent_id", String),
        column("session_id", String),
        column("thread_id", String),
        column("schedule_id", String),
        column("kinds", ARRAY(String)),
        name="transitions",
    ).data(
        [
            (
                i,
                t.subject.workspace_id,
                t.subject.agent_id,
                t.subject.session_id,
                t.subject.thread_id,
                t.subject.schedule_id,
                list(t.kinds),
            )
            for i, t in enumerate(transitions)
        ]
    )
    matches = (
        select(SubscriptionRow)
        .where(
            SubscriptionRow.workspace_id == facts.c.workspace_id,
            SubscriptionRow.enabled,
            SubscriptionRow.kinds.has_any(facts.c.kinds),
            *(
                or_(~SubscriptionRow.filter.has_key(name), SubscriptionRow.filter[name].astext == facts.c[name])
                for name in ("agent_id", "session_id", "thread_id", "schedule_id")
            ),
        )
        .order_by(SubscriptionRow.id)
        .limit(limit + 1)
        # A subscription cannot be deleted between copying its destination and committing the outbox rows.
        .with_for_update(read=True, key_share=True)
        .lateral()
    )
    subscription = aliased(SubscriptionRow, matches)
    selected = await session.execute(
        select(
            facts.c.ordinal,
            func.row_number().over(partition_by=facts.c.ordinal, order_by=subscription.id),
            subscription,
        ).select_from(facts.join(matches, true()))
    )
    rows: list[OutboxRow] = []
    # The per-subject rank identifies the overflow row.
    # Outer query order is deliberately unspecified.
    for ordinal, match_no, matched in selected:
        transition = transitions[ordinal]
        if match_no > limit:
            logger.warning(
                "Matching subscriptions exceed the workspace cap",
                extra={"workspace_id": transition.subject.workspace_id, "limit": limit},
            )
            continue
        for kind in transition.kinds:
            if kind in matched.kinds:
                rows.append(_prepare(keys, matched, {**transition.payload, "type": kind}))
    return rows


def _prepare(keys: KeyRing, subscription: SubscriptionRow, payload: dict[str, JsonValue]) -> OutboxRow:
    # The delivery ID is the outbox row ID, the dedupe identity receivers see, and the secret's AAD.
    delivery_id = new_object_id("obx")
    dead = None
    try:
        target = webhook_target(keys, subscription, delivery_id)
    except (ServiceError, ValueError) as error:
        logger.error(
            "Subscription signing secret is unavailable",
            extra={"subscription_id": subscription.id, "exception_details": exception_details(error)},
        )
        target, dead = {"url": subscription.url}, SECRET_UNAVAILABLE
    return prepare(
        organization_id=subscription.organization_id,
        workspace_id=subscription.workspace_id,
        kind="webhook",
        row_id=delivery_id,
        subscription_id=subscription.id,
        target=target,
        payload={**payload, "id": delivery_id},
        dead=dead,
    )


def signature(key: bytes, timestamp: str, delivery_id: str, body: bytes) -> str:
    """The `webhook-signature` value: `v1,` and the standard-base64 HMAC-SHA256 over the delivery and body."""
    digest = hmac.new(key, f"{delivery_id}.{timestamp}.".encode() + body, hashlib.sha256).digest()
    return "v1," + base64.b64encode(digest).decode("ascii")


@dataclass(frozen=True, slots=True)
class WebhookSender:
    """The outbox handler for `webhook` rows: one signed POST per claim, then settlement under that claim."""

    storage: Storage
    keys: KeyRing
    policy: EndpointPolicy
    timeout: float  # bounds the whole POST; it stays below the outbox claim lease

    async def __call__(self, claim: Claim) -> None:
        # A subscription deletion may revoke a claim already leased by this worker.
        async with short_session(self.storage) as session:
            if not await session.scalar(
                select(OutboxRow.id).where(
                    OutboxRow.id == claim.id,
                    OutboxRow.status == "pending",
                    OutboxRow.lease_token_hash == secret_hash(claim.token),
                    OutboxRow.lease_expires_at > func.now(),
                )
            ):
                return
        error = await self._post(claim)
        if error is not None:
            raise Undelivered(error)
        async with transaction(self.storage) as session:
            await settle(session, claim, "delivered")

    async def _post(self, claim: Claim) -> str | None:
        """None when the receiver accepted the delivery, otherwise a short reason without secrets.

        The status alone decides; the response body is never read. Redirects are not followed, and the policy
        validates the declared destination URL on every attempt.
        """
        try:
            target = WebhookTarget.model_validate(claim.target)
            secret = self.keys.reveal(target.signing_secret, secret_location(claim.organization_id, claim.id, "target"))
            try:
                key = signing_key(secret.decode())
            except ValueError:  # staged before the Standard Webhooks scheme: re-key and let new deliveries replace it
                return SECRET_UNAVAILABLE
            body = json.dumps(claim.payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()
            timestamp = str(int(time.time()))
            headers = {
                "content-type": "application/json",
                DELIVERY_HEADER: claim.id,
                TIMESTAMP_HEADER: timestamp,
                SIGNATURE_HEADER: signature(key, timestamp, claim.id, body),
            }
            with anyio.fail_after(self.timeout):
                async with (
                    open_http(self.policy, timeout=self.timeout, max_bytes=0) as client,
                    client.stream("POST", target.url, content=body, headers=headers) as response,
                ):
                    status = response.status_code
        except (httpx2.HTTPError, ServiceError, ValueError, TimeoutError) as error:
            return type(error).__name__
        return None if 200 <= status < 300 else f"HTTP {status}"
