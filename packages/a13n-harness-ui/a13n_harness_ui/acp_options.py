"""Connection-local ACP model controls over a single native selection snapshot."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import cast

from acp import RequestError
from acp.schema import (
    InitialSessionConfigOption1,
    InitialSessionConfigOption2,
    SessionConfigOptionBoolean,
    SessionConfigOptionSelect,
    SessionConfigSelectOption,
)

from a13n_harness_ui.acp_sessions import AcpOption
from a13n_harness_ui.configuration import LoadedHarnessUiConfiguration
from a13n_harness_ui.model_controls import ModelControlSelection, describe_model_controls
from a13n_harness_ui.model_fast import FastSelection
from a13n_harness_ui.model_reasoning_mode import ReasoningMode
from a13n_harness_ui.model_thinking import ThinkingSelection
from a13n_harness_ui.surfaces import AcpRunModelOverrides, RunModelOverrides

type InitialOptions = list[InitialSessionConfigOption1 | InitialSessionConfigOption2]
type ConfigOption = SessionConfigOptionSelect | SessionConfigOptionBoolean

AGENT = "agent"
ENVIRONMENT = "environment"
PEER_PREFIX = "peer:"


def host_option(id: str, name: str, current: str | None, choices: dict[str, str]) -> SessionConfigOptionSelect | None:
    if not choices:
        return None
    return _select_option(id, id, name, current, choices if current in choices else {"unknown": "Unknown", **choices})


def peer_option_id(id: str) -> str:
    return PEER_PREFIX + id if id in {AGENT, ENVIRONMENT} or id.startswith(PEER_PREFIX) else id


def peer_options(options: tuple[AcpOption, ...]) -> list[ConfigOption]:
    result: list[ConfigOption] = []
    for option in options:
        if not option.value_known:
            continue
        id = peer_option_id(option.id)
        if isinstance(option.value, bool):
            result.append(
                SessionConfigOptionBoolean(
                    id=id,
                    name=option.name,
                    category=option.category,
                    description=option.description,
                    current_value=option.value,
                )
            )
        elif any(choice.value == option.value for choice in option.choices):
            result.append(
                SessionConfigOptionSelect(
                    id=id,
                    name=option.name,
                    category=option.category,
                    description=option.description,
                    current_value=option.value,
                    options=[
                        SessionConfigSelectOption(value=choice.value, name=choice.name, description=choice.description)
                        for choice in option.choices
                    ],
                )
            )
    return result


def initial_host_value(options: InitialOptions, id: str) -> str | None:
    for option in options:
        if option.config_id == id:
            if not isinstance(option.value, str) or not option.value.strip():
                raise RequestError.invalid_params({"message": f"Supply a nonblank {id} ID."})
            return option.value
    return None


def validate_initial(options: InitialOptions) -> None:
    seen = set()
    for option in options:
        if not option.config_id.strip() or option.config_id in seen:
            raise RequestError.invalid_params({"message": "Supply unique, nonblank config IDs."})
        seen.add(option.config_id)


@dataclass(frozen=True, slots=True)
class ModelOptions:
    source: LoadedHarnessUiConfiguration | None
    default: str | None = None
    sticky: ModelControlSelection = field(default_factory=ModelControlSelection)
    selected_model: str | None = None

    def controls(self, override: RunModelOverrides) -> RunModelOverrides:
        if "model_id" in override.model_fields_set:
            return override
        values = self.sticky.model_dump(exclude_none=True) | override.model_dump(exclude_unset=True)
        return RunModelOverrides.model_validate(values)

    def render(self, override: RunModelOverrides | None = None) -> list[SessionConfigOptionSelect]:
        source = self.source
        if source is None or not source.models:
            return []
        override = override or RunModelOverrides()
        selected = override.model_id if "model_id" in override.model_fields_set else self.selected_model
        current = selected or self.default
        override = self.controls(override)
        if current not in source.models:
            current = None
        choices = [SessionConfigSelectOption(value="default", name="Agent default")]
        choices.extend(SessionConfigSelectOption(value=key, name=model.name) for key, model in source.models.items())
        result = [
            SessionConfigOptionSelect(
                id="model",
                category="model",
                name="Model",
                current_value=selected if selected in source.models else "default",
                options=choices,
            )
        ]
        if current is not None and (model := source.models.get(current)) is not None:
            controls = describe_model_controls(model.route, model.settings)
            thinking = controls.thinking
            if thinking.status == "supported":
                selected = override.thinking
                if selected is None:
                    selected = "default"
                selected_name = ("on" if selected else "off") if isinstance(selected, bool) else selected
                efforts = {
                    option.command: option.label for option in thinking.options if option.disabled_reason is None
                }
                if efforts:
                    result.append(
                        _select_option("thought_level", "thought_level", "Reasoning effort", selected_name, efforts)
                    )
            if controls.fast.supported:
                fast = override.fast
                speed = ("on" if fast else "off") if isinstance(fast, bool) else fast or "default"
                speeds = {"default": "Model default", "off": "Off", "on": "Fast"}
                if controls.fast.ultrafast_supported:
                    speeds["ultrafast"] = "Ultrafast"
                result.append(_select_option("fast", "speed", "Speed", speed, speeds))
            if controls.reasoning_mode.supported:
                mode = override.reasoning_mode
                result.append(
                    _select_option(
                        "reasoning_mode",
                        "model_config",
                        "Reasoning mode",
                        mode or "default",
                        {"default": "Model default", "standard": "Standard", "pro": "Pro"},
                    )
                )
        return result

    def initial(self, options: InitialOptions) -> AcpRunModelOverrides:
        override = AcpRunModelOverrides()
        for option in options:
            if isinstance(option, InitialSessionConfigOption2):
                override = self.select(override, option.config_id, option.value, strict=False)
            elif option.config_id == "fast":
                override = self.select(override, option.config_id, "on" if option.value else "off", strict=False)
        return override

    def select(
        self, override: AcpRunModelOverrides, config_id: str, value: str, *, strict: bool = True
    ) -> AcpRunModelOverrides:
        options = {option.id: option for option in self.render(override)}
        if config_id not in options or value not in {
            item.value for item in options[config_id].options if isinstance(item, SessionConfigSelectOption)
        }:
            if strict:
                raise RequestError.invalid_params({"message": "Unsupported configuration option or value."})
            return override
        if config_id == "model":
            override = AcpRunModelOverrides(model_id=None if value == "default" else value)
        elif config_id == "thought_level":
            thinking = {"default": None, "on": True, "off": False}.get(value, cast(ThinkingSelection, value))
            override = override.model_copy(update={"thinking": thinking})
        elif config_id == "fast":
            fast = {"default": None, "on": True, "off": False}.get(value, cast(FastSelection, value))
            override = override.model_copy(update={"fast": fast})
        elif config_id == "reasoning_mode":
            override = override.model_copy(
                update={"reasoning_mode": None if value == "default" else cast(ReasoningMode, value)}
            )
        return override


def _select_option(
    id: str, category: str, name: str, current: str | None, choices: dict[str, str]
) -> SessionConfigOptionSelect:
    if current not in choices:
        current = "default" if "default" in choices else next(iter(choices))
    return SessionConfigOptionSelect(
        id=id,
        category=category,
        name=name,
        current_value=current,
        options=[SessionConfigSelectOption(value=value, name=label) for value, label in choices.items()],
    )
