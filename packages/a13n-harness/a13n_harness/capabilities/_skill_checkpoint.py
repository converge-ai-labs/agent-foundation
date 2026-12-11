"""Internal carrier for a pre-execution skill review checkpoint."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Literal

from pydantic import BaseModel
from pydantic_ai import ToolReturn
from pydantic_ai.exceptions import ToolFailed

from a13n_harness.capabilities._skill_reads import _SkillPage, page_metadata

_REVIEW_PAUSE = "Execution paused for skill review; the invocation is not necessarily wrong. "
_REVIEW_NEXT = "Verify it and check whether supporting files are needed before reissuing or adjusting it."
_REJECT_MESSAGE = _REVIEW_PAUSE + "Read the listed SKILL.md. " + _REVIEW_NEXT
_INLINE_MESSAGE = _REVIEW_PAUSE + "SKILL.md is included below. " + _REVIEW_NEXT


class _SkillReviewTarget(BaseModel):
    name: str
    source_id: str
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
    page: _SkillPage | None = None

    def value(self, *, inline: bool = True) -> dict[str, Any]:
        value = self.checkpoint.model_dump(mode="json", exclude={"content"} if not inline else None, exclude_none=True)
        if not inline:
            value["message"] = _REJECT_MESSAGE
        return value

    def metadata(self) -> dict[str, Any] | None:
        return page_metadata([self.page], preserve=True) if self.page is not None else None

    def tool_return(self) -> ToolReturn:
        return ToolReturn(return_value=self.value(), metadata=self.metadata())


class _SkillReviewRequired(ToolFailed):
    def __init__(self, delivery: _SkillReviewDelivery) -> None:
        self.delivery = delivery
        super().__init__(delivery.checkpoint.model_dump_json(exclude_none=True))
