"""Compare native atomic tools with CodeAct and a benchmark-only batch DSL."""

from __future__ import annotations

import re
from collections.abc import Mapping
from string import ascii_lowercase, digits
from typing import Annotated, Any, Literal

from a13n_harness import AgentDefinition, AgentSpec, ExecutableAgent, HarnessBuilder, OverlayCapability
from a13n_harness.capabilities.codeact import CodeActCapability, CodeActConfig
from a13n_harness.context import AgentContext
from a13n_harness.environment.computer import (
    COMPUTER_INPUT_ACTIONS,
    ComputerClick,
    ComputerDispatchCheck,
    ComputerDrag,
    ComputerInput,
    ComputerMove,
    ComputerObservation,
    ComputerPoint,
    ComputerScroll,
    ComputerTypeText,
)
from a13n_harness.environment.models import EnvironmentError
from a13n_harness.live_desktop import _ControlInterrupted
from a13n_harness.tools.metadata import HarnessTool, HarnessToolMetadata, ToolOutputPolicy
from a13n_harness.toolsets._results import environment_failure
from a13n_harness.toolsets.codeact import CodeActPolicyToolset, CodeActToolPolicy
from a13n_harness.toolsets.computer import ComputerToolset, _ObservationReference
from pydantic import Field, TypeAdapter, ValidationError
from pydantic_ai import ModelRetry, RunContext
from pydantic_ai.capabilities import AbstractCapability, Capability
from pydantic_ai.toolsets import DynamicToolset, FunctionToolset

Arm = Literal["atomic_codeact", "dsl_batch_v2"]
ARMS: tuple[Arm, ...] = ("atomic_codeact", "dsl_batch_v2")
SINGLE_INPUTS = frozenset(
    {"computer_click", "computer_move", "computer_drag", "computer_scroll", "computer_type_text", "computer_press_keys"}
)
MAX_COMMANDS = 12
# Match the canonical names advertised by the production tool schema.
KEY_NAMES = frozenset(ascii_lowercase + digits + "=-[]';\\,/.`").union(
    "meta control alt shift enter tab escape space backspace delete left right up down home end page_up page_down".split(),
    (f"f{i}" for i in range(1, 13)),
)
ADAPTER = TypeAdapter(Annotated[ComputerInput, Field(discriminator="kind")])
KEY_ALIASES = dict.fromkeys(("cmd", "command", "win", "super"), "meta") | {
    "return": "enter",
    "ctrl": "control",
    "opt": "alt",
    "option": "alt",
    "esc": "escape",
    "del": "delete",
    "spacebar": "space",
    "pgup": "page_up",
    "pageup": "page_up",
    "pgdn": "page_down",
    "pagedown": "page_down",
}
BUTTONS = {"left", "right", "middle"}
LEADING_MARKUP = re.compile(r"^\s*(?:(?:[-*•]|\d+[.)])\s*)?")


def parse_command(command: str, observation: ComputerObservation) -> ComputerInput:
    """One list element is one command. Only an exact `type ` prefix admits literal text."""
    if command.startswith("type "):
        return ADAPTER.validate_python({"kind": "type_text", "text": command[5:]})
    line = LEADING_MARKUP.sub("", command, count=1).strip().lower()
    if line.startswith("`"):
        # Unwrap the command without removing a canonical backtick inside a key chord.
        fence = len(line) - len(line.lstrip("`"))
        line = line[fence:].removesuffix("`" * fence)
    tokens = line.replace("(", " ").replace(")", " ").split()
    if not tokens:
        raise ValueError("Supply a non-empty command.")
    verb, *args = tokens
    if verb in {"press", "keys", "hotkey", "key", "keypress"}:
        # A comma attached to a preceding key separates arguments; a standalone comma or `+,` is the comma key.
        chord = re.sub(r"(?<=[^\s+,]),", " ", " ".join(args))
        chord = re.sub(r"\s*\+\s*", "+", chord)
        keys = [KEY_ALIASES.get(key, key) for token in chord.split() for key in token.split("+")]
        if not keys or not KEY_NAMES.issuperset(keys):
            raise ValueError("Use supported key names in a non-empty chord.")
        return ADAPTER.validate_python({"kind": "press_keys", "keys": keys})

    match (verb + " " + " ".join(args)).replace(",", " ").split():
        case ["move" | "hover" | "mouse_move", x, y]:
            step = {"kind": "move", "point": {"x": x, "y": y}}
        case ["double" | "double_click" | "dblclick", x, y]:
            step = {"kind": "click", "point": {"x": x, "y": y}, "count": 2}
        case ["right_click" | "rightclick", x, y]:
            step = {"kind": "click", "point": {"x": x, "y": y}, "button": "right"}
        case ["click", x, y, *optional]:
            button = optional.pop(0) if optional and optional[0] in BUTTONS else "left"
            if len(optional) > 1:
                raise ValueError("Use click X Y [button] [count or x2].")
            count = optional[0] if optional else "1"
            step = {
                "kind": "click",
                "point": {"x": x, "y": y},
                "button": button,
                "count": "2" if count == "x2" else count,
            }
        case ["drag", x, y, x2, y2, *optional]:
            button = optional.pop() if optional and optional[-1] in BUTTONS else "left"
            if len(optional) > 1:
                raise ValueError("Use drag X Y X2 Y2 [duration_ms] [button].")
            step = {
                "kind": "drag",
                "start": {"x": x, "y": y},
                "end": {"x": x2, "y": y2},
                "duration_ms": optional[0] if optional else 250,
                "button": button,
            }
        case ["scroll", x, y, dx, dy, *optional] if len(optional) <= 1:
            step = {
                "kind": "scroll",
                "point": {"x": x, "y": y},
                "delta_x": dx,
                "delta_y": dy,
                "unit": optional[0] if optional else "pixels",
            }
        case _:
            raise ValueError("Unknown command or wrong number of arguments.")
    return ADAPTER.validate_python({**step, "observation": observation})


class DslComputerToolset(ComputerToolset):
    async def dsl_batch(
        self,
        observation_id: _ObservationReference,
        commands: Annotated[list[str], Field(min_length=1)],
        alias: Annotated[
            str | None, Field(description="Optional alias that must match the observation's mount.")
        ] = None,
    ) -> Any:
        """Run up to 12 ordered inputs on one observation; validate all before dispatch.

        One string per input: `click X Y [button] [count or x2]`, `double X Y`, `right_click X Y`,
        `move X Y`, `drag X Y X2 Y2 [duration_ms=250] [button=left]`, `scroll X Y dx dy [pixels|steps]`,
        `press ctrl+shift+p` or `keys control shift p`, `type <literal>`.
        Coordinates are normalized 0-1000. Non-type commands accept bullets, numbering,
        backticks and parenthesized pointer arguments. Common key aliases and mixed case are accepted.
        For `type ` every character after the first space is literal, including whitespace and newlines.
        """
        # No schema maxItems: the explicit cap reports a clear rejection before parsing any command.
        if not 1 <= len(commands) <= MAX_COMMANDS:
            raise ModelRetry(f"commands[batch]: supply 1 to {MAX_COMMANDS} commands; none ran.")
        # Keep a single native control admission across preflight and all dispatches.
        live = self._live
        assert live is not None
        try:
            admission = live.admit(
                self._environment, alias=alias, mutate=True, require_live_frame=observation_id == "live"
            )

            async def prepare() -> list[tuple[ComputerInput, ComputerPoint | None]]:
                mount = live.require_mount(self._environment, admission)
                observation = await self._resolve_observation(observation_id, admission=admission)
                requests = []
                for index, command in enumerate(commands, 1):
                    try:
                        request = parse_command(command, observation)
                    except ValidationError as error:
                        field = ".".join(str(item) for item in error.errors()[0]["loc"])
                        raise ModelRetry(f"commands[{index - 1}]: invalid {field}; none ran.") from error
                    except ValueError as error:
                        raise ModelRetry(f"commands[{index - 1}]: {error} None ran.") from error
                    try:
                        if COMPUTER_INPUT_ACTIONS[request.kind] not in mount.permission_ceiling.operations:
                            raise EnvironmentError(
                                "Batch input is denied on the selected mount; none ran.",
                                code="environment_denied",
                                details={"dispatch_stage": "pre_dispatch"},
                            )
                        requests.append(self._prepare_input(request, observation))
                    except EnvironmentError as error:
                        error.details["step"] = index
                        raise
                return requests

            async def dispatch(request: ComputerInput, cursor: ComputerPoint | None) -> Mapping[str, Any]:
                async def native(before_dispatch: ComputerDispatchCheck) -> Mapping[str, Any]:
                    live.require_mount(self._environment, admission)
                    return await self._execute(
                        request,
                        alias=admission.target.mount,
                        expected_execution_id=admission.target.execution_id,
                        before_dispatch=before_dispatch,
                    )

                result = await live.gate.dispatch(admission.epoch, native)
                if (
                    cursor is not None
                    and result.get("effect") == "executed"
                    and live.overlay is not None
                    and live.gate.epoch == admission.epoch
                ):
                    await live.overlay.set_cursor(cursor.x, cursor.y, request.kind)
                return result

            async def execute(requests: list[tuple[ComputerInput, ComputerPoint | None]]) -> dict[str, Any]:
                completed: list[Mapping[str, Any]] = []
                for index, (request, cursor) in enumerate(requests, 1):
                    try:
                        result = await dispatch(request, cursor)
                    except _ControlInterrupted as error:
                        if not completed:
                            raise
                        return {
                            "ok": False,
                            "completed_steps": len(completed),
                            "results": completed,
                            "stopped_before_step": index,
                            "reason": error.details["reason"],
                            "hint": "Do not replay completed steps.",
                        }
                    except EnvironmentError as error:
                        result = environment_failure(error)
                    if not result["ok"]:
                        return {
                            "ok": False,
                            "completed_steps": len(completed),
                            "results": completed,
                            "failed_step": index,
                            "failure": result,
                            "hint": "Do not replay completed steps.",
                        }
                    completed.append(result)
                return {"ok": True, "completed_steps": len(completed), "results": completed}

            return await live.gate.run(admission.epoch, prepare, execute)
        except EnvironmentError as error:
            return environment_failure(error)

    def _prepare_input(
        self, request: ComputerInput, observation: ComputerObservation
    ) -> tuple[ComputerInput, ComputerPoint | None]:
        def invalid(field: str, hint: str) -> EnvironmentError:
            return EnvironmentError(
                "Invalid batch input; none ran.",
                code="environment_request_invalid",
                details={"dispatch_stage": "pre_dispatch", "field": field, "hint": hint},
            )

        if isinstance(request, ComputerTypeText):
            try:
                size = len(request.text.encode("utf-8"))
            except UnicodeEncodeError:
                size = 0
            if "\0" in request.text or not 1 <= size <= 16384:
                raise invalid("text", "Supply 1 to 16384 UTF-8 bytes without NUL characters.")
        if isinstance(request, ComputerScroll) and request.unit == "steps":
            for field, delta in (("delta_x", request.delta_x), ("delta_y", request.delta_y)):
                if abs(delta) > 100:
                    raise invalid(field, "Scroll at most 100 steps per axis.")
        if isinstance(request, ComputerDrag):
            return request.model_copy(
                update={"start": self._point(request.start, observation), "end": self._point(request.end, observation)}
            ), request.end
        if isinstance(request, ComputerClick | ComputerMove | ComputerScroll):
            return request.model_copy(update={"point": self._point(request.point, observation)}), request.point
        return request, None


class ArmSession:
    """One real, run-local ComputerToolset, including its observation references."""

    def __init__(self, arm: Arm):
        self.arm = arm
        self.computer: ComputerToolset | None = None

    def _toolset(self, ctx: RunContext[AgentContext]) -> FunctionToolset[AgentContext]:
        if self.computer is None:
            toolset_type = DslComputerToolset if self.arm == "dsl_batch_v2" else ComputerToolset
            self.computer = toolset_type(
                ctx.deps.environment, coordinate_space="normalized_1000", live=ctx.deps._live_desktop
            )
        if not isinstance(self.computer, DslComputerToolset):
            return self.computer.get_toolset()
        tools = self.computer.get_toolset(allowed_names=ComputerToolset.available_names() - SINGLE_INPUTS)
        tools.add_tool(
            HarnessTool(
                self.computer.dsl_batch,
                name="computer_batch",
                harness_metadata=HarnessToolMetadata(
                    tool_id="environment.computer.batch",
                    output_policy=ToolOutputPolicy(max_inline_bytes=65536, max_output_bytes=65536, overflow="fail"),
                ),
            )
        )
        return tools

    def executable(self, *, extra: tuple[AbstractCapability[AgentContext], ...] = ()) -> ExecutableAgent:
        tools = DynamicToolset(self._toolset, id="bench-computer")
        instructions = (
            "Perform the requested desktop actions using tools, not a prose description. "
            "This fixture uses a static screenshot: geometry stays fixed after actions. "
            "Coordinates are normalized 0-1000 across the entire image. "
            "Use the supplied observation ID for pointer inputs. Enter literal text exactly. "
            "If a call fails, inspect its result and fix it without repeating completed actions. "
            "You can use multiple calls when needed. Stop once the task is complete."
        )
        computer = Capability(toolsets=[tools])
        capabilities: tuple[AbstractCapability[AgentContext], ...] = (computer, OverlayCapability())
        if self.arm == "atomic_codeact":
            capabilities = (
                Capability(
                    toolsets=[CodeActPolicyToolset(wrapped=tools, policy=CodeActToolPolicy(default=True))],
                    instructions=(
                        "Use a direct computer tool for a single action. For ordered multi-step actions, loops, or "
                        "workflows with clipboard, accessibility or overlays, use run_code with restricted Python. "
                        "Await each tool in order with keyword arguments from its declared tool signature."
                    ),
                ),
                OverlayCapability(),
                CodeActCapability(CodeActConfig(programs=False, catalog_argument_schemas=False)),
            )
        return HarnessBuilder().build(
            AgentDefinition(
                output_type=str, agent=AgentSpec(instructions=instructions), capabilities=(*capabilities, *extra)
            )
        )
