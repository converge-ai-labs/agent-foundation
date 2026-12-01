"""Source-marked background input shared by Host delivery and presentation."""

from collections.abc import Iterable
from typing import TYPE_CHECKING, Literal

if TYPE_CHECKING:
    from a13n_harness.content import ContentItem

TOOL_COMPLETION_SOURCE = "tool_execution.completion"
ACTIVITY_SOURCES = frozenset({"async_subagent", "background_process", "envd_session", "parent_agent", "tool_execution"})


def completion_input_ids(items: Iterable["ContentItem"]) -> tuple[str, ...]:
    ids: dict[str, None] = {}
    for item in items:
        if item.metadata.source_id == TOOL_COMPLETION_SOURCE:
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
) -> tuple["ContentItem", ...]:
    from a13n_harness.content import ContentItem, ContentMetadata

    return (
        ContentItem(
            prompt,
            ContentMetadata.model_validate(
                {
                    "source_id": TOOL_COMPLETION_SOURCE if source == "tool_execution" else "a13n.async_subagent",
                    "execution_ids": list(execution_ids),
                    "display": not private,
                    "a13n.steering-source": source,
                }
            ),
        ),
    )
