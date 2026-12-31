"""Detach native semantic input at the App admission boundary."""

import re
from copy import deepcopy
from dataclasses import dataclass, replace

from a13n_harness.content import ContentItem, ContentMetadata
from a13n_harness.environment.models import EnvironmentAction
from a13n_harness.environment.providers import BoundEnvironment
from a13n_harness.input import RunInputValue, normalize_input
from pydantic_ai.messages import TextContent, UserContent

from a13n_harness_ui.configuration.models import InputConfiguration
from a13n_harness_ui.errors import RunCoordinationError
from a13n_harness_ui.thread_files import (
    MAX_ATTACHMENT_BYTES,
    MAX_ATTACHMENTS,
    MAX_INPUT_BYTES,
    AttachmentUpload,
    ThreadFiles,
)

_PREVIEW_CHARS = 400
_PREVIEW_CONTROLS = re.compile(r"[\x00-\x08\x0b-\x1f\x7f-\x9f]")
_PREVIEW_BLANK_LINES = re.compile(r"\n(?: *\n)+")


def _long_text_preview(text: str) -> str:
    cleaned = _PREVIEW_CONTROLS.sub("", text.replace("\r\n", "\n").replace("\r", "\n").replace("\t", " "))
    cleaned = _PREVIEW_BLANK_LINES.sub("\n\n", cleaned).strip()
    # Even with a low configured threshold, keep an excerpt rather than a copy.
    limit = min(_PREVIEW_CHARS, len(text) - 1)
    return cleaned if len(cleaned) <= limit else cleaned[: limit - 1].rstrip() + "…"


def detach_input(prompt: RunInputValue) -> RunInputValue:
    value = normalize_input(prompt).value
    if (
        value is None
        or (isinstance(value, str) and not value.strip())
        or (isinstance(value, tuple) and all(isinstance(part, str) and not part.strip() for part in value))
    ):
        raise RunCoordinationError("A root message must not be blank.", code="run_input_invalid")
    # BinaryContent and sequence containers are mutable native objects. An
    # accepted operation must not observe the caller's subsequent draft edits.
    return deepcopy(value)


@dataclass(frozen=True, slots=True)
class RootInputFiles:
    """One root Run's captured policy, shared by initial input and human steering."""

    files: ThreadFiles
    thread_id: str
    configuration: InputConfiguration
    view_enabled: bool

    async def prepare(
        self, prompt: RunInputValue, environment: BoundEnvironment, *, goal_path: str | None = None
    ) -> RunInputValue:
        prompt = detach_input(prompt)
        threshold = self.configuration.long_text_threshold_chars
        parts: list[UserContent | ContentItem] = [prompt] if isinstance(prompt, str) else list(prompt)
        candidates = [
            (index, text)
            for index, part in enumerate(parts)
            if (text := authored_text(part)) is not None and threshold is not None and len(text) > threshold
        ]
        if not candidates:
            return prompt
        mount = next((item for item in environment.snapshot.mounts if item.name == "thread-files"), None)
        required = {EnvironmentAction.FILE_READ_TEXT, EnvironmentAction.FILE_STAT}
        if not self.view_enabled or mount is None or not required <= mount.permission_ceiling.operations:
            return (
                *parts,
                TextContent(
                    "Long text was kept inline because this Run has no enabled file reader for the thread-files mount.",
                    metadata={
                        "source_id": "a13n-harness-ui.long-text-notice",
                        "harness_ui": {"long_text_skipped": True},
                    },
                ),
            )
        # Resolve through the entered Environment before retaining any input. This
        # also checks that a lazy Thread mount can actually be made ready.
        root = self.files.directory(self.thread_id).as_posix()
        await environment.resolve_files(root, alias="thread-files")
        encoded = [(index, text, text.encode("utf-8")) for index, text in candidates]
        attachments = _attachment_sizes(parts)
        if len(attachments) + len(encoded) > MAX_ATTACHMENTS:
            raise RunCoordinationError(
                "An input supports up to eight attachments, including long-text files.", code="run_input_invalid"
            )
        if any(len(data) > MAX_ATTACHMENT_BYTES for _, _, data in encoded):
            raise RunCoordinationError("Long-text input files must not exceed 10 MiB.", code="run_input_invalid")
        if sum(attachments.values()) + sum(len(data) for _, _, data in encoded) > MAX_INPUT_BYTES:
            raise RunCoordinationError(
                "An input supports up to 20 MiB of attachments, including long-text files.", code="run_input_invalid"
            )
        for index, text, data in encoded:
            attachment = await self.files.stage(
                self.thread_id, AttachmentUpload(f"input-text-{index + 1}.txt", data, "text/plain")
            )
            await self.files.retain(self.thread_id, attachment.attachment_id)
            relative_path = attachment.relative_path
            path = f"{root}/{relative_path}"
            reference = (
                f"The user's submitted text ({len(text)} characters) is saved in a retained input file.\n"
                f"File: {path}\n"
                "Alias: thread-files\n"
                "Read this file with view to understand the user's request before answering. "
                "Read further sections as needed; no part of the original text is included inline."
            )
            if goal_path is not None:
                reference = (
                    f"The user's submitted objective is in goal.md (rev 1).\nRead {goal_path} before continuing."
                )
            original = parts[index]
            metadata = (
                original.metadata.model_dump(mode="json")
                if isinstance(original, ContentItem)
                else deepcopy(original.metadata or {})
                if isinstance(original, TextContent)
                else {}
            )
            namespace = metadata.get("harness_ui")
            metadata["harness_ui"] = {
                **(namespace if isinstance(namespace, dict) else {}),
                "attachment": attachment.model_dump(),
                "mount": "thread-files",
                "path": relative_path,
                "long_text": True,
                "characters": len(text),
                **({"goal_reference": True} if goal_path is not None else {}),
            }
            metadata["preview"] = _long_text_preview(text)
            parts[index] = (
                ContentItem(reference, ContentMetadata.model_validate(metadata))
                if isinstance(original, ContentItem)
                else replace(original, content=reference, metadata=metadata)
                if isinstance(original, TextContent)
                else TextContent(reference, metadata=metadata)
            )
        return tuple(parts)


def authored_text(part: UserContent | ContentItem) -> str | None:
    if isinstance(part, ContentItem):
        namespace = (part.metadata.model_extra or {}).get("harness_ui")
        if (
            not part.metadata.display
            or "a13n.steering-source" in (part.metadata.model_extra or {})
            or (
                isinstance(namespace, dict)
                and (
                    "attachment" in namespace or namespace.get("long_text_skipped") or namespace.get("mcp_app_context")
                )
            )
        ):
            return None
        return authored_text(part.value)
    if isinstance(part, str):
        return part
    if not isinstance(part, TextContent):
        return None
    metadata = part.metadata or {}
    namespace = metadata.get("harness_ui")
    if metadata.get("display") is False or (
        isinstance(namespace, dict)
        and ("attachment" in namespace or namespace.get("long_text_skipped") or namespace.get("mcp_app_context"))
    ):
        return None
    return part.content


def _attachment_sizes(parts: list[UserContent | ContentItem]) -> dict[str, int]:
    attachments: dict[str, int] = {}
    for part in parts:
        if isinstance(part, ContentItem):
            namespace = (part.metadata.model_extra or {}).get("harness_ui")
        elif isinstance(part, TextContent):
            namespace = (part.metadata or {}).get("harness_ui")
        else:
            continue
        attachment = namespace.get("attachment") if isinstance(namespace, dict) else None
        if isinstance(attachment, dict):
            identifier, size = attachment.get("attachment_id"), attachment.get("size")
            if isinstance(identifier, str) and isinstance(size, int):
                attachments[identifier] = size
    return attachments
