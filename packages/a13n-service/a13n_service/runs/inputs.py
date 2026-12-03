"""Turning accepted message input into the content the model reads.

Each text the Service writes carries its source ID in `TextContent` metadata: an inbox entry ID for queued
messages, the successor Run ID for a resume's accompanying input, or `REMINDER_SOURCE` for the turn reminder. Assets
and URL content reach the model as `attachments` decides, once the run's environments are ready to take the files it
places. URL input is fetched here under the endpoint policy rather than by the model provider, so no provider ever
fetches an address the operator did not allow.
"""

import json
import posixpath
from collections.abc import Sequence
from dataclasses import dataclass
from urllib.parse import unquote, urlsplit

import httpx2
from a13n_harness.configuration import RunConfiguration
from a13n_harness.environment.providers import BoundEnvironment
from a13n_harness.media_types import text_charset
from a13n_harness.providers.endpoint_policy import EndpointPolicyError
from pydantic import JsonValue
from pydantic_ai.messages import TextContent, UserContent

from a13n_service.infra.errors import ServiceError
from a13n_service.infra.outbound import open_http
from a13n_service.resources.assets.service import get_asset, read_asset_content
from a13n_service.runs import attachments
from a13n_service.runs.attachments import Attached, Recipient
from a13n_service.runs.runtime import Runtime
from a13n_service.runs.schemas import AssetPart, EnvironmentMount, JsonPart, MessagePayload, TextPart, UrlPart
from a13n_service.runs.tables import InboxEntryRow
from a13n_service.tenancy.authorize import Principal

REMINDER_SOURCE = "a13n.service.reminder"


@dataclass(frozen=True, slots=True)
class Offered:
    """An input detached from storage. Its source ID is an inbox entry or the resuming Run itself."""

    id: str
    kind: str
    workspace_id: str
    input: dict[str, JsonValue]

    @classmethod
    def of(cls, entry: InboxEntryRow) -> "Offered":
        return cls(entry.id, entry.kind, entry.workspace_id, entry.input)


def _text(entry: Offered, text: str) -> TextContent:
    return TextContent(text, metadata={"source_id": entry.id})


# Answers that a later fetch may not repeat; any other status but 200 refuses the input.
_TRANSIENT_STATUSES = frozenset({408, 429, 500, 502, 503, 504})


async def _fetch(runtime: Runtime, url: str, *, field: str, configuration: RunConfiguration) -> tuple[str, bytes]:
    """The URL's `Content-Type` and content, fetched once. An address the policy refuses or a definitive answer
    fails the input at `field`; a network error or a transient answer is `unavailable`, so a later attempt fetches
    it again."""
    providers = runtime.settings.providers
    try:
        async with open_http(
            runtime.endpoint_policy.for_run(configuration),
            timeout=providers.operation_seconds,
            max_bytes=providers.response_bytes,
        ) as client:
            response = await client.get(url)
            if response.status_code in _TRANSIENT_STATUSES:
                raise _unreachable({"status": response.status_code})
            if response.status_code != 200:
                raise _unfetchable(field, "http_status", status=response.status_code)
            return response.headers.get("content-type", ""), await response.aread()
    except (httpx2.TimeoutException, httpx2.NetworkError) as error:
        raise _unreachable({"reason": type(error).__name__}) from None
    except EndpointPolicyError:
        raise _unfetchable(field, "endpoint_denied") from None
    except httpx2.HTTPError:
        raise _unfetchable(field, "unreadable") from None


def _unfetchable(field: str, reason: str, **details: JsonValue) -> ServiceError:
    return ServiceError(
        "invalid_argument", "URL input could not be fetched", {"field": field, "reason": reason, **details}
    )


def _unreachable(details: dict[str, JsonValue]) -> ServiceError:
    return ServiceError("unavailable", "URL input could not be fetched", {"dependency": "url", **details})


async def _asset(runtime: Runtime, principal: Principal, entry: Offered, asset_id: str, *, field: str) -> Attached:
    """The asset as its metadata describes it; its content is read with the run principal's access when needed."""
    asset = await get_asset(runtime.storage, principal, entry.workspace_id, asset_id)

    async def read() -> bytes:
        _, data = await read_asset_content(runtime.storage, runtime.objects, principal, entry.workspace_id, asset_id)
        return data

    return Attached(
        asset.name,
        asset.content_type,
        asset.size,
        field,
        entry.id,
        read,
        digest=asset.digest,
        identifier=asset.id,
    )


async def _url(runtime: Runtime, entry: Offered, url: str, *, field: str, configuration: RunConfiguration) -> Attached:
    """The URL's content, named by the last segment of its path."""
    content_type, data = await _fetch(runtime, url, field=field, configuration=configuration)

    async def read() -> bytes:
        return data

    return Attached(
        posixpath.basename(unquote(urlsplit(url).path)),
        content_type.partition(";")[0].strip().lower() or "application/octet-stream",
        len(data),
        field,
        entry.id,
        read,
        charset=text_charset(content_type),
        truncatable=True,
    )


async def _message(
    runtime: Runtime,
    principal: Principal,
    recipient: Recipient,
    environment: BoundEnvironment,
    entry: Offered,
    *,
    configuration: RunConfiguration,
) -> tuple[UserContent, ...]:
    parts: list[UserContent] = []
    for index, part in enumerate(MessagePayload.model_validate(entry.input).content):
        match part:
            case TextPart():
                parts.append(_text(entry, part.text))
            case JsonPart():
                parts.append(_text(entry, json.dumps(part.value, ensure_ascii=False)))
            case AssetPart():
                file = await _asset(runtime, principal, entry, part.asset_id, field=f"content.{index}.asset_id")
                parts.append(await attachments.attach(recipient, environment, file))
            case UrlPart():
                file = await _url(runtime, entry, part.url, field=f"content.{index}.url", configuration=configuration)
                parts.append(await attachments.attach(recipient, environment, file))
    return tuple(parts)


def _child_result(entry: Offered) -> tuple[UserContent, ...]:
    # The parent learns that a child run it spawned has ended; its details stay readable through the tools.
    return (_text(entry, "A delegated subagent run ended:\n" + json.dumps(entry.input, ensure_ascii=False)),)


def reminder(changes: Sequence[str]) -> TextContent | None:
    """The turn reminder: one hidden text that names what changed since the run whose history this run continues.
    The model reads the current state in each request, but not that its history no longer describes it."""
    if not changes:
        return None
    text = "\n".join(
        [
            "<system-reminder>",
            "Changed since the previous turn of this conversation:",
            *(f"- {change}" for change in changes),
            "</system-reminder>",
        ]
    )
    return TextContent(text, metadata={"source_id": REMINDER_SOURCE, "display": False})


def mount_changes(previous: Sequence[EnvironmentMount], current: Sequence[EnvironmentMount]) -> list[str]:
    """The mount changes the turn reminder names: a name that now mounts another environment, such as a new primary
    sandbox after an idle delete, or one no longer mounted."""
    environments = {mount.name: mount.environment_id for mount in current}
    return [
        f'The environment mount "{mount.name}" was removed.'
        if mount.name not in environments
        else f'The environment mount "{mount.name}" is now a different environment. '
        "Files and processes from earlier turns are not in it."
        for mount in previous
        if environments.get(mount.name) != mount.environment_id
    ]


async def content(
    runtime: Runtime,
    principal: Principal,
    recipient: Recipient,
    environment: BoundEnvironment,
    entry: Offered,
    *,
    configuration: RunConfiguration,
    steering: bool = False,
) -> tuple[UserContent, ...]:
    """The entry's model-visible content, its files placed in the run's primary `environment`. Assets are read with
    the run principal's access."""
    if entry.kind == "message":
        return await _message(runtime, principal, recipient, environment, entry, configuration=configuration)
    if entry.kind in {"browser_handback", "desktop_handback"}:
        from a13n_service.infra.db import short_session
        from a13n_service.runs.notices import require_notice

        async with short_session(runtime.storage) as session:
            stored = await session.get_one(InboxEntryRow, entry.id)
            await require_notice(session, runtime, stored)
        target = (
            "Browser " + str(entry.input["browser_id"])
            if entry.kind == "browser_handback"
            else 'desktop on mount "' + EnvironmentMount.model_validate(entry.input["mount"]).name + '"'
        )
        hint = (
            "Human control ended for " + target
            if entry.kind == "browser_handback"
            else "The takeover you registered for ended for "
            + target
            + ". Check current Computer admission; another takeover may already be active"
        )
        geometry = ""
        if entry.kind == "browser_handback" and isinstance(size := entry.input.get("display_size"), dict):
            geometry = f" Final desktop: {size['width']}x{size['height']} pixels."
        return (
            TextContent(
                hint
                + "."
                + geometry
                + " Observe afresh and make a new model decision before acting. No blocked action was replayed.",
                metadata={"source_id": entry.id, "display": False},
            ),
        )
    if entry.kind == "tool_result":
        hint = "A retained tool execution ended. Read its result with tool_execution_result: "
        payload = dict(entry.input)
        if payload.get("status") == "succeeded":
            payload["status"] = "finished"
        external_notice = payload.get("external_notice")
        return (
            TextContent(
                external_notice if isinstance(external_notice, str) else hint + json.dumps(payload, ensure_ascii=False),
                metadata={
                    "source_id": entry.id,
                    "notice_kind": "tool_execution.completion",
                    "execution_ids": [payload["execution_id"]],
                },
            ),
        )
    if entry.kind == "child_message":
        metadata = {"source_id": entry.id}
        if steering:
            metadata["a13n.steering-source"] = "child_message"
        return (
            TextContent(
                "Message from a delegated subagent (not a human reply):\n"
                + json.dumps(entry.input, ensure_ascii=False),
                metadata=metadata,
            ),
        )
    return _child_result(entry)
