"""Resolve the directory bundle without changing the persisted Thread head."""

from a13n_harness_ui.configuration.models import LoadedHarnessUiConfiguration, ProjectResource
from a13n_harness_ui.errors import ThreadError
from a13n_harness_ui.storage.contracts import ResolvedThreadConfiguration, ThreadConfiguration, WorkingDirectories


def project_working_directories(project: ProjectResource) -> WorkingDirectories:
    return WorkingDirectories(
        local_roots=tuple(root.path for root in project.roots),
        environment_bindings=project.defaults.environment_bindings or (),
        default_environment=project.defaults.default_environment,
    )


def resolve_working_directories(
    configuration: ThreadConfiguration,
    source: LoadedHarnessUiConfiguration | None,
    *,
    owner: ThreadConfiguration | None = None,
) -> ResolvedThreadConfiguration:
    mode = configuration.working_directory_mode
    if mode == "custom":
        return configuration
    if mode == "coordinator" and (
        owner is None or owner.project_id != configuration.project_id or owner.working_directory_mode == "coordinator"
    ):
        raise ThreadError(
            "The Coordinator's working directories are unavailable.", code="coordinator_directories_unavailable"
        )
    project = source.projects.get(configuration.project_id or "") if source is not None else None
    if project is None:
        raise ThreadError("The selected Project is unavailable.", code="thread_project_missing")
    directories = (
        owner
        if mode == "coordinator" and owner is not None and owner.working_directory_mode == "custom"
        else project_working_directories(project)
    )
    return ResolvedThreadConfiguration.model_validate(configuration.model_dump() | directories.directory_values())


def persisted_configuration(resolved: ResolvedThreadConfiguration) -> ThreadConfiguration:
    values = resolved.model_dump()
    if resolved.working_directory_mode != "custom":
        values.update(WorkingDirectories().directory_values())
    return ThreadConfiguration.model_validate(values)
