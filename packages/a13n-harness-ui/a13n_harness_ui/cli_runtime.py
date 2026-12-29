"""Lazy application handlers for the terminal executable."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Mapping
from contextlib import AbstractAsyncContextManager
from dataclasses import fields, is_dataclass
from datetime import datetime
from enum import Enum
from pathlib import Path

import click
from a13n_harness.providers.model.oauth import CodexLoginResult, CopilotCredentials, GrokCredentials
from a13n_logging import LogFormat, configure_logging
from anyio import fail_after
from pydantic import BaseModel

from a13n_harness_ui.app import HarnessUiApp, open_harness_ui_app
from a13n_harness_ui.cli import CliRequest, OutputFormat
from a13n_harness_ui.composition import AgentCompositionResolver
from a13n_harness_ui.configuration import LoadedHarnessUiConfiguration, empty_harness_ui_configuration
from a13n_harness_ui.content_plugins import ContentPluginStore, InstalledContentPlugin
from a13n_harness_ui.errors import ConfigurationError, HarnessUiError, ThreadError
from a13n_harness_ui.extensions import HarnessUiExtensionCatalog
from a13n_harness_ui.model_accounts import (
    GrokLoginRequest,
)
from a13n_harness_ui.settings_loader import (
    HarnessUiSettingsSource,
    ensure_default_directories,
    load_harness_ui_settings,
    resolve_harness_ui_data_root,
    resolve_harness_ui_settings_path,
)
from a13n_harness_ui.surfaces import (
    RootOperationStatus,
    RootOperationView,
    TranscriptPart,
)


async def _run(request: CliRequest) -> int:
    if request.command == "config" and request.action == "path":
        path = resolve_harness_ui_settings_path(request.config_path)
        _print_projection(
            {
                "configuration_path": str(path),
                "data_root": str(resolve_harness_ui_data_root(path, data_root=request.data_root)),
            },
            request.output_format,
        )
        return 0
    source = await load_harness_ui_settings(request.config_path, data_root=request.data_root)
    if request.command == "config" and request.action == "validate":
        return await _validate_configuration(source, request.output_format)
    await asyncio.to_thread(ensure_default_directories, source)
    settings = source.settings
    configure_logging(
        level=settings.log_level,
        log_format=LogFormat(settings.log_format),
        logger_names=("a13n_harness_ui", "uvicorn") if request.command == "webui" else ("a13n_harness_ui",),
    )
    if request.command == "plugin":
        return await _run_content_plugins(request, settings.storage.data_root)
    use_device_code = request.device_code is not False

    def app_factory() -> AbstractAsyncContextManager[HarnessUiApp]:
        return open_harness_ui_app(
            settings,
            configuration_path=source.path,
            configuration_error=source.candidate_error,
            host_mode="webui" if request.command == "webui" else "local",
            app_host="webui" if request.command == "webui" else "acp_stdio" if request.command == "acp" else "cli",
            share_computer=request.share_computer if request.command == "webui" else None,
            unattended=request.unattended or request.command == "run",
            mcp_input_enabled=request.command == "acp" and not request.unattended,
            browser_no_sandbox=request.browser_no_sandbox,
            codex_login=(
                None
                if request.command == "webui"
                else lambda request: _codex_cli_login(request, device_code=use_device_code)
            ),
            copilot_login=None if request.command == "webui" else _copilot_cli_login,
            grok_login=(
                None
                if request.command == "webui"
                else lambda request: _grok_cli_login(request, device_code=use_device_code)
            ),
        )

    if request.command == "webui":
        from a13n_harness_ui.webui import run

        await run(
            app_factory,
            host=request.web_host,
            port=request.web_port,
            api_key=request.web_api_key,
            dangerously_bypass_permission=request.dangerously_bypass_permission,
            no_update_check=request.no_update_check,
        )
        return 0

    if request.command == "acp":
        from a13n_harness_ui.acp_stdio import acp_instance, serve
        from a13n_harness_ui.environment_profiles import environment_profile_id_for_mode
        from a13n_harness_ui.thread_service import RootThreadDefaults

        profile_id = request.environment_profile_id
        if request.environment_mode is not None:
            profile_id = environment_profile_id_for_mode(request.environment_mode)
        with acp_instance(settings.storage.data_root):
            await serve(
                app_factory(),
                unattended=request.unattended,
                defaults=RootThreadDefaults(agent_id=request.agent_id, environment_profile_id=profile_id),
            )
        return 0

    async with app_factory() as app:
        if count := app.app_plugins.attention_count:
            click.echo(f"App Plugin startup: {count} App(s) need attention. Run 'extensions' for details.", err=True)
        if request.command == "run":
            return await _run_one_shot(app, request)
        return await _run_management(app, request)


async def _validate_configuration(source: HarnessUiSettingsSource, output_format: OutputFormat) -> int:
    candidate = source.configuration
    error: HarnessUiError | None = source.candidate_error
    warnings: list[str] = []
    if error is None:
        try:
            if candidate is None:
                plugins = await ContentPluginStore(source.settings.storage.data_root / "content-plugins").list()
                candidate = empty_harness_ui_configuration(plugins)
            catalog = HarnessUiExtensionCatalog(provider_plugins=source.settings.provider_plugins)
            AgentCompositionResolver(catalog).validate_generation(candidate, warnings=warnings)
        except HarnessUiError as exc:
            error = exc
    _print_projection(
        {
            "valid": error is None,
            "content_plugin_diagnostics": candidate.content_plugin_diagnostics if candidate else (),
            "capability_warnings": warnings,
            "candidate_generation_digest": candidate.source_digest if candidate else None,
            "accepted_generation_digest": None,
            "error": None if error is None else {"code": error.code, "message": str(error)},
        },
        output_format,
    )
    return int(error is not None)


async def _run_content_plugins(request: CliRequest, data_root: Path) -> int:
    store = ContentPluginStore(data_root / "content-plugins")
    if request.action == "install":
        if request.repository is None:
            raise RuntimeError("Plugin install requires a repository")
        installed = await store.install(
            request.repository,
            plugin_id=request.plugin_id,
            ref=request.ref,
        )
        _print_projection({"installed": _content_plugin_projection(installed)}, request.output_format)
        return 0
    if request.action == "list":
        plugins = await store.list()
        _print_projection(
            {
                "plugins": tuple(_content_plugin_projection(item) for item in plugins),
                "diagnostics": tuple(store.diagnostics),
            },
            request.output_format,
        )
        return 0
    if request.plugin_id is None:
        raise RuntimeError("Plugin uninstall requires a plugin ID")
    removed = await store.uninstall(request.plugin_id)
    _print_projection(removed, request.output_format)
    return 0


def _content_plugin_projection(plugin: InstalledContentPlugin) -> dict[str, str]:
    return {
        "plugin_id": plugin.plugin_id,
        "name": plugin.name,
        "version": plugin.version,
        "description": plugin.description,
        "repository": plugin.repository,
        "commit": plugin.commit,
        "path": plugin.path,
    }


def _present_login(**values: object) -> None:
    if values.get("verification_url"):
        click.echo(f"Open this URL to authenticate:\n{values['verification_url']}", err=True)
    if values.get("user_code"):
        click.echo(f"Confirm this code in your browser: {values['user_code']}", err=True)
    if values.get("message"):
        click.echo(values["message"], err=True)
    click.echo("Waiting for authorization (Ctrl+C to cancel)...", err=True)


async def _codex_cli_login(request: object, *, device_code: bool = True) -> CodexLoginResult:
    from a13n_harness_ui.model_accounts.codex import CodexLoginRequest
    from a13n_harness_ui.model_accounts.login import authorize_codex

    if not isinstance(request, CodexLoginRequest):
        raise TypeError("Codex login requires CodexLoginRequest")
    with fail_after(900):
        return await authorize_codex(request, "device" if device_code else "browser", _present_login)


async def _copilot_cli_login(request: object) -> CopilotCredentials:
    from a13n_harness_ui.model_accounts.copilot import CopilotLoginRequest
    from a13n_harness_ui.model_accounts.login import authorize_copilot

    if not isinstance(request, CopilotLoginRequest):
        raise TypeError("Copilot login requires CopilotLoginRequest")
    with fail_after(900):
        return await authorize_copilot(request, "device", _present_login)


async def _grok_cli_login(request: object, *, device_code: bool = True) -> GrokCredentials:
    from a13n_harness_ui.model_accounts.login import authorize_grok

    if not isinstance(request, GrokLoginRequest):
        raise TypeError("Grok login requires GrokLoginRequest")
    with fail_after(900):
        return await authorize_grok(request, "device" if device_code else "browser", _present_login)


async def _run_management(app: HarnessUiApp, request: CliRequest) -> int:
    if request.command == "config":
        if request.action == "subagents":
            from a13n_harness_ui.configuration.loader import parse_canonical_markdown
            from a13n_harness_ui.subagents import builtin_subagent_sources

            configuration = await _require_configuration(app)
            included = configuration.document.subagents.include
            catalog = [
                parse_canonical_markdown(Path(f"{name}.md"), content) for name, content in builtin_subagent_sources()
            ]
            _print_projection(
                {
                    "configuration_key": "subagents.include",
                    "subagents": [
                        {
                            "name": child.name,
                            "id": child.id,
                            "description": child.description,
                            "included": child.name in included,
                        }
                        for child in catalog
                    ],
                },
                request.output_format,
            )
            return 0
        if request.action == "show":
            configuration = await _require_configuration(app)
            from a13n_harness_ui.configuration.views import agent_tool_search_view

            payload = configuration.model_dump(mode="json")
            payload["tool_search_previews"] = [
                agent_tool_search_view(configuration, agent).model_dump(mode="json")
                for agent in configuration.agents.values()
                if agent.tool_search is not None
            ]
            _print_projection(payload, request.output_format)
            return 0
    if request.command == "import":
        if request.product is None or request.scope is None:
            raise RuntimeError("Subagent import requires a product and scope")
        preview = await app.preview_subagent_import(
            product=request.product,
            scope=request.scope,
            project_root=request.project_root,
            user_home=request.user_home,
        )
        applied: list[object] = []
        if request.apply:
            for candidate in preview.candidates:
                if candidate.status == "ready":
                    applied.append(await app.apply_subagent_import(candidate))
        _print_projection(
            {
                "dry_run": not request.apply,
                "preview": preview,
                "applied": applied,
            },
            request.output_format,
        )
        return 0 if all(item.status != "invalid" for item in preview.candidates) else 1

    if request.command == "environment":
        if request.action == "status":
            _print_projection(await app.envd_runtime_status(), request.output_format)
        elif request.action in {"check", "configure"}:
            from typing import cast

            from a13n_harness_ui.environment_profiles import LocalProfileId

            profile = cast(LocalProfileId, request.environment_profile_id)
            if request.output_format is OutputFormat.text and profile != "environment-native":
                click.echo("Preparing local runtime; downloading the matching version if needed…", err=True)
                if profile == "environment-desktop":
                    click.echo(
                        "Approve desktop permissions on the Harness Host. This may take up to two minutes.", err=True
                    )
            readiness = (
                await app.configure_local_environment(profile)
                if request.action == "configure"
                else await app.preflight_environment(profile)
            )
            _print_projection(readiness, request.output_format)
            if readiness.ready and request.action == "configure" and request.output_format is OutputFormat.text:
                click.echo("Default saved for new conversations. Existing Threads are unchanged.")
            return 0 if readiness.ready else 1
        else:
            _print_projection({"environment_profiles": await app.environment_profiles()}, request.output_format)
        return 0

    if request.command == "extensions":
        _print_projection(
            {
                "extensions": await app.list_catalog(),
                "diagnostics": (await app.model_choices()).diagnostics,
                "app_plugins": app.app_plugins.inventory(),
            },
            request.output_format,
        )
        return 0

    if request.command == "doctor":
        status = await app.status()
        references = await app.list_catalog()
        projection = {
            "status": status,
            "catalog": {
                "total": len(references),
                "ambiguous": [item for item in references if not item.configurable],
            },
        }
        _print_projection(projection, request.output_format)
        return 0 if status.candidate_error_code is None else 1

    if request.command != "auth" or request.action is None:
        raise RuntimeError("Unsupported Harness UI CLI command")
    if request.action.startswith("key-"):
        from a13n_harness_ui.model_accounts.api_keys import ApiKeyInput

        if request.action == "key-list":
            _print_projection(await app.list_api_keys(), request.output_format)
        elif request.action == "key-set" and request.ref is not None and request.credential_key is not None:
            _print_projection(
                await app.put_api_key(ApiKeyInput(credential_ref=request.ref, key=request.credential_key)),
                request.output_format,
            )
        elif request.action == "key-delete" and request.ref is not None:
            await app.delete_api_key(request.ref)
            _print_projection({"credential_ref": request.ref, "deleted": True}, request.output_format)
        return 0
    connections = {
        item.account.provider: item for item in (await app.model_choices()).connections if item.account is not None
    }
    if request.action == "status" and request.provider is None:
        result: object = {"accounts": [await app.inspect_model_account(provider) for provider in connections]}
    else:
        if request.provider is None:
            raise RuntimeError("Authentication command requires a provider")
        provider = request.provider
        connection = connections.get(provider)
        if connection is None:
            raise HarnessUiError(
                f"Model Provider {provider} is unavailable. See extensions for diagnostics.",
                code="model_provider_unavailable",
            )
        if request.action == "status":
            result = await app.inspect_model_account(provider)
        elif request.action == "sources":
            result = await app.model_account_candidates(provider)
        elif request.action == "select":
            from a13n_harness_ui.model_accounts.models import AccountSelection

            selection = AccountSelection.model_validate(
                {"source": request.account_source, "account_id": request.account_id}
            )
            result = await app.select_model_account(provider, selection)
        elif (
            request.action == "login"
            and connection is not None
            and connection.authentication in {"chatgpt_subscription", "plugin_subscription"}
        ):
            from a13n_harness_ui.model_accounts.login import LoginRequest

            assert connection.account is not None
            method = (
                request.login_method
                or ("device" if request.device_code is True else "browser" if request.device_code is False else None)
                or connection.account.login_methods[0]
            )
            if connection.authentication == "chatgpt_subscription":
                method = "manual_callback"
            if method != "device" and method != "browser" and method != "manual_callback":
                raise HarnessUiError("Unknown login method.", code="login_method_unsupported")
            status = await app.start_login(
                LoginRequest(provider=provider, method=method, allow_account_switch=request.allow_account_switch)
            )
            displayed = False
            while status.state in {"starting", "waiting"}:
                if status.state == "waiting" and not displayed:
                    _present_login(
                        verification_url=status.verification_url, user_code=status.user_code, message=status.message
                    )
                    if method != "manual_callback":
                        displayed = True
                        continue
                    callback_url = await asyncio.to_thread(
                        lambda: click.prompt("Paste the complete callback URL", hide_input=True)
                    )
                    try:
                        await app.submit_login_callback(status.session_id, callback_url)
                    except HarnessUiError as error:
                        if error.code != "login_callback_invalid":
                            raise
                        click.echo(str(error), err=True)
                    else:
                        displayed = True
                    finally:
                        callback_url = ""
                await asyncio.sleep(0.2)
                status = await app.login_status(status.session_id)
            if status.state != "succeeded":
                raise HarnessUiError(
                    status.message or "Provider sign-in failed.", code=status.error_code or "oauth_login_failed"
                )
            result = await app.inspect_model_account(provider)
        elif request.action == "login":
            result = await app.login_model_account(
                provider,
                allow_account_switch=request.allow_account_switch,
            )
        else:
            result = {"provider": provider, "logged_out": await app.logout_model_account(provider)}
    _print_projection(result, request.output_format)
    return 0


async def _require_configuration(app: HarnessUiApp) -> LoadedHarnessUiConfiguration:
    configuration = await app.current_configuration()
    if configuration is None:
        raise ConfigurationError(
            "No accepted Harness UI configuration is available.",
            code="configuration_unavailable",
        )
    return configuration


async def _run_one_shot(
    app: HarnessUiApp,
    request: CliRequest,
) -> int:
    if request.prompt is None:
        raise RuntimeError("Headless Run requires a prompt")
    from a13n_harness_ui.interactive.backend import SessionBackend
    from a13n_harness_ui.interactive.rendering import Status

    backend = SessionBackend(app, request, Path.cwd(), Status())
    await backend.initialize()
    thread_id = await backend.ensure_session()

    receipt = await app.submit_thread(thread_id=thread_id, prompt=request.prompt, model_overrides=backend.overrides)
    operation = await app.wait_root_operation(receipt.receipt_id)
    if request.output_format is OutputFormat.json:
        click.echo(operation.model_dump_json())
    else:
        parts: tuple[TranscriptPart, ...] = ()
        outcome = operation.outcome
        if (
            operation.status is RootOperationStatus.completed
            and outcome is not None
            and isinstance(outcome.execution.output, str)
            and (continuation := outcome.continuation.continuation_id) is not None
        ):
            try:
                page = await app.get_thread_transcript(
                    thread_id=thread_id, expected_continuation_id=continuation, limit=1
                )
            except ThreadError as exc:
                if exc.code != "thread_history_continuation_changed":
                    raise
            else:
                if page.entries and page.entries[-1].message_kind == "response":
                    parts = page.entries[-1].parts
        _print_text_result(operation, parts=parts)
    return 0 if operation.status is RootOperationStatus.completed else 1


def _print_text_result(operation: RootOperationView, *, parts: tuple[TranscriptPart, ...] = ()) -> None:
    outcome = operation.outcome
    if operation.status is RootOperationStatus.completed and outcome is not None:
        output = outcome.execution.output
        if isinstance(output, str):
            from a13n_harness_ui.interactive.citations import cited_reply_text

            click.echo(cited_reply_text(output, parts))
        elif output is not None:
            click.echo(_render_text(_jsonable(output)))
        cleanup_count = len(outcome.environment.cleanup_failures)
        if cleanup_count:
            noun = "failure" if cleanup_count == 1 else "failures"
            click.echo(f"Warning: environment cleanup reported {cleanup_count} {noun}.", err=True)
        return
    failure = operation.failure or (None if outcome is None else outcome.execution.failure)
    if failure is not None:
        click.echo(f"Error [{failure.code}]: {failure.message}", err=True)
        if failure.retry_hint and failure.code != "model_recovery_exhausted":
            click.echo(f"Retry: {failure.retry_hint}", err=True)
    elif operation.status is RootOperationStatus.suspended:
        click.echo("Run suspended: deferred tool requests require attention.", err=True)
    else:
        click.echo(f"Run ended with status: {operation.status.value}.", err=True)


def _print_projection(value: object, output_format: OutputFormat) -> None:
    payload = _jsonable(value)
    if output_format is OutputFormat.json:
        click.echo(json.dumps(payload, ensure_ascii=False, separators=(",", ":")))
    else:
        click.echo(_render_text(payload))


def _render_text(value: object) -> str:
    lines = _value_lines(value, indent=0)
    return "\n".join(lines) if lines else "-"


def _value_lines(value: object, *, indent: int) -> list[str]:
    prefix = " " * indent
    if isinstance(value, Mapping):
        if not value:
            return [f"{prefix}-"]
        lines: list[str] = []
        for key, item in value.items():
            lines.extend(_field_lines(str(key), item, indent=indent))
        return lines
    if isinstance(value, list):
        if not value:
            return [f"{prefix}-"]
        lines = []
        for item in value:
            lines.extend(_list_item_lines(item, indent=indent))
        return lines
    return [f"{prefix}{_text_scalar(value)}"]


def _field_lines(key: str, value: object, *, indent: int) -> list[str]:
    prefix = " " * indent
    label = _humanize_label(key)
    if isinstance(value, Mapping):
        if not value:
            return [f"{prefix}{label}: -"]
        return [f"{prefix}{label}:", *_value_lines(value, indent=indent + 2)]
    if isinstance(value, list):
        if not value:
            return [f"{prefix}{label} (0): -"]
        return [f"{prefix}{label} ({len(value)}):", *_value_lines(value, indent=indent + 2)]
    return [f"{prefix}{label}: {_text_scalar(value)}"]


def _list_item_lines(value: object, *, indent: int) -> list[str]:
    prefix = " " * indent
    if isinstance(value, Mapping):
        if not value:
            return [f"{prefix}-"]
        fields_iter = iter(value.items())
        first_key, first_value = next(fields_iter)
        first_lines = _field_lines(str(first_key), first_value, indent=indent + 2)
        lines = [f"{prefix}- {first_lines[0][indent + 2 :]}", *first_lines[1:]]
        for key, item in fields_iter:
            lines.extend(_field_lines(str(key), item, indent=indent + 2))
        return lines
    if isinstance(value, list):
        if not value:
            return [f"{prefix}- -"]
        return [f"{prefix}-", *_value_lines(value, indent=indent + 2)]
    return [f"{prefix}- {_text_scalar(value)}"]


def _humanize_label(value: str) -> str:
    replacements = {"id": "ID", "ids": "IDs", "url": "URL", "uri": "URI"}
    words = value.replace("-", "_").split("_")
    rendered = [replacements.get(word.lower(), word.lower()) for word in words]
    if rendered:
        rendered[0] = rendered[0] if rendered[0] in replacements.values() else rendered[0].capitalize()
    return " ".join(rendered)


def _text_scalar(value: object) -> str:
    if value is None or value == "":
        return "-"
    if isinstance(value, bool):
        return "yes" if value else "no"
    return str(value)


def _jsonable(value: object) -> object:
    if isinstance(value, BaseModel):
        return value.model_dump(mode="json")
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, Path):
        return str(value)
    if isinstance(value, datetime):
        return value.isoformat()
    if is_dataclass(value) and not isinstance(value, type):
        return {item.name: _jsonable(getattr(value, item.name)) for item in fields(value)}
    if isinstance(value, Mapping):
        return {str(key): _jsonable(item) for key, item in value.items()}
    if isinstance(value, (tuple, list)):
        return [_jsonable(item) for item in value]
    if value is None or isinstance(value, (str, int, float, bool)):
        return value
    return str(value)
