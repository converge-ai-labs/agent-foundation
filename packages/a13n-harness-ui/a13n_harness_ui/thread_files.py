"""App-owned Thread scratch and retained inputs, independent of presentation."""

from __future__ import annotations

import json
import logging
import mimetypes
import os
import re
import shutil
import stat
import time
from collections.abc import AsyncGenerator, Iterator, Sequence
from contextlib import asynccontextmanager, contextmanager
from dataclasses import dataclass
from hashlib import sha256
from pathlib import Path
from typing import BinaryIO
from uuid import uuid4

from anyio import CancelScope, WouldBlock, to_thread
from pydantic import BaseModel, ConfigDict, Field

from a13n_harness_ui.file_context import CapturedSource
from a13n_harness_ui.local_lock import local_lock

logger = logging.getLogger(__name__)
MAX_ATTACHMENT_BYTES = 10 * 1024 * 1024
MAX_INPUT_BYTES = 20 * 1024 * 1024
MAX_ATTACHMENTS = 8
_SAFE_ID = re.compile(r"[A-Za-z0-9_-]{1,100}\Z")
_SAFE_EXTENSION = re.compile(r"\.[a-z0-9]{1,10}\Z")


def attachment_media_type(name: str, declared: str | None = None) -> str:
    """Infer a canonical type for attachments with no specific MIME declaration."""
    from a13n_harness.image_formats import raster_mime_for_extension
    from a13n_harness.media_types import audio_mime_for_extension, normalize_audio_media_type

    if declared is not None and declared.startswith("image/"):
        return declared
    extension = Path(name).suffix
    if raster_type := raster_mime_for_extension(extension):
        return raster_type
    if declared and declared.partition(";")[0].strip().casefold() != "application/octet-stream":
        return normalize_audio_media_type(declared)
    return (
        audio_mime_for_extension(extension) or declared or mimetypes.guess_type(name)[0] or "application/octet-stream"
    )


def _storage_name(name: str, media_type: str) -> str:
    from a13n_harness.media_types import normalize_audio_media_type

    if normalize_audio_media_type(media_type) == "audio/webm":
        return "content.weba"
    suffix = Path(name).suffix.lower()
    if not _SAFE_EXTENSION.fullmatch(suffix) and media_type != "application/octet-stream":
        suffix = (mimetypes.guess_extension(media_type, strict=False) or "").lower()
    if suffix == ".jpe":
        suffix = ".jpg"
    return f"content{suffix}" if _SAFE_EXTENSION.fullmatch(suffix) else "content"


class ThreadAttachment(BaseModel):
    """A Thread-scoped handle; paths are resolved by the App, never by clients."""

    # Metadata is immutable on disk; tolerate additive display fields on read.
    model_config = ConfigDict(frozen=True, extra="ignore")
    attachment_id: str
    name: str
    media_type: str
    size: int
    storage_name: str = Field(default="content", pattern=r"^content(?:\.[a-z0-9]{1,10})?$")
    source: CapturedSource | None = None

    @property
    def relative_path(self) -> str:
        return f"attachments/{self.attachment_id}/{self.storage_name}"


class InputAttachmentReference(BaseModel):
    """An ordered input reference to a file staged in the same Thread."""

    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)
    attachment_id: str = Field(min_length=1, max_length=100)


@dataclass(frozen=True, slots=True)
class AttachmentUpload:
    name: str
    data: bytes
    media_type: str | None = None
    source: CapturedSource | None = None


def composer_attachment_label(label: str, name: str | None = None) -> str:
    """Format a compact file label consistently before and after admission."""
    if not label.startswith("file#") or not name:
        return label
    # Match retained attachment names; never expose a supplied parent path or
    # allow a filename to introduce terminal controls or extra composer lines.
    name = Path(name.replace("\\", "/")).name
    name = "".join(char for char in name if char.isprintable())[:160]
    if len(name) > 44:
        name = name[:27] + "…" + name[-16:]
    return f"{label}: {name}" if name else label


@dataclass(frozen=True, slots=True)
class ComposerAttachment:
    """An ordered draft attachment, resolved by the App before Harness admission."""

    upload: AttachmentUpload
    label: str


@dataclass(frozen=True, slots=True)
class ComposerAttachmentReference:
    """An ordered reference to bytes already staged in this Thread."""

    attachment_id: str
    label: str | None = None


@dataclass(frozen=True, slots=True)
class ComposerInput:
    """Ordered authored content; editor tokens never cross this boundary."""

    parts: tuple[str | ComposerAttachment | ComposerAttachmentReference, ...]
    source_id: str | None = None

    @property
    def text(self) -> str:
        return "".join(part for part in self.parts if isinstance(part, str))

    @property
    def attachments(self) -> tuple[AttachmentUpload, ...]:
        return tuple(part.upload for part in self.parts if isinstance(part, ComposerAttachment))

    @property
    def attachment_ids(self) -> tuple[str, ...]:
        return tuple(part.attachment_id for part in self.parts if isinstance(part, ComposerAttachmentReference))

    @property
    def display_text(self) -> str:
        return "".join(
            part
            if isinstance(part, str)
            else f"[{composer_attachment_label(part.label, part.upload.name)}]"
            if isinstance(part, ComposerAttachment)
            else f"[{part.label or 'attachment'}]"
            for part in self.parts
        )


@contextmanager
def _directory(root: Path, parts: tuple[str, ...], *, create: bool = False) -> Iterator[tuple[Path, int | None]]:
    """Anchor POSIX access to directory descriptors, never re-resolved symlinks.

    Windows only offers Full Control, not the local sandbox security boundary.
    Its fallback still rejects explicit symlinks and directory junctions.
    """
    path = root
    if create:
        root.mkdir(parents=True, exist_ok=True)
    descriptor: int | None = None
    try:
        if os.name == "posix":
            flags = os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW
            descriptor = os.open(root, flags)
            for part in parts:
                if create:
                    try:
                        os.mkdir(part, dir_fd=descriptor)
                    except FileExistsError:
                        pass
                child = os.open(part, flags, dir_fd=descriptor)
                os.close(descriptor)
                descriptor = child
                path /= part
        else:
            for part in ("", *parts):
                path /= part
                if path.is_symlink() or path.is_junction():
                    raise ValueError("Attachment paths must not be symbolic links or junctions.")
                if create:
                    path.mkdir(exist_ok=True)
                if not path.is_dir():
                    raise FileNotFoundError(path)
        yield path, descriptor
    except OSError as exc:
        import errno

        if exc.errno in {errno.ELOOP, errno.ENOTDIR}:
            raise ValueError("Attachment paths must be directories, not symbolic links.") from exc
        raise
    finally:
        if descriptor is not None:
            os.close(descriptor)


@contextmanager
def _open_file(directory: tuple[Path, int | None], name: str) -> Iterator[BinaryIO]:
    from a13n_harness.providers.environment.direct_local.protected_files import check_local_file_read

    path, descriptor = directory
    check_local_file_read(path / name)
    if descriptor is None:
        target = path / name
        if target.is_symlink() or not target.is_file():
            raise ValueError("Attachment files must be regular files, not symbolic links.")
        with target.open("rb") as stream:
            yield stream
        return
    try:
        fd = os.open(name, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK, dir_fd=descriptor)
    except OSError as exc:
        import errno

        if exc.errno == errno.ELOOP:
            raise ValueError("Attachment files must not be symbolic links.") from exc
        raise
    with os.fdopen(fd, "rb") as stream:
        if not stat.S_ISREG(os.fstat(stream.fileno()).st_mode):
            raise ValueError("Attachment files must be regular files.")
        yield stream


def _read_file(directory: tuple[Path, int | None], name: str, limit: int) -> bytes:
    with _open_file(directory, name) as stream:
        return stream.read(limit)


def read_retained_attachment(directory: Path, attachment: ThreadAttachment, *, max_bytes: int) -> bytes | None:
    """Read only bounded bytes in this Thread's retained attachments directory."""
    if not _SAFE_ID.fullmatch(attachment.attachment_id) or not 0 < attachment.size <= min(
        max_bytes, MAX_ATTACHMENT_BYTES
    ):
        return None
    try:
        with _directory(directory, ("attachments", attachment.attachment_id)) as target:
            with _open_file(target, attachment.storage_name) as stream:
                if os.fstat(stream.fileno()).st_size != attachment.size:
                    return None
                data = stream.read(attachment.size + 1)
    except (OSError, ValueError):
        return None
    return data if len(data) == attachment.size else None


def _copy_file(source: str, destination: str) -> str:
    from a13n_harness.providers.environment.direct_local.protected_files import check_local_file_read

    check_local_file_read(Path(source))
    return shutil.copy2(source, destination)


def _write_file(directory: tuple[Path, int | None], name: str, data: bytes) -> None:
    path, descriptor = directory
    if descriptor is None:
        with (path / name).open("xb") as stream:
            stream.write(data)
    else:
        fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600, dir_fd=descriptor)
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)


class ThreadFiles:
    """Serialize local file operations and expire idle scratch by modification time."""

    def __init__(
        self,
        root: Path,
        *,
        namespace: str = "threads",
        retention_seconds: float = 3 * 86400,
    ) -> None:
        self.root = root / namespace
        self._retention = retention_seconds

    def directory(self, thread_id: str) -> Path:
        if not _SAFE_ID.fullmatch(thread_id):
            raise ValueError("Invalid Thread identifier.")
        return self.root / thread_id

    def _touch(self, thread_id: str) -> Path:
        directory = self.directory(thread_id)
        with _directory(directory, ("tmp",), create=True) as (scratch, descriptor):
            os.utime(descriptor if descriptor is not None else scratch, None)
        return directory

    async def touch(self, thread_id: str) -> Path:
        async with local_lock(self.root, thread_id):
            return await to_thread.run_sync(self._touch, thread_id)

    async def project_goal(self, thread_id: str, goal_id: str, revision: int, objective: str) -> str:
        """Write a Thread-local, revision-addressed projection of checkpoint-owned text."""
        if not _SAFE_ID.fullmatch(goal_id) or revision < 1:
            raise ValueError("Invalid Goal projection identity.")
        content = objective.encode("utf-8")
        # Competing checkpoint CASes may write different text for the same revision.
        parts = ("goal", goal_id, str(revision), sha256(content).hexdigest())

        def write() -> None:
            with _directory(self.directory(thread_id), parts, create=True) as directory:
                path, fd = directory
                temporary = f"goal-{uuid4().hex}.tmp"
                _write_file(directory, temporary, content)
                try:
                    if fd is None:
                        os.replace(path / temporary, path / "goal.md")
                    else:
                        os.chmod(temporary, 0o400, dir_fd=fd, follow_symlinks=False)
                        os.replace(temporary, "goal.md", src_dir_fd=fd, dst_dir_fd=fd)
                finally:
                    try:
                        os.unlink(path / temporary if fd is None else temporary, dir_fd=fd)
                    except FileNotFoundError:
                        pass

        async with local_lock(self.root, thread_id):
            await to_thread.run_sync(write)
        return "/".join((*parts, "goal.md"))

    @asynccontextmanager
    async def fork(
        self, source_id: str, destination_id: str, *, attachments: set[str] | None = None
    ) -> AsyncGenerator[None]:
        """Copy owned files before publishing the destination Thread.

        Keep scratch protected from pruning. Preserve symlinks as links rather
        than following them into project directories or other external files.
        """
        if source_id == destination_id:
            raise ValueError("Fork source and destination must be different Threads.")
        first, second = sorted((source_id, destination_id))
        async with local_lock(self.root, first), local_lock(self.root, second):
            source = await to_thread.run_sync(self._touch, source_id)
            destination = self.directory(destination_id)
            await to_thread.run_sync(lambda: destination.mkdir())
            try:
                if attachments is None:
                    await to_thread.run_sync(
                        lambda: shutil.copytree(
                            source, destination, symlinks=True, dirs_exist_ok=True, copy_function=_copy_file
                        )
                    )
                else:
                    for attachment_id in attachments:
                        attachment, data = await to_thread.run_sync(self._read, source_id, attachment_id)
                        await to_thread.run_sync(self._stage, destination, attachment, data)
                        await to_thread.run_sync(self._retain, destination_id, attachment_id)
                await to_thread.run_sync(self._touch, destination_id)
                yield
            except BaseException:
                with CancelScope(shield=True):
                    await to_thread.run_sync(lambda: shutil.rmtree(destination))
                raise

    async def copy_attachments_from(
        self,
        source: ThreadFiles,
        source_id: str,
        destination_id: str,
        attachment_ids: Sequence[str],
    ) -> None:
        """Idempotently copy staged attachment handles from another namespace without deleting source."""
        distinct = tuple(dict.fromkeys(attachment_ids))
        if not distinct:
            return
        for attachment_id in distinct:
            attachment, data = await source.read(source_id, attachment_id)
            async with local_lock(self.root, destination_id):
                directory = await to_thread.run_sync(self._touch, destination_id)
                await to_thread.run_sync(self._copy_staged_attachment, destination_id, directory, attachment, data)

    def _copy_staged_attachment(
        self, destination_id: str, directory: Path, attachment: ThreadAttachment, data: bytes
    ) -> None:
        try:
            with self._open_attachment(destination_id, attachment.attachment_id):
                return
        except ValueError:
            pass
        staging = f"copy-{uuid4().hex}"
        with _directory(directory, ("tmp", "uploads"), create=True) as (parent, descriptor):
            try:
                self._stage(directory, attachment, data, staging_name=staging)
                name = attachment.attachment_id
                target = parent / name
                try:
                    existing = os.lstat(name, dir_fd=descriptor) if descriptor is not None else os.lstat(target)
                except FileNotFoundError:
                    existing = None
                if existing is not None:
                    if stat.S_ISLNK(existing.st_mode):
                        raise ValueError("Refusing to follow symbolic links in thread storage.")
                    if stat.S_ISDIR(existing.st_mode):
                        shutil.rmtree(target)
                    elif descriptor is not None:
                        os.unlink(name, dir_fd=descriptor)
                    else:
                        os.unlink(target)
                if descriptor is None:
                    os.replace(parent / staging, target)
                else:
                    os.replace(staging, name, src_dir_fd=descriptor, dst_dir_fd=descriptor)
            finally:
                if (parent / staging).exists():
                    shutil.rmtree(parent / staging)

    async def stage(self, thread_id: str, upload: AttachmentUpload) -> ThreadAttachment:
        if len(upload.data) > MAX_ATTACHMENT_BYTES:
            raise ValueError("Attachments must not exceed 10 MiB.")
        name = Path(upload.name.replace("\\", "/")).name
        name = "".join(c for c in name if c.isprintable())[:160]
        if name in {"", ".", ".."}:
            raise ValueError("An attachment needs a file name.")
        media_type = attachment_media_type(name, upload.media_type)
        if media_type.startswith("image/"):
            # Shared validation also applies to non-terminal callers.
            from a13n_harness_ui.input_images import image_bytes

            image = await to_thread.run_sync(image_bytes, name, upload.data, media_type)
            assert image.media_type is not None
            media_type = image.media_type
        attachment = ThreadAttachment(
            attachment_id=f"attachment-{uuid4().hex}",
            name=name,
            media_type=media_type,
            size=len(upload.data),
            storage_name=_storage_name(name, media_type),
            source=upload.source,
        )
        async with local_lock(self.root, thread_id):
            directory = await to_thread.run_sync(self._touch, thread_id)
            await to_thread.run_sync(self._stage, directory, attachment, upload.data)
        return attachment

    @staticmethod
    def _stage(directory: Path, attachment: ThreadAttachment, data: bytes, *, staging_name: str | None = None) -> None:
        with _directory(directory, ("tmp", "uploads", staging_name or attachment.attachment_id), create=True) as target:
            _write_file(target, attachment.storage_name, data)
            # Only omit absent top-level metadata, not required nullable fields
            # inside captured provenance (for example an unborn Git HEAD).
            absent = set()
            if attachment.source is None:
                absent.add("source")
            if attachment.storage_name == "content":
                absent.add("storage_name")
            metadata = attachment.model_dump_json(exclude=absent)
            _write_file(target, "metadata.json", metadata.encode("utf-8"))

    @contextmanager
    def _open_attachment(
        self, thread_id: str, attachment_id: str, *, retained_only: bool = False
    ) -> Iterator[tuple[ThreadAttachment, BinaryIO]]:
        if not _SAFE_ID.fullmatch(attachment_id):
            raise ValueError("Invalid attachment identifier.")
        retained = ("attachments",)
        # A different App can move the staged directory after the first check.
        parents = (retained,) if retained_only else (retained, ("tmp", "uploads"), retained)
        for parent in parents:
            try:
                with _directory(self.directory(thread_id), (*parent, attachment_id)) as directory:
                    metadata = json.loads(_read_file(directory, "metadata.json", 65536))
                    # Retired comment captures keep their independent bytes as ordinary files.
                    source = metadata.get("source") if isinstance(metadata, dict) else None
                    if isinstance(source, dict) and source.get("kind") == "comment_reference":
                        metadata["source"] = None
                    attachment = ThreadAttachment.model_validate(metadata)
                    with _open_file(directory, attachment.storage_name) as stream:
                        size = os.fstat(stream.fileno()).st_size
                        if (
                            attachment.attachment_id != attachment_id
                            or size != attachment.size
                            or size > MAX_ATTACHMENT_BYTES
                        ):
                            raise ValueError("Attachment content has changed or exceeds the size limit.")
                        yield attachment, stream
                    return
            except FileNotFoundError:
                continue
        raise ValueError("Attachment is missing or its unsubmitted draft has expired.")

    def _read(self, thread_id: str, attachment_id: str) -> tuple[ThreadAttachment, bytes]:
        with self._open_attachment(thread_id, attachment_id) as (attachment, stream):
            data = stream.read(MAX_ATTACHMENT_BYTES + 1)
            if len(data) != attachment.size or len(data) > MAX_ATTACHMENT_BYTES:
                raise ValueError("Attachment content has changed or exceeds the size limit.")
            return attachment, data

    async def validate_attachments(self, thread_id: str, attachment_ids: tuple[str, ...]) -> None:
        """Validate live selections without rereading payload bytes on each edit."""
        if not attachment_ids:
            return
        async with local_lock(self.root, thread_id):
            await to_thread.run_sync(self._touch, thread_id)
            await to_thread.run_sync(self._validate_attachments, thread_id, attachment_ids)

    def _validate_attachments(self, thread_id: str, attachment_ids: tuple[str, ...]) -> None:
        sizes: dict[str, int] = {}
        for identity in dict.fromkeys(attachment_ids):
            with self._open_attachment(thread_id, identity) as (attachment, _):
                sizes[identity] = attachment.size
        # Repeated references still count toward the admitted input limit.
        if sum(sizes[identity] for identity in attachment_ids) > MAX_INPUT_BYTES:
            raise ValueError("An input supports up to 20 MiB of attachments.")

    async def read(self, thread_id: str, attachment_id: str) -> tuple[ThreadAttachment, bytes]:
        async with local_lock(self.root, thread_id):
            await to_thread.run_sync(self._touch, thread_id)
            return await to_thread.run_sync(self._read, thread_id, attachment_id)

    async def retain(self, thread_id: str, attachment_id: str) -> tuple[ThreadAttachment, bytes]:
        async with local_lock(self.root, thread_id):
            await to_thread.run_sync(self._touch, thread_id)
            return await to_thread.run_sync(self._retain, thread_id, attachment_id)

    def _retain(self, thread_id: str, attachment_id: str) -> tuple[ThreadAttachment, bytes]:
        result = self._read(thread_id, attachment_id)
        root = self.directory(thread_id)
        with _directory(root, ("attachments",), create=True) as (destination, destination_fd):
            if destination_fd is None:
                present = (destination / attachment_id).exists()
            else:
                try:
                    os.stat(attachment_id, dir_fd=destination_fd, follow_symlinks=False)
                    present = True
                except FileNotFoundError:
                    present = False
            if not present:
                try:
                    with _directory(root, ("tmp", "uploads")) as (source, source_fd):
                        if source_fd is None:
                            (source / attachment_id).rename(destination / attachment_id)
                        else:
                            os.rename(attachment_id, attachment_id, src_dir_fd=source_fd, dst_dir_fd=destination_fd)
                except (FileNotFoundError, FileExistsError):
                    # A competing retain is already complete if its destination validates.
                    with self._open_attachment(thread_id, attachment_id, retained_only=True):
                        pass
        return result

    async def prune(self, *, retained: frozenset[str] = frozenset()) -> tuple[str, ...]:
        """Collect idle scratch without waiting for active file operations."""
        try:
            directories = await to_thread.run_sync(self._directories)
        except OSError:
            logger.warning("Could not list Thread scratch directories", exc_info=True)
            return ()
        removed: list[str] = []
        cutoff = time.time() - self._retention
        for thread_id in directories:
            if thread_id in retained or not _SAFE_ID.fullmatch(thread_id):
                continue
            lock = local_lock(self.root, thread_id)
            try:
                lock.acquire_nowait()
            except WouldBlock:
                continue
            try:
                if await to_thread.run_sync(self._prune_scratch, thread_id, cutoff):
                    removed.append(thread_id)
            except (FileNotFoundError, ValueError):
                continue
            except OSError:
                logger.warning("Could not prune Thread scratch: %s", thread_id, exc_info=True)
            finally:
                lock.release()
        return tuple(removed)

    def _directories(self) -> tuple[str, ...]:
        try:
            with _directory(self.root, ()) as (root, descriptor):
                return tuple(os.listdir(descriptor if descriptor is not None else root))
        except (FileNotFoundError, ValueError):
            return ()

    def _prune_scratch(self, thread_id: str, cutoff: float) -> bool:
        directory = self.directory(thread_id)
        with _directory(self.root, (thread_id,)) as (_, parent_fd):
            with _directory(directory, ("tmp",)) as (scratch, descriptor):
                if not _idle_scratch(scratch, descriptor, cutoff):
                    return False
            if parent_fd is None:
                shutil.rmtree(scratch)
            else:
                shutil.rmtree("tmp", dir_fd=parent_fd)
            return True

    async def remove(self, thread_id: str) -> bool:
        """Report whether the deleted Thread's private file tree is now absent."""
        async with local_lock(self.root, thread_id):
            return await to_thread.run_sync(self._remove, thread_id)

    def _remove(self, thread_id: str) -> bool:
        directory = self.directory(thread_id)
        try:
            with _directory(self.root, ()) as (_, fd):
                if fd is not None:
                    mode = os.stat(thread_id, dir_fd=fd, follow_symlinks=False).st_mode
                    if stat.S_ISDIR(mode):
                        shutil.rmtree(thread_id, dir_fd=fd)
                    else:
                        os.unlink(thread_id, dir_fd=fd)
                elif directory.is_junction():
                    directory.rmdir()
                elif stat.S_ISDIR(directory.lstat().st_mode):
                    shutil.rmtree(directory)
                else:
                    directory.unlink()
        except FileNotFoundError:
            return True
        except (OSError, ValueError):
            logger.warning("Could not remove deleted Thread files: %s", thread_id, exc_info=True)
            return False
        return True


def _idle_scratch(scratch: Path, descriptor: int | None, cutoff: float) -> bool:
    if (os.fstat(descriptor) if descriptor is not None else scratch.stat()).st_mtime >= cutoff:
        return False

    def fail(exc: OSError) -> None:
        raise exc

    # Tools using the mount directly can update nested files without touching tmp/.
    for root, directories, files in scratch.walk(on_error=fail):
        directories[:] = [name for name in directories if not (root / name).is_junction()]
        for name in (*directories, *files):
            try:
                if (root / name).lstat().st_mtime >= cutoff:
                    return False
            except FileNotFoundError:
                continue
    return (os.fstat(descriptor) if descriptor is not None else scratch.stat()).st_mtime < cutoff
