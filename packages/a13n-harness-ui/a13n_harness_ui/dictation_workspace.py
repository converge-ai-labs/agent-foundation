"""Bounded workspace reference for one private dictation request."""

import json
import os
import stat
from codecs import getincrementaldecoder
from collections.abc import Generator
from contextlib import contextmanager
from pathlib import Path
from threading import BoundedSemaphore, Event

from a13n_harness.providers.environment.direct_local.protected_files import check_local_file_read
from anyio import to_thread

_CONTEXT_BUDGET = 7168
_GLOBAL_GUIDANCE_BYTES = 2048
_PROJECT_GUIDANCE_BYTES = 3072
_MAX_ENTRIES = 256
_MAX_NAMES = 64
_MAX_NAME_BYTES = 96
_CONTAINERS = frozenset({"packages", "apps", "crates", "modules"})
_NOISE = frozenset({"node_modules", "__pycache__", "dist", "build", "target", "out", "vendor", "venv"})
_FS_SLOTS = BoundedSemaphore(2)
_DIRECTORY_FDS = (
    os.scandir in os.supports_fd
    and os.open in os.supports_dir_fd
    and all(hasattr(os, name) for name in ("O_DIRECTORY", "O_NOFOLLOW", "O_NONBLOCK"))
)


def bounded_utf8(text: str, limit: int) -> str:
    # Slice characters first so an oversized input need not be encoded in full.
    return text[:limit].encode("utf-8", errors="replace")[:limit].decode("utf-8", errors="ignore").strip()


def _without_host_paths(text: str, roots: tuple[str, ...]) -> str:
    for path in sorted(set(roots), key=lambda path: (-len(path), path)):
        for spelling in (path, path.replace("\\", "/")):
            if len(spelling) > 3:
                text = text.replace(spelling, "[local path]")
    return text


@contextmanager
def _open_directory(path: str | Path, parent_fd: int | None = None) -> Generator[int]:
    fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=parent_fd)
    try:
        yield fd
    finally:
        os.close(fd)


def _guidance(root: Path, directory: int) -> str:
    path = root / "AGENTS.md"
    try:
        info = os.stat(path.name, dir_fd=directory, follow_symlinks=False)
        if not stat.S_ISREG(info.st_mode):
            return ""
        check_local_file_read(path)
        # The protection check is path-based; don't open via a retained directory
        # descriptor if the path no longer names the same inode.
        if not os.path.samestat(info, path.lstat()):
            return ""
        flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
        with os.fdopen(os.open(path.name, flags, dir_fd=directory), "rb") as stream:
            opened = os.fstat(stream.fileno())
            if not stat.S_ISREG(opened.st_mode) or not os.path.samestat(info, opened):
                return ""
            data = stream.read(_PROJECT_GUIDANCE_BYTES + 1)
        if b"\x00" in data:
            return ""
        decoder = getincrementaldecoder("utf-8")()
        return decoder.decode(data[:_PROJECT_GUIDANCE_BYTES], final=len(data) <= _PROJECT_GUIDANCE_BYTES).strip()
    except (OSError, UnicodeError, ValueError):
        return ""


def _directory_names(directory: int, stopped: Event) -> list[str]:
    names: list[str] = []
    containers: list[str] = []
    remaining = _MAX_ENTRIES

    def scan(location: int, prefix: str = "") -> None:
        nonlocal remaining
        with os.scandir(location) as items:
            while remaining and len(names) < _MAX_NAMES and not stopped.is_set():
                if (entry := next(items, None)) is None:
                    break
                remaining -= 1
                name = entry.name
                if name.startswith(".") or name.casefold() in _NOISE or not entry.is_dir(follow_symlinks=False):
                    continue
                relative = prefix + name
                if relative != bounded_utf8(relative, _MAX_NAME_BYTES) or any(ord(char) < 32 for char in relative):
                    continue
                names.append(relative)
                if not prefix and name in _CONTAINERS:
                    containers.append(name)

    scan(directory)
    for name in sorted(containers):
        if not remaining or len(names) >= _MAX_NAMES or stopped.is_set():
            break
        try:
            with _open_directory(name, directory) as child:
                scan(child, name + "/")
        except OSError:
            continue
    return sorted(names)


def _collect(root: Path, stopped: Event) -> tuple[list[str], str]:
    # The worker owns the slot; abandon_on_cancel releases only the caller.
    slots = _FS_SLOTS
    if stopped.is_set() or not slots.acquire(blocking=False):
        return [], ""
    try:
        with _open_directory(root) as directory:
            guidance = _guidance(root, directory) if not stopped.is_set() else ""
            names = _directory_names(directory, stopped) if not stopped.is_set() else []
            return names, guidance
    except (OSError, ValueError):
        return [], ""
    finally:
        slots.release()


async def local_workspace_reference(root: Path) -> tuple[list[str], str]:
    # Path-only traversal cannot anchor a read if a directory is replaced by
    # a symlink or junction between inspection and open.
    if not _DIRECTORY_FDS:
        return [], ""
    stopped = Event()
    try:
        return await to_thread.run_sync(_collect, root, stopped, abandon_on_cancel=True)
    finally:
        stopped.set()


def workspace_reference_json(
    *,
    project: str = "",
    root: str = "",
    directories: list[str] | None = None,
    global_guidance: str = "",
    project_guidance: str = "",
    host_paths: tuple[str, ...] = (),
) -> str:
    reference: dict[str, str | list[str]] = {}

    def dump() -> str:
        return json.dumps({"workspace_context": reference}, ensure_ascii=False, separators=(",", ":"))

    for key, raw, cap in (
        ("project", project, 256),
        ("root", root, _MAX_NAME_BYTES),
        ("global_guidance", global_guidance, _GLOBAL_GUIDANCE_BYTES),
        ("project_guidance", project_guidance, _PROJECT_GUIDANCE_BYTES),
    ):
        if not raw:
            continue
        # Keep enough lookahead to redact a host path across the excerpt boundary.
        lookahead = max((len(path) for path in host_paths), default=0)
        text = bounded_utf8(_without_host_paths(raw.lstrip()[: cap + lookahead], host_paths), cap)
        if not text:
            continue
        reference[key] = text
        # JSON escaping can expand the excerpt; preserve a clean character boundary.
        if len(dump().encode()) > _CONTEXT_BUDGET:
            lo, hi = 0, len(text)
            while lo < hi:
                mid = (lo + hi + 1) // 2
                reference[key] = text[:mid]
                if len(dump().encode()) <= _CONTEXT_BUDGET:
                    lo = mid
                else:
                    hi = mid - 1
            if lo:
                reference[key] = text[:lo].rstrip()
            else:
                del reference[key]

    if directories:
        selected: list[str] = []
        reference["directories"] = selected
        for name in directories:
            selected.append(name)
            if len(dump().encode()) > _CONTEXT_BUDGET:
                selected.pop()
        if not selected:
            del reference["directories"]
    return dump() if reference else ""
