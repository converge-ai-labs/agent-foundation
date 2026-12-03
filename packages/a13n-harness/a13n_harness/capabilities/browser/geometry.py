"""Measured native browser geometry. Display pixels and page CSS pixels are distinct."""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field

type ViewportWidth = Annotated[int, Field(strict=True, ge=320, le=3840)]
type ViewportHeight = Annotated[int, Field(strict=True, ge=320, le=2160)]


class BrowserSize(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    width: int = Field(strict=True, gt=0)
    height: int = Field(strict=True, gt=0)


class ViewportSize(BrowserSize):
    width: ViewportWidth
    height: ViewportHeight


class DisplaySize(ViewportSize):
    width: int = Field(strict=True, ge=320, le=3840, multiple_of=2)
    height: int = Field(strict=True, ge=320, le=2160, multiple_of=2)


class BrowserResizeResult(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")

    status: Literal["ok", "clamped", "cannot_fit", "unsupported"]
    requested: BrowserSize
    actual: BrowserSize | None = None
    display: BrowserSize | None = None
    reobserve: bool = False
