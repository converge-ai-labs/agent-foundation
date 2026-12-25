"""Same-origin duplex WebSocket for a single Live Computer owner."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Callable
from contextlib import suppress
from typing import Annotated, Literal

from a13n_harness.environment.models import EnvironmentError
from a13n_harness.errors import HarnessError
from a13n_logging import get_logger
from anyio import CancelScope, create_memory_object_stream, create_task_group, fail_after
from pydantic import Field, TypeAdapter, ValidationError
from pydantic_ai.exceptions import AgentRunError, UserError
from pydantic_ai.realtime import RealtimeError
from starlette.websockets import WebSocket, WebSocketDisconnect

from a13n_harness_ui.computer import ComputerRun, ComputerService, ComputerStart, ComputerSwitch
from a13n_harness_ui.errors import HarnessUiError
from a13n_harness_ui.interactive_transport import InteractiveOutput, authenticate_interactive, receive_text
from a13n_harness_ui.surfaces import SurfaceModel


class Text(SurfaceModel):
    type: Literal["text"]
    text: str = Field(min_length=1, max_length=16_384)


class Interrupt(SurfaceModel):
    type: Literal["interrupt"]
    played_bytes: int | None = Field(default=None, ge=0)


class Control(SurfaceModel):
    type: Literal["yield", "stop"]


_COMMAND = TypeAdapter(Annotated[ComputerSwitch | Text | Interrupt | Control, Field(discriminator="type")])


async def _run_commands(
    run: ComputerRun,
    messages: AsyncIterator[str | bytes],
    output: InteractiveOutput,
    clear_audio: Callable[[], None],
) -> None:
    async for message in messages:
        if isinstance(message, bytes):
            if len(message) % 2 or len(message) > 64 * 1024:
                await output.send_json(
                    {"type": "error", "code": "computer_audio_frame", "message": "Expected bounded PCM16 audio."}
                )
            elif message:
                await run.stream.send_audio(message)
            continue
        try:
            command = _COMMAND.validate_json(message)
            if isinstance(command, ComputerSwitch):
                await run.configure(command)
                await output.send_json(run.state())
            elif isinstance(command, Text):
                if command.text.strip():
                    await run.send_text(command.text)
            elif isinstance(command, Interrupt):
                await run.stream.barge_in(played_bytes=command.played_bytes)
                clear_audio()
                await output.send_json({"type": "interrupted"})
            elif command.type == "yield":
                await run.yield_control()
                await output.send_json(run.state())
            else:
                await run.stream.close()
                return
        except RealtimeError as error:
            if not isinstance(command, (Text, Interrupt)) or not run.stream.is_reconnecting_send(error):
                raise
            await output.send_json(
                {
                    "type": "error",
                    "code": "delivery_unconfirmed",
                    "message": "The provider is reconnecting. Command delivery is unconfirmed.",
                }
            )
        except HarnessUiError as error:
            await output.send_json({"type": "error", "code": error.code, "message": str(error)})
        except ValidationError:
            await output.send_json(
                {"type": "error", "code": "computer_command_invalid", "message": "Invalid Live Computer command."}
            )


async def _run(session: ComputerRun, messages: AsyncIterator[str | bytes], output: InteractiveOutput) -> None:
    pending_audio: asyncio.Queue[bytes] = asyncio.Queue(maxsize=16)

    def clear_audio() -> None:
        while not pending_audio.empty():
            pending_audio.get_nowait()

    def emit_audio(frame: bytes) -> None:
        with suppress(asyncio.QueueFull):
            pending_audio.put_nowait(frame)

    part_audio = session.audio_output and session.stream.relay_part_audio(emit_audio)

    async def audio() -> None:
        if part_audio:
            while True:
                await output.send_binary(await pending_audio.get())
        else:
            async for frame in session.stream.stream_audio():
                await output.send_binary(frame)

    async def native() -> None:
        while True:
            overlay, event = await session.native_events.get()
            if await session.handle_native_event(overlay, event):
                if event == "stop":
                    return
                await output.send_json(session.state())

    async with create_task_group() as group:
        await output.send_json(session.state())
        group.start_soon(_run_commands, session, messages, output, clear_audio)
        group.start_soon(session.watch_capture)
        group.start_soon(native)
        if session.audio_output:
            group.start_soon(audio)
        await session.observe(output.send_json, clear_audio)
        group.cancel_scope.cancel()


async def computer_socket(
    socket: WebSocket, *, service: ComputerService, api_key: str | None, local_owner: Callable[[WebSocket], bool]
) -> None:
    if not await authenticate_interactive(socket, api_key):
        return
    output = InteractiveOutput(socket)
    try:
        with fail_after(10):
            selection = ComputerStart.model_validate_json(await receive_text(socket, limit=2048))
    except WebSocketDisconnect:
        return
    except (TimeoutError, ValueError, ValidationError):
        await output.close(4400, "Expected Live Computer start")
        return

    async def execute(messages: AsyncIterator[str | bytes]) -> None:
        try:
            async with service.open(selection, local_owner=local_owner(socket)) as session:
                await _run(session, messages, output)
            await output.send_json({"type": "stopped"})
        except* WebSocketDisconnect:
            pass
        except* HarnessUiError as errors:
            error = errors.exceptions[0]
            if isinstance(error, HarnessUiError) and not output.closed:
                await output.send_json({"type": "failed", "code": error.code, "message": str(error)})
        except* (
            HarnessError,
            EnvironmentError,
            AgentRunError,
            UserError,
            RealtimeError,
            OSError,
            TimeoutError,
        ) as errors:
            error = errors.exceptions[0]
            get_logger(__name__).warning(
                "Live Computer session failed",
                extra={
                    "error_type": type(error).__name__,
                    "error_code": error.code if isinstance(error, (HarnessError, EnvironmentError)) else None,
                },
            )
            if not output.closed:
                await output.send_json(
                    {
                        "type": "failed",
                        "code": "computer_session_failed",
                        "message": "Live Computer disconnected. Check the model and desktop connection.",
                    }
                )
        finally:
            with CancelScope(shield=True), suppress(WebSocketDisconnect):
                await output.close()
            group.cancel_scope.cancel()

    sender, receiver = create_memory_object_stream[str | bytes](16)
    async with sender, receiver, create_task_group() as group:
        group.start_soon(execute, receiver)
        while not output.closed:
            frame = await socket.receive()
            if frame["type"] == "websocket.disconnect":
                group.cancel_scope.cancel()
                break
            message = frame.get("bytes") if frame.get("bytes") is not None else frame.get("text")
            if isinstance(message, (str, bytes)) and len(message) <= 64 * 1024:
                await sender.send(message)
            else:
                group.cancel_scope.cancel()
                break
