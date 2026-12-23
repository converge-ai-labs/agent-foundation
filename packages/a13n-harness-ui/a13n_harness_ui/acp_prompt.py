"""Map ACP prompt blocks to ordered Harness UI composer parts without fetching URIs."""

from __future__ import annotations

import base64
import re
from collections.abc import Sequence

from a13n_harness.media_types import base64_encoded_bytes
from acp import RequestError, schema

from a13n_harness_ui.thread_files import (
    MAX_ATTACHMENT_BYTES,
    MAX_ATTACHMENTS,
    MAX_INPUT_BYTES,
    AttachmentUpload,
    ComposerAttachment,
)


def composer_parts(prompt: Sequence[object]) -> tuple[str | ComposerAttachment, ...]:
    parts: list[str | ComposerAttachment] = []
    count = size = 0
    for block in prompt:
        if isinstance(block, schema.TextContentBlock):
            parts.append(block.text)
            continue
        if isinstance(block, schema.ResourceContentBlock):
            parts.append(f"{block.name}: {block.uri}")
            continue
        if isinstance(block, schema.EmbeddedResourceContentBlock):
            resource = block.resource
            if isinstance(resource, schema.TextResourceContents):
                parts.append(f"{resource.uri}\n{resource.text}")
                continue
            data = resource.blob
            mime = resource.mime_type or "application/octet-stream"
            kind = "file"
        elif isinstance(block, schema.ImageContentBlock | schema.AudioContentBlock):
            data, mime, kind = block.data, block.mime_type, block.type
        else:
            raise RequestError.invalid_params({"message": "Unsupported prompt content block."})
        mime = mime.lower()
        if not re.fullmatch(r"[a-z0-9][a-z0-9!#$&^_.+-]*/[a-z0-9][a-z0-9!#$&^_.+-]*", mime) or (
            kind != "file" and not mime.startswith(f"{kind}/")
        ):
            raise RequestError.invalid_params({"message": "Invalid attachment MIME type."})
        count += 1
        if count > MAX_ATTACHMENTS or len(data) > base64_encoded_bytes(MAX_ATTACHMENT_BYTES):
            raise RequestError.invalid_params({"message": "Supply up to eight attachments of at most 10 MiB each."})
        try:
            decoded = base64.b64decode(data, validate=True)
        except ValueError as exc:
            raise RequestError.invalid_params({"message": "Invalid Base64 attachment."}) from exc
        size += len(decoded)
        if not decoded or len(decoded) > MAX_ATTACHMENT_BYTES or size > MAX_INPUT_BYTES:
            raise RequestError.invalid_params(
                {"message": "Supply nonempty attachments up to 10 MiB each and 20 MiB total."}
            )
        label = f"{kind}#{count}"
        parts.append(ComposerAttachment(AttachmentUpload(label, decoded, mime), label))
    if not count and not any(isinstance(part, str) and part.strip() for part in parts):
        raise RequestError.invalid_params({"message": "The prompt must not be blank."})
    return tuple(parts)
