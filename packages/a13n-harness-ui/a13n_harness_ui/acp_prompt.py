"""Map ACP prompt blocks to ordered Harness UI composer parts without fetching URIs."""

from __future__ import annotations

import base64
import json
import re
from collections.abc import Sequence
from pathlib import PurePosixPath
from urllib.parse import unquote, urlsplit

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
            metadata = block.model_dump(
                include={"name", "uri", "title", "description", "mime_type"}, by_alias=True, exclude_none=True
            )
            parts.append(f"Linked resource: {json.dumps(metadata, ensure_ascii=False)}")
            continue
        name = None
        if isinstance(block, schema.EmbeddedResourceContentBlock):
            resource = block.resource
            if isinstance(resource, schema.TextResourceContents):
                label = resource.uri + (f" ({resource.mime_type})" if resource.mime_type else "")
                parts.append(f"{label}\n{resource.text}")
                continue
            data = resource.blob
            try:
                name = PurePosixPath(unquote(urlsplit(resource.uri).path).replace("\\", "/")).name
            except ValueError:
                pass  # A non-URL resource identifier need not be a usable filename.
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
        parts.append(ComposerAttachment(AttachmentUpload(name or label, decoded, mime), label))
    if not count and not any(isinstance(part, str) and part.strip() for part in parts):
        raise RequestError.invalid_params({"message": "The prompt must not be blank."})
    return tuple(parts)
