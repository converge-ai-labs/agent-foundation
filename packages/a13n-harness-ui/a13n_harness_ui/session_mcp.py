"""Session-scoped ACP MCP entries; no executable recipe is persisted."""

from __future__ import annotations

import re
from collections.abc import Iterable, Sequence
from dataclasses import asdict, dataclass, field
from functools import partial
from hashlib import blake2s, sha256
from pathlib import Path
from typing import Any, Literal
from urllib.parse import parse_qsl

from a13n_harness.acp.profile import PROFILE as PROFILE
from a13n_harness.acp.profile import PROFILE_VERSION as PROFILE_VERSION
from a13n_harness.context import AgentContext
from a13n_harness.mcp import InitializationRetryClient, MCPServer, ToolsetFactory
from a13n_harness.tools.prefix import MAX_TOOL_PREFIX_LENGTH, derive_tool_prefix, normalize_prefix_key
from a13n_logging import get_logger
from fastmcp.client.elicitation import ElicitResult
from fastmcp.client.transports import ClientTransport, SSETransport, StdioTransport, StreamableHttpTransport
from pydantic_ai import RunContext
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.mcp import MCPToolset

from a13n_harness_ui.configuration import canonical_digest
from a13n_harness_ui.configuration.models import parse_mcp_url
from a13n_harness_ui.environment_bindings import EnvironmentSelectionPatch
from a13n_harness_ui.mcp_adapters import _no_redirect_client
from a13n_harness_ui.mcp_runtime.inputs import Inputs


@dataclass(frozen=True, slots=True)
class SessionMcpServer:
    name: str
    cwd: Path
    transport: Literal["stdio", "http", "sse"]
    target: str = field(repr=False)
    args: tuple[str, ...] = field(default=(), repr=False)
    env: tuple[tuple[str, str], ...] = field(default=(), repr=False)
    headers: tuple[tuple[str, str], ...] = field(default=(), repr=False)

    @property
    def capability_id(self) -> str:
        # A separate namespace prevents an encoded name from aliasing a legacy permission ID.
        return (
            f"session-mcp.{self.name}"
            if re.fullmatch(r"[A-Za-z0-9_.-]{1,64}", self.name)
            else f"session-mcp-encoded.{sha256(self.name.encode('utf-8', errors='surrogatepass')).hexdigest()}"
        )

    @property
    def default_prefix(self) -> str:
        if self.name == "harness-host":
            return "mcp_harness-host"
        return derive_tool_prefix(self.name, stable_key=self.capability_id)

    def capability(self, inputs: Inputs | None = None, *, push_elicitation: bool = False) -> MCPServer:
        capability_id = self.capability_id

        async def prepare(ctx: RunContext[AgentContext]) -> ToolsetFactory:
            async def start() -> MCPToolset[AgentContext]:
                transport: ClientTransport
                if self.transport == "stdio":
                    transport = StdioTransport(
                        self.target, list(self.args), env=dict(self.env) or None, cwd=str(self.cwd), keep_alive=False
                    )
                else:
                    configuration = ctx.deps.configuration
                    configuration.authorize_url(self.target)
                    remote = StreamableHttpTransport if self.transport == "http" else SSETransport
                    transport = remote(
                        self.target,
                        headers=dict(self.headers) or None,
                        httpx_client_factory=partial(_no_redirect_client, configuration=configuration),
                    )

                async def elicit(message: str, response_type: Any, params: Any, context: Any) -> ElicitResult:
                    if inputs is None or ctx.deps.unattended:
                        return ElicitResult(action="decline")
                    return await inputs.request(
                        params,
                        thread_id=ctx.deps.thread_id,
                        run_id=ctx.deps.run_id,
                        server_id=capability_id,
                        server_name=self.name,
                        require_active=lambda: None,
                    )

                client = InitializationRetryClient(
                    transport,
                    # A negotiated ACP form or URL can answer MCP server callbacks.
                    # The modern request-only MCP lane has no reverse elicitation channel.
                    mode="legacy" if inputs is not None and push_elicitation else "auto",
                    init_timeout=30,
                    elicitation_handler=elicit
                    if inputs is not None and not ctx.deps.unattended
                    else _decline_elicitation,
                )
                return MCPToolset(client, id=capability_id)

            return start

        return MCPServer(id=capability_id, prepare=prepare, on_error="raise", tool_prefix=self.default_prefix)


@dataclass(frozen=True, slots=True)
class InboundAcpScope:
    environment: EnvironmentSelectionPatch
    servers: tuple[SessionMcpServer, ...] = field(default=(), repr=False)
    system: str | None = field(default=None, repr=False)
    push_elicitation: bool = False

    @property
    def policy_digest(self) -> str | None:
        if not self.system and not self.servers:
            return None
        servers = [asdict(server) | {"cwd": str(server.cwd)} for server in self.servers]
        return canonical_digest({"system": self.system, "servers": servers, "push_elicitation": self.push_elicitation})

    def capabilities(self, inputs: Inputs | None = None) -> tuple[MCPServer, ...]:
        return tuple(server.capability(inputs, push_elicitation=self.push_elicitation) for server in self.servers)


def disambiguate_session_mcp_prefixes(
    capabilities: Sequence[AbstractCapability[Any]], flat_host_prefixes: Iterable[str]
) -> tuple[AbstractCapability[Any], ...]:
    """Compose the inbound session sources into the Root Run's flat MCP namespace."""
    seen = {normalize_prefix_key(prefix) for prefix in flat_host_prefixes}
    session_prefixes: dict[str, str] = {}
    for capability in capabilities:
        if not isinstance(capability, MCPServer) or capability.id is None or capability.local_tool_prefix is None:
            continue
        if (
            capability.id.startswith(("session-mcp.", "session-mcp-encoded."))
            and capability.id != "session-mcp.harness-host"
        ):
            session_prefixes[capability.id] = capability.local_tool_prefix
        else:
            # The ACP Harness bridge retains its established spelling.
            seen.add(normalize_prefix_key(capability.local_tool_prefix))

    # Reserve unsuffixed names before deriving alternates so a suffix cannot
    # displace an unrelated server's default prefix.
    occupied = seen | {normalize_prefix_key(prefix) for prefix in session_prefixes.values()}
    result: list[AbstractCapability[Any]] = []
    for capability in capabilities:
        if (
            isinstance(capability, MCPServer)
            and (stable_key := capability.id) is not None
            and (prefix := session_prefixes.get(stable_key)) is not None
        ):
            key = normalize_prefix_key(prefix)
            if key in seen:
                stem = prefix[: MAX_TOOL_PREFIX_LENGTH - 7].rstrip("_-")
                attempt = 0
                while True:
                    salt = f"{stable_key}\0{attempt}" if attempt else stable_key
                    prefix = f"{stem}_{blake2s(salt.encode(), digest_size=3).hexdigest()}"
                    key = normalize_prefix_key(prefix)
                    if key not in occupied:
                        occupied.add(key)
                        break
                    attempt += 1
                capability = capability.with_tool_prefix(prefix)
            seen.add(key)
        result.append(capability)
    return tuple(result)


async def _decline_elicitation(*_: object) -> ElicitResult:
    return ElicitResult(action="decline")


def select_session_mcp(
    directory: Path,
    entries: Sequence[object] | None,
    profile: dict[str, Any] | None,
    *,
    unattended: bool,
) -> tuple[tuple[SessionMcpServer, ...], dict[str, Any] | None]:
    from acp import RequestError
    from acp.schema import McpServerHttp, McpServerSse, McpServerStdio

    restricted = profile is not None and "unattendedSafeMcpServers" in profile
    opted = [] if profile is None else profile.get("unattendedSafeMcpServers", [])
    if not isinstance(opted, list) or any(not isinstance(name, str) for name in opted) or len(set(opted)) != len(opted):
        raise RequestError.invalid_params({"message": "List unique names in unattendedSafeMcpServers."})
    if (
        profile is not None
        and restricted
        and (type(profile.get("version")) is not int or profile["version"] != PROFILE_VERSION)
    ):
        raise RequestError.invalid_params(
            {"message": f"MCP allowlist requires a13n profile version {PROFILE_VERSION}."}
        )
    servers = []
    omitted = []
    names = set()
    for entry in entries or ():
        if not isinstance(entry, McpServerStdio | McpServerHttp | McpServerSse):
            raise RequestError.invalid_params({"message": "Supply stdio, HTTP or SSE MCP servers."})
        name = entry.name
        if not name.strip() or "\x00" in name or name in names:
            raise RequestError.invalid_params({"message": "Use unique, nonblank MCP server names without NULs."})
        names.add(name)
        if unattended and restricted and name not in opted:
            omitted.append({"name": name, "reason": "unattended_safety_not_declared"})
            continue
        if isinstance(entry, McpServerHttp | McpServerSse):
            try:
                parsed = parse_mcp_url(entry.url)
                if (
                    len(entry.url) > 2048
                    or any(ord(char) <= 32 or ord(char) == 127 for char in entry.url)
                    or parsed.username is not None
                    or parsed.port == 0
                    or any(key.lower() == "token" for key, _ in parse_qsl(parsed.query))
                ):
                    raise ValueError("Invalid session MCP URL")
            except ValueError:
                raise RequestError.invalid_params(
                    {"message": "Supply a credential-free HTTPS or loopback MCP URL."}
                ) from None
            headers = tuple((pair.name, pair.value) for pair in entry.headers)
            if len({key.lower() for key, _ in headers}) != len(headers) or any(
                not re.fullmatch(r"[!#$%&'*+.^_`|~0-9A-Za-z-]+", key)
                or not re.fullmatch(r"[\x20-\x7e]*", value)
                or value != value.strip()
                for key, value in headers
            ):
                raise RequestError.invalid_params({"message": "Use unique valid MCP headers."})
            servers.append(
                SessionMcpServer(
                    name, directory, "http" if isinstance(entry, McpServerHttp) else "sse", entry.url, headers=headers
                )
            )
            continue
        if not entry.command.strip() or "\x00" in entry.command or any("\x00" in arg for arg in entry.args):
            raise RequestError.invalid_params({"message": "Use a nonblank MCP command and valid arguments."})
        env = tuple((pair.name, pair.value) for pair in entry.env)
        if len({key for key, _ in env}) != len(env) or any(
            not key or "=" in key or "\x00" in key or "\x00" in value for key, value in env
        ):
            raise RequestError.invalid_params({"message": "Use unique, valid MCP environment entries."})
        servers.append(SessionMcpServer(name, directory, "stdio", entry.command, tuple(entry.args), env))
    if set(opted) - names:
        raise RequestError.invalid_params({"message": "Every opted-in MCP name must appear in this request."})
    for item in omitted:
        get_logger(__name__).warning("Omitted ACP MCP server %s: %s", item["name"], item["reason"])
    return tuple(servers), {PROFILE: {"omittedMcpServers": omitted}} if omitted else None
