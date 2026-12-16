"""Installed entry point; configure logging and metrics once and select explicit operations."""

import asyncio
import json
import sys
from collections.abc import Awaitable, Callable
from contextlib import AsyncExitStack
from dataclasses import asdict
from functools import partial
from pathlib import Path
from typing import Literal, get_args

import click
import uvicorn
from a13n_logging import configure_logging
from pydantic import SecretStr, ValidationError

from a13n_service.app import build_app, check_schema, compose_apps, open_objects, open_storage
from a13n_service.app_database_cli import apps as apps_command
from a13n_service.app_database_cli import migration_errors
from a13n_service.app_definitions import app_databases, discover_apps
from a13n_service.app_dev import develop, require_local
from a13n_service.app_plugins import AppCatalog
from a13n_service.distribution import OSS
from a13n_service.infra.db import Storage
from a13n_service.infra.errors import ServiceError
from a13n_service.infra.telemetry import serve_metrics
from a13n_service.infra.websocket import DEFAULT_MESSAGE_BYTES
from a13n_service.migrations import apps as app_migrations
from a13n_service.migrations import run_objects
from a13n_service.migrations.runner import check, generate, heads, upgrade
from a13n_service.runs.environments.clients.limits import TRANSFER_FRAME_BYTES
from a13n_service.settings import ProcessRole, Settings, load_settings
from a13n_service.tenancy.bootstrap import AlreadyBootstrapped, BootstrapInput, bootstrap
from a13n_service.tenancy.users import reset_account_password, set_account_status


@click.group()
@click.version_option(package_name="a13n-service")
@click.option("--config", type=click.Path(exists=True, path_type=Path))
@click.pass_context
def main(ctx: click.Context, config: Path | None) -> None:
    try:
        apps = discover_apps()
        ctx.meta["app_plugins"] = apps
        ctx.meta["config"] = config
        ctx.obj = load_settings(config, extensions=compose_apps(OSS, apps).settings)
    except (ValueError, OSError) as error:
        # Validation errors can contain input values, including deployment secrets.
        raise click.ClickException(f"Invalid Service configuration ({type(error).__name__})") from None
    telemetry = ctx.obj.telemetry
    # Only the server writes the log file; operator commands log to stdout, so they never share its file.
    serving = ctx.invoked_subcommand == "run"
    try:
        configure_logging(
            level=telemetry.log_level,
            log_format=telemetry.log_format,
            logger_names=("a13n_service", "a13n_harness"),
            stdout=telemetry.log_stdout or not serving,
            file=telemetry.log_output() if serving else None,
        )
    except ValueError as error:
        # An unwritable telemetry.log_file; the message names the path, never a secret.
        raise click.ClickException(f"Logging could not be configured: {error}") from None


@main.command()
@click.option("--role", type=click.Choice(get_args(ProcessRole)), default="all")
@click.option("--dev-app", hidden=True)
@click.option("--dev-assets", type=click.Path(exists=True, file_okay=False, path_type=Path), hidden=True)
@click.pass_context
def run(ctx: click.Context, role: ProcessRole, dev_app: str | None, dev_assets: Path | None) -> None:
    settings: Settings = ctx.obj
    if dev_app is not None:
        require_local(settings)
    if settings.telemetry.metrics_port is not None:
        serve_metrics(settings.server.host, settings.telemetry.metrics_port)
    uvicorn.run(
        build_app(role=role, settings=settings, apps=ctx.meta["app_plugins"], dev_app=dev_app, dev_assets=dev_assets),
        host=settings.server.host,
        port=settings.server.port,
        timeout_graceful_shutdown=settings.server.shutdown_timeout,
        log_config=None,
        access_log=False,
        ws_max_size=max(DEFAULT_MESSAGE_BYTES, settings.client_environments.message_bytes, TRANSFER_FRAME_BYTES),
        ws_max_queue=8,
        ws_per_message_deflate=False,
        ssl_certfile=str(settings.server.tls_certificate) if settings.server.tls_certificate else None,
        ssl_keyfile=str(settings.server.tls_key) if settings.server.tls_key else None,
        proxy_headers=bool(settings.server.trusted_proxies),
        forwarded_allow_ips=list(settings.server.trusted_proxies),
    )


@apps_command.command("dev")
@click.argument("app_id")
@click.option("--watch", type=click.Path(exists=True, file_okay=False, path_type=Path), help="Watch Python sources.")
@click.option("--frontend", type=click.Path(exists=True, file_okay=False, path_type=Path), help="Run pnpm dev here.")
@click.option(
    "--assets", type=click.Path(exists=True, file_okay=False, path_type=Path), help="Serve development assets here."
)
@click.pass_context
def app_dev(ctx: click.Context, app_id: str, watch: Path | None, frontend: Path | None, assets: Path | None) -> None:
    """Migrate, bootstrap and run a local Service with an installed App."""
    config = ctx.meta["config"]
    if config is None:
        raise click.UsageError("Pass an explicit development configuration with a13n-service --config.")
    if not any(app.definition.app_id == app_id for app in ctx.meta["app_plugins"]):
        raise click.ClickException(f"App {app_id} is not installed in this Python environment.")
    try:
        develop(ctx.obj, config, app_id, watch, frontend, assets)
    except KeyboardInterrupt:
        pass


main.add_command(apps_command)


@main.command()
@click.option("--generate", "message", help="Autogenerate a revision against a disposable database.")
@click.option("--check", "check_only", is_flag=True, help="Verify migration/metadata parity without changing schema.")
@click.option(
    "--apps/--no-apps",
    "include_apps",
    default=True,
    help="Upgrade/check all installed App databases after Core (default: --apps). Core generation is separate.",
)
@click.pass_context
def migrate(ctx: click.Context, message: str | None, check_only: bool, include_apps: bool) -> None:
    settings: Settings = ctx.obj
    if message and include_apps and ctx.get_parameter_source("include_apps") == click.core.ParameterSource.COMMANDLINE:
        raise click.UsageError("--apps cannot be combined with --generate; use apps db revision")
    if message and check_only:
        raise click.UsageError("--generate and --check are mutually exclusive")
    if message:
        generate(settings.database, OSS, message)
    elif check_only:
        check(settings.database, OSS)
    else:
        upgrade(settings.database, OSS)
    if include_apps and not message:
        with migration_errors():
            for database in app_databases(ctx.meta["app_plugins"]):
                if check_only:
                    app_migrations.check_live(settings.database, OSS, database)
                else:
                    app_migrations.upgrade(settings.database, OSS, database)
    if not message:
        try:
            _with_storage(settings, run_objects.require_current)
        except RuntimeError as error:
            raise click.ClickException(str(error)) from None


def _with_storage[T](settings: Settings, operation: Callable[[Storage], Awaitable[T]]) -> T:
    """Run one operation against a schema this build can use, then close the pool."""

    async def run() -> T:
        storage = open_storage(settings.database)
        try:
            await check_schema(storage, heads(OSS))
            return await operation(storage)
        finally:
            await storage.close()

    return asyncio.run(run())


@main.command("migrate-run-objects")
@click.option("--apply", is_flag=True, help="Convert after stopping all Service replicas; default is read-only.")
@click.option(
    "--backup-dir",
    type=click.Path(file_okay=False, path_type=Path),
    help="Private backup directory; required with --apply.",
)
@click.option("--limit", type=click.IntRange(1, 1000), default=100, show_default=True)
@click.pass_obj
def migrate_run_objects(settings: Settings, apply: bool, backup_dir: Path | None, limit: int) -> None:
    """Convert legacy display pointers, messages and uncompressed checkpoints after schema migration."""
    if apply and backup_dir is None:
        raise click.UsageError("--apply requires --backup-dir")

    async def operation(storage: Storage) -> int:
        async with AsyncExitStack() as stack:
            objects = await open_objects(stack, settings.objects)
            return await run_objects.migrate(storage, objects, backup_dir=backup_dir, apply=apply, limit=limit)

    try:
        count = _with_storage(settings, operation)
    except RuntimeError as error:
        raise click.ClickException(str(error)) from None
    except Exception as error:
        # Object and validation failures can carry saved conversation contents or credential-bearing URLs.
        raise click.ClickException(f"Run object conversion failed ({type(error).__name__})") from None
    click.echo(json.dumps({"converted" if apply else "verified": count, "limit": limit}))


@main.command("bootstrap")
@click.option("--email", required=True)
@click.option("--password-stdin", is_flag=True, help="Read the password from the first line of standard input.")
@click.pass_context
def bootstrap_command(ctx: click.Context, email: str, password_stdin: bool) -> None:
    """Create the first organization, workspace and administrator; exit 3 when already initialized."""
    if password_stdin:
        password = sys.stdin.readline().removesuffix("\n")
    else:
        password = click.prompt("Password", hide_input=True, confirmation_prompt=True)
    try:
        request = BootstrapInput(email=email, password=SecretStr(password))
    except ValidationError:
        raise click.ClickException("Bootstrap refused: invalid email, or a password under 8 characters") from None
    try:
        apps = AppCatalog(tuple(app.manifest for app in ctx.meta["app_plugins"]))
        result = _with_storage(
            ctx.obj, partial(bootstrap, request=request, apps=apps, enable_apps=ctx.obj.plugins.bootstrap_enabled_apps)
        )
    except AlreadyBootstrapped:
        click.echo("Bootstrap refused: the Service is already initialized", err=True)
        ctx.exit(3)
    except ServiceError as error:
        raise click.ClickException(error.message) from None
    click.echo(json.dumps(asdict(result)))


@main.group()
def user() -> None:
    """Operator actions on user accounts, outside any tenant's authority."""


@user.command("disable")
@click.option("--email")
@click.option("--principal-id")
@click.pass_obj
def disable_user(settings: Settings, email: str | None, principal_id: str | None) -> None:
    """Refuse the user's authentication; accepted work stops at its next authority refresh."""
    _set_status(settings, email, principal_id, "disabled")


@user.command("enable")
@click.option("--email")
@click.option("--principal-id")
@click.pass_obj
def enable_user(settings: Settings, email: str | None, principal_id: str | None) -> None:
    """Restore a disabled user with the grants and keys it had."""
    _set_status(settings, email, principal_id, "active")


@user.command("reset-password")
@click.option("--email")
@click.option("--principal-id")
@click.option("--password-stdin", is_flag=True, help="Read the password from the first line of standard input.")
@click.pass_obj
def reset_user_password(settings: Settings, email: str | None, principal_id: str | None, password_stdin: bool) -> None:
    """Set a new password for an active local-password user and revoke their sessions and links."""
    if bool(email) == bool(principal_id):
        raise click.UsageError("Specify exactly one of --email or --principal-id")
    if password_stdin:
        password = sys.stdin.readline().removesuffix("\n")
    else:
        password = click.prompt("Password", hide_input=True, confirmation_prompt=True)
    if len(password) < 8 or len(password) > 1024:
        raise click.ClickException("Password reset refused: password must be between 8 and 1024 characters")
    try:
        user_id = _with_storage(
            settings,
            partial(
                reset_account_password,
                settings=settings,
                email=email.lower() if email else None,
                password=SecretStr(password),
                principal_id=principal_id,
            ),
        )
    except ServiceError as error:
        raise click.ClickException(error.message) from None
    click.echo(json.dumps({"id": user_id}))


def _set_status(
    settings: Settings, email: str | None, principal_id: str | None, status: Literal["active", "disabled"]
) -> None:
    if bool(email) == bool(principal_id):
        raise click.UsageError("Specify exactly one of --email or --principal-id")
    try:
        user_id = _with_storage(
            settings,
            partial(
                set_account_status, email=email.lower() if email else None, principal_id=principal_id, status=status
            ),
        )
    except ServiceError as error:
        raise click.ClickException(error.message) from None
    click.echo(json.dumps({"id": user_id, "status": status}))


if __name__ == "__main__":
    main()
