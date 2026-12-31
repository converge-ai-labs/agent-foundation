"""Bind request, response and graph-node processing only on graph Runs."""

from __future__ import annotations

from pydantic_ai import RunContext
from pydantic_ai.capabilities import AbstractCapability, CombinedCapability


class GraphOnlyCapability[DepsT](AbstractCapability[DepsT]):
    async def for_run(self, ctx: RunContext[DepsT]) -> AbstractCapability[DepsT]:
        return CombinedCapability([]) if ctx.realtime else self
