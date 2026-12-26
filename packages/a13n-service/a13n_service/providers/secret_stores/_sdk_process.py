"""Bounded JSON exchange with a disposable native SDK process."""

import asyncio
import json
import os
import sys
from contextlib import nullcontext, suppress
from typing import Any, cast, get_args

from a13n_service.providers.secret_stores._http import MAX_BYTES, object_json
from a13n_service.providers.secret_stores._sdk_proxy import bitwarden_proxy
from a13n_service.providers.secret_stores.definition import BackendContext, SecretErrorCode, SecretStoreError

_RESOLVE_SLOTS = asyncio.Semaphore(8)
_PROBE_SLOTS = asyncio.Semaphore(2)
_WORKER = "a13n_service.providers.secret_stores._sdk_worker"
_CODES = frozenset(get_args(SecretErrorCode))
_RETRYABLE = frozenset({"secret_store_timeout", "secret_store_unavailable"})


def _environment(proxy: str | None) -> dict[str, str]:
    # Windows needs its system root for native DLL discovery. Do not inherit proxy, credential, or Python variables.
    env: dict[str, str] = {}
    if sys.platform == "win32" and (root := os.getenv("SystemRoot")):
        env["SystemRoot"] = root
    if proxy is not None:
        env["HTTPS_PROXY"] = proxy
    return env


async def _read(stream: asyncio.StreamReader, *, capture: bool) -> bytes:
    size = 0
    data = bytearray()
    while chunk := await stream.read(min(16 * 1024, MAX_BYTES + 1 - size)):
        size += len(chunk)
        if size > MAX_BYTES:
            raise SecretStoreError("secret_format_invalid")
        if capture:
            data.extend(chunk)
    return bytes(data)


async def _exchange(process: asyncio.subprocess.Process, payload: bytes) -> bytes:
    stdin = process.stdin
    assert stdin is not None and process.stdout is not None and process.stderr is not None

    async def write() -> None:
        try:
            stdin.write(payload)
            await stdin.drain()
        finally:
            stdin.close()

    tasks = (
        asyncio.create_task(write()),
        asyncio.create_task(_read(process.stdout, capture=True)),
        asyncio.create_task(_read(process.stderr, capture=False)),
    )
    try:
        _, stdout, _ = await asyncio.gather(*tasks)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
    if await process.wait() != 0:
        raise SecretStoreError("secret_store_unavailable", retryable=True)
    return stdout


async def _kill_and_wait(spawn: asyncio.Task[asyncio.subprocess.Process]) -> None:
    try:
        process = await spawn
    except OSError:
        return
    if process.returncode is None:
        with suppress(ProcessLookupError):
            process.kill()
    # Drain after killing, so subprocess pipe backpressure cannot prevent process.wait() from completing.
    if process.stdout is not None and process.stderr is not None:

        async def discard(stream: asyncio.StreamReader) -> None:
            while await stream.read(16 * 1024):
                pass

        await asyncio.gather(discard(process.stdout), discard(process.stderr), process.wait())
    else:
        await process.wait()


async def _reap(spawn: asyncio.Task[asyncio.subprocess.Process]) -> None:
    cleanup = asyncio.create_task(_kill_and_wait(spawn))
    cancelled = False
    while not cleanup.done():
        try:
            await asyncio.shield(cleanup)
        except asyncio.CancelledError:
            cancelled = True
    cleanup.result()
    if cancelled:
        raise asyncio.CancelledError


async def _run(payload: bytes, proxy: str | None) -> bytes:
    spawn = asyncio.create_task(
        asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            _WORKER,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=_environment(proxy),
        )
    )
    try:
        return await _exchange(await asyncio.shield(spawn), payload)
    finally:
        await _reap(spawn)


async def run_worker(
    context: BackendContext,
    request: dict[str, Any],
    *,
    origins: tuple[str, str] | None = None,
    configured: bool = False,
) -> str | None:
    payload = json.dumps(request, ensure_ascii=True, separators=(",", ":")).encode()
    if len(payload) > MAX_BYTES:
        raise SecretStoreError("secret_format_invalid")
    slots = _PROBE_SLOTS if request.get("item_id") is None else _RESOLVE_SLOTS
    proxy_context = (
        bitwarden_proxy(context, origins, configured=configured) if origins is not None else nullcontext(None)
    )
    try:
        async with asyncio.timeout(context.operation_seconds), slots, proxy_context as proxy:
            response = object_json(await _run(payload, proxy))
    except TimeoutError:
        raise SecretStoreError("secret_store_timeout", retryable=True) from None
    except OSError:
        raise SecretStoreError("secret_store_unavailable", retryable=True) from None
    if set(response) == {"value"} and (response["value"] is None or isinstance(response["value"], str)):
        return response["value"]
    code = response.get("error")
    if set(response) == {"error"} and isinstance(code, str) and code in _CODES:
        raise SecretStoreError(cast(SecretErrorCode, code), retryable=code in _RETRYABLE)
    raise SecretStoreError("secret_format_invalid")
