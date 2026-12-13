"""Public instance capabilities are derived from its frozen configuration."""

from a13n_harness.environment.models import EnvironmentPermissionSet

from a13n_service.app_plugins import AppPolicy
from a13n_service.providers.registry import Registry
from a13n_service.runs.environments.connection import preview_support
from a13n_service.runs.environments.schemas import EnvironmentView, Handle, MountView
from a13n_service.runs.environments.tables import EnvironmentRow, ThreadEnvironmentRow
from a13n_service.tenancy.provider_access import provider_available


def environment_view(
    row: EnvironmentRow, registry: Registry | None = None, policy: AppPolicy | None = None
) -> EnvironmentView:
    view = EnvironmentView.model_validate(row)
    handle = Handle.model_validate(row.handle) if row.handle is not None else None
    provider_type = (row.provider_identity or {}).get("type")
    view.desktop_preview = preview_support(handle, provider_type if isinstance(provider_type, str) else None)
    if row.kind == "managed" and registry is not None:
        definition = registry.environments.get(provider_type) if isinstance(provider_type, str) else None
        if definition is None:
            view.provider_availability = "unavailable"
        else:
            view.supports_stop = definition.supports_stop
            view.supports_destroy = definition.supports_destroy
            if policy is not None and not provider_available(registry, "environment", definition.type, policy):
                view.provider_availability = "app_disabled"
    return view


def mount_view(mount: ThreadEnvironmentRow, environment: EnvironmentRow) -> MountView:
    return MountView(
        name=mount.name,
        environment_id=mount.environment_id,
        session_binding=mount.session_binding,
        working_directory=mount.working_directory,
        permission_ceiling=EnvironmentPermissionSet.model_validate(mount.permission_ceiling),
        desktop_enabled=Handle.model_validate(environment.handle).desktop_enabled if environment.handle else False,
    )
