"""Pure directory alias and retained default selection rules, safe to import at startup."""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from typing import Protocol

_HOST_ALIASES = frozenset(
    {
        "workspace",
        "thread-files",
        "configuration",
        "builtin-skills",
        "builtin-coordinator-skills",
        "user-skills",
    }
)
_INDEXED_HOST_ALIAS = re.compile(r"(?:workspace|content-plugin)-[0-9]+")
_LEGACY_LOCAL_ALIAS = re.compile(r"workspace-([1-9][0-9]?)")
_ALIAS_MAX_LENGTH = 63


class _DirectoryBinding(Protocol):
    @property
    def device_id(self) -> str: ...

    @property
    def alias(self) -> str: ...

    @property
    def working_directory(self) -> str: ...


def is_reserved_directory_alias(alias: str) -> bool:
    return alias in _HOST_ALIASES or _INDEXED_HOST_ALIAS.fullmatch(alias) is not None


def directory_name(path: str) -> str:
    """Return the directory's last component regardless of the Host's path style."""
    return _directory_segments(path)[-1]


def _directory_segments(path: str) -> list[str]:
    segments = [segment for segment in re.split(r"[/\\]+", path) if segment]
    if segments and re.fullmatch(r"[A-Za-z]:", segments[0]):
        segments.pop(0)
    return segments or ["root"]


def _alias_slug(value: str) -> str:
    slug = re.sub(r"[^a-z0-9._-]+", "-", value.lower())
    slug = re.sub(r"\.{2,}", ".", slug)
    return re.sub(r"-{2,}", "-", slug).strip("._-")


def _bound_alias(value: str, suffix: str = "") -> str:
    return value[: _ALIAS_MAX_LENGTH - len(suffix)].rstrip("._-") + suffix


def suggest_directory_alias(
    path: str,
    used: set[str],
    *,
    device_id: str | None = None,
    device_label: str = "",
    bindings: Sequence[_DirectoryBinding] = (),
) -> str:
    """Derive a leaf-first alias, adding context only to avoid a collision."""
    segments = _directory_segments(path)
    leaf = _bound_alias(_alias_slug(segments[-1]) or "dir")
    parent = _alias_slug(segments[-2]) if len(segments) > 1 else ""
    device = _alias_slug(device_label)

    def available(alias: str) -> bool:
        return alias not in used and not is_reserved_directory_alias(alias)

    if available(leaf):
        return leaf
    same_device = device_id is not None and any(
        binding.device_id == device_id
        and (
            binding.alias == leaf
            or _bound_alias(_alias_slug(directory_name(binding.working_directory)) or "dir") == leaf
        )
        for binding in bindings
    )
    parent_alias = f"{parent}-{leaf}" if parent else None
    device_alias = f"{device}-{leaf}" if device and device != leaf else None
    contexts = (parent_alias, device_alias) if same_device or device_id is None else (device_alias, parent_alias)
    combined = f"{device}-{parent}-{leaf}" if device and parent else None
    for contextual in (*contexts, combined):
        if contextual and available(alias := _bound_alias(contextual)):
            return alias

    stem = _bound_alias(leaf, "-dir") if is_reserved_directory_alias(leaf) or leaf == "content-plugin" else leaf
    if available(stem):
        return stem
    index = 2
    while not available(alias := _bound_alias(stem, f"-{index}")):
        index += 1
    return alias


def local_root_aliases(roots: Sequence[str], *, reserved: Iterable[str] = ()) -> tuple[str, ...]:
    """Derive readable local names without shadowing persisted Device aliases."""
    used = set(reserved)
    aliases = []
    for root in roots:
        alias = suggest_directory_alias(root, used)
        used.add(alias)
        aliases.append(alias)
    return tuple(aliases)


def local_root_index(aliases: Sequence[str], selection: str) -> int | None:
    if selection == "workspace":
        return 0 if aliases else None
    if match := _LEGACY_LOCAL_ALIAS.fullmatch(selection):
        index = int(match[1]) - 1
        return index if 1 <= index < len(aliases) else None
    return next((index for index, alias in enumerate(aliases) if alias == selection), None)


def resolve_default_environment(aliases: Sequence[str], default: str | None) -> str:
    """Translate a retained local default to its current mount alias."""
    if default is None:
        return aliases[0] if aliases else "thread-files"
    index = local_root_index(aliases, default)
    return default if index is None else aliases[index]


def default_local_root(
    roots: tuple[str, ...], default_environment: str | None, *, reserved: Iterable[str] = ()
) -> str | None:
    if not roots:
        return None
    if default_environment is None:
        return roots[0]
    index = local_root_index(local_root_aliases(roots, reserved=reserved), default_environment)
    return None if index is None else roots[index]
