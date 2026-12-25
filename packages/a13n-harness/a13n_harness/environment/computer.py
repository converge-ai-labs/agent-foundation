"""Provider-neutral shared desktop observations and bounded input gestures."""

from __future__ import annotations

import secrets
from collections.abc import AsyncIterator, Callable
from contextlib import AbstractAsyncContextManager
from dataclasses import dataclass, field
from datetime import datetime
from string import ascii_lowercase, digits
from typing import TYPE_CHECKING, Annotated, Literal, Protocol, runtime_checkable

from pydantic import BaseModel, ConfigDict, Field

from a13n_harness.environment.models import EnvironmentAction, EnvironmentError, EnvironmentOperationReceipt

if TYPE_CHECKING:
    from a13n_harness.environment.accessibility import (
        AccessibilityContent,
        AccessibilityDescription,
        AccessibilityRangeResult,
        AccessibilityTree,
    )
    from a13n_harness.environment.accessibility_mutations import AccessibilityMutationResult


class ComputerTarget(BaseModel):
    model_config = ConfigDict(frozen=True)
    target_id: str
    name: str
    width: int = Field(ge=1)
    height: int = Field(ge=1)


class ComputerDescription(BaseModel):
    model_config = ConfigDict(frozen=True)
    targets: tuple[ComputerTarget, ...]
    observe_ready: bool
    input_ready: bool
    scroll_units: tuple[Literal["pixels", "steps"], ...] = ("pixels",)


class ComputerObservation(BaseModel):
    """Geometry reference pinned to one execution incarnation, not a freshness claim."""

    model_config = ConfigDict(frozen=True)
    execution_id: str
    observed_generation: str
    observation_id: str
    target_id: str
    width: int = Field(ge=1)
    height: int = Field(ge=1)
    mime_type: Literal["image/jpeg", "image/png"]
    captured_at: datetime


@dataclass(frozen=True, slots=True)
class ComputerScreenshot:
    observation: ComputerObservation
    data: bytes
    # Identify this capture through native model content, independently of identical pixels.
    image_identifier: str = field(default_factory=lambda: f"screen-{secrets.token_hex(12)}")


class ComputerRegion(BaseModel):
    """Half-open rectangle edges in the source observation's coordinate frame."""

    model_config = ConfigDict(frozen=True, extra="forbid")
    left: int = Field(ge=0)
    top: int = Field(ge=0)
    right: int = Field(ge=0)
    bottom: int = Field(ge=0)

    def validate_bounds(self, width: int, height: int) -> None:
        if not (self.left < self.right <= width and self.top < self.bottom <= height):
            raise EnvironmentError("Region is outside the observation or empty.", code="environment_request_invalid")


class ComputerZoomImage(BaseModel):
    """Image metadata only; this does not establish a pointer-coordinate reference."""

    model_config = ConfigDict(frozen=True)
    source_observation_id: str
    target_id: str
    source_width: int = Field(ge=1)
    source_height: int = Field(ge=1)
    region: ComputerRegion
    image_width: int = Field(ge=1)
    image_height: int = Field(ge=1)
    mime_type: Literal["image/jpeg", "image/png"]
    captured_at: datetime


@dataclass(frozen=True, slots=True)
class ComputerZoom:
    image: ComputerZoomImage
    data: bytes


class ComputerPoint(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    x: int = Field(ge=0)
    y: int = Field(ge=0)


type ComputerDispatchCheck = Callable[[], None]


type ComputerButton = Literal["left", "right", "middle"]


class ComputerClickStep(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    kind: Literal["click"]
    point: ComputerPoint
    button: ComputerButton = "left"
    count: int = Field(default=1, ge=1, le=2)


class ComputerClick(ComputerClickStep, extra="ignore"):
    kind: Literal["click"] = "click"
    observation: ComputerObservation


class ComputerMoveStep(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    kind: Literal["move"]
    point: ComputerPoint


class ComputerMove(ComputerMoveStep, extra="ignore"):
    kind: Literal["move"] = "move"
    observation: ComputerObservation


class ComputerDragStep(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    kind: Literal["drag"]
    start: ComputerPoint
    end: ComputerPoint
    button: ComputerButton = "left"
    duration_ms: int = Field(default=500, ge=100, le=3000)


class ComputerDrag(ComputerDragStep, extra="ignore"):
    kind: Literal["drag"] = "drag"
    observation: ComputerObservation


class ComputerScrollStep(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    kind: Literal["scroll"]
    point: ComputerPoint
    delta_x: int = Field(default=0, ge=-10000, le=10000)
    delta_y: int = Field(default=0, ge=-10000, le=10000)
    unit: Literal["pixels", "steps"] = "pixels"


class ComputerScroll(ComputerScrollStep, extra="ignore"):
    kind: Literal["scroll"] = "scroll"
    observation: ComputerObservation


class ComputerTypeTextStep(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    kind: Literal["type_text"]
    text: str = Field(min_length=1, max_length=16384)


class ComputerTypeText(ComputerTypeTextStep, extra="ignore"):
    kind: Literal["type_text"] = "type_text"


_KEY_PUNCTUATION = "=-[]';\\,/.`"
_SPECIAL_KEYS = "meta control alt shift enter tab escape space backspace delete left right up down home end page_up page_down".split()
_FUNCTION_KEYS = tuple(f"f{i}" for i in range(1, 13))

COMPUTER_KEY_NAMES = frozenset(ascii_lowercase + digits + _KEY_PUNCTUATION).union(_SPECIAL_KEYS, _FUNCTION_KEYS)
COMPUTER_KEY_NAMES_DESCRIPTION = (
    f"Use canonical lowercase key names: letters a-z, digits 0-9, punctuation ({_KEY_PUNCTUATION}), "
    f"{', '.join(_SPECIAL_KEYS)}, and {_FUNCTION_KEYS[0]} through {_FUNCTION_KEYS[-1]}. "
    "Use meta for Command/Super and alt for Option/Alt."
)


class ComputerPressKeysStep(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")
    kind: Literal["press_keys"]
    keys: tuple[str, ...] = Field(min_length=1, max_length=8, description=COMPUTER_KEY_NAMES_DESCRIPTION)


class ComputerPressKeys(ComputerPressKeysStep, extra="ignore"):
    kind: Literal["press_keys"] = "press_keys"


type ComputerBatchStep = Annotated[
    ComputerClickStep
    | ComputerMoveStep
    | ComputerDragStep
    | ComputerScrollStep
    | ComputerTypeTextStep
    | ComputerPressKeysStep,
    Field(discriminator="kind"),
]


type ComputerInput = ComputerClick | ComputerMove | ComputerDrag | ComputerScroll | ComputerTypeText | ComputerPressKeys

COMPUTER_INPUT_ACTIONS = {
    "click": EnvironmentAction.COMPUTER_CLICK,
    "move": EnvironmentAction.COMPUTER_MOVE,
    "drag": EnvironmentAction.COMPUTER_DRAG,
    "scroll": EnvironmentAction.COMPUTER_SCROLL,
    "type_text": EnvironmentAction.COMPUTER_TYPE_TEXT,
    "press_keys": EnvironmentAction.COMPUTER_PRESS_KEYS,
}


@dataclass(frozen=True, slots=True)
class ComputerActionResult:
    receipt: EnvironmentOperationReceipt
    effect: Literal["not_executed", "executed", "partial", "unknown"]
    input_cleanup_complete: bool


class ComputerClipboard(BaseModel):
    model_config = ConfigDict(frozen=True)
    status: Literal["text", "no_content", "no_text"]
    text: str | None = None


@dataclass(frozen=True, slots=True)
class ComputerClipboardWriteResult:
    receipt: EnvironmentOperationReceipt
    effect: Literal["not_executed", "executed", "partial", "unknown"]
    cleanup_complete: bool


@dataclass(slots=True)
class ComputerCall:
    """A Computer request and validated result shared with the Host's admission scope."""

    action: EnvironmentAction
    observation: ComputerObservation | None = None
    result: (
        ComputerActionResult
        | ComputerClipboardWriteResult
        | ComputerScreenshot
        | ComputerDescription
        | ComputerClipboard
        | ComputerZoom
        | AccessibilityDescription
        | AccessibilityTree
        | AccessibilityContent
        | AccessibilityRangeResult
        | AccessibilityMutationResult
        | None
    ) = None


class ProviderComputerOperations(Protocol):
    async def read_clipboard(self, *, max_bytes: int = 16384) -> ComputerClipboard: ...

    async def write_clipboard(self, text: str) -> ComputerClipboardWriteResult: ...

    async def describe(self) -> ComputerDescription: ...

    async def observe(self, *, target_id: str | None = None, max_dimension: int = 1280) -> ComputerScreenshot: ...

    async def zoom(
        self, observation: ComputerObservation, region: ComputerRegion, *, max_dimension: int = 1280
    ) -> ComputerZoom: ...

    async def execute(self, request: ComputerInput) -> ComputerActionResult: ...


@dataclass(frozen=True, slots=True)
class ComputerScreenFrame:
    sequence: int
    captured_at_ms: int
    width: int
    height: int
    jpeg: bytes


@dataclass(frozen=True, slots=True)
class ComputerScreenStream:
    target_id: str
    frames: AsyncIterator[ComputerScreenFrame]
    execution_id: str
    generation: str

    def __aiter__(self) -> AsyncIterator[ComputerScreenFrame]:
        return self.frames


@runtime_checkable
class ProviderComputerScreenOperations(Protocol):
    """Optional computer data plane, using the existing observe permission."""

    def open_screen_stream(
        self,
        *,
        target_id: str | None = None,
        max_dimension: int = 1280,
        min_interval_ms: int = 1000,
        diff_skip: bool = True,
    ) -> AbstractAsyncContextManager[ComputerScreenStream]: ...
