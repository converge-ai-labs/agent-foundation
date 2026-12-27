"""Target-local absolute paths and operation operands."""

from __future__ import annotations

import posixpath
import re
from dataclasses import dataclass
from pathlib import PureWindowsPath
from typing import Literal

_DRIVE_PATH = re.compile(r"^(?P<drive>[A-Za-z]):/(?P<tail>.*)$")


@dataclass(frozen=True, slots=True)
class ParsedMountPath:
    """A canonical absolute directory or file name."""

    flavor: Literal["posix", "windows"]
    anchor: tuple[str, ...]
    segments: tuple[str, ...]

    @property
    def comparison_key(self) -> tuple[str, ...]:
        values = (*self.anchor, *self.segments)
        if self.flavor == "windows":
            return tuple(value.casefold() for value in values)
        return values

    def suffix_below(self, root: ParsedMountPath) -> tuple[str, ...] | None:
        if self.flavor != root.flavor:
            return None
        own_key = self.comparison_key
        root_key = root.comparison_key
        if own_key[: len(root_key)] != root_key:
            return None
        return self.segments[len(root.segments) :]


def parse_mount_path(value: str) -> ParsedMountPath:
    """Parse one canonical absolute POSIX, drive, or UNC path."""

    if not isinstance(value, str) or not value or "\x00" in value:
        raise ValueError("path must be a canonical absolute path")

    drive_match = _DRIVE_PATH.fullmatch(value)
    if drive_match is not None:
        if "\\" in value:
            raise ValueError("Windows path must use forward slashes")
        drive = drive_match.group("drive")
        tail = drive_match.group("tail")
        segments = _parse_segments(tail, allow_empty=True)
        return ParsedMountPath(
            flavor="windows",
            anchor=(f"{drive}:",),
            segments=segments,
        )

    if value.startswith("//"):
        if "\\" in value:
            raise ValueError("Windows path must use forward slashes")
        body = value[2:]
        if body.endswith("/"):
            body = body[:-1]
        components = _parse_segments(body, allow_empty=False)
        if len(components) < 2:
            raise ValueError("UNC path must include a server and share")
        canonical_root = len(components) == 2 and value.endswith("/")
        if value.endswith("/") and not canonical_root:
            raise ValueError("path must not have a trailing separator")
        return ParsedMountPath(
            flavor="windows",
            anchor=("//", components[0], components[1]),
            segments=components[2:],
        )

    if value.startswith("/"):
        if value == "/":
            return ParsedMountPath(flavor="posix", anchor=("/",), segments=())
        if value.endswith("/"):
            raise ValueError("path must not have a trailing separator")
        return ParsedMountPath(
            flavor="posix",
            anchor=("/",),
            segments=_parse_segments(value[1:], allow_empty=False),
        )

    raise ValueError("path must be an absolute POSIX, drive, or UNC path")


def is_path_within(candidate: str, root: str) -> bool:
    try:
        return parse_mount_path(candidate).suffix_below(parse_mount_path(root)) is not None
    except ValueError:
        return False


def validate_working_directory(value: str | None) -> None:
    if value is not None:
        parse_mount_path(value)


def normalize_operation_path(value: str, *, windows: bool = False, preserve_parent_segments: bool = False) -> str:
    """Validate operation spelling before the selected provider sees it."""
    if not isinstance(value, str) or not value or "\x00" in value:
        raise ValueError("Use a non-empty path without NUL characters.")
    if windows:
        value = value.replace("\\", "/")
        if value.startswith(("///", "//?/", "//./")) or re.match(r"^[A-Za-z]:(?!/)", value):
            raise ValueError("Use a Windows drive or UNC path.")
    elif value.startswith("//"):
        value = "/" + value.lstrip("/")
    if preserve_parent_segments:
        if windows and value.startswith("/") and not PureWindowsPath(value).is_absolute():
            raise ValueError("A Windows absolute path needs a drive or UNC share.")
        # Preserve parent traversal and terminal directory references for native resolution.
        if ".." in value.split("/") or value.endswith(("/", "/.")):
            return value
    if ".." in value.split("/"):
        raise ValueError("Parent traversal (..) is not supported; supply an absolute path.")
    normalized = posixpath.normpath(value)
    if windows:
        if _DRIVE_PATH.fullmatch(value) and len(normalized) == 2:
            normalized += "/"
        if normalized.startswith("//"):
            parse_mount_path(normalized)
        elif normalized.startswith("/") and value != "/":
            raise ValueError("A Windows absolute path needs a drive or UNC share.")
    return normalized


def deferred_relative_path(value: str, style: Literal["posix", "windows"] | None) -> str | None:
    """Compare offsets before the mount reveals its directory or path style."""
    if style is None and isinstance(value, str):
        value = value.replace("\\", "/")
    path = normalize_operation_path(value, windows=style == "windows")
    if path.startswith("/") or (style != "posix" and re.match(r"^[A-Za-z]:", path)):
        return None
    return "" if path == "." else path


def operation_path(
    path: str, cwd: str | None, style: Literal["posix", "windows"] | None, *, preserve_parent_segments: bool = False
) -> str | None:
    if style is None:
        deferred_relative_path(path, style)
        return None
    path = normalize_operation_path(path, windows=style == "windows", preserve_parent_segments=preserve_parent_segments)
    if path.startswith("/") or (style == "windows" and _DRIVE_PATH.fullmatch(path)):
        return path
    if cwd is None or (path == "." and not preserve_parent_segments):
        return cwd
    return posixpath.join(cwd, path)


def operation_path_parent(path: str) -> str:
    """Keep the anchor separator when taking the parent of a Windows path."""
    drive = re.match(r"^[A-Za-z]:/", path)
    unc = re.match(r"^//[^/]+/[^/]+(?:/|$)", path, re.IGNORECASE)
    anchor = drive or unc
    if anchor is not None and "/" not in path[anchor.end() :]:
        return anchor.group().rstrip("/") + "/"
    return posixpath.dirname(path)


def _parse_segments(value: str, *, allow_empty: bool) -> tuple[str, ...]:
    if not value:
        if allow_empty:
            return ()
        raise ValueError("path must contain path segments")
    segments = tuple(value.split("/"))
    if any(not segment or segment in {".", ".."} for segment in segments):
        raise ValueError("path must be canonical")
    return segments
