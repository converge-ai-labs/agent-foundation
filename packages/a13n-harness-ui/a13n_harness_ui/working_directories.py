"""Resolve the directory bundle without changing the persisted Thread head."""

from __future__ import annotations

from typing import TYPE_CHECKING

from a13n_harness_ui.configuration.models import LoadedHarnessUiConfiguration, ProjectResource
from a13n_harness_ui.environment_bindings import DEFAULT_BROWSER_BINDINGS
from a13n_harness_ui.errors import ThreadError
from a13n_harness_ui.storage.contracts import (
    ResolvedThreadConfiguration,
    Thread,
    ThreadConfiguration,
    WorkingDirectories,
)

if TYPE_CHECKING:
    from a13n_harness_ui.storage.repositories import ThreadRepository


def project_working_directories(project: ProjectResource) -> WorkingDirectories:
    return WorkingDirectories(
        local_roots=tuple(root.path for root in project.roots),
        environment_bindings=project.defaults.environment_bindings or (),
        default_environment=project.defaults.default_environment,
        browser_bindings=(
            DEFAULT_BROWSER_BINDINGS if project.defaults.browser_bindings is None else project.defaults.browser_bindings
        ),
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


async def directory_owner(threads: ThreadRepository, thread_id: str) -> Thread | None:
    owner_id = (await threads.worker_owners((thread_id,))).get(thread_id)
    return await threads.get(owner_id) if owner_id is not None else None


async def resolve_thread_working_directories(
    threads: ThreadRepository, thread: Thread, source: LoadedHarnessUiConfiguration | None
) -> ResolvedThreadConfiguration:
    configuration = thread.configuration
    owner = (
        await directory_owner(threads, thread.thread_id)
        if configuration.working_directory_mode == "coordinator"
        else None
    )
    return resolve_working_directories(configuration, source, owner=owner.configuration if owner is not None else None)


def persisted_configuration(resolved: ResolvedThreadConfiguration) -> ThreadConfiguration:
    values = resolved.model_dump()
    if resolved.working_directory_mode != "custom":
        values.update(WorkingDirectories(browser_bindings=()).directory_values())
    return ThreadConfiguration.model_validate(values)
