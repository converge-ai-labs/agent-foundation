"""Short event-loop-local exclusion for selected checkpoint reads and replacement."""

from collections.abc import AsyncGenerator
from contextlib import asynccontextmanager
from pathlib import Path

from a13n_harness_ui.local_lock import local_lock


@asynccontextmanager
async def checkpoint_lock(root: Path, key: str) -> AsyncGenerator[None]:
    """Coordinate local file use; SQLite owns durable compare-and-select."""
    async with local_lock(root, key):
        yield
