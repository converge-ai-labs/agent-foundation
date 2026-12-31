"""Executable bootstrap for the Harness UI interactive and one-shot CLI."""

from __future__ import annotations

import asyncio
import json
import os
import sys
from collections.abc import Sequence
from dataclasses import dataclass, field
from enum import StrEnum
from functools import cache
from pathlib import Path
from typing import TYPE_CHECKING, Any, BinaryIO

import click

if TYPE_CHECKING:
    from pydantic import SecretStr


class OutputFormat(StrEnum):
    """Supported stable terminal output formats."""

    text = "text"
    json = "json"


@dataclass(frozen=True, slots=True)
class CliRequest:
    """Typed command request passed from Click into the async application boundary."""

    display: str | None = None
    no_update_check: bool = False
    setup_advanced: bool = False
    command: str | None = None
    action: str | None = None
    config_path: Path | None = None
    data_root: Path | None = None
    output_format: OutputFormat = OutputFormat.text
    prompt: str | None = None
    thread_id: str | None = None
    agent_id: str | None = None
    environment_mode: str | None = None
    environment_profile_id: str | None = None
    title: str | None = None
    product: str | None = None
    scope: str | None = None
    project_root: Path | None = None
    user_home: Path | None = None
    apply: bool = False
    repository: str | None = None
    plugin_id: str | None = None
    ref: str | None = None
    provider: str | None = None
    account_source: str | None = None
    account_id: str | None = None
    allow_account_switch: bool = False
    device_code: bool | None = None
    login_method: str | None = None
    credential_key: SecretStr | None = field(default=None, repr=False)
    web_host: str = "127.0.0.1"
    web_port: int = 8765
    web_api_key: str | None = field(default=None, repr=False)
    dangerously_bypass_permission: bool = False
    share_computer: bool = True
    browser_no_sandbox: bool = False
    unattended: bool = False


@dataclass(frozen=True, slots=True)
class _CliContext:
    display: str | None
    no_update_check: bool
    config_path: Path | None
    data_root: Path | None
    thread_id: str | None
    agent_id: str | None
    environment_mode: str | None
    environment_profile_id: str | None


_CONTEXT_SETTINGS = {"help_option_names": ("-h", "--help")}
_FORMAT_CHOICE = click.Choice(tuple(item.value for item in OutputFormat), case_sensitive=True)
_ENVIRONMENT_MODE_CHOICE = click.Choice(("full-control", "sandbox"))
_PRODUCT_CHOICE = click.Choice(("claude-code", "cursor", "codex"))
_SCOPE_CHOICE = click.Choice(("user", "project"))
_PATH = click.Path(path_type=Path)


@click.group(
    name="a13n-harness-ui",
    invoke_without_command=True,
    no_args_is_help=False,
    context_settings=_CONTEXT_SETTINGS,
)
@click.option(
    "--config",
    "config_path",
    type=_PATH,
    help="Explicit Harness UI configuration YAML (default: ~/.a13n-harness-ui/a13n-harness-ui.yaml).",
)
@click.option("--data-root", type=_PATH, help="Override the local Harness UI data root.")
@click.option("--resume", "thread_id", metavar="THREAD_ID", help="Resume a saved conversation by Thread ID.")
@click.option("--agent", "agent_id", help="Select a configured Agent for new conversations.")
@click.option(
    "--environment-mode",
    type=_ENVIRONMENT_MODE_CHOICE,
    help="Override the built-in Environment mode for new conversations.",
)
@click.option(
    "--environment-profile",
    "environment_profile_id",
    help="Override the custom Environment profile for new conversations.",
)
@click.option(
    "--display",
    type=click.Choice(("concise", "detailed")),
    default=None,
    help="Presentation only; overrides display.mode (default concise). /mode switches live.",
)
@click.option("--no-update-check", is_flag=True, help="Skip update checks for this invocation.")
@click.version_option(package_name="a13n-harness-ui")
@click.pass_context
def cli(
    ctx: click.Context,
    display: str | None,
    no_update_check: bool,
    config_path: Path | None,
    data_root: Path | None,
    thread_id: str | None,
    agent_id: str | None,
    environment_mode: str | None,
    environment_profile_id: str | None,
) -> None:
    """An interactive coding agent in your terminal.

    Start in the current directory. Use /help inside the TUI.
    Enter submits; Ctrl+J or Alt+Enter inserts a newline; Ctrl+D exits.
    Configuration: ~/.a13n-harness-ui/a13n-harness-ui.yaml. Use `a13n-harness-ui webui` for WebUI."""

    ctx.obj = _CliContext(
        display=display,
        no_update_check=no_update_check,
        config_path=config_path,
        data_root=data_root,
        thread_id=thread_id,
        agent_id=agent_id,
        environment_mode=environment_mode,
        environment_profile_id=environment_profile_id,
    )
    _validate_environment_selection(environment_mode, environment_profile_id)
    if ctx.invoked_subcommand is not None:
        return
    _execute(
        CliRequest(
            display=display,
            no_update_check=no_update_check,
            config_path=config_path,
            data_root=data_root,
            thread_id=thread_id,
            agent_id=agent_id,
            environment_mode=environment_mode,
            environment_profile_id=environment_profile_id,
        )
    )


@cli.command("webui")
@click.option("--host", default="127.0.0.1", show_default=True, help="Listener IPv4 or IPv6 address.")
@click.option("--port", type=click.IntRange(1, 65535), default=8765, show_default=True, help="Listener TCP port.")
@click.option(
    "--apikey",
    "--api-key",
    "api_keys",
    multiple=True,
    help="Listener API key; overrides A13N_HARNESS_UI_API_KEY (visible in shell arguments).",
)
@click.option(
    "--dangerous-skip-permissions",
    "--dangerously-bypass-permission",
    "dangerously_bypass_permission",
    is_flag=True,
    help="Disable Web authentication only; does not change Agent permissions.",
)
@click.option(
    "--share-computer/--no-share-computer",
    default=True,
    show_default=True,
    help=(
        "Share native Host Files, Git Changes, and Terminal panels as the server OS account, "
        "independent of Agent permissions."
    ),
)
@click.option(
    "--browser-no-sandbox/--browser-sandbox",
    default=False,
    envvar="A13N_HARNESS_UI_BROWSER_NO_SANDBOX",
    help="Disable Chromium's sandbox explicitly; only for a separately isolated browser Host.",
)
@click.pass_context
def webui_command(
    ctx: click.Context,
    host: str,
    port: int,
    api_keys: tuple[str, ...],
    dangerously_bypass_permission: bool,
    share_computer: bool,
    browser_no_sandbox: bool,
) -> None:
    """Run one foreground WebUI server with bundled browser assets."""
    if len(set(api_keys)) > 1:
        raise click.UsageError("Conflicting --apikey/--api-key values cannot be combined.")
    api_key = api_keys[0] if api_keys else None
    _execute(
        _request(
            ctx,
            command="webui",
            web_host=host,
            web_port=port,
            web_api_key=api_key,
            dangerously_bypass_permission=dangerously_bypass_permission,
            share_computer=share_computer,
            browser_no_sandbox=browser_no_sandbox,
        )
    )


@cli.group("storage")
def storage_group() -> None:
    """Maintain the local Harness UI store without starting the App."""


@storage_group.command("compact")
@click.option(
    "--busy-timeout",
    type=click.IntRange(0, 60),
    metavar="SECONDS",
    help="How long SQLite may wait for a lock (default: 30 seconds). Does not limit rebuild time.",
)
@click.pass_context
def storage_compact_command(ctx: click.Context, busy_timeout: int | None) -> None:
    """Reclaim unused metadata database space offline.

    Stop all TUI, WebUI, ACP, and other Harness UI Apps using this data root,
    including older versions, and close external SQLite clients. Current Apps
    block compaction while open and cannot start on this store during compaction.

    SQLite rebuilds the database in place using its own journal. Allow free
    space for up to twice the database size, including room for SQLite's
    temporary files. The rebuild can take time on large databases. It leaves
    object files and the existing auto-vacuum mode alone.
    """
    from a13n_harness_ui.errors import HarnessUiError
    from a13n_harness_ui.settings import DEFAULT_SQLITE_BUSY_TIMEOUT_SECONDS
    from a13n_harness_ui.settings_loader import resolve_harness_ui_data_root
    from a13n_harness_ui.storage.database import compact_database
    from a13n_harness_ui.storage.layout import StorageLayout

    context = _root_context(ctx)
    try:
        root = resolve_harness_ui_data_root(context.config_path, data_root=context.data_root)
        path = StorageLayout.from_root(root).database
        timeout = DEFAULT_SQLITE_BUSY_TIMEOUT_SECONDS if busy_timeout is None else busy_timeout
        result = compact_database(path, busy_timeout_seconds=timeout)
    except (HarnessUiError, OSError) as exc:
        raise click.ClickException(str(exc)) from exc
    click.echo(f"Compacted {path}: {result.bytes_before:,} bytes before, {result.bytes_after:,} bytes after.")


@cli.group("envd")
def envd_group() -> None:
    """Manage the native Envd installation without starting Harness UI."""


@envd_group.command("update")
@click.option("--executable", type=_PATH, help="Update this standalone executable instead of the configured runtime.")
@click.option("--version", help="Exact native version; managed installations remain pinned to the client version.")
@click.option("--check", is_flag=True, help="Inspect the selected update without installing.")
@click.option("--force", is_flag=True, help="Reinstall the selected version.")
@click.pass_context
def envd_update_command(
    ctx: click.Context, executable: Path | None, version: str | None, check: bool, force: bool
) -> None:
    """Update Envd without starting the App. Stop daemons using the installation first."""
    from a13n_harness_ui.envd_update import update
    from a13n_harness_ui.errors import HarnessUiError

    if check and force:
        raise click.UsageError("--check and --force cannot be combined.")
    context = ctx.find_object(_CliContext)
    assert context is not None
    try:
        asyncio.run(
            update(
                config_path=context.config_path,
                data_root=context.data_root,
                executable=executable,
                version=version,
                check=check,
                force=force,
            )
        )
    except KeyboardInterrupt:
        click.echo("Envd update interrupted. Inspect the installation before retrying.", err=True)
        raise click.exceptions.Exit(130) from None
    except HarnessUiError as exc:
        code = exc.details.get("returncode")
        click.echo(f"Error: {exc}", err=True)
        raise click.exceptions.Exit(code if isinstance(code, int) and code > 0 else 1) from exc
    except OSError as exc:
        raise click.ClickException(str(exc)) from exc


@cli.command("update")
def update_command() -> None:
    """Update this uv-tool installation without starting the TUI or setup.

    On Windows, hand off to an update window and exit to release locked files.
    Check that window for the result. Scripts needing the installer's exit status
    should run `uv tool upgrade a13n-harness-ui` directly.
    """
    from a13n_harness_ui.updater import update

    update()


@cli.command("setup")
@click.option(
    "--advanced", is_flag=True, help="Also choose context, reasoning, tool review, subagents, and instructions."
)
@click.pass_context
def setup_command(ctx: click.Context, advanced: bool) -> None:
    """Configure a Model, context budget, and execution permissions interactively."""
    _execute(_request(ctx, command="setup", setup_advanced=advanced))


@cli.group("add")
def add_group() -> None:
    """Add to your local configuration."""


@add_group.command("agent")
@click.option("--advanced", is_flag=True, help="Also customize reasoning, tool review, and instructions.")
@click.pass_context
def add_agent_command(ctx: click.Context, advanced: bool) -> None:
    """Create another Agent without changing existing Agents or defaults."""
    _execute(_request(ctx, command="add", action="agent", setup_advanced=advanced))


@add_group.command("model")
@click.option("--advanced", is_flag=True, help="Also customize subscription context and reasoning settings.")
@click.pass_context
def add_model_command(ctx: click.Context, advanced: bool) -> None:
    """Create a reusable Model without creating or changing an Agent."""
    _execute(_request(ctx, command="add", action="model", setup_advanced=advanced))


@cli.command("run")
@click.argument("prompt")
@click.option("--resume", "thread_id", metavar="THREAD_ID", help="Continue a saved conversation by Thread ID.")
@click.option("--agent", "agent_id", help="Agent used for a new conversation.")
@click.option(
    "--environment-mode",
    type=_ENVIRONMENT_MODE_CHOICE,
    help="Built-in Environment mode used for a new conversation.",
)
@click.option(
    "--environment-profile",
    "environment_profile_id",
    help="Custom Environment profile used for a new conversation.",
)
@click.option("--title", help="Title used for a new conversation.")
@click.option("--format", "output_format", type=_FORMAT_CHOICE, default="text", show_default=True)
@click.pass_context
def run_command(
    ctx: click.Context,
    prompt: str,
    thread_id: str | None,
    agent_id: str | None,
    environment_mode: str | None,
    environment_profile_id: str | None,
    title: str | None,
    output_format: str,
) -> None:
    """Execute one prompt without opening the TUI."""

    _validate_environment_selection(environment_mode, environment_profile_id)
    _execute(
        _request(
            ctx,
            command="run",
            prompt=prompt,
            thread_id=thread_id,
            agent_id=agent_id,
            environment_mode=environment_mode,
            environment_profile_id=environment_profile_id,
            title=title,
            output_format=OutputFormat(output_format),
        )
    )


@cli.command("acp")
@click.option("--unattended", is_flag=True, help="Run without interactive permission requests.")
@click.option("--setup", is_flag=True, help="Run interactive Harness UI setup instead of serving ACP.")
@click.option("--agent", "agent_id", help="Default Agent for new ACP sessions.")
@click.option("--environment-mode", type=_ENVIRONMENT_MODE_CHOICE, help="Default execution mode.")
@click.option("--environment-profile", "environment_profile_id", help="Default Environment profile.")
@click.pass_context
def acp_command(
    ctx: click.Context,
    unattended: bool,
    setup: bool,
    agent_id: str | None,
    environment_mode: str | None,
    environment_profile_id: str | None,
) -> None:
    """Serve Agent Client Protocol v1 over standard input and output."""
    if setup and unattended:
        raise click.UsageError("--setup cannot be combined with --unattended.")
    root = _root_context(ctx)
    if root.thread_id is not None:
        raise click.UsageError("ACP selects Threads over the protocol; omit --thread.")
    if setup and any(
        (
            root.agent_id,
            root.environment_mode,
            root.environment_profile_id,
            agent_id,
            environment_mode,
            environment_profile_id,
        )
    ):
        raise click.UsageError("--setup does not accept ACP session defaults.")
    if setup:
        _execute(_request(ctx, command="setup"))
        return
    _execute(
        _request(
            ctx,
            command="acp",
            unattended=unattended,
            agent_id=agent_id,
            environment_mode=environment_mode,
            environment_profile_id=environment_profile_id,
        )
    )


@cli.group("config")
def config_group() -> None:
    """Locate, validate, or inspect configuration."""


@config_group.command("path")
@click.option("--format", "output_format", type=_FORMAT_CHOICE, default="text", show_default=True)
@click.pass_context
def config_path_command(ctx: click.Context, output_format: str) -> None:
    """Show the selected configuration and data paths."""

    _execute(_request(ctx, command="config", action="path", output_format=OutputFormat(output_format)))


@config_group.command("validate")
@click.option("--format", "output_format", type=_FORMAT_CHOICE, default="text", show_default=True)
@click.pass_context
def config_validate_command(ctx: click.Context, output_format: str) -> None:
    """Validate the selected source tree."""

    _execute(_request(ctx, command="config", action="validate", output_format=OutputFormat(output_format)))


@config_group.command("show")
@click.option("--format", "output_format", type=_FORMAT_CHOICE, default="text", show_default=True)
@click.pass_context
def config_show_command(ctx: click.Context, output_format: str) -> None:
    """Show the accepted configuration."""

    _execute(_request(ctx, command="config", action="show", output_format=OutputFormat(output_format)))


@config_group.command("subagents")
@click.option("--format", "output_format", type=_FORMAT_CHOICE, default="text", show_default=True)
@click.pass_context
def config_subagents_command(ctx: click.Context, output_format: str) -> None:
    """List package-owned subagents and their current inclusion."""

    _execute(_request(ctx, command="config", action="subagents", output_format=OutputFormat(output_format)))


@cli.group("import")
def import_group() -> None:
    """Run an explicit external resource conversion."""


@import_group.command("subagents")
@click.option("--product", type=_PRODUCT_CHOICE, required=True, help="Product whose subagent definitions to read.")
@click.option("--scope", type=_SCOPE_CHOICE, required=True, help="Read user-level or project-level definitions.")
@click.option("--project-root", type=_PATH, help="Directory to read for project scope; required with that scope.")
@click.option("--user-home", type=_PATH, help="Home directory to read for user scope (default: your home directory).")
@click.option("--apply", is_flag=True, help="Apply every ready candidate; omission is a dry-run preview.")
@click.option("--format", "output_format", type=_FORMAT_CHOICE, default="text", show_default=True)
@click.pass_context
def import_subagents_command(
    ctx: click.Context,
    product: str,
    scope: str,
    project_root: Path | None,
    user_home: Path | None,
    apply: bool,
    output_format: str,
) -> None:
    """Preview or apply external subagent imports."""

    _execute(
        _request(
            ctx,
            command="import",
            action="subagents",
            product=product,
            scope=scope,
            project_root=project_root,
            user_home=user_home,
            apply=apply,
            output_format=OutputFormat(output_format),
        )
    )


@cli.group("plugin")
def plugin_group() -> None:
    """Install or manage declarative Content Plugins."""


@plugin_group.command("install")
@click.argument("repository")
@click.option("--plugin", "plugin_id", help="Plugin ID when the repository contains several.")
@click.option("--ref", help="Git branch, tag, or commit to install.")
@click.option("--format", "output_format", type=_FORMAT_CHOICE, default="text", show_default=True)
@click.pass_context
def plugin_install_command(
    ctx: click.Context,
    repository: str,
    plugin_id: str | None,
    ref: str | None,
    output_format: str,
) -> None:
    """Install one Content Plugin from a Git repository."""

    _execute(
        _request(
            ctx,
            command="plugin",
            action="install",
            repository=repository,
            plugin_id=plugin_id,
            ref=ref,
            output_format=OutputFormat(output_format),
        )
    )


@plugin_group.command("list")
@click.option("--format", "output_format", type=_FORMAT_CHOICE, default="text", show_default=True)
@click.pass_context
def plugin_list_command(ctx: click.Context, output_format: str) -> None:
    """List installed Content Plugins and their directories."""

    _execute(_request(ctx, command="plugin", action="list", output_format=OutputFormat(output_format)))


@plugin_group.command("uninstall")
@click.argument("plugin_id")
@click.option("--format", "output_format", type=_FORMAT_CHOICE, default="text", show_default=True)
@click.pass_context
def plugin_uninstall_command(ctx: click.Context, plugin_id: str, output_format: str) -> None:
    """Permanently delete the installed Content Plugin directory, including local edits, without another confirmation."""

    _execute(
        _request(
            ctx,
            command="plugin",
            action="uninstall",
            plugin_id=plugin_id,
            output_format=OutputFormat(output_format),
        )
    )


@cli.group("environment")
def environment_group() -> None:
    """Query Environment modes and profiles."""


@environment_group.command("list")
@click.option("--format", "output_format", type=_FORMAT_CHOICE, default="text", show_default=True)
@click.pass_context
def environment_list_command(ctx: click.Context, output_format: str) -> None:
    """List Environment modes and profiles."""

    _execute(_request(ctx, command="environment", action="list", output_format=OutputFormat(output_format)))


@environment_group.command("status")
@click.option("--format", "output_format", type=_FORMAT_CHOICE, default="text", show_default=True)
@click.pass_context
def environment_status_command(ctx: click.Context, output_format: str) -> None:
    """Inspect envd installation without downloads or desktop permission requests."""
    _execute(_request(ctx, command="environment", action="status", output_format=OutputFormat(output_format)))


@environment_group.command("check")
@click.option(
    "--profile",
    "environment_profile_id",
    type=click.Choice(("environment-native", "environment-envd", "environment-desktop", "environment-sandbox")),
    default="environment-envd",
)
@click.option("--format", "output_format", type=_FORMAT_CHOICE, default="text", show_default=True)
@click.pass_context
def environment_check_command(ctx: click.Context, environment_profile_id: str, output_format: str) -> None:
    """Download if needed and check readiness; desktop profile requests Host permissions."""
    _execute(
        _request(
            ctx,
            command="environment",
            action="check",
            environment_profile_id=environment_profile_id,
            output_format=OutputFormat(output_format),
        )
    )


@environment_group.command("configure")
@click.option(
    "--profile",
    "environment_profile_id",
    required=True,
    type=click.Choice(("environment-native", "environment-envd", "environment-desktop", "environment-sandbox")),
)
@click.option("--format", "output_format", type=_FORMAT_CHOICE, default="text", show_default=True)
@click.pass_context
def environment_configure_command(ctx: click.Context, environment_profile_id: str, output_format: str) -> None:
    """Check and save the new-conversation default. Existing Threads stay unchanged."""
    _execute(
        _request(
            ctx,
            command="environment",
            action="configure",
            environment_profile_id=environment_profile_id,
            output_format=OutputFormat(output_format),
        )
    )


@cli.command("doctor")
@click.option("--format", "output_format", type=_FORMAT_CHOICE, default="text", show_default=True)
@click.pass_context
def doctor_command(ctx: click.Context, output_format: str) -> None:
    """Inspect App and extension health."""

    _execute(_request(ctx, command="doctor", output_format=OutputFormat(output_format)))


@cli.command("extensions")
@click.option("--format", "output_format", type=_FORMAT_CHOICE, default="text")
@click.pass_context
def extensions_command(ctx: click.Context, output_format: str) -> None:
    """List registered extensions and App Plugin diagnostics."""
    _execute(_request(ctx, command="extensions", output_format=OutputFormat(output_format)))


@cli.group("app-sdk")
def app_sdk_group() -> None:
    """Inspect the installed App Plugin browser SDK."""


@app_sdk_group.command("types")
@click.argument("destination", type=click.File("wb", atomic=True))
def app_sdk_types(destination: BinaryIO) -> None:
    """Write version-one App Plugin TypeScript declarations to DESTINATION (or -)."""
    from importlib.resources import files

    artifact = files("a13n_harness_ui").joinpath("static", "app-sdk-v1.d.ts")
    if not artifact.is_file():
        raise click.ClickException("App Plugin browser declarations are not bundled in this build.")
    destination.write(artifact.read_bytes())


def _provider_argument(ctx: click.Context, param: click.Parameter, value: str | None) -> str | None:
    from importlib.metadata import entry_points

    from a13n_harness_ui.model_accounts.models import Provider
    from a13n_harness_ui.model_providers.catalog import ENTRY_POINT_GROUP

    if (
        value is not None
        and value not in {item.value for item in Provider}
        and not entry_points(group=ENTRY_POINT_GROUP, name=value)
    ):
        raise click.BadParameter(f"Unknown Model Provider: {value}", ctx=ctx, param=param)
    return value


@cli.group("auth")
def auth_group() -> None:
    """Inspect or manage compatible Model authentication."""


@auth_group.command("status")
@click.argument("provider", required=False, callback=_provider_argument)
@click.option("--format", "output_format", type=_FORMAT_CHOICE, default="text", show_default=True)
@click.pass_context
def auth_status_command(ctx: click.Context, provider: str | None, output_format: str) -> None:
    """Show Model authentication status."""

    _execute(
        _request(
            ctx,
            command="auth",
            action="status",
            provider=provider,
            output_format=OutputFormat(output_format),
        )
    )


@auth_group.group("key")
def auth_key_group() -> None:
    """Manage Host-local plaintext API keys without returning key bytes."""


@auth_key_group.command("list")
@click.option("--format", "output_format", type=_FORMAT_CHOICE, default="text")
@click.pass_context
def auth_key_list(ctx: click.Context, output_format: str) -> None:
    _execute(_request(ctx, command="auth", action="key-list", output_format=OutputFormat(output_format)))


@auth_key_group.command("set")
@click.argument("reference")
@click.pass_context
def auth_key_set(ctx: click.Context, reference: str) -> None:
    """Add or replace a key using a hidden prompt, never a command-line key."""
    from pydantic import SecretStr, ValidationError

    from a13n_harness_ui.model_accounts.api_keys import ApiKeyInput

    secret = SecretStr(click.prompt("API key", hide_input=True, err=True))
    try:
        value = ApiKeyInput(credential_ref=reference, key=secret)
    except ValidationError:
        raise click.BadParameter("Use a valid reference such as key-primary and a nonempty key.") from None
    _execute(_request(ctx, command="auth", action="key-set", ref=value.credential_ref, credential_key=value.key))


@auth_key_group.command("delete")
@click.argument("reference")
@click.confirmation_option(prompt="Delete this key? Future model resolution using it will fail.")
@click.pass_context
def auth_key_delete(ctx: click.Context, reference: str) -> None:
    _execute(_request(ctx, command="auth", action="key-delete", ref=reference))


@cli.command("login")
@click.argument("provider", callback=_provider_argument)
@click.option(
    "--allow-account-switch",
    is_flag=True,
    help="Allow login to replace a different account already stored for this provider.",
)
@click.option(
    "--device-code/--browser",
    default=None,
    help="Use device authorization or a local browser callback when supported.",
)
@click.option("--method", "login_method", type=click.Choice(("device", "browser", "manual_callback")))
@click.option("--format", "output_format", type=_FORMAT_CHOICE, default="text", show_default=True)
@click.pass_context
def auth_login_command(
    ctx: click.Context,
    provider: str,
    allow_account_switch: bool,
    device_code: bool | None,
    login_method: str | None,
    output_format: str,
) -> None:
    """Authenticate a compatible Model provider."""

    from a13n_harness_ui.model_accounts.models import Provider

    if device_code is None and provider in {item.value for item in Provider}:
        device_code = login_method != "browser"
    _execute(
        _request(
            ctx,
            command="auth",
            action="login",
            provider=provider,
            allow_account_switch=allow_account_switch,
            device_code=device_code,
            login_method=login_method,
            output_format=OutputFormat(output_format),
        )
    )


@auth_group.command("sources")
@click.argument("provider", callback=_provider_argument)
@click.option("--format", "output_format", type=_FORMAT_CHOICE, default="text")
@click.pass_context
def auth_sources_command(ctx: click.Context, provider: str, output_format: str) -> None:
    """List supported saved account sources without exposing credentials."""
    _execute(
        _request(ctx, command="auth", action="sources", provider=provider, output_format=OutputFormat(output_format))
    )


@auth_group.command("select")
@click.argument("provider", callback=_provider_argument)
@click.option("--source", "account_source", required=True, type=click.Choice(("native", "copilot_cli_file")))
@click.option("--account", "account_id", required=True)
@click.option("--format", "output_format", type=_FORMAT_CHOICE, default="text")
@click.pass_context
def auth_select_command(
    ctx: click.Context, provider: str, account_source: str, account_id: str, output_format: str
) -> None:
    """Explicitly replace the account and credential-source binding stored in this data root."""
    _execute(
        _request(
            ctx,
            command="auth",
            action="select",
            provider=provider,
            account_source=account_source,
            account_id=account_id,
            output_format=OutputFormat(output_format),
        )
    )


@auth_group.command("logout")
@click.argument("provider", callback=_provider_argument)
@click.option("--format", "output_format", type=_FORMAT_CHOICE, default="text", show_default=True)
@click.pass_context
def auth_logout_command(ctx: click.Context, provider: str, output_format: str) -> None:
    """Remove the selected locally stored Model credentials."""

    _execute(
        _request(
            ctx,
            command="auth",
            action="logout",
            provider=provider,
            output_format=OutputFormat(output_format),
        )
    )


def _root_context(ctx: click.Context) -> _CliContext:
    root = ctx.find_root().obj
    if not isinstance(root, _CliContext):
        raise RuntimeError("Harness UI CLI context is unavailable")
    return root


def _request(ctx: click.Context, **values: Any) -> CliRequest:
    root = _root_context(ctx)
    options: dict[str, Any] = {
        "config_path": root.config_path,
        "data_root": root.data_root,
        "display": root.display,
        "no_update_check": root.no_update_check,
        "thread_id": root.thread_id,
        "agent_id": root.agent_id,
        "environment_mode": root.environment_mode,
        "environment_profile_id": root.environment_profile_id,
    }
    options.update({key: value for key, value in values.items() if value is not None})
    return CliRequest(**options)


def _validate_environment_selection(mode: str | None, profile_id: str | None) -> None:
    if mode is not None and profile_id is not None:
        raise click.UsageError("--environment-mode cannot be combined with --environment-profile.")
    from a13n_harness_ui.environment_profiles import environment_profile_id_for_mode, require_supported_local_profile

    try:
        require_supported_local_profile(environment_profile_id_for_mode(mode) if mode is not None else profile_id)
    except ValueError as exc:
        raise click.UsageError(str(exc)) from exc


def _execute(request: CliRequest) -> None:
    _validate_environment_selection(request.environment_mode, request.environment_profile_id)
    if request.thread_id is not None and any(
        value is not None
        for value in (
            request.agent_id,
            request.environment_mode,
            request.environment_profile_id,
            request.title,
        )
    ):
        raise click.UsageError(
            "--resume cannot be combined with Agent, Environment, or title overrides. Resume first, then use /environment explicitly."
        )
    from a13n_harness_ui.errors import HarnessUiError

    if request.command in {None, "setup", "add"}:
        from a13n_harness_ui.terminal import start

        start(request)
        return
    from a13n_harness_ui.cli_runtime import _run

    try:
        exit_code = asyncio.run(_run(request))
    except KeyboardInterrupt as exc:
        if request.command == "auth" and request.action == "login":
            raise click.exceptions.Exit(130) from exc
        return
    except HarnessUiError as exc:
        if request.output_format is OutputFormat.json:
            click.echo(json.dumps({"error": {"code": exc.code, "message": str(exc)}}, ensure_ascii=False))
        else:
            click.echo(f"Error [{exc.code}]: {exc}", err=True)
        raise click.exceptions.Exit(1) from exc
    if exit_code:
        raise click.exceptions.Exit(exit_code)


@cache
def _limit_malloc_arenas() -> None:
    """Tune glibc in this process without changing the child environment."""
    if sys.platform != "linux" or "MALLOC_ARENA_MAX" in os.environ:
        return
    try:
        if not os.confstr("CS_GNU_LIBC_VERSION"):
            return
        import ctypes

        ctypes.CDLL(None).mallopt(-8, 2)  # glibc M_ARENA_MAX
    except (AttributeError, ImportError, OSError, ValueError):
        pass


def main(argv: Sequence[str] | None = None) -> None:
    """Run the Click command tree from the console-script boundary."""

    _limit_malloc_arenas()
    try:
        exit_code = cli.main(
            args=None if argv is None else list(argv), prog_name="a13n-harness-ui", standalone_mode=False
        )
        if isinstance(exit_code, int) and exit_code:
            raise SystemExit(exit_code)
    except click.exceptions.Exit as exc:
        if exc.exit_code:
            raise SystemExit(exc.exit_code) from exc
    except click.ClickException as exc:
        exc.show()
        raise SystemExit(exc.exit_code) from exc
    except click.Abort as exc:
        click.echo("Aborted!", err=True)
        raise SystemExit(1) from exc
