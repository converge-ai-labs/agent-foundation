"""Organization policy at Provider admission; maintenance uses the physical Registry."""

from sqlalchemy.ext.asyncio import AsyncSession

from a13n_service.app_plugins import AppActivation, AppPolicy
from a13n_service.infra.errors import ServiceError
from a13n_service.providers.registry import ProviderKind, Registry
from a13n_service.tenancy.app_plugins import policy as app_policy
from a13n_service.tenancy.tables import OrganizationRow


async def organization_policy(session: AsyncSession, organization_id: str) -> AppPolicy:
    return app_policy((await session.get_one(OrganizationRow, organization_id)).settings)


def provider_available(registry: Registry, kind: ProviderKind, type_: str, policy: AppPolicy | AppActivation) -> bool:
    if isinstance(policy, AppActivation):
        return policy.provider_enabled(kind, type_, registry)
    owner = registry.owner_app_id(kind, type_)
    return owner is None or owner in policy.enabled


def require_provider_available(
    registry: Registry, kind: ProviderKind, type_: str, policy: AppPolicy | AppActivation
) -> None:
    if not provider_available(registry, kind, type_, policy):
        owner = (
            policy.provider_owner(kind, type_, registry)
            if isinstance(policy, AppActivation)
            else registry.owner_app_id(kind, type_)
        )
        raise ServiceError("disabled", f"App {owner} is disabled for Provider {kind}:{type_}", {"app_id": owner})


async def require_provider_access(
    session: AsyncSession,
    registry: Registry,
    organization_id: str,
    kind: ProviderKind,
    type_: str,
    *,
    activation: AppActivation | None = None,
) -> None:
    """Call after authorizing the workspace and any referenced row."""
    if activation is not None:
        require_provider_available(registry, kind, type_, activation)
    elif registry.owner_app_id(kind, type_) is not None:
        require_provider_available(registry, kind, type_, await organization_policy(session, organization_id))
