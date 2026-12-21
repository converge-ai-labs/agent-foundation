"""Cancellable subprocess for one background display migration."""

from __future__ import annotations

import os
import sys
from contextlib import AsyncExitStack, suppress

from a13n_harness.providers.environment.direct_local.processes import NativeProcessTrees
from anyio import CancelScope
from pydantic import TypeAdapter

from a13n_harness_ui.settings import StorageSettings
from a13n_harness_ui.storage.objects import ObjectRef

type Result = tuple[ObjectRef, ObjectRef | None, int]
_REQUEST = TypeAdapter(tuple[StorageSettings, ObjectRef, str])
_RESPONSE = TypeAdapter(Result | None)


async def build_sidecar_in_worker(settings: StorageSettings, ref: ObjectRef, thread_id: str) -> Result:
    trees = NativeProcessTrees(terminate_grace_seconds=0.25)
    resources = AsyncExitStack()
    process = None
    try:
        # Register ownership before cancellation can interrupt worker startup.
        with CancelScope(shield=True):
            process = await resources.enter_async_context(
                trees.open_pipes((sys.executable, "-P", "-m", __name__), settings.data_root, dict(os.environ))
            )
        assert process is not None and process.stdin is not None and process.stdout is not None
        process.stdin.write(_REQUEST.dump_json((settings, ref, thread_id)) + b"\n")
        await process.stdin.drain()
        response = await process.stdout.readline()
        if not response:
            raise RuntimeError("Display migration worker exited without a result")
        result = _RESPONSE.validate_json(response)
        if result is None:
            raise ValueError("Invalid display source")
        return result
    finally:
        with CancelScope(shield=True):
            try:
                await resources.aclose()
            finally:
                if process is not None:
                    # The native owner has settled the tree and stopped its readers.
                    # Drain through EOF: waiting for root exit alone can leave pipes open.
                    await process.communicate()
                    assert process.stdin is not None
                    with suppress(ConnectionError):
                        await process.stdin.wait_closed()


def _main() -> None:
    from a13n_harness_ui.display_reader import _build_sidecar

    try:
        result = _build_sidecar(*_REQUEST.validate_json(sys.stdin.buffer.readline()))
    except ValueError:
        result = None
    sys.stdout.buffer.write(_RESPONSE.dump_json(result) + b"\n")
    sys.stdout.buffer.flush()


if __name__ == "__main__":
    _main()
