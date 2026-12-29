"""Detached locations and paginated views of saved output."""

from __future__ import annotations

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field


class SavedOutputModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid", strict=True)


class RootOutputLocation(SavedOutputModel):
    kind: Literal["root_text"] = "root_text"
    message: int = Field(ge=0)
    part: int = Field(ge=0)


class RootToolOutputLocation(SavedOutputModel):
    kind: Literal["root_tool_result"] = "root_tool_result"
    display_id: str = Field(pattern=r"^itm_[0-9a-f]{32}$")


class ChildToolOutputLocation(SavedOutputModel):
    kind: Literal["child_tool_result"] = "child_tool_result"
    execution_id: str = Field(min_length=1, max_length=80)
    tool_call_id: str = Field(min_length=1, max_length=512)


class ChildOutputLocation(SavedOutputModel):
    kind: Literal["child_text"] = "child_text"
    execution_id: str = Field(min_length=1, max_length=80)
    # None selects the checkpoint's final answer, not an activity position.
    activity: int | None = Field(default=None, ge=0)


class _SavedOutputSource(SavedOutputModel):
    producing_thread_id: str = Field(min_length=1, max_length=80)
    source_id: str = Field(pattern=r"^[0-9a-f]{64}$")


class SavedOutputTarget(_SavedOutputSource):
    location: Annotated[RootOutputLocation | ChildOutputLocation, Field(discriminator="kind")]


class SavedToolOutputTarget(_SavedOutputSource):
    """Tool result reference for trusted App surfaces, separate from WebUI sharing."""

    location: Annotated[RootToolOutputLocation | ChildToolOutputLocation, Field(discriminator="kind")]


class _SavedOutputWindow(SavedOutputModel):
    text: str = Field(max_length=64 * 1024)
    offset: int = Field(ge=0)
    total_characters: int = Field(ge=0)
    next_offset: int | None = Field(default=None, ge=0)


class SavedOutputView(_SavedOutputWindow):
    target: SavedOutputTarget


class SavedToolOutputView(_SavedOutputWindow):
    target: SavedToolOutputTarget


class SavedChildOutputPage(SavedOutputModel):
    detail_expired: bool = False
    source_id: str = Field(pattern=r"^[0-9a-f]{64}$")
    outputs: tuple[SavedOutputView, ...]
    total: int = Field(ge=0)
    next_cursor: str | None = None
