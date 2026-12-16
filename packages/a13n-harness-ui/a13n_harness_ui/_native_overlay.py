"""Isolated AppKit overlay and local input safety monitor; no event text is retained."""

from __future__ import annotations

import math
import queue
import sys
import threading
from dataclasses import dataclass
from time import monotonic
from typing import Any, Literal, cast

from a13n_harness_ui.browser_macos import session_available
from a13n_harness_ui.native_overlay import pack_message, read_message


@dataclass
class InputGate:
    synthetic_tag: int
    last_synthetic_at: float = -1.0
    last_synthetic: tuple[int, tuple[int, ...]] | None = None
    last_escape_at: float | None = None

    def event(
        self,
        *,
        tag: int,
        source_pid: int,
        signature: tuple[int, ...],
        now: float,
        control: bool,
        escape: bool = False,
        repeat: bool = False,
    ) -> Literal["yield", "stop"] | None:
        # An untagged accessibility echo may repeat the same signature from the same
        # sender. Never suppress physical events simply because they are near a synthetic event.
        if self.synthetic_tag and tag == self.synthetic_tag:
            self.last_synthetic_at = now
            self.last_synthetic = (source_pid, signature)
            return None
        if source_pid > 0 and self.last_synthetic == (source_pid, signature) and now - self.last_synthetic_at <= 0.180:
            return None
        if escape:
            if repeat:
                return None
            if self.last_escape_at is not None and now - self.last_escape_at <= 0.450:
                self.last_escape_at = None
                return "stop"
            self.last_escape_at = now
            return None
        return "yield" if control else None


def main() -> None:
    import AppKit  # ty: ignore[import-not-found]
    import Foundation  # ty: ignore[import-not-found]
    import Quartz  # ty: ignore[import-not-found]

    cocoa, foundation, quartz = cast(Any, AppKit), cast(Any, Foundation), cast(Any, Quartz)
    if not session_available() or not quartz.CGPreflightListenEventAccess():
        return
    try:
        start = read_message(sys.stdin.buffer)
        tag = start.get("synthetic_event_tag")
        if start.get("type") != "start" or type(tag) is not int or not 0 < tag < 2**63:
            return
    except (EOFError, OSError, ValueError):
        return
    gate = InputGate(tag)
    incoming: queue.Queue[dict[str, Any] | None] = queue.Queue(maxsize=8)
    state: dict[str, Any] = {"mode": "guide", "overlay": None}
    expiry: float | None = None
    colors = {
        "accent": (0.65, 0.55, 1.0),
        "info": (0.30, 0.76, 1.0),
        "success": (0.27, 0.86, 0.66),
        "warning": (1.0, 0.75, 0.27),
    }

    def send(message: dict[str, Any]) -> None:
        sys.stdout.buffer.write(pack_message(message))
        sys.stdout.buffer.flush()

    def reader() -> None:
        try:
            while True:
                incoming.put(read_message(sys.stdin.buffer))
        except (EOFError, OSError, ValueError):
            incoming.put(None)

    def color(tone: str, alpha: float = 1.0) -> Any:
        return cocoa.NSColor.colorWithSRGBRed_green_blue_alpha_(*colors.get(tone, colors["accent"]), alpha)

    def line(*points: tuple[float, float]) -> None:
        path = cocoa.NSBezierPath.bezierPath()
        path.setLineWidth_(2.5)
        path.moveToPoint_(points[0])
        for point in points[1:]:
            path.lineToPoint_(point)
        path.stroke()

    def pill(text: str, x: float, y: float, width: float, height: float, *, trailing: bool = False) -> None:
        attrs = {
            cocoa.NSFontAttributeName: cocoa.NSFont.systemFontOfSize_weight_(12, cocoa.NSFontWeightMedium),
            cocoa.NSForegroundColorAttributeName: cocoa.NSColor.whiteColor(),
        }
        value = foundation.NSAttributedString.alloc().initWithString_attributes_(text, attrs)
        size = value.size()
        x = min(max(0, x - (size.width + 14 if trailing else 0)), max(0, width - size.width - 14))
        y = min(max(0, y), max(0, height - 22))
        cocoa.NSColor.colorWithWhite_alpha_(0.07, 0.92).setFill()
        cocoa.NSBezierPath.bezierPathWithRoundedRect_xRadius_yRadius_(((x, y), (size.width + 14, 22)), 6, 6).fill()
        value.drawAtPoint_((x + 7, y + 3))

    class OverlayView(cocoa.NSView):
        def isFlipped(self) -> bool:
            return True

        def drawRect_(self, _rect: Any) -> None:
            width, height = self.bounds().size

            def point(x: int, y: int) -> tuple[float, float]:
                return x * width / 1000, y * height / 1000

            snapshot = state.get("overlay")
            if snapshot and (expiry is None or monotonic() < expiry):
                for item in snapshot["items"]:
                    tone = item["tone"]
                    color(tone).setStroke()
                    color(tone).setFill()
                    kind = item["kind"]
                    if kind == "arrow":
                        start_point = point(item["x1"], item["y1"])
                        x, y = end = point(item["x2"], item["y2"])
                        angle = math.atan2(y - start_point[1], x - start_point[0])
                        line(start_point, end)
                        for offset in (-0.55, 0.55):
                            line(end, (x - 11 * math.cos(angle + offset), y - 11 * math.sin(angle + offset)))
                    else:
                        x, y = point(item["x"], item["y"])
                        if kind in ("box", "ellipse"):
                            rect = ((x, y), point(item["width"], item["height"]))
                            path = (
                                cocoa.NSBezierPath.bezierPathWithRect_(rect)
                                if kind == "box"
                                else cocoa.NSBezierPath.bezierPathWithOvalInRect_(rect)
                            )
                            color(tone, 0.15).setFill()
                            path.fill()
                            path.setLineWidth_(2.5)
                            path.stroke()
                        elif kind == "point":
                            cocoa.NSBezierPath.bezierPathWithOvalInRect_(((x - 4, y - 4), (8, 8))).fill()
                        label = item.get("text") or item.get("label")
                        if label:
                            pill(label, x + 8, y + 8, width, height)
                if cursor := snapshot.get("virtual_cursor"):
                    x, y = point(cursor["x"], cursor["y"])
                    color("accent").setStroke()
                    line((x, y + 14), (x, y), (x + 11, y + 8))
                    pill(cursor["action"], x + 10, y + 10, width, height)
            label = "Yielded" if state.get("yielded") else "Control" if state["mode"] == "control" else "Guide"
            pill(f"{label} · Esc×2 Stop", width - 12, 12, width, height, trailing=True)  # noqa: RUF001

    app = cocoa.NSApplication.sharedApplication()
    app.setActivationPolicy_(cocoa.NSApplicationActivationPolicyAccessory)
    panel = cocoa.NSPanel.alloc().initWithContentRect_styleMask_backing_defer_(
        ((0, 0), (1, 1)),
        cocoa.NSWindowStyleMaskBorderless | cocoa.NSWindowStyleMaskNonactivatingPanel,
        cocoa.NSBackingStoreBuffered,
        False,
    )
    panel.setOpaque_(False)
    panel.setBackgroundColor_(cocoa.NSColor.clearColor())
    panel.setHasShadow_(False)
    panel.setIgnoresMouseEvents_(True)
    panel.setHidesOnDeactivate_(False)
    panel.setLevel_(quartz.CGWindowLevelForKey(quartz.kCGOverlayWindowLevelKey))
    panel.setSharingType_(cocoa.NSWindowSharingNone)
    panel.setCollectionBehavior_(
        cocoa.NSWindowCollectionBehaviorCanJoinAllSpaces | cocoa.NSWindowCollectionBehaviorFullScreenAuxiliary
    )
    view = OverlayView.alloc().init()
    panel.setContentView_(view)

    def on_input(event: Any) -> None:
        event_type = event.type()
        cg_event = event.CGEvent()
        if cg_event is None:
            return
        key = event_type == cocoa.NSEventTypeKeyDown
        key_code = event.keyCode() if key else -1
        location = quartz.CGEventGetLocation(cg_event)
        action = gate.event(
            tag=quartz.CGEventGetIntegerValueField(cg_event, quartz.kCGEventSourceUserData),
            source_pid=quartz.CGEventGetIntegerValueField(cg_event, quartz.kCGEventSourceUnixProcessID),
            signature=(event_type, key_code) if key else (event_type, round(location.x), round(location.y)),
            now=event.timestamp(),
            control=state["mode"] == "control",
            escape=key_code == 53,
            repeat=bool(event.isARepeat()) if key else False,
        )
        if action == "yield":
            state.update(mode="guide", yielded=True, overlay=None)
            view.setNeedsDisplay_(True)
            send({"type": "yield", "reason": "physical_input"})
        elif action == "stop":
            panel.orderOut_(None)
            send({"type": "stop", "reason": "escape_double_tap"})
            app.terminate_(None)

    mask = (
        cocoa.NSEventMaskKeyDown
        | cocoa.NSEventMaskLeftMouseDown
        | cocoa.NSEventMaskRightMouseDown
        | cocoa.NSEventMaskOtherMouseDown
        | cocoa.NSEventMaskLeftMouseDragged
        | cocoa.NSEventMaskRightMouseDragged
        | cocoa.NSEventMaskOtherMouseDragged
        | cocoa.NSEventMaskScrollWheel
    )
    monitor = cocoa.NSEvent.addGlobalMonitorForEventsMatchingMask_handler_(mask, on_input)
    if monitor is None:
        return
    next_session_check = 0.0

    def tick(_timer: Any) -> None:
        nonlocal expiry, next_session_check
        now = monotonic()
        if now >= next_session_check:
            next_session_check = now + 0.5
            if not session_available():
                app.terminate_(None)
                return
        changed = False
        while True:
            try:
                message = incoming.get_nowait()
            except queue.Empty:
                break
            if message is None:
                app.terminate_(None)
                return
            if message.get("type") != "update":
                continue
            target_id = message.get("target_id")
            screen = (
                cocoa.NSScreen.mainScreen()
                if target_id is None
                else next(
                    (
                        candidate
                        for candidate in cocoa.NSScreen.screens()
                        if f"display-{candidate.deviceDescription().get('NSScreenNumber')}" == target_id
                    ),
                    None,
                )
            )
            if screen is None:
                panel.orderOut_(None)
            else:
                panel.setFrame_display_(screen.frame(), False)
                panel.orderFrontRegardless()
            snapshot = message.get("overlay")
            if snapshot != state.get("overlay"):
                ttl = snapshot.get("ttl_ms") if snapshot else None
                expiry = now + ttl / 1000 if ttl is not None else None
            state.update(message)
            changed = True
        if expiry is not None and 0 <= expiry <= now:
            # Keep the revision in state so a mode/status update cannot renew it.
            expiry = -1.0
            changed = True
        if changed:
            view.setNeedsDisplay_(True)

    threading.Thread(target=reader, daemon=True).start()
    timer = foundation.NSTimer.scheduledTimerWithTimeInterval_repeats_block_(0.03, True, tick)
    send({"type": "ready"})
    try:
        app.run()
    finally:
        timer.invalidate()
        cocoa.NSEvent.removeMonitor_(monitor)
        panel.orderOut_(None)


if __name__ == "__main__":
    main()
