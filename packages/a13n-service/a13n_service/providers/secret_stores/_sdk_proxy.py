"""One helper's exact-origin, CONNECT-only tunnel for Bitwarden's HTTPS clients."""

import asyncio
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from urllib.parse import urlsplit

from a13n_harness.providers.endpoint_policy import EndpointPolicyError
from a13n_harness.providers.ssrf import resolve_and_validate_ips

from a13n_service.providers.secret_stores.definition import BackendContext, SecretStoreError

_HEADER_LIMIT = 8192
_CONNECTIONS = 4


@asynccontextmanager
async def bitwarden_proxy(
    context: BackendContext, origins: tuple[str, str], *, configured: bool = False
) -> AsyncIterator[str]:
    targets: dict[str, tuple[str, str, int]] = {}
    for origin in origins:
        address = urlsplit(origin)
        host = address.hostname
        if host is None or address.scheme != "https":
            raise SecretStoreError("secret_store_endpoint_denied")
        port = address.port or 443
        name = f"[{host}]" if ":" in host else host
        targets[f"{name}:{port}"] = origin, host, port

    handlers: set[asyncio.Task[None]] = set()
    closing = False

    def accept(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        if closing or len(handlers) >= _CONNECTIONS:
            writer.close()
            return
        task = asyncio.create_task(_tunnel(context, targets, reader, writer, configured=configured))
        handlers.add(task)
        task.add_done_callback(handlers.discard)

    try:
        listener = await asyncio.start_server(accept, "127.0.0.1", 0, limit=_HEADER_LIMIT)
    except OSError:
        raise SecretStoreError("secret_store_unavailable", retryable=True) from None
    try:
        yield f"http://127.0.0.1:{listener.sockets[0].getsockname()[1]}"
    finally:
        closing = True
        listener.close()
        tasks = tuple(handlers)
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        await listener.wait_closed()


async def _tunnel(
    context: BackendContext,
    targets: dict[str, tuple[str, str, int]],
    client: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    *,
    configured: bool,
) -> None:
    upstream = None
    connected = False
    try:
        async with asyncio.timeout(context.operation_seconds):
            headers = await client.readuntil(b"\r\n\r\n")
            method, authority, version = headers.partition(b"\r\n")[0].decode("ascii").split(" ")
            if method != "CONNECT" or version not in {"HTTP/1.0", "HTTP/1.1"} or authority not in targets:
                raise ValueError
            origin, host, port = targets[authority]
            policy = context.endpoint_policy(origin, configured=configured)
            await policy.validate(origin)
            ips = await resolve_and_validate_ips(
                host, private_network_access=policy.effective_private_network_access, timeout=context.operation_seconds
            )
            for index, ip in enumerate(ips):
                try:
                    patched, upstream = await asyncio.open_connection(ip, port, limit=_HEADER_LIMIT)
                    break
                except OSError:
                    if index == len(ips) - 1:
                        raise
            if upstream is None:
                raise OSError
            writer.write(b"HTTP/1.1 200 Connection Established\r\n\r\n")
            await writer.drain()
            connected = True
            await _exchange(client, writer, patched, upstream)
    except (EndpointPolicyError, OSError, ValueError, asyncio.IncompleteReadError, asyncio.LimitOverrunError):
        if not connected and not writer.is_closing():
            writer.write(b"HTTP/1.1 403 Forbidden\r\nContent-Length: 0\r\nConnection: close\r\n\r\n")
    finally:
        writer.close()
        if upstream is not None:
            upstream.close()


async def _exchange(
    client: asyncio.StreamReader,
    writer: asyncio.StreamWriter,
    source: asyncio.StreamReader,
    upstream: asyncio.StreamWriter,
) -> None:
    async def copy(reader: asyncio.StreamReader, target: asyncio.StreamWriter) -> None:
        while data := await reader.read(32 * 1024):
            target.write(data)
            await target.drain()

    tasks = (asyncio.create_task(copy(client, upstream)), asyncio.create_task(copy(source, writer)))
    try:
        await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    finally:
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
