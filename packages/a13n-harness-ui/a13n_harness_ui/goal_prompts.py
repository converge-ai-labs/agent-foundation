"""Model-facing Goal protocol shared by Native and ACP."""

from difflib import unified_diff
from xml.sax.saxutils import escape

from a13n_harness_ui.control_markers import (
    GOAL_BLOCKED_MARKER as GOAL_BLOCKED_MARKER,
)
from a13n_harness_ui.control_markers import (
    GOAL_COMPLETE_MARKER as GOAL_COMPLETE_MARKER,
)
from a13n_harness_ui.control_markers import has_standalone_marker


def has_blocked_marker(output: str) -> bool:
    return has_standalone_marker(output, GOAL_BLOCKED_MARKER)


def has_completion_marker(output: str) -> bool:
    return has_standalone_marker(output, GOAL_COMPLETE_MARKER)


def activation_guidance(*, coordinator: bool) -> str:
    workers = (
        " When only managed worker results remain, give a brief status and end normally; Goal waits for those workers."
        if coordinator
        else ""
    )
    return (
        "Goal mode is active. Use tasks or notes for progress; goal.md is the owner's read-only objective. "
        "Work through each requirement and verify it against current evidence. Deliver the answer and put "
        f"{GOAL_COMPLETE_MARKER} on its own line when verified. Finish any independent work before stopping for "
        "unavailable access, a decision, an external event, or a registered callback; explain the blocker and put "
        f"{GOAL_BLOCKED_MARKER} on its own line to end Goal. Let callbacks notify you without polling." + workers
    )


def goal_reference(revision: int, path: str | None) -> str:
    if path is None:
        return f"the objective (rev {revision})"
    return f"goal.md (rev {revision}) at {escape(path)}"


def _objective(goal: str, revision: int, path: str | None) -> str:
    reference = goal_reference(revision, path)
    if path is not None:
        return f"Read {reference}."
    return f'<objective revision="{revision}">\n{escape(goal)}\n</objective>'


def goal_check_prompt(goal: str, revision: int = 1, path: str | None = None) -> str:
    return (
        "<goal-check>\n"
        + (f"Continue {goal_reference(revision, path)}." if path else _objective(goal, revision, None))
        + f" Verify the remaining requirements against current evidence before {GOAL_COMPLETE_MARKER}.\n</goal-check>"
    )


def post_restore_audit_prompt(goal: str, source: str | None, revision: int = 1, path: str | None = None) -> str:
    return (
        "<goal-post-restore-audit>\n"
        f"Context was restored ({escape(source or 'context_handoff')}); the prior marker triggered this audit.\n"
        f"{'Re-read ' + goal_reference(revision, path) + '.' if path else _objective(goal, revision, None)}\n"
        "Verify every requirement against current workspace or external evidence. A summary is not proof. "
        f"Continue where evidence is missing; deliver the verified answer with {GOAL_COMPLETE_MARKER} on its own line.\n"
        "</goal-post-restore-audit>"
    )


def goal_update_prompt(
    goal: str, revision: int, path: str | None, delivered_revision: int, baseline: str | None
) -> str:
    diff = ""
    if baseline is not None:
        diff = "\n".join(
            unified_diff(
                baseline.split("\n"), goal.split("\n"), f"rev {delivered_revision}", f"rev {revision}", lineterm=""
            )
        )
    if diff and len(diff) < len(goal):
        content = f"Apply the owner's objective changes:\n<diff>\n{escape(diff)}\n</diff>"
        if path is not None:
            content += f"\nFull objective: {goal_reference(revision, path)}."
    else:
        content = _objective(goal, revision, path)
    return (
        f'<goal-updated from="{delivered_revision}" to="{revision}">\n'
        "The owner revised the objective. Reassess work against the new revision.\n"
        f"{content}\n</goal-updated>"
    )
