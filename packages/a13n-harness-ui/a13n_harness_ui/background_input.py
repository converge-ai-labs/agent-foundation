"""Source-marked background input shared by Host delivery and presentation."""

from collections.abc import Iterable, Sequence
from typing import TYPE_CHECKING, Literal

from pydantic import JsonValue

from a13n_harness_ui.question_receipts import QUESTION_RECEIPTS_KEY

if TYPE_CHECKING:
    from a13n_harness.content import ContentItem

TOOL_COMPLETION_SOURCE = "tool_execution.completion"
SUBAGENT_COMPLETION_SOURCE = "a13n.async_subagent"
PROMPT_COMPLETION_SOURCES = frozenset({TOOL_COMPLETION_SOURCE, SUBAGENT_COMPLETION_SOURCE})
ACTIVITY_SOURCES = frozenset({"async_subagent", "background_process", "envd_session", "parent_agent", "tool_execution"})
# Parent-authored tasks start child conversation turns; the remaining activity
# sources deliver background notices inside the surrounding turn.
BACKGROUND_NOTICE_SOURCES = ACTIVITY_SOURCES - frozenset({"parent_agent"})


def thread_message_metadata(metadata: object) -> bool:
    if not isinstance(metadata, dict):
        return False
    ui = metadata.get("harness_ui")
    return metadata.get("source_id") == "a13n-harness-ui.thread-message-context" or (
        isinstance(ui, dict) and "thread_message" in ui
    )


def completion_input_ids(items: Iterable["ContentItem"], *, source_id: str = TOOL_COMPLETION_SOURCE) -> tuple[str, ...]:
    ids: dict[str, None] = {}
    for item in items:
        if item.metadata.source_id == source_id:
            values = (item.metadata.model_extra or {}).get("execution_ids")
            if isinstance(values, list):
                ids.update((value, None) for value in values if isinstance(value, str))
    return tuple(ids)


def background_input(
    prompt: str,
    execution_ids: tuple[str, ...],
    *,
    source: Literal["async_subagent", "tool_execution"],
    private: bool = False,
    question_receipts: Sequence[dict[str, JsonValue]] = (),
) -> tuple["ContentItem", ...]:
    from a13n_harness.content import ContentItem, ContentMetadata

    payload: dict[str, object] = {
        "source_id": TOOL_COMPLETION_SOURCE if source == "tool_execution" else SUBAGENT_COMPLETION_SOURCE,
        "execution_ids": list(execution_ids),
        "display": not private,
        "a13n.steering-source": source,
    }
    if question_receipts:
        payload["harness_ui"] = {QUESTION_RECEIPTS_KEY: list(question_receipts)}
    return (ContentItem(prompt, ContentMetadata.model_validate(payload)),)
