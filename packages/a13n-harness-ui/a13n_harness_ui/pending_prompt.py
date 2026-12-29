"""Authored WebUI input retained between admission and history selection."""

from __future__ import annotations

from dataclasses import dataclass
from typing import Literal, Self
from uuid import uuid4

from pydantic import Field, model_validator

from a13n_harness_ui.storage.contracts import StoredContract, ThreadExecution
from a13n_harness_ui.surfaces import SkillReference
from a13n_harness_ui.thread_files import ComposerAttachmentReference, ComposerInput, InputAttachmentReference

SOURCE_ID_PATTERN = r"^input[-_][0-9a-f]{32}$"
MAX_PROMPT_PARTS = 1024
MAX_PROMPT_TEXT = 256 * 1024
MAX_PROMPT_SKILLS = 512
_RECONFIGURATION_ERRORS = frozenset({"acp_catalog_unavailable", "acp_model_unavailable", "acp_option_invalid"})


class SubmittedPrompt(StoredContract):
    source_id: str = Field(pattern=SOURCE_ID_PATTERN)
    parts: tuple[str | InputAttachmentReference, ...] = Field(min_length=1, max_length=MAX_PROMPT_PARTS)
    mode: Literal["normal", "goal", "worktree"]
    skill_references: tuple[SkillReference, ...] = Field(max_length=MAX_PROMPT_SKILLS)
    author_scope: Literal["owner", "guest"]
    had_app_context: bool
    had_deferred_decisions: bool = False
    may_have_dispatched: bool = False
    expected_indices: tuple[int, ...] = Field(min_length=1, max_length=MAX_PROMPT_PARTS)

    @model_validator(mode="after")
    def validate_parts(self) -> Self:
        if sum(len(part) for part in self.parts if isinstance(part, str)) > MAX_PROMPT_TEXT:
            raise ValueError("Authored input exceeds 256 Ki characters.")
        if self.expected_indices != tuple(index for index, part in enumerate(self.parts) if part != ""):
            raise ValueError("Submitted prompt indices do not match its parts.")
        return self

    @classmethod
    def capture(
        cls,
        prompt: ComposerInput,
        *,
        mode: Literal["normal", "goal", "worktree"],
        skill_references: tuple[SkillReference, ...],
        author_scope: Literal["owner", "guest"],
        had_app_context: bool,
    ) -> Self:
        parts: list[str | InputAttachmentReference] = []
        for part in prompt.parts:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, ComposerAttachmentReference):
                parts.append(InputAttachmentReference(attachment_id=part.attachment_id))
            else:
                raise ValueError("WebUI prompts use retained attachment references.")
        return cls(
            source_id=prompt.source_id or f"input_{uuid4().hex}",
            parts=tuple(parts),
            mode=mode,
            skill_references=skill_references,
            author_scope=author_scope,
            had_app_context=had_app_context,
            expected_indices=tuple(index for index, part in enumerate(parts) if part != ""),
        )

    def input(self, *, source_id: str | None = None) -> ComposerInput:
        return ComposerInput(
            parts=tuple(
                part if isinstance(part, str) else ComposerAttachmentReference(part.attachment_id)
                for part in self.parts
            ),
            source_id=source_id or self.source_id,
        )


@dataclass(frozen=True, slots=True)
class PendingPrompt:
    execution_id: str
    context_id: str | None
    payload: SubmittedPrompt

    def can_retry(self, execution: ThreadExecution | None, context_id: str | None) -> bool:
        return (
            execution is not None
            and execution.execution_id == self.execution_id
            and execution.status in {"failed", "cancelled"}
            and execution.error_code not in _RECONFIGURATION_ERRORS
            and self.context_id == context_id
            and self.payload.author_scope == "owner"
            and not self.payload.had_app_context
            and not self.payload.had_deferred_decisions
            and not self.payload.may_have_dispatched
        )
