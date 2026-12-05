"""Accepted investigation context carried by an ordinary Run input."""

from datetime import datetime
from typing import Literal

from pydantic import BaseModel

from a13n_service.runs.findings.schemas import AnalysisScope, AnalysisTrigger, Preset


class AnalysisInput(BaseModel):
    kind: Literal["finding_analysis"] = "finding_analysis"
    analysis_id: str
    scope: AnalysisScope
    trigger: AnalysisTrigger
    focus_after: datetime | None
    focus_before: datetime | None
    previous_analysis_id: str | None
    previous_run_id: str | None
    previous_analysis_at: datetime | None
    trace_queryable_since: datetime
    presets: dict[Preset, str]
    requirements: str
    auto_reopen: bool
