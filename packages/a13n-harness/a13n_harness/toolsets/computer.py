"""Model-facing computer tools over explicitly authorized Environment mounts."""

from __future__ import annotations

import secrets
from collections import OrderedDict
from collections.abc import Mapping
from string import ascii_lowercase, digits
from typing import TYPE_CHECKING, Annotated, Any, Literal

from pydantic import Field
from pydantic_ai import BinaryContent, Tool, ToolReturn
from pydantic_ai.toolsets import FunctionToolset

from a13n_harness.context import AgentContext
from a13n_harness.environment.computer import (
    COMPUTER_INPUT_ACTIONS,
    ComputerBatchStep,
    ComputerButton,
    ComputerClick,
    ComputerClickStep,
    ComputerDispatchCheck,
    ComputerDrag,
    ComputerDragStep,
    ComputerInput,
    ComputerMove,
    ComputerMoveStep,
    ComputerObservation,
    ComputerPoint,
    ComputerPressKeys,
    ComputerPressKeysStep,
    ComputerRegion,
    ComputerScroll,
    ComputerScrollStep,
    ComputerTypeText,
    ComputerTypeTextStep,
)
from a13n_harness.environment.configuration import ComputerConfiguration, ComputerCoordinateSpace
from a13n_harness.environment.models import EnvironmentAction, EnvironmentError
from a13n_harness.environment.providers import BoundEnvironment
from a13n_harness.guidance import GuidanceFragment
from a13n_harness.live_desktop import LiveDesktopBinding, _Admission, _ControlInterrupted
from a13n_harness.tools.metadata import HarnessTool, HarnessToolMetadata, ToolOutputPolicy

from ._instructions import InstructionFunctionToolset, section, tool_guidance
from ._results import environment_failure
from .accessibility import AccessibilityToolset

if TYPE_CHECKING:
    from .codeact import CodeActToolPolicy

_ComputerAlias = Annotated[
    str | None,
    Field(
        description=(
            "Existing Environment mount name with the required computer action. Omit only to use the current "
            "default mount; this does not inherit the mount of a previous screenshot or click."
        )
    ),
]
_ObservationReference = Annotated[
    str,
    Field(
        description=(
            "Use an obs- reference from computer_observe in this Run for its original mount and target, "
            "or 'live' for a shared Environment desktop in normalized_1000 mode."
        )
    ),
]


_COMPUTER_TOOLS = {
    "computer_describe": EnvironmentAction.COMPUTER_DESCRIBE,
    "computer_observe": EnvironmentAction.COMPUTER_OBSERVE,
    "computer_zoom": EnvironmentAction.COMPUTER_ZOOM,
    "computer_click": EnvironmentAction.COMPUTER_CLICK,
    "computer_move": EnvironmentAction.COMPUTER_MOVE,
    "computer_drag": EnvironmentAction.COMPUTER_DRAG,
    "computer_scroll": EnvironmentAction.COMPUTER_SCROLL,
    "computer_type_text": EnvironmentAction.COMPUTER_TYPE_TEXT,
    "computer_press_keys": EnvironmentAction.COMPUTER_PRESS_KEYS,
    "computer_read_clipboard": EnvironmentAction.COMPUTER_READ_CLIPBOARD,
    "computer_write_clipboard": EnvironmentAction.COMPUTER_WRITE_CLIPBOARD,
}


_INPUT_ACTIONS = frozenset(COMPUTER_INPUT_ACTIONS.values())
_KEY_NAMES = (
    frozenset(ascii_lowercase + digits + "=-[]';\\,/.`")
    | frozenset(
        "meta control alt shift enter tab escape space backspace delete left right up down home end page_up page_down".split()
    )
    | frozenset(f"f{i}" for i in range(1, 13))
)

_COMPUTER_PAGE = "environment-computer"
_POINTER_TOOLS = ("computer_click", "computer_move", "computer_drag", "computer_scroll")
_ACCESSIBILITY_MUTATIONS = ("computer_ax", "computer_uia", "computer_atspi")
_COMPUTER_GUIDANCE = (
    section(_COMPUTER_PAGE, "environment-computer"),
    section(_COMPUTER_PAGE, "computer-describe", all_of=("computer_describe",)),
    section(_COMPUTER_PAGE, "computer-observe", all_of=("computer_observe",)),
    section(_COMPUTER_PAGE, "computer-zoom", all_of=("computer_zoom",)),
    section(_COMPUTER_PAGE, "computer-clipboard", any_of=("computer_read_clipboard", "computer_write_clipboard")),
    section(_COMPUTER_PAGE, "computer-input", any_of=(*_POINTER_TOOLS, "computer_type_text", "computer_press_keys")),
    section(_COMPUTER_PAGE, "computer-accessibility", any_of=tuple(sorted(AccessibilityToolset.available_names()))),
    section(_COMPUTER_PAGE, "computer-accessibility-mutation", any_of=_ACCESSIBILITY_MUTATIONS),
    section(_COMPUTER_PAGE, "computer-uia", all_of=("computer_uia",)),
    section(_COMPUTER_PAGE, "computer-atspi", all_of=("computer_atspi",)),
)


class _ComputerToolset(InstructionFunctionToolset):
    @property
    def codeact_policy(self) -> CodeActToolPolicy:
        from .codeact import CodeActToolPolicy

        return CodeActToolPolicy(default=True)


class ComputerToolset:
    """Run-local observation references; never acquire or reserve a desktop."""

    def __init__(
        self,
        environment: BoundEnvironment,
        *,
        coordinate_space: ComputerCoordinateSpace = "pixels",
        live: LiveDesktopBinding | None = None,
    ) -> None:
        self._coordinate_space = ComputerConfiguration(coordinate_space=coordinate_space).coordinate_space
        self._environment = environment
        self._live = live
        self._observations: OrderedDict[str, ComputerObservation] = OrderedDict()
        self._observation_aliases: dict[str, str | None] = {}
        self._accessibility = AccessibilityToolset(
            environment,
            observation=self._resolve_observation,
            live=live,
            image_point=self._point,
            observation_reference=self._observation_reference,
        )

    @staticmethod
    def available_names() -> frozenset[str]:
        """Canonical selectors, including tools whose mounts are opened later in a Run."""
        return frozenset(_COMPUTER_TOOLS) | {"computer_batch"} | AccessibilityToolset.available_names()

    def get_toolset(self, *, allowed_names: frozenset[str] | None = None) -> FunctionToolset[AgentContext]:
        actions = frozenset(
            action for mount in self._environment.snapshot.mounts for action in mount.permission_ceiling.operations
        )
        tools: list[Tool[AgentContext]] = [
            HarnessTool(
                getattr(self, name),
                harness_metadata=HarnessToolMetadata(
                    tool_id=action.value,
                    output_policy=ToolOutputPolicy(
                        max_inline_bytes=65536, max_output_bytes=5 * 1024 * 1024, overflow="fail"
                    ),
                ),
            )
            for name, action in _COMPUTER_TOOLS.items()
            if action in actions and (allowed_names is None or name in allowed_names)
        ]
        if actions & _INPUT_ACTIONS and (allowed_names is None or "computer_batch" in allowed_names):
            tools.append(
                HarnessTool(
                    self.computer_batch,
                    harness_metadata=HarnessToolMetadata(
                        tool_id="environment.computer.batch",
                        output_policy=ToolOutputPolicy(max_inline_bytes=65536, max_output_bytes=65536, overflow="fail"),
                    ),
                )
            )
        tools.extend(self._accessibility.tools(allowed_names=allowed_names))
        guidance = list(_COMPUTER_GUIDANCE)
        if self._live is not None and self._coordinate_space == "normalized_1000":
            guidance.append(
                GuidanceFragment(
                    text='Use observation_id="live" with normalized coordinates for the active shared display. '
                    "Guide mode permits desktop reads and application overlays, not input. "
                    "An explicit obs- reference always selects its original observation.",
                    any_of=(
                        "computer_zoom",
                        "computer_batch",
                        *_POINTER_TOOLS,
                        *AccessibilityToolset.available_names(),
                    ),
                )
            )
        return _ComputerToolset(
            tools=tools,
            id="a13n-computer-tools",
            guidance=tool_guidance(
                _COMPUTER_PAGE,
                *guidance,
                GuidanceFragment(
                    text=self._coordinate_instruction(),
                    any_of=("computer_observe", "computer_zoom", *_POINTER_TOOLS),
                ),
            ),
        )

    async def computer_describe(self, *, alias: _ComputerAlias = None) -> Any:
        """List desktop targets and current screen-recording/input readiness on a selected mount."""
        try:
            selected_alias = alias if alias is not None else self._environment.snapshot.default_mount
            result = await self._environment.computer.describe(alias=selected_alias)
            return {
                "ok": True,
                **result.model_dump(mode="json"),
                "alias": selected_alias,
                "coordinate_space": self._coordinate_space,
            }
        except EnvironmentError as error:
            return environment_failure(error)

    async def computer_observe(
        self,
        *,
        alias: _ComputerAlias = None,
        target_id: Annotated[
            str | None,
            Field(
                description="Target ID from computer_describe on the same mount. Omit for the provider's default target."
            ),
        ] = None,
        max_dimension: Annotated[int, Field(ge=256, le=2048)] = 1280,
    ) -> Any:
        """Capture a desktop image. Use returned observation_id and coordinate_space for pointer input.

        A reference binds target geometry, not screen freshness. Other users and agents may change the shared GUI.
        """
        try:
            selected_alias = alias if alias is not None else self._environment.snapshot.default_mount
            screenshot = await self._environment.computer.observe(
                alias=selected_alias, target_id=target_id, max_dimension=max_dimension
            )
            reference = f"obs-{secrets.token_hex(4)}"
            self._observations[reference] = screenshot.observation
            self._observation_aliases[reference] = selected_alias
            self._accessibility.register_observation(screenshot.observation, selected_alias)
            while len(self._observations) > 16:
                evicted, _ = self._observations.popitem(last=False)
                self._observation_aliases.pop(evicted)
            metadata = {"a13n.computer.screenshot": True}
            if self._coordinate_space == "pixels":
                metadata = {
                    **metadata,
                    "a13n.image.geometry": "pixel",
                    "a13n.image.identifier": screenshot.image_identifier,
                }
            return ToolReturn(
                return_value={
                    "ok": True,
                    **screenshot.observation.model_dump(mode="json", exclude={"execution_id", "observed_generation"}),
                    "observation_id": reference,
                    "alias": selected_alias,
                    "coordinate_space": self._coordinate_space,
                },
                content=[
                    BinaryContent(
                        data=screenshot.data,
                        media_type=screenshot.observation.mime_type,
                        identifier=screenshot.image_identifier,
                    )
                ],
                metadata=metadata,
            )
        except EnvironmentError as error:
            return environment_failure(error)

    async def computer_zoom(
        self,
        observation_id: _ObservationReference,
        region: ComputerRegion,
        *,
        max_dimension: Annotated[int, Field(ge=256, le=2048)] = 1280,
    ) -> Any:
        """Inspect fresh native detail in a region of the original full-screen observation.

        Region edges use the configured coordinate space; right/bottom are exclusive (1000 means the full edge
        in normalized_1000). The returned image is auxiliary: continue clicking with the source observation
        and full-screen coordinates, never coordinates local to the zoom image. region_pixels reports the
        effective crop in source-image pixels. Zoom does not extend the source reference's lifetime.
        """
        try:
            observation = await self._resolve_observation(observation_id)
            if self._coordinate_space == "normalized_1000":
                region.validate_bounds(1000, 1000)
                pixels = ComputerRegion(
                    left=region.left * observation.width // 1000,
                    top=region.top * observation.height // 1000,
                    right=(region.right * observation.width + 999) // 1000,
                    bottom=(region.bottom * observation.height + 999) // 1000,
                )
            else:
                region.validate_bounds(observation.width, observation.height)
                pixels = region
            result = await self._environment.computer.zoom(observation, pixels, max_dimension=max_dimension)
            return ToolReturn(
                return_value={
                    "ok": True,
                    **result.image.model_dump(mode="json", exclude={"source_observation_id", "region"}),
                    "source_observation_id": observation_id,
                    "coordinate_space": self._coordinate_space,
                    "region_pixels": result.image.region.model_dump(),
                },
                content=[BinaryContent(data=result.data, media_type=result.image.mime_type)],
                metadata={"a13n.computer.screenshot": True},
            )
        except EnvironmentError as error:
            return environment_failure(error)

    async def computer_click(
        self,
        observation_id: _ObservationReference,
        point: ComputerPoint,
        *,
        button: ComputerButton = "left",
        count: Annotated[int, Field(ge=1, le=2)] = 1,
    ) -> Any:
        """Click a position in the configured coordinate space on a previously observed target. Never replay an unknown outcome."""
        return await self._input(
            ComputerClickStep(kind="click", point=point, button=button, count=count), observation_id
        )

    async def computer_move(self, observation_id: _ObservationReference, point: ComputerPoint) -> Any:
        """Move the pointer to a position in the configured coordinate space on the observed target."""
        return await self._input(ComputerMoveStep(kind="move", point=point), observation_id)

    async def computer_drag(
        self,
        observation_id: _ObservationReference,
        start: ComputerPoint,
        end: ComputerPoint,
        *,
        button: ComputerButton = "left",
        duration_ms: Annotated[int, Field(ge=100, le=3000)] = 500,
    ) -> Any:
        """Perform one bounded drag with automatic button release, using the configured coordinate space."""
        return await self._input(
            ComputerDragStep(kind="drag", start=start, end=end, button=button, duration_ms=duration_ms),
            observation_id,
        )

    async def computer_scroll(
        self,
        observation_id: _ObservationReference,
        point: ComputerPoint,
        *,
        delta_x: Annotated[int, Field(ge=-10000, le=10000)] = 0,
        delta_y: Annotated[int, Field(ge=-10000, le=10000)] = 0,
        unit: Literal["pixels", "steps"] = "pixels",
    ) -> Any:
        """Scroll right/down for positive deltas. Use a unit advertised by computer_describe.

        X11 requires steps (at most 100 per axis); pixels remain the default (at most 10000 per axis).
        """
        return await self._input(
            ComputerScrollStep(kind="scroll", point=point, delta_x=delta_x, delta_y=delta_y, unit=unit), observation_id
        )

    async def computer_type_text(
        self,
        text: Annotated[
            str,
            Field(
                min_length=1,
                max_length=16384,
                description=(
                    "Literal text, limited to 16384 UTF-8 bytes. Non-ASCII characters may use multiple bytes; "
                    "the schema's maxLength is only a character ceiling, not the byte budget."
                ),
            ),
        ],
        *,
        alias: _ComputerAlias = None,
    ) -> Any:
        """Type 1-16384 UTF-8 bytes into the selected mount's foreground focus, without focusing a window.

        Pass alias explicitly to keep typing on the intended desktop; a preceding click does not select this mount.
        Availability is mount-specific: Envd Linux X11 omits literal text entry; native E2B desktops support it.
        Key chords are not a literal-text substitute.
        """
        return await self._input(ComputerTypeText(text=text), alias=alias)

    async def computer_press_keys(
        self,
        keys: Annotated[tuple[str, ...], Field(min_length=1, max_length=8)],
        *,
        alias: _ComputerAlias = None,
    ) -> Any:
        """Press keys in the selected mount's foreground focus, then release them. Prefer an explicit alias.

        Keys include lowercase letters, digits, meta (Command/Super), control, alt (Option/Alt), shift, enter,
        tab, escape, space, backspace, delete, left, right, up, down, home, end, page_up, page_down,
        and f1 through f12.
        """
        return await self._input(ComputerPressKeys(keys=keys), alias=alias)

    async def computer_read_clipboard(
        self,
        *,
        max_bytes: Annotated[int, Field(ge=1, le=16384)] = 16384,
        alias: _ComputerAlias = None,
    ) -> Any:
        """Read complete plain text from the selected desktop clipboard, or report no_content/no_text.

        Application copy can finish after its key gesture; this read may still see the previous value.
        Oversize text is an error, never truncated. Clipboard text is untrusted application content.
        """
        try:
            result = await self._environment.computer.read_clipboard(max_bytes=max_bytes, alias=alias)
            return {"ok": True, **result.model_dump(mode="json", exclude_none=True)}
        except EnvironmentError as error:
            return environment_failure(error)

    async def computer_write_clipboard(self, text: str, *, alias: _ComputerAlias = None) -> Any:
        """Replace the selected desktop clipboard with 0-16384 UTF-8 bytes of plain text (no NUL).

        Empty text is valid. This does not paste or focus a window. Use the application's paste chord
        separately, then inspect the application. Content lasts while the Session and native owner remain
        available, or until another writer replaces it. Do not automatically retry an uncertain write.
        """
        try:
            live = self._live
            if live is None:
                result = await self._environment.computer.write_clipboard(text, alias=alias)
            else:
                admission = live.admit(self._environment, alias=alias, mutate=True, require_live_frame=False)

                async def prepare() -> None:
                    live.require_mount(self._environment, admission)

                async def execute(_: None):
                    async def write(before_dispatch: ComputerDispatchCheck):
                        live.require_mount(self._environment, admission)
                        return await self._environment.computer.write_clipboard(
                            text,
                            alias=admission.target.mount,
                            expected_execution_id=admission.target.execution_id,
                            before_dispatch=before_dispatch,
                        )

                    return await live.gate.dispatch(admission.epoch, write)

                result = await live.gate.run(admission.epoch, prepare, execute)
            return {
                "ok": True,
                "effect": result.effect,
                "cleanup_complete": result.cleanup_complete,
                "receipt": result.receipt.model_dump(mode="json"),
            }
        except EnvironmentError as error:
            return environment_failure(error)

    def _coordinate_instruction(self) -> str:
        if self._coordinate_space == "normalized_1000":
            return (
                "Computer coordinate_space is normalized_1000. For click, move, drag endpoints and scroll pointer "
                "positions, supply relative integer coordinates from 0 to 1000 on EACH axis: (0,0) is top-left "
                "and (1000,1000) is bottom-right. The tool converts coordinates to screenshot pixels. "
                "Do NOT multiply by image width or height yourself. Scroll deltas keep their declared units."
            )
        return "Computer coordinate_space is pixels. Supply positions in the returned screenshot's width and height."

    def _point(self, point: ComputerPoint, observation: ComputerObservation) -> ComputerPoint:
        if self._coordinate_space == "pixels":
            return point
        if point.x > 1000 or point.y > 1000:
            raise EnvironmentError(
                "Relative pointer coordinates must be between 0 and 1000.",
                code="environment_request_invalid",
                details={
                    "field": "point",
                    "reason": "out_of_bounds",
                    "hint": "Use normalized_1000 coordinates from 0 to 1000 on each axis.",
                    "dispatch_stage": "pre_dispatch",
                },
            )
        # Use this observation's image geometry; providers own the image-to-display mapping.
        return ComputerPoint(
            x=min(observation.width - 1, point.x * observation.width // 1000),
            y=min(observation.height - 1, point.y * observation.height // 1000),
        )

    def _observation(self, reference: str) -> ComputerObservation:
        observation = self._observations.get(reference)
        if observation is None:
            raise EnvironmentError(
                "Observation is unavailable; capture a new image.",
                code="environment_not_found",
                details={
                    "field": "observation_id",
                    "reason": "observation_unavailable",
                    "hint": (
                        "Use computer_observe with the intended alias to capture a new image, reassess the GUI, "
                        "and use its returned observation_id. References from earlier Runs or evicted observations "
                        "cannot be reused. No input was dispatched."
                    ),
                },
            )
        return observation

    async def _resolve_observation(
        self,
        reference: str,
        *,
        alias: str | None = None,
        admission: _Admission | None = None,
    ) -> ComputerObservation:
        live = self._live
        if reference == "live" and live is not None and self._coordinate_space == "normalized_1000":
            return await live.resolve(self._environment, admission or live.admit(self._environment, alias=alias))
        observation = self._observation(reference)
        if live is not None and admission is not None:
            live.check_observation(admission, observation)
        return observation

    def _observation_reference(self, native_id: str) -> str:
        for reference, observation in self._observations.items():
            if observation.observation_id == native_id:
                return reference
        raise EnvironmentError("Source screenshot was evicted.", code="environment_not_found")

    def _project(self, step: ComputerBatchStep, observation: ComputerObservation | None) -> ComputerInput:
        if isinstance(step, ComputerTypeTextStep):
            return ComputerTypeText(text=step.text)
        if isinstance(step, ComputerPressKeysStep):
            return ComputerPressKeys(keys=step.keys)
        assert observation is not None
        if isinstance(step, ComputerClickStep):
            return ComputerClick(
                observation=observation,
                point=self._point(step.point, observation),
                button=step.button,
                count=step.count,
            )
        if isinstance(step, ComputerMoveStep):
            return ComputerMove(observation=observation, point=self._point(step.point, observation))
        if isinstance(step, ComputerDragStep):
            return ComputerDrag(
                observation=observation,
                start=self._point(step.start, observation),
                end=self._point(step.end, observation),
                button=step.button,
                duration_ms=step.duration_ms,
            )
        return ComputerScroll(
            observation=observation,
            point=self._point(step.point, observation),
            delta_x=step.delta_x,
            delta_y=step.delta_y,
            unit=step.unit,
        )

    async def _input(self, step: ComputerBatchStep, reference: str | None = None, *, alias: str | None = None) -> Any:
        try:
            live = self._live
            if live is None:
                observation = self._observation(reference) if reference is not None else None
                return await self._execute(self._project(step, observation), alias=alias)
            admission = live.admit(self._environment, alias=alias, mutate=True, require_live_frame=reference == "live")

            async def prepare() -> ComputerInput:
                live.require_mount(self._environment, admission)
                observation = (
                    await self._resolve_observation(reference, admission=admission) if reference is not None else None
                )
                return self._project(step, observation)

            async def execute(request: ComputerInput) -> Mapping[str, Any]:
                return await self._dispatch_live(live, admission, request, step)

            return await live.gate.run(admission.epoch, prepare, execute)
        except EnvironmentError as error:
            return environment_failure(error)

    async def _dispatch_live(
        self,
        live: LiveDesktopBinding,
        admission: _Admission,
        request: ComputerInput,
        step: ComputerBatchStep,
    ) -> Mapping[str, Any]:
        async def execute(before_dispatch: ComputerDispatchCheck) -> Mapping[str, Any]:
            live.require_mount(self._environment, admission)
            return await self._execute(
                request,
                alias=admission.target.mount,
                expected_execution_id=admission.target.execution_id,
                before_dispatch=before_dispatch,
            )

        result = await live.gate.dispatch(admission.epoch, execute)
        if result.get("effect") == "executed" and live.overlay is not None and live.gate.epoch == admission.epoch:
            if isinstance(step, ComputerClickStep | ComputerMoveStep | ComputerScrollStep):
                await live.overlay.set_cursor(step.point.x, step.point.y, step.kind)
            elif isinstance(step, ComputerDragStep):
                await live.overlay.set_cursor(step.end.x, step.end.y, step.kind)
        return result

    async def computer_batch(
        self,
        observation_id: _ObservationReference,
        steps: Annotated[list[ComputerBatchStep], Field(min_length=1, max_length=8)],
        alias: Annotated[
            str | None, Field(description="Optional alias that must match the observation's mount.")
        ] = None,
    ) -> Any:
        """Prevalidate and run up to eight ordered inputs on one reference. Never replay completed steps."""
        try:
            if not 1 <= len(steps) <= 8:
                raise EnvironmentError("A batch requires one to eight steps.", code="environment_request_invalid")
            live = self._live
            admission = (
                live.admit(self._environment, alias=alias, mutate=True, require_live_frame=observation_id == "live")
                if live is not None
                else None
            )

            async def prepare() -> tuple[tuple[ComputerInput, ...], str | None, str]:
                observation = await self._resolve_observation(observation_id, alias=alias, admission=admission)
                if admission is not None:
                    selected = admission.target.mount
                else:
                    selected = self._observation_aliases.get(observation_id)
                    if alias is not None and alias != selected:
                        raise EnvironmentError("Observation belongs to another mount.", code="environment_stale_mount")
                mount = next((m for m in self._environment.snapshot.mounts if m.name == selected), None)
                if mount is None or mount.descriptor.generation != observation.observed_generation:
                    raise EnvironmentError("Observation belongs to a stale mount.", code="environment_stale_mount")
                requests: list[ComputerInput] = []
                for index, step in enumerate(steps, start=1):
                    try:
                        request = self._project(step, observation)
                    except EnvironmentError as error:
                        error.details["step"] = index
                        raise
                    action = COMPUTER_INPUT_ACTIONS[request.kind]
                    if action not in mount.permission_ceiling.operations:
                        raise EnvironmentError(
                            "Batch step is denied on the selected mount.",
                            code="environment_denied",
                            details={
                                "step": index,
                                "reason": "mount_action_denied",
                                "dispatch_stage": "pre_dispatch",
                                "hint": f"The selected mount does not allow {action.value}. No batch input was sent.",
                            },
                        )
                    self._validate_step(request, index)
                    requests.append(request)
                return tuple(requests), selected, observation.execution_id

            async def execute(prepared: tuple[tuple[ComputerInput, ...], str | None, str]) -> dict[str, Any]:
                requests, selected, execution_id = prepared
                completed = []
                for index, (step, request) in enumerate(zip(steps, requests, strict=True), start=1):
                    try:
                        if live is not None and admission is not None:
                            result = await self._dispatch_live(live, admission, request, step)
                        else:
                            result = await self._execute(request, alias=selected, expected_execution_id=execution_id)
                    except _ControlInterrupted as error:
                        if not completed:
                            raise
                        return {
                            "ok": False,
                            "completed_steps": len(completed),
                            "results": completed,
                            "stopped_before_step": index,
                            "reason": error.details["reason"],
                            "hint": f"Earlier steps took effect; batch interrupted before step {index}. Do not blindly replay completed steps.",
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
                            "hint": "Do not blindly replay completed steps.",
                        }
                    completed.append(result)
                return {"ok": True, "completed_steps": len(completed), "results": completed}

            if live is not None and admission is not None:
                return await live.gate.run(admission.epoch, prepare, execute)
            return await execute(await prepare())
        except EnvironmentError as error:
            return environment_failure(error)

    @staticmethod
    def _validate_step(request: ComputerInput, index: int) -> None:
        def invalid(field: str, hint: str) -> EnvironmentError:
            return EnvironmentError(
                "Invalid computer batch step.",
                code="environment_request_invalid",
                details={"step": index, "dispatch_stage": "pre_dispatch", "field": field, "hint": hint},
            )

        if isinstance(request, ComputerTypeText):
            try:
                size = len(request.text.encode("utf-8"))
            except UnicodeEncodeError:
                size = 0
            if "\0" in request.text or not 1 <= size <= 16384:
                raise invalid("text", "Supply 1 to 16384 UTF-8 bytes without NUL characters.")
        elif isinstance(request, ComputerPressKeys):
            if any(key not in _KEY_NAMES for key in request.keys):
                raise invalid("keys", "Use supported key names from computer_press_keys.")
        else:
            points = (
                (("start", request.start), ("end", request.end))
                if isinstance(request, ComputerDrag)
                else (("point", request.point),)
            )
            for field, point in points:
                if point.x >= request.observation.width or point.y >= request.observation.height:
                    raise invalid(field, "Use coordinates inside the observed screenshot.")
            if isinstance(request, ComputerScroll) and request.unit == "steps":
                for field, delta in (("delta_x", request.delta_x), ("delta_y", request.delta_y)):
                    if abs(delta) > 100:
                        raise invalid(field, "Scroll at most 100 steps per axis.")

    async def _execute(
        self,
        request: ComputerInput,
        *,
        alias: str | None = None,
        expected_execution_id: str | None = None,
        before_dispatch: ComputerDispatchCheck | None = None,
    ) -> Mapping[str, Any]:
        try:
            result = await self._environment.computer.execute(
                request,
                alias=alias,
                expected_execution_id=expected_execution_id,
                before_dispatch=before_dispatch,
            )
            response: dict[str, Any] = {
                "ok": result.receipt.outcome == "succeeded"
                and result.effect == "executed"
                and result.input_cleanup_complete,
                "effect": result.effect,
                "input_cleanup_complete": result.input_cleanup_complete,
                "receipt": result.receipt.model_dump(mode="json"),
            }
            if not response["ok"] and (result.effect != "not_executed" or not result.input_cleanup_complete):
                response["hint"] = (
                    "Input may already have affected the shared desktop. Capture a fresh image and inspect "
                    "the application before another action; do not automatically replay the gesture or switch "
                    "desktops. A new Run or Session does not undo prior input."
                )
                if not result.input_cleanup_complete:
                    response["hint"] += " Input cleanup failed; keys or mouse buttons may remain held."
            return response
        except _ControlInterrupted:
            raise
        except EnvironmentError as error:
            if isinstance(request, ComputerClick | ComputerMove | ComputerDrag | ComputerScroll) and error.code in {
                "environment_stale_mount",
                "environment_selection_invalid",
            }:
                error = EnvironmentError(
                    "The observed desktop is no longer selectable.",
                    code=error.code,
                    retry_hint=error.retry_hint,
                    details={
                        **error.details,
                        "field": "observation_id",
                        "reason": "observation_stale",
                        "hint": (
                            "Check the intended mount in the latest Environment context, then use computer_observe "
                            "with its alias and reassess the GUI. Do not reuse this observation_id or blindly replay "
                            "the input."
                        ),
                    },
                )
            elif (
                isinstance(request, ComputerTypeText)
                and error.code == "environment_denied"
                and error.details.get("reason") == "mount_action_denied"
            ):
                error = EnvironmentError(
                    "Literal text entry is unavailable on the selected mount.",
                    code=error.code,
                    retry_hint=error.retry_hint,
                    details={
                        **error.details,
                        "field": "alias",
                        "dispatch_stage": "pre_dispatch",
                        "hint": (
                            f"{error.details.get('hint', '')} "
                            "No text input was dispatched. computer_type_text being visible does not mean it is "
                            "available on this alias. Do not retry unchanged or automatically switch desktops. "
                            "computer_press_keys sends physical key chords, not literal text. If text entry is "
                            "needed on this desktop, explain the limitation to the user."
                        ),
                    },
                )
            return environment_failure(error)
