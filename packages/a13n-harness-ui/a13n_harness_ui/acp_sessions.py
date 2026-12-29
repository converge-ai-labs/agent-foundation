"""Harness UI ownership of resident outbound ACP sessions."""

from __future__ import annotations

import asyncio
import os
import shutil
from collections import OrderedDict
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator, Mapping, Sequence
from contextlib import AsyncExitStack, asynccontextmanager, contextmanager, nullcontext
from dataclasses import dataclass, field
from functools import partial
from pathlib import Path
from tempfile import TemporaryDirectory
from time import monotonic
from typing import TYPE_CHECKING, Literal

from a13n_harness.acp import AcpError, LocalStdioTransport
from a13n_logging import get_logger
from anyio import CancelScope
from pydantic import BaseModel, Field

from a13n_harness_ui.configuration import canonical_digest
from a13n_harness_ui.configuration.models import ACP_AGENT_PRESETS, AcpAgentPreset, AcpAgentResource
from a13n_harness_ui.errors import HarnessUiError, ThreadError
from a13n_harness_ui.surfaces import NewThreadDefaults, PeerSessionCost, PeerUsageCoverage, SurfaceModel, ThreadRole

if TYPE_CHECKING:
    from a13n_harness.acp import (
        AcpChannel,
        AcpEnvironmentClient,
        AcpHostToolBridge,
        AcpSessionRuntime,
        AcpSessionSetup,
        ConfigOption,
    )
    from acp import schema

    from a13n_harness_ui.acp_peer_display import PeerExtensionObserver
    from a13n_harness_ui.composition.models import ResolvedAcpNode, ResolvedRunComposition

# A short grace period for peers that publish their model selector after session setup.
MODEL_OPTION_GRACE_SECONDS = 0.5
# Let asynchronous option updates settle before declaring the catalog missing.
PROMPT_MODEL_OPTION_GRACE_SECONDS = 3.0
_CATALOG_UNAVAILABLE_MESSAGE = "The ACP Agent did not provide a model catalog. Check the agent service or network."
_CATALOG_RECOVERY_SECONDS = 60.0
_CATALOG_ATTEMPT_SECONDS = 15.0
_CATALOG_REOPEN_DELAYS = (0, 1, 2, 3)
_CATALOG_SNAPSHOT_LIMIT = 64
_CATALOG_SNAPSHOT_SECONDS = 900.0
ACP_LOCAL_START_SECONDS = 30
ACP_NPX_START_SECONDS = 180
ACP_SESSION_SETUP_SECONDS = 60
ACP_RPC_SECONDS = 15
ACP_CLOSE_SECONDS = 2
IDLE_SESSION_LIMIT = 16
PREVIEW_SESSION_LIMIT = 2
_IDLE_SESSION_SECONDS = 900.0
_CatalogKey = tuple[str, str, str]


class AcpCommand(SurfaceModel):
    name: str
    description: str
    hint: str | None = None


def acp_commands(runtime: AcpSessionRuntime) -> tuple[AcpCommand, ...] | None:
    commands = runtime.client.available_commands
    if commands is None:
        return None
    return tuple(
        AcpCommand(
            name=command.name, description=command.description, hint=command.input.root.hint if command.input else None
        )
        for command in commands
    )


class AcpSessionState(BaseModel):
    digest: str
    options_scope: str | None = Field(default=None, exclude_if=lambda value: value is None)
    thread_id: str | None = None
    session_id: str | None = None
    prompted: bool = True
    context_window: tuple[int, int] | None = None
    peer_reported_session_cost: PeerSessionCost | None = None
    peer_usage_coverage: PeerUsageCoverage | None = None
    peer_title: str | None = None
    commands: tuple[AcpCommand, ...] = ()
    options: dict[str, str | bool] = Field(default_factory=dict)
    option_labels: dict[str, str] = Field(default_factory=dict)
    display_option_ids: dict[Literal["model", "thinking"], str] = Field(default_factory=dict)
    explicit_options: frozenset[str] = frozenset()
    synced_messages: int = 0
    synced_message_key: str | None = None
    delivered_context: tuple[tuple[str, str | None, str], ...] = ()


class AcpOptionValue(SurfaceModel):
    value: str
    name: str
    description: str | None = None


class AcpOption(SurfaceModel):
    id: str
    name: str
    description: str | None = None
    category: str | None = None
    value: str | bool
    value_known: bool = True
    value_label: str | None = None
    choices: tuple[AcpOptionValue, ...] = ()

    @property
    def is_model(self) -> bool:
        return self.category == "model" or self.id == "model"


class AcpOptionChange(SurfaceModel):
    id: str
    value: str | bool


class AcpOptionsPreview(SurfaceModel):
    scope: str
    options: tuple[AcpOption, ...]
    commands: tuple[AcpCommand, ...] = ()
    selections: dict[str, str | bool] = Field(default_factory=dict)
    peer_model: AcpOptionValue | None = None


class AcpOptionSelection(SurfaceModel):
    scope: str
    values: dict[str, str | bool] = Field(default_factory=dict, max_length=64)
    labels: dict[str, str] = Field(default_factory=dict, max_length=64)
    roles: dict[Literal["model", "thinking"], str] = Field(default_factory=dict)


class AcpOptionPreviewChange(SurfaceModel):
    selection: AcpOptionSelection | None = None
    change: AcpOptionChange | None = None
    defaults: NewThreadDefaults | None = None


_ACP_NON_PEER_FIELDS = {"default_options", "description"}


def acp_options_scope(resource: AcpAgentResource, cwd: str | None) -> str:
    return canonical_digest({"resource": resource.model_dump(mode="json", exclude=_ACP_NON_PEER_FIELDS), "cwd": cwd})


def acp_session_digest(
    node: ResolvedAcpNode,
    cwd: str,
    additional_directories: tuple[str, ...],
    thread_files: Path | None,
    role: ThreadRole | None,
    composition: ResolvedRunComposition | None = None,
) -> str:
    # CodeAct changes Host tool policy without changing the peer's saved session identity.
    peer_node = node.model_copy(
        update={"capabilities": tuple(c for c in node.capabilities if c.capability != "codeact")}
    )
    payload = {
        "root": peer_node.model_dump(mode="json", exclude={"resource": _ACP_NON_PEER_FIELDS}),
        "cwd": cwd,
        "additional_directories": (*additional_directories, *((str(thread_files),) if thread_files else ())),
    }
    if composition is not None and composition.environment_bindings:
        payload["environment_bindings"] = [
            item.model_dump(mode="json", exclude={"device": {"name"}}) for item in composition.environment_bindings
        ]
        aliases = {item.selection.alias for item in composition.environment_bindings}
        payload["default_environment"] = (
            composition.default_environment if composition.default_environment in aliases else None
        )
    if role != "ordinary":
        payload["role"] = role
    return canonical_digest(payload)


# These variables belong to the Host's stdio MCP child, not the ACP executable.
_BRIDGE_ENVIRONMENT = frozenset({"A13N_ACP_MCP_URL", "A13N_ACP_MCP_TOKEN"})


def local_environment(environ: Mapping[str, str] | None = None) -> dict[str, str]:
    inherited = os.environ if environ is None else environ
    environment = {key: value for key, value in inherited.items() if key not in _BRIDGE_ENVIRONMENT}
    if os.name == "posix":
        user_bin = str(Path(environment.get("HOME") or Path.home()) / ".local" / "bin")
        path = environment.get("PATH", os.defpath).split(os.pathsep)
        if user_bin not in path and Path(user_bin).is_dir():
            environment["PATH"] = os.pathsep.join([*path, user_bin])
    return environment


_ACP_NPX_ADAPTERS: dict[AcpAgentPreset, str] = {
    "claude_code": "@agentclientprotocol/claude-agent-acp",
    "codex": "@agentclientprotocol/codex-acp",
}


AcpAvailability = Literal["installed", "npx_fallback", "missing"]


class AcpPresetView(SurfaceModel):
    id: AcpAgentPreset
    name: str
    executable: str | None = None
    detected_path: str | None = None
    args: tuple[str, ...] = ()
    availability: AcpAvailability | None = None
    install_url: str | None = None
    install_command: str | None = None


def _resolve_preset_command(
    preset: AcpAgentPreset, *, path: str, check_npx: bool = True
) -> tuple[tuple[str, ...], AcpAvailability, str | None]:
    executable, args = ACP_AGENT_PRESETS[preset]
    if detected := shutil.which(executable, path=path):
        return (executable, *args), "installed", detected
    if check_npx and (adapter := _ACP_NPX_ADAPTERS.get(preset)) is not None and (npx := shutil.which("npx", path=path)):
        return ("npx", "-y", adapter), "npx_fallback", npx
    return (executable, *args), "missing", None


def _resolve_resource_command(
    resource: AcpAgentResource, *, path: str, check_npx: bool = True
) -> tuple[tuple[str, ...], AcpAvailability | None, str | None]:
    if resource.command is not None or resource.preset == "custom":
        return resource.argv(), None, None
    argv, availability, resolved = _resolve_preset_command(resource.preset, path=path, check_npx=check_npx)
    if resource.args is not None:
        argv = (*argv, *resource.args) if availability == "npx_fallback" else (argv[0], *resource.args)
    return argv, availability, resolved


def acp_presets(*, check_npx: bool = True) -> tuple[AcpPresetView, ...]:
    path = local_environment().get("PATH", os.defpath)
    metadata: dict[AcpAgentPreset, tuple[str, str]] = {
        "antigravity": ("Antigravity", "https://antigravity.google/docs/getting-started?tab=cli"),
        "claude_code": ("Claude Code", "https://github.com/agentclientprotocol/claude-agent-acp"),
        "codex": ("Codex", "https://github.com/agentclientprotocol/codex-acp"),
        "gemini_cli": ("Gemini CLI", "https://github.com/google-gemini/gemini-cli"),
        "github_copilot": ("GitHub Copilot", "https://docs.github.com/en/copilot/how-tos/copilot-cli"),
        "opencode": ("OpenCode", "https://opencode.ai/docs/"),
        "goose": ("Goose", "https://goose-docs.ai/"),
        "kimi_cli": ("Kimi CLI", "https://github.com/MoonshotAI/kimi-code"),
    }
    views: list[AcpPresetView] = []
    for key in ACP_AGENT_PRESETS:
        (executable, *preset_args), availability, resolved = _resolve_preset_command(
            key, path=path, check_npx=check_npx
        )
        adapter = _ACP_NPX_ADAPTERS.get(key)
        views.append(
            AcpPresetView(
                id=key,
                name=metadata[key][0],
                executable=executable,
                detected_path=resolved if availability == "installed" else None,
                args=tuple(preset_args),
                availability=availability,
                install_url=metadata[key][1],
                install_command=f"npm install -g {adapter}" if adapter else None,
            )
        )
    views.append(AcpPresetView(id="custom", name="Custom ACP Agent"))
    return tuple(views)


def resolve_local_transport(
    resource: AcpAgentResource,
    cwd: str,
    *,
    environ: Mapping[str, str] | None = None,
    check_npx: bool = True,
) -> tuple[LocalStdioTransport, AcpAvailability]:
    environment = local_environment(environ)
    search_path = environment.get("PATH", os.defpath)
    (executable, *arguments), availability, resolved = _resolve_resource_command(
        resource, path=search_path, check_npx=check_npx
    )
    if availability is None:
        candidate = str(Path(cwd) / executable) if os.path.dirname(executable) else executable
        resolved = shutil.which(candidate, path=search_path)
        availability = "installed" if resolved else "missing"
    return LocalStdioTransport(resolved or executable, cwd, tuple(arguments), environment=environment), availability


def local_transport(
    resource: AcpAgentResource, cwd: str, *, environ: Mapping[str, str] | None = None
) -> LocalStdioTransport:
    return resolve_local_transport(resource, cwd, environ=environ)[0]


async def open_local_acp(
    resources: AsyncExitStack,
    transport: LocalStdioTransport,
    availability: AcpAvailability,
    *,
    client: AcpEnvironmentClient | None = None,
    host_tools: AcpHostToolBridge | None = None,
    capabilities: schema.ClientCapabilities | None = None,
    discovery: AcpModelDiscovery | None = None,
) -> AcpSessionRuntime:
    if availability == "missing":
        raise AcpError(
            "acp_executable_missing",
            "The ACP executable was not found on the Host. Check the command or install the CLI.",
        )
    from a13n_harness.acp import AcpSessionRuntime
    from acp import RequestError

    npx = availability == "npx_fallback"
    extended_start = npx and (discovery is None or discovery.attempt == 1)
    timeout = (
        ACP_NPX_START_SECONDS
        if extended_start
        else (discovery.remaining() if discovery is not None else ACP_LOCAL_START_SECONDS)
    )
    try:
        with discovery.outside_peer_budget() if extended_start and discovery is not None else nullcontext():
            async with asyncio.timeout(timeout):
                return await resources.enter_async_context(
                    AcpSessionRuntime.open(transport, client=client, host_tools=host_tools, capabilities=capabilities)
                )
    except TimeoutError as exc:
        raise AcpError(
            "acp_start_timeout",
            "The ACP adapter did not start in time. Check the Host's npm registry connection or install the adapter on the Host."
            if npx
            else "The ACP Agent did not start in time. Check the command on the Host and try again.",
        ) from exc
    except (OSError, RequestError) as exc:
        raise AcpError(
            "acp_launch_failed", "The ACP Agent could not start. Check the executable and arguments on the Host."
        ) from exc


@asynccontextmanager
async def acp_session_deadline(
    *, enabled: bool = True, timeout: float = ACP_SESSION_SETUP_SECONDS
) -> AsyncIterator[None]:
    try:
        async with asyncio.timeout(timeout if enabled else None):
            yield
    except TimeoutError as exc:
        raise AcpError(
            "acp_session_setup_timeout", "The ACP Agent started but did not open a session in time. Try again."
        ) from exc


def _model_config_option(runtime: AcpSessionRuntime) -> ConfigOption | None:
    # config_options includes the runtime's fallback for legacy models state.
    return next(
        (option for option in runtime.config_options if option.category == "model" or option.id == "model"), None
    )


def _model_id(value: str | bool) -> str | None:
    return (value.strip() or None) if isinstance(value, str) else None


def acp_current_model_id(runtime: AcpSessionRuntime) -> str | None:
    option = _model_config_option(runtime)
    return _model_id(option.current_value) if option is not None else None


def unbound_model_key(saved: AcpSessionState, runtime: AcpSessionRuntime) -> str | None:
    model = _model_config_option(runtime)
    key = saved.display_option_ids.get("model", model.id if model is not None else "model")
    if _model_id(saved.options.get(key, "")) and acp_current_model_id(runtime) is None:
        return key
    return None


def require_acp_model(
    runtime: AcpSessionRuntime, preset: AcpAgentPreset, discovery: AcpModelDiscovery, site: str
) -> None:
    if not runtime.connected:
        raise ConnectionError("The ACP option connection closed.")
    if acp_model_needs_discovery(acp_options(runtime), preset):
        discovery.log(runtime, preset, site, "acp_catalog_unavailable")
        raise _MissingCatalog(retryable=False)
    model = _model_config_option(runtime)
    if model is not None and _model_id(model.current_value) is None:
        discovery.log(runtime, preset, site, "acp_model_unavailable")
        raise AcpError("acp_model_unavailable", "The ACP Agent has no model selected. Choose a model before sending.")


def _has_model_catalog(options: Sequence[AcpOption]) -> bool:
    model = next((option for option in options if option.is_model), None)
    return model is not None and (
        _model_id(model.value) is not None or any(_model_id(choice.value) for choice in model.choices)
    )


def acp_model_needs_discovery(options: Sequence[AcpOption], preset: AcpAgentPreset) -> bool:
    return (preset == "antigravity" or any(option.is_model for option in options)) and not _has_model_catalog(options)


async def wait_for_model_catalog(runtime: AcpSessionRuntime, timeout: float | None = None) -> None:
    await runtime.wait_for_config_options(
        lambda options: _has_model_catalog(_project_options(options)),
        MODEL_OPTION_GRACE_SECONDS if timeout is None else timeout,
    )
    if not runtime.connected:
        raise ConnectionError("The ACP option connection closed.")


def can_reopen_for_missing_catalog(
    runtime: AcpSessionRuntime, *, channel: AcpChannel | None, saved_prompted: bool
) -> bool:
    if channel is not None or runtime.pending_context_reset:
        return False
    if not saved_prompted:
        return True
    peer = runtime.capabilities
    sessions = peer.session_capabilities
    return peer.load_session or (sessions is not None and sessions.resume is not None)


class _PreviewDisconnected(ConnectionError):
    """A reused preview disconnected before discovery finished."""


class _MissingCatalog(AcpError):
    def __init__(self, *, retryable: bool) -> None:
        super().__init__("acp_catalog_unavailable", _CATALOG_UNAVAILABLE_MESSAGE)
        self.retryable = retryable


@dataclass(slots=True)
class AcpModelDiscovery:
    """One pre-prompt admission's catalog recovery budget."""

    thread_id: str | None = None
    run_id: str | None = None
    branch: str = "resident"
    attempt: int = field(init=False, default=0)
    _deadline: float = field(init=False, default=0)
    _attempt_deadline: float = field(init=False, default=0)

    def remaining(self) -> float:
        return max(0, min(self._deadline, self._attempt_deadline) - monotonic())

    @contextmanager
    def outside_peer_budget(self) -> Iterator[None]:
        """Exclude Host work from both the attempt and recovery deadlines."""
        start = monotonic()
        try:
            yield
        finally:
            elapsed = monotonic() - start
            self._deadline += elapsed
            self._attempt_deadline += elapsed

    async def open[T](self, stack: AsyncExitStack, prepare: Callable[[AsyncExitStack], Awaitable[T]]) -> T:
        self._deadline = monotonic() + _CATALOG_RECOVERY_SECONDS
        for self.attempt, delay in enumerate(_CATALOG_REOPEN_DELAYS, start=1):
            if delay:
                await asyncio.sleep(delay)
            self._attempt_deadline = monotonic() + _CATALOG_ATTEMPT_SECONDS
            try:
                async with AsyncExitStack() as resources:
                    result = await prepare(resources)
                    await stack.enter_async_context(resources.pop_all())
                    return result
            except (_MissingCatalog, _PreviewDisconnected) as exc:
                has_next = self.attempt < len(_CATALOG_REOPEN_DELAYS)
                if (
                    (isinstance(exc, _MissingCatalog) and not exc.retryable)
                    or not has_next
                    or monotonic() + _CATALOG_REOPEN_DELAYS[self.attempt] >= self._deadline
                ):
                    raise
                get_logger(__name__).info(
                    "acp_catalog_reopen",
                    extra={
                        "thread_id": self.thread_id,
                        "run_id": self.run_id,
                        "attempt": self.attempt,
                        "open_method": self.branch,
                        "retire_reason": "catalog_missing" if isinstance(exc, _MissingCatalog) else "disconnected",
                    },
                )
        raise AssertionError("unreachable catalog recovery state")

    def log(self, runtime: AcpSessionRuntime, preset: AcpAgentPreset, site: str, event: str) -> None:
        model = next((option for option in acp_options(runtime) if option.is_model), None)
        get_logger(__name__).info(
            event,
            extra={
                "thread_id": self.thread_id,
                "run_id": self.run_id,
                "attempt": self.attempt,
                "open_method": self.branch,
                "guard_site": site,
                "preset": preset,
                "current_model_present": acp_current_model_id(runtime) is not None,
                "choices_count": len(model.choices) if model else 0,
            },
        )

    async def require_catalog(
        self,
        runtime: AcpSessionRuntime,
        preset: AcpAgentPreset,
        *,
        channel: AcpChannel | None = None,
        saved_prompted: bool = False,
        probe_optional: bool = False,
        required: bool = False,
    ) -> None:
        def missing() -> bool:
            options = acp_options(runtime)
            return not _has_model_catalog(options) if required else acp_model_needs_discovery(options, preset)

        if probe_optional and not missing():
            await wait_for_model_catalog(runtime, min(MODEL_OPTION_GRACE_SECONDS, self.remaining()))
        if missing():
            await wait_for_model_catalog(runtime, min(PROMPT_MODEL_OPTION_GRACE_SECONDS, self.remaining()))
        if missing():
            self.log(runtime, preset, "discovery", "acp_catalog_missing")
            raise _MissingCatalog(
                retryable=can_reopen_for_missing_catalog(runtime, channel=channel, saved_prompted=saved_prompted)
            )


def acp_display_option_ids(options: Sequence[AcpOption]) -> dict[Literal["model", "thinking"], str]:
    roles: dict[Literal["model", "thinking"], str] = {}
    model = next((item for item in options if item.is_model), None)
    if model is not None:
        roles["model"] = model.id
    thinking = next(
        (
            item
            for item in options
            if item.category == "thought_level" or item.id in {"thought_level", "reasoning_effort"}
        ),
        None,
    )
    if thinking is not None:
        roles["thinking"] = thinking.id
    return roles


def acp_option_labels(options: Sequence[AcpOption]) -> dict[str, str]:
    labels: dict[str, str] = {}
    for option in options:
        if not isinstance(option.value, str) or not option.value.strip():
            continue
        label = next(
            (choice.name.strip() for choice in option.choices if choice.value == option.value and choice.name.strip()),
            None,
        )
        if label is not None:
            labels[option.id] = label
    return labels


def acp_options(runtime: AcpSessionRuntime) -> tuple[AcpOption, ...]:
    return _project_options(runtime.config_options)


def _project_options(options: Sequence[ConfigOption]) -> tuple[AcpOption, ...]:
    from acp import schema

    return tuple(
        AcpOption(
            id=item.id,
            name=item.name,
            description=item.description,
            category=item.category,
            value=item.current_value,
            choices=tuple(
                AcpOptionValue(value=value.value, name=value.name, description=value.description)
                for choice in item.options
                for value in (choice.options if isinstance(choice, schema.SessionConfigSelectGroup) else (choice,))
            )
            if isinstance(item, schema.SessionConfigOptionSelect)
            else (),
        )
        for item in options
    )


def _option_offers(option: AcpOption, value: str | bool) -> bool:
    if isinstance(value, bool):
        return isinstance(option.value, bool)
    return bool(value) and any(choice.value == value for choice in option.choices)


async def restore_side_acp_options(runtime: AcpSessionRuntime, desired: Mapping[str, str | bool]) -> None:
    if not desired:
        return

    def available(values: Mapping[str, str | bool], *, model_first: bool = False) -> bool:
        options = {option.id: option for option in acp_options(runtime)}
        if model_first and (model := next((option for option in options.values() if option.is_model), None)):
            if model.id in values:
                values = {model.id: values[model.id]}
        return all(
            (option := options.get(key)) is not None and (option.value == value or _option_offers(option, value))
            for key, value in values.items()
        )

    await runtime.wait_for_config_options(lambda _: available(desired, model_first=True), MODEL_OPTION_GRACE_SECONDS)
    model = next((option for option in acp_options(runtime) if option.is_model and option.id in desired), None)
    remaining = dict(desired)
    if model is not None:
        value = remaining.pop(model.id)
        await apply_acp_options(
            runtime, defaults={}, overrides={model.id: value}, strict=frozenset(), fail_on_timeout=True
        )
        await runtime.wait_for_config_options(lambda _: available(remaining), MODEL_OPTION_GRACE_SECONDS)
    await apply_acp_options(runtime, defaults={}, overrides=remaining, strict=frozenset(), fail_on_timeout=True)


async def apply_acp_options(
    runtime: AcpSessionRuntime,
    *,
    defaults: Mapping[str, str | bool],
    overrides: Mapping[str, str | bool],
    strict: frozenset[str],
    discovery: AcpModelDiscovery | None = None,
    require_catalog: Callable[[], Awaitable[None]] | None = None,
    fail_on_timeout: bool = False,
) -> None:
    from acp import RequestError

    desired = {**defaults, **overrides}
    options = {option.id: option for option in acp_options(runtime)}
    for key in sorted(desired, key=lambda key: not (key in options and options[key].is_model)):
        value = desired[key]
        option = options.get(key)
        if option is not None and option.value == value:
            continue
        error = None
        if option is not None and _option_offers(option, value):
            try:
                timeout = min(ACP_RPC_SECONDS, discovery.remaining()) if discovery is not None else ACP_RPC_SECONDS
                async with acp_session_deadline(timeout=timeout) if discovery is not None else asyncio.timeout(timeout):
                    await runtime.set_config_option(key, value)
            except (AcpError, RequestError, TimeoutError) as exc:
                if (
                    (fail_on_timeout and isinstance(exc, TimeoutError))
                    or (isinstance(exc, AcpError) and exc.code in {"acp_auth_required", "acp_session_setup_timeout"})
                    or (isinstance(exc, RequestError) and exc.code == RequestError.auth_required().code)
                ):
                    raise
                if not runtime.connected:
                    raise ConnectionError("The ACP option connection closed.") from exc
                error = exc
            else:
                if require_catalog is not None:
                    # A successful write can publish the replacement catalog asynchronously.
                    await require_catalog()
            options = {option.id: option for option in acp_options(runtime)}
            if error is None and (current := options.get(key)) is not None and current.value == value:
                continue
        if key in strict:
            raise AcpError(
                "acp_option_invalid", "The ACP Agent could not confirm the selected options. Select them again."
            ) from error
        get_logger(__name__).warning("ACP Agent could not apply option %r; using the peer's current value", key)
    if any(key not in options or options[key].value != desired.get(key) for key in strict):
        raise AcpError("acp_option_invalid", "The ACP Agent could not confirm the selected options. Select them again.")


def _peer_model(runtime: AcpSessionRuntime) -> AcpOptionValue | None:
    for option in acp_options(runtime):
        if option.is_model and isinstance(option.value, str) and option.value:
            return next(
                (choice for choice in option.choices if choice.value == option.value),
                AcpOptionValue(value=option.value, name=option.value),
            )
    return None


@dataclass(slots=True)
class _Resident:
    digest: str
    catalog_key: _CatalogKey
    runtime: AcpSessionRuntime
    host_tools: AcpHostToolBridge
    resources: AsyncExitStack
    advertised_tools: frozenset[str] | None = None
    policy_digest: str | None = None
    schedule_tools: bool = False
    catalog_generation: int = 0
    unrestored_options: frozenset[str] = frozenset()
    settled: bool = False
    observe_extension: PeerExtensionObserver | None = None
    usage_coverage: PeerUsageCoverage | None = None

    @property
    def options_scope(self) -> str:
        return self.catalog_key[1]

    @property
    def recoverable(self) -> bool:
        if not self.settled or not self.runtime.connected or self.runtime.session_id is None or self.unrestored_options:
            return False
        if self.runtime.pending_context_reset:
            return False  # The next prompt must consume the context invalidation.
        peer = self.runtime.capabilities
        session = peer.session_capabilities
        return bool(peer.load_session or (session and session.resume is not None))


@dataclass(slots=True)
class _ThreadSession:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    resident: _Resident | None = None
    last_used: float = field(default_factory=monotonic)

    async def retire(self, reason: str, discovery: AcpModelDiscovery) -> None:
        if self.resident is not None:
            resident, self.resident = self.resident, None
            get_logger(__name__).info(
                "acp_session_retired",
                extra={
                    "thread_id": discovery.thread_id,
                    "run_id": discovery.run_id,
                    "attempt": discovery.attempt,
                    "open_method": discovery.branch,
                    "retire_reason": reason,
                    "last_used_age": round(monotonic() - self.last_used, 2),
                },
            )
            await resident.resources.aclose()


@dataclass(slots=True)
class _PreviewResident:
    setup: AcpSessionSetup
    runtime: AcpSessionRuntime
    resources: AsyncExitStack
    applied: dict[str, str | bool] = field(default_factory=dict)
    peer_model: AcpOptionValue | None = None
    needs_reset: bool = False
    baseline: bool = False

    async def reset(self, setup: AcpSessionSetup, discovery: AcpModelDiscovery) -> bool:
        from acp import RequestError

        try:
            async with acp_session_deadline(timeout=discovery.remaining()):
                try:
                    async with asyncio.timeout(ACP_CLOSE_SECONDS):
                        if not await self.runtime.close_session():
                            return False
                except TimeoutError:
                    return False
                await self.runtime.open_session(setup)
        except AcpError as exc:
            if exc.code in {"acp_auth_required", "acp_option_invalid", "acp_session_setup_timeout"}:
                raise
            return False
        except (RequestError, OSError):
            return False
        self.applied.clear()
        self.peer_model = _peer_model(self.runtime)
        self.needs_reset = False
        return True


@dataclass(slots=True)
class _PreviewSession:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    resident: _PreviewResident | None = None
    last_used: float = field(default_factory=monotonic)
    users: int = 0

    @asynccontextmanager
    async def use(self) -> AsyncIterator[None]:
        # A queued request still owns a place when the lock hands off its holder.
        self.users += 1
        try:
            async with self.lock:
                yield
        finally:
            self.users -= 1

    async def retire(self) -> None:
        if self.resident is not None:
            resident, self.resident = self.resident, None
            with CancelScope(shield=True):
                await resident.resources.aclose()


def _catalog_key(resource: AcpAgentResource, cwd: str | None) -> _CatalogKey:
    return resource.id, acp_options_scope(resource, cwd), canonical_digest(resource.default_options)


def _catalog_schema(options: Sequence[AcpOption]) -> tuple[AcpOption, ...]:
    return tuple(
        option.model_copy(update={"value": False if isinstance(option.value, bool) else "", "value_known": False})
        for option in options
    )


class AcpSessions:
    """Own resident connections and share only read-only catalog metadata."""

    def __init__(self, on_options_change: Callable[[str | None], None] | None = None) -> None:
        self._threads: dict[str, _ThreadSession] = {}
        self._previews: dict[_CatalogKey, _PreviewSession] = {}
        self._catalogs: OrderedDict[tuple[_CatalogKey, str | None], tuple[float, tuple[AcpOption, ...]]] = OrderedDict()
        self._catalog_loads: dict[tuple[_CatalogKey, str | None], asyncio.Task[tuple[AcpOption, ...]]] = {}
        self._catalog_generation = 0
        self._on_options_change = on_options_change
        self._closed = False

    def _remember_catalog(
        self, key: _CatalogKey, options: tuple[AcpOption, ...], generation: int, *, baseline: bool = False
    ) -> None:
        if generation != self._catalog_generation or not _has_model_catalog(options):
            return
        model = next(option for option in options if option.is_model)
        schema = _catalog_schema(options)
        expires = monotonic() + _CATALOG_SNAPSHOT_SECONDS
        model_id = _model_id(model.value)
        if model_id is not None:
            slot = (key, canonical_digest(model_id))
            self._catalogs[slot] = (expires, schema)
            self._catalogs.move_to_end(slot)
        if baseline:
            self._catalogs[key, None] = (expires, schema)
            self._catalogs.move_to_end((key, None))
        while len(self._catalogs) > _CATALOG_SNAPSHOT_LIMIT:
            self._catalogs.popitem(last=False)

    def _cached_catalog(self, key: _CatalogKey, model: str | None) -> tuple[AcpOption, ...] | None:
        slot = (key, canonical_digest(model) if model is not None else None)
        if (cached := self._catalogs.get(slot)) is not None and cached[0] > monotonic():
            self._catalogs.move_to_end(slot)
            return cached[1]
        self._catalogs.pop(slot, None)
        return None

    async def catalog_options(
        self, resource: AcpAgentResource, cwd: str | None, saved: AcpSessionState | None
    ) -> tuple[AcpOption, ...]:
        key = _catalog_key(resource, cwd)
        model_key = saved.display_option_ids.get("model", "model") if saved else "model"
        model = _model_id(saved.options.get(model_key, "")) if saved else None
        options = self._cached_catalog(key, model)
        if options is None:
            slot = (key, canonical_digest(model) if model is not None else None)
            load = self._catalog_loads.get(slot)
            if load is None:

                async def discover() -> tuple[AcpOption, ...]:
                    try:
                        preview = await self.preview_options(
                            resource, cwd, saved_model=(model_key, model) if model is not None else None
                        )
                        options = preview.options
                        selector = next((item for item in options if item.is_model), None)
                        if model is not None and (selector is None or _model_id(selector.value) != model):
                            options = (selector,) if selector is not None else ()
                        return _catalog_schema(options)
                    finally:
                        if self._catalog_loads.get(slot) is asyncio.current_task():
                            del self._catalog_loads[slot]

                load = self._catalog_loads[slot] = asyncio.create_task(discover())
                # A disconnected waiter must neither cancel discovery nor leave its error unobserved.
                load.add_done_callback(lambda task: task.exception() if not task.cancelled() else None)
            try:
                options = await asyncio.shield(load)
            except asyncio.CancelledError:
                caller = asyncio.current_task()
                if not load.cancelled() or (caller is not None and caller.cancelling()):
                    raise
                raise HarnessUiError("The ACP preview configuration changed.", code="acp_session_unavailable") from None
        if saved is None:
            return options
        merged = []
        for option in options:
            saved_key = model_key if option.is_model and model is not None else option.id
            if saved_key in saved.options:
                option = option.model_copy(
                    update={
                        "value": saved.options[saved_key],
                        "value_known": True,
                        "value_label": saved.option_labels.get(saved_key),
                    }
                )
            merged.append(option)
        return tuple(merged)

    async def preview_options(
        self,
        resource: AcpAgentResource,
        cwd: str | None,
        request: AcpOptionPreviewChange | None = None,
        *,
        saved_model: tuple[str, str] | None = None,
    ) -> AcpOptionsPreview:
        scope = acp_options_scope(resource, cwd)
        key = _catalog_key(resource, cwd)
        generation = self._catalog_generation
        selection = request.selection if request is not None else None
        change = request.change if request is not None else None
        if (selection is not None and selection.scope != scope) or (change is not None and selection is None):
            raise HarnessUiError(
                "The ACP Agent or workspace changed. Select its options again.", code="acp_option_invalid"
            )
        selections = selection.values if selection is not None else {}
        target = {**selections, change.id: change.value} if change is not None else selections

        while True:
            if self._closed or generation != self._catalog_generation:
                raise HarnessUiError("The ACP preview configuration changed.", code="acp_session_unavailable")
            entry = self._previews.setdefault(key, _PreviewSession())
            try:
                async with entry.use():
                    if self._closed:
                        raise HarnessUiError("The ACP session owner is closed.", code="acp_session_unavailable")
                    if self._previews.get(key) is not entry:
                        continue
                    try:
                        result = await self._read_preview(
                            entry, key, resource, cwd, target, change, generation, saved_model
                        )
                        if not _has_model_catalog(result.options):
                            await entry.retire()
                    except AcpError as exc:
                        resident = entry.resident
                        keep = (
                            exc.code == "acp_option_invalid"
                            and resident is not None
                            and _has_model_catalog(acp_options(resident.runtime))
                        )
                        if not keep:
                            await entry.retire()
                        raise
                    except BaseException:
                        await entry.retire()
                        raise
                    finally:
                        if entry.resident is None and self._previews.get(key) is entry:
                            del self._previews[key]
                        else:
                            entry.last_used = monotonic()
            except AcpError as exc:
                await self.prune_idle_previews(keep=key)
                raise HarnessUiError(str(exc), code=exc.code) from exc
            if entry.resident is not None:
                await self.prune_idle_previews(keep=key)
            return result

    async def _read_preview(
        self,
        entry: _PreviewSession,
        key: _CatalogKey,
        resource: AcpAgentResource,
        cwd: str | None,
        target: dict[str, str | bool],
        change: AcpOptionChange | None,
        generation: int,
        saved_model: tuple[str, str] | None,
    ) -> AcpOptionsPreview:
        from a13n_harness.acp import AcpEnvironmentClient, AcpSessionSetup
        from acp import RequestError

        def make_client() -> AcpEnvironmentClient:
            def options_changed() -> None:
                current = entry.resident
                if (
                    current is not None
                    and current.runtime.client is client
                    and current.runtime.session_idle
                    and not entry.lock.locked()
                ):
                    self._remember_catalog(key, acp_options(current.runtime), generation, baseline=current.baseline)
                    if self._on_options_change is not None:
                        self._on_options_change(None)

            client = AcpEnvironmentClient(on_config_options_change=options_changed)
            return client

        defaults = resource.default_options
        overrides = dict([saved_model]) if saved_model is not None else target
        desired = {**defaults, **overrides}
        discovery = AcpModelDiscovery(branch="preview")

        async def discover(resources: AsyncExitStack) -> AcpOptionsPreview:
            current = entry.resident
            try:
                probe_optional = True
                if current is not None:
                    model = next((option for option in acp_options(current.runtime) if option.is_model), None)
                    # Reapply model-dependent defaults on a clean session after a model change.
                    changing_model = model is not None and model.id in overrides and overrides[model.id] != model.value
                    reusable = (
                        not current.needs_reset
                        and not (defaults and changing_model)
                        and all(desired.get(key) == value for key, value in current.applied.items())
                    )
                    if not current.runtime.connected or (
                        not reusable and not await current.reset(current.setup, discovery)
                    ):
                        await entry.retire()
                        current = None
                    probe_optional = not reusable
                if current is None:
                    setup = AcpSessionSetup(
                        cwd=cwd or resources.enter_context(TemporaryDirectory(prefix="a13n-acp-preview-"))
                    )
                    transport, availability = resolve_local_transport(resource, setup.cwd)
                    runtime = await open_local_acp(
                        resources, transport, availability, client=make_client(), discovery=discovery
                    )
                    async with acp_session_deadline(timeout=discovery.remaining()):
                        await runtime.open_session(setup)
                else:
                    runtime = current.runtime
                await discovery.require_catalog(runtime, resource.preset, probe_optional=probe_optional)
                peer_model = _peer_model(runtime)
                model = next((option for option in acp_options(runtime) if option.is_model), None)
                require_catalog = partial(
                    discovery.require_catalog, runtime, resource.preset, required=model is not None
                )
                if desired:
                    strict = frozenset({change.id}) if change and model and change.id == model.id else frozenset(target)
                    if current is not None:
                        current.needs_reset = True
                    try:
                        await apply_acp_options(
                            runtime,
                            defaults=defaults,
                            overrides=overrides,
                            strict=strict,
                            discovery=discovery,
                            require_catalog=require_catalog,
                        )
                    except AcpError as exc:
                        if exc.code != "acp_option_invalid" or change is not None:
                            raise
                        options = acp_options(runtime)
                        # An optional selector can arrive after the first preview read.
                        if (
                            model is not None
                            or any(option.is_model for option in options)
                            or target.keys() <= {option.id for option in options}
                        ):
                            raise
                if not runtime.connected:
                    raise ConnectionError("The ACP preview connection closed.")
                await require_catalog()
            except _MissingCatalog:
                await entry.retire()
                raise
            except (RequestError, OSError) as exc:
                if current is not None and not current.runtime.connected:
                    await entry.retire()
                    raise _PreviewDisconnected() from exc
                raise

            if current is None:
                current = entry.resident = _PreviewResident(setup, runtime, resources.pop_all(), peer_model=peer_model)
            options = acp_options(runtime)
            current.applied = {item.id: item.value for item in options if desired.get(item.id) == item.value}
            current.needs_reset = False
            current.baseline = not overrides
            self._remember_catalog(key, options, generation, baseline=current.baseline)
            return AcpOptionsPreview(
                scope=key[1],
                options=options,
                commands=acp_commands(runtime) or (),
                selections={key: value for key, value in current.applied.items() if key in target},
                peer_model=current.peer_model,
            )

        try:
            async with AsyncExitStack() as resources:
                return await discovery.open(resources, discover)
        except (RequestError, OSError) as exc:
            raise HarnessUiError("Could not read the external ACP options.", code="acp_session_unavailable") from exc

    async def prune_idle_previews(self, *, keep: _CatalogKey | None = None) -> None:
        candidates = sorted(
            (entry.last_used, scope, entry)
            for scope, entry in self._previews.items()
            if scope != keep and not entry.users
        )
        for last_used, scope, entry in candidates:
            if len(self._previews) <= PREVIEW_SESSION_LIMIT and monotonic() - last_used < _IDLE_SESSION_SECONDS:
                break
            if self._previews.get(scope) is entry and not entry.users and entry.last_used == last_used:
                await self.retire_preview(scope)

    async def retire_preview(self, scope: _CatalogKey) -> None:
        if (entry := self._previews.get(scope)) is not None:
            async with entry.use():
                if self._previews.get(scope) is entry:
                    await entry.retire()
                    del self._previews[scope]

    async def clear_previews(self) -> None:
        self._catalog_generation += 1
        self._catalogs.clear()
        loads, self._catalog_loads = self._catalog_loads, {}
        previews, self._previews = self._previews, {}
        for load in loads.values():
            load.cancel()

        async def retire(entry: _PreviewSession) -> None:
            async with entry.use():
                await entry.retire()

        await asyncio.gather(*loads.values(), return_exceptions=True)
        await asyncio.gather(*(retire(entry) for entry in previews.values()))

    @asynccontextmanager
    async def lease(
        self,
        *,
        thread_id: str,
        digest: str,
        resource: AcpAgentResource,
        cwd: str,
        saved_session_id: str | None,
        saved_prompted: bool,
        saved_explicit_options: frozenset[str],
        discovery: AcpModelDiscovery,
        channel: AcpChannel | None = None,
        interactive: bool = False,
        schedule_tools: bool = False,
        scratch: bool = False,
    ) -> AsyncIterator[tuple[_Resident, Callable[[frozenset[str], str | None], Awaitable[_Resident]]]]:
        from a13n_harness.acp import AcpEnvironmentClient, AcpHostToolBridge, AcpSessionRuntime
        from acp import schema

        from a13n_harness_ui.acp_peer_display import client_metadata, profile_enabled

        if self._closed:
            raise AcpError("acp_sessions_closed", "The ACP session owner is closed.")
        key = _catalog_key(resource, None if scratch else cwd)
        entry = self._threads.setdefault(thread_id, _ThreadSession())
        async with entry.lock:
            if self._closed or self._threads.get(thread_id) is not entry:
                raise AcpError("acp_session_retired", "The ACP session was retired before admission.")
            resident = entry.resident
            if resident is not None:
                reason = None
                if resident.digest != digest or resident.runtime.session_id != saved_session_id:
                    reason = "session_mismatch"
                elif not resident.runtime.connected:
                    reason = "disconnected"
                # Preserve the Schedule refresh for supplied channels; other catalog
                # refreshes can only restart an adapter the Host launched itself.
                elif (
                    channel is not None
                    and schedule_tools
                    and not resident.schedule_tools
                    and (not saved_prompted or resident.recoverable)
                ):
                    reason = "schedule_tools_added"
                if reason is not None:
                    await entry.retire(reason, discovery)
                    resident = None

            async def open_resident(bridge: AcpHostToolBridge) -> _Resident:
                generation = self._catalog_generation

                def options_changed() -> None:
                    current = entry.resident
                    if current is not None and current.runtime.client is client:
                        self._remember_catalog(key, acp_options(current.runtime), current.catalog_generation)
                        if self._on_options_change is not None:
                            self._on_options_change(thread_id)

                async def extension_received(method: str, params: dict) -> None:
                    current = entry.resident
                    if (
                        current is not None
                        and current.runtime.client is client
                        and current.observe_extension is not None
                        and client.binding is not None
                        and params.get("sessionId") == client.session_id
                        and profile_enabled(current.runtime)
                    ):
                        await current.observe_extension(method, params)

                client = AcpEnvironmentClient(
                    on_config_options_change=options_changed, on_ext_notification=extension_received
                )
                async with AsyncExitStack() as resources:
                    capabilities = schema.ClientCapabilities(
                        field_meta=client_metadata(),
                        plan=schema.PlanCapabilities(),
                        fs=schema.FileSystemCapabilities(read_text_file=True, write_text_file=True),
                        terminal=True,
                        session=schema.ClientSessionCapabilities(
                            compaction=schema.CompactionCapabilities(),
                            notices=schema.NoticeCapabilities(),
                        ),
                        subagents=schema.SubagentCapabilities(),
                        elicitation=(
                            schema.ElicitationCapabilities(
                                form=schema.ElicitationFormCapabilities(), url=schema.ElicitationUrlCapabilities()
                            )
                            if interactive
                            else None
                        ),
                    )
                    if channel is None:
                        transport, availability = resolve_local_transport(resource, cwd)
                        runtime = await open_local_acp(
                            resources,
                            transport,
                            availability,
                            client=client,
                            host_tools=bridge,
                            capabilities=capabilities,
                            discovery=discovery,
                        )
                    else:
                        runtime = await resources.enter_async_context(
                            AcpSessionRuntime.open(
                                channel, client=client, host_tools=bridge, same_network=False, capabilities=capabilities
                            )
                        )
                    entry.resident = _Resident(
                        digest,
                        key,
                        runtime,
                        bridge,
                        resources.pop_all(),
                        schedule_tools=schedule_tools,
                        catalog_generation=generation,
                    )
                    return entry.resident

            active = resident or await open_resident(AcpHostToolBridge(()))

            async def refresh_tools(tool_names: frozenset[str], policy_digest: str | None = None) -> _Resident:
                nonlocal active
                # Peers may cache setup and active discovery. Reopen on any tool
                # addition, or when a configuration/Connector policy change removes
                # tools; transient per-turn withholding (e.g. non-interactive
                # follow-ups omitting Schedule tools) stays on the resident session
                # and is fenced by the active Run scope.
                if active.advertised_tools is None:
                    return active
                added = not tool_names.issubset(active.advertised_tools)
                removed_by_policy = (
                    policy_digest is not None
                    and active.policy_digest is not None
                    and policy_digest != active.policy_digest
                    and (
                        not active.advertised_tools.issubset(tool_names)
                        or not active.host_tools.advertised_tool_names.issubset(tool_names)
                    )
                )
                if (
                    channel is None
                    and (added or removed_by_policy)
                    and (active.recoverable if saved_prompted else not saved_explicit_options)
                ):
                    bridge = active.host_tools  # The prepared scope is bound to this bridge.
                    await entry.retire("host_tools_added" if added else "host_tools_changed", discovery)
                    active = await open_resident(bridge)
                return active

            retire_reason = None
            try:
                yield active, refresh_tools
            except BaseException as exc:
                # A rejected attachment never reaches the peer. Other failures
                # may have changed the external session, so retire the connection.
                keep = (isinstance(exc, AcpError) and exc.code == "acp_input_unsupported") or (
                    isinstance(exc, _MissingCatalog) and not exc.retryable
                )
                if not keep:
                    retire_reason = "catalog_missing" if isinstance(exc, _MissingCatalog) else "failed"
                raise
            finally:
                current = entry.resident
                if current is not None:
                    if current.runtime.connected:
                        self._remember_catalog(key, acp_options(current.runtime), current.catalog_generation)
                    if retire_reason is not None:
                        await entry.retire(retire_reason, discovery)
                    current.observe_extension = None
                entry.last_used = monotonic()

    def disconnected_candidates(self) -> list[str]:
        return [
            thread_id
            for thread_id, entry in self._threads.items()
            if not entry.lock.locked() and entry.resident is not None and not entry.resident.runtime.connected
        ]

    def idle_candidates(self) -> list[str]:
        idle = sorted(
            (entry.last_used, thread_id)
            for thread_id, entry in self._threads.items()
            if not entry.lock.locked() and entry.resident is not None and entry.resident.recoverable
        )
        return [thread_id for _, thread_id in idle]

    def idle_expired(self, thread_id: str) -> bool:
        entry = self._threads.get(thread_id)
        return entry is not None and monotonic() - entry.last_used >= _IDLE_SESSION_SECONDS

    async def retire_idle(self, thread_id: str, saved: AcpSessionState | None = None, *, force: bool = False) -> bool:
        entry = self._threads.get(thread_id)
        if entry is None or entry.lock.locked():
            return False
        async with entry.lock:
            resident = entry.resident
            if resident is None:
                return False
            disconnected = not resident.runtime.connected
            if not disconnected and (
                saved is None
                or not resident.recoverable
                or (not force and monotonic() - entry.last_used < _IDLE_SESSION_SECONDS)
                or resident.digest != saved.digest
                or resident.runtime.session_id != saved.session_id
                # Session/new is used before the first prompt. A user-selected option
                # may not be available on the new peer, so keep that resident pinned.
                or (not saved.prompted and saved.explicit_options)
                or {option.id: option.current_value for option in resident.runtime.config_options} != saved.options
            ):
                return False
            with CancelScope(shield=True):
                await entry.retire("disconnected" if disconnected else "idle", AcpModelDiscovery(thread_id))
                if self._threads.get(thread_id) is entry:
                    del self._threads[thread_id]
            return True

    def touch(self, thread_id: str) -> None:
        if (entry := self._threads.get(thread_id)) is not None:
            entry.last_used = monotonic()

    def matches(self, thread_id: str, digest: str, session_id: str | None) -> bool:
        entry = self._threads.get(thread_id)
        resident = entry.resident if entry is not None else None
        return (
            session_id is not None
            and resident is not None
            and resident.digest == digest
            and resident.runtime.connected
            and resident.runtime.session_id == session_id
        )

    def live_options(self, thread_id: str, *, scope: str | None = None) -> tuple[AcpOption, ...] | None:
        """Return the authoritative live catalog, including an empty catalog."""
        entry = self._threads.get(thread_id)
        resident = entry.resident if entry is not None else None
        if (
            resident is None
            or not resident.runtime.connected
            or (scope is not None and scope != resident.options_scope)
        ):
            return None
        return acp_options(resident.runtime)

    def options(self, thread_id: str, *, scope: str | None = None) -> tuple[AcpOption, ...]:
        return self.live_options(thread_id, scope=scope) or ()

    def commands(self, thread_id: str, *, scope: str) -> tuple[AcpCommand, ...] | None:
        entry = self._threads.get(thread_id)
        resident = entry.resident if entry is not None else None
        if resident is None or scope != resident.options_scope or not resident.runtime.connected:
            return None
        return acp_commands(resident.runtime)

    def live_context_window(self, thread_id: str) -> tuple[bool, tuple[int, int] | None]:
        """Return (authoritative, context_window) from a connected live resident."""
        entry = self._threads.get(thread_id)
        resident = entry.resident if entry is not None else None
        if resident is None or not resident.runtime.connected:
            return False, None
        client = resident.runtime.client
        if client.context_window_version == 0 and client.context_window is None:
            return False, None
        return True, client.context_window

    def live_peer_usage(self, thread_id: str) -> tuple[PeerSessionCost | None, PeerUsageCoverage | None, str | None]:
        entry = self._threads.get(thread_id)
        resident = entry.resident if entry is not None else None
        if resident is None or not resident.runtime.connected or resident.runtime.session_id is None:
            return None, None, None
        from a13n_harness_ui.acp_peer_display import peer_cost, peer_tier

        return peer_cost(resident.runtime), resident.usage_coverage, peer_tier(resident.runtime)

    async def set_option(self, thread_id: str, change: AcpOptionChange) -> tuple[tuple[AcpOption, ...], frozenset[str]]:
        entry = self._threads.get(thread_id)
        if entry is None or entry.resident is None:
            raise ThreadError("Start a session with this ACP Agent first.", code="acp_session_missing")
        async with entry.lock:
            resident = entry.resident
            if resident is None:
                raise ThreadError("The ACP session has retired.", code="acp_session_missing")
            from acp import RequestError

            before = self.options(thread_id)
            option = next((item for item in before if item.id == change.id), None)
            if option is None or (
                not isinstance(change.value, bool)
                if isinstance(option.value, bool)
                else change.value == "" or change.value not in {choice.value for choice in option.choices}
            ):
                raise ThreadError("The ACP Agent did not offer that option value.", code="acp_option_invalid")
            had_model = any(item.is_model for item in before)
            model_changed = option.is_model and change.value != option.value
            settled, resident.settled = resident.settled, False
            usage_version = resident.runtime.client.context_window_version
            try:
                async with asyncio.timeout(ACP_RPC_SECONDS):
                    await resident.runtime.set_config_option(change.id, change.value)
                    if had_model and not _has_model_catalog(self.options(thread_id)):
                        await wait_for_model_catalog(resident.runtime, PROMPT_MODEL_OPTION_GRACE_SECONDS)
            except (AcpError, RequestError, ConnectionError, TimeoutError) as error:
                if isinstance(error, AcpError) and error.code == "acp_auth_required":
                    raise ThreadError(str(error), code=error.code) from error
                raise ThreadError(
                    "The ACP Agent did not confirm the option change.", code="acp_option_failed"
                ) from error
            options = self.options(thread_id)
            if had_model and not _has_model_catalog(options):
                raise ThreadError(_CATALOG_UNAVAILABLE_MESSAGE, code="acp_catalog_unavailable")
            if not any(item.id == change.id and item.value == change.value for item in options):
                raise ThreadError("The ACP Agent did not confirm the option change.", code="acp_option_failed")
            if model_changed and resident.runtime.client.context_window_version == usage_version:
                resident.runtime.client.clear_context_window()
            resident.unrestored_options = frozenset() if option.is_model else resident.unrestored_options - {change.id}
            resident.settled = settled
            self._remember_catalog(resident.catalog_key, options, resident.catalog_generation)
            entry.last_used = monotonic()
            return options, resident.unrestored_options

    async def retire(self, thread_id: str) -> None:
        entry = self._threads.get(thread_id)
        if entry is not None:
            async with entry.lock:
                if self._threads.get(thread_id) is entry:
                    del self._threads[thread_id]
                    await entry.retire("explicit", AcpModelDiscovery(thread_id))

    async def close(self) -> None:
        self._closed = True
        await asyncio.gather(self.clear_previews(), *(self.retire(thread_id) for thread_id in tuple(self._threads)))
