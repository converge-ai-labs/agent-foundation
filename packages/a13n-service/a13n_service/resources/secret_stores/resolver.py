"""Resolve detached references and deduplicate bounded bursts of backend I/O."""

import asyncio
import hmac
import secrets
from dataclasses import dataclass, field, replace

from pydantic import BaseModel, ConfigDict, Field, SecretStr, ValidationError

from a13n_service.infra.crypto import Envelope, KeyRing, SecretLocation
from a13n_service.infra.errors import ServiceError
from a13n_service.infra.ttl_cache import TTLCache
from a13n_service.providers.secret_stores.definition import SecretSelector, SecretStoreError
from a13n_service.resources.secret_stores.backends import BoundSecretStore
from a13n_service.resources.secret_stores.value import secret_value


class SecretRef(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True, hide_input_in_errors=True)

    store_id: str
    selector: SecretSelector = Field(repr=False)
    tag_key: str = Field(pattern=r"^[0-9a-f]{64}$", repr=False)

    @classmethod
    def new(cls, store_id: str, selector: SecretSelector) -> "SecretRef":
        return cls(store_id=store_id, selector=selector, tag_key=secrets.token_hex(32))


@dataclass(frozen=True, slots=True)
class ResolvedSecret:
    value: SecretStr = field(repr=False)
    tag: str | None = field(default=None, repr=False)
    cached: bool = field(default=False, compare=False)


def resolve_inline(keys: KeyRing, envelope: dict, location: SecretLocation) -> ResolvedSecret:
    try:
        return ResolvedSecret(
            secret_value(SecretStr(keys.reveal(Envelope.model_validate(envelope), location).decode()))
        )
    except (ValidationError, ValueError):
        raise SecretStoreError("secret_format_invalid") from None
    except ServiceError:
        raise SecretStoreError("secret_store_unavailable", retryable=True) from None


type VersionKey = tuple[str, int, int]


@dataclass(slots=True)
class _Flight:
    task: asyncio.Task[ResolvedSecret]
    fresh: bool


class SecretResolver:
    def __init__(self, keys: KeyRing, burst_cache_seconds: float, operation_seconds: float):
        self.keys = keys
        self.operation_seconds = operation_seconds
        self.cache: TTLCache[VersionKey, ResolvedSecret] = TTLCache(maxsize=512, ttl=burst_cache_seconds)
        self.flights: dict[VersionKey, _Flight] = {}
        self.tasks: set[asyncio.Task[ResolvedSecret]] = set()

    def open_ref(self, envelope: dict, location: SecretLocation) -> SecretRef:
        try:
            return SecretRef.model_validate_json(self.keys.reveal(Envelope.model_validate(envelope), location))
        except ValidationError:
            raise SecretStoreError("secret_format_invalid") from None
        except ServiceError:
            raise SecretStoreError("secret_store_unavailable", retryable=True) from None

    async def _resolve(self, store: BoundSecretStore, ref: SecretRef) -> ResolvedSecret:
        if ref.store_id != store.context.store_id:
            raise SecretStoreError("secret_format_invalid")
        store.validate_selector(ref.selector)
        try:
            async with asyncio.timeout(self.operation_seconds), store.backend(self.keys) as backend:
                value = await backend.resolve(ref.selector)
            secret_value(value)
        except ValueError:
            raise SecretStoreError("secret_format_invalid") from None
        except TimeoutError:
            raise SecretStoreError("secret_store_timeout", retryable=True) from None
        except ServiceError:
            raise SecretStoreError("secret_store_unavailable", retryable=True) from None
        return ResolvedSecret(
            value, hmac.digest(bytes.fromhex(ref.tag_key), value.get_secret_value().encode(), "sha256").hex()
        )

    async def external(
        self,
        store: BoundSecretStore,
        ref: SecretRef,
        *,
        key: VersionKey | None = None,
        bypass_cache: bool = False,
    ) -> ResolvedSecret:
        if key is None:
            return await self._resolve(store, ref)
        if bypass_cache:
            self.cache.discard(key)
        elif (cached := self.cache.get(key)) is not None:
            return replace(cached, cached=True)
        flight = self.flights.get(key)
        if flight is None or (bypass_cache and not flight.fresh):
            task = asyncio.create_task(self._resolve(store, ref), name=f"resolve-secret:{key[0]}")
            flight = self.flights[key] = _Flight(task, bypass_cache)
            self.tasks.add(task)
            task.add_done_callback(lambda done: self._completed(key, done))
        return await asyncio.shield(flight.task)

    def _completed(self, key: VersionKey, task: asyncio.Task[ResolvedSecret]) -> None:
        self.tasks.discard(task)
        current = self.flights.get(key)
        if current is not None and current.task is task:
            del self.flights[key]
            if not task.cancelled() and task.exception() is None:
                self.cache.put(key, task.result())
        if not task.cancelled():
            task.exception()  # The last waiter may have cancelled before the request completed.

    async def aclose(self) -> None:
        tasks = tuple(self.tasks)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        self.cache.clear()
