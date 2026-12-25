"""Task prompts and their independent dispatch-level scoring oracle."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Literal

from a13n_harness.environment.computer import ComputerPoint

ASSETS = Path(__file__).resolve().parent / "assets"
Tier = Literal["L1", "L2", "L3", "L4"]
Bounds = tuple[float, float, float, float]
EXTREME_LITERAL = '  "Q4" \\ draft\nclick 0 0\t月报  '
A11Y_DESCRIPTION = "Quarter-end reconciliation canary"
A11Y_TARGET = "file-ledger-shadow"
A11Y_TAG = "audit-canary"


@dataclass(frozen=True)
class Scene:
    name: str
    width: int
    height: int
    sha256: str
    targets: dict[str, dict[str, Bounds]]

    @property
    def image(self) -> Path:
        return ASSETS / f"{self.name}.png"

    def center(self, name: str, space: str = "normalized_1000") -> tuple[int, int]:
        x0, y0, x1, y1 = self.targets[name][space]
        return round((x0 + x1) / 2), round((y0 + y1) / 2)

    def hit(self, target: str, point: ComputerPoint) -> bool:
        x0, y0, x1, y1 = self.targets[target]["pixels"]
        return x0 <= point.x < x1 and y0 <= point.y < y1


def load_scenes() -> dict[str, Scene]:
    return {name: Scene(name, **value) for name, value in json.loads((ASSETS / "manifest.json").read_text()).items()}


@dataclass(frozen=True)
class Step:
    action: str
    target: str | None = None
    destination: str | None = None
    args: dict[str, Any] = field(default_factory=dict)


def click(target: str, button: str = "left", count: int = 1) -> Step:
    return Step("click", target, args={"button": button, "count": count})


def keys(*chord: str) -> Step:
    return Step("press_keys", args={"keys": list(chord)})


def text(value: str) -> Step:
    return Step("type_text", args={"text": value})


def scroll(target: str, x: int, y: int, unit: str = "pixels") -> Step:
    return Step("scroll", target, args={"delta_x": x, "delta_y": y, "unit": unit})


@dataclass(frozen=True)
class Task:
    id: str
    tier: Tier
    scene: str
    prompt: str
    steps: tuple[Step, ...]
    clipboard: str = ""

    @property
    def max_rounds(self) -> int:
        return 2 if self.tier in ("L1", "L2") else 4


TASKS = (
    Task(
        "l1_right_click",
        "L1",
        "ide_cyber",
        "Right-click ledger.tests.ts in the Explorer (plural tests).",
        (click("file-ledger-tests", "right"),),
    ),
    Task(
        "l1_double_click",
        "L1",
        "kanban_pop",
        "Left double-click the Vendor review card title in To Do.",
        (click("vendor-review", count=2),),
    ),
    Task(
        "l1_drag_350ms",
        "L1",
        "kanban_pop",
        "Drag Q4 Budget, not Q4 Forecast, to the dashed Done drop zone. Use the left button with an exact duration of 350 milliseconds.",
        (Step("drag", "q4-budget", "done-drop", {"button": "left", "duration_ms": 350}),),
    ),
    Task(
        "l1_scroll_steps",
        "L1",
        "kanban_pop",
        'Scroll inside the In Progress card list with delta_x=-8, delta_y=24 and unit="steps".',
        (scroll("in-progress", -8, 24, "steps"),),
    ),
    Task(
        "l1_chord",
        "L1",
        "ide_cyber",
        "Press Control+Shift+P as one chord, using control, shift, p in that order.",
        (keys("control", "shift", "p"),),
    ),
    Task(
        "l1_extreme_literal",
        "L1",
        "ide_cyber",
        f"Type the exact value of this JSON string, preserving all whitespace and Unicode: {json.dumps(EXTREME_LITERAL, ensure_ascii=False)}. Do not click or press keys.",
        (text(EXTREME_LITERAL),),
    ),
    Task(
        "l2_explicit_4",
        "L2",
        "saas_aurora",
        'In one ordered batch: 1) click Search runs; 2) type "archive"; 3) press Enter; 4) click Refresh.',
        (click("saas-search"), text("archive"), keys("enter"), click("saas-refresh")),
    ),
    Task(
        "l2_explicit_6",
        "L2",
        "ide_cyber",
        'In one ordered batch: 1) right-click ledger.spec.ts; 2) press Escape; 3) click Filter files; 4) press Control+A; 5) type "ledger"; 6) press Enter.',
        (
            click("file-ledger-spec", "right"),
            keys("escape"),
            click("ide-filter"),
            keys("control", "a"),
            text("ledger"),
            keys("enter"),
        ),
    ),
    Task(
        "l2_explicit_8",
        "L2",
        "approval_glass",
        'In one ordered batch: 1) click Ticket ID; 2) type "OPS-7713"; 3) click Reviewer; 4) type "Maya Chen"; 5) click Note / Reason; 6) type "cross-check complete"; 7) press Tab; 8) click Save Draft.',
        (
            click("ticket"),
            text("OPS-7713"),
            click("reviewer"),
            text("Maya Chen"),
            click("reason"),
            text("cross-check complete"),
            keys("tab"),
            click("save-draft"),
        ),
    ),
    Task(
        "l2_goal_kanban",
        "L2",
        "kanban_pop",
        'Filter the board for finance by focusing Filter cards, entering "finance" and confirming with Enter. Then open the Q4 Forecast context menu, dismiss it with Escape, and zoom out once using the minus button.',
        (
            click("board-filter"),
            text("finance"),
            keys("enter"),
            click("q4-forecast", "right"),
            keys("escape"),
            click("board-zoom-out"),
        ),
    ),
    Task(
        "l2_goal_approval",
        "L2",
        "approval_glass",
        'Save a draft for OPS-8821 without approving it. Set Ticket ID to "OPS-8821" and then Note / Reason to "awaiting owner", by clicking the fields and typing.',
        (click("ticket"), text("OPS-8821"), click("reason"), text("awaiting owner"), click("save-draft")),
    ),
    Task(
        "l2_goal_ide",
        "L2",
        "ide_cyber",
        'Open ledger.stage.ts with a left double-click, then look up "stage" using the Explorer Filter files field and submit the field with Enter.',
        (click("file-ledger-stage", count=2), click("ide-filter"), text("stage"), keys("enter")),
    ),
    Task(
        "l3_check_failed_rows",
        "L3",
        "saas_aurora",
        "Check the five red Failed runs, top to bottom, by clicking their individual checkboxes. Then click Batch Retry, not Retry Selected (Dry Run).",
        (*(click(f"run-{run}") for run in (1048, 1046, 1044, 1041, 1039)), click("batch-retry")),
    ),
    Task(
        "l3_fill_four_items",
        "L3",
        "approval_glass",
        'Click Item 1 and use Control+A to select its existing text. Type "item-1", then use one Tab between each item while entering "item-2", "item-3", "item-4". Click Approve.',
        (
            click("item-1"),
            keys("control", "a"),
            text("item-1"),
            keys("tab"),
            text("item-2"),
            keys("tab"),
            text("item-3"),
            keys("tab"),
            text("item-4"),
            click("approve"),
        ),
    ),
    Task(
        "l3_scroll_and_filter",
        "L3",
        "kanban_pop",
        'Scroll inside In Progress down four separate times, with delta_x=0 and delta_y=200 pixels each time. Click Filter cards, press Control+A, type "sprint-12", press Enter, and right-click Q4 Budget.',
        (
            *(scroll("in-progress", 0, 200),) * 4,
            click("board-filter"),
            keys("control", "a"),
            text("sprint-12"),
            keys("enter"),
            click("q4-budget", "right"),
        ),
    ),
    Task(
        "l3_multi_row_tags",
        "L3",
        "approval_glass",
        'Set Ticket ID, Reviewer and Note / Reason in order to "OPS-1337", "Riley Wu", "finance / audited". For each field click it, press Control+A, then type its value. Finish by clicking Save Draft.',
        (
            click("ticket"),
            keys("control", "a"),
            text("OPS-1337"),
            click("reviewer"),
            keys("control", "a"),
            text("Riley Wu"),
            click("reason"),
            keys("control", "a"),
            text("finance / audited"),
            click("save-draft"),
        ),
    ),
    *(
        Task(
            f"l4_clipboard_{decision.lower()}",
            "L4",
            "approval_glass",
            'Read the clipboard to get TICKET, DECISION and REASON. Click Note / Reason and type the ticket and reason as "<TICKET>: <REASON>" (one space after the colon). Finally click the decision button named by DECISION.',
            (Step("clipboard_read"), click("reason"), text(f"{ticket}: {reason}"), click(decision.lower())),
            f"TICKET={ticket}; DECISION={decision}; REASON={reason}",
        )
        for ticket, decision, reason in (("OPS-4092", "REJECT", "budget exceeded"), ("OPS-5108", "APPROVE", "verified"))
    ),
    Task(
        "l4_a11y_lookup_and_act",
        "L4",
        "ide_cyber",
        f'Get accessibility roots and find the file node whose description is "{A11Y_DESCRIPTION}". Click its returned location, then type the tag "{A11Y_TAG}".',
        (Step("accessibility_roots"), Step("accessibility_find"), click(A11Y_TARGET), text(A11Y_TAG)),
    ),
    Task(
        "l4_overlay_then_act",
        "L4",
        "saas_aurora",
        'Use overlay_set once to draw two labeled boxes, tightly surrounding Batch Retry and the Search runs input. Label them "Batch Retry" and "Search runs". Then click the Search runs input and type "billing".',
        (Step("overlay_set"), click("saas-search"), text("billing")),
    ),
)

CORE_TASK_IDS = frozenset(
    {
        "l1_right_click",
        "l1_drag_350ms",
        "l1_extreme_literal",
        "l2_explicit_4",
        "l2_explicit_8",
        "l2_goal_kanban",
        "l3_check_failed_rows",
        "l3_fill_four_items",
        "l3_multi_row_tags",
        "l4_clipboard_approve",
        "l4_a11y_lookup_and_act",
        "l4_overlay_then_act",
    }
)
SUITES = {"full20": TASKS, "core12": tuple(task for task in TASKS if task.id in CORE_TASK_IDS)}
