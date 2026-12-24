"""Translate between canonical Environment paths and EIP's slash-rooted wire format."""

import posixpath

from a13n_harness.environment._mount_path import operation_path, parse_mount_path


def from_eip_path(path: str, *, windows: bool) -> str:
    if not windows or path == "/":
        return path
    if not path.startswith("/"):
        raise ValueError("Expected an absolute EIP path")
    local = "//" + path[5:] if path[:5].upper() == "/UNC/" else path[1:]
    if parse_mount_path(local).flavor != "windows":
        raise ValueError("Expected an EIP drive or UNC share")
    return local


def to_eip_path(path: str, *, windows: bool, cwd: str | None = None) -> str:
    if not windows:
        return posixpath.join(cwd or "", path)
    absolute = operation_path(path, cwd, "windows")
    if absolute is None:
        raise ValueError("An absolute path or working directory is required")
    if absolute == "/":
        return absolute
    if absolute.startswith("//"):
        return "/UNC/" + absolute[2:] + ("/" if absolute.count("/") == 3 else "")
    return "/" + absolute
