"""GitLab resource recognition, exact credential bindings, and REST observations."""

from __future__ import annotations

import json
import os
import re
import shutil
import stat
import sys
from collections import OrderedDict
from dataclasses import dataclass, field
from hashlib import sha256
from ipaddress import IPv6Address
from pathlib import Path
from subprocess import DEVNULL
from time import monotonic
from typing import Literal
from urllib.parse import SplitResult, quote, unquote, urlsplit

import httpx2
import yaml
from anyio import Lock, fail_after, run_process, to_thread

from a13n_harness_ui.thread_link_models import LinkArtifactView

_TTL = 60
_IID = re.compile(r"[1-9][0-9]{0,9}")
_HOST_LABEL = re.compile(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?")
_AUTHORITY = re.compile(r"(?:[a-zA-Z0-9.-]+|\[[0-9a-fA-F:.]+\])(?::[0-9]+)?")
_KIND: dict[str, Literal["mr", "issue", "work_item"]] = {
    "merge_requests": "mr",
    "issues": "issue",
    "work_items": "work_item",
}
_GLAB_ENV = (
    "PATH",
    "HOME",
    "USER",
    "LOGNAME",
    "XDG_CONFIG_HOME",
    "XDG_DATA_HOME",
    "XDG_RUNTIME_DIR",
    "DBUS_SESSION_BUS_ADDRESS",
    "APPDATA",
    "LOCALAPPDATA",
    "USERPROFILE",
    "SYSTEMROOT",
)


@dataclass(frozen=True, slots=True)
class Origin:
    host: str
    port: int = 443

    @classmethod
    def parse(cls, parts: SplitResult) -> Origin | None:
        if parts.scheme != "https" or not _AUTHORITY.fullmatch(parts.netloc) or parts.hostname is None:
            return None
        host = parts.hostname
        try:
            port = parts.port if parts.port is not None else 443
            if ":" in host:
                host = str(IPv6Address(host))
            elif len(host) > 253 or not all(_HOST_LABEL.fullmatch(label) for label in host.split(".")):
                return None
        except ValueError:
            return None
        return cls(host, port) if port > 0 else None

    @property
    def authority(self) -> str:
        host = f"[{self.host}]" if ":" in self.host else self.host
        return host if self.port == 443 else f"{host}:{self.port}"


_PUBLIC = Origin("gitlab.com")


def _segments(path: str) -> tuple[str, ...] | None:
    segments = tuple(unquote(segment) for segment in path.split("/")) if path else ()
    if any(
        not segment
        or segment in {".", ".."}
        or any(char in "/\\" or char.isspace() or ord(char) < 32 or ord(char) == 127 for char in segment)
        for segment in segments
    ):
        return None
    return segments


def _mount(value: object) -> tuple[str, ...] | None:
    if not isinstance(value, str) or "?" in value or "#" in value:
        return None
    return _segments(value.strip("/"))


def _location(value: str, *, allow_scheme: bool = False) -> tuple[Origin, tuple[str, ...]] | None:
    if not value or any(char.isspace() or ord(char) < 32 for char in value) or "?" in value or "#" in value:
        return None
    try:
        parts = urlsplit(value if allow_scheme and "://" in value else f"https://{value}")
    except ValueError:
        return None
    origin, mount = Origin.parse(parts), _mount(parts.path)
    return (origin, mount) if origin is not None and mount is not None else None


@dataclass(frozen=True, slots=True)
class Resource:
    origin: Origin
    path: tuple[str, ...]
    kind: Literal["mr", "issue", "work_item"]
    number: int

    @classmethod
    def parse(cls, parts: SplitResult) -> Resource | None:
        origin = Origin.parse(parts)
        if origin is None:
            return None
        segments = parts.path.removeprefix("/").split("/")
        for index, segment in enumerate(segments[:-2]):
            if segment != "-" or (kind := _KIND.get(segments[index + 1])) is None:
                continue
            iid = segments[index + 2]
            if _IID.fullmatch(iid) is None:
                continue
            web_path = "/".join(segments[:index])
            path = _segments(web_path)
            if path is None or len(path) < 2 or path[0] == "groups":
                return None
            return cls(origin, path, kind, int(iid))
        return None

    def project(self, mount: tuple[str, ...]) -> tuple[str, ...] | None:
        return self.path[len(mount) :] if self.path[: len(mount)] == mount else None

    def artifact(self, project_label: str | None = None) -> LinkArtifactView:
        return LinkArtifactView(
            provider="gitlab",
            kind=self.kind,
            project_label=project_label or "/".join(self.path),
            number=self.number,
        )


@dataclass(frozen=True, slots=True)
class Binding:
    origin: Origin
    mount: tuple[str, ...]
    api: Origin
    config_dir: Path | None = None
    host_key: str = ""

    @property
    def snapshot_scope(self) -> str:
        # Persist a stable identifier for this routing scope without the Host config path or credentials.
        identity = (self.origin.authority, self.mount, self.api.authority, str(self.config_dir or ""), self.host_key)
        return "gitlab:" + sha256(json.dumps(identity, separators=(",", ":")).encode()).hexdigest()

    def covers(self, resource: Resource) -> bool:
        return self.origin == resource.origin and _project_label(resource, self.mount) is not None


@dataclass(frozen=True, slots=True)
class Target:
    artifact: LinkArtifactView
    request_url: str | None = None
    binding: Binding | None = None
    token: str | None = field(default=None, repr=False)
    used_keyring: bool = False


def _env_binding() -> Binding | None:
    host = os.environ.get("GITLAB_HOST")
    if host is None:
        return Binding(_PUBLIC, (), _PUBLIC)
    location = _location(host, allow_scheme=True)
    if location is None:
        return None
    origin, mount = location
    if (subfolder := os.environ.get("GITLAB_SUBFOLDER")) is not None:
        explicit = _mount(subfolder)
        if explicit is None or (mount and mount != explicit):
            return None
        mount = explicit
    return Binding(origin, mount, origin)


def _config_path() -> Path | None:
    if (override := os.environ.get("GLAB_CONFIG_DIR")) is not None:
        return Path(override).resolve() / "config.yml" if override else None
    home = Path.home()
    legacy = home / ".config" / "glab-cli" / "config.yml"
    if legacy.exists():
        return legacy.parent.resolve() / "config.yml"
    if xdg := os.environ.get("XDG_CONFIG_HOME"):
        base = Path(xdg)
    elif sys.platform == "darwin":
        base = home / "Library" / "Application Support"
    elif sys.platform == "win32":
        base = Path(os.environ.get("LOCALAPPDATA") or home / "AppData" / "Local")
    else:
        return legacy
    return (base / "glab-cli").resolve() / "config.yml"


@dataclass(frozen=True, slots=True)
class _Host:
    binding: Binding
    https: bool
    settings: dict[str, str | None] = field(repr=False)


@dataclass(frozen=True, slots=True)
class _Config:
    path: Path
    revision: tuple[int, ...]
    hosts: tuple[_Host, ...]
    has_global_token: bool


def _file_revision(metadata: os.stat_result) -> tuple[int, ...] | None:
    if not stat.S_ISREG(metadata.st_mode) or (os.name == "posix" and metadata.st_mode & 0o077):
        return None
    return metadata.st_dev, metadata.st_ino, metadata.st_size, metadata.st_mtime_ns, metadata.st_ctime_ns


def _config_revision(path: Path) -> tuple[int, ...] | None:
    try:
        if sys.platform == "win32":
            # Windows path stat reports creation time as ctime. Use the same
            # descriptor metadata as the reader to retain change-time checks.
            with path.open("rb") as source:
                return _file_revision(os.fstat(source.fileno()))
        return _file_revision(path.stat())
    except OSError:
        return None


def _read_config_text(path: Path) -> tuple[str, tuple[int, ...]] | None:
    flags = os.O_RDONLY
    if os.name == "posix":
        flags |= os.O_NONBLOCK  # Opening a FIFO must not block before the file type check.
    fd = os.open(path, flags)
    try:
        if (revision := _file_revision(os.fstat(fd))) is None:
            return None
        with open(fd, encoding="utf-8", closefd=False) as source:
            text = source.read()
        if _file_revision(os.fstat(fd)) != revision or _config_revision(path) != revision:
            return None
        return text, revision
    finally:
        os.close(fd)


def _yaml_fields(node: yaml.Node | None) -> dict[str, yaml.Node] | None:
    if not isinstance(node, yaml.MappingNode):
        return None
    fields: dict[str, yaml.Node] = {}
    for key, value in node.value:
        if not isinstance(key, yaml.ScalarNode) or key.value in fields:
            return None
        fields[key.value] = value
    return fields


def _read_config() -> _Config | None:
    try:
        if (path := _config_path()) is None or (source := _read_config_text(path)) is None:
            return None
        text, revision = source
        # glab reads scalar text and selects the first matching key. Do not
        # coerce scalars or let duplicate keys disagree with its lookup.
        document = _yaml_fields(yaml.compose(text, Loader=yaml.BaseLoader))
    except (OSError, RuntimeError, UnicodeError, yaml.YAMLError):
        return None
    if document is None or (hosts := _yaml_fields(document.get("hosts"))) is None:
        return None
    global_token = document.get("token")
    if global_token is not None and not isinstance(global_token, yaml.ScalarNode):
        return None
    has_global_token = isinstance(global_token, yaml.ScalarNode) and bool(global_token.value.strip())
    entries = []
    for key, node in hosts.items():
        if not isinstance(node, yaml.MappingNode):
            continue
        if (fields := _yaml_fields(node)) is None:
            return None
        settings = {name: value.value if isinstance(value, yaml.ScalarNode) else None for name, value in fields.items()}
        location = _location(key)
        if location is None or location[1]:
            continue
        origin = location[0]
        has_mount = "subfolder" in settings or "gitlab_subfolder" in settings
        mount = _mount(settings.get("subfolder", settings.get("gitlab_subfolder", "")))
        if mount is None:
            continue
        if "subfolder" in settings and "gitlab_subfolder" in settings and mount != _mount(settings["gitlab_subfolder"]):
            continue
        api = origin
        if "api_host" in settings:
            value = settings["api_host"]
            api_location = _location(value) if isinstance(value, str) else None
            if api_location is None or (has_mount and api_location[1]):
                continue
            api, legacy_mount = api_location
            mount = mount if has_mount else legacy_mount
        entries.append(
            _Host(
                Binding(origin, mount, api, path.parent, key),
                settings.get("api_protocol", "https") == "https",
                settings,
            )
        )
    return _Config(path, revision, tuple(entries), has_global_token)


def _discover_glab() -> tuple[str | None, _Config | None]:
    executable = shutil.which("glab")
    return (os.path.abspath(executable), _read_config()) if executable is not None else (None, None)


def _token(value: object) -> str | None:
    if isinstance(value, str) and (value := value.strip()) and all(32 < ord(char) < 127 for char in value):
        return value
    return None


async def _keyring_token(glab: str, config_dir: Path, key: str) -> str | None:
    environment = {name: os.environ[name] for name in _GLAB_ENV if name in os.environ}
    environment.update(
        GLAB_CONFIG_DIR=str(config_dir),
        GLAB_CHECK_UPDATE="false",
        CHECK_UPDATE="false",
        GLAB_SEND_TELEMETRY="false",
        GLAB_NO_PROMPT="1",
        NO_PROMPT="1",
    )
    try:
        with fail_after(3):
            result = await run_process(
                [glab, "config", "get", "token", "--global", "--host", key],
                cwd=Path(config_dir.anchor),
                env=environment,
                stdin=DEVNULL,
                stderr=DEVNULL,
                check=False,
            )
        lines = result.stdout.decode("utf-8").splitlines() if result.returncode == 0 else []
        return _token(lines[0]) if len(lines) == 1 else None
    except (OSError, TimeoutError, UnicodeError):
        return None


@dataclass(slots=True)
class _KeyringToken:
    revision: tuple[int, ...]
    expires: float = 0
    value: str | None = field(default=None, repr=False)


class Credentials:
    def __init__(self, *, share_computer: bool) -> None:
        self._share_computer = share_computer
        self._glab: str | None = None
        self._config: _Config | None = None
        self._config_expires = float("-inf")
        self._config_lock = Lock()
        self._revoked_plaintext: set[Binding] = set()
        self._keyring_lock = Lock()
        self._keyring: OrderedDict[Binding, _KeyringToken] = OrderedDict()

    async def _load_config(self, binding: Binding | None = None) -> tuple[str | None, _Config | None]:
        if not self._share_computer:
            return None, None
        async with self._config_lock:
            if monotonic() >= self._config_expires or binding in self._revoked_plaintext:
                revoked = self._revoked_plaintext.copy()
                self._glab, self._config = await to_thread.run_sync(_discover_glab)
                self._config_expires = monotonic() + _TTL
                self._revoked_plaintext.difference_update(revoked)
            return self._glab, self._config

    def _host(self, resource: Resource) -> _Host | None:
        if self._config is None:
            return None
        matches = [
            host
            for host in self._config.hosts
            if host.binding.origin == resource.origin and resource.project(host.binding.mount) is not None
        ]
        if not matches:
            return None
        longest = max(len(host.binding.mount) for host in matches)
        specific = [host for host in matches if len(host.binding.mount) == longest]
        return specific[0] if len(specific) == 1 else None

    def _env(self, resource: Resource) -> Binding | None:
        if (binding := _env_binding()) is not None and binding.origin == resource.origin:
            if resource.project(binding.mount) is not None:
                return binding
        return None

    def artifact(self, resource: Resource) -> LinkArtifactView | None:
        host = self._host(resource)
        binding = self._env(resource) or (host.binding if host else None)
        return _artifact_for_mount(resource, binding.mount if binding else ())

    async def resolve(self, resource: Resource) -> Target | None:
        if resource.kind == "work_item":
            artifact = self.artifact(resource)
            return Target(artifact) if artifact is not None else None

        binding = self._env(resource)
        artifact = _artifact_for_mount(resource, binding.mount) if binding else resource.artifact()
        if artifact is None:
            return None
        if (
            binding
            and (token := _token(os.environ.get("GITLAB_TOKEN")))
            and _project_label(resource, binding.mount) is not None
        ):
            return _target(resource, artifact, binding, token)

        glab, config = await self._load_config()
        host = self._host(resource)
        if host is not None and host.binding in self._revoked_plaintext:
            glab, config = await self._load_config(host.binding)
            host = self._host(resource)
        if glab is not None and config is not None and host is not None:
            project = _project_label(resource, host.binding.mount)
            host_artifact = _artifact_for_mount(resource, host.binding.mount)
            if host_artifact is None:
                return None
            if project is not None:
                artifact = host_artifact
                if not host.https:
                    return Target(artifact)
                if (token := _plaintext_token(host)) is not None:
                    return _target(resource, artifact, host.binding, token)
                # glab can fall back to a global token when the host lookup misses.
                if not config.has_global_token and (token := await self._glab_token(glab, host.binding, config)):
                    return _target(resource, artifact, host.binding, token, used_keyring=True)

        if resource.origin == _PUBLIC:
            # The unauthenticated SaaS API is rooted at the public origin.
            return _target(resource, artifact, Binding(_PUBLIC, (), _PUBLIC), None)
        return Target(artifact)

    async def _glab_token(self, glab: str, binding: Binding, config: _Config) -> str | None:
        assert binding.config_dir is not None
        async with self._keyring_lock:
            cached = self._keyring.get(binding)
            if cached is not None and cached.revision == config.revision and monotonic() < cached.expires:
                self._keyring.move_to_end(binding)
                return cached.value
            entry = self._keyring[binding] = _KeyringToken(config.revision)
            self._keyring.move_to_end(binding)
            if len(self._keyring) > 64:
                self._keyring.popitem(last=False)
            # The CLI reads the file independently. Bind its result to the same
            # snapshot that authorized the API authority and scoped the token.
            if not await self._current_config(config):
                return None
            token = await _keyring_token(glab, binding.config_dir, binding.host_key)
            if not await self._current_config(config) or self._keyring.get(binding) is not entry:
                return None
            entry.value, entry.expires = token, monotonic() + _TTL
            return token

    async def _current_config(self, config: _Config) -> bool:
        if await to_thread.run_sync(_config_revision, config.path) == config.revision:
            return True
        if self._config is config:
            self._config_expires = float("-inf")
        return False

    def evict(self, binding: Binding, *, used_keyring: bool) -> None:
        self._keyring.pop(binding, None)
        if binding.config_dir is not None and not used_keyring:
            self._revoked_plaintext.add(binding)


def _plaintext_token(host: _Host) -> str | None:
    use_keyring = host.settings.get("use_keyring")
    if isinstance(use_keyring, str):
        use_keyring = use_keyring.strip().lower() not in {"", "false", "0"}
    return None if use_keyring else _token(host.settings.get("token"))


def _project_label(resource: Resource, mount: tuple[str, ...]) -> str | None:
    path = resource.project(mount)
    return "/".join(path) if path and len(path) >= 2 and path[0] != "groups" else None


def _artifact_for_mount(resource: Resource, mount: tuple[str, ...]) -> LinkArtifactView | None:
    path = resource.project(mount)
    if path and path[0] == "groups":
        return None
    return resource.artifact(_project_label(resource, mount) if mount else None)


def _target(
    resource: Resource,
    artifact: LinkArtifactView,
    binding: Binding,
    token: str | None,
    *,
    used_keyring: bool = False,
) -> Target:
    project = _project_label(resource, binding.mount)
    assert project is not None
    mount = "".join(f"/{quote(segment, safe='')}" for segment in binding.mount)
    collection = "merge_requests" if resource.kind == "mr" else "issues"
    url = f"https://{binding.api.authority}{mount}/api/v4/projects/{quote(project, safe='')}/{collection}/{resource.number}"
    return Target(artifact, url, binding if token is not None else None, token, used_keyring)


async def fetch(client: httpx2.AsyncClient, target: Target) -> LinkArtifactView:
    assert target.request_url is not None
    headers = {"Accept": "application/json"}
    if target.token is not None:
        headers["Authorization"] = f"Bearer {target.token}"
    # Share the connection pool without adopting response cookies as credentials.
    response = await client.send(httpx2.Request("GET", target.request_url, headers=headers))
    response.raise_for_status()
    data = response.json()
    if not isinstance(data, dict) or not isinstance(title := data.get("title"), str):
        raise ValueError("Expected GitLab artifact title")
    state = data.get("state")
    if target.artifact.kind == "mr" and state == "merged":
        status = "merged"
    elif state == "closed":
        status = "closed"
    elif state == "opened":
        status = (
            "draft"
            if target.artifact.kind == "mr" and (data.get("draft") is True or data.get("work_in_progress") is True)
            else "open"
        )
    else:
        status = None
    return target.artifact.model_copy(update={"status": status, "title": title})
