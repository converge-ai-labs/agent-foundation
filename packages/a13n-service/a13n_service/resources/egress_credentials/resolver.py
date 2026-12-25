import asyncio
import os
from dataclasses import dataclass
from uuid import UUID

import anyio
from pydantic import SecretStr
from pydantic.experimental.missing_sentinel import MISSING

from a13n_service.infra.crypto import Envelope, KeyRing, SecretLocation
from a13n_service.infra.errors import invalid
from a13n_service.infra.secret_backends import BackendRegistry, SecretUnavailable
from a13n_service.resources.egress_credentials.schemas import CredentialSource, secret_value
from a13n_service.resources.egress_credentials.tables import CredentialRow


async def load_registry() -> BackendRegistry:
    path = os.environ.get("SERVICE_SECRET_BINDINGS_FILE")
    if not path:
        raise SecretUnavailable("External secrets are disabled")
    return await anyio.to_thread.run_sync(BackendRegistry.from_file, path)


def project_reference(alias: object) -> bool:
    if not isinstance(alias, str):
        return False
    try:
        return str(UUID(alias)) == alias
    except ValueError:
        return False


async def for_input(source: CredentialSource) -> BackendRegistry | None:
    if source.secret_ref is MISSING:
        return None
    try:
        return await load_registry()
    except SecretUnavailable:
        raise invalid("secret_ref", "External secret binding unavailable") from None


@dataclass(frozen=True, slots=True)
class Target:
    organization_id: str
    workspace_id: str
    credential_id: str
    hosts: tuple[str, ...]

    def location(self, external: bool) -> SecretLocation:
        column = "external_v1" if external else "value"
        return SecretLocation(self.organization_id, "egress_credentials", column, self.credential_id)


def protect_source(
    keys: KeyRing, row: CredentialRow, source: CredentialSource, registry: BackendRegistry | None
) -> dict:
    target = Target(row.organization_id, row.workspace_id, row.id, tuple(row.allowed_hosts))
    if source.value is not MISSING:
        if row.value and "external_v1" in row.value:
            raise invalid("secret_ref", "External credentials must be rotated with a binding")
        return keys.protect(source.value.get_secret_value().encode(), target.location(False)).model_dump(mode="json")
    alias = source.secret_ref
    if registry is None or alias is MISSING or row.app_id is not None:
        raise invalid("secret_ref", "External secret binding unavailable")
    try:
        registry.validate(alias, target.organization_id, target.workspace_id, target.hosts)
        if project_reference(alias):
            project = registry.project_id(target.organization_id, target.workspace_id)
            if project is None:
                raise SecretUnavailable("Missing project")
            alias = f"bitwarden:{project}:{alias}"
    except SecretUnavailable:
        raise invalid("secret_ref", "External secret binding unavailable") from None
    return {"external_v1": keys.protect(alias.encode(), target.location(True)).model_dump(mode="json")}


class SecretResolver:
    def __init__(self, keys: KeyRing):
        self.keys = keys
        self.registry: BackendRegistry | None = None

    async def resolve(self, target: Target, stored: dict) -> SecretStr:
        external = "external_v1" in stored
        envelope = Envelope.model_validate(stored["external_v1"] if external else stored)
        content = self.keys.reveal(envelope, target.location(external)).decode()
        if not external:
            return SecretStr(content)
        if self.registry is None:
            self.registry = await load_registry()
        try:
            if content.startswith("bitwarden:"):
                _, project, content = content.split(":", 2)
                if not project_reference(content) or project != self.registry.project_id(
                    target.organization_id, target.workspace_id
                ):
                    raise SecretUnavailable("Project changed")
            elif project_reference(content):
                raise SecretUnavailable("Unscoped UUID")
            async with asyncio.timeout(12):
                result = await self.registry.resolve(content, target.organization_id, target.workspace_id, target.hosts)
            return secret_value(result)
        except (ValueError, TimeoutError, SecretUnavailable):
            raise SecretUnavailable("External secret unavailable") from None
