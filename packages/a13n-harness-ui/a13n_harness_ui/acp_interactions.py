"""Project App-owned input requests onto an admitted ACP client's callbacks."""

from __future__ import annotations

import asyncio
from collections.abc import Callable
from datetime import UTC, datetime
from typing import Any, Literal

from a13n_harness.mcp_inputs import McpInputResponse
from a13n_harness.toolsets.interaction import AskUserQuestionRequest, validate_user_question_result
from acp import Client, RequestError, schema
from pydantic import ValidationError

from a13n_harness_ui.mcp_runtime.inputs import McpInputRequestView


class AcpInteractions:
    def __init__(self, capability: schema.ElicitationCapabilities | None) -> None:
        self.form = capability is not None and capability.form is not None
        self.url = capability is not None and capability.url is not None

    async def respond(
        self, client: Client, session_id: str, request: McpInputRequestView, *, active: Callable[[], bool]
    ) -> McpInputResponse:
        cancel = McpInputResponse(action="cancel")
        if not active():
            return cancel
        try:
            async with asyncio.timeout(max(0, (request.expires_at - datetime.now(UTC)).total_seconds())):
                if request.mode == "permission":
                    return await self._permission(client, session_id, request, active=active)
                if request.mode == "question":
                    answer = await self.ask_questions(
                        client,
                        session_id,
                        request.tool_call_id,
                        AskUserQuestionRequest(questions=request.questions),
                        active=active,
                    )
                    return (
                        McpInputResponse.model_validate({"action": "accept", "content": answer}) if answer else cancel
                    )
                if request.private_form:
                    return cancel
                if request.mode == "form" and self.form and request.schema_ is not None:
                    mode: schema.ElicitationMode = schema.ElicitationFormSessionMode(
                        session_id=session_id,
                        tool_call_id=request.tool_call_id,
                        requested_schema=schema.ElicitationSchema.model_validate(request.schema_),
                    )
                elif request.mode == "url" and self.url and request.url is not None:
                    mode = schema.ElicitationUrlSessionMode.model_validate(
                        {
                            "sessionId": session_id,
                            "toolCallId": request.tool_call_id,
                            "elicitationId": request.request_id,
                            "url": request.url,
                        }
                    )
                else:
                    return cancel
                result = await client.create_elicitation(request.message, mode)
                if isinstance(result, schema.AcceptElicitationResponse) and active():
                    return McpInputResponse.model_validate({"action": "accept", "content": result.content})
                if isinstance(result, schema.DeclineElicitationResponse):
                    return McpInputResponse(action="decline")
        except (ConnectionError, TimeoutError, RequestError, ValidationError):
            pass
        return cancel

    async def _permission(
        self, client: Client, session_id: str, request: McpInputRequestView, *, active: Callable[[], bool]
    ) -> McpInputResponse:
        cancel = McpInputResponse(action="cancel")
        detail = request.permission
        if detail is None or request.tool_call_id is None:
            return cancel
        choices: dict[Literal["allow_once", "reject_once"], str] = {}
        for kind in ("allow_once", "reject_once"):
            matches = [option for option in detail.options if option.kind == kind]
            if len(matches) == 1 and sum(option.option_id == matches[0].option_id for option in detail.options) == 1:
                choices[kind] = matches[0].option_id
        if not choices:
            return cancel
        preview = detail.model_dump(mode="json", exclude={"options"}, exclude_none=True)
        call = schema.ToolCallUpdate.model_validate(
            {
                "toolCallId": request.tool_call_id,
                "kind": detail.tool_kind or "other",
                "name": detail.tool_name,
                "title": (request.message or detail.command or detail.tool_name or "Approve external ACP tool")[:256],
                "rawInput": preview,
                "_meta": {"dev.a13n.harness-ui": {"approvalId": request.request_id}},
            }
        )
        result = await client.request_permission(
            session_id,
            call,
            [
                schema.PermissionOption(
                    option_id=key, kind=key, name="Allow once" if key == "allow_once" else "Reject once"
                )
                for key in choices
            ],
        )
        if active() and result.outcome.outcome == "selected" and (option := choices.get(result.outcome.option_id)):
            return McpInputResponse(action="accept", content={"option": option})
        return cancel

    async def ask_questions(
        self,
        client: Client,
        session_id: str,
        tool_call_id: str | None,
        request: AskUserQuestionRequest,
        *,
        active: Callable[[], bool],
    ) -> dict[str, object] | None:
        if not self.form or not active():
            return None
        answers: dict[str, object] = {}
        try:
            for question in request.questions:
                values = [option.label for option in question.options]
                options = {"type": "string", "enum": values}
                field: dict[str, Any] = {"type": "array", "items": options} if question.multi_select else options
                mode = schema.ElicitationFormSessionMode(
                    session_id=session_id,
                    tool_call_id=tool_call_id,
                    requested_schema=schema.ElicitationSchema.model_validate(
                        {
                            "type": "object",
                            "properties": {"answer": field},
                            "required": ["answer"],
                        }
                    ),
                )
                message = "\n".join(
                    (question.question, *(f"{item.label}: {item.description}" for item in question.options))
                )
                result = await client.create_elicitation(message, mode)
                if not active() or not isinstance(result, schema.AcceptElicitationResponse) or not result.content:
                    return None
                answers[question.question] = result.content.get("answer")
            return validate_user_question_result(request, {"answers": answers})
        except (ConnectionError, RequestError, ValidationError, ValueError):
            return None
