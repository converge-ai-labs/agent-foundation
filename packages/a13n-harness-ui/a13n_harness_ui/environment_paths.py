"""Harness UI mapping from Project roots to Harness aggregate mount paths."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path

from a13n_harness_ui.directory_aliases import local_root_aliases

# Package resources keep one logical route independently of Project path presentation.
BUILTIN_SKILLS_PATH = "/environment/builtin-skills"
BUILTIN_SKILLS_ROOT = Path(__file__).parent / "assets" / "builtin_skills"
BUILTIN_SKILLS_SOURCE_ID = "a13n-harness-ui:builtin-skills"
BUILTIN_COORDINATOR_SKILLS_PATH = "/environment/builtin-coordinator-skills"
BUILTIN_COORDINATOR_SKILLS_ROOT = Path(__file__).parent / "assets" / "coordinator_skills"
BUILTIN_COORDINATOR_SKILLS_SOURCE_ID = "a13n-harness-ui:builtin-coordinator-skills"


def acp_skill_host_path(logical_path: str) -> str:
    """Resolve a Skill directory path to its real Host absolute path for local ACP peers."""
    for virtual_root, host_root in (
        (BUILTIN_SKILLS_PATH, BUILTIN_SKILLS_ROOT),
        (BUILTIN_COORDINATOR_SKILLS_PATH, BUILTIN_COORDINATOR_SKILLS_ROOT),
    ):
        if logical_path == virtual_root:
            return host_root.resolve().as_posix()
        prefix = f"{virtual_root}/"
        if logical_path.startswith(prefix):
            return (host_root.resolve() / logical_path[len(prefix) :]).as_posix()
    return logical_path


@dataclass(frozen=True, slots=True)
class EnvironmentPathLayout:
    """Model-facing paths for one admitted Harness UI Environment profile."""

    project_mounts: tuple[tuple[str, str], ...]
    user_skills: str
    device_working_directories: tuple[tuple[str, str], ...] = ()
    content_plugin_roots: tuple[tuple[str, str], ...] = ()
    content_plugin_skills: tuple[tuple[str, str], ...] = ()

    @classmethod
    def resolve(
        cls,
        *,
        canonical_host_paths: bool,
        project_roots: tuple[str, ...],
        resolved_project_roots: tuple[str | Path, ...] | None = None,
        user_skills_root: Path | None = None,
        content_plugins: tuple[tuple[str, str, str | None], ...] = (),
        device_bindings: tuple[tuple[str, str], ...] = (),
    ) -> EnvironmentPathLayout:
        device_directories = tuple((alias, f"/environment/{alias}{cwd.rstrip('/')}") for alias, cwd in device_bindings)
        aliases = local_root_aliases(project_roots, reserved=(alias for alias, _ in device_bindings))
        if canonical_host_paths:
            roots = project_roots if resolved_project_roots is None else resolved_project_roots
            skills_root = (user_skills_root or Path.home() / ".agents" / "skills").expanduser().resolve(strict=False)
            return cls(
                project_mounts=tuple(
                    (alias, Path(root).as_posix()) for alias, root in zip(aliases, roots, strict=True)
                ),
                device_working_directories=device_directories,
                user_skills=skills_root.as_posix(),
                content_plugin_roots=tuple(
                    (plugin_id, Path(root).as_posix()) for plugin_id, root, _ in content_plugins
                ),
                content_plugin_skills=tuple(
                    (plugin_id, Path(skills).as_posix())
                    for plugin_id, _, skills in content_plugins
                    if skills is not None
                ),
            )
        return cls(
            project_mounts=tuple((alias, f"/environment/{alias}") for alias in aliases),
            user_skills="/environment/user-skills",
            device_working_directories=device_directories,
            content_plugin_roots=tuple(
                (plugin_id, f"/environment/content-plugin-{index}")
                for index, (plugin_id, _, _) in enumerate(content_plugins, start=1)
            ),
            content_plugin_skills=tuple(
                (plugin_id, f"/environment/content-plugin-{index}/{Path(skills).relative_to(root).as_posix()}")
                for index, (plugin_id, root, skills) in enumerate(content_plugins, start=1)
                if skills is not None
            ),
        )


__all__ = [
    "BUILTIN_COORDINATOR_SKILLS_PATH",
    "BUILTIN_COORDINATOR_SKILLS_ROOT",
    "BUILTIN_COORDINATOR_SKILLS_SOURCE_ID",
    "BUILTIN_SKILLS_PATH",
    "BUILTIN_SKILLS_ROOT",
    "BUILTIN_SKILLS_SOURCE_ID",
    "EnvironmentPathLayout",
    "acp_skill_host_path",
]
