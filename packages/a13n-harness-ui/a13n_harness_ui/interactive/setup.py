"""Inert setup choices shared by the standalone terminal wizard and its tests."""

from __future__ import annotations

import hashlib
import json
import re
import shlex
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING

from pydantic import JsonValue

from a13n_harness_ui.environment_profiles import WINDOWS_EXECUTION_NOTICE, local_sandbox_supported
from a13n_harness_ui.model_presets import (
    API_PROVIDER_BY_ROUTE,
    API_PROVIDERS,
    SettingsPreset,
    known_model_capabilities,
    known_model_characteristics,
    validate_base_url,
)
from a13n_harness_ui.tool_presets import NATIVE_TOOLS_DOCS, selected_tool_capabilities, tool_choices

from .selection import Choice, Selection, resolve_choice

if TYPE_CHECKING:
    from a13n_harness_ui.acp_sessions import AcpPresetView
    from a13n_harness_ui.configuration.models import AcpAgentCandidate, ModelResource
    from a13n_harness_ui.model_authoring import ModelConnection, ModelRecipe, ModelRecipeRequest
    from a13n_harness_ui.model_catalog import CatalogModel


@dataclass(frozen=True, slots=True)
class Question:
    key: str
    text: str
    default: str
    choices: tuple[str, ...] = ()
    password: bool = False
    allow_custom: bool = False
    multiple: bool = False


_QUESTIONS = (
    Question("model_source", "Choose a model for the new agent", "new"),
    Question("track", "Choose how to start", "subscription", ("subscription", "api")),
    Question("provider", "Connect your primary engine", "codex"),
    Question("subscription_more", "More subscriptions and local CLIs", "chatgpt"),
    Question("acp_command", "Executable name or path", ""),
    Question("acp_args", "Optional arguments (shell quoting; keep credentials out of arguments)", ""),
    Question(
        "api_provider", "Choose an API provider / protocol", "openai-responses", tuple(p.route for p in API_PROVIDERS)
    ),
    Question("base_url", "Base URL (HTTP or HTTPS; no credentials in the URL)", ""),
    Question(
        "session_affinity_header",
        "Gateway session affinity header (optional). A stable UUID derived from the current Thread ID is supplied automatically.\n"
        "Choose a preset or enter a custom header name; your gateway must be configured to use it.",
        "off",
        allow_custom=True,
    ),
    Question("credential_source", "Choose API authentication", "new"),
    Question(
        "credential",
        "API key (hidden), or env:VARIABLE / key:credential-id.\n"
        "Entering a new key saves it immediately in the local key store, even if setup is later cancelled.",
        "",
        password=True,
    ),
    Question("model", "Choose a model", ""),
    Question("preset", "Choose model settings (editable in the saved YAML)", ""),
    Question("fast", "Codex service tier (saved with this Model)", "on", ("on", "off")),
    Question(
        "subagents",
        "Include the default subagents (code-reviewer, executor, explorer)?",
        "all",
        ("all", "none"),
    ),
    Question(
        "context",
        "Working context budget (does not change provider limits)",
        "balanced",
    ),
    Question("thinking", "Reasoning effort", "high", ("low", "medium", "high", "xhigh")),
    Question(
        "tools", "Choose native Agent tools (Space toggles; Enter confirms; none keeps the starter Web capability)", ""
    ),
    Question(
        "file_stores",
        "Provider file/vector store IDs (comma-separated; upload and index files with the provider first)",
        "",
    ),
    Question(
        "mcp_url", "Remote MCP URL (provider-accessible HTTP/S; no credentials; public servers only in this wizard)", ""
    ),
    Question("mcp_id", "Remote MCP server label", "remote"),
    Question(
        "advisor_model",
        "Advisor model ID (provider model name, not a Harness UI Model ID; account access required)",
        "",
    ),
    Question(
        "review",
        "Initialize shell review for all Agents (existing root settings stay unchanged)",
        "yes",
        ("yes", "no"),
    ),
    Question(
        "review_model",
        "Shell review model (optional; same endpoint and API key). Skip to leave shell review off",
        "skip",
        allow_custom=True,
    ),
    Question("instructions", "Additional Agent instructions (optional)", ""),
    Question(
        "additional_acp", "Also add detected local CLI agents (Space toggles; Enter confirms)", "none", multiple=True
    ),
    Question("set_default", "Set the new agent as default?", "no", ("no", "yes")),
    Question(
        "environment",
        "Execution permissions",
        "full-control",
        ("full-control", "sandbox"),
    ),
)


@dataclass(slots=True)
class SetupWizard:
    values: dict[str, str] = field(default_factory=dict)
    index: int = 0
    history: list[int] = field(default_factory=list)
    advanced: bool = False
    default_environment: str = "full-control"
    provider_descriptions: dict[str, str] = field(default_factory=dict)
    add_agent: bool = False
    add_model: bool = False
    model_choices: tuple[Choice, ...] = ()
    model_resources: dict[str, ModelResource] = field(default_factory=dict)
    suggested_name: str = ""
    existing_agent_ids: frozenset[str] = frozenset()
    context_window_hint: int | None = None
    catalog_models: tuple[CatalogModel, ...] = ()
    catalog_status: str = "bundled"
    saved_credentials: tuple[str, ...] = ()
    account_models: tuple[str, ...] = ()
    connections: tuple[ModelConnection, ...] = ()
    acp_presets: tuple[AcpPresetView, ...] = ()
    configured_presets: frozenset[str] = frozenset()
    detected_env_keys: tuple[str, ...] = ()
    detected_accounts: tuple[str, ...] = ()
    current_default: str | None = None

    def __post_init__(self) -> None:
        self._skip_irrelevant()

    @property
    def provider(self) -> str:
        provider = self.values.get("provider", "codex")
        return self.values.get("subscription_more", "chatgpt") if provider == "more" else provider

    @property
    def subscriptions(self) -> dict[str, ModelConnection]:
        from a13n_harness_ui.model_authoring import SUBSCRIPTION_CONNECTIONS

        return {
            item.account.provider: item
            for item in (self.connections or SUBSCRIPTION_CONNECTIONS)
            if item.account is not None
        }

    @property
    def selected_preset(self) -> str | None:
        return self.provider.removeprefix("acp:") if self.provider.startswith("acp:") else None

    @property
    def extra_presets(self) -> tuple[AcpPresetView, ...]:
        duplicate = {"codex": "codex", "copilot": "github_copilot"}.get(self.provider)
        return tuple(
            item
            for item in self.acp_presets
            if item.detected_path
            and item.id not in self.configured_presets
            and item.id not in (self.selected_preset, duplicate)
        )

    @property
    def update_workspace(self) -> bool:
        return not self.current_default or (
            self.selected_preset is not None
            and self.default_environment != "full-control"
            and self.values.get("set_default") == "yes"
        )

    def acp_candidate(self, *, name: str | None = None) -> AcpAgentCandidate:
        from a13n_harness_ui.configuration.models import AcpAgentCandidate

        return AcpAgentCandidate.model_validate(
            {
                "preset": self.selected_preset,
                "name": name,
                **(
                    {"command": self.values["acp_command"], "args": tuple(shlex.split(self.values["acp_args"]))}
                    if self.selected_preset == "custom"
                    else {}
                ),
            }
        )

    def connection(self) -> ModelConnection:
        from a13n_harness_ui.model_authoring import model_connection

        return (
            model_connection(self.values.get("api_provider", "openai-responses"))
            if self.provider == "api"
            else self.subscriptions[self.provider]
        )

    @property
    def connection_id(self) -> str:
        return self.connection().id

    def presets(self) -> tuple[SettingsPreset, ...]:
        from a13n_harness_ui.model_authoring import authoring_presets

        return authoring_presets(self.connection(), self.values.get("model", ""))

    def engine_choices(self, *, more: bool) -> tuple[Choice, ...]:
        preferred = {"antigravity", "claude_code", "gemini_cli"}
        capabilities = "Live Voice, Guardian Shell Review, Dictation, Sandbox and usage tracking"
        recommendation = f"Choose native Codex subscription for {capabilities}."
        native = tuple(
            Choice(
                provider,
                "Sign in with ChatGPT"
                if provider == "chatgpt"
                else item.label + (" (Recommended)" if provider == "codex" else ""),
                recommendation
                if provider == "chatgpt"
                else " · ".join(
                    filter(
                        None,
                        (
                            capabilities if provider == "codex" else "Native subscription",
                            self.provider_descriptions.get(provider),
                        ),
                    )
                ),
            )
            for provider, item in self.subscriptions.items()
            if (provider == "chatgpt") == more
        )
        presets = (
            sorted(self.acp_presets, key=lambda item: not bool(item.detected_path)) if not more else self.acp_presets
        )
        external = (
            ()
            if self.add_model
            else tuple(
                Choice(
                    f"acp:{item.id}",
                    item.name + (" CLI (ACP)" if item.id in {"codex", "github_copilot"} else ""),
                    {
                        "installed": "Installed",
                        "npx_fallback": "Can run with npx",
                        "missing": "Local CLI" if item.install_command else "Install required",
                        None: "Enter a command",
                    }[item.availability]
                    + (f". {recommendation}" if item.id == "codex" else ""),
                )
                for item in presets
                if (item.id not in preferred) == more and item.id != "custom"
            )
        )
        trailing = (
            (Choice("more", "More options"),)
            if not more
            else ()
            if self.add_model
            else (Choice("acp:custom", "Custom ACP", "Enter a command"),)
        )
        return (*native, *external, *trailing)

    @property
    def existing_model_id(self) -> str | None:
        value = self.values.get("model_source", "new")
        return value if value != "new" else None

    def tool_connection(self) -> tuple[str, str, str | None]:
        if self.existing_model_id is not None:
            model = self.model_resources.get(self.existing_model_id)
            if model is None:
                return "", "", None
            base_url = model.model_configuration.get("base_url")
            return model.route, model.authentication.kind, base_url if isinstance(base_url, str) else None
        if self.selected_preset:
            return "", "", None
        connection = self.connection()
        return (
            f"{connection.provider}:{self.values.get('model', '')}",
            connection.authentication,
            self.values.get("base_url"),
        )

    @property
    def question(self) -> Question | None:
        from a13n_harness_ui.model_authoring import CODEX_CONTEXT_CHOICES, model_connection

        if self.index >= len(_QUESTIONS):
            return None
        question = _QUESTIONS[self.index]
        default = self.values.get(question.key, question.default)
        if question.key == "review_model":
            from a13n_harness_ui.model_authoring import shell_review_models

            suggestions = shell_review_models(model_connection(self.connection_id), self.values.get("model", ""))
            choices = tuple(dict.fromkeys(("skip", *(item.value for item in suggestions), self.values["model"])))
            if default not in choices:
                choices = (*choices, default)
            return replace(question, default=default, choices=choices)
        if question.key == "session_affinity_header":
            from a13n_harness.model_affinity import SESSION_AFFINITY_PRESETS

            return replace(question, default=default, choices=("off", *(p.header for p in SESSION_AFFINITY_PRESETS)))
        if question.key == "tools":
            route, authentication, base_url = self.tool_connection()
            options = tool_choices(route, authentication=authentication, base_url=base_url)
            default = self.values.get(
                "tools", ",".join(choice.key for choice in options if choice.recommended) or "none"
            )
            return Question("tools", question.text, default, tuple(choice.key for choice in options), multiple=True)
        if question.key == "model_source":
            choices = (*tuple(str(c.value) for c in self.model_choices), "new")
            return Question("model_source", question.text, self.values.get("model_source", choices[0]), choices)
        if question.key in {"provider", "subscription_more"}:
            choices = tuple(str(item.value) for item in self.engine_choices(more=question.key == "subscription_more"))
            return replace(question, default=default if default in choices else choices[0], choices=choices)
        if question.key == "additional_acp":
            return replace(question, default=default, choices=tuple(item.id for item in self.extra_presets))
        if question.key == "set_default":
            return replace(
                question, default=default, text=f"Set the new agent as default? Current: {self.current_default}"
            )
        if self.provider == "api":
            provider = API_PROVIDER_BY_ROUTE[self.values.get("api_provider", "openai-responses")]
            if question.key == "base_url":
                default = self.values.get("base_url", provider.base_url)
            elif question.key == "credential_source":
                choices = ("new", *(f"key:{ref}" for ref in self.saved_credentials), f"env:{provider.credential_env}")
                suggested = (
                    f"env:{provider.credential_env}" if provider.credential_env in self.detected_env_keys else "new"
                )
                return replace(question, default=self.values.get("credential_source", suggested), choices=choices)
            elif question.key == "credential":
                default = self.values.get("credential", "")
            elif question.key == "model":
                suggestions = tuple(
                    dict.fromkeys(
                        (
                            *(item.value for item in model_connection(provider.route).models),
                            *(item.model_id for item in self.catalog_models if item.connection == provider.route),
                        )
                    )
                )
                selected = self.values.get("model", suggestions[0])
                choices = suggestions if selected in suggestions else (selected, *suggestions)
                return Question(
                    "model",
                    "Model ID (choose a suggestion or type a custom ID; no provider: prefix)",
                    selected,
                    choices,
                    allow_custom=True,
                )
            elif question.key == "context":
                recommended = min(350000, self.context_window_hint) if self.context_window_hint else 350000
                catalog_note = (
                    f"Bundled model context: {self.context_window_hint:,} tokens."
                    if self.context_window_hint
                    else "Model limit unknown; 350,000 is a working default, not a provider guarantee."
                )
                return Question(
                    "context",
                    "Working context budget (tokens, or e.g. 350k; editable)\n"
                    + catalog_note
                    + "\nSummary reminder at 65%; automatic compaction at 90%, using the default summary prompt.",
                    self.values.get("context", str(recommended)),
                )
            elif question.key == "preset":
                presets = self.presets()
                return Question(
                    "preset", question.text, self.values.get("preset", presets[0].key), tuple(p.key for p in presets)
                )
        if question.key == "context":
            return replace(question, default=default, choices=tuple(p.label.lower() for p in CODEX_CONTEXT_CHOICES))
        if question.key == "thinking":
            presets = self.presets()
            return replace(
                question, default=self.values.get("thinking", presets[0].key), choices=tuple(p.key for p in presets)
            )
        if question.key == "model":
            connection = self.connection()
            selected = self.values.get("model", connection.default_model)
            choices = tuple(dict.fromkeys((*tuple(item.value for item in connection.models), *self.account_models)))
            return Question(
                "model",
                "Choose a subscription model or enter its ID",
                selected,
                choices if selected in choices or not selected else (selected, *choices),
                allow_custom=True,
            )
        if question.key == "environment" and (self.add_agent or self.add_model):
            return Question(
                "name",
                "Name this model" if self.add_model else "Name this agent",
                self.values.get("name", self.suggested_name or self.values.get("model", "New agent")),
            )
        if question.key == "environment":
            default = self.values.get("environment", self.default_environment)
            if self.current_default and not self.update_workspace:
                return Question("save", "Save this connection with the existing workspace?", "yes", ("yes",))
            if self.selected_preset:
                return Question("environment", "Local CLI agents use Full Control", "full-control", ("full-control",))
            if not local_sandbox_supported():
                return Question("environment", WINDOWS_EXECUTION_NOTICE, "full-control", ("full-control",))
        return replace(question, default=default)

    @property
    def progress(self) -> tuple[int, int]:
        visible = tuple(index for index, question in enumerate(_QUESTIONS) if self._is_relevant(question.key))
        current = visible.index(self.index) + 1 if self.index < len(_QUESTIONS) else len(visible)
        return current, len(visible)

    def notice(self) -> str:
        if self.question is None:
            return "Ready to save."
        current, total = self.progress
        return f"{current} / {total} · {self._notice()}"

    def _notice(self) -> str:
        question = self.question
        if question is None:
            return "Ready to save."
        if question.key == "tools":
            route, authentication, _base_url = self.tool_connection()
            return (
                f"Tools for {route} ({authentication}). Recommendations are editable, not an account entitlement check.\n"
                "Host web is always included: public HTTP fetch/download, keyless search and HTML-to-Markdown.\n"
                "Starter Web prefers model-native search or scrape where reviewed, with local fallback.\n"
                "Memory requires a Host memory handler and is not available in this wizard. "
                "Listed native tools follow adapter support; provider/model restrictions still apply.\n"
                "Custom endpoints and unreviewed model IDs are not preselected: verify their native-tool support before enabling.\n"
                f"Provider requirements and all native options: {NATIVE_TOOLS_DOCS}"
            )
        if question.key == "review_model":
            return (
                "Lightweight models in the same family are listed first; custom IDs are accepted.\n"
                "Each review uses an extra model request. Suggestions do not verify endpoint access or review quality.\n"
                "Skip disables the shortcut; existing root settings stay unchanged."
            )
        if question.key in {"file_stores", "mcp_url", "mcp_id", "advisor_model"}:
            return "Configure the selected native tool · Esc returns to your choices. No remote resource is created."
        if question.key in {"environment", "name", "save"} and self.selected_preset:
            return "Local CLI agents use Full Control. Add a native Model for Live Voice, Dictation, Sandbox or automatic memory organization. Saved after this choice."
        if question.key in {"environment", "name", "save", "provider", "preset"}:
            hint = ""
            if question.key in {"environment", "name", "save"}:
                hint += "Review your selection. "
                hint += "Saved after this choice."
                if self.existing_model_id is not None:
                    hint += f"\nUse existing Model: {self.existing_model_id}. Its settings stay unchanged."
                elif self.provider == "api":
                    preset = next(p for p in self.presets() if p.key == self.values["preset"])
                    endpoint = self.values.get("base_url", "xAI SDK default (gRPC)")
                    hint += f"\n{self.values['api_provider']}:{self.values['model']}\nEndpoint: {endpoint}\nSettings: {json.dumps(preset.settings, sort_keys=True)}"
                    hint += f"\n{preset.output_limit_label}. Saved as editable settings; not adjusted during a run."
                    hint += f"\nContext: {int(self.values['context']):,} tokens · Summary reminder: 65% · Compact: 90%."
                else:
                    hint += f"\n{self.connection().provider}:{self.values['model']}"
                    if self.provider == "codex":
                        hint += f" · Thinking: {self.values.get('thinking', 'high')} · Reasoning summary: detailed."
                        hint += "\nService tier: " + (
                            "Fast (priority)." if self.values.get("fast", "on") == "on" else "Standard (default)."
                        )
                if not self.add_model:
                    hint += (
                        "\nShell review shortcut: extra-high risk requires approval; uses a Model request."
                        if (
                            self.values.get("review_model", "skip") != "skip"
                            if self.provider == "api"
                            else self.values.get("review", "yes" if self.provider in {"codex", "grok"} else "no")
                            == "yes"
                        )
                        else "\nShell review shortcut: off; explicit Agent policies remain active."
                    )
                    hint += " Existing root security.shell_review settings stay unchanged."
                if self.existing_model_id is None:
                    route_provider = self.connection().provider
                    known = known_model_capabilities(f"{route_provider}:{self.values['model']}")
                    media = (
                        ", ".join(sorted(capability.value.removesuffix("_understanding") for capability in known))
                        or "none"
                        if known is not None
                        else "unknown; no native media enabled"
                    )
                    hint += f"\nNative media input: {media}. Editable in model_characteristics.capabilities."
                    inputs = known_model_characteristics(f"{route_provider}:{self.values['model']}")
                    if inputs is not None and inputs.url_input.video:
                        urls = ", ".join(sorted(kind.value for kind in inputs.url_input.video))
                        hint += f"\nNative video URL input: {urls}. Editable in model_characteristics.url_input.video."
                if not self.add_model:
                    hint += "\nAgent tools: " + self.values.get("tools", "recommended") + "."
                if self.add_agent:
                    hint += "\nCreates a new agent; existing agents and defaults stay unchanged."
                elif self.add_model:
                    hint += "\nCreates only a Model; no Agent or default is changed. Next, optionally set up an Agent and choose its tools."
            elif question.key == "provider":
                hint += "Reuse a subscription or connect an API key."
            elif question.key == "preset":
                hint += (
                    "Thinking and output limits are saved together as editable settings. Provider limits still apply.\n"
                    "Provider defaults adds no output cap; unreviewed models keep their existing preset behavior. "
                    "Custom endpoints may impose different limits."
                )
            return hint
        if question.key == "model" and self.provider == "api":
            return (
                "Public directory suggestions; account access is not checked. Type any model ID."
                if self.catalog_status == "ready"
                else "Directory unavailable or cached. Bundled suggestions and manual model IDs remain available."
            )
        return "Esc goes back; Ctrl+C cancels."

    def selection_prompt(self) -> Selection | None:
        from a13n_harness_ui.model_authoring import CODEX_CONTEXT_CHOICES

        question = self.question
        if question is None or not question.choices:
            return None
        if question.key == "track":

            def detected(items: tuple[str, ...]) -> str:
                return f" · Found: {', '.join(items)}" if items else ""

            local = () if self.add_model else tuple(item.name for item in self.extra_presets)
            return Selection(
                (
                    Choice(
                        "subscription",
                        "Subscription (Recommended)",
                        "Native accounts or local AI CLIs" + detected((*self.detected_accounts, *local)),
                    ),
                    Choice("api", "API Key", "Connect with your provider key" + detected(self.detected_env_keys)),
                ),
                cursor=question.choices.index(question.default),
            )
        if question.key in {"provider", "subscription_more"}:
            return Selection(
                self.engine_choices(more=question.key == "subscription_more"),
                cursor=question.choices.index(question.default),
            )
        if question.key == "additional_acp":
            return Selection(
                tuple(Choice(item.id, item.name, "Installed · Full Control") for item in self.extra_presets),
                cursor=0,
                multiple=True,
                empty_answer="none",
                checked={
                    index for index, item in enumerate(self.extra_presets) if item.id in question.default.split(",")
                },
            )
        if question.key == "set_default":
            return Selection(
                (
                    Choice("no", "Keep current default", "Add the connection without replacing defaults"),
                    Choice("yes", "Set as default", "Use the new Agent by default"),
                ),
                cursor=question.choices.index(question.default),
            )
        if question.key == "save":
            return Selection((Choice("yes", "Save connection", "Keep the existing workspace"),), cursor=0)
        if question.key == "tools":
            route, authentication, base_url = self.tool_connection()
            options = tool_choices(route, authentication=authentication, base_url=base_url)
            selected = set(question.default.split(","))
            return Selection(
                tuple(
                    Choice(
                        option.key, option.label + (" (recommended)" if option.recommended else ""), option.description
                    )
                    for option in options
                ),
                cursor=0,
                multiple=True,
                empty_answer="none",
                checked={index for index, option in enumerate(options) if option.key in selected},
            )
        if question.key == "model_source":
            return Selection(
                (
                    *self.model_choices,
                    Choice("new", "Create a new model", "Configure a provider, credentials and settings"),
                ),
                cursor=question.choices.index(question.default),
            )
        if question.key == "credential_source":
            return Selection(
                tuple(
                    Choice(
                        value,
                        "Save a new API key" if value == "new" else value,
                        "Saved separately from Models" if value == "new" else "Reuse without reading the secret",
                    )
                    for value in question.choices
                ),
                cursor=question.choices.index(question.default),
            )
        if question.key == "review_model":
            return Selection(
                tuple(
                    Choice(value, "Skip — do not enable shell review" if value == "skip" else value)
                    for value in question.choices
                ),
                cursor=question.choices.index(question.default),
            )
        if question.key == "model" and self.provider == "api":
            return Selection(
                tuple(Choice(value, value) for value in question.choices),
                cursor=question.choices.index(question.default),
            )
        if question.key == "fast":
            return Selection(
                (
                    Choice(
                        "on",
                        "Fast (default)",
                        "Request priority service; may use more quota or cost more. Speed is not guaranteed.",
                    ),
                    Choice("off", "Standard", "Request the default service tier; keep the same model and reasoning."),
                ),
                cursor=question.choices.index(question.default),
            )
        if question.key == "session_affinity_header":
            from a13n_harness.model_affinity import SESSION_AFFINITY_PRESETS

            choices = (
                Choice("off", "Disabled", "Do not send a gateway affinity header"),
                *(Choice(p.header, f"{p.label} · {p.header}", p.description) for p in SESSION_AFFINITY_PRESETS),
            )
            if question.default not in question.choices:
                choices = (*choices, Choice(question.default, question.default, "Custom gateway header"))
            return Selection(
                choices, cursor=next(i for i, choice in enumerate(choices) if choice.value == question.default)
            )
        if question.key == "api_provider":
            return Selection(
                tuple(
                    Choice(
                        p.route,
                        p.label,
                        p.base_url
                        or (
                            "Official gRPC endpoint; enables X Search and other native xAI tools"
                            if p.transport == "xai"
                            else "Enter your account-specific API endpoint"
                        ),
                    )
                    for p in API_PROVIDERS
                ),
                cursor=question.choices.index(question.default),
            )
        if question.key == "preset":
            return Selection(
                tuple(Choice(p.key, p.label, f"{p.description} · {p.output_limit_label}") for p in self.presets()),
                cursor=question.choices.index(question.default),
            )
        labels = {
            **({item.value: item.label for item in self.connection().models} if question.key == "model" else {}),
            "api": "API key",
            "full-control": "Full Control",
            "sandbox": "Sandbox",
            "all": "Include all defaults",
            "none": "Do not include defaults",
        }
        descriptions = {
            **self.provider_descriptions,
            "gpt-6-astra": "Most capable · complex, end-to-end work",
            "gpt-6.2-sol": "Recommended · strong coding and reasoning",
            "gpt-6-sol": "Previous generation · coding and reasoning",
            "gpt-5.6-sol": "Earlier generation · coding and reasoning",
            "gpt-5.6-terra": "Lighter · balance capability and cost",
            "grok-4.7": "Recommended · latest coding and agentic model",
            "grok-4.5": "Previous generation · configurable reasoning",
            "grok-4.20-0309-reasoning": "Earlier reasoning model · long-context work",
            "api": "Choose a provider, base URL, API key, model ID and settings",
            "full-control": "Direct · no download. Host account, no sandbox. Enable envd later with /environment.",
            "sandbox": "Isolated execution; prerequisites checked before saving",
            "all": "Package-owned roles; choose individual names later in subagents.include",
            "none": "Keep only explicitly configured children",
            **{
                preset.label.lower(): f"{preset.value:,} tokens — {preset.description}"
                for preset in CODEX_CONTEXT_CHOICES
            },
        }
        return Selection(
            tuple(Choice(value, labels.get(value, value), descriptions.get(value, "")) for value in question.choices),
            cursor=question.choices.index(question.default),
        )

    def back(self) -> bool:
        if not self.history:
            return False
        self.index = self.history.pop()
        return True

    def prompt(self) -> str:
        question = self.question
        if question is None:
            return "Ready to save."
        return question.text

    def accept(self, text: str) -> None:
        question = self.question
        if question is None:
            raise ValueError("Setup choices are complete.")
        selected = text.strip() or question.default
        if question.multiple:
            resolved = resolve_choice(selected, question.choices, multiple=True)
            keys = (
                resolved
                if isinstance(resolved, tuple)
                else tuple(part.strip() for part in resolved.split(","))
                if resolved != "none"
                else ()
            )
            if len(set(keys)) != len(keys) or any(key not in question.choices for key in keys):
                kind = "local CLI" if question.key == "additional_acp" else "tool"
                raise ValueError(f"Choose {kind} numbers or IDs separated by commas, or none.")
            route = self.tool_connection()[0] if question.key == "tools" else ""
            if route.startswith("google:") and "file_search" in keys and any(key != "file_search" for key in keys):
                raise ValueError(
                    "Google File Search cannot combine with other native tools. Deselect other native tools."
                )
            selected = ",".join(keys) or "none"
        elif question.choices:
            selected = str(resolve_choice(selected, question.choices))
            if not question.allow_custom and selected not in question.choices:
                raise ValueError(f"Choose one of: {', '.join(question.choices)}")
        if question.key == "context" and self.provider == "api":
            tokens = selected.lower()
            multiplier = 1000 if tokens.endswith("k") else 1
            digits = tokens[:-1] if multiplier == 1000 else tokens
            if not digits.isascii() or not digits.isdecimal() or int(digits) <= 0:
                raise ValueError("Enter a positive whole token count, such as 350000 or 350k.")
            selected = str(int(digits) * multiplier)
        if question.key == "acp_command" and (not selected or "\0" in selected or len(selected) > 4096):
            raise ValueError("Enter one valid executable name or path.")
        if question.key == "acp_args" and (len(shlex.split(selected)) > 128 or "\0" in selected):
            raise ValueError("Enter at most 128 arguments without NUL characters.")
        if question.key == "name" and (not selected or len(selected) > 128):
            raise ValueError("Choose a name between 1 and 128 characters.")
        if question.key in {"base_url", "mcp_url"}:
            validate_base_url(selected)
        if question.key == "session_affinity_header" and selected != "off":
            from a13n_harness.model_affinity import validate_session_affinity_header

            selected = validate_session_affinity_header(selected)
        if question.key == "file_stores":
            stores = [part.strip() for part in selected.split(",")]
            if not all(stores) or any(any(char.isspace() for char in store) for store in stores):
                raise ValueError("Enter existing provider store IDs, separated by commas.")
            selected = ",".join(stores)
        if question.key in {"mcp_id", "advisor_model"} and (not selected or any(char.isspace() for char in selected)):
            raise ValueError("Enter a non-empty provider identifier without whitespace.")
        if question.key in {"model", "review_model"}:
            if not selected or len(selected) > 480 or any(c.isspace() for c in selected):
                raise ValueError("Enter a model ID without whitespace.")
        agent_route = (
            f"{self.values.get('api_provider', '')}:{selected}"
            if question.key == "model" and not self.add_model
            else self.model_resources[selected].route
            if question.key == "model_source" and selected in self.model_resources
            else ""
        )
        if agent_route.startswith("google:"):
            from pydantic_ai.profiles.google import google_model_profile

            if not (google_model_profile(agent_route.partition(":")[2]) or {}).get("supports_tools", True):
                raise ValueError(
                    "Gemini image-only models cannot use this coding Agent's function tools. Add the Model separately and author a dedicated Agent without function tools."
                )
        if question.key == "credential":
            kind, separator, name = selected.partition(":")
            if not separator or kind not in {"env", "key"} or not name or any(c.isspace() for c in name):
                raise ValueError("Use env:VARIABLE or key:credential-id; do not enter the API key itself.")
        if question.key == "model_source" and self.values.get("model_source") != selected:
            self.values.clear()
        connection_keys = ("model_source", "track", "provider", "subscription_more", "api_provider")
        if question.key in connection_keys[1:] and self.values.get(question.key) != selected:
            keep = connection_keys[: connection_keys.index(question.key)]
            self.values = {key: value for key, value in self.values.items() if key in keep}
            if question.key == "track" and selected == "api":
                self.values["provider"] = "api"
            self.account_models = ()
        if question.key in {*connection_keys, "base_url", "model"} and self.values.get(question.key) != selected:
            self.context_window_hint = None
            self.values.pop("context", None)
            self.values.pop("review_model", None)
            for key in ("tools", "file_stores", "mcp_url", "mcp_id", "advisor_model"):
                self.values.pop(key, None)
        if question.key == "model" and self.values.get("model") != selected:
            self.values.pop("preset", None)
            self.values.pop("thinking", None)
        if question.key == "credential_source":
            self.values.pop("credential", None)
            if selected != "new":
                self.values["credential"] = selected
        self.values[question.key] = selected
        self.history.append(self.index)
        self.index += 1
        self._skip_irrelevant()

    def _skip_irrelevant(self) -> None:
        while self.index < len(_QUESTIONS) and not self._is_relevant(_QUESTIONS[self.index].key):
            self.index += 1

    def _is_relevant(self, key: str) -> bool:
        """One visibility rule for navigation and progress, including conditional resource steps."""
        provider = self.provider
        if key == "track":
            return self.existing_model_id is None
        if key == "provider":
            return self.existing_model_id is None and self.values.get("track") != "api"
        if key == "subscription_more":
            return (
                self.existing_model_id is None
                and self.values.get("track") != "api"
                and self.values.get("provider") == "more"
            )
        if key in {"acp_command", "acp_args"}:
            return self.existing_model_id is None and self.selected_preset == "custom"
        if key == "additional_acp":
            return not (self.add_agent or self.add_model) and bool(self.extra_presets)
        if key == "set_default":
            return not (self.add_agent or self.add_model) and self.current_default is not None
        if self.selected_preset is not None:
            return key == "environment" or (key == "instructions" and self.advanced)
        if key == "review_model":
            return provider == "api" and not self.add_model and self.existing_model_id is None
        if key == "review" and provider == "api":
            return False
        if (
            key in {"subagents", "context", "thinking", "review", "instructions", "session_affinity_header"}
            and not self.advanced
            and not (key == "context" and provider == "api")
        ):
            return False
        if key == "model_source" and not self.add_agent:
            return False
        if self.existing_model_id is not None and key in {
            "provider",
            "api_provider",
            "base_url",
            "session_affinity_header",
            "credential_source",
            "credential",
            "model",
            "preset",
            "fast",
            "context",
            "thinking",
        }:
            return False
        if key == "subagents" and (self.add_agent or self.add_model):
            return False
        resources = {
            "file_stores": "file_search",
            "mcp_url": "mcp_server",
            "mcp_id": "mcp_server",
            "advisor_model": "advisor",
        }
        if key in resources:
            return not self.add_model and resources[key] in self.values.get("tools", "").split(",")
        if self.add_model and key in {"review", "instructions", "tools"}:
            return False
        if key == "tools":
            route, authentication, base_url = self.tool_connection()
            return bool(tool_choices(route, authentication=authentication, base_url=base_url))
        if key == "base_url" and self.values.get("api_provider") == "xai":
            return False
        if (
            key == "session_affinity_header"
            and not API_PROVIDER_BY_ROUTE[self.values.get("api_provider", "openai-responses")].supports_session_affinity
        ):
            return False
        if key == "fast" and provider != "codex":
            return False
        if key == "credential" and self.values.get("credential_source") != "new":
            return False
        if (
            key in {"api_provider", "base_url", "session_affinity_header", "credential_source", "credential", "preset"}
            and provider != "api"
        ):
            return False
        if (key == "context" and provider not in {"codex", "api"}) or (key == "thinking" and provider != "codex"):
            return False
        return True

    def selection(self, directory: str, *, prepared_recipe: ModelRecipe | None = None) -> dict[str, object]:
        from a13n_harness_ui.model_authoring import CODEX_CONTEXT_CHOICES, prepare_model

        provider = self.provider
        set_default = not self.current_default or self.values.get("set_default") == "yes"
        base = f"agent-{provider if provider != 'api' else 'api-key'}"
        agent_id, number = base, 2
        if self.current_default and self.selected_preset is None:
            while agent_id in self.existing_agent_ids:
                agent_id = f"{base}-{number}"
                number += 1
        result: dict[str, object] = {
            "default_agent": agent_id
            if self.selected_preset is None
            else f"acp-{self.selected_preset.replace('_', '-')}",
            "set_as_default": set_default if not (self.add_agent or self.add_model) else True,
            "configure_workspace": self.update_workspace,
            "enable_dictation": provider == "codex" and not (self.add_agent or self.add_model),
            "additional_acp_presets": tuple(
                item.id for item in self.extra_presets if item.id in self.values.get("additional_acp", "").split(",")
            ),
            "environment_profile": "environment-native"
            if self.selected_preset or self.values.get("environment", self.default_environment) == "full-control"
            else "environment-sandbox",
            "shell_review": not self.add_model
            and (
                self.values.get("review_model", "skip") != "skip"
                if provider == "api"
                else self.values.get("review", "yes" if self.provider in {"codex", "grok"} else "no") == "yes"
            ),
            "shell_review_model": self.values.get("review_model")
            if provider == "api" and self.values.get("review_model", "skip") != "skip"
            else None,
            "connect_default": not self.current_default,
            "include_default_subagents": self.values.get("subagents", "all") == "all",
            "instructions": self.values.get("instructions", ""),
        }
        if self.add_agent or self.add_model:
            name = self.values["name"]
            slug = (
                re.sub(r"[^a-z0-9]+", "-", name.lower()).strip("-")[:80]
                or hashlib.sha256(name.encode()).hexdigest()[:12]
            )
            prefix = "model" if self.add_model else "acp" if self.selected_preset else "agent"
            occupied = (
                {str(choice.value) for choice in self.model_choices} if self.add_model else self.existing_agent_ids
            )
            resource_id, number = f"{prefix}-{slug}", 2
            while resource_id in occupied:
                resource_id = f"{prefix}-{slug}-{number}"
                number += 1
            result.update(
                {
                    "new_model_id" if self.add_model else "new_agent_id": resource_id,
                    "new_model_name" if self.add_model else "new_agent_name": name,
                    "include_default_subagents": None,
                    "connect_default": False,
                }
            )
        if self.selected_preset:
            result["primary_acp_agent"] = self.acp_candidate(name=self.values.get("name")).model_dump(mode="json")
            return result
        if not self.add_model and "tools" in self.values:
            selected = tuple(key for key in self.values["tools"].split(",") if key != "none")
            stores: list[JsonValue] = list(self.values.get("file_stores", "").split(","))
            parameters: dict[str, dict[str, JsonValue]] = {
                "file_search": {"file_store_ids": stores},
                "mcp_server": {"id": self.values.get("mcp_id", "remote"), "url": self.values.get("mcp_url", "")},
                "advisor": {"model": self.values.get("advisor_model", "")},
            }
            result["tool_capabilities"] = selected_tool_capabilities(selected, parameters=parameters)
        if self.existing_model_id is not None:
            result["existing_model_id"] = self.existing_model_id
            return result
        recipe = prepared_recipe or prepare_model(self.recipe_request())
        if provider == "codex":
            recipe = recipe.model_copy(
                update={
                    "settings": {
                        **recipe.settings,
                        "openai_service_tier": "priority" if self.values.get("fast", "on") == "on" else "default",
                    }
                }
            )
        if recipe.model_characteristics is not None and provider in {"api", "codex"}:
            context = (
                int(self.values["context"])
                if provider == "api"
                else next(
                    p.value for p in CODEX_CONTEXT_CHOICES if p.label.lower() == self.values.get("context", "balanced")
                )
            )
            recipe = recipe.model_copy(
                update={
                    "model_characteristics": recipe.model_characteristics.model_copy(
                        update={"context_window_tokens": context}
                    )
                }
            )
        result["model"] = recipe.model_dump(mode="json")
        return result

    def recipe_request(self) -> ModelRecipeRequest:
        from a13n_harness_ui.model_authoring import ModelRecipeRequest

        provider = self.provider
        connection = self.connection()
        request: dict[str, object] = {
            "connection": connection.id,
            "model_id": self.values.get("model", connection.default_model),
        }
        if provider == "api":
            kind, _, name = self.values["credential"].partition(":")
            request.update(
                authentication={"kind": "api_key", "env" if kind == "env" else "credential_ref": name},
                base_url=self.values.get("base_url", ""),
                preset=self.values.get("preset"),
                model_configuration={"session_affinity_header": self.values["session_affinity_header"]}
                if self.values.get("session_affinity_header", "off") != "off"
                else {},
            )
        elif provider == "codex":
            request["preset"] = self.values.get("thinking", self.presets()[0].key)
        return ModelRecipeRequest.model_validate(request)
