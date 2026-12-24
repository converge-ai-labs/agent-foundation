"""Run-local desktop annotations, rendered by the Host application."""

from __future__ import annotations

from dataclasses import dataclass
from time import monotonic
from typing import TYPE_CHECKING, Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field
from pydantic_ai import RunContext
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.messages import CapabilityEvent
from pydantic_ai.toolsets import FunctionToolset

from a13n_harness.context import AgentContext
from a13n_harness.errors import DefinitionError
from a13n_harness.tools.metadata import HarnessTool, HarnessToolMetadata, ToolOutputPolicy

if TYPE_CHECKING:
    from a13n_harness.toolsets.codeact import CodeActToolPolicy

OVERLAY_CAPABILITY_ID = "a13n.overlay"
type _Coordinate = Annotated[int, Field(strict=True, ge=0, le=1000)]
type _ItemID = Annotated[str, Field(min_length=1, max_length=64)]
type _Label = Annotated[str, Field(max_length=120)]


class _Item(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    id: _ItemID
    label: _Label | None = None
    tone: Literal["accent", "info", "warning", "success"] = "accent"


class _Point(_Item):
    kind: Literal["point"]
    x: _Coordinate
    y: _Coordinate


class _LabelItem(_Item):
    kind: Literal["label"]
    x: _Coordinate
    y: _Coordinate
    text: _Label


class _Box(_Item):
    kind: Literal["box"]
    x: _Coordinate
    y: _Coordinate
    width: _Coordinate
    height: _Coordinate


class _Ellipse(_Item):
    kind: Literal["ellipse"]
    x: _Coordinate
    y: _Coordinate
    width: _Coordinate
    height: _Coordinate


class _Arrow(_Item):
    kind: Literal["arrow"]
    x1: _Coordinate
    y1: _Coordinate
    x2: _Coordinate
    y2: _Coordinate


type OverlayItem = Annotated[_Box | _Ellipse | _Arrow | _Point | _LabelItem, Field(discriminator="kind")]


@dataclass(frozen=True, slots=True)
class OverlayTarget:
    mount: str | None
    target_id: str | None
    share_epoch: int


@dataclass(frozen=True, slots=True)
class _Cursor:
    x: int
    y: int
    action: str


@dataclass(frozen=True, slots=True)
class _Snapshot:
    revision: int
    target: OverlayTarget | None
    items: tuple[OverlayItem, ...]
    virtual_cursor: _Cursor | None
    ttl_ms: int | None


@dataclass(kw_only=True)
class DesktopOverlayEvent(CapabilityEvent, namespace="a13n.desktop", name="overlay"):
    source: Literal["a13n.overlay"] = OVERLAY_CAPABILITY_ID
    payload: _Snapshot


@dataclass(init=False)
class OverlayCapability(AbstractCapability[AgentContext]):
    """Offer an application annotation tool without acquiring desktop access."""

    id = OVERLAY_CAPABILITY_ID

    def __init__(self, default_target: OverlayTarget | None = None) -> None:
        self._default_target = default_target

    async def for_run(self, ctx: RunContext[AgentContext]) -> AbstractCapability[AgentContext]:
        existing = ctx.deps._run_capability(OVERLAY_CAPABILITY_ID)
        if existing is not None:
            if not isinstance(existing, _OverlayRunCapability):
                raise DefinitionError("Overlay has an incompatible run replacement.", code="capability_type_mismatch")
            return existing
        active = _OverlayRunCapability(ctx.deps, target=self._default_target)
        ctx.deps._record_run_capability(OVERLAY_CAPABILITY_ID, active)
        return active


class _OverlayToolset(FunctionToolset[AgentContext]):
    @property
    def codeact_policy(self) -> CodeActToolPolicy:
        from a13n_harness.toolsets.codeact import CodeActToolPolicy

        return CodeActToolPolicy(default=True)


@dataclass(init=False)
class _OverlayRunCapability(OverlayCapability):
    def __init__(self, context: AgentContext, *, target: OverlayTarget | None = None) -> None:
        self._context = context
        self.updates_paused = False
        self._items: dict[str, OverlayItem] = {}
        self._target = target
        self._cursor: _Cursor | None = None
        self._revision = 0
        self._expires_at: float | None = None

    def get_toolset(self) -> FunctionToolset[AgentContext]:
        return _OverlayToolset(
            tools=[
                HarnessTool(
                    self.overlay_set,
                    harness_metadata=HarnessToolMetadata(
                        tool_id="a13n.overlay.set",
                        output_policy=ToolOutputPolicy(max_inline_bytes=512, max_output_bytes=512),
                    ),
                )
            ],
            id=OVERLAY_CAPABILITY_ID,
        )

    async def _publish(self, ttl_ms: int | None) -> _Snapshot:
        self._revision += 1
        self._expires_at = None if ttl_ms is None else monotonic() + ttl_ms / 1000
        snapshot = _Snapshot(self._revision, self._target, tuple(self._items.values()), self._cursor, ttl_ms)
        await self._context.events.emit(DesktopOverlayEvent(capability_id=self.id, payload=snapshot))
        return snapshot

    def _expire(self) -> None:
        if self._expires_at is not None and monotonic() >= self._expires_at:
            self._items.clear()
            self._cursor = None

    async def overlay_set(
        self,
        upsert: Annotated[list[OverlayItem] | None, Field(max_length=16)] = None,
        remove: Annotated[list[_ItemID] | None, Field(max_length=16)] = None,
        clear: bool = False,
        ttl_ms: Annotated[int | None, Field(ge=0)] = 3000,
    ) -> dict[str, int | bool | str]:
        """Draw, replace or remove application-rendered desktop annotations in normalized 0-1000 coordinates."""
        live = self._context._live_desktop if isinstance(self._context, AgentContext) else None
        if live is not None and not live.tool_entry_current():
            return {"ok": False, "message": "Desktop control was interrupted."}
        if self.updates_paused:
            return {"ok": False, "message": "Desktop annotations are paused."}
        self._expire()
        items = {} if clear else self._items.copy()
        for item_id in remove or ():
            items.pop(item_id, None)
        items.update((item.id, item) for item in upsert or ())
        if len(items) > 16:
            return {"ok": False, "message": "The overlay can contain at most 16 items."}
        self._items = items
        if clear:
            self._cursor = None
        snapshot = await self._publish(ttl_ms)
        return {"ok": True, "revision": snapshot.revision, "count": len(snapshot.items)}

    async def set_target(self, target: OverlayTarget | None) -> None:
        if self._target != target:
            self._target = target
            await self.clear()

    async def set_cursor(self, x: int, y: int, action: str) -> None:
        if self.updates_paused:
            return
        self._expire()
        self._cursor = _Cursor(x, y, action)
        await self._publish(3000)

    async def clear(self) -> None:
        self._items.clear()
        self._cursor = None
        await self._publish(None)
