"""The models.dev model catalog: the last catalog read successfully, revalidated in the background.

A read that finds the catalog old asks for a refresh and returns the catalog it has; only a read before the
first successful refresh waits for one, at most `FETCH_SECONDS`. `run`, a task of the app lifespan, performs the
refreshes one at a time, each bounded by `FETCH_SECONDS` and `MAX_BYTES` and sent under the Service's outbound
endpoint policy, so a cancelled read never aborts one. A failed refresh keeps the last catalog, now stale, and
is retried for a read at least `RETRY_SECONDS` later.
"""

from collections import defaultdict
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from time import monotonic
from typing import Protocol

import anyio
from a13n_harness import ModelCapability, model_catalog_updates
from a13n_harness.model_catalog import OfficialModelCatalog, get_official_model_catalog
from a13n_harness.providers.endpoint_policy import EndpointPolicy
from a13n_harness.providers.model.apis import MODEL_APIS
from a13n_harness.providers.model.aws_bedrock import catalog_api_profile
from a13n_harness.providers.model.definition import ModelProviderDefinition
from a13n_harness.providers.model.openrouter import supports_catalog_audio
from a13n_harness.spec import HarnessModelCharacteristics
from a13n_logging import exception_details, get_logger
from anyio import to_thread
from pydantic_ai.exceptions import UserError

from a13n_service.infra.db import Storage, short_session
from a13n_service.infra.outbound import open_http
from a13n_service.providers.registry import Registry
from a13n_service.resources.models.models_dev import parse_catalog
from a13n_service.resources.models.schemas import CatalogModel, ModelCatalog
from a13n_service.tenancy.access import workspace_scope
from a13n_service.tenancy.authorize import Principal
from a13n_service.tenancy.provider_access import organization_policy, provider_available

logger = get_logger(__name__)

MODELS_DEV_URL = "https://models.dev/catalog.json"
FETCH_SECONDS = 30.0
MAX_BYTES = 8 * 1024 * 1024
REFRESH_SECONDS = 3600.0
RETRY_SECONDS = 60.0


async def run_official_catalog(policy: EndpointPolicy) -> None:
    """Refresh Harness supplements in every role under the Service outbound policy."""

    async def fetch() -> bytes:
        async with open_http(
            policy, timeout=model_catalog_updates.FETCH_SECONDS, max_bytes=model_catalog_updates.MAX_BYTES
        ) as client:
            response = await client.get(model_catalog_updates.OFFICIAL_MODELS_URL)
            response.raise_for_status()
            return response.content

    await model_catalog_updates.run_official_model_updates(fetch)


def catalog_channels(definitions: Iterable[ModelProviderDefinition]) -> frozenset[str]:
    """The catalog channels whose models some registered model provider type serves."""
    return frozenset(channel for definition in definitions for channel in definition.catalog_providers)


class CatalogReader(Protocol):
    async def read(self) -> ModelCatalog: ...


async def read_scoped_catalog(
    storage: Storage,
    actor: Principal,
    workspace_id: str,
    registry: Registry,
    catalog: CatalogReader,
    *,
    provider: str | None = None,
    model: str | None = None,
) -> ModelCatalog:
    async with short_session(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "read")
        selection = await organization_policy(session, scope.organization_id)
    channels: dict[str, list[ModelProviderDefinition]] = defaultdict(list)
    for definition in registry.models.values():
        if provider_available(registry, "model", definition.type, selection):
            for channel in definition.catalog_providers:
                channels[channel].append(definition)
    if isinstance(catalog, ModelsDevCatalog):
        snapshot = await catalog.read_enriched()
        official = None
    else:
        snapshot = await catalog.read()
        official = get_official_model_catalog()

    def project() -> ModelCatalog:
        items = []
        for item in snapshot.items:
            channel, name = item.ref.provider, item.ref.model
            if channel not in channels or (provider is not None and channel != provider):
                continue
            if model is not None and name != model:
                continue
            if official is not None:
                item = _with_official_characteristics(official, item)
            if item.model_api is None:
                facts = _narrow_provider_characteristics(item.characteristics, name, channels[channel])
                if facts is not item.characteristics:
                    item = item.model_copy(update={"characteristics": facts})
            items.append(item)
        return snapshot.model_copy(update={"items": items})

    return await to_thread.run_sync(project)


def _narrow_provider_characteristics(
    characteristics: HarnessModelCharacteristics, model_name: str, definitions: Iterable[ModelProviderDefinition]
) -> HarnessModelCharacteristics:
    """Keep each declared media default if any applicable ordinary calling API accepts it."""
    audio, video = ModelCapability.AUDIO_UNDERSTANDING, ModelCapability.VIDEO_UNDERSTANDING
    unsupported = characteristics.capabilities & {audio, video}
    if not unsupported:
        return characteristics
    for definition in definitions:
        if definition.type == "openrouter" and "/" not in model_name:
            continue
        try:
            provider_profile = definition.model_profile(model_name) if definition.model_profile is not None else None
        except UserError:
            # Provider profiles can reject an ID shared by another definition on this channel.
            continue
        for api in definition.supported_model_apis:
            transport = MODEL_APIS.get(api)
            if transport is None:
                continue
            api_profile = provider_profile
            if definition.type == "aws_bedrock":
                api_profile = catalog_api_profile(model_name, api)
                if api_profile is None:
                    continue
            profile = transport.transport_media_profile({}, provider_profile=api_profile)
            if (
                audio in unsupported
                and profile.get("supports_audio_file_input") is not False
                and profile.get("supported_audio_media_types") != frozenset()
                and definition.type != "cloudflare_ai_gateway"
                and (definition.type != "openrouter" or supports_catalog_audio(model_name))
            ):
                unsupported -= {audio}
            if profile.get("supports_video_input") is not False:
                unsupported -= {video}
            if not unsupported:
                return characteristics
    return characteristics.model_copy(update={"capabilities": characteristics.capabilities - unsupported})


def model_characteristics(
    channels: tuple[str, ...], model: str, catalog: ModelCatalog
) -> HarnessModelCharacteristics | None:
    """Exact metadata match in declared channel order; never infer access or prices.

    The live catalog is primary. Current official facts fill missing fields or
    serve cold/unavailable catalogs, without fuzzy model aliases or network I/O.
    """
    official = get_official_model_catalog()
    entry = next(
        (
            item
            for channel in channels
            for item in catalog.items
            if item.ref.provider == channel and item.ref.model == model
        ),
        None,
    )
    if entry is not None:
        # A later declared live channel still outranks an earlier official-only fallback.
        return _with_official_characteristics(official, entry).characteristics
    for channel in channels:
        if (bundled := official.get(f"{_official_channel(channel)}:{model}")) is not None:
            return bundled.characteristics
    return None


def _official_channel(channel: str) -> str:
    return {
        "google": "google-gla",
        "google-vertex": "google-gla",
        "xai": "grok",
        "x-ai": "grok",
        "fireworks-ai": "fireworks",
        "togetherai": "together",
    }.get(channel, channel)


def _with_official_characteristics(official: OfficialModelCatalog, entry: CatalogModel) -> CatalogModel:
    channel, model = entry.ref.provider, entry.ref.model
    bundled = official.get(f"{_official_channel(channel)}:{model}")
    if bundled is None:
        return entry
    facts = bundled.characteristics.model_dump(exclude_unset=True)
    facts.update(entry.characteristics.model_dump(exclude_unset=True, exclude_none=True))
    return entry.model_copy(update={"characteristics": HarnessModelCharacteristics.model_validate(facts)})


@dataclass(frozen=True, slots=True)
class _CatalogSnapshot:
    source: ModelCatalog
    official: OfficialModelCatalog
    enriched: ModelCatalog


def _enrich(source: ModelCatalog, official: OfficialModelCatalog) -> _CatalogSnapshot:
    items = [_with_official_characteristics(official, item) for item in source.items]
    return _CatalogSnapshot(source, official, source.model_copy(update={"items": items}))


class ModelsDevCatalog:
    """Owned by an API-serving process, whose lifespan runs `run`; `url` is the catalog document's."""

    def __init__(
        self,
        channels: frozenset[str],
        policy: EndpointPolicy,
        *,
        url: str = MODELS_DEV_URL,
        clock: Callable[[], float] = monotonic,
    ):
        self.channels, self.policy, self.url, self.clock = channels, policy, url, clock
        self.catalog = ModelCatalog(items=[], status="unavailable")
        self._snapshot: _CatalogSnapshot | None = None
        self._snapshot_lock = anyio.Lock()
        self.refresh_after = 0.0
        # `due` is set by a read that finds the catalog old; `refreshed` when the refresh it asked for has ended.
        self.due = anyio.Event()
        self.refreshed = anyio.Event()

    async def read(self, *, wait: bool = True, provider: str | None = None, model: str | None = None) -> ModelCatalog:
        """Request a full refresh when due, then filter the snapshot without changing the cache."""
        if self.clock() >= self.refresh_after:
            self.due.set()
            if wait and self.catalog.status == "unavailable":
                with anyio.move_on_after(FETCH_SECONDS):
                    await self.refreshed.wait()
        snapshot = self.catalog
        if provider is None and model is None:
            return snapshot
        return snapshot.model_copy(
            update={
                "items": [
                    item
                    for item in snapshot.items
                    if (provider is None or item.ref.provider == provider)
                    and (model is None or item.ref.model == model)
                ]
            }
        )

    async def read_enriched(self) -> ModelCatalog:
        """Overlay each official revision once, including refreshes independent of models.dev."""
        await self.read()
        official = get_official_model_catalog()
        snapshot = self._snapshot
        if snapshot is not None and snapshot.source is self.catalog and snapshot.official is official:
            return snapshot.enriched
        async with self._snapshot_lock:
            # Recheck after waiting for a concurrent read or models.dev refresh.
            source, official = self.catalog, get_official_model_catalog()
            snapshot = self._snapshot
            if snapshot is None or snapshot.source is not source or snapshot.official is not official:
                snapshot = self._snapshot = await to_thread.run_sync(_enrich, source, official)
            return snapshot.enriched

    async def characteristics(
        self, definition: ModelProviderDefinition, models: tuple[str, ...]
    ) -> dict[str, HarnessModelCharacteristics | None]:
        """Enrich discovered IDs from the current snapshot without waiting for network I/O."""
        snapshot = await self.read(wait=False)

        def resolve() -> dict[str, HarnessModelCharacteristics | None]:
            result: dict[str, HarnessModelCharacteristics | None] = {}
            for model in models:
                facts = model_characteristics(definition.catalog_providers, model, snapshot)
                result[model] = (
                    _narrow_provider_characteristics(facts, model, (definition,)) if facts is not None else None
                )
            return result

        # The bundled fallback lazily reads YAML and builds the pricing snapshot.
        return await to_thread.run_sync(resolve)

    async def run(self) -> None:
        """Refresh the catalog whenever a read finds it old, one refresh at a time."""
        while True:
            await self.due.wait()
            await self._refresh()
            # Reads during the refresh asked for this one, not another.
            self.due = anyio.Event()
            self.refreshed.set()
            self.refreshed = anyio.Event()

    async def _refresh(self) -> None:
        try:
            with anyio.fail_after(FETCH_SECONDS):
                async with open_http(self.policy, timeout=FETCH_SECONDS, max_bytes=MAX_BYTES) as client:
                    response = await client.get(self.url)
            response.raise_for_status()

            # Decoding and reading a few megabytes would stall the event loop.
            def prepare() -> _CatalogSnapshot:
                items = parse_catalog(response.content, self.channels)
                return _enrich(ModelCatalog(items=items, status="ready"), get_official_model_catalog())

            snapshot = await to_thread.run_sync(prepare)
        except Exception as error:
            # The refresh task outlives any one failure, whatever it is.
            logger.warning(
                "Model catalog refresh failed",
                extra={"error_type": type(error).__name__, "exception_details": exception_details(error)},
            )
            status = "unavailable" if self.catalog.status == "unavailable" else "stale"
            async with self._snapshot_lock:
                self.catalog = self.catalog.model_copy(update={"status": status})
                self.refresh_after = self.clock() + RETRY_SECONDS
        else:
            async with self._snapshot_lock:
                self.catalog, self._snapshot = snapshot.source, snapshot
                self.refresh_after = self.clock() + REFRESH_SECONDS
