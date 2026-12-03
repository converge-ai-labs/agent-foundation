"""Private X11 display geometry; also shipped in the standalone Browser runtime."""

from __future__ import annotations

import asyncio
import re
from collections.abc import Awaitable, Callable
from contextlib import suppress


class RandrDisplay:
    def __init__(self, command: Callable[..., Awaitable[str]]) -> None:
        self.command = command
        self.output = ""
        self.modes: set[str] = set()

    async def measure(self) -> tuple[int, int]:
        text = await self.command("--query")
        output = re.search(r"^(\S+) connected(?:\s|$)", text, re.MULTILINE)
        dimensions = re.search(r"\bcurrent (\d+) x (\d+),", text)
        if output is None or dimensions is None:
            raise RuntimeError("The private display did not report an active RandR output.")
        self.output = output[1]
        return int(dimensions[1]), int(dimensions[2])

    async def prune(self, keep: str) -> None:
        for mode in sorted(self.modes - {keep}):
            with suppress(RuntimeError):
                await self.command("--delmode", self.output, mode)
            try:
                await self.command("--rmmode", mode)
            except RuntimeError:
                continue
            self.modes.discard(mode)

    async def resize(
        self, width: int, height: int, *, authorize_write: Callable[[], None] | None = None
    ) -> tuple[int, int]:
        before = await self.measure()
        if before == (width, height):
            return before
        mode = f"a13n-{width}x{height}"
        previous = f"a13n-{before[0]}x{before[1]}"
        await self.prune(previous)
        if mode not in self.modes:
            clock = (width + 24) * (height + 3) * 60 / 1_000_000
            await self.command(
                "--newmode",
                mode,
                f"{clock:.6f}",
                *(
                    str(n)
                    for n in (width, width + 8, width + 16, width + 24, height, height + 1, height + 2, height + 3)
                ),
            )
            self.modes.add(mode)
        try:
            await self.command("--addmode", self.output, mode)
            if authorize_write is not None:
                authorize_write()
            await self.command("--output", self.output, "--mode", mode)
            async with asyncio.timeout(2):
                while (actual := await self.measure()) != (width, height):
                    await asyncio.sleep(0.05)
        except (RuntimeError, TimeoutError):
            # The switch can take effect despite a failed readback. Keep any active mode.
            with suppress(RuntimeError, TimeoutError):
                actual = await self.measure()
                await self.prune(f"a13n-{actual[0]}x{actual[1]}")
            raise
        await self.prune(mode)
        return actual
