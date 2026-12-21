"""Thread-owned bookmarks; Host queries enrich their owner-only WebUI view."""

from __future__ import annotations

import asyncio
import os
from collections.abc import Awaitable, Callable, Iterable
from html import escape
from pathlib import Path
from typing import Literal

from a13n_harness.model_context import ModelContextBlock, ModelContextHistory, ModelContextPlacement
from a13n_logging import get_logger
from anyio import CancelScope, CapacityLimiter, Lock, move_on_after
from anyio.abc import TaskGroup
from pydantic import AnyHttpUrl, TypeAdapter, ValidationError

from a13n_harness_ui.environment_bindings import EnvironmentBindingSelection, default_local_root
from a13n_harness_ui.errors import HarnessUiError, ThreadError
from a13n_harness_ui.host_git import GitRepository, HostGit
from a13n_harness_ui.link_status import LinkObservation, LinkStatus, SnapshotMatcher, is_refreshable_url
from a13n_harness_ui.storage.contracts import GitBranchSnapshot, ResolvedThreadConfiguration, Thread
from a13n_harness_ui.storage.repositories import ThreadRepository
from a13n_harness_ui.thread_link_models import (
    LinkArtifactView,
    ThreadLink,
    ThreadLinkKind,
    ThreadLinksView,
    UrlLink,
    UrlLinkView,
    WorktreeLink,
    WorktreeLinkView,
)

logger = get_logger(__name__)
LinkRefresh = Literal["sync", "background"]
GitObservation = tuple[GitRepository | None, Literal["observed", "removed", "unobserved"]]
_MAX_REFRESHES = 16
_URL_PRIORITY = {"pr": 0, "mr": 0, "issue": 1, "work_item": 1, "discussion": 2, "url": 3}

WORKTREE_PRESET = (
    "Work in an isolated linked Git worktree for this task. Follow the repository's conventions for placement, "
    "branch naming, base revision, and setup. When available, register the worktree with "
    "link_thread_resource(kind='worktree', target=<absolute Host path>) as soon as it is ready. "
    "Keep task changes in that worktree."
)

THREAD_LINK_GUIDANCE = (
    "Use link_thread_resource to register worktrees and external artifacts you actively use in this chat. "
    "Use kind worktree with an absolute Host path, or kind url with an HTTP(S) URL. "
    "<thread-links> lists the current references. Links do not change the working directory, mount paths, "
    "or grant access. Use unlink_thread_resource to remove an obsolete reference, without deleting its target."
)


def _invalid(message: str) -> ThreadError:
    return ThreadError(message, code="thread_link_invalid")


def _path(target: str) -> str:
    if not Path(target).is_absolute() or "\x00" in target:
        raise _invalid("Use an absolute Host worktree path.")
    return os.path.normcase(os.path.normpath(target))


_HTTP_URL = TypeAdapter(AnyHttpUrl)


def _url(target: str) -> str:
    target = target.strip()
    if "\\" in target or any(
        character.isspace() or ord(character) < 32 or ord(character) == 127 for character in target
    ):
        raise _invalid("Use an HTTP(S) URL without whitespace or control characters.")
    try:
        url = _HTTP_URL.validate_python(target)
    except ValidationError:
        raise _invalid("Use an absolute HTTP(S) URL without user credentials.") from None
    if "://" not in target or url.username is not None or url.password is not None:
        raise _invalid("Use an absolute HTTP(S) URL without user credentials.")
    return str(url)


def _target(kind: ThreadLinkKind, value: str) -> str:
    if not 1 <= len(value) <= 4096:
        raise _invalid("Thread link targets must be between 1 and 4096 characters.")
    try:
        value.encode("utf-8")
    except UnicodeEncodeError:
        raise _invalid("Thread link targets must be representable as UTF-8.") from None
    return _path(value) if kind == "worktree" else _url(value)


class ThreadLinks:
    def __init__(
        self,
        threads: ThreadRepository,
        host_git: HostGit,
        *,
        changed: Callable[[str], None],
        resolve_configuration: Callable[[Thread], Awaitable[ResolvedThreadConfiguration]] | None = None,
    ) -> None:
        self._threads = threads
        self._git = host_git
        self._changed = changed
        self._resolve_configuration = resolve_configuration
        self._git_slots = CapacityLimiter(4)
        self._url_status_writes = Lock()
        self._link_status = LinkStatus(share_computer=host_git.enabled, clear_snapshots=self._clear_url_statuses)
        self._tasks: TaskGroup | None = None
        self._refreshes: dict[str, CancelScope] = {}
        self._refresh_count = 0

    def start(self, tasks: TaskGroup) -> None:
        self._tasks = tasks

    def _invalidate(self, thread_id: str, kind: ThreadLinkKind) -> None:
        if kind == "worktree":
            self._git.invalidate_discovery()
        if (refresh := self._refreshes.pop(thread_id, None)) is not None:
            refresh.cancel()
        self._changed(thread_id)

    async def _thread(self, thread_id: str) -> Thread:
        thread = await self._threads.get(thread_id)
        if thread is None:
            raise ThreadError("Thread is unavailable.", code="thread_not_found")
        return thread

    def _native_git(self, thread: Thread) -> bool:
        return thread.configuration.environment_profile_id == "environment-native" and self._git.available

    async def _discover(self, path: str, *, fresh: bool) -> GitObservation:
        try:
            async with self._git_slots:
                return (await self._git.discover(path, fresh=fresh)).repository, "observed"
        except HarnessUiError as exc:
            return None, "removed" if exc.code == "host_git_not_found" else "unobserved"

    def _cached_discover(self, path: str) -> GitObservation:
        try:
            cached = self._git.cached_discovery(path)
            return (cached.repository, "observed") if cached is not None else (None, "unobserved")
        except HarnessUiError as exc:
            return None, "removed" if exc.code == "host_git_not_found" else "unobserved"

    async def require_worktree_mode(
        self,
        thread: Thread,
        environment_profile_id: str,
        roots: tuple[str, ...],
        default_environment: str | None = None,
        bindings: tuple[EnvironmentBindingSelection, ...] = (),
    ) -> None:
        root = default_local_root(roots, default_environment, reserved=(binding.alias for binding in bindings))
        if (
            thread.configuration.project_id
            and environment_profile_id == "environment-native"
            and self._git.available
            and root
        ):
            repository, _ = await self._discover(root, fresh=True)
            if repository is not None:
                return
        raise ThreadError("Worktree mode requires a Git project in Full Control.", code="worktree_mode_unavailable")

    async def _canonical_path(self, path: str, *, allow_host_git: bool) -> str:
        if allow_host_git and self._git.available:
            repository, _ = await self._discover(path, fresh=True)
            if repository is not None:
                return _path(repository.root)
        return path

    async def link(
        self, thread_id: str, kind: ThreadLinkKind, target: str, label: str | None, *, allow_host_git: bool
    ) -> ThreadLink:
        normalized = _target(kind, target)
        label = (label.strip() or None) if label is not None else None
        if label is not None:
            if len(label) > 120:
                raise _invalid("Thread link labels may contain up to 120 characters.")
            try:
                label.encode("utf-8")
            except UnicodeEncodeError:
                raise _invalid("Thread link labels must be representable as UTF-8.") from None
        await self._thread(thread_id)
        if kind == "worktree":
            normalized = await self._canonical_path(normalized, allow_host_git=allow_host_git)
        link = await self._threads.link(thread_id, kind, normalized, label)
        self._invalidate(thread_id, kind)
        if kind == "worktree" and allow_host_git:
            await self.observe_branch(await self._thread(thread_id))
        elif isinstance(link, UrlLink) and is_refreshable_url(link.url):
            self._schedule_refresh(thread_id, lambda: self._refresh_thread_urls(thread_id))
        return link

    async def unlink(self, thread_id: str, kind: ThreadLinkKind, target: str, *, allow_host_git: bool = False) -> bool:
        await self._thread(thread_id)
        normalized = _target(kind, target)
        removed = await self._threads.unlink(thread_id, kind, normalized)
        if not removed and allow_host_git and kind == "worktree":
            canonical = await self._canonical_path(normalized, allow_host_git=True)
            if canonical != normalized:
                removed = await self._threads.unlink(thread_id, kind, canonical)
        if removed:
            self._invalidate(thread_id, kind)
            if kind == "worktree":
                await self.observe_branch(await self._thread(thread_id))
        return removed

    async def observe_branch(self, thread: Thread, observed: GitRepository | None = None) -> None:
        if not self._native_git(thread):
            return
        try:
            with move_on_after(2):
                links = await self._threads.links(thread.thread_id)
                await self._worktrees(
                    thread,
                    [link for link in links if isinstance(link, WorktreeLink)],
                    mode="background",
                    observed=observed,
                )
        except Exception:
            logger.warning("Could not observe thread branch: %s", thread.thread_id, exc_info=True)

    async def context(self, thread_id: str, history: ModelContextHistory) -> ModelContextBlock | None:
        source = "a13n-harness-ui.thread-links"
        links = await self._threads.links(thread_id)
        if not links and not history.has_identity(source, None):
            return None
        content = "\n".join(
            f'<{link.kind} {"path" if isinstance(link, WorktreeLink) else "url"}="'
            f'{escape(link.path if isinstance(link, WorktreeLink) else link.url, quote=True)}"'
            + (f' label="{escape(link.label, quote=True)}"' if link.label else "")
            + " />"
            for link in links
        )
        return ModelContextBlock(
            source_id=source,
            placement=ModelContextPlacement.REQUEST_EPILOGUE,
            context_group="runtime_state",
            content=f'<thread-links thread_id="{escape(thread_id, quote=True)}">\n{content}\n</thread-links>',
        )

    async def view(self, thread_id: str, *, refresh: LinkRefresh = "sync") -> ThreadLinksView:
        thread = await self._thread(thread_id)
        links = await self._threads.links(thread_id)
        if refresh == "sync":
            result, saved = await self._view(thread, links, mode="sync")
            if saved:
                self._changed(thread_id)
            return result
        initial, _ = await self._view(thread, links, mode="cached")
        if any(isinstance(link, WorktreeLink) or is_refreshable_url(link.url) for link in links) or (
            self._native_git(thread) and (await self._configuration(thread)).local_roots
        ):
            if not self._schedule_refresh(thread_id, lambda: self._refresh_view(thread, links, initial)):
                return initial.model_copy(update={"refresh_deferred": True})
        return initial

    def _schedule_refresh(self, thread_id: str, refresh: Callable[[], Awaitable[None]]) -> bool:
        if self._tasks is None or thread_id in self._refreshes:
            return True
        if self._refresh_count >= _MAX_REFRESHES:
            return False
        scope = self._refreshes[thread_id] = CancelScope()
        self._refresh_count += 1
        self._tasks.start_soon(self._refresh, thread_id, refresh, scope)
        return True

    async def _refresh(self, thread_id: str, refresh: Callable[[], Awaitable[None]], scope: CancelScope) -> None:
        try:
            with scope:
                await refresh()
        except Exception:
            logger.warning("Could not refresh thread link status: %s", thread_id, exc_info=True)
        finally:
            self._refresh_count -= 1
            if self._refreshes.get(thread_id) is scope:
                del self._refreshes[thread_id]

    async def _refresh_view(self, thread: Thread, links: tuple[ThreadLink, ...], initial: ThreadLinksView) -> None:
        result, saved = await self._view(thread, links, mode="background")
        if saved or result != initial:
            self._changed(thread.thread_id)

    async def _refresh_thread_urls(self, thread_id: str) -> None:
        urls = [
            link
            for link in await self._threads.links(thread_id)
            if isinstance(link, UrlLink) and is_refreshable_url(link.url)
        ]
        initial = tuple(self._url_view(link) for link in urls)
        result, saved = await self._refresh_urls(thread_id, urls)
        if saved or result != initial:
            self._changed(thread_id)

    async def _clear_url_statuses(self, matches: SnapshotMatcher) -> None:
        async with self._url_status_writes:
            cleared = await self._threads.clear_url_link_statuses(matches)
        for thread_id in cleared:
            self._changed(thread_id)

    def _url_view(self, link: UrlLink, observation: LinkObservation | None = None) -> UrlLinkView:
        observation = self._link_status.latest_observation(link.url, observation)
        artifact = observation.visible()
        if (
            not observation.cleared
            and not observation.fetched
            and not self._link_status.snapshot_clearing(link.url, link.status_scope)
        ):
            # Cold/static reads and transient failures preserve the last successful snapshot.
            artifact = link.status_snapshot or artifact
        return UrlLinkView(**link.model_dump(), artifact=artifact)

    def activity_urls(self, links: Iterable[UrlLink]) -> tuple[UrlLinkView, ...]:
        # The repository already orders by descending creation time. Stable sorting groups kinds.
        return tuple(
            sorted(
                (self._url_view(link) for link in links),
                key=lambda link: _URL_PRIORITY[link.artifact.kind if link.artifact else "url"],
            )
        )

    async def _read_url_snapshots(self, thread_ids: tuple[str, ...]) -> dict[str, tuple[UrlLink, ...]]:
        while True:
            epoch = self._link_status.clear_epoch
            links = await self._threads.url_links_for_threads(thread_ids)
            # An in-progress clear is masked by _url_view. If it has finished,
            # its predicate is gone, so discard rows read before it finished.
            if epoch == self._link_status.clear_epoch:
                return links

    async def read_activity_urls(self, thread_ids: tuple[str, ...]) -> dict[str, tuple[UrlLinkView, ...]]:
        links = await self._read_url_snapshots(thread_ids)
        return {thread_id: self.activity_urls(items) for thread_id, items in links.items()}

    async def _refresh_urls(self, thread_id: str, urls: list[UrlLink]) -> tuple[tuple[UrlLinkView, ...], bool]:
        refreshable = [link.url for link in urls if is_refreshable_url(link.url)]
        if not refreshable:
            return tuple(self._url_view(link) for link in urls), False
        observed = dict(zip(refreshable, await self._link_status.observations(refreshable), strict=True))
        async with self._url_status_writes:
            # A clear may have changed these rows while the provider requests were running.
            retained = {
                link.url: link for link in (await self._threads.url_links_for_threads((thread_id,))).get(thread_id, ())
            }
            links = [
                saved
                for link in urls
                if (saved := retained.get(link.url)) is not None and saved.created_at == link.created_at
            ]
            updates: list[tuple[UrlLink, LinkArtifactView | None, str | None]] = []
            for link in links:
                observation = self._link_status.latest_observation(link.url, observed.get(link.url))
                # The clear callback already applies revocation using each durable row's own scope.
                if (
                    not observation.cleared
                    and observation.fetched
                    and (artifact := observation.artifact) is not None
                    and (artifact != link.status_snapshot or observation.snapshot_scope != link.status_scope)
                ):
                    updates.append((link, artifact, observation.snapshot_scope))
            saved = await self._threads.save_url_link_statuses(thread_id, updates)
            return tuple(self._url_view(link, observed.get(link.url)) for link in links), saved

    async def _view(
        self, thread: Thread, links: tuple[ThreadLink, ...], *, mode: Literal["sync", "background", "cached"]
    ) -> tuple[ThreadLinksView, bool]:
        worktrees, mode_available = await self._worktrees(
            thread, [link for link in links if isinstance(link, WorktreeLink)], mode=mode
        )
        urls = [link for link in links if isinstance(link, UrlLink)]
        if mode == "cached" and urls:
            # Worktree lookup may have outlived a revocation. Read the durable URL
            # snapshots afterwards without waiting for unrelated refresh writes.
            retained = await self._read_url_snapshots((thread.thread_id,))
            views = tuple(self._url_view(link) for link in retained.get(thread.thread_id, ()))
            saved = False
        else:
            if mode == "background":
                # Match the cached snapshot order. Otherwise every multi-URL refresh
                # emits another links hint, which also refreshes sidebar activity.
                urls.sort(key=lambda link: link.created_at, reverse=True)
            views, saved = await self._refresh_urls(thread.thread_id, urls)
        return ThreadLinksView(worktrees=worktrees, worktree_mode_available=mode_available, urls=views), saved

    async def _configuration(self, thread: Thread) -> ResolvedThreadConfiguration:
        if self._resolve_configuration is not None:
            try:
                return await self._resolve_configuration(thread)
            except ThreadError:
                pass
        return thread.configuration

    async def _worktrees(
        self,
        thread: Thread,
        links: list[WorktreeLink],
        *,
        mode: Literal["sync", "background", "cached"],
        observed: GitRepository | None = None,
    ) -> tuple[tuple[WorktreeLinkView, ...], bool]:
        native = self._native_git(thread)
        configuration = await self._configuration(thread) if native else thread.configuration
        root = (
            default_local_root(
                configuration.local_roots,
                configuration.default_environment,
                reserved=(binding.alias for binding in configuration.environment_bindings),
            )
            if native
            else None
        )
        paths = dict.fromkeys(link.path for link in links) if native else {}
        if root is not None:
            paths[_path(root)] = None
        if mode == "cached":
            observations = {path: self._cached_discover(path) for path in paths}
        else:

            async def discover(path: str) -> GitObservation:
                if observed is not None and path == _path(observed.root):
                    return observed, "observed"
                return await self._discover(path, fresh=mode == "sync")

            observations = dict(zip(paths, await asyncio.gather(*(discover(path) for path in paths)), strict=True))
        primary, primary_state = observations[_path(root)] if root is not None else (None, "observed")
        worktrees: dict[str, WorktreeLinkView] = {}
        for link in links:
            repository, state = observations.get(link.path, (None, "unobserved"))
            # The saved reference remains the action target, even if the path is
            # now nested inside another repository.
            if repository is not None and _path(repository.root) != link.path:
                repository = None
            worktrees[link.path] = _worktree_view(link.path, link.label, repository, removed=state == "removed")
        if native and mode != "cached":
            try:
                # An unobserved higher-priority candidate must not replace a retained snapshot.
                for link in reversed(links):
                    if observations[link.path][1] == "unobserved":
                        break
                    choice = worktrees[link.path]
                    if choice.state in {"ready", "detached"}:
                        await self._save_branch(thread, links, GitBranchSnapshot(branch=choice.branch))
                        break
                else:
                    if primary_state != "unobserved":
                        latest_configuration = await self._configuration(thread)
                        if root == default_local_root(
                            latest_configuration.local_roots,
                            latest_configuration.default_environment,
                            reserved=(binding.alias for binding in latest_configuration.environment_bindings),
                        ):
                            await self._save_branch(thread, links, await self._primary_branch(primary, root))
            except Exception:
                logger.warning("Could not save thread branch: %s", thread.thread_id, exc_info=True)
        if primary is not None and _path(primary.git_dir) != _path(primary.common_dir):
            path = _path(primary.root)
            if path not in worktrees:
                worktrees[path] = _worktree_view(path, None, primary, implicit=True)
        return tuple(worktrees.values()), primary is not None and thread.configuration.project_id is not None

    async def _primary_branch(self, repository: GitRepository | None, root: str | None) -> GitBranchSnapshot | None:
        if repository is None:
            return None
        if repository.branch is not None and _path(repository.git_dir) == _path(repository.common_dir):
            async with self._git_slots:
                if await self._git.is_default_branch(repository):
                    return None
        return GitBranchSnapshot(branch=repository.branch, primary_root=root)

    async def _save_branch(self, thread: Thread, links: list[WorktreeLink], snapshot: GitBranchSnapshot | None) -> None:
        if await self._threads.save_git_branch_snapshot(thread, links, snapshot):
            self._changed(thread.thread_id)


def _worktree_view(
    path: str, label: str | None, repository: GitRepository | None, *, removed: bool = False, implicit: bool = False
) -> WorktreeLinkView:
    if repository is None:
        return WorktreeLinkView(
            path=path, label=label, implicit=implicit, state="removed" if removed else "unavailable"
        )
    return WorktreeLinkView(
        path=path,
        label=label,
        implicit=implicit,
        state="ready" if repository.branch is not None else "detached",
        branch=repository.branch,
        head_oid=repository.head_oid,
    )
