"""Single-screen onboarding over the App's existing publication boundary."""

from __future__ import annotations

import asyncio
import shlex
from collections.abc import Awaitable, Callable
from contextlib import suppress
from pathlib import Path
from typing import TYPE_CHECKING
from uuid import uuid4

from anyio import CancelScope
from prompt_toolkit.application import Application
from prompt_toolkit.filters import Condition
from prompt_toolkit.formatted_text import FormattedText
from prompt_toolkit.key_binding import KeyBindings, KeyPressEvent
from prompt_toolkit.layout import ConditionalContainer, HSplit, Layout, Window
from prompt_toolkit.layout.controls import FormattedTextControl
from prompt_toolkit.styles import Style
from prompt_toolkit.utils import get_cwidth
from prompt_toolkit.widgets import TextArea

from a13n_harness_ui.errors import HarnessUiError

from .selection import Choice, Question, Selection, resolve_choice
from .terminal_text import terminal_text
from .theme import prompt_toolkit_style_rules, resolve_theme

if TYPE_CHECKING:
    from a13n_harness_ui.acp_auth import AcpAuthMethod
    from a13n_harness_ui.app import HarnessUiApp
    from a13n_harness_ui.configuration.models import AcpAgentCandidate
    from a13n_harness_ui.model_authoring import AccountConnection
    from a13n_harness_ui.setup import SetupStatus

    from .backend import SessionBackend
    from .setup import SetupWizard
    from .shell import CliShell


class SetupCancelled(Exception):
    """Leave setup without requesting further publication."""


class SetupBack(Exception):
    """Return to the preceding explicit selection."""


class LandingScreen:
    """One terminal owner across loading, questions, account actions, and preview."""

    def __init__(self) -> None:
        self.title = "Harness UI · Startup"
        self.notice = "Checking local configuration…"
        self.question: Question | None = None
        self.selection: Selection | None = None
        self.cancel_requested = False
        self._answer: asyncio.Future[str] | None = None
        self._task: asyncio.Task[None] | None = None
        self._owner: asyncio.Task[object] | None = None
        self._ready = asyncio.Event()
        self.field = TextArea(
            multiline=False,
            prompt="> ",
            height=1,
            password=Condition(lambda: self.question is not None and self.question.password),
        )
        keys = KeyBindings()

        @keys.add("enter", eager=True)
        def confirm(event: KeyPressEvent) -> None:
            if self._answer is None or self._answer.done() or self.question is None:
                return
            value = self.field.text.strip()
            if not value:
                value = self.selection.answer() if self.selection is not None else self.question.default
            self._answer.set_result(value)

        @keys.add("up", filter=Condition(lambda: self.selection is not None and not self.field.text))
        def previous(event: KeyPressEvent) -> None:
            assert self.selection is not None
            self.selection.move(-1)

        @keys.add("down", filter=Condition(lambda: self.selection is not None and not self.field.text))
        def following(event: KeyPressEvent) -> None:
            assert self.selection is not None
            self.selection.move(1)

        @keys.add(
            " ",
            filter=Condition(lambda: self.selection is not None and self.selection.multiple and not self.field.text),
        )
        def toggle(event: KeyPressEvent) -> None:
            assert self.selection is not None
            self.selection.toggle()

        @keys.add("escape")
        def back(event: KeyPressEvent) -> None:
            if self._answer is not None and not self._answer.done():
                self._answer.set_exception(SetupBack())

        @keys.add("c-c")
        @keys.add("c-d")
        def cancel(event: KeyPressEvent) -> None:
            if self._answer is not None and not self._answer.done():
                self._answer.set_exception(SetupCancelled())
            elif self._owner is not None:
                self.cancel_requested = True
                self._owner.cancel()

        self.application: Application[None] = Application(
            layout=Layout(
                HSplit(
                    [
                        Window(height=1),
                        Window(
                            FormattedTextControl(lambda: "  " + self.title),
                            height=1,
                            style="class:session-selector.title",
                        ),
                        Window(height=1),
                        Window(
                            FormattedTextControl(lambda: "  " + terminal_text(self.notice)),
                            wrap_lines=True,
                            dont_extend_height=True,
                        ),
                        Window(
                            FormattedTextControl(
                                lambda: "  " + terminal_text(self.question.text) if self.question else ""
                            ),
                            wrap_lines=True,
                            dont_extend_height=True,
                        ),
                        Window(height=1),
                        Window(FormattedTextControl(self._choices), wrap_lines=True, dont_extend_height=True),
                        ConditionalContainer(self.field, filter=Condition(lambda: self.question is not None)),
                        Window(),
                        Window(
                            FormattedTextControl(
                                lambda: (
                                    "  Up/Down move · Space toggle · Enter confirm · Esc back · Ctrl+C cancel"
                                    if self.selection is not None and self.selection.multiple
                                    else "  Enter continue · Esc back · Ctrl+C cancel"
                                    if self.question
                                    else "  Working · Ctrl+C cancels"
                                )
                            ),
                            height=1,
                        ),
                    ]
                ),
                focused_element=self.field,
            ),
            key_bindings=keys,
            full_screen=True,
            mouse_support=False,
            style=Style.from_dict(
                {
                    **prompt_toolkit_style_rules(resolve_theme("auto")),
                    "selection.focus": "reverse",
                    "selection.description": "fg:ansibrightblack",
                    "selection.hint": "fg:ansibrightblack",
                }
            ),
        )

    def _choices(self) -> FormattedText:
        if self.selection is not None:
            size = self.application.output.get_size()
            columns = max(1, size.columns)

            def wrapped_rows(text: str) -> int:
                return sum(max(1, (get_cwidth(line) + columns - 1) // columns) for line in text.splitlines())

            header = wrapped_rows("  " + self.notice)
            if self.question is not None:
                header += wrapped_rows("  " + terminal_text(self.question.text))
            # Title/spacers, one input row, and the footer own six fixed rows.
            available = max(1, size.rows - 6 - header)
            lines = self.selection.lines(max_choices=1, descriptions=True)[:-1]
            for count in range(2, min(len(self.selection.choices), available) + 1):
                candidate = self.selection.lines(max_choices=count, descriptions=True)[:-1]
                if wrapped_rows("".join(text for _style, text in candidate)) > available:
                    break
                lines = candidate
            return FormattedText(lines)
        if self.question is not None:
            return FormattedText([("", f"Default: {terminal_text(self.question.default) or '(none)'}")])
        return FormattedText([])

    def emit(self, text: str) -> None:
        self.notice = terminal_text(text)
        self.application.invalidate()

    async def ask(self, question: Question, selection: Selection | None = None) -> str:
        self.question, self.selection = question, selection
        self.field.text = ""
        self._answer = asyncio.get_running_loop().create_future()
        self.application.layout.focus(self.field)
        self.application.invalidate()
        try:
            return await self._answer
        finally:
            self.field.buffer.reset()
            self.question, self.selection, self._answer = None, None, None
            self.application.invalidate()

    async def __aenter__(self) -> LandingScreen:
        self._owner = asyncio.current_task()
        self._task = asyncio.create_task(
            self.application.run_async(pre_run=self._ready.set, set_exception_handler=False)
        )
        self._task.add_done_callback(lambda task: self._ready.set())
        await self._ready.wait()
        if self._task.done():
            self._task.result()
        return self

    async def run_chat(self, shell: CliShell, backend: SessionBackend) -> None:
        """Replace the startup view without leaving the alternate screen."""
        assert self._task is not None
        self.application.layout = shell.app.layout
        self.application.key_bindings = shell.app.key_bindings
        self.application.style = shell.app.style
        self.application.mouse_support = shell.app.mouse_support
        self.application.renderer.mouse_support = shell.app.mouse_support
        self.application.min_redraw_interval = shell.app.min_redraw_interval
        shell.app = self.application
        self.application.invalidate()
        await shell.run(backend, terminal_task=self._task)

    async def close(self) -> None:
        if self._task is not None:
            if not self._task.done():
                self.application.exit()
            try:
                await self._task
            finally:
                self._task = None

    async def __aexit__(self, exc_type: object, exc: object, traceback: object) -> None:
        task = self._task
        try:
            with CancelScope(shield=True):
                await self.close()
        except asyncio.CancelledError:
            # run_chat has already observed this task's cancellation. Do not
            # replace an App failure raised while unwinding its task groups.
            if exc is None or task is None or not task.cancelled():
                raise


type Ask = Callable[[Question, Selection | None], Awaitable[str]]


async def _choose(ask_user: Ask, title: str, choices: tuple[Choice, ...]) -> str:
    values = tuple(choice.value for choice in choices)
    while True:
        answer = await ask_user(Question("action", title, values[0], values), Selection(choices, cursor=0))
        value = resolve_choice(answer, values)
        if isinstance(value, str) and value in values:
            return value


def _describe_accounts(status: SetupStatus) -> dict[str, str]:
    return {
        account.provider: (
            "Use existing login (refreshes when needed)"
            if account.available and account.action == "refresh"
            else "Use existing login"
            if account.available
            else account.diagnostic or f"Account action: {account.action}"
        )
        for account in status.providers
    }


async def _ensure_account(
    app: HarnessUiApp, connection: AccountConnection, ask_user: Ask, emit: Callable[[str], None]
) -> None:
    provider = connection.provider
    login_choices = {
        "manual_callback": Choice(
            "manual_callback", "Sign in and paste the callback URL", "Works when this Host is remote"
        ),
        "device": Choice("device", "Sign in with a device code", "Complete authorization in any browser"),
        "browser": Choice(
            "browser", "Sign in through a local browser", "Browser must reach this Host's loopback callback"
        ),
    }
    while True:
        status = await app.setup_status(rediscover=True)
        account = next(item for item in status.providers if item.provider == provider)
        candidates = await app.model_account_candidates(provider) if connection.source_selection else ()
        if account.available:
            emit(f"Using existing {provider.title()} login. No new sign-in is needed.")
            if not connection.source_selection:
                return
            action = await _choose(
                ask_user,
                "Account source",
                (
                    Choice("keep", "Use the selected account"),
                    Choice("choose", "Choose another saved account"),
                    Choice("login", "Sign in to a Host-owned account"),
                ),
            )
            if action == "keep":
                return
            if action == "choose":
                if candidates:
                    picked = await _choose(
                        ask_user,
                        "Select account and source",
                        tuple(Choice(str(index), item.label) for index, item in enumerate(candidates)),
                    )
                    await app.select_model_account(provider, candidates[int(picked)].selection)
                continue
        emit(account.diagnostic or f"{provider.title()} account requires: {account.action}.")
        action = await _choose(
            ask_user,
            f"Connect {provider.title()}",
            (
                *(login_choices[method] for method in connection.login_methods),
                *(
                    Choice(f"source-{index}", item.label, "Use this saved account and source")
                    for index, item in enumerate(candidates)
                ),
                *(
                    (Choice("retry", "Check again", "After signing in externally or fixing the account store"),)
                    if account.action != "reauthenticate"
                    else ()
                ),
                Choice(
                    "later",
                    "Configure without signing in",
                    "Authenticate with a13n-harness-ui login before using this model",
                ),
            ),
        )
        if action == "later":
            return
        if action.startswith("source-"):
            await app.select_model_account(provider, candidates[int(action.removeprefix("source-"))].selection)
            continue
        if action in {"device", "browser", "manual_callback"}:
            from a13n_harness_ui.model_accounts.login import LoginRequest

            active = await app.active_login()
            if active is not None and active.provider != provider:
                emit("Another account login is active. Finish or cancel it on the surface that started it.")
                continue
            login = active or await app.start_login(
                LoginRequest.model_validate({"provider": provider, "method": action})
            )
            callback_submitted = False
            try:
                while login.state in {"starting", "waiting"}:
                    emit(
                        "\n".join(
                            part
                            for part in (
                                f"Signing in to {provider.title()}. Ctrl+C cancels this login.",
                                login.verification_url,
                                f"Device code: {login.user_code}" if login.user_code else None,
                                login.message,
                                "Completed account writes are retained if setup is cancelled.",
                            )
                            if part
                        )
                    )
                    if provider == "chatgpt" and login.state == "waiting" and not callback_submitted:
                        value = await ask_user(
                            Question("callback_url", "Paste the complete browser callback URL", "", password=True), None
                        )
                        try:
                            await app.submit_login_callback(login.session_id, value)
                            callback_submitted = True
                        except HarnessUiError as exc:
                            emit(str(exc))
                    await asyncio.sleep(0.5)
                    login = await app.login_status(login.session_id)
            except asyncio.CancelledError:
                with CancelScope(shield=True):
                    outcome = await app.cancel_login(login.session_id)
                    emit("Account saved; setup cancelled." if outcome.state == "succeeded" else "Login cancelled.")
                raise
            if login.state != "succeeded":
                emit(login.message or f"Login {login.state}. No automatic retry.")
                # Keep the outcome visible before presenting another explicit action.
                await _choose(ask_user, login.message or f"Login {login.state}", (Choice("continue", "Continue"),))


async def _login_acp(
    app: HarnessUiApp,
    candidate: AcpAgentCandidate,
    method: AcpAuthMethod,
    ask_user: Ask,
    emit: Callable[[str], None],
) -> bool:
    from a13n_harness_ui.acp_auth import AcpPresetAuthRequest
    from a13n_harness_ui.mcp_runtime.inputs import McpInputResponse

    from .mcp_inputs import McpInteraction

    request = AcpPresetAuthRequest.model_validate({**candidate.model_dump(), "action": "login", "method_id": method.id})
    emit(f"Signing in with {method.name}. Ctrl+C cancels this login.")
    operation = asyncio.create_task(app.acp_preset_auth(request))
    try:
        while not operation.done():
            for item in await app.acp_preset_auth_inputs():
                response: McpInputResponse | None = None
                interaction = McpInteraction(item)
                while response is None:
                    if item.private_form:
                        emit(f"Open {item.url} to sign in.")
                        text = await ask_user(
                            Question("acp_callback", "Paste the callback URL or code (hidden)", "", password=True), None
                        )
                        response = (
                            McpInputResponse(action="accept", content={"callback": text})
                            if text.strip()
                            else McpInputResponse(action="cancel")
                        )
                    else:
                        text = await ask_user(
                            Question("acp_input", f"{item.message}\n{interaction.prompt()}", ""), None
                        )
                        try:
                            response = interaction.answer(text)
                        except ValueError as exc:
                            emit(str(exc))
                await app.respond_acp_preset_auth_input(item.request_id, response)
            await asyncio.wait({operation}, timeout=0.2)
        return (await operation).state == "login_completed"
    finally:
        if not operation.done():
            operation.cancel()
            with CancelScope(shield=True), suppress(asyncio.CancelledError):
                await operation


async def _ensure_acp(app: HarnessUiApp, wizard: SetupWizard, ask_user: Ask, emit: Callable[[str], None]) -> bool:
    from a13n_harness_ui.acp_auth import AcpPresetAuthRequest
    from a13n_harness_ui.acp_sessions import acp_presets

    candidate = wizard.acp_candidate()
    wizard.acp_presets = acp_presets()
    preset = next((item for item in wizard.acp_presets if item.id == candidate.preset), None)
    allow_fallback = preset is not None and preset.availability == "npx_fallback"
    if allow_fallback:
        assert preset is not None
        emit("Can run with npx. The first check downloads the adapter and may take a few minutes.")
        if preset.install_command:
            emit(f"To install on this Host yourself: {preset.install_command}")
        await _choose(ask_user, "Check this ACP connection?", (Choice("check", "Check connection"),))
    if candidate.preset == "custom":
        await _choose(ask_user, "Check this ACP connection?", (Choice("check", "Check connection"),))
    while True:
        emit("Checking the local ACP connection…")
        try:
            status = await app.acp_preset_auth(
                AcpPresetAuthRequest.model_validate(
                    {**candidate.model_dump(), "action": "probe", "installed_only": not allow_fallback}
                )
            )
        except HarnessUiError as exc:
            emit(str(exc))
            await _choose(ask_user, "ACP check failed", (Choice("retry", "Check again"),))
            continue
        if status.state == "ready":
            emit("Ready")
            return True
        if status.state == "executable_missing":
            if preset and preset.install_command:
                emit(f"Run on this Host: {preset.install_command}")
            if preset and preset.install_url:
                emit(f"Installation instructions: {preset.install_url}")
            await _choose(
                ask_user,
                "Executable not found. Install it, then check again, or press Esc.",
                (Choice("retry", "Check again"),),
            )
            continue
        if not status.methods:
            emit("Sign in with the CLI or configure its credentials on this Host, then check again.")
        choices = tuple(
            Choice(f"login:{index}", item.name, f"{item.kind.title()} login")
            for index, item in enumerate(status.methods)
        )
        while True:
            action = await _choose(
                ask_user,
                "Sign in to this local CLI",
                (*choices, Choice("retry", "Check again"), Choice("later", "Continue without signing in")),
            )
            if action == "later":
                return False
            if action == "retry":
                break
            method = status.methods[int(action.removeprefix("login:"))]
            if method.kind == "terminal":
                emit(f"Run on this Host: {method.terminal_command or shlex.join(method.argv)}")
                await _choose(
                    ask_user,
                    "Run the command in another terminal, then check again.",
                    (Choice("retry", "Check again"),),
                )
                break
            try:
                if await _login_acp(app, candidate, method, ask_user, emit):
                    break
                emit("Sign-in cancelled. Check again to verify the CLI's current sign-in state.")
            except HarnessUiError as exc:
                emit(str(exc))


async def run_setup(
    app: HarnessUiApp,
    directory: Path,
    *,
    ask_user: Ask,
    emit: Callable[[str], None],
    environment: str | None = None,
    add_agent: bool = False,
    add_model: bool = False,
    advanced: bool = False,
    existing_model_id: str | None = None,
) -> bool:
    """Publish the completed choices. Cancellation never starts chat."""
    from pydantic import SecretStr

    from a13n_harness_ui.acp_sessions import acp_presets
    from a13n_harness_ui.configuration.setup import SetupSelection
    from a13n_harness_ui.model_accounts.api_keys import ApiKeyInput

    emit(
        "Add an agent · Choose an existing Model or create a new one. Existing agents and defaults stay unchanged."
        if add_agent
        else "Add a model · Only a Model is created; agents and defaults stay unchanged."
        if add_model
        else "Connect a model or local CLI and review its settings. Saved after the final choice · Ctrl+C to cancel."
    )
    status = await app.setup_status(rediscover=True)
    if status.diagnostic:
        emit(f"Configuration needs repair: {status.diagnostic}\nFix the source and run a13n-harness-ui setup again.")
        return False
    if (add_agent or add_model) and status.needed:
        emit("Run a13n-harness-ui setup first, then add models or agents.")
        return False
    configuration = await app.current_configuration() if add_agent or add_model else None
    models = configuration.models if configuration is not None else {}
    connections = (await app.model_choices()).connections
    from .setup import SetupWizard

    wizard = SetupWizard(
        add_agent=add_agent,
        add_model=add_model,
        model_choices=tuple(Choice(model.id, model.name, model.route) for model in models.values()),
        model_resources=dict(models),
        values={"model_source": existing_model_id} if existing_model_id is not None else {},
        advanced=advanced,
        connections=connections,
        acp_presets=() if add_model else acp_presets(check_npx=False),
        configured_presets=frozenset(status.acp_presets.values()),
        detected_env_keys=status.detected_env_keys,
        detected_accounts=tuple(
            item.label
            for item in connections
            if item.account is not None
            and any(account.provider == item.account.provider and account.available for account in status.providers)
        ),
        current_default=(
            status.agents.get(status.default_agent, status.default_agent) if status.default_agent else None
        ),
        default_environment="sandbox"
        if (environment or status.environment_profile) == "environment-sandbox"
        else "full-control",
        provider_descriptions=_describe_accounts(status),
        existing_agent_ids=frozenset(status.agents),
    )
    acp_ready = False
    try:
        while True:
            try:
                question = wizard.question
                if question is not None:
                    emit(wizard.notice())
                    answer = await ask_user(question, wizard.selection_prompt())
                    if (
                        question.key == "credential"
                        and answer.strip()
                        and not answer.strip().startswith(("env:", "key:"))
                    ):
                        if len(answer) > 32768 or any(c.isspace() for c in answer.strip()):
                            raise ValueError(
                                "Enter a non-empty API key without whitespace (at most 32,768 characters)."
                            )
                        reference = f"key-{uuid4().hex[:16]}"
                        await app.put_api_key(ApiKeyInput(credential_ref=reference, key=SecretStr(answer.strip())))
                        answer = f"key:{reference}"
                    wizard.accept(answer)
                    answer = ""
                    if question.key == "track" and wizard.provider == "api":
                        emit("Loading model suggestions and saved API-key references…")
                        catalog = await app.model_catalog()
                        wizard.catalog_models, wizard.catalog_status = catalog.items, catalog.status
                        wizard.saved_credentials = tuple(key.credential_ref for key in await app.list_api_keys())
                    if question.key == "model" and wizard.provider == "api":
                        from a13n_harness_ui.model_authoring import ModelOptionsRequest

                        options = await app.model_options(
                            ModelOptionsRequest(
                                connection=wizard.connection_id,
                                model_id=wizard.values["model"],
                                base_url=wizard.values.get("base_url"),
                            )
                        )
                        wizard.context_window_hint = options.known_context_window
                    picked_engine = (
                        question.key in {"provider", "subscription_more"}
                        and wizard.question is not None
                        and wizard.question.key != "subscription_more"
                    )
                    if (picked_engine and wizard.selected_preset not in {None, "custom"}) or question.key == "acp_args":
                        acp_ready = await _ensure_acp(app, wizard, ask_user, emit)
                        if add_agent:
                            wizard.suggested_name = next(
                                (item.name for item in wizard.acp_presets if item.id == wizard.selected_preset),
                                "Custom ACP",
                            )
                    if picked_engine and wizard.selected_preset is None:
                        connection = wizard.connection().account
                        assert connection is not None
                        await _ensure_account(app, connection, ask_user, emit)
                        wizard.account_models = ()
                        if connection.model_discovery and (await app.inspect_model_account(wizard.provider)).usable:
                            action = await _choose(
                                ask_user,
                                "Choose an account model",
                                (
                                    Choice("manual", "Enter a model ID", "No network request"),
                                    Choice("fetch", "Fetch account models", "Explicit authenticated catalog request"),
                                ),
                            )
                            if action == "fetch":
                                wizard.account_models = tuple(
                                    item.value for item in await app.discover_account_models(wizard.provider)
                                )
                    if (add_agent or add_model) and (
                        question.key == "model"
                        or (question.key == "model_source" and wizard.existing_model_id is not None)
                    ):
                        from a13n_harness_ui.resource_names import coding_agent_name, model_name

                        if wizard.existing_model_id is not None:
                            base = models[wizard.existing_model_id].name[:110]
                        else:
                            base = model_name(wizard.connection_id, wizard.values["model"])
                        if add_agent:
                            base = coding_agent_name(base)
                        name, number = base, 2
                        names = {model.name for model in models.values()} if add_model else set(status.agents.values())
                        while name in names:
                            name = f"{base} {number}"
                            number += 1
                        wizard.suggested_name = name
                    continue
                recipe = None
                if (
                    wizard.selected_preset is None
                    and wizard.existing_model_id is None
                    and wizard.connection().authentication == "plugin_subscription"
                ):
                    recipe = await app.prepare_model(wizard.recipe_request())
                selection = SetupSelection.model_validate(wizard.selection(str(directory), prepared_recipe=recipe))
                preview = await app.preview_setup(selection)
                if not (add_agent or add_model) and selection.model is not None and selection.set_as_default:
                    emit(
                        "Automatic memory organization uses the default Agent's model in WebUI and can consume model quota. Existing choices are kept."
                    )
                emit("Saving agent…" if add_agent else "Saving model…" if add_model else "Saving your configuration…")
                if selection.updates_workspace and selection.environment_profile == "environment-sandbox":
                    emit("Checking Sandbox prerequisites. Ctrl+C cancels; no fallback to Full Control.")
                    for root in preview.project_paths:
                        ready = await app.preflight_environment("environment-sandbox", project_path=root)
                        if not ready.ready:
                            raise ValueError(ready.message + "\n" + "\n".join(ready.instructions))
                publication = await app.apply_setup(selection)
                if not publication.completed:
                    raise ValueError(publication.error_message or "Setup publication is incomplete.")
                emit(
                    "Saved · Not signed in yet. Sign in with the CLI on this Host before using the Agent."
                    if selection.primary_acp_agent is not None and not acp_ready
                    else f"Added {selection.new_agent_name}. Select it with /agent {selection.new_agent_id}."
                    if add_agent
                    else f"Added Model {selection.new_model_name} ({selection.new_model_id}). Use it when adding an agent."
                    if add_model
                    else "Ready. Use /agent to switch agents, /help for shortcuts."
                )
                if add_model:
                    try:
                        action = await _choose(
                            ask_user,
                            "Model saved. Configure tools on a new Agent?",
                            (
                                Choice(
                                    "later", "Keep Model only", "Add an Agent later; this Model has no tool policy."
                                ),
                                Choice(
                                    "agent",
                                    "Set up an Agent now",
                                    "Choose native tools for this Model; Host Web is included.",
                                ),
                            ),
                        )
                    except (SetupBack, SetupCancelled):
                        emit("Model saved. Agent setup skipped; no Agent or default changed.")
                        return True
                    if action == "agent":
                        await run_setup(
                            app,
                            directory,
                            ask_user=ask_user,
                            emit=emit,
                            add_agent=True,
                            advanced=advanced,
                            existing_model_id=selection.new_model_id,
                        )
                return True
            except SetupBack:
                if not wizard.back():
                    raise SetupCancelled() from None
            except Exception as exc:
                if isinstance(exc, SetupCancelled):
                    raise
                emit(f"Setup could not complete: {exc}\nNo automatic retry. Completed writes are retained.")
                action = await _choose(
                    ask_user,
                    "Next action",
                    (
                        Choice("retry", "Try saving again"),
                        Choice("back", "Change selections"),
                        Choice("cancel", "Cancel"),
                    ),
                )
                if action == "cancel":
                    raise SetupCancelled() from None
                if action == "back":
                    wizard.back()
    except (SetupCancelled, SetupBack):
        emit("Setup cancelled. Completed credential or configuration writes are retained.")
        return False
