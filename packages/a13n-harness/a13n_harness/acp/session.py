"""One external ACP session, with a separate binding for each active turn."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable, Sequence
from contextlib import AsyncExitStack, asynccontextmanager, suppress
from copy import deepcopy
from dataclasses import dataclass
from typing import Any, Literal, cast
from uuid import uuid4

from acp import Client, RequestError, connect_to_agent, schema
from acp.client.connection import ClientSideConnection
from pydantic import ValidationError

from a13n_harness._timeouts import context_free_timeout
from a13n_harness._tool_execution import _AcpToolDelivery
from a13n_harness.environment.models import EnvironmentError

from .client import AcpEnvironmentClient, AcpRunBinding, ConfigOption
from .mcp import _ACP_MCP_REQUEST, AcpHostToolBridge, AcpHostToolScope
from .profile import PROFILE, PROFILE_VERSION
from .transport import AcpChannel, AcpError, AcpTransport, LocalStdioTransport, StreamChannel

type McpServer = schema.HttpMcpServer | schema.SseMcpServer | schema.AcpMcpServer | schema.McpServerStdio
type PromptBlock = (
    schema.TextContentBlock
    | schema.ImageContentBlock
    | schema.AudioContentBlock
    | schema.ResourceContentBlock
    | schema.EmbeddedResourceContentBlock
)
type SteeringOutcome = Literal["accepted", "not_delivered", "unknown", "unsupported"]


def _normalize_config_options(container: dict[str, Any]) -> None:
    options = container.get("configOptions")
    if isinstance(options, list):
        for option in options:
            if isinstance(option, dict) and option.get("type") == "select" and option.get("currentValue") is None:
                option["currentValue"] = ""


def _is_model_option(option: ConfigOption) -> bool:
    return option.category == "model" or option.id == "model"


def _is_mode_option(option: ConfigOption) -> bool:
    return option.category == "mode" or option.id == "mode"


def _separate_text_blocks(blocks: Sequence[PromptBlock]) -> list[PromptBlock]:
    """Keep adjacent text blocks cleanly separated for peers that concatenate them directly."""
    result = list(blocks)
    for index in range(len(result) - 1):
        current, following = result[index], result[index + 1]
        if isinstance(current, schema.TextContentBlock) and isinstance(following, schema.TextContentBlock):
            if not current.text or not following.text:
                continue
            trailing = len(current.text) - len(current.text.rstrip("\n"))
            leading = len(following.text) - len(following.text.lstrip("\n"))
            needed = 2 - (trailing + leading)
            if needed > 0:
                result[index] = current.model_copy(update={"text": current.text + "\n" * needed})
    return result


def connect_streams(
    client: Client, *, reader: asyncio.StreamReader, writer: asyncio.StreamWriter
) -> ClientSideConnection:
    return connect_to_agent(client, StreamChannel(reader, writer))


@dataclass(frozen=True)
class AcpSessionSetup:
    cwd: str
    additional_directories: tuple[str, ...] = ()
    instructions: tuple[str, ...] = ()
    mcp_servers: tuple[McpServer, ...] = ()


class _SessionWire:
    """Adapt lifecycle fields and authentication defaults for the pinned SDK."""

    def __init__(self, channel: AcpChannel, client: AcpEnvironmentClient) -> None:
        self.channel = channel
        self.client = client
        self.system_prompt: Literal["standard", "antigravity"] | None = None
        self.instructions: tuple[str, ...] = ()
        self._initialize_id: object = object()
        self._options_request: object = object()
        self._prompt_request: object | None = None
        self.prompt_turn_id: str | None = None
        self._prompt_progress = False
        self.prompt_context_observed = False
        self.pending_context_reset = False
        self.prompt_offered = False
        self.prompt_rejected_before_progress = False
        self.disconnected = False
        self.legacy_model: schema.SessionConfigOptionSelect | None = None
        self.legacy_mode: schema.SessionConfigOptionSelect | None = None
        self.session_id: str | None = None
        self.error: Exception | None = None

    async def send(self, message: dict[str, Any]) -> None:
        method = message.get("method")
        if method == "initialize":
            self._initialize_id = message["id"]
        elif method in {"session/new", "session/load", "session/resume"}:
            self._options_request = message["id"]
            if self.system_prompt and self.instructions:
                message = {**message, "params": self._system_prompt_params(message["params"])}
        elif method == "session/set_config_option":
            self._options_request = message["id"]
        elif method == "session/prompt":
            self._prompt_request = message["id"]
            self._prompt_progress = False
            # Failure during the transport write cannot establish non-delivery.
            self.prompt_offered = True
        elif method == "_session/set_model":
            message = {**message, "method": "session/set_model"}
        await self.channel.send(message)
        if (
            (request := _ACP_MCP_REQUEST.get()) is not None
            and method is None
            and "id" in message
            and message["id"] == request[0]
            and not self.disconnected
            and isinstance(result := message.get("result"), dict)
            and isinstance(tool_result := result.get("result"), dict)
            and tool_result.get("isError") is False
        ):
            await request[1].commit()

    def _system_prompt_params(self, original: dict[str, Any]) -> dict[str, Any]:
        params = dict(original)
        if self.system_prompt == "standard":
            params["systemPrompt"] = {
                "mode": "append",
                "content": [{"type": "text", "text": text} for text in self.instructions],
            }
        else:
            metadata = params.get("_meta") or {}
            antigravity = metadata.get("antigravity") or {}
            params["_meta"] = {
                **metadata,
                "antigravity": {**antigravity, "systemPrompt": {"append": "\n\n".join(self.instructions)}},
            }
        return params

    def _observe_prompt_frame(self, message: dict[str, Any]) -> None:
        # The SDK dispatches notifications in separate tasks. Track evidence in wire order.
        if self._prompt_request is None:
            return
        method = message.get("method")
        if method is None and message.get("id") == self._prompt_request:
            self._prompt_request = None
            error = message.get("error")
            if "result" in message:
                self._prompt_progress = self.prompt_context_observed = True
            self.prompt_rejected_before_progress = (
                not self._prompt_progress
                and isinstance(error, dict)
                and error.get("code") != RequestError.request_cancelled().code
            )
        elif method is not None and "id" in message:
            # A peer callback can have side effects even before it emits a session update.
            self._prompt_progress = True
        elif method in {"session/update", "_a13n/input_accepted"}:
            params = message.get("params")
            if isinstance(params, dict) and params.get("sessionId") == self.session_id:
                if method == "_a13n/input_accepted":
                    if self.prompt_turn_id is not None and params.get("turnId") == self.prompt_turn_id:
                        self._prompt_progress = self.prompt_context_observed = True
                    return
                update = params.get("update")
                if isinstance(update, dict) and update.get("sessionUpdate") not in (
                    "config_option_update",
                    "current_model_update",
                    "current_mode_update",
                    "available_commands_update",
                    "session_info_update",
                    "usage_update",
                ):
                    self._prompt_progress = self.prompt_context_observed = True

    async def receive(self) -> dict[str, Any] | None:
        _ACP_MCP_REQUEST.set(None)
        while True:
            try:
                message = await self.channel.receive()
            except (AcpError, OSError, EnvironmentError) as exc:
                self.error = exc
                message = None
            if message is None:
                self.disconnected = True
                self.client._config_options_changed.set()
                return None
            self._observe_prompt_frame(message)
            if message.get("method") != "session/update":
                break
            params = message.get("params")
            update = params.get("update") if isinstance(params, dict) else None
            if not isinstance(update, dict):
                break
            kind = update.get("sessionUpdate")
            if kind == "compaction_update" and update.get("status") == "completed" and isinstance(params, dict):
                if self.session_id is not None and params.get("sessionId") == self.session_id:
                    self.pending_context_reset = True
            if kind == "config_option_update":
                _normalize_config_options(update)
            if (
                kind == "current_mode_update"
                and isinstance(params, dict)
                and params.get("sessionId") == self.session_id
            ):
                mode_id = update.get("currentModeId")
                legacy = self.legacy_mode
                if legacy is not None and isinstance(mode_id, str) and mode_id != legacy.current_value:
                    self.legacy_mode = legacy.model_copy(update={"current_value": mode_id})
                    if not any(map(_is_mode_option, self.client.config_options)):
                        self.client._notify_config_options_change()
            if kind != "current_model_update":
                break
            model_id = update.get("currentModelId") or update.get("modelId")
            if (
                self.legacy_model is not None
                and isinstance(model_id, str)
                and model_id != self.legacy_model.current_value
                and isinstance(params, dict)
                and params.get("sessionId") == self.session_id
            ):
                self.legacy_model = self.legacy_model.model_copy(update={"current_value": model_id})
                if not any(map(_is_model_option, self.client.config_options)):
                    self.client._notify_config_options_change()
        if message.get("id") == self._initialize_id and "result" in message:
            result = message["result"]
            if isinstance(result, dict):
                capabilities = result.get("agentCapabilities") or {}
                sessions = capabilities.get("sessionCapabilities") or {} if isinstance(capabilities, dict) else {}
                if isinstance(sessions, dict) and isinstance(sessions.get("systemPrompt"), dict):
                    self.system_prompt = "standard"
                meta = capabilities.get("_meta") if isinstance(capabilities, dict) else None
                antigravity = meta.get("antigravity") if isinstance(meta, dict) else None
                prompt = antigravity.get("systemPrompt") if isinstance(antigravity, dict) else None
                if self.system_prompt is None and isinstance(prompt, dict) and prompt.get("append") is True:
                    self.system_prompt = "antigravity"
                methods = result.get("authMethods")
                if isinstance(methods, list):
                    # An omitted type means agent; the SDK's union otherwise selects terminal first.
                    methods = [
                        {"type": "agent", **method}
                        for method in methods
                        if isinstance(method, dict) and method.get("type", "agent") in ("agent", "terminal")
                    ]
                    message = {**message, "result": {**result, "authMethods": methods}}
        if message.get("id") == self._options_request and isinstance(result := message.get("result"), dict):
            _normalize_config_options(result)
            models = result.get("models")
            if isinstance(models, dict) and isinstance(models.get("availableModels"), list):
                current = models.get("currentModelId")
                with suppress(ValidationError):
                    self.legacy_model = schema.SessionConfigOptionSelect.model_validate(
                        {
                            "id": "model",
                            "name": "Model",
                            "category": "model",
                            "currentValue": "" if current is None else current,
                            "options": [
                                {
                                    "value": choice.get("modelId"),
                                    "name": choice.get("name"),
                                    "description": choice.get("description"),
                                }
                                for choice in models["availableModels"]
                                if isinstance(choice, dict)
                            ],
                        }
                    )
        if message.get("method") == "mcp/message" and "id" in message:
            request_id = message["id"]
            if request_id is None or (isinstance(request_id, str | int) and not isinstance(request_id, bool)):
                _ACP_MCP_REQUEST.set((request_id, _AcpToolDelivery()))
        return message

    @asynccontextmanager
    async def report_errors(self) -> AsyncIterator[None]:
        try:
            yield
        except ConnectionError as exc:
            if self.error is not None:
                raise self.error from exc
            raise

    async def close(self) -> None:
        await self.channel.close()


@asynccontextmanager
async def _provided_channel(channel: AcpChannel) -> AsyncIterator[AcpChannel]:
    try:
        yield channel
    finally:
        await channel.close()


class AcpSessionRuntime:
    """A process-local ACP connection; callers own persistent identity and recovery policy."""

    def __init__(
        self,
        client: AcpEnvironmentClient,
        connection: ClientSideConnection,
        wire: _SessionWire,
        initialization: schema.InitializeResponse,
    ) -> None:
        self.client = client
        self.connection = connection
        self._wire = wire
        self.initialization = initialization
        self._turn: str | None = None
        self._stopping = False
        self._broken = False
        self._initializing = False
        self.prompt_rejected_before_progress = False
        self._initial_instructions: tuple[str, ...] = ()
        metadata = initialization.field_meta or {}
        profile = metadata.get(PROFILE)
        steering = metadata.get("steering")
        self._session_steering = isinstance(steering, dict) and steering.get("supported") is True
        self._a13n_steering = (
            isinstance(profile, dict) and type(profile.get("version")) is int and profile["version"] == PROFILE_VERSION
        )
        self._host_server: McpServer | None = None
        self._session_meta: dict[str, Any] | None = None

    @classmethod
    @asynccontextmanager
    async def open(
        cls,
        transport: AcpTransport | AcpChannel,
        *,
        client: AcpEnvironmentClient | None = None,
        capabilities: schema.ClientCapabilities | None = None,
        host_tools: AcpHostToolBridge | None = None,
        same_network: bool | None = None,
    ) -> AsyncIterator[AcpSessionRuntime]:
        client = client or AcpEnvironmentClient()
        manager = transport.open() if isinstance(transport, AcpTransport) else _provided_channel(transport)
        async with manager as channel:
            wire = _SessionWire(channel, client)
            connection = connect_to_agent(cast(Client, client), wire, use_unstable_protocol=True)
            async with connection, wire.report_errors():
                capabilities = capabilities or schema.ClientCapabilities(
                    fs=schema.FileSystemCapabilities(read_text_file=True, write_text_file=True),
                    terminal=True,
                )
                initialization = await connection.initialize(protocol_version=1, client_capabilities=capabilities)
                if initialization.protocol_version != 1:
                    raise AcpError("acp_protocol_unsupported", "The agent did not negotiate ACP v1.")
                runtime = cls(client, connection, wire, initialization)
                async with AsyncExitStack() as resources:
                    if host_tools is not None:
                        await resources.enter_async_context(host_tools._connection())
                        mcp = runtime.capabilities.mcp_capabilities or schema.McpCapabilities()
                        local = isinstance(transport, LocalStdioTransport) if same_network is None else same_network
                        if local:
                            runtime._host_server = await resources.enter_async_context(
                                host_tools._loopback(http=bool(mcp.http))
                            )
                        elif mcp.acp:
                            runtime._host_server = host_tools._acp_server()
                        else:
                            raise AcpError(
                                "acp_host_tools_unsupported",
                                "A remote ACP agent requires MCP-over-ACP to use host tools.",
                            )
                    client._bridge = host_tools
                    try:
                        yield runtime
                    finally:
                        runtime._session_meta = None
                        client._bridge = None

    @property
    def capabilities(self) -> schema.AgentCapabilities:
        return self.initialization.agent_capabilities or schema.AgentCapabilities()

    @property
    def session_id(self) -> str | None:
        return self.client.session_id

    @property
    def session_meta(self) -> dict[str, Any] | None:
        """Return a detached copy of the current peer session response metadata."""
        return deepcopy(self._session_meta)

    @property
    def connected(self) -> bool:
        return not self._broken and not self._wire.disconnected

    @property
    def session_idle(self) -> bool:
        return (
            self.connected
            and self.session_id is not None
            and self._turn is None
            and self.client.binding is None
            and not self._initializing
        )

    @property
    def config_options(self) -> tuple[ConfigOption, ...]:
        options = tuple(self.client.config_options)
        model, mode = self._wire.legacy_model, self._wire.legacy_mode
        if model is not None and not any(map(_is_model_option, options)):
            options = (model, *options)
        if mode is not None and not any(map(_is_mode_option, options)):
            options = (*options, mode)
        return options

    async def wait_for_model_option(self, timeout: float) -> None:
        """Allow a short discovery window for an option sent after session setup."""
        await self.wait_for_config_options(lambda options: any(map(_is_model_option, options)), timeout)

    async def wait_for_config_options(
        self, predicate: Callable[[tuple[ConfigOption, ...]], bool], timeout: float
    ) -> None:
        """Wait until the current catalog matches, the peer disconnects, or the deadline expires."""
        changed = self.client._config_options_changed
        with suppress(TimeoutError):
            async with context_free_timeout(timeout):
                while self.connected and not predicate(self.config_options):
                    # No suspension between observing the catalog and arming the wait.
                    changed.clear()
                    await changed.wait()

    async def open_session(
        self, setup: AcpSessionSetup, *, saved_session_id: str | None = None, discovery: AcpHostToolScope | None = None
    ) -> str:
        if self.session_id is not None or self._initializing or self.client.binding is not None:
            raise AcpError("acp_session_exists", "This ACP connection already owns a session.")
        capabilities = self.capabilities
        session_capabilities = capabilities.session_capabilities
        self._wire.instructions = tuple(text for text in setup.instructions if text)
        servers = list(setup.mcp_servers)
        if self._host_server is not None:
            servers.append(self._host_server)
        additional_directories = (
            list(setup.additional_directories)
            if session_capabilities and session_capabilities.additional_directories is not None
            else None
        )
        self._initializing = True
        self.client.opening_updates = updates = {}
        try:
            if self.client._bridge is not None:
                if discovery is None:
                    raise AcpError("acp_mcp_discovery_required", "Supply a prepared host tool scope for discovery.")
                await self.client._bridge._discover(discovery)
            elif discovery is not None:
                raise AcpError("acp_host_tools_unconfigured", "Open the ACP connection with a host tool bridge.")
            if saved_session_id is None:
                response = await self.connection.new_session(
                    cwd=setup.cwd, mcp_servers=servers, additional_directories=additional_directories
                )
                session_id = response.session_id
            elif session_capabilities and session_capabilities.resume is not None:
                response = await self.connection.resume_session(
                    session_id=saved_session_id,
                    cwd=setup.cwd,
                    mcp_servers=servers,
                    additional_directories=additional_directories,
                )
                session_id = saved_session_id
            elif capabilities.load_session:
                response = await self.connection.load_session(
                    session_id=saved_session_id,
                    cwd=setup.cwd,
                    mcp_servers=servers,
                    additional_directories=additional_directories,
                )
                session_id = saved_session_id
            else:
                raise AcpError("acp_resume_unsupported", "This agent cannot recover its saved ACP session.")
            self._wire.session_id = self.client.session_id = session_id
            self._session_meta = deepcopy(response.field_meta) if response is not None else None
            self.client.config_options = list(response.config_options or ()) if response is not None else []
            if response is not None and (modes := response.modes) is not None:
                self._wire.legacy_mode = schema.SessionConfigOptionSelect(
                    type="select",
                    id="mode",
                    name="Mode",
                    category="mode",
                    current_value=modes.current_mode_id,
                    options=[
                        schema.SessionConfigSelectOption(value=mode.id, name=mode.name, description=mode.description)
                        for mode in modes.available_modes
                    ],
                )
            for (notified_session, _), update in updates.items():
                if notified_session == session_id:
                    self.client._remember_session_update(update)
            if saved_session_id is None and not self._wire.system_prompt:
                self._initial_instructions = self._wire.instructions
            return session_id
        except RequestError as exc:
            if exc.code == -32000:
                raise AcpError("acp_auth_required", "Sign in to the external ACP Agent.") from exc
            raise
        finally:
            self._initializing = False
            self._wire.instructions = ()
            self.client.opening_updates = None

    async def fork_session(self, source_session_id: str, setup: AcpSessionSetup) -> str:
        """Open a peer-owned fork on this fresh connection."""
        if self.session_id is not None or self._initializing:
            raise AcpError("acp_session_exists", "This ACP connection already owns a session.")
        capabilities = self.capabilities.session_capabilities
        if capabilities is None or capabilities.fork is None:
            raise AcpError("acp_fork_unsupported", "This ACP agent does not support session forks.")
        self._initializing = True
        self.client.opening_updates = updates = {}
        try:
            response = await self.connection.fork_session(
                session_id=source_session_id,
                cwd=setup.cwd,
                mcp_servers=list(setup.mcp_servers),
                additional_directories=list(setup.additional_directories)
                if capabilities.additional_directories
                else None,
            )
            if not response.session_id or response.session_id == source_session_id:
                raise AcpError("acp_fork_invalid", "The ACP agent did not return a distinct session.")
            self._wire.session_id = self.client.session_id = response.session_id
            self.client.config_options = list(response.config_options or ())
            for (session_id, _), update in updates.items():
                if session_id == response.session_id:
                    self.client._remember_session_update(update)
            return response.session_id
        finally:
            self._initializing = False
            self.client.opening_updates = None

    async def close_session(self) -> bool:
        """Close this idle session without closing its connection, if advertised."""
        session_id = self._idle_session()
        capabilities = self.capabilities.session_capabilities
        if capabilities is None or capabilities.close is None:
            return False
        self._initializing = True
        try:
            await self.connection.close_session(session_id)
        finally:
            self._initializing = False
        self._wire.session_id = self.client.session_id = None
        self._session_meta = None
        self._wire.legacy_model = None
        self._wire.legacy_mode = None
        self._wire._options_request = object()
        self._wire.prompt_turn_id = None
        self._wire.pending_context_reset = False
        self.prompt_rejected_before_progress = self._wire.prompt_rejected_before_progress = False
        self._initial_instructions = ()
        self.client.config_options = []
        self.client._config_options_changed.clear()
        self.client.available_commands = None
        self.client.session_title = None
        self.client.context_window = None
        self.client.context_window_version = 0
        self.client.reported_session_cost = None
        self.client._child_sessions.clear()
        return True

    async def restore_options(self, values: dict[str, str | bool], *, strict: frozenset[str] = frozenset()) -> None:
        # A model change may add or replace the remaining options.
        models = [item.id for item in self.config_options if _is_model_option(item)]
        for config_id in (*models, *(key for key in values if key not in models)):
            if config_id not in values:
                continue
            option = next((item for item in self.config_options if item.id == config_id), None)
            value = values[config_id]
            if isinstance(option, schema.SessionConfigOptionSelect):
                offered = (
                    isinstance(value, str)
                    and bool(value)
                    and any(
                        item.value == value
                        for choice in option.options
                        for item in (
                            choice.options if isinstance(choice, schema.SessionConfigSelectGroup) else (choice,)
                        )
                    )
                )
            else:
                offered = option is not None and isinstance(value, bool)
            if option is not None and offered and value != option.current_value:
                await self.set_config_option(config_id, value)
        actual = {item.id: item.current_value for item in self.config_options}
        if any(values.get(key) in (None, "") or actual.get(key) != values[key] for key in strict):
            raise AcpError(
                "acp_option_invalid", "The ACP Agent could not confirm the selected options. Select them again."
            )

    def _idle_session(self) -> str:
        if not self.connected:
            raise AcpError("acp_connection_closed", "Recover the session on a new ACP connection.")
        if self.session_id is None:
            raise AcpError("acp_session_missing", "Open an ACP session before running a prompt.")
        if not self.session_idle:
            raise AcpError("acp_session_busy", "The ACP session already has an active operation.")
        return self.session_id

    async def set_config_option(self, config_id: str, value: str | bool) -> tuple[ConfigOption, ...]:
        session_id = self._idle_session()
        self._initializing = True
        try:
            legacy = self._wire.legacy_model
            if (
                config_id == "model"
                and legacy is not None
                and not any(map(_is_model_option, self.client.config_options))
            ):
                if not isinstance(value, str):
                    raise AcpError("acp_option_invalid", "A legacy ACP model selection requires a model ID.")
                await self.connection.ext_method("session/set_model", {"sessionId": session_id, "modelId": value})
                if self._wire.legacy_model is legacy:
                    self._wire.legacy_model = legacy.model_copy(update={"current_value": value})
            elif (
                config_id == "mode"
                and (mode := self._wire.legacy_mode) is not None
                and not any(map(_is_mode_option, self.client.config_options))
            ):
                if not isinstance(value, str):
                    raise AcpError("acp_option_invalid", "A legacy ACP mode selection requires a mode ID.")
                await self.connection.set_session_mode(session_id=session_id, mode_id=value)
                if self._wire.legacy_mode is mode:
                    self._wire.legacy_mode = mode.model_copy(update={"current_value": value})
            else:
                response = await self.connection.set_config_option(
                    config_id=config_id, session_id=session_id, value=value
                )
                self.client.config_options = response.config_options
            return self.config_options
        except RequestError as exc:
            if exc.code == -32000:
                raise AcpError("acp_auth_required", "Sign in to the external ACP Agent.") from exc
            raise
        finally:
            self._initializing = False

    async def authenticate(self, method_id: str, *, binding: AcpRunBinding | None = None) -> None:
        if self.client.binding is not None or self._initializing or self._turn is not None:
            raise AcpError("acp_session_busy", "The ACP connection already has an active operation.")
        active = binding or AcpRunBinding()
        self.client.binding = active
        try:
            await self.connection.authenticate(method_id)
        finally:
            await self.client._unbind(active)

    async def logout(self) -> None:
        if self.client.binding is not None or self._initializing or self._turn is not None:
            raise AcpError("acp_session_busy", "The ACP connection already has an active operation.")
        if not self.capabilities.auth or self.capabilities.auth.logout is None:
            raise AcpError("acp_logout_unsupported", "The agent does not advertise logout.")
        active = AcpRunBinding()
        self.client.binding = active
        try:
            await self.connection.logout()
        finally:
            await self.client._unbind(active)

    @property
    def prompt_offered(self) -> bool:
        """Whether the latest prompt reached the transport write boundary."""
        return self._wire.prompt_offered

    @property
    def prompt_showed_progress(self) -> bool:
        """Whether the peer showed progress or returned a successful response."""
        return self._wire._prompt_progress

    @property
    def prompt_context_observed(self) -> bool:
        """Whether the peer returned a result or acted on the latest prompt."""
        return self._wire.prompt_context_observed

    @property
    def pending_context_reset(self) -> bool:
        """A completed root compaction invalidated the Host's context projection."""
        return self._wire.pending_context_reset

    def acknowledge_context_reset(self) -> None:
        """Acknowledge after resetting the Host's projection state between prompts."""
        self._wire.pending_context_reset = False

    async def prompt(
        self,
        content: Sequence[PromptBlock],
        *,
        binding: AcpRunBinding,
        context: Sequence[str] = (),
        epilogue: Sequence[str] = (),
    ) -> schema.PromptResponse:
        """Send one prompt with optional Host text before and after its content blocks."""
        # An overlapping attempt must preserve the active prompt's delivery evidence.
        if self._turn is None:
            self._wire.prompt_offered = False
            self._wire._prompt_progress = self._wire.prompt_context_observed = False
            self.prompt_rejected_before_progress = self._wire.prompt_rejected_before_progress = False
        session_id = self._idle_session()
        binding._prompt_revoked = asyncio.Event()
        self.client.binding = binding
        self.client._update_error = None
        self._turn = uuid4().hex
        self._wire.prompt_turn_id = self._turn if self._a13n_steering else None
        self._stopping = False
        initial_instructions = self._initial_instructions
        preamble = "\n\n".join(text for text in (*initial_instructions, *context) if text)
        trailing = "\n\n".join(text for text in epilogue if text)
        preamble_blocks = [schema.TextContentBlock(text=preamble)] if preamble else []
        epilogue_blocks = [schema.TextContentBlock(text=trailing)] if trailing else []
        self._initial_instructions = ()
        prompt_blocks = _separate_text_blocks([*preamble_blocks, *content, *epilogue_blocks])
        if self._a13n_steering:
            metadata: dict[str, Any] = {PROFILE: {"version": PROFILE_VERSION, "turnId": self._turn}}
        else:
            metadata = {}
        try:
            if binding.host_tools is not None:
                if self.client._bridge is None:
                    raise AcpError("acp_host_tools_unconfigured", "Open the ACP connection with a host tool bridge.")
                self.client._bridge._bind(binding.host_tools, self._turn, revoked=binding._prompt_revoked)
            response = await self.connection.prompt(session_id=session_id, prompt=prompt_blocks, **metadata)
            if self.client._update_error is not None:
                raise self.client._update_error
            return response
        except RequestError as exc:
            if exc.code == -32000:
                raise AcpError("acp_auth_required", "Sign in to the external ACP Agent.") from exc
            raise
        except asyncio.CancelledError:
            self._broken = True
            self.client._config_options_changed.set()
            self.client._revoke()
            if not self._stopping:
                with suppress(ConnectionError, TimeoutError):
                    async with context_free_timeout(2):
                        await self.connection.cancel(session_id)
            raise
        finally:
            try:
                # Join admitted callbacks before SDK shutdown can cancel their cleanup again.
                await self.client._unbind(binding)
                if binding.host_tools is not None:
                    self._wire.prompt_context_observed |= binding.host_tools._bridge._tool_call_started
                    await binding.host_tools._settle_prompt_memory(delivered=self.prompt_context_observed)
                if not self.prompt_context_observed:
                    self._initial_instructions = initial_instructions
                self.prompt_rejected_before_progress = (
                    self._wire.prompt_rejected_before_progress
                    and not self._stopping
                    and (binding.host_tools is None or not binding.host_tools._bridge._tool_call_started)
                )
            finally:
                if self._broken:
                    await self.connection.close()
                self._turn = None

    async def cancel(self) -> bool:
        if self._turn is None or self._stopping or self.session_id is None:
            return False
        self._stopping = True
        # Fence approvals and host-tool dispatch immediately, but keep observation through settlement.
        self.client._revoke()
        await self.connection.cancel(self.session_id)
        return True

    @property
    def supports_steering(self) -> bool:
        return self._a13n_steering or self._session_steering

    @property
    def supports_multimodal_steering(self) -> bool:
        return self._session_steering

    async def steer(self, content: Sequence[PromptBlock] | str) -> SteeringOutcome:
        if self._turn is None or self._stopping or self.session_id is None:
            return "not_delivered"
        if not self.supports_steering:
            return "unsupported"
        blocks = [schema.TextContentBlock(text=content)] if isinstance(content, str) else _separate_text_blocks(content)
        if not blocks:
            return "not_delivered"
        try:
            if self._session_steering:
                payload = [block.model_dump(by_alias=True, exclude_none=True) for block in blocks]
                result = await self.connection.ext_method(
                    "session/steering", {"sessionId": self.session_id, "prompt": payload}
                )
                match result.get("outcome"):
                    case "injected":
                        return "accepted"
                    case "promptRequired":
                        return "not_delivered"
                    case _:
                        return "unknown"
            if not all(isinstance(block, schema.TextContentBlock) for block in blocks):
                return "not_delivered"
            text = "".join(block.text for block in blocks if isinstance(block, schema.TextContentBlock))
            result = await self.connection.ext_method(
                "a13n/steer",
                {"sessionId": self.session_id, "turnId": self._turn, "inputId": uuid4().hex, "text": text},
            )
        except ConnectionError:
            return "unknown"
        except RequestError as exc:
            return "unsupported" if exc.code == -32601 else "unknown"
        match result.get("delivery"):
            case "accepted":
                return "accepted"
            case "not_delivered":
                return "not_delivered"
            case _:
                return "unknown"
