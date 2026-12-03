"""Release and security notices shared by the WebUI and terminal."""

from __future__ import annotations

import asyncio
import json
import re
import tempfile
import time
from datetime import UTC, datetime
from pathlib import Path
from typing import Literal

import httpx2
from filelock import FileLock
from httpx2 import AsyncClient
from packaging.specifiers import InvalidSpecifier, SpecifierSet
from packaging.utils import (
    InvalidSdistFilename,
    InvalidWheelFilename,
    canonicalize_name,
    parse_sdist_filename,
    parse_wheel_filename,
)
from packaging.version import InvalidVersion, Version
from pydantic import BaseModel, ConfigDict, ValidationError

from a13n_harness_ui import __version__

_PACKAGE = "a13n-harness-ui"
_REPO = "converge-ai-labs/agent-foundation"
_GITHUB = f"https://github.com/{_REPO}"
_REPO_API = f"https://api.github.com/repos/{_REPO}"
_ADVISORIES = f"{_REPO_API}/security-advisories"
_PYPI = f"https://pypi.org/simple/{_PACKAGE}/"
_GHSA_ID = re.compile(r"GHSA-(?:[23456789cfghjmpqrvwx]{4}-){2}[23456789cfghjmpqrvwx]{4}")
_RELEASE_REFRESH_SECONDS = 15 * 60
_ADVISORY_REFRESH_SECONDS = 6 * 60 * 60
_RELEASE_RETRY_SECONDS = 5 * 60
_PUBLISH_WINDOW_SECONDS = 2 * 60
_ADVISORY_RETRY_SECONDS = 60 * 60
_MANUAL_CHECK_COOLDOWN_SECONDS = 60
_FETCH_SECONDS = 10.0
_TERMINAL_FETCH_SECONDS = 3.0
_MAX_RESPONSE_BYTES = 2 * 1024 * 1024


class StableRelease(BaseModel):
    model_config = ConfigDict(frozen=True)

    version: str
    url: str
    is_newer: bool


class SecurityAdvisory(BaseModel):
    model_config = ConfigDict(frozen=True)

    id: str
    summary: str
    severity: Literal["high", "critical"]
    url: str
    updated_at: str | None


class UpdateNotices(BaseModel):
    model_config = ConfigDict(frozen=True)

    current_version: str
    latest_stable: StableRelease | None
    advisories: tuple[SecurityAdvisory, ...]
    install_method: Literal["uv_tool", "other"]
    checked_at: str | None = None
    check_enabled: bool = True


class _Package(BaseModel):
    ecosystem: str
    name: str | None


class _Affected(BaseModel):
    package: _Package
    vulnerable_version_range: str | None

    def includes(self, current: Version) -> bool:
        package, bounds = self.package, self.vulnerable_version_range
        if package.ecosystem != "pip" or not package.name or canonicalize_name(package.name) != _PACKAGE or not bounds:
            return False
        bounds = bounds.strip()
        # GitHub spells its single-version operator `=`, while PEP 440 uses `==`.
        if bounds.startswith("=") and not bounds.startswith("=="):
            bounds = "=" + bounds
        try:
            return current in SpecifierSet(bounds) if bounds else False
        except InvalidSpecifier:
            return False


def installed_version(raw: str = __version__) -> Version | None:
    """Only published-version builds participate in update detection."""
    try:
        version = Version(raw)
    except InvalidVersion:
        return None
    if version.base_version == "0.0.0" or version.is_prerelease:
        return None
    return version


def _stable_candidates(payload: object) -> list[Version]:
    if not isinstance(payload, dict) or not isinstance(files := payload.get("files"), list):
        raise ValueError("Expected a list of PyPI distribution files")
    candidates: set[Version] = set()
    for file in files:
        if not isinstance(file, dict) or file.get("yanked", False) is not False:
            continue
        if not isinstance(filename := file.get("filename"), str):
            continue
        try:
            if filename.endswith(".whl"):
                name, version, _, _ = parse_wheel_filename(filename)
            else:
                name, version = parse_sdist_filename(filename)
        except (InvalidWheelFilename, InvalidSdistFilename):
            continue
        if name == _PACKAGE and version.base_version != "0.0.0" and not version.is_prerelease:
            candidates.add(version)
    return sorted(candidates, reverse=True)


def _match_advisory(raw: object, current: Version) -> SecurityAdvisory | None:
    if not isinstance(raw, dict) or raw.get("state") != "published" or raw.get("withdrawn_at") is not None:
        return None
    advisory_id, severity, summary = raw.get("ghsa_id"), raw.get("severity"), raw.get("summary")
    if not isinstance(advisory_id, str) or not _GHSA_ID.fullmatch(advisory_id):
        return None
    if severity not in ("high", "critical") or not isinstance(summary, str) or not summary.strip():
        return None
    affected = raw.get("vulnerabilities")
    if not isinstance(affected, list):
        return None
    for item in affected:
        try:
            vulnerability = _Affected.model_validate(item)
        except ValidationError:
            continue
        if vulnerability.includes(current):
            updated_at = raw.get("updated_at")
            return SecurityAdvisory(
                id=advisory_id,
                severity=severity,
                summary=summary.strip(),
                url=f"{_GITHUB}/security/advisories/{advisory_id}",
                updated_at=updated_at if isinstance(updated_at, str) else None,
            )
    return None


_NOT_MODIFIED = object()


async def _get_json(
    client: AsyncClient,
    url: str,
    *,
    accept: str = "application/vnd.github+json",
    params: dict[str, str | int] | None = None,
    etag: str | None = None,
) -> tuple[object, str | None, str | None]:
    headers = {"Accept": accept}
    if etag is not None:
        headers["If-None-Match"] = etag
    async with client.stream("GET", url, headers=headers, params=params) as response:
        if response.status_code == 304 and etag is not None:
            return _NOT_MODIFIED, None, response.headers.get("ETag", etag)
        response.raise_for_status()
        body = bytearray()
        async for chunk in response.aiter_bytes():
            if len(body) + len(chunk) > _MAX_RESPONSE_BYTES:
                raise ValueError("Update metadata exceeds the response size limit")
            body.extend(chunk)
        return json.loads(body), response.links.get("next", {}).get("url"), response.headers.get("ETag")


class _CachedRelease(BaseModel):
    checked_at: float
    version: str | None
    pypi_etag: str | None = None
    pypi_highest: str | None = None

    @property
    def pending(self) -> bool:
        return self.pypi_highest is not None and self.pypi_highest != self.version


class _CachedAdvisories(BaseModel):
    checked_at: float
    checked_version: str
    advisories: tuple[SecurityAdvisory, ...]
    etag: str | None = None


async def _release(client: AsyncClient, cached: _CachedRelease | None) -> _CachedRelease:
    accept = "application/vnd.pypi.simple.v1+json"
    # A lower pending candidate can publish first, so fetch the full list in the publish window.
    cached_etag = cached.pypi_etag if cached is not None and not cached.pending else None
    payload, _, etag = await _get_json(client, _PYPI, accept=accept, etag=cached_etag)
    if payload is _NOT_MODIFIED and cached is not None:
        return cached.model_copy(update={"checked_at": time.time(), "pypi_etag": etag})
    candidates = await asyncio.to_thread(_stable_candidates, payload)
    highest = str(candidates[0]) if candidates else None
    if cached is not None and highest == cached.version:
        return _CachedRelease(checked_at=time.time(), version=highest, pypi_etag=etag, pypi_highest=highest)
    verified = None
    for candidate in candidates:
        version = str(candidate)
        tag = f"release/{_PACKAGE}-v{version}"
        try:
            metadata, _, _ = await _get_json(client, f"{_REPO_API}/releases/tags/{tag}")
        except httpx2.HTTPStatusError as error:
            if error.response.status_code == 404:
                # PyPI publishes before the final GitHub Release.
                continue
            raise
        if (
            isinstance(metadata, dict)
            and metadata.get("tag_name") == tag
            and metadata.get("draft") is False
            and metadata.get("prerelease") is False
        ):
            verified = version
            break
    return _CachedRelease(checked_at=time.time(), version=verified, pypi_etag=etag, pypi_highest=highest)


async def _advisories(client: AsyncClient, current: Version, cached: _CachedAdvisories | None) -> _CachedAdvisories:
    page_size = 100
    params: dict[str, str | int] = {"state": "published", "per_page": page_size}
    etag = cached.etag if cached else None
    notices: dict[str, SecurityAdvisory] = {}
    while True:
        page, next_url, response_etag = await _get_json(client, _ADVISORIES, params=params, etag=etag)
        if page is _NOT_MODIFIED and cached is not None:
            return cached.model_copy(update={"checked_at": time.time(), "etag": response_etag})
        if not isinstance(page, list):
            raise ValueError("Expected a list of repository advisories")
        for raw in page:
            if (notice := _match_advisory(raw, current)) is not None:
                notices[notice.id] = notice
        if next_url is None:
            return _CachedAdvisories(
                checked_at=time.time(),
                checked_version=str(current),
                advisories=tuple(notices.values()),
                # A full first page can gain a second page without changing its body.
                etag=response_etag if "after" not in params and len(page) < page_size else None,
            )
        # Only the cursor can vary; all GETs keep the fixed repository endpoint.
        after = httpx2.URL(next_url).params.get("after")
        if not after or after == params.get("after"):
            raise ValueError("Invalid advisory pagination cursor")
        params["after"] = after
        etag = None


class _Cache(BaseModel):
    latest_stable: _CachedRelease | None = None
    advisories: _CachedAdvisories | None = None


_Source = Literal["latest_stable", "advisories"]


def _read_cache(path: Path) -> _Cache:
    try:
        return _Cache.model_validate_json(path.read_bytes())
    except (OSError, ValidationError):
        return _Cache()


def _write_cache(path: Path, source: _Source, entry: _CachedRelease | _CachedAdvisories) -> None:
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        # A TUI launch can refresh the same file while WebUI publishes an advisory.
        with FileLock(path.with_suffix(".lock"), timeout=0.2):
            cache = _read_cache(path)
            with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as file:
                temporary = Path(file.name)
            try:
                temporary.write_text(cache.model_copy(update={source: entry}).model_dump_json(), encoding="utf-8")
                temporary.replace(path)
            finally:
                temporary.unlink(missing_ok=True)
    except (OSError, TimeoutError):
        pass  # The successfully fetched value remains available in this process.


class UpdateChecker:
    def __init__(
        self,
        root: Path,
        current_version: str = __version__,
        *,
        install_method: Literal["uv_tool", "other"] = "other",
        enabled: bool = True,
    ) -> None:
        self.path = root / "cache" / "update-notices.json"
        self.current_version = current_version
        self.install_method: Literal["uv_tool", "other"] = install_method
        self.current = installed_version(current_version)
        self.enabled = enabled and self.current is not None
        self._cache = _Cache()
        self._manual_lock = asyncio.Lock()
        self._manual_next_at = 0.0
        self._release_lock = asyncio.Lock()
        self._advisory_lock = asyncio.Lock()
        self._release_wake = asyncio.Event()
        self._advisory_wake = asyncio.Event()
        self._retry_at: dict[_Source, float] = {}

    async def load(self) -> None:
        if self.enabled:
            self._cache = await asyncio.to_thread(_read_cache, self.path)

    def _advisory_cache(self) -> _CachedAdvisories | None:
        if self.current is None:
            return None
        entry = self._cache.advisories
        return entry if entry is not None and entry.checked_version == str(self.current) else None

    @property
    def snapshot(self) -> UpdateNotices:
        release = self._cache.latest_stable
        candidate = installed_version(release.version) if release is not None and release.version is not None else None
        latest = (
            StableRelease(
                version=str(candidate),
                url=f"{_GITHUB}/releases/tag/release/{_PACKAGE}-v{candidate}",
                is_newer=candidate > self.current,
            )
            if candidate is not None and self.current is not None
            else None
        )
        advisory_cache = self._advisory_cache()
        return UpdateNotices(
            current_version=self.current_version,
            latest_stable=latest,
            advisories=advisory_cache.advisories if advisory_cache is not None else (),
            install_method=self.install_method,
            checked_at=datetime.fromtimestamp(release.checked_at, UTC).isoformat().replace("+00:00", "Z")
            if release
            else None,
            check_enabled=self.enabled,
        )

    def _remaining_delay(self, source: _Source) -> float:
        if source in self._retry_at:
            return max(0, self._retry_at[source] - time.monotonic())
        if source == "latest_stable":
            entry = self._cache.latest_stable
            interval = _PUBLISH_WINDOW_SECONDS if entry is not None and entry.pending else _RELEASE_REFRESH_SECONDS
        else:
            entry = self._advisory_cache()
            interval = _ADVISORY_REFRESH_SECONDS
        age = time.time() - entry.checked_at if entry is not None else interval
        return interval - age if 0 <= age < interval else 0

    async def check_release(self) -> StableRelease | None:
        """Return a release from the shared cache or a short terminal startup check."""
        if not self.enabled:
            return None
        await self.load()
        if not self._remaining_delay("latest_stable"):
            await self._refresh("latest_stable", _TERMINAL_FETCH_SECONDS)
        return self.snapshot.latest_stable

    async def check_now(self) -> bool:
        """Refresh both sources, reporting whether the release check succeeded."""
        if not self.enabled:
            return True
        async with self._manual_lock:
            if time.monotonic() < self._manual_next_at:
                return True
            release_ok, _ = await asyncio.gather(
                self._manual_refresh("latest_stable"), self._manual_refresh("advisories")
            )
            if release_ok:
                self._manual_next_at = time.monotonic() + _MANUAL_CHECK_COOLDOWN_SECONDS
            return release_ok

    def _poll_controls(self, source: _Source) -> tuple[asyncio.Lock, asyncio.Event]:
        if source == "latest_stable":
            return self._release_lock, self._release_wake
        return self._advisory_lock, self._advisory_wake

    async def _manual_refresh(self, source: _Source) -> bool:
        lock, wake = self._poll_controls(source)
        async with lock:
            try:
                return await self._refresh(source)
            finally:
                wake.set()

    async def run(self) -> None:
        if not self.enabled:
            return
        async with asyncio.TaskGroup() as tasks:
            tasks.create_task(self._poll("latest_stable"))
            tasks.create_task(self._poll("advisories"))

    async def _poll(self, source: _Source) -> None:
        lock, wake = self._poll_controls(source)
        while True:
            async with lock:
                if source == "latest_stable":
                    # A terminal launch may have refreshed the shared entry while WebUI slept.
                    persisted = (await asyncio.to_thread(_read_cache, self.path)).latest_stable
                    cached = self._cache.latest_stable
                    if persisted is not None and (cached is None or persisted.checked_at > cached.checked_at):
                        self._cache = self._cache.model_copy(update={source: persisted})
                        self._retry_at.pop(source, None)
                if not (delay := self._remaining_delay(source)):
                    await self._refresh(source)
                    delay = self._remaining_delay(source)
                wake.clear()
            try:
                await asyncio.wait_for(wake.wait(), delay)
            except TimeoutError:
                pass

    async def _refresh(self, source: _Source, timeout: float = _FETCH_SECONDS) -> bool:
        from a13n_harness.http import outbound_tls_verify

        assert self.current is not None
        try:
            async with (
                asyncio.timeout(timeout),
                AsyncClient(verify=outbound_tls_verify(), timeout=timeout, headers={"User-Agent": _PACKAGE}) as client,
            ):
                if source == "latest_stable":
                    entry = await _release(client, self._cache.latest_stable)
                else:
                    entry = await _advisories(client, self.current, self._advisory_cache())
        except (httpx2.HTTPError, httpx2.InvalidURL, OSError, ValueError) as error:
            github_rate_limited = (
                isinstance(error, httpx2.HTTPStatusError)
                and error.request.url.host == "api.github.com"
                and error.response.status_code in (403, 429)
            )
            retry = _ADVISORY_RETRY_SECONDS if source == "advisories" or github_rate_limited else _RELEASE_RETRY_SECONDS
            self._retry_at[source] = time.monotonic() + retry
            return False
        self._retry_at.pop(source, None)
        self._cache = self._cache.model_copy(update={source: entry})
        await asyncio.to_thread(_write_cache, self.path, source, entry)
        return True
