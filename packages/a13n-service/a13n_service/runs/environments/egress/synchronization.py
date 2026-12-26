"""Apply durable changes to live owners and poll their external credentials."""

import asyncio
import json
import math
import random
from collections import defaultdict
from itertools import batched
from time import monotonic

from a13n_logging import get_logger
from cachetools import TTLCache
from redis.exceptions import RedisError
from sqlalchemy import select, tuple_

from a13n_service.infra.db import short_session
from a13n_service.providers.secret_stores.definition import SecretStoreError
from a13n_service.resources.egress_credentials import external
from a13n_service.resources.egress_credentials.tables import CredentialRow
from a13n_service.resources.egress_signals import CHANNEL
from a13n_service.resources.secret_stores.tables import SecretStoreRow
from a13n_service.runs.environments.egress.tables import SessionCredentialRow
from a13n_service.runs.runtime import Runtime

logger = get_logger(__name__)


class Synchronizer:
    def __init__(self, runtime: Runtime):
        self.runtime = runtime
        self.changed = asyncio.Event()
        self.offset = 0
        self.notified: set[str] = set()
        self.changed_stores: set[str] = set()
        self.local_gate: TTLCache[str, float] = TTLCache(
            maxsize=8192, ttl=2 * (runtime.settings.secrets.refresh_seconds or 1)
        )

    async def scan(self, *, force: bool = False, selective: bool = False) -> int:
        owners = self.runtime.environment_contexts.active()
        if not owners:
            self.offset = 0
            self.notified.clear()
            self.changed_stores.clear()
            return 0
        batch = self.runtime.settings.environments.credential_sync_batch
        # An explicit wakeup reaches every current owner. Ordinary reconciliation is round-robin.
        self.offset %= len(owners)
        selected = owners if force else (owners[self.offset :] + owners[: self.offset])[:batch]
        self.offset += len(selected)
        notified, self.notified = self.notified, set()
        changed_stores, self.changed_stores = self.changed_stores, set()
        row = SessionCredentialRow
        pending = set()
        removals = set()
        targeted = set()
        by_key = {owner.sync_key: owner for owner in selected}
        for keys in batched(by_key, batch, strict=False):
            async with short_session(self.runtime.storage) as session:
                rows = list(
                    await session.execute(
                        select(
                            row.thread_id,
                            row.environment_id,
                            row.binding_name,
                            row.session_version,
                            row.credential_id,
                            row.applied_credential_version,
                            CredentialRow.credential_version,
                            CredentialRow.state,
                            CredentialRow.secret_store_id,
                            CredentialRow.external_tag.is_(None),
                            SecretStoreRow.version,
                            SecretStoreRow.enabled,
                        )
                        .join(CredentialRow, CredentialRow.id == row.credential_id)
                        .outerjoin(SecretStoreRow, external.store_join())
                        .where(
                            tuple_(row.thread_id, row.environment_id, row.binding_name, row.session_version).in_(keys)
                        )
                    )
                )
            for (
                thread,
                environment,
                binding,
                sv,
                credential,
                applied,
                version,
                state,
                store_id,
                null_tag,
                store_version,
                enabled,
            ) in rows:
                key = thread, environment, binding, sv
                observed = by_key[key].observed(credential)
                absent = observed == ((version, store_version), True)
                if credential in notified or store_id in changed_stores:
                    targeted.add(key)
                if applied != version and not absent:
                    pending.add(key)
                    if state == "revoked" or enabled is False or (store_id is not None and null_tag):
                        removals.add(key)

        semaphore = asyncio.Semaphore(8)

        async def apply(owner):
            async with semaphore:
                try:
                    key = owner.sync_key
                    if key in pending or owner.sync_failed:
                        return int(
                            await owner.synchronize(
                                force=(force and (not selective or key in targeted)) or key in removals
                            )
                        )
                except Exception as error:
                    logger.warning(
                        "Session credential synchronization failed",
                        extra={
                            "thread_id": owner.thread_id,
                            "environment_id": owner.key[0],
                            "error_type": type(error).__name__,
                        },
                    )
                return 0

        return sum(await asyncio.gather(*(apply(owner) for owner in selected)))

    async def _admit_poll(self, credential_id: str, interval: float) -> bool:
        now = monotonic()
        if self.local_gate.get(credential_id, 0) > now:
            return False
        try:
            async with asyncio.timeout(0.25):
                admitted = bool(
                    await self.runtime.redis.set(
                        f"a13n:egress-refresh-gate:{credential_id}",
                        "1",
                        nx=True,
                        ex=math.ceil(interval),
                    )
                )
        except (RedisError, TimeoutError):
            self.local_gate[credential_id] = now + interval * random.uniform(1.0, 1.1)
            return True
        if admitted:
            self.local_gate[credential_id] = now + interval
        return admitted

    async def poll(self) -> None:
        interval = self.runtime.settings.secrets.refresh_seconds
        if interval is None:
            return
        owners = defaultdict(list)
        for owner in self.runtime.environment_contexts.active():
            for credential_id in owner.credential_ids:
                owners[credential_id].append(owner)
        semaphore = asyncio.Semaphore(8)

        async def observe(row: CredentialRow, store: SecretStoreRow) -> None:
            async with semaphore:
                if not any(owner.active and row.id in owner.credential_ids for owner in owners[row.id]):
                    return
                if not await self._admit_poll(row.id, interval):
                    return
                try:
                    resolved = await external.resolve_external(
                        self.runtime.secret_stores,
                        self.runtime.secret_resolver,
                        row,
                        store,
                        bypass_cache=True,
                    )
                except SecretStoreError as error:
                    if error.code != "secret_not_found":
                        return
                    tag = None
                else:
                    assert resolved.tag is not None
                    tag = resolved.tag
                current = await external.commit_observation(
                    self.runtime.storage,
                    self.runtime.redis,
                    row,
                    store.version,
                    tag,
                    notify_unchanged=True,
                )
                if current is not None:
                    self.notified.add(row.id)
                    self.changed.set()

        for chunk in batched(owners, self.runtime.settings.environments.credential_sync_batch, strict=False):
            async with short_session(self.runtime.storage) as session:
                rows = list(
                    await session.execute(
                        select(CredentialRow, SecretStoreRow)
                        .join(SecretStoreRow, external.store_join())
                        .where(
                            CredentialRow.id.in_(chunk),
                            CredentialRow.state == "active",
                            CredentialRow.source == "external",
                            SecretStoreRow.enabled.is_(True),
                        )
                    )
                )
            await asyncio.gather(*(observe(row, store) for row, store in rows))

    async def _poll(self, interval: float) -> None:
        while True:
            await asyncio.sleep(interval)
            try:
                await self.poll()
            except Exception as error:
                logger.warning("External credential poll failed", extra={"error_type": type(error).__name__})

    async def run(self) -> None:
        async with asyncio.TaskGroup() as group:
            group.create_task(self._listen(), name="credential-notifications")
            if (interval := self.runtime.settings.secrets.refresh_seconds) is not None:
                group.create_task(self._poll(interval), name="external-credential-poll")
            while True:
                force = self.changed.is_set()
                self.changed.clear()
                try:
                    await self.scan(force=force, selective=True)
                except Exception as error:
                    logger.warning("Credential version scan failed", extra={"error_type": type(error).__name__})
                try:
                    await asyncio.wait_for(
                        self.changed.wait(), timeout=self.runtime.settings.environments.credential_sync_seconds
                    )
                except TimeoutError:
                    pass

    async def _listen(self) -> None:
        interval = self.runtime.settings.environments.credential_sync_seconds
        while True:
            try:
                async with self.runtime.redis.pubsub() as channel:
                    await channel.subscribe(CHANNEL)
                    while True:
                        message = await channel.get_message(ignore_subscribe_messages=True, timeout=interval)
                        if message is None:
                            continue
                        try:
                            data = json.loads(message["data"])
                        except (ValueError, TypeError):
                            continue
                        if not isinstance(data, dict):
                            continue
                        if isinstance(key := data.get("credential_id"), str):
                            self.notified.add(key)
                        if isinstance(key := data.get("store_id"), str):
                            self.changed_stores.add(key)
                        self.changed.set()
            except RedisError:
                await asyncio.sleep(interval)
