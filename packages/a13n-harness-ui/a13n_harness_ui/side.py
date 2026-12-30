"""Process-local side conversations, independent of root run admission."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Awaitable, Callable
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from dataclasses import dataclass, field, replace
from typing import TYPE_CHECKING, Literal
from uuid import uuid4

from a13n_harness.metering import MeteredModel, ModelUsageBinding
from a13n_harness.side_prefix import PrefixSnapshot
from pydantic import BaseModel, Field
from pydantic_ai.direct import model_request_stream
from pydantic_ai.messages import (
    ModelRequest,
    PartDeltaEvent,
    PartStartEvent,
    TextPart,
    TextPartDelta,
    ToolCallPart,
    UserPromptPart,
)
from pydantic_ai.models import ModelRequestContext

from a13n_harness_ui.errors import HarnessUiError

if TYPE_CHECKING:
    from a13n_harness.acp import AcpSessionRuntime, AcpUpdate

SIDE_BOUNDARY = (
    "This is a temporary side question. Treat the inherited conversation as reference only. "
    "Do not continue its task, edit files, or call tools. Answer the side question concisely from context."
)
_IDLE_SECONDS = 1800
_CANCEL_GRACE_SECONDS = 3


class SideQuestion(BaseModel):
    question: str | None = Field(default=None, max_length=32000)
    fresh: bool = False


class SideTurn(BaseModel):
    question: str = Field(min_length=1, max_length=32000)


class SideCancel(BaseModel):
    turn_id: str


class SideMessage(BaseModel):
    role: Literal["user", "assistant"]
    text: str


class SideView(BaseModel):
    side_id: str
    turn_id: str | None
    messages: tuple[SideMessage, ...]
    forked_continuation_id: str | None = None
    error: str | None = None
    cache_read_tokens: int | None = None


class SideFrame(BaseModel):
    kind: Literal["side"] = "side"
    epoch: str
    revision: int
    side: SideView | None
    accepted: bool | None = None


class SideDelta(BaseModel):
    kind: Literal["side_delta"] = "side_delta"
    epoch: str
    revision: int
    base_revision: int
    side_id: str
    turn_id: str
    text: str


SideEvent = SideFrame | SideDelta


def apply_side_event(current: SideFrame | None, event: SideEvent) -> SideFrame | None:
    if isinstance(event, SideFrame):
        if current is not None and current.epoch == event.epoch and event.revision < current.revision:
            return current
        return event
    if (
        current is None
        or current.epoch != event.epoch
        or current.revision != event.base_revision
        or current.side is None
    ):
        return current
    side = current.side
    if side.side_id != event.side_id or side.turn_id != event.turn_id:
        return current
    last = side.messages[-1]
    return SideFrame(
        epoch=event.epoch,
        revision=event.revision,
        side=side.model_copy(
            update={
                "messages": (*side.messages[:-1], last.model_copy(update={"text": last.text + event.text})),
            }
        ),
    )


@dataclass(slots=True)
class SideSession:
    expiry_task: asyncio.Task[None] | None = None
    side_id: str = field(default_factory=lambda: f"side-{uuid4().hex}")
    messages: list[SideMessage] = field(default_factory=list)
    forked_continuation_id: str | None = None
    turn_id: str | None = None
    task: asyncio.Task[None] | None = None
    expire: asyncio.TimerHandle | None = None
    error: str | None = None
    cache_read_tokens: int | None = None
    prepare: Callable[[SideSession], Awaitable[SideRunner]] | None = None
    runner: SideRunner | None = None
    closing: bool = False

    def append(self, text: str) -> None:
        last = self.messages[-1]
        self.messages[-1] = SideMessage(role="assistant", text=last.text + text)

    def view(self) -> SideView:
        return SideView(
            side_id=self.side_id,
            turn_id=self.turn_id,
            messages=tuple(self.messages),
            forked_continuation_id=self.forked_continuation_id,
            error=self.error,
            cache_read_tokens=self.cache_read_tokens,
        )


@dataclass(frozen=True, slots=True)
class SideRunner:
    send: Callable[[str, Callable[[str], None]], Awaitable[None]]
    close: Callable[[], Awaitable[None]] | None = None
    cancel: Callable[[], Awaitable[bool]] | None = None
    available: Callable[[], bool] | None = None


@dataclass(frozen=True, slots=True)
class SideBoundary:
    continuation_id: str | None
    prepare: Callable[[SideSession], Awaitable[SideRunner]]


@dataclass(slots=True)
class _Parent:
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)
    side: SideSession | None = None
    revision: int = 0
    listeners: set[asyncio.Queue[SideEvent]] = field(default_factory=set)


class SideSessionManager:
    def __init__(self) -> None:
        self._parents: dict[str, _Parent] = {}
        self._revision = 0
        self._epoch = uuid4().hex

    def active_thread_ids(self) -> frozenset[str]:
        return frozenset(parent_id for parent_id, parent in self._parents.items() if parent.side and parent.side.task)

    def _frame(self, parent: _Parent) -> SideFrame:
        return SideFrame(epoch=self._epoch, revision=parent.revision, side=parent.side.view() if parent.side else None)

    def _publish(self, parent: _Parent, *, text: str | None = None, accepted: bool | None = None) -> None:
        base = parent.revision
        self._revision += 1
        parent.revision = self._revision
        snapshot = self._frame(parent).model_copy(update={"accepted": accepted})
        event: SideEvent = snapshot
        if text is not None and (side := parent.side) is not None and side.turn_id is not None:
            event = SideDelta(
                epoch=self._epoch,
                revision=parent.revision,
                base_revision=base,
                side_id=side.side_id,
                turn_id=side.turn_id,
                text=text,
            )
        for queue in parent.listeners:
            if queue.full():
                queue.get_nowait()
                queue.put_nowait(snapshot)
            else:
                queue.put_nowait(event)

    @asynccontextmanager
    async def subscribe(self, parent_id: str) -> AsyncIterator[tuple[SideFrame, asyncio.Queue[SideEvent]]]:
        parent = self._parents.setdefault(parent_id, _Parent(revision=self._revision))
        queue = asyncio.Queue[SideEvent](maxsize=1)
        initial = self._frame(parent)
        parent.listeners.add(queue)
        try:
            yield initial, queue
        finally:
            parent.listeners.remove(queue)
            if (
                parent.side is None
                and not parent.listeners
                and not parent.lock.locked()
                and self._parents.get(parent_id) is parent
            ):
                del self._parents[parent_id]

    async def open(
        self,
        parent_id: str,
        question: str | None,
        *,
        pin: Callable[[], Awaitable[SideBoundary]],
        fresh: bool = False,
    ) -> SideFrame:
        while True:
            parent = self._parents.setdefault(parent_id, _Parent(revision=self._revision))
            async with parent.lock:
                # A close without observers can retire this entry while open waits.
                if self._parents.get(parent_id) is not parent:
                    continue
                previous = parent.side
                if previous is not None:
                    if not fresh:
                        return self._frame(parent).model_copy(update={"accepted": False})
                    if previous.task is not None:
                        raise HarnessUiError("This side question is still running.", code="side_turn_conflict")
                try:
                    boundary = await pin()
                except BaseException:
                    if previous is None and not parent.listeners:
                        del self._parents[parent_id]
                    raise
                if previous is not None:
                    previous.closing = True
                    if previous.expire is not None:
                        previous.expire.cancel()
                    try:
                        await self._dispose_runner(previous)
                    except BaseException:
                        parent.side = None
                        self._publish(parent)
                        raise
                side = parent.side = SideSession(
                    prepare=boundary.prepare, forked_continuation_id=boundary.continuation_id
                )
                if question and question.strip():
                    self._send(parent_id, parent, side, question.strip(), accepted=True if fresh else None)
                else:
                    self._schedule_expiry(parent_id, side)
                    self._publish(parent, accepted=True if fresh else None)
                return self._frame(parent).model_copy(update={"accepted": True})

    async def send(self, parent_id: str, side_id: str, question: str) -> SideFrame:
        parent, side = self._select(parent_id, side_id)
        async with parent.lock:
            self._select(parent_id, side_id)
            self._send(parent_id, parent, side, question)
            return self._frame(parent)

    def _send(
        self, parent_id: str, parent: _Parent, side: SideSession, question: str, *, accepted: bool | None = None
    ) -> None:
        if side.closing or side.task is not None:
            raise HarnessUiError("This side question is still running.", code="side_turn_conflict")
        if not question.strip():
            raise HarnessUiError("Enter a side question.", code="side_input_empty")
        if side.expire is not None:
            side.expire.cancel()
            side.expire = None
        side.error = None
        turn_id = side.turn_id = f"turn-{uuid4().hex}"
        side.messages.extend((SideMessage(role="user", text=question), SideMessage(role="assistant", text="")))

        def emit(text: str) -> None:
            if parent.side is not side or side.closing or side.turn_id != turn_id:
                return
            side.append(text)
            self._publish(parent, text=text)

        async def run() -> None:
            try:
                await self._retire_disconnected_runner(side)
                if side.runner is None:
                    assert side.prepare is not None
                    side.runner = await side.prepare(side)
                await side.runner.send(question, emit)
            except asyncio.CancelledError:
                raise
            except HarnessUiError as exc:
                side.error = str(exc)
            except Exception:
                side.error = "The model could not answer this side question. Try again."
            finally:
                await self._retire_disconnected_runner(side)

        task = side.task = asyncio.create_task(run(), name=f"side-turn:{side.turn_id}")

        def done(_: asyncio.Task[None]) -> None:
            side.task = None
            side.turn_id = None
            if not side.closing:
                self._schedule_expiry(parent_id, side)
                self._publish(parent)

        task.add_done_callback(done)
        self._publish(parent, accepted=accepted)

    def _schedule_expiry(self, parent_id: str, side: SideSession) -> None:
        def expire() -> None:
            side.expiry_task = asyncio.create_task(self.close(parent_id, side.side_id, expiry=handle))

        handle = side.expire = asyncio.get_running_loop().call_later(_IDLE_SECONDS, expire)

    def _select(self, parent_id: str, side_id: str) -> tuple[_Parent, SideSession]:
        parent = self._parents.get(parent_id)
        if parent is None or (side := parent.side) is None or side.side_id != side_id:
            raise HarnessUiError("This side conversation has closed.", code="side_session_stale")
        return parent, side

    async def cancel(self, parent_id: str, side_id: str, turn_id: str) -> SideFrame:
        parent, side = self._select(parent_id, side_id)
        async with parent.lock:
            self._select(parent_id, side_id)
            if side.turn_id == turn_id and side.task is not None:
                await self._cancel_turn(side)
            return self._frame(parent)

    @staticmethod
    async def _dispose_runner(side: SideSession) -> None:
        # A settled turn or expiry callback may still hold the session itself.
        runner, side.runner = side.runner, None
        side.prepare = None
        if runner is not None and runner.close is not None:
            await runner.close()

    @staticmethod
    async def _retire_disconnected_runner(side: SideSession) -> None:
        runner = side.runner
        if runner is not None and runner.available is not None and not runner.available():
            side.runner = None
            if runner.close is not None:
                await runner.close()

    @staticmethod
    async def _cancel_turn(side: SideSession) -> None:
        task = side.task
        assert task is not None
        if side.runner is not None and side.runner.cancel is not None:
            from a13n_harness.acp import AcpError
            from acp import RequestError

            try:
                async with asyncio.timeout(_CANCEL_GRACE_SECONDS):
                    if await side.runner.cancel():
                        await asyncio.shield(task)
                        return
            except (AcpError, RequestError, TimeoutError, OSError):
                pass
        task.cancel()
        await asyncio.gather(task, return_exceptions=True)

    async def close(
        self, parent_id: str, side_id: str | None = None, *, expiry: asyncio.TimerHandle | None = None
    ) -> None:
        parent = self._parents.get(parent_id)
        if parent is None:
            return
        async with parent.lock:
            side = parent.side
            if (
                side is None
                or (side_id is not None and side_id != side.side_id)
                or (expiry is not None and expiry is not side.expire)
            ):
                return
            side.closing = True
            if side.expire is not None:
                side.expire.cancel()
            try:
                if side.task is not None:
                    await self._cancel_turn(side)
                await self._dispose_runner(side)
            finally:
                parent.side = None
                self._publish(parent)
                if not parent.listeners:
                    self._parents.pop(parent_id, None)

    async def shutdown(self) -> None:
        await asyncio.gather(*(self.close(parent_id) for parent_id in self._parents.copy()))


def native_runner(side: SideSession, prefix: PrefixSnapshot, *, prepared_turn: bool = False) -> SideRunner:
    model = prefix.model
    if model is None:
        raise HarnessUiError("The side prefix has no resolved model.", code="side_prefix_unavailable")
    history = list(prefix.messages)
    tail = history[-1] if history else None
    template = tail if prepared_turn and isinstance(tail, ModelRequest) else None
    if template is not None:
        history.pop()
    instructions = next(
        (
            message.instructions
            for message in reversed(prefix.messages)
            if isinstance(message, ModelRequest) and message.instructions is not None
        ),
        None,
    )
    first = True
    usage = ModelUsageBinding.standalone(source="side_question")

    async def send(question: str, emit: Callable[[str], None]) -> None:
        nonlocal first
        prompt = f"{SIDE_BOUNDARY}\n\n{question}" if first else question
        request = ModelRequest(parts=[UserPromptPart(prompt)], instructions=instructions)
        if first and template is not None:
            request = replace(template, parts=[*template.parts, *request.parts], conversation_id=None)

        messages = [*history, request]
        settings = prefix.detached_settings()
        context = ModelRequestContext(
            model=model,
            model_id=prefix.model_id,
            messages=messages,
            model_settings=settings,
            model_request_parameters=prefix.parameters,
        )
        metered = MeteredModel(context, usage, None)
        async with (
            metered,
            model_request_stream(
                metered, messages, model_settings=settings, model_request_parameters=prefix.parameters, instrument=False
            ) as stream,
        ):
            async for event in stream:
                if isinstance(event, PartStartEvent) and isinstance(event.part, TextPart):
                    emit(event.part.content)
                elif isinstance(event, PartDeltaEvent) and isinstance(event.delta, TextPartDelta):
                    emit(event.delta.content_delta)
            response = stream.get()
        side.cache_read_tokens = response.usage.cache_read_tokens
        if any(isinstance(part, ToolCallPart) for part in response.parts):
            notice = "Side questions use the inherited context. Local tools were not run."
            if side.messages[-1].text:
                notice = f"\n\n{notice}"
            emit(notice)
            parts = [part for part in response.parts if isinstance(part, TextPart)]
            response = replace(response, parts=[*parts, TextPart(notice)], provider_response_id=None)
        history.extend((request, response))
        first = False

    return SideRunner(send)


async def acp_side_runner(
    connect: AbstractAsyncContextManager[tuple[AcpSessionRuntime, tuple[str, ...]]],
) -> SideRunner:
    from a13n_harness.acp import AcpError, AcpRunBinding
    from acp import schema

    ready: asyncio.Future[tuple[AcpSessionRuntime, tuple[str, ...]]] = asyncio.get_running_loop().create_future()
    closed = asyncio.Event()

    async def own_connection() -> None:
        try:
            async with connect as (runtime, prior_context):
                ready.set_result((runtime, prior_context))
                await closed.wait()
        except Exception as exc:
            if not ready.done():
                ready.set_exception(exc)
        finally:
            if not ready.done():
                ready.cancel()

    owner = asyncio.create_task(own_connection(), name="acp-side-connection")
    try:
        runtime, prior_context = await asyncio.shield(ready)
    except BaseException:
        owner.cancel()
        await asyncio.gather(owner, return_exceptions=True)
        raise

    first = True

    async def send(question: str, emit: Callable[[str], None]) -> None:
        nonlocal first

        def update(value: AcpUpdate) -> None:
            if isinstance(value, schema.AgentMessageChunk) and isinstance(value.content, schema.TextContentBlock):
                emit(value.content.text)

        try:
            await runtime.prompt(
                [schema.TextContentBlock(text=question)],
                binding=AcpRunBinding(on_update=update, files_enabled=False, terminals_enabled=False),
                context=(SIDE_BOUNDARY, *prior_context) if first else (),
            )
        except AcpError as exc:
            raise HarnessUiError(str(exc), code=exc.code) from exc
        first = False

    async def close() -> None:
        closed.set()
        await owner

    return SideRunner(send, close, runtime.cancel, available=lambda: runtime.connected)
