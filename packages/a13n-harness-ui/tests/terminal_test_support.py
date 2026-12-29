"""Lifecycle for prompt_toolkit applications driven by synthetic terminal input."""

from __future__ import annotations

import asyncio
from contextlib import suppress

from prompt_toolkit.application import Application


async def start_terminal(app: Application[None]) -> asyncio.Task[None]:
    started = asyncio.get_running_loop().create_future()
    task = asyncio.create_task(
        app.run_async(pre_run=lambda: started.set_result(None), set_exception_handler=False, handle_sigint=False)
    )
    try:
        done, _ = await asyncio.wait((started, task), timeout=5, return_when=asyncio.FIRST_COMPLETED)
        if task in done:
            await task  # Surface a startup exception instead of waiting for input that cannot arrive.
            raise RuntimeError("Terminal exited before startup")
        if started not in done:
            raise TimeoutError("Terminal did not start")
        return task
    except BaseException:
        task.cancel()
        with suppress(asyncio.CancelledError):
            await asyncio.wait_for(task, 5)
        raise


async def stop_terminal(app: Application[None], task: asyncio.Task[None]) -> None:
    if app.is_running and not app.is_done:
        app.exit()
    await asyncio.wait_for(task, 5)
