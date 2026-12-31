"""Process-local human decisions; answering never resumes or admits an Agent Run."""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
from contextlib import suppress
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from typing import TYPE_CHECKING, Any, Literal, Self
from uuid import uuid4

from a13n_harness.mcp_inputs import McpInputResponse as McpInputResponse
from a13n_harness.mcp_inputs import McpTaskInputRequest, url_host
from a13n_harness.toolsets.interaction import AskUserQuestionRequest, UserQuestion, validate_user_question_result
from a13n_stream_protocol.interactions import McpElicitation
from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, JsonValue

from a13n_harness_ui.errors import HarnessUiError
from a13n_harness_ui.interaction_deadline import InteractionDeadline

if TYPE_CHECKING:
    from fastmcp.client.elicitation import ElicitResult
    from mcp.types import ElicitRequestParams

    from .connections import Connection, Operation


class InputModel(BaseModel):
    model_config = ConfigDict(frozen=True, extra="forbid")


class PermissionOptionView(InputModel):
    option_id: str
    name: str
    kind: Literal["allow_once", "allow_always", "reject_once", "reject_always"]


class PermissionRequestDetail(InputModel):
    tool_kind: str | None = None
    tool_name: str | None = None
    command: str | None = None
    cwd: str | None = None
    environment_keys: tuple[str, ...] = ()
    targets: tuple[str, ...] = ()
    locations: tuple[str, ...] = ()
    arguments: dict[str, JsonValue] | None = None
    options: tuple[PermissionOptionView, ...] = ()


class PermissionInputRequest(InputModel):
    message: str
    detail: PermissionRequestDetail


class McpInputRequestView(BaseModel):
    model_config = ConfigDict(frozen=True, populate_by_name=True)

    kind: Literal["mcp_elicitation"] = "mcp_elicitation"
    source: Literal["mcp", "acp"] = "mcp"
    request_id: str
    thread_id: str
    run_id: str | None = None
    tool_call_id: str | None = None
    server_id: str
    server_name: str | None = None
    view_id: str | None = None
    mode: Literal["form", "url", "question", "permission"]
    message: str
    questions: tuple[UserQuestion, ...] = ()
    permission: PermissionRequestDetail | None = None
    schema_: dict[str, JsonValue] | None = Field(default=None, alias="schema")
    url: str | None = None
    url_host: str | None = None
    private_form: bool = False
    state: Literal["pending", "accepted", "declined", "cancelled", "expired", "unavailable"] = "pending"
    expires_at: AwareDatetime
    server_time: AwareDatetime | None = None
    can_extend: bool = False

    @classmethod
    def project(
        cls,
        request: McpTaskInputRequest,
        *,
        request_id: str,
        thread_id: str,
        run_id: str | None,
        tool_call_id: str | None,
        server_id: str,
        server_name: str | None = None,
        expires_at: AwareDatetime,
    ) -> Self:
        projected = McpElicitation.project(
            request,
            request_id=request_id,
            thread_id=thread_id,
            run_id=run_id,
            tool_call_id=tool_call_id,
            server_id=server_id,
            server_name=server_name,
            expires_at=expires_at,
        )
        return cls(
            request_id=projected.request_id,
            thread_id=projected.thread_id,
            run_id=projected.run_id,
            tool_call_id=projected.tool_call_id,
            server_id=projected.server_id,
            server_name=projected.server_name,
            mode=projected.mode,
            message=projected.message,
            schema=projected.schema_,
            url=projected.url,
            url_host=projected.url_host,
            expires_at=projected.expires_at,
        )


class McpIntegrationView(InputModel):
    thread_id: str
    server_id: str
    generation: str
    connected: bool
    retired: bool


@dataclass
class _Request:
    view: McpInputRequestView
    require_active: Callable[[], None]
    validate: Callable[[McpInputResponse], McpInputResponse]
    future: asyncio.Future[McpInputResponse]
    timing: InteractionDeadline
    extendable: bool = True
    timer: asyncio.Timeout | None = None
    response: McpInputResponse | None = None

    def project(self) -> McpInputRequestView:
        if self.view.state != "pending":
            return self.view.model_copy(deep=True)
        now = asyncio.get_running_loop().time()
        return self.view.model_copy(
            update={
                "server_time": self.timing.server_time(self.view.expires_at, now),
                "can_extend": self.extendable and self.timing.can_extend(now),
            },
            deep=True,
        )


class Inputs:
    def __init__(self, changed: Callable[[str], Awaitable[None]], *, timeout_seconds: float = 300) -> None:
        self._changed = changed
        self._timeout = timeout_seconds
        self._requests: dict[str, _Request] = {}
        self._closed = False

    def _evict_completed(self) -> bool:
        # Bounded reconciliation history never evicts a pending operation.
        for key in tuple(self._requests):
            if len(self._requests) < 128:
                break
            if self._requests[key].view.state != "pending":
                self._requests.pop(key)
        return len(self._requests) < 128

    async def _await_request(self, request: _Request, *, revoked: asyncio.Event | None = None) -> McpInputResponse:
        view = request.view
        self._requests[view.request_id] = request
        try:
            await self._changed(view.thread_id)
            async with asyncio.timeout_at(request.timing.deadline) as timer:
                request.timer = timer
                if revoked is None:
                    return await asyncio.shield(request.future)
                revocation = asyncio.create_task(revoked.wait())
                try:
                    await asyncio.wait((request.future, revocation), return_when=asyncio.FIRST_COMPLETED)
                    request.require_active()
                    return request.future.result()
                finally:
                    revocation.cancel()
                    with suppress(asyncio.CancelledError):
                        await revocation
        except TimeoutError:
            # An answer may have committed just as the waiting task was cancelled.
            if request.future.done() and not request.future.cancelled():
                return request.future.result()
            return self._expire(request)
        finally:
            request.timer = None
            if request.view.state == "pending":
                request.view = request.view.model_copy(update={"state": "unavailable"})
            if view.private_form:
                self._requests.pop(view.request_id, None)
            if not request.future.done():
                request.future.cancel()
            await self._changed(view.thread_id)

    @staticmethod
    def _expire(request: _Request) -> McpInputResponse:
        response = McpInputResponse(action="cancel")
        if request.view.state == "pending":
            request.view = request.view.model_copy(update={"state": "expired"})
            request.future.set_result(response)
        return response

    async def __call__(
        self,
        connection: Connection,
        operation: Operation,
        params: ElicitRequestParams,
        *,
        upstream: float | None = None,
    ) -> ElicitResult[Any]:
        from fastmcp.client.elicitation import ElicitResult
        from mcp.types import ElicitRequestFormParams

        form = isinstance(params, ElicitRequestFormParams)
        prompt = McpTaskInputRequest(
            mode=params.mode,
            message=params.message,
            schema=params.requested_schema if form else None,
            url=None if form else params.url,
        )
        response = await self.collect(connection, operation, prompt, upstream=upstream)
        return ElicitResult(action=response.action, content=response.content)

    async def collect(
        self,
        connection: Connection,
        operation: Operation,
        prompt: McpTaskInputRequest,
        *,
        upstream: float | None = None,
    ) -> McpInputResponse:
        if self._closed:
            return McpInputResponse(action="cancel")
        if not self._evict_completed():
            return McpInputResponse(action="decline")
        current = datetime.now(UTC)
        loop = asyncio.get_running_loop()
        now = loop.time()
        ceiling = upstream if upstream is not None else float("inf")
        if prompt.expires_at is not None:
            ceiling = min(ceiling, now + (prompt.expires_at - current).total_seconds())
        timing = InteractionDeadline.start(now, self._timeout, ceiling)
        if timing.deadline <= now:
            return McpInputResponse(action="cancel")
        expires = current + timedelta(seconds=timing.deadline - now)
        try:
            view = McpInputRequestView.project(
                prompt,
                request_id=f"mcpinp_{uuid4().hex}",
                thread_id=connection.thread_id,
                server_id=connection.server_id,
                run_id=operation.run_id,
                tool_call_id=operation.tool_call_id,
                expires_at=expires,
            ).model_copy(update={"view_id": operation.view_id})
        except ValueError:
            return McpInputResponse(action="decline")

        def require_active() -> None:
            try:
                connection.require_admission()
            except RuntimeError as exc:
                raise HarnessUiError("The MCP operation is unavailable.", code="mcp_input_stale") from exc
            if connection._active_operation is not operation:
                raise HarnessUiError("The MCP operation is unavailable.", code="mcp_input_stale")

        def validate(response: McpInputResponse) -> McpInputResponse:
            prompt.validate_response(response)
            return response

        request = _Request(view, require_active, validate, loop.create_future(), timing)
        return await self._await_request(request)

    async def request(
        self,
        params: ElicitRequestParams | AskUserQuestionRequest | PermissionInputRequest,
        *,
        thread_id: str,
        server_id: str,
        server_name: str | None = None,
        source: Literal["mcp", "acp"] = "mcp",
        require_active: Callable[[], None],
        run_id: str | None = None,
        tool_call_id: str | None = None,
        view_id: str | None = None,
        timeout_seconds: float | None = None,
        private_form_url: str | None = None,
        revoked: asyncio.Event | None = None,
    ) -> ElicitResult[Any]:
        """Collect input for an in-flight operation without admitting another Run."""
        from fastmcp.client.elicitation import ElicitResult
        from mcp.types import ElicitRequestFormParams

        if self._closed:
            return ElicitResult(action="cancel")

        def require_current() -> None:
            if revoked is not None and revoked.is_set():
                raise HarnessUiError("The ACP prompt is unavailable.", code="mcp_input_stale")
            require_active()

        require_current()
        if not self._evict_completed():
            return ElicitResult(action="decline")
        timeout = self._timeout if timeout_seconds is None else timeout_seconds
        loop = asyncio.get_running_loop()
        timing = InteractionDeadline.start(loop.time(), timeout)
        expires = datetime.now(UTC) + timedelta(seconds=timeout)
        if isinstance(params, PermissionInputRequest):
            options = params.detail.options
            if not options:
                return ElicitResult(action="decline")
            allowed_options = frozenset(option.option_id for option in options)
            view = McpInputRequestView(
                source=source,
                request_id=f"mcpinp_{uuid4().hex}",
                thread_id=thread_id,
                server_id=server_id,
                server_name=server_name,
                run_id=run_id,
                tool_call_id=tool_call_id,
                view_id=view_id,
                mode="permission",
                message=params.message[:8192],
                permission=params.detail,
                expires_at=expires,
            )

            def validate_permission(response: McpInputResponse) -> McpInputResponse:
                if response.action != "accept":
                    return response
                content = response.content
                if (
                    content is None
                    or set(content) != {"option"}
                    or not isinstance(option_id := content.get("option"), str)
                    or option_id not in allowed_options
                ):
                    raise ValueError("Select one of the offered permission options.")
                return response

            validator: Callable[[McpInputResponse], McpInputResponse] = validate_permission
        elif isinstance(params, AskUserQuestionRequest):
            questions = params.questions
            view = McpInputRequestView(
                source=source,
                request_id=f"mcpinp_{uuid4().hex}",
                thread_id=thread_id,
                server_id=server_id,
                server_name=server_name,
                run_id=run_id,
                tool_call_id=tool_call_id,
                view_id=view_id,
                mode="question",
                message="",
                questions=questions,
                expires_at=expires,
            )

            def validate_question(response: McpInputResponse) -> McpInputResponse:
                if response.action != "accept":
                    return response
                try:
                    content = validate_user_question_result({"questions": questions}, response.content)
                except ValueError as exc:
                    raise ValueError("Input does not answer the pending questions.") from exc
                return McpInputResponse.model_validate({"action": "accept", "content": content})

            validator = validate_question
        else:
            form = isinstance(params, ElicitRequestFormParams)
            prompt = McpTaskInputRequest(
                mode=params.mode,
                message=params.message,
                schema=params.requested_schema if form else None,
                url=None if form else params.url,
            )
            view = McpInputRequestView.project(
                prompt,
                request_id=f"mcpinp_{uuid4().hex}",
                thread_id=thread_id,
                server_id=server_id,
                server_name=server_name,
                run_id=run_id,
                tool_call_id=tool_call_id,
                expires_at=expires,
            ).model_copy(
                update={
                    "source": source,
                    "view_id": view_id,
                    **(
                        {
                            "url": private_form_url,
                            "url_host": url_host(private_form_url),
                            "private_form": True,
                        }
                        if form and private_form_url is not None
                        else {}
                    ),
                }
            )

            def validate_prompt_response(response: McpInputResponse) -> McpInputResponse:
                prompt.validate_response(response)
                return response

            validator = validate_prompt_response

        request = _Request(
            view, require_current, validator, loop.create_future(), timing, extendable=run_id is not None
        )
        response = await self._await_request(request, revoked=revoked)
        if revoked is not None:
            require_current()
        return ElicitResult(action=response.action, content=response.content)

    def thread_ids(self) -> set[str]:
        return {item.view.thread_id for item in self._requests.values()}

    def pending_thread_ids(self) -> set[str]:
        return {item.view.thread_id for item in self._requests.values() if item.project().state == "pending"}

    def requests(self, thread_ids: set[str]) -> tuple[McpInputRequestView, ...]:
        return tuple(item.project() for item in self._requests.values() if item.view.thread_id in thread_ids)

    def _scoped_request(self, thread_ids: set[str], request_id: str) -> _Request:
        request = self._requests.get(request_id)
        if request is None or request.view.thread_id not in thread_ids:
            raise HarnessUiError("MCP input request is unavailable.", code="mcp_input_not_found")
        return request

    def _require_pending(self, request: _Request, now: float) -> None:
        if request.view.state == "pending" and now >= request.timing.deadline:
            self._expire(request)
        if request.view.state != "pending" or request.future.done():
            raise HarnessUiError("MCP input is no longer pending.", code="mcp_input_stale")
        request.require_active()

    async def extend(self, thread_ids: set[str], request_id: str) -> McpInputRequestView:
        request = self._scoped_request(thread_ids, request_id)
        now = asyncio.get_running_loop().time()
        self._require_pending(request, now)
        if not request.extendable:
            raise HarnessUiError("This input cannot be extended.", code="mcp_input_stale")
        previous = request.timing.deadline
        changed = request.timing.extend(now)
        if changed:
            deadline = request.timing.deadline
            request.view = request.view.model_copy(
                update={"expires_at": request.view.expires_at + timedelta(seconds=deadline - previous)}
            )
            if request.timer is not None:
                request.timer.reschedule(deadline)
        view = request.project()
        if changed:
            await self._changed(view.thread_id)
        return view

    async def respond(
        self,
        thread_ids: set[str],
        request_id: str,
        response: McpInputResponse,
        *,
        before_resolve: Callable[[], None] | None = None,
    ) -> McpInputRequestView:
        request = self._scoped_request(thread_ids, request_id)
        if request.response is not None:
            if request.response == response:
                return request.view.model_copy(deep=True)
            raise HarnessUiError("MCP input was already answered differently.", code="mcp_input_conflict")
        self._require_pending(request, asyncio.get_running_loop().time())
        try:
            validated = request.validate(response)
        except ValueError as exc:
            raise HarnessUiError(str(exc), code="mcp_input_invalid") from exc
        if before_resolve is not None:
            before_resolve()
        if not request.view.private_form:
            request.response = validated.model_copy(deep=True)
        request.view = request.view.model_copy(
            update={"state": {"accept": "accepted", "decline": "declined", "cancel": "cancelled"}[validated.action]}
        )
        request.future.set_result(validated)
        await self._changed(request.view.thread_id)
        return request.view.model_copy(deep=True)

    async def close(self) -> None:
        self._closed = True
        for request in self._requests.values():
            if request.view.state == "pending":
                request.view = request.view.model_copy(update={"state": "unavailable"})
                if not request.future.done():
                    request.future.set_result(McpInputResponse(action="cancel"))
