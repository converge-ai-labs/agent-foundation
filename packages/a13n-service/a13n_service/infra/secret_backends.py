"""Operator-owned, egress-only secret bindings. Never accept config paths from tenants."""

import asyncio
import ipaddress
import json
import os
import re
import stat
from collections.abc import Callable, Mapping
from contextlib import suppress
from dataclasses import dataclass
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Annotated, Literal, Protocol, Self
from urllib.parse import urlsplit
from uuid import UUID

import httpx2
from pydantic import BaseModel, ConfigDict, Field, SecretStr, field_validator

_TIMEOUT = 10.0


class SecretUnavailable(Exception):
    """Public failure without backend diagnostics or a distinction between missing and denied."""


class SecretBackend(Protocol):
    async def resolve(self) -> SecretStr: ...


class _Config(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)


def _operator_file(path: Path) -> str:
    # Check the opened inode, including for projected secret volume symlinks.
    with path.open(encoding="utf-8") as stream:
        info = os.fstat(stream.fileno())
        if not stat.S_ISREG(info.st_mode) or info.st_mode & 0o022 or info.st_uid not in {0, os.geteuid()}:
            raise ValueError
        return stream.read()


class _TokenBackend(_Config):
    token_file: Path

    @field_validator("token_file")
    @classmethod
    def absolute_path(cls, value: Path) -> Path:
        if not value.is_absolute():
            raise ValueError
        return value

    async def token(self) -> str:
        value = (await asyncio.to_thread(_operator_file, self.token_file)).strip()
        if not value or not value.isascii() or not value.isprintable():
            raise ValueError
        return value


class _Bws(_TokenBackend):
    async def request(self, command: str, identifier: str):
        # Isolate CLI profiles, state and ambient service credentials.
        with TemporaryDirectory() as home:
            process = await asyncio.create_subprocess_exec(
                "bws",
                "secret",
                command,
                identifier,
                env={"BWS_ACCESS_TOKEN": await self.token(), "HOME": home, "PATH": "/usr/local/bin:/usr/bin:/bin"},
                stdin=asyncio.subprocess.DEVNULL,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            try:
                output, _ = await process.communicate()
            finally:
                if process.returncode is None:
                    with suppress(ProcessLookupError):
                        process.kill()
                    await process.wait()
        if process.returncode != 0:
            raise ValueError
        return json.loads(output, object_pairs_hook=_unique)


class _Bitwarden(_Bws):
    secret_id: str
    project_id: str | None = None

    @field_validator("secret_id")
    @classmethod
    def canonical_uuid(cls, value: str) -> str:
        if str(UUID(value)) != value.lower():
            raise ValueError
        return value.lower()

    async def resolve(self) -> SecretStr:
        data = await self.request("get", self.secret_id)
        if self.project_id is not None and data.get("projectId") != self.project_id:
            raise ValueError
        if data["id"] != self.secret_id or not isinstance(data["value"], str):
            raise ValueError
        return SecretStr(data["value"])


class _VaultKV2(_TokenBackend):
    address: str
    mount: str
    path: str
    field: str = Field(min_length=1)

    @field_validator("address")
    @classmethod
    def https_origin(cls, value: str) -> str:
        if not re.fullmatch(r"https://(?:[a-zA-Z0-9.-]+|\[[a-fA-F0-9:]+\])(?::[0-9]+)?/?", value):
            raise ValueError
        origin = urlsplit(value)
        if not origin.hostname or origin.port == 0:
            raise ValueError
        return value.removesuffix("/")

    @field_validator("mount", "path")
    @classmethod
    def safe_path(cls, value: str) -> str:
        for part in value.split("/"):
            if part in {".", ".."} or not re.fullmatch(r"[a-zA-Z0-9_.-]+", part):
                raise ValueError
        return value

    async def resolve(self) -> SecretStr:
        url = f"{self.address}/v1/{self.mount}/data/{self.path}"
        async with httpx2.AsyncClient(trust_env=False, follow_redirects=False, timeout=_TIMEOUT) as client:
            response = await client.get(url, headers={"X-Vault-Token": await self.token()})
            if response.status_code != 200:
                raise ValueError
            value = json.loads(response.content, object_pairs_hook=_unique)["data"]["data"][self.field]
            if not isinstance(value, str):
                raise ValueError
            return SecretStr(value)


class _Scope(_Config):
    organization_id: str = Field(pattern=r"^\S+$")
    workspace_id: str = Field(pattern=r"^\S+$")
    allowed_hosts: tuple[str, ...] = Field(min_length=1, max_length=256)
    purpose: Literal["egress"]

    @field_validator("allowed_hosts")
    @classmethod
    def exact_hosts(cls, hosts: tuple[str, ...]) -> tuple[str, ...]:
        result = set()
        for host in hosts:
            if not host.isascii():
                raise ValueError
            name = host.lower().removesuffix(".")
            if len(name) > 253 or not all(
                re.fullmatch(r"[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?", part) for part in name.split(".")
            ):
                raise ValueError
            try:
                ipaddress.ip_address(name)
            except ValueError:
                result.add(name)
            else:
                raise ValueError
        return tuple(sorted(result))


class _Entry(_Scope):
    backend: dict[str, object]


class _Project(_Scope, _Bws):
    purpose: Literal["egress"] = "egress"
    project_id: str
    host_rules: dict[str, tuple[str, ...]] = Field(default_factory=dict)

    @field_validator("project_id")
    @classmethod
    def canonical_id(cls, value: str) -> str:
        if str(UUID(value)) != value:
            raise ValueError
        return value

    def hosts_for(self, secret_id: str) -> tuple[str, ...]:
        return self.host_rules.get(secret_id, self.allowed_hosts)

    async def discover(self) -> list[dict[str, object]]:
        entries = await self.request("list", self.project_id)
        if not isinstance(entries, list):
            raise ValueError
        seen = set()
        result = []
        for row in entries:
            if row.get("projectId") != self.project_id:
                continue
            identifier = self.canonical_id(row["id"])
            name = row["key"]
            if identifier in seen or not isinstance(name, str) or not name:
                raise ValueError
            seen.add(identifier)
            result.append({"id": identifier, "name": name, "allowed_hosts": list(self.hosts_for(identifier))})
        return result


class _RegistryConfig(_Config):
    projects: tuple[_Project, ...] = ()
    aliases: dict[Annotated[str, Field(pattern=r"^[a-zA-Z0-9_][a-zA-Z0-9_.-]{0,127}$")], _Entry] = Field(
        default_factory=dict
    )


@dataclass(frozen=True)
class _Binding:
    scope: _Scope
    backend: SecretBackend


def _unique(pairs: list[tuple[str, object]]) -> dict[str, object]:
    result = dict(pairs)
    if len(result) != len(pairs):
        raise ValueError
    return result


type BackendFactory = Callable[[dict[str, object]], SecretBackend]


class BackendRegistry:
    def __init__(self, bindings: Mapping[str, _Binding]) -> None:
        self._bindings = dict(bindings)
        self._projects: dict[tuple[str, str], _Project] = {}

    @classmethod
    def from_file(cls, path: str, *, factories: Mapping[str, BackendFactory] | None = None) -> Self:
        try:
            filename = Path(path)
            if not filename.is_absolute():
                raise ValueError
            data = json.loads(_operator_file(filename), object_pairs_hook=_unique)
            config = _RegistryConfig.model_validate(data)
            providers: dict[str, BackendFactory] = {
                "bitwarden": _Bitwarden.model_validate,
                "vault_kv2": _VaultKV2.model_validate,
            }
            if factories:
                providers.update(factories)
            bindings = {}
            for alias, entry in config.aliases.items():
                options = entry.backend.copy()
                kind = options.pop("type")
                if not isinstance(kind, str):
                    raise ValueError
                scope = _Scope.model_validate(entry.model_dump(exclude={"backend"}))
                bindings[alias] = _Binding(scope, providers[kind](options))
            registry = cls(bindings)
            for project in config.projects:
                tenant = project.organization_id, project.workspace_id
                if tenant in registry._projects:
                    raise ValueError
                rules = {}
                for identifier, hosts in project.host_rules.items():
                    project.canonical_id(identifier)
                    narrowed = project.exact_hosts(hosts)
                    if not set(narrowed) <= set(project.allowed_hosts):
                        raise ValueError
                    rules[identifier] = narrowed
                registry._projects[tenant] = project.model_copy(update={"host_rules": rules})
            return registry
        except Exception:
            pass
        # Raise outside the handler so even __context__ cannot expose backend data.
        raise SecretUnavailable("Secret unavailable")

    def project_id(self, organization_id: str, workspace_id: str) -> str | None:
        project = self._projects.get((organization_id, workspace_id))
        return project.project_id if project else None

    async def list_secrets(self, organization_id: str, workspace_id: str) -> list[dict[str, object]]:
        try:
            project = self._projects[(organization_id, workspace_id)]
            async with asyncio.timeout(_TIMEOUT):
                return await project.discover()
        except Exception:
            pass
        raise SecretUnavailable("Secret unavailable")

    async def validate_project(
        self, secret_id: str, organization_id: str, workspace_id: str, hosts: tuple[str, ...]
    ) -> None:
        backend = self._authorize(secret_id, organization_id, workspace_id, hosts)
        if not isinstance(backend, _Bitwarden) or backend.project_id is None:
            raise SecretUnavailable("Secret unavailable")
        if not any(row["id"] == secret_id for row in await self.list_secrets(organization_id, workspace_id)):
            raise SecretUnavailable("Secret unavailable")

    def _authorize(self, alias: str, organization_id: str, workspace_id: str, hosts: tuple[str, ...]) -> SecretBackend:
        try:
            if re.fullmatch(r"[0-9a-f]{8}(?:-[0-9a-f]{4}){3}-[0-9a-f]{12}", alias):
                project = self._projects[(organization_id, workspace_id)]
                if not hosts or not set(hosts) <= set(project.hosts_for(alias)):
                    raise SecretUnavailable("Secret unavailable")
                return _Bitwarden(secret_id=alias, project_id=project.project_id, token_file=project.token_file)
            binding = self._bindings[alias]
            scope = binding.scope
            if (
                organization_id == scope.organization_id
                and workspace_id == scope.workspace_id
                and tuple(sorted(hosts)) == scope.allowed_hosts
            ):
                return binding.backend
        except (KeyError, TypeError):
            pass
        raise SecretUnavailable("Secret unavailable")

    def validate(self, alias: str, organization_id: str, workspace_id: str, hosts: tuple[str, ...]) -> None:
        self._authorize(alias, organization_id, workspace_id, hosts)

    async def resolve(self, alias: str, organization_id: str, workspace_id: str, hosts: tuple[str, ...]) -> SecretStr:
        backend = self._authorize(alias, organization_id, workspace_id, hosts)
        try:
            async with asyncio.timeout(_TIMEOUT):
                value = await backend.resolve()
                raw = value.get_secret_value()
                if not 1 <= len(raw.encode()) <= 8192 or re.search(r"[\x00-\x1f\x7f]", raw):
                    raise ValueError
                return value
        except Exception:
            pass
        raise SecretUnavailable("Secret unavailable")
