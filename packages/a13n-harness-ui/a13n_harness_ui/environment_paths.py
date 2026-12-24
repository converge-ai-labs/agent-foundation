"""Captured directory aliases and local ACP path translation."""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path, PurePath, PurePosixPath, PureWindowsPath
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from a13n_harness.environment import EnvironmentFileRef
    from a13n_harness.environment.mounts import EnvironmentSnapshot

from a13n_harness_ui.directory_aliases import local_root_aliases

BUILTIN_SKILLS_ROOT = Path(__file__).parent / "assets" / "builtin_skills"
BUILTIN_SKILLS_SOURCE_ID = "a13n-harness-ui:builtin-skills"
BUILTIN_COORDINATOR_SKILLS_ROOT = Path(__file__).parent / "assets" / "coordinator_skills"
BUILTIN_COORDINATOR_SKILLS_SOURCE_ID = "a13n-harness-ui:builtin-coordinator-skills"


PACKAGE_ROOTS = {"builtin-skills": BUILTIN_SKILLS_ROOT, "builtin-coordinator-skills": BUILTIN_COORDINATOR_SKILLS_ROOT}


def acp_skill_host_path(alias: str, path: str) -> str:
    """Translate only registered private packages for local ACP peers."""
    root = PACKAGE_ROOTS.get(alias)
    if root is None:
        return path
    root = root.resolve()
    target = (root / path.removeprefix("/")).resolve()
    if not target.is_relative_to(root):
        raise ValueError("Skill path escapes its package")
    return target.as_posix()


@dataclass(frozen=True, slots=True)
class EnvironmentPathLayout:
    """One ordered alias per source, independent of the provider's path style."""

    project_aliases: tuple[str, ...]
    user_skills: str
    device_aliases: tuple[str, ...] = ()
    content_plugin_skills: tuple[tuple[str, str, str], ...] = ()

    @classmethod
    def resolve(
        cls,
        *,
        project_roots: tuple[str, ...],
        user_skills_root: Path | None = None,
        content_plugins: tuple[tuple[str, str | None], ...] = (),
        device_aliases: tuple[str, ...] = (),
    ) -> EnvironmentPathLayout:
        skills_root = (user_skills_root or Path.home() / ".agents" / "skills").expanduser().resolve(strict=False)
        return cls(
            project_aliases=local_root_aliases(project_roots, reserved=device_aliases),
            device_aliases=device_aliases,
            user_skills=skills_root.as_posix(),
            content_plugin_skills=tuple(
                (plugin_id, f"content-plugin-{index}", Path(skills).as_posix())
                for index, (plugin_id, skills) in enumerate(content_plugins, start=1)
                if skills is not None
            ),
        )


class AcpLocalPaths:
    """Resolve native peer paths only within the captured Full Control view."""

    def __init__(self, snapshot: EnvironmentSnapshot):
        self._mounts = {mount.name: mount for mount in snapshot.mounts}
        self._primary = snapshot.default_mount
        self._roots: dict[str, PurePath] = {}
        for mount in snapshot.mounts:
            if package := PACKAGE_ROOTS.get(mount.name):
                self._roots[mount.name] = package.resolve()
            else:
                path_type = PureWindowsPath if mount.descriptor.path_style == "windows" else PurePosixPath
                self._roots[mount.name] = path_type(mount.descriptor.require_working_directory())

        self._roots = dict(sorted(self._roots.items(), key=lambda pair: len(pair[1].parts), reverse=True))

    def __call__(self, path: str | None, operation: Literal["read", "write", "terminal"]) -> EnvironmentFileRef:
        from a13n_harness.environment import EnvironmentAction, EnvironmentFileRef

        if path is None and operation == "terminal":
            alias = self._primary
            if alias is not None:
                path = self._mounts[alias].default_working_directory
        else:
            alias = None
            for name, root in self._roots.items():
                candidate = type(root)(path or "")
                if ".." in candidate.parts or not candidate.is_absolute() or not candidate.is_relative_to(root):
                    continue
                alias = name
                path = (
                    (PurePosixPath("/") / candidate.relative_to(root).as_posix()).as_posix()
                    if name in PACKAGE_ROOTS
                    else candidate.as_posix()
                )
                break
        if alias is None or path is None:
            raise ValueError("ACP requires an absolute path in a captured local directory")
        selected = self._mounts[alias]
        action = {
            "read": EnvironmentAction.FILE_READ_TEXT,
            "write": EnvironmentAction.FILE_WRITE_TEXT,
            "terminal": EnvironmentAction.PROCESS_START,
        }[operation]
        if action not in selected.permission_ceiling.operations:
            raise ValueError("The selected local directory does not permit this ACP operation")
        return EnvironmentFileRef(alias=alias, path=path)
