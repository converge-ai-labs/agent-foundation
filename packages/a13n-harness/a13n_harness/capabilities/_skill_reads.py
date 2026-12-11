"""Read evidence carried by retained model-visible tool results."""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import replace
from hashlib import sha256
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, ValidationError
from pydantic_ai.messages import ModelMessage, ModelRequest, ToolReturn, ToolReturnPart

from a13n_harness.filters.cold_start import COLD_START_RETENTION_METADATA_KEY

_SKILL_PAGES = "a13n.skill-pages"


def text_digest(text: str) -> str:
    return sha256(text.encode("utf-8")).hexdigest()


class _SkillPage(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    skill: str
    source: str
    document: str
    start: int = Field(ge=0)
    end: int = Field(ge=0)
    eof: bool
    digest: str


def _pages(metadata: Any) -> list[_SkillPage]:
    values = metadata.get(_SKILL_PAGES) if isinstance(metadata, dict) else None
    if not isinstance(values, list):
        return []
    pages = []
    for value in values:
        try:
            pages.append(_SkillPage.model_validate(value))
        except ValidationError:
            continue
    return pages


def _content_digests(value: object) -> set[str]:
    """Find exact text fields in a return, including CodeAct's structured results."""
    digests: set[str] = set()
    pending = [value]
    while pending:
        item = pending.pop()
        if isinstance(item, dict):
            pending.extend(item.values())
        elif isinstance(item, (list, tuple)):
            pending.extend(item)
        elif isinstance(item, str):
            digests.add(text_digest(item))
    return digests


def visible_pages(metadata: Any, value: object) -> list[_SkillPage]:
    pages = _pages(metadata)
    if not pages:
        return []
    digests = _content_digests(value)
    return [page for page in pages if page.end >= page.start and page.digest in digests]


def page_metadata(pages: Sequence[_SkillPage], *, preserve: bool = False) -> dict[str, Any]:
    metadata: dict[str, Any] = {_SKILL_PAGES: [page.model_dump() for page in pages]}
    if preserve:
        metadata[COLD_START_RETENTION_METADATA_KEY] = "preserve"
    return metadata


def with_page(result: Any, page: _SkillPage) -> ToolReturn:
    if isinstance(result, ToolReturn):
        return replace(result, metadata={**(result.metadata or {}), **page_metadata([page])})
    return ToolReturn(return_value=result, metadata=page_metadata([page]))


def visible_read_skills(messages: Sequence[ModelMessage], documents: Mapping[str, tuple[str, str]]) -> frozenset[str]:
    pages: dict[str, set[_SkillPage]] = {}
    for message in messages:
        if not isinstance(message, ModelRequest):
            continue
        for part in message.parts:
            if isinstance(part, ToolReturnPart):
                for page in visible_pages(part.metadata, part.content):
                    if documents.get(page.skill) == (page.source, page.document):
                        pages.setdefault(page.skill, set()).add(page)
    read = set()
    for name, ranges in pages.items():
        # Keep partial and overlapping reads; one contiguous union from zero
        # through an observed EOF suffices, irrespective of call order.
        covered = 0
        for page in sorted(ranges, key=lambda page: (page.start, page.end)):
            if page.start > covered:
                break
            if page.eof:
                read.add(name)
                break
            covered = max(covered, page.end)
    return frozenset(read)
