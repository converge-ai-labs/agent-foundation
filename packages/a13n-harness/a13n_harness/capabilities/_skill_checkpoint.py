"""Internal carrier for a pre-execution skill review checkpoint."""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from typing import Any, Literal

from pydantic import BaseModel
from pydantic_ai import ToolReturn
from pydantic_ai.messages import ToolReturnPart

from a13n_harness.capabilities._skill_reads import _SkillPage, page_metadata

_SKILL_CHECKPOINT_KEY = "a13n.skill-checkpoint"
_REVIEW_PAUSE = (
    "This call paused before execution to load relevant skill guidance; the invocation is not necessarily wrong. "
)
_REVIEW_NEXT = "Check whether supporting files are needed, then reissue or adjust the call."
_REJECT_MESSAGE = _REVIEW_PAUSE + "Read the listed SKILL.md. " + _REVIEW_NEXT
_INLINE_MESSAGE = _REVIEW_PAUSE + "Review the included SKILL.md below. " + _REVIEW_NEXT


def is_skill_checkpoint_return(part_or_metadata: ToolReturnPart | ToolReturn | Mapping[str, Any] | None) -> bool:
    """Identify a successful return for an unexecuted skill-gated target."""
    metadata = (
        part_or_metadata.metadata if isinstance(part_or_metadata, (ToolReturnPart, ToolReturn)) else part_or_metadata
    )
    return isinstance(metadata, Mapping) and metadata.get(_SKILL_CHECKPOINT_KEY) is True


@dataclass(slots=True)
class _SkillDecision:
    visible: frozenset[str]
    exhausted_at_decision: frozenset[str]
    charged: set[str] = field(default_factory=set)


class _SkillReviewTarget(BaseModel):
    name: str
    source_id: str
    alias: str | None = None
    path: str | None = None


class _SkillReviewCheckpoint(BaseModel):
    code: Literal["skill_review_required"] = "skill_review_required"
    executed: Literal[False] = False
    message: str = _REJECT_MESSAGE
    tool_id: str
    skills: tuple[_SkillReviewTarget, ...]
    omitted_skills: int = 0
    content: str | None = None

    def with_content(self, text: str) -> _SkillReviewCheckpoint:
        return self.model_copy(update={"content": text, "message": _INLINE_MESSAGE})


@dataclass(frozen=True, slots=True)
class _SkillReviewDelivery:
    checkpoint: _SkillReviewCheckpoint
    decision: _SkillDecision
    call_id: str
    page: _SkillPage | None = None

    def value(self, *, inline: bool = True) -> dict[str, Any]:
        value = self.checkpoint.model_dump(mode="json", exclude={"content"} if not inline else None, exclude_none=True)
        if not inline:
            value["message"] = _REJECT_MESSAGE
        return value

    def metadata(self) -> dict[str, Any]:
        pages = page_metadata([self.page], preserve=True) if self.page is not None else {}
        return {**pages, _SKILL_CHECKPOINT_KEY: True}

    def tool_return(self) -> ToolReturn:
        return ToolReturn(return_value=self.value(), metadata=self.metadata())


class _SkillReviewRequired(Exception):
    """Stop nested dispatch before native execution or retry accounting."""

    def __init__(self, delivery: _SkillReviewDelivery) -> None:
        self.delivery = delivery
        super().__init__("Skill review required")
