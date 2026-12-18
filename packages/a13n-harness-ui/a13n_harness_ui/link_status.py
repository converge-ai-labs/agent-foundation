"""Process-local artifact observations for the owner-only Thread Links view."""

from __future__ import annotations

from collections import OrderedDict
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass, field, replace
from time import monotonic
from urllib.parse import urlsplit
from weakref import WeakValueDictionary

import httpx2
from anyio import CancelScope, CapacityLimiter, Event, create_task_group

from a13n_harness_ui import github_link_status as github
from a13n_harness_ui import gitlab_link_status as gitlab
from a13n_harness_ui.thread_link_models import LinkArtifactView

_TTL = 60
_CACHE_LIMIT = 512

type _Resource = github.Resource | gitlab.Resource
type _BindingKey = str | gitlab.Binding
type SnapshotMatcher = Callable[[str, str | None], bool]


def _parse(url: str) -> _Resource | None:
    try:
        parts = urlsplit(url)
        if parts.hostname is None or parts.username is not None or parts.password is not None:
            return None
        if not github.known_host(parts.hostname) and (resource := gitlab.Resource.parse(parts)) is not None:
            return resource
        return github.Resource.parse(parts)
    except ValueError:
        return None


def is_refreshable_url(url: str) -> bool:
    resource = _parse(url)
    return resource is not None and resource.kind != "work_item"


def legacy_github_reference(url: str) -> LinkArtifactView | None:
    """Recover the provider and project for a retained GitHub-only snapshot."""
    resource = _parse(url)
    return resource.artifact() if isinstance(resource, github.Resource) else None


@dataclass(slots=True, weakref_slot=True, eq=False)
class _Binding:
    scope: str
    generation: int = 0
    revoked_until: float = 0


@dataclass(slots=True, weakref_slot=True)
class _Publication:
    revision: int = 0


@dataclass(frozen=True, slots=True)
class LinkObservation:
    artifact: LinkArtifactView | None
    binding: _Binding | None = None
    generation: int = 0
    redacted: bool = False
    fetched: bool = False
    expires: float = field(default_factory=lambda: monotonic() + _TTL)
    publication: _Publication | None = None
    revision: int = 0

    @property
    def current(self) -> bool:
        return self.publication is None or self.revision == self.publication.revision

    @property
    def snapshot_scope(self) -> str:
        # The empty string denotes an observed anonymous scope; missing scope is legacy data.
        return self.binding.scope if self.binding is not None else ""

    def fresh(self, now: float) -> bool:
        return now < self.expires or (
            self.binding is not None and self.generation != self.binding.generation and now < self.binding.revoked_until
        )

    @property
    def cleared(self) -> bool:
        return self.redacted or (self.binding is not None and self.generation != self.binding.generation)

    def visible(self) -> LinkArtifactView | None:
        if self.artifact is not None and self.cleared:
            return self.artifact.model_copy(update={"status": None, "title": None})
        return self.artifact


@dataclass(slots=True)
class _Refresh:
    ready: Event
    result: LinkObservation | None = None


class LinkStatus:
    def __init__(
        self,
        *,
        share_computer: bool,
        clear_snapshots: Callable[[SnapshotMatcher], Awaitable[None]] | None = None,
    ) -> None:
        self._clear_snapshots = clear_snapshots
        self._clearing: set[SnapshotMatcher] = set()
        self.clear_epoch = 0
        self._github = github.Credentials(share_computer=share_computer)
        self._gitlab = gitlab.Credentials(share_computer=share_computer)
        self._statuses: OrderedDict[_Resource, LinkObservation] = OrderedDict()
        self._requests = CapacityLimiter(6)
        self._refreshes: dict[_Resource, _Refresh] = {}
        # Observations and in-flight requests retain their generation even if
        # a credential cache entry is evicted. Idle bindings need no retention.
        self._bindings: WeakValueDictionary[_BindingKey, _Binding] = WeakValueDictionary()
        # A refresh batch can retain results after LRU eviction. A newer publication supersedes them.
        self._publications: WeakValueDictionary[_Resource, _Publication] = WeakValueDictionary()

    def _reference(self, resource: _Resource) -> LinkArtifactView | None:
        if isinstance(resource, gitlab.Resource):
            return self._gitlab.artifact(resource)
        return resource.artifact() if resource.canonical_cloud else None

    def cached_observation(self, url: str) -> LinkObservation:
        resource = _parse(url)
        if resource is None:
            return LinkObservation(None)
        cached = self._statuses.get(resource)
        if self.snapshot_clearing(url, cached.snapshot_scope if cached is not None else None):
            return LinkObservation(self._reference(resource), redacted=True)
        if cached is not None:
            self._statuses.move_to_end(resource)
            if cached.artifact is not None:
                return cached
            return replace(cached, artifact=self._reference(resource))
        return LinkObservation(self._reference(resource))

    def snapshot_clearing(self, url: str, scope: str | None) -> bool:
        return any(matches(url, scope) for matches in self._clearing)

    def cached_status(self, url: str) -> LinkArtifactView | None:
        return self.cached_observation(url).visible()

    async def observations(self, urls: Iterable[str]) -> list[LinkObservation | None]:
        targets = tuple(urls)
        results: list[LinkObservation | None] = [None] * len(targets)
        async with httpx2.AsyncClient(timeout=5, follow_redirects=False) as client:

            async def probe(index: int, url: str) -> None:
                results[index] = await self._observe(client, url)

            async with create_task_group() as group:
                for index, url in enumerate(targets):
                    group.start_soon(probe, index, url)
        return results

    async def statuses(self, urls: Iterable[str]) -> list[LinkArtifactView | None]:
        targets = tuple(urls)
        observations = await self.observations(targets)
        return [
            self.latest_observation(url, result).visible() for url, result in zip(targets, observations, strict=True)
        ]

    def latest_observation(self, url: str, result: LinkObservation | None) -> LinkObservation:
        current = self.cached_observation(url)
        if current.cleared or current.fetched:
            return current
        if result is not None and result.current and (result.artifact is not None or result.cleared):
            return result
        return current

    async def status(self, client: httpx2.AsyncClient, url: str) -> LinkArtifactView | None:
        observation = await self._observe(client, url)
        return observation.visible() if observation is not None else None

    def _remember(self, resource: _Resource, observation: LinkObservation) -> LinkObservation:
        publication = self._publications.setdefault(resource, _Publication())
        publication.revision += 1
        observation = replace(observation, publication=publication, revision=publication.revision)
        self._statuses[resource] = observation
        self._statuses.move_to_end(resource)
        if len(self._statuses) > _CACHE_LIMIT:
            self._statuses.popitem(last=False)
        return observation

    async def _observe(self, client: httpx2.AsyncClient, url: str) -> LinkObservation | None:
        resource = _parse(url)
        if resource is None:
            return None
        if resource.kind == "work_item":
            return LinkObservation(self._reference(resource))
        while True:
            cached = self._statuses.get(resource)
            if self.snapshot_clearing(url, cached.snapshot_scope if cached is not None else None):
                if cached is not None and cached.cleared:
                    return cached
                return self._remember(resource, LinkObservation(self._reference(resource), redacted=True))
            if cached is not None and cached.fresh(monotonic()):
                self._statuses.move_to_end(resource)
                return cached
            if (refresh := self._refreshes.get(resource)) is not None:
                await refresh.ready.wait()
                if refresh.result is not None:
                    return refresh.result
                # A cancelled owner closes its client. Re-elect with a live caller.
                continue
            refresh = self._refreshes[resource] = _Refresh(Event())
            try:
                async with self._requests:
                    observation = await self._refresh(client, resource, cached)
                    if observation is not self._statuses.get(resource):
                        observation = self._remember(resource, observation)
                    refresh.result = observation
                    return observation
            finally:
                del self._refreshes[resource]
                refresh.ready.set()

    async def _refresh(
        self,
        client: httpx2.AsyncClient,
        resource: _Resource,
        cached: LinkObservation | None,
    ) -> LinkObservation:
        key: _BindingKey | None = None
        used_keyring = False
        request: Awaitable[LinkArtifactView] | None = None
        if isinstance(resource, github.Resource):
            token = await self._github.token(resource.host)
            fallback = resource.artifact() if token or resource.public else None
            if token or (resource.public and resource.kind != "discussion"):
                key = resource.host if token else None
                request = github.fetch(client, resource, token)
        else:
            target = await self._gitlab.resolve(resource)
            fallback = target.artifact if target is not None else None
            if target is not None and target.request_url is not None:
                key = target.binding
                used_keyring = target.used_keyring
                request = gitlab.fetch(client, target)

        unobserved = LinkObservation(fallback, redacted=cached is not None and cached.cleared)
        if request is None:
            return unobserved
        binding = self._bindings.get(key) if key is not None else None
        if binding is None and key is not None:
            scope = f"github:{key}" if isinstance(key, str) else key.snapshot_scope
            binding = self._bindings[key] = _Binding(scope)
        generation = binding.generation if binding is not None else 0
        try:
            artifact = await request
        except httpx2.HTTPStatusError as exc:
            code = exc.response.status_code
            if code == 401:
                revoked = None
                if binding is not None and binding.generation == generation:
                    if isinstance(key, str):
                        self._github.evict(key)
                    elif isinstance(key, gitlab.Binding):
                        self._gitlab.evict(key, used_keyring=used_keyring)
                    binding.generation += 1
                    # Hold downgraded siblings even when their earlier TTL elapsed.
                    binding.revoked_until = monotonic() + _TTL
                    revoked = key
                return await self._clear(resource, fallback, revoked, binding)
            if isinstance(resource, gitlab.Resource) and code in (403, 404):
                return await self._clear(resource, fallback, None, binding)
        except (httpx2.HTTPError, ValueError, KeyError, TypeError):
            pass
        else:
            if binding is None or binding.generation == generation:
                return LinkObservation(artifact, binding, generation, fetched=True)

        if binding is not None and binding.generation != generation:
            return replace(unobserved, redacted=True)
        if cached is not None and cached.binding is binding and cached.generation == generation:
            return replace(cached, expires=monotonic() + _TTL)
        return unobserved

    async def _clear(
        self,
        resource: _Resource,
        fallback: LinkArtifactView | None,
        revoked: _BindingKey | None,
        binding: _Binding | None,
    ) -> LinkObservation:
        observation = self._remember(resource, LinkObservation(fallback, redacted=True))
        if self._clear_snapshots is None:
            return observation

        def matches_url(url: str, snapshot_scope: str | None) -> bool:
            candidate = _parse(url)
            if candidate == resource:
                return True
            if revoked is None or candidate is None or candidate.kind == "work_item":
                return False
            if snapshot_scope is not None:
                return binding is not None and snapshot_scope == binding.scope
            if isinstance(candidate, github.Resource):
                return candidate.host == revoked
            return isinstance(revoked, gitlab.Binding) and revoked.covers(candidate)

        self._clearing.add(matches_url)
        try:
            # Once observed, redaction must finish even if the requesting view closes.
            with CancelScope(shield=True):
                await self._clear_snapshots(matches_url)
                self.clear_epoch += 1
        finally:
            self._clearing.remove(matches_url)
        return observation
