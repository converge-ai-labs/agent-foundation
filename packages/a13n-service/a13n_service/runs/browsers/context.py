"""Browser availability projection and registration-only handback tool."""

import json
from dataclasses import asdict, dataclass
from html import escape

from a13n_harness import AgentContext
from a13n_harness.capabilities.browser import BrowserError
from a13n_harness.model_context import (
    AbstractModelContextCapability,
    ModelContextBlock,
    ModelContextNext,
    ModelContextPlacement,
    ModelContextProjection,
    ModelContextProjectionRequest,
)
from a13n_harness.tools.metadata import HarnessTool, HarnessToolMetadata, ToolOutputPolicy
from pydantic_ai import RunContext
from pydantic_ai.toolsets import FunctionToolset
from sqlalchemy import select

from a13n_service.infra.db import now, short_session
from a13n_service.infra.errors import ServiceError
from a13n_service.runs.attempts import Lease
from a13n_service.runs.browsers import admission, lifecycle
from a13n_service.runs.browsers.schemas import BrowserBinding
from a13n_service.runs.browsers.tables import BrowserRow
from a13n_service.runs.runtime import Runtime
from a13n_service.runs.tool_executions.authority import lock_owner
from a13n_service.runs.tools import tool_failures
from a13n_service.tenancy.authorize import ExecutionAuthority, WorkspaceScope

MESSAGES = {
    "available": "Browser automation is available. After handback, observe afresh before acting.",
    "takeover": "Human takeover blocks browser page operations. Call browser_notify_on_handback once if you need "
    "a reminder, then continue independent work or end the turn. Do not poll.",
    "not_ready": "Browser runtime is not ready. Ordinary browser tools retain their lazy preparation behavior; "
    "this context does not prepare it or register a handback reminder.",
}


@dataclass(frozen=True, slots=True)
class BrowserFeatures:
    files: bool = False
    resize: bool = False
    takeover: bool = False


def browser_features(runtime: Runtime, row: BrowserRow) -> BrowserFeatures:
    if row.source != "managed":
        return BrowserFeatures()
    try:
        definition = runtime.registry.get("browser", row.provider_identity.get("type", ""))
    except ServiceError:
        return BrowserFeatures()
    return BrowserFeatures(
        files=definition.supports_files, resize=definition.supports_resize, takeover=definition.supports_viewer
    )


class BrowserContextCapability(AbstractModelContextCapability):
    id = "a13n.service.browser-context"

    def __init__(self, runtime: Runtime, lease: Lease, bindings: tuple[BrowserBinding, ...]) -> None:
        self.runtime, self.lease, self.bindings = runtime, lease, bindings

    async def notify_on_handback(self, browser: str | None = None) -> dict[str, str]:
        binding = (
            self.bindings[0]
            if browser is None
            else next((item for item in self.bindings if item.browser_id == browser), None)
        )
        if binding is None:
            return {"status": "unavailable", "message": "Unknown browser binding. No reminder was registered."}
        with tool_failures():
            try:
                state = await admission.availability(self.runtime, self.lease, binding, notify=True)
            except BrowserError as exc:
                return {"status": "unavailable", "message": str(exc)}
        if state == "takeover":
            return {
                "status": "registered",
                "message": "One handback reminder is registered for this Thread. "
                "Continue independent work or end the turn; do not poll. Cancellation before viewer grant suppresses it.",
            }
        return {
            "status": "already_available" if state == "available" else "not_ready",
            "message": MESSAGES[state] + " No reminder was registered.",
        }

    def get_toolset(self) -> FunctionToolset[AgentContext]:
        return FunctionToolset(
            tools=[
                HarnessTool(
                    self.notify_on_handback,
                    name="browser_notify_on_handback",
                    description="Register one handback reminder without page access, preparation or waiting. Safe during human takeover; repeated requests coalesce.",
                    harness_metadata=HarnessToolMetadata(
                        tool_id="browser.notify_on_handback",
                        output_policy=ToolOutputPolicy(max_inline_bytes=4096, max_output_bytes=4096),
                    ),
                )
            ],
            id=self.id,
        )

    async def wrap_model_context(
        self, ctx: RunContext[AgentContext], request: ModelContextProjectionRequest, handler: ModelContextNext
    ) -> ModelContextProjection:
        projection = await handler(request)
        async with short_session(self.runtime.storage) as session:
            run, principal = await lock_owner(session, self.runtime, self.lease)
            scope = WorkspaceScope(self.lease.organization_id, self.lease.workspace_id)
            authority = ExecutionAuthority.model_validate(run.authority)
            accepted = run.frozen_browser_bindings
            rows = {
                row.id: row
                for row in await session.scalars(
                    select(BrowserRow).where(
                        BrowserRow.workspace_id == self.lease.workspace_id,
                        BrowserRow.id.in_([item.browser_id for item in self.bindings]),
                    )
                )
            }
            for binding in self.bindings:
                row = rows.get(binding.browser_id)
                if row is None:
                    continue
                if binding.model_dump(mode="json") not in accepted:
                    del rows[row.id]
                    continue
                try:
                    await lifecycle.authorize_use(session, principal, row, scope, authority=authority)
                except ServiceError:
                    del rows[row.id]
            current = await now(session)
        items = []
        messages = []
        for position, binding in enumerate(self.bindings):
            row = rows.get(binding.browser_id)
            if (
                row is None
                or row.status in {"stopping", "stopped", "lost", "deleting", "deleted"}
                or (row.expires_at is not None and row.expires_at <= current)
            ):
                state = "unavailable" if row is None or row.status != "stopped" else "not_ready"
            elif row.control != "automation":
                state = "takeover"
            else:
                state = "available" if row.status == "ready" else "not_ready"
            items.append(
                {
                    "browser_id": binding.browser_id,
                    "name": row.name if row is not None else "",
                    "default": position == 0,
                    "tab_access": binding.tab_access,
                    "availability": state,
                    "features": asdict(browser_features(self.runtime, row) if row is not None else BrowserFeatures()),
                }
            )
            if state in MESSAGES and MESSAGES[state] not in messages:
                messages.append(MESSAGES[state])
        guidance = ["Pass `browser` to select a browser by ID, or omit it for the default.", *messages]
        content = "\n".join([*guidance, json.dumps(items, ensure_ascii=False)])
        block = ModelContextBlock(
            source_id="a13n.service.browser-context",
            placement=ModelContextPlacement.REQUEST_EPILOGUE,
            content=f"<browser-context>\n{escape(content, quote=False)}\n</browser-context>",
        )
        if request.history.matches_latest(block):
            return projection
        return ModelContextProjection(blocks=(*projection.blocks, block))
