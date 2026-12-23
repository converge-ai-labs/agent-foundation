"""Connection-local ACP model controls over a single native selection snapshot."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import cast

from acp import RequestError
from acp.schema import (
    InitialSessionConfigOption1,
    InitialSessionConfigOption2,
    SessionConfigOptionSelect,
    SessionConfigSelectOption,
)

from a13n_harness_ui.configuration import LoadedHarnessUiConfiguration
from a13n_harness_ui.model_controls import ModelControlSelection, describe_model_controls
from a13n_harness_ui.model_fast import FastSelection
from a13n_harness_ui.model_reasoning_mode import ReasoningMode
from a13n_harness_ui.model_thinking import ThinkingSelection
from a13n_harness_ui.surfaces import RunModelOverrides

type InitialOptions = list[InitialSessionConfigOption1 | InitialSessionConfigOption2]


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

    def render(self, override: RunModelOverrides | None = None) -> list[SessionConfigOptionSelect]:
        source = self.source
        if source is None or not source.models:
            return []
        override = override or RunModelOverrides()
        current = override.model_id or self.default
        if current == self.default:
            override = RunModelOverrides.model_validate(
                self.sticky.model_dump(exclude_none=True) | override.model_dump(exclude_none=True)
            )
        if current not in source.models:
            current = None
        choices = [SessionConfigSelectOption(value="default", name="Thread default")]
        choices.extend(SessionConfigSelectOption(value=key, name=model.name) for key, model in source.models.items())
        result = [
            SessionConfigOptionSelect(
                id="model", category="model", name="Model", current_value=current or "default", options=choices
            )
        ]
        if current is not None and (model := source.models.get(current)) is not None:
            controls = describe_model_controls(model.route, model.settings)
            thinking = controls.thinking
            if thinking.status == "supported":
                selected = override.thinking
                if selected is None:
                    selected = thinking.default_value
                selected_name = ("on" if selected else "off") if isinstance(selected, bool) else selected
                result.append(
                    SessionConfigOptionSelect(
                        id="thought_level",
                        category="thought_level",
                        name="Reasoning effort",
                        current_value=selected_name or "default",
                        options=[
                            SessionConfigSelectOption(value=option.command, name=option.label)
                            for option in thinking.options
                            if option.disabled_reason is None
                        ],
                    )
                )
            if controls.fast.supported:
                fast = override.fast
                speed = ("on" if fast else "off") if isinstance(fast, bool) else fast or controls.fast.state
                speeds = {"default": "Model default", "off": "Off", "on": "Fast"}
                if controls.fast.ultrafast_supported:
                    speeds["ultrafast"] = "Ultrafast"
                result.append(_select_option("fast", "Speed", speed, speeds))
            if controls.reasoning_mode.supported:
                mode = override.reasoning_mode
                result.append(
                    _select_option(
                        "reasoning_mode",
                        "Reasoning mode",
                        mode or controls.reasoning_mode.state,
                        {"default": "Model default", "standard": "Standard", "pro": "Pro"},
                    )
                )
        return result

    def initial(self, options: InitialOptions) -> RunModelOverrides:
        override = RunModelOverrides()
        for option in options:
            if isinstance(option, InitialSessionConfigOption2):
                override = self.select(override, option.config_id, option.value, strict=False)
        return override

    def select(
        self, override: RunModelOverrides, config_id: str, value: str, *, strict: bool = True
    ) -> RunModelOverrides:
        options = {option.id: option for option in self.render(override)}
        if config_id not in options or value not in {
            item.value for item in options[config_id].options if isinstance(item, SessionConfigSelectOption)
        }:
            if strict:
                raise RequestError.invalid_params({"message": "Unsupported configuration option or value."})
            return override
        if config_id == "model":
            override = RunModelOverrides(model_id=None if value == "default" else value)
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


def _select_option(id: str, name: str, current: str, choices: dict[str, str]) -> SessionConfigOptionSelect:
    return SessionConfigOptionSelect(
        id=id,
        category="speed" if id == "fast" else "model_config",
        name=name,
        current_value=current if current in choices else "default",
        options=[SessionConfigSelectOption(value=value, name=label) for value, label in choices.items()],
    )
