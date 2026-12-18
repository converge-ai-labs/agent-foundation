"""Operator-initiated ACP authentication, separate from conversation Runs."""

from __future__ import annotations

import asyncio
import os
import re
import shlex
import signal
from contextlib import AsyncExitStack, suppress
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import TYPE_CHECKING, Any, Literal
from urllib.parse import urlsplit

from anyio import CancelScope
from pydantic import BaseModel, Field, model_validator

from a13n_harness_ui.acp_sessions import (
    ACP_CLOSE_SECONDS,
    ACP_LOCAL_START_SECONDS,
    ACP_RPC_SECONDS,
    acp_session_deadline,
    apply_acp_options,
    open_local_acp,
    resolve_local_transport,
    wait_for_model_catalog,
)
from a13n_harness_ui.configuration.models import AcpAgentCandidate, AcpAgentResource
from a13n_harness_ui.errors import HarnessUiError

if TYPE_CHECKING:
    from a13n_harness.acp import LocalStdioTransport

    from a13n_harness_ui.acp_inputs import AcpInputs
    from a13n_harness_ui.mcp_runtime.inputs import Inputs


class AcpAuthRequest(BaseModel):
    action: Literal["probe", "login", "logout"]
    method_id: str | None = Field(default=None, min_length=1, max_length=256)
    installed_only: bool = False

    @model_validator(mode="after")
    def _validate_method(self) -> AcpAuthRequest:
        if (self.action == "login") != (self.method_id is not None):
            raise ValueError("Select an authentication method only when logging in.")
        return self


class AcpPresetAuthRequest(AcpAgentCandidate, AcpAuthRequest):
    pass


class AcpAuthMethod(BaseModel):
    id: str
    name: str
    description: str | None = None
    kind: Literal["agent", "terminal", "browser"]
    argv: tuple[str, ...] = ()
    terminal_command: str | None = None
    environment_keys: tuple[str, ...] = ()


class AcpAuthStatus(BaseModel):
    state: Literal["executable_missing", "ready", "auth_required", "login_completed", "logout_completed", "cancelled"]
    agent_name: str | None = None
    agent_version: str | None = None
    default_model: str | None = None
    methods: tuple[AcpAuthMethod, ...] = ()
    logout_supported: bool = False


def _terminal_command(argv: tuple[str, ...], *, windows: bool) -> str:
    if windows:
        return "& " + " ".join("'" + argument.replace("'", "''") + "'" for argument in argv)
    return shlex.join(argv)


def _terminal_auth_method(
    method_id: str,
    name: str,
    argv: tuple[str, ...],
    *,
    description: str | None = None,
) -> AcpAuthMethod:
    return AcpAuthMethod(
        id=method_id,
        name=name,
        description=description,
        kind="terminal",
        argv=argv,
        terminal_command=_terminal_command(argv, windows=os.name == "nt"),
    )


def auth_input_scope(agent_id: str) -> str:
    return f"acp-auth/{agent_id}"


ACP_SETUP_AUTH_SCOPE = "acp-setup-preview"

_AGY = "Antigravity ACP Server"
_LOGIN_SECONDS = 300
_GOOGLE_URL = re.compile(
    r"https://accounts\.google\.com/oauth/[^\s<>]+|https://accounts\.google\.com/o/oauth2/[^\s<>]+"
)


async def _agy_browser_login(command: str, transport: LocalStdioTransport, interaction: AcpInputs) -> bool:
    # Splash the URL in WebUI instead of opening a browser on the Host. Both
    # the OAuth exchange and credential storage remain owned by the CLI.
    from mcp.types import ElicitRequestFormParams

    with TemporaryDirectory(prefix="a13n-agy-login-") as directory:
        for name in ("xdg-open", "open"):
            shim = Path(directory) / name
            shim.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            shim.chmod(0o700)
        environment = {
            **transport.environment,
            "PATH": directory + os.pathsep + transport.environment.get("PATH", os.defpath),
        }
        process = None
        try:
            async with asyncio.timeout(ACP_LOCAL_START_SECONDS):
                process = await asyncio.create_subprocess_exec(
                    command,
                    "acp",
                    "--login",
                    cwd=transport.cwd,
                    env=environment,
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.STDOUT,
                    start_new_session=True,
                )
                assert process.stdout is not None and process.stdin is not None
                url = None
                while line := await process.stdout.readline():
                    match = _GOOGLE_URL.search(line.decode(errors="replace"))
                    if match is not None:
                        url = match.group()
                        break
                if url is None or urlsplit(url).netloc != "accounts.google.com":
                    raise HarnessUiError("Antigravity did not provide a Google sign-in link.", code="acp_auth_failed")
            async with asyncio.timeout(_LOGIN_SECONDS):
                answer = await interaction.request(
                    ElicitRequestFormParams(
                        message="",
                        requested_schema={
                            "type": "object",
                            "required": ["callback"],
                            "properties": {
                                "callback": {"type": "string", "minLength": 1, "maxLength": 8192},
                            },
                        },
                    ),
                    None,
                    private_form_url=url,
                )
                if answer.action != "accept" or not answer.content:
                    return False
                callback = answer.content["callback"].strip()
                if not callback or "\r" in callback or "\n" in callback:
                    raise HarnessUiError("Enter one callback URL or authorization code.", code="acp_auth_failed")
                process.stdin.write((callback + "\n").encode())
                await process.stdin.drain()
                process.stdin.close()
                while await process.stdout.read(65536):
                    pass  # Do not retain or log OAuth output; it may echo the callback.
                if await process.wait() != 0:
                    raise HarnessUiError("Antigravity did not complete Google sign-in.", code="acp_auth_failed")
                return True
        finally:
            if process is not None:
                # The launcher can exit while another member of its process group owns the pipes.
                with suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
                with CancelScope(shield=True), suppress(TimeoutError):
                    async with asyncio.timeout(ACP_CLOSE_SECONDS):
                        await process.communicate()


async def acp_auth(
    resource: AcpAgentResource, cwd: Path, request: AcpAuthRequest, inputs: Inputs | None, *, scope: str | None = None
) -> AcpAuthStatus:
    scope = scope or auth_input_scope(resource.id)
    transport, availability = resolve_local_transport(resource, str(cwd), check_npx=not request.installed_only)
    if availability == "missing":
        return AcpAuthStatus(state="executable_missing")

    from a13n_harness.acp import AcpError, AcpRunBinding, AcpSessionSetup
    from acp import RequestError, schema

    from a13n_harness_ui.acp_inputs import AcpInputs

    capabilities = schema.ClientCapabilities(
        auth=schema.AuthCapabilities(terminal=True),
        elicitation=(
            schema.ElicitationCapabilities(
                form=schema.ElicitationFormCapabilities(), url=schema.ElicitationUrlCapabilities()
            )
            if inputs
            else None
        ),
    )
    try:
        async with AsyncExitStack() as resources:
            runtime = await open_local_acp(resources, transport, availability, capabilities=capabilities)
            auth_methods = runtime.initialization.auth_methods or ()
            methods = {
                method.id: _terminal_auth_method(
                    method.id,
                    method.name,
                    (transport.executable, *transport.arguments, *(method.args or ())),
                    description=method.description,
                )
                if isinstance(method, schema.AuthMethodTerminal)
                else AcpAuthMethod(id=method.id, name=method.name, description=method.description, kind="agent")
                for method in auth_methods
                if not (isinstance(method, schema.AuthMethodTerminal) and method.env)
            }
            info = runtime.initialization.agent_info
            if info is not None and info.name == _AGY and inputs is not None and os.name == "posix":
                methods = {"agy-browser": AcpAuthMethod(id="agy-browser", name="Google", kind="browser"), **methods}
            if (
                info is not None
                and info.name == _AGY
                and not any(isinstance(method, schema.AuthMethodTerminal) for method in auth_methods)
            ):
                methods["agy-terminal"] = _terminal_auth_method(
                    "agy-terminal", "Terminal login", (transport.executable, *transport.arguments, "--login")
                )
            status = AcpAuthStatus(
                state="auth_required",
                agent_name=info.name if info else None,
                agent_version=info.version if info else None,
                methods=tuple(methods.values()),
                logout_supported=runtime.capabilities.auth is not None and runtime.capabilities.auth.logout is not None,
            )
            if request.action == "probe":
                auth = runtime.capabilities.auth
                if auth is not None and auth.status is not None:
                    # Some peers create sessions before they require credentials for a prompt.
                    try:
                        async with asyncio.timeout(ACP_RPC_SECONDS):
                            if (await runtime.connection.auth_status()).state == "unauthenticated":
                                return status
                    except RequestError as exc:
                        if exc.code != RequestError.method_not_found("auth/status").code:
                            raise
                try:
                    async with acp_session_deadline():
                        await runtime.open_session(AcpSessionSetup(cwd=str(cwd)))
                        await wait_for_model_catalog(runtime)
                except AcpError as exc:
                    if exc.code != "acp_auth_required":
                        raise
                    return status
                await apply_acp_options(runtime, defaults=resource.default_options, overrides={}, strict=frozenset())
                model = next(
                    (
                        option
                        for option in runtime.config_options
                        if isinstance(option, schema.SessionConfigOptionSelect)
                        and (option.category == "model" or option.id == "model")
                    ),
                    None,
                )
                default_model = None
                if model is not None:
                    default_model = next(
                        (
                            choice.name
                            for entry in model.options
                            for choice in (
                                entry.options if isinstance(entry, schema.SessionConfigSelectGroup) else (entry,)
                            )
                            if choice.value == model.current_value
                        ),
                        model.current_value,
                    )
                with suppress(AcpError, RequestError, OSError):
                    async with asyncio.timeout(ACP_CLOSE_SECONDS):
                        await runtime.close_session()
                return status.model_copy(update={"state": "ready", "default_model": default_model})
            if request.action == "logout":
                async with asyncio.timeout(ACP_RPC_SECONDS):
                    await runtime.logout()
                return status.model_copy(update={"state": "logout_completed"})
            assert request.method_id is not None
            method = methods.get(request.method_id)
            if method is not None and method.kind == "browser" and inputs is not None:
                interaction = AcpInputs(
                    inputs,
                    scope,
                    resource.id,
                    lambda: None,
                    server_name=resource.name,
                    timeout_seconds=_LOGIN_SECONDS,
                )
                completed = await _agy_browser_login(transport.executable, transport, interaction)
                return status.model_copy(update={"state": "login_completed" if completed else "cancelled"})
            if method is None or method.kind != "agent":
                raise HarnessUiError(
                    "The Agent did not advertise this protocol login method.", code="acp_auth_method_invalid"
                )
            binding = AcpRunBinding()
            if inputs is not None:

                def require_active() -> None:
                    if runtime.client.binding is not binding:
                        raise HarnessUiError("The ACP login is no longer active.", code="mcp_input_stale")

                interaction = AcpInputs(
                    inputs,
                    scope,
                    resource.id,
                    require_active,
                    server_name=resource.name,
                )

                async def elicitation(
                    message: str, mode: str, params: dict[str, Any]
                ) -> schema.CreateElicitationResponse:
                    return await interaction.elicitation(message, mode, params)

                binding.elicitation = elicitation
            async with asyncio.timeout(_LOGIN_SECONDS):
                await runtime.authenticate(request.method_id, binding=binding)
            return status.model_copy(update={"state": "login_completed"})
    except AcpError as exc:
        raise HarnessUiError(str(exc), code=exc.code) from exc
    except RequestError as exc:
        raise HarnessUiError(
            "The external Agent rejected the authentication operation.", code="acp_auth_failed"
        ) from exc
    except TimeoutError as exc:
        raise HarnessUiError(
            "The ACP authentication operation timed out. Check the CLI account on the Host and try again.",
            code="acp_auth_timeout",
        ) from exc
    except OSError as exc:
        raise HarnessUiError(
            "The connection closed during ACP authentication. Check the CLI on the Host and try again.",
            code="acp_auth_failed",
        ) from exc
