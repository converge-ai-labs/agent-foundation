"""Public instance capabilities are derived from its frozen configuration."""

from a13n_harness.environment.models import EnvironmentPermissionSet

from a13n_service.runs.environments.connection import preview_support
from a13n_service.runs.environments.schemas import EnvironmentView, Handle, MountView
from a13n_service.runs.environments.tables import EnvironmentRow, ThreadEnvironmentRow


def environment_view(row: EnvironmentRow) -> EnvironmentView:
    view = EnvironmentView.model_validate(row)
    handle = Handle.model_validate(row.handle) if row.handle is not None else None
    provider_type = (row.provider_identity or {}).get("type")
    view.desktop_preview = preview_support(handle, provider_type if isinstance(provider_type, str) else None)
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
