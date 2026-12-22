"""Owner editing of one MCP connection without reading literal credentials back."""

from __future__ import annotations

import hashlib
import json
from pathlib import Path
from typing import Literal

import yaml
from a13n_harness.tools.prefix import ToolPrefix
from pydantic import Field, StrictBool
from pydantic_ai.messages import Authority

from a13n_harness_ui.errors import ConfigurationError

from .mcp_tools import _server_document
from .models import (
    EnvironmentVariableSource,
    LoadedHarnessUiConfiguration,
    McpCommandTransport,
    McpFileValueSource,
    McpOAuthConfiguration,
    McpToolName,
    McpValueSource,
    SourceDigest,
    StrictModel,
)
from .mutation import ResourceMutationRequest


class McpEnvReference(EnvironmentVariableSource):
    kind: Literal["env"]


class McpSavedValue(StrictModel):
    kind: Literal["saved"]


class McpKeepSaved(StrictModel):
    kind: Literal["keep_saved"]


class McpReplacement(StrictModel):
    kind: Literal["value"]
    value: str = Field(repr=False)


class McpCommandFields[T](StrictModel):
    kind: Literal["stdio"]
    command: str
    arguments: list[str] = Field(default_factory=list)
    environment: dict[str, T] = Field(default_factory=dict)


class McpHttpFields[T](StrictModel):
    kind: Literal["http"]
    url: str
    headers: dict[str, T] = Field(default_factory=dict)
    init_timeout_seconds: float | None = None
    oauth: McpOAuthConfiguration | None = None


class McpConnectionFields[T](StrictModel):
    name: str
    transport: McpCommandFields[T] | McpHttpFields[T]
    expose_roots: bool | None = None
    on_error: Literal["skip", "raise"] = "skip"
    authority: Authority = "operator"
    tool_prefix: ToolPrefix | StrictBool = True
    object_ref_tools: dict[McpToolName, bool] = Field(default_factory=dict)


class McpConnection(McpConnectionFields[McpEnvReference | McpSavedValue]):
    source_digest: SourceDigest
    writable: bool
    name_editable: bool


class McpConnectionUpdate(McpConnectionFields[McpEnvReference | McpKeepSaved | McpReplacement]):
    expected_source_digest: SourceDigest


def _visible(values: dict[str, McpValueSource]) -> dict:
    return {
        key: {"kind": "env", "env": value.env} if isinstance(value, EnvironmentVariableSource) else {"kind": "saved"}
        for key, value in values.items()
    }


def connection_settings(path: Path, source: LoadedHarnessUiConfiguration | None, server_id: str) -> McpConnection:
    document, resource, _, content, _, key = _server_document(path, source, server_id)
    if hashlib.sha256(content).hexdigest() != document.source_digest:
        raise ConfigurationError(
            "The MCP configuration changed. Reload its settings.", code="configuration_source_conflict"
        )
    transport = resource.transport
    if isinstance(transport, McpCommandTransport):
        fields = dict(
            kind="stdio",
            command=transport.command,
            arguments=list(transport.arguments),
            environment=_visible(transport.environment),
        )
    else:
        fields = dict(
            kind="http",
            url=transport.url,
            headers=_visible(transport.headers),
            oauth=transport.oauth,
            init_timeout_seconds=transport.init_timeout_seconds,
        )
    return McpConnection.model_validate(
        dict(
            source_digest=document.source_digest,
            writable=True,
            name_editable=key is None,
            name=resource.name,
            transport=fields,
            expose_roots=resource.expose_roots,
            on_error=resource.on_error,
            authority=resource.authority,
            tool_prefix=resource.tool_prefix,
            object_ref_tools=resource.object_ref_tools,
        )
    )


def connection_mutation(
    path: Path, source: LoadedHarnessUiConfiguration | None, server_id: str, request: McpConnectionUpdate
) -> tuple[str, ResourceMutationRequest]:
    document, resource, target, _, raw, key = _server_document(
        path, source, server_id, expected_digest=request.expected_source_digest
    )
    if key is not None and request.name != key:
        raise ConfigurationError(
            "The server name identifies this wrapper entry.", code="configuration_mutation_invalid"
        )

    selected = raw["mcpServers"][key] if key is not None else raw["transport"]
    transport = request.transport
    previous = resource.transport
    updated: dict[str, object]
    if isinstance(transport, McpCommandFields):
        entries = transport.environment
        saved = previous.environment if isinstance(previous, McpCommandTransport) else {}
        field = "env" if key is not None else "environment"
        updated = {"command": transport.command, "args" if key is not None else "arguments": transport.arguments}
    else:
        entries = transport.headers
        saved = {} if isinstance(previous, McpCommandTransport) else previous.headers
        field = "headers"
        updated = transport.model_dump(exclude={"kind", "headers"}, exclude_none=True)
    values = {}
    for name, entry in entries.items():
        if isinstance(entry, McpKeepSaved):
            if not isinstance(saved.get(name), McpFileValueSource):
                raise ConfigurationError("No saved value for this field.", code="configuration_mutation_invalid")
            values[name] = selected[field][name]
        elif isinstance(entry, McpEnvReference):
            values[name] = {"env": entry.env}
        else:
            values[name] = entry.value
    if values:
        updated[field] = values

    server = raw if key is None else raw["mcpServers"][key]
    if key is None:
        server["name"] = request.name
        server["transport"] = updated
    else:
        for original in ("command", "args", "env", "url", "headers", "oauth", "init_timeout_seconds"):
            server.pop(original, None)
        if "type" in server:
            server["type"] = transport.kind
        server.update(updated)
    for name in ("authority", "on_error", "expose_roots", "tool_prefix", "object_ref_tools"):
        server.pop(name, None)
    server.update(request.model_dump(exclude={"expected_source_digest", "transport", "name"}, exclude_defaults=True))
    if target.suffix == ".json":
        text = json.dumps(raw, indent=2, ensure_ascii=False) + "\n"
    else:
        # Use the loader's YAML semantics throughout: a second parser could reinterpret
        # numeric-looking strings in sibling credentials or leak them in diagnostics.
        text = yaml.safe_dump(raw, sort_keys=False, allow_unicode=True)
    return document.relative_path, ResourceMutationRequest(
        content=text, expected_source_digest=request.expected_source_digest
    )
