"""In-memory Environment provider for static PNGs and recorded native dispatches."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from io import BytesIO
from math import ceil, hypot
from typing import Any, NotRequired, TypedDict
from uuid import uuid4

from a13n_harness.capabilities.overlay import DesktopOverlayEvent
from a13n_harness.environment import EnvironmentMount
from a13n_harness.environment.accessibility import (
    AccessibilityCompleteness,
    AccessibilityDescription,
    AccessibilityFind,
    AccessibilityLimits,
    AccessibilityNode,
    AccessibilityNodeReference,
    AccessibilityRootScope,
    AccessibilityTree,
    NativeBounds,
)
from a13n_harness.environment.accessibility_operations import ProviderAccessibilityOperations
from a13n_harness.environment.computer import (
    COMPUTER_INPUT_ACTIONS,
    ComputerActionResult,
    ComputerClipboard,
    ComputerClipboardWriteResult,
    ComputerDescription,
    ComputerInput,
    ComputerObservation,
    ComputerPoint,
    ComputerRegion,
    ComputerScreenFrame,
    ComputerScreenshot,
    ComputerScreenStream,
    ComputerTarget,
    ComputerZoom,
    ComputerZoomImage,
)
from a13n_harness.environment.execution import EnvironmentConnector, EnvironmentExecution
from a13n_harness.environment.models import (
    EnvironmentAction,
    EnvironmentAvailability,
    EnvironmentDescriptor,
    EnvironmentError,
    EnvironmentOperationFamily,
    EnvironmentOperationReceipt,
    EnvironmentPermissionSet,
)
from a13n_harness.environment.operations import EnvironmentOperations
from PIL import Image

from .tasks import A11Y_DESCRIPTION, A11Y_TARGET, Scene, Step, Task

DISPLAY = "bench-display"
MOUNT = "desktop"
PERMISSIONS = EnvironmentPermissionSet(
    operations=frozenset(
        {
            *COMPUTER_INPUT_ACTIONS.values(),
            EnvironmentAction.COMPUTER_DESCRIBE,
            EnvironmentAction.COMPUTER_OBSERVE,
            EnvironmentAction.COMPUTER_ZOOM,
            EnvironmentAction.COMPUTER_READ_CLIPBOARD,
            EnvironmentAction.COMPUTER_WRITE_CLIPBOARD,
            EnvironmentAction.COMPUTER_A11Y_DESCRIBE,
            EnvironmentAction.COMPUTER_A11Y_ROOTS,
            EnvironmentAction.COMPUTER_A11Y_FIND,
            EnvironmentAction.COMPUTER_A11Y_INSPECT,
        }
    )
)
A11Y_ID = "reconcile-canary"
FILE_NODES = {
    "file-ledger": ("ledger.ts", "Ledger entry point", "ledger-runtime"),
    "file-ledger-test": ("ledger.test.ts", "Primary unit tests", "ledger-unit"),
    "file-ledger-tests": ("ledger.tests.ts", "Archived unit tests", "ledger-archive"),
    "file-ledger-spec": ("ledger.spec.ts", "Quarter-end contract tests", "reconcile-contract"),
    "file-ledger-stage": ("ledger.stage.ts", "Quarter-end reconciliation staging", "reconcile-stage"),
    A11Y_TARGET: ("ledger.shadow.ts", A11Y_DESCRIPTION, A11Y_ID),
}
OVERLAY_TARGETS = {"Batch Retry": "batch-retry", "Search runs": "saas-search"}


class SnapshotDesktop(EnvironmentConnector, EnvironmentExecution, ProviderAccessibilityOperations):
    """Both fixed connector and its only scope; a new instance belongs to each session."""

    provider_key = "benchmark"
    environment_id = "synthetic-desktop"
    state = None
    descriptor = EnvironmentDescriptor(
        generation="fixed-scene",
        working_directory="/",
        operation_families=frozenset({"computer"}),
        permissions=PERMISSIONS,
    )
    availability = EnvironmentAvailability(status="available", ready_families=frozenset({"computer"}))

    def __init__(self, scene: Scene, clipboard: str = "") -> None:
        self.scene = scene
        self.png = scene.image.read_bytes()
        self.clipboard = clipboard
        self.inputs: list[ComputerInput] = []
        self.trace: list[tuple[str, Any]] = []
        self._execution_id = f"exec-{uuid4().hex}"
        self._observations = 0

    @property
    def execution_id(self) -> str:
        return self._execution_id

    @property
    def operations(self) -> EnvironmentOperations:
        # Both facets name describe() differently; accessibility gets an adapter
        # below so the Computer and Accessibility protocols keep native signatures.
        return EnvironmentOperations(computer=ComputerPlane(self), accessibility=self)

    def mount(self) -> EnvironmentMount:
        return EnvironmentMount(source=self, permission_ceiling=PERMISSIONS)

    async def ensure_ready(self) -> EnvironmentConnector:
        return self

    async def open(self) -> EnvironmentExecution:
        return self

    async def check_ready(self, operations: frozenset[EnvironmentOperationFamily]) -> None:
        return None

    async def close(self) -> None:
        pass

    def receipt(self) -> EnvironmentOperationReceipt:
        return EnvironmentOperationReceipt(
            execution_id=self.execution_id,
            observed_generation=self.descriptor.generation,
            operation_id=f"op-{len(self.trace)}",
            stage="completed",
            outcome="succeeded",
        )

    def observe_event(self, event: Any) -> None:
        if isinstance(event.event, DesktopOverlayEvent):
            snap = event.event.payload
            # Cursor snapshots repeat the prior items, so record just explicit updates.
            items = tuple(item.model_dump(mode="json") for item in snap.items)
            previous = next((data for action, data in reversed(self.trace) if action == "overlay_set"), None)
            if items and (items != previous or snap.virtual_cursor is None):
                self.trace.append(("overlay_set", items))

    def ref(self, handle: str) -> AccessibilityNodeReference:
        return AccessibilityNodeReference(
            execution_id=self.execution_id,
            observed_generation=self.descriptor.generation,
            backend="atspi",
            backend_epoch="bench-tree",
            node_handle=handle,
        )

    def nodes(self) -> list[AccessibilityNode]:
        nodes = []
        if self.scene.name == "ide_cyber":
            for target, (name, description, identifier) in FILE_NODES.items():
                x0, y0, x1, y1 = self.scene.targets[target]["pixels"]
                nodes.append(
                    AccessibilityNode(
                        reference=self.ref(target),
                        parent=self.ref("explorer"),
                        native_role="tree item",
                        role="tree_item",
                        name=name,
                        description=description,
                        identifier=identifier,
                        bounds=NativeBounds(
                            frame="atspi_screen", display_id=DISPLAY, x=x0, y=y0, width=x1 - x0, height=y1 - y0
                        ),
                        sampled_at=datetime.now(UTC),
                    )
                )
        return nodes

    @staticmethod
    def tree(nodes: list[AccessibilityNode], limit: int) -> AccessibilityTree:
        return AccessibilityTree(
            backend="atspi",
            sampled_at=datetime.now(UTC),
            nodes=tuple(nodes[:limit]),
            completeness=AccessibilityCompleteness(
                complete=len(nodes) <= limit, reason="node_limit" if len(nodes) > limit else None
            ),
        )

    async def describe(self) -> AccessibilityDescription:
        return AccessibilityDescription(
            backend="atspi",
            backend_epoch="bench-tree",
            ready=True,
            reason="ready",
            desktop_identity=DISPLAY,
            methods=("roots", "find", "inspect"),
            frames=("atspi_screen",),
        )

    async def roots(self, scope: AccessibilityRootScope, *, limits: AccessibilityLimits) -> AccessibilityTree:
        children = tuple(item.reference for item in self.nodes())
        root = AccessibilityNode(
            reference=self.ref("explorer"),
            role="window",
            native_role="frame",
            name="Atlas Workspace",
            child_count=len(children),
            children=children,
            sampled_at=datetime.now(UTC),
        )
        self.trace.append(("accessibility_roots", scope.kind))
        return self.tree([root], limits.max_nodes)

    async def roots_at_point(
        self, observation: ComputerObservation, point: ComputerPoint, *, limits: AccessibilityLimits
    ) -> AccessibilityTree:
        return await self.roots(AccessibilityRootScope(kind="windows"), limits=limits)

    async def inspect(
        self, node: AccessibilityNodeReference, *, limits: AccessibilityLimits, **kwargs: Any
    ) -> AccessibilityTree:
        nodes = self.nodes()
        if node.node_handle != "explorer":
            nodes = [item for item in nodes if item.reference == node]
        return self.tree(nodes, limits.max_nodes)

    async def find(
        self, node: AccessibilityNodeReference, query: AccessibilityFind, *, limits: AccessibilityLimits, **kwargs: Any
    ) -> AccessibilityTree:
        def matches(item: AccessibilityNode) -> bool:
            if query.name is None:
                name_match = True
            elif query.name_match == "exact":
                name_match = item.name == query.name
            else:
                name_match = query.name.casefold() in (item.name or "").casefold()
            return (
                name_match
                and (query.role is None or query.role == item.role)
                and (query.native_role is None or query.native_role == item.native_role)
                and (query.identifier is None or query.identifier == item.identifier)
                and all(item.states.get(key) == value for key, value in query.states.items())
                and (query.operation is None or any(cap.operation == query.operation for cap in item.capabilities))
            )

        nodes = [
            item
            for item in self.nodes()
            if (node.node_handle == "explorer" or node == item.reference) and matches(item)
        ]
        tree = self.tree(nodes, min(limits.max_nodes, limits.max_matches))
        self.trace.append(("accessibility_find", tuple(item.reference.node_handle for item in tree.nodes)))
        return tree

    # These actions are not advertised. Methods satisfy the provider interface;
    # the Environment permission ceiling rejects them before provider dispatch.
    async def read(self, *args: Any, **kwargs: Any) -> Any:
        raise EnvironmentError("Accessibility read is unavailable", code="environment_unsupported")

    range = range_read = execute = read


class ComputerPlane:
    def __init__(self, desktop: SnapshotDesktop):
        self.desktop = desktop

    async def describe(self) -> ComputerDescription:
        scene = self.desktop.scene
        return ComputerDescription(
            targets=(ComputerTarget(target_id=DISPLAY, name=scene.name, width=scene.width, height=scene.height),),
            observe_ready=True,
            input_ready=True,
            scroll_units=("pixels", "steps"),
        )

    async def observe(self, *, target_id: str | None = None, max_dimension: int = 1280) -> ComputerScreenshot:
        if target_id not in (None, DISPLAY):
            raise EnvironmentError(f"Unknown synthetic display {target_id!r}", code="environment_not_found")
        self.desktop._observations += 1
        image, width, height = resize_png(self.desktop.png, max_dimension)
        return ComputerScreenshot(
            ComputerObservation(
                execution_id=self.desktop.execution_id,
                observed_generation=self.desktop.descriptor.generation,
                observation_id=f"image-{self.desktop._observations}",
                target_id=DISPLAY,
                width=width,
                height=height,
                mime_type="image/png",
                captured_at=datetime.now(UTC),
            ),
            image,
        )

    async def zoom(
        self, observation: ComputerObservation, region: ComputerRegion, *, max_dimension: int = 1280
    ) -> ComputerZoom:
        with Image.open(BytesIO(self.desktop.png)) as source:
            # Map a region in a resized observation back to the original fixture.
            x, y = source.width / observation.width, source.height / observation.height
            crop = source.crop(
                (round(region.left * x), round(region.top * y), round(region.right * x), round(region.bottom * y))
            )
            dest = BytesIO()
            crop.save(dest, format="PNG")
        png, width, height = resize_png(dest.getvalue(), max_dimension)
        return ComputerZoom(
            ComputerZoomImage(
                source_observation_id=observation.observation_id,
                target_id=DISPLAY,
                source_width=observation.width,
                source_height=observation.height,
                region=region,
                image_width=width,
                image_height=height,
                mime_type="image/png",
                captured_at=datetime.now(UTC),
            ),
            png,
        )

    async def execute(self, request: ComputerInput) -> ComputerActionResult:
        # Observations can be explicitly resized by the model; score native source pixels.
        if (observation := getattr(request, "observation", None)) is not None:
            scene = self.desktop.scene
            changes = {}
            for field in ("point", "start", "end"):
                if isinstance((point := getattr(request, field, None)), ComputerPoint):
                    changes[field] = ComputerPoint(
                        x=point.x * scene.width // observation.width, y=point.y * scene.height // observation.height
                    )
            request = request.model_copy(update=changes)
        self.desktop.inputs.append(request)
        self.desktop.trace.append((request.kind, request))
        return ComputerActionResult(receipt=self.desktop.receipt(), effect="executed", input_cleanup_complete=True)

    async def read_clipboard(self, *, max_bytes: int = 16384) -> ComputerClipboard:
        value = self.desktop.clipboard
        if len(value.encode()) > max_bytes:
            raise EnvironmentError("Clipboard text exceeds requested max_bytes", code="environment_request_invalid")
        self.desktop.trace.append(("clipboard_read", value))
        return ComputerClipboard(status="text", text=value) if value else ComputerClipboard(status="no_content")

    async def write_clipboard(self, text: str) -> ComputerClipboardWriteResult:
        self.desktop.clipboard = text
        self.desktop.trace.append(("clipboard_write", text))
        return ComputerClipboardWriteResult(receipt=self.desktop.receipt(), effect="executed", cleanup_complete=True)

    @asynccontextmanager
    async def open_screen_stream(
        self, *, target_id: str | None, max_dimension: int, min_interval_ms: int, diff_skip: bool
    ) -> AsyncIterator[ComputerScreenStream]:
        async def frames() -> AsyncIterator[ComputerScreenFrame]:
            # The fixture is delivered once with the typed turn, including on Google.
            # Keep the native desktop scope alive for overlay and control until cancellation.
            for frame in await asyncio.Future[tuple[ComputerScreenFrame, ...]]():
                yield frame

        yield ComputerScreenStream(DISPLAY, frames(), self.desktop.execution_id, self.desktop.descriptor.generation)


def resize_png(png: bytes, max_dimension: int) -> tuple[bytes, int, int]:
    with Image.open(BytesIO(png)) as image:
        if max(image.size) <= max_dimension:
            return png, image.width, image.height
        image.thumbnail((max_dimension, max_dimension))
        output = BytesIO()
        image.save(output, format="PNG")
        return output.getvalue(), image.width, image.height


class StepMismatch(TypedDict):
    reason: str
    distance_px: NotRequired[float]
    diff_fields: NotRequired[list[str]]


class MismatchDetail(StepMismatch):
    step_index: int
    expected_action: str | None
    actual_action: str


def distance_to_target(scene: Scene, target: str, point: ComputerPoint) -> float:
    """Pixel distance to the closest hittable point, without emitting coordinates."""
    left, top, right, bottom = scene.targets[target]["pixels"]
    dx = max(ceil(left) - point.x, point.x - (ceil(right) - 1), 0)
    dy = max(ceil(top) - point.y, point.y - (ceil(bottom) - 1), 0)
    return round(hypot(dx, dy), 2)


def overlay_matches(data: Any, scene: Scene) -> bool:
    if len(data) != 2 or {item["label"] for item in data} != OVERLAY_TARGETS.keys():
        return False
    for item in data:
        if item["kind"] != "box":
            return False
        x, y, width, height = (item[k] for k in ("x", "y", "width", "height"))
        left, top, right, bottom = scene.targets[OVERLAY_TARGETS[item["label"]]]["normalized_1000"]
        if any(abs(a - b) > 12 for a, b in zip((x, y, x + width, y + height), (left, top, right, bottom), strict=True)):
            return False
    return True


def step_mismatch(step: Step, data: Any, scene: Scene, task: Task) -> StepMismatch | None:
    if step.action == "clipboard_read":
        return None if data == task.clipboard else {"reason": "args_mismatch", "diff_fields": ["text"]}
    if step.action == "accessibility_find":
        return None if A11Y_TARGET in data else {"reason": "args_mismatch", "diff_fields": ["nodes"]}
    if step.action == "overlay_set":
        return None if overlay_matches(data, scene) else {"reason": "overlay_mismatch"}
    if step.action == "accessibility_roots":
        return None
    if step.target is not None:
        start = data.start if step.action == "drag" else data.point
        if not scene.hit(step.target, start):
            return {"reason": "point_miss", "distance_px": distance_to_target(scene, step.target, start)}
    if step.destination is not None and not scene.hit(step.destination, data.end):
        return {"reason": "end_point_miss", "distance_px": distance_to_target(scene, step.destination, data.end)}
    fields = sorted(
        key
        for key, value in step.args.items()
        if getattr(data, key) != value and (key != "keys" or list(data.keys) != value)
    )
    return {"reason": "args_mismatch", "diff_fields": fields} if fields else None


def score(task: Task, desktop: SnapshotDesktop) -> tuple[str, MismatchDetail | None]:
    """Return the dispatch grade and sanitized detail for irreversible mismatches."""
    required = {step.action for step in task.steps}
    actual = [
        (action, value)
        for action, value in desktop.trace
        if action in required or action not in {"clipboard_read", "accessibility_roots", "accessibility_find"}
    ]
    extra = len(actual) > len(task.steps)
    for index, (action, value) in enumerate(actual):
        step = task.steps[index] if index < len(task.steps) else None
        if step is None or action != step.action:
            return "order_or_extra_action", {
                "step_index": index + 1,
                "expected_action": step.action if step else None,
                "actual_action": action,
                "reason": "order_or_extra",
            }
        if not extra and (detail := step_mismatch(step, value, desktop.scene, task)) is not None:
            return "dispatch_mismatch", {
                "step_index": index + 1,
                "expected_action": step.action,
                "actual_action": action,
                **detail,
            }
    return ("hit" if len(actual) == len(task.steps) else "incomplete"), None
