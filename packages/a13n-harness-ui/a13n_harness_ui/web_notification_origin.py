"""WebUI-only request dependency for browser notification attribution."""

from collections.abc import AsyncIterator
from typing import Annotated

from fastapi import Header

from a13n_harness_ui.notification_origin import BrowserId, notification_origin


async def browser_submission(
    x_harness_browser: Annotated[BrowserId | None, Header()] = None,
) -> AsyncIterator[None]:
    """Apply a browser's routing label only on routes that can initiate work."""
    with notification_origin(x_harness_browser):
        yield
