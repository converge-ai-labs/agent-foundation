"""Exercise proxy routing over loopback sockets, not injected mock transports."""

from __future__ import annotations

import asyncio
import gc
import os
from collections.abc import AsyncGenerator
from contextlib import aclosing, asynccontextmanager
from contextvars import ContextVar
from types import TracebackType
from weakref import ref

import httpx2
import pytest
from a13n_harness import RunConfiguration
from a13n_harness.models import ModelHttpRetryConfig, create_model_http_client
from a13n_harness.providers.model.credentials import ApiKeyCredential
from a13n_harness.providers.model.routes import build_api_key_model
from pydantic_ai import RunContext, RunUsage
from pydantic_ai._run_context import get_current_run_context, set_current_run_context
from pydantic_ai.messages import ModelRequest, UserPromptPart
from pydantic_ai.models import ModelRequestParameters
from pydantic_ai.models.test import TestModel

pytestmark = pytest.mark.anyio


@pytest.fixture(autouse=True)
def isolated_proxy_environment(monkeypatch: pytest.MonkeyPatch) -> None:
    for key in tuple(os.environ):
        if key.lower() in {"http_proxy", "https_proxy", "all_proxy", "no_proxy", "request_method"}:
            monkeypatch.delenv(key)


@asynccontextmanager
async def _http_endpoint(
    *, statuses: tuple[int, ...] = (200,), body: bytes = b"ok", body_gate: asyncio.Event | None = None
) -> AsyncGenerator[tuple[str, list[bytes]]]:
    requests: list[bytes] = []

    async def respond(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        try:
            async with asyncio.timeout(5):
                headers = await reader.readuntil(b"\r\n\r\n")
                content_length = next(
                    (
                        int(line.split(b":", 1)[1])
                        for line in headers.split(b"\r\n")
                        if line.lower().startswith(b"content-length:")
                    ),
                    0,
                )
                request_body = await reader.readexactly(content_length)
                requests.append(headers + request_body)
                status = statuses[min(len(requests) - 1, len(statuses) - 1)]
                response_headers = (
                    f"HTTP/1.1 {status} Test\r\nContent-Length: {len(body)}\r\n"
                    "Content-Type: application/json\r\nRetry-After: 0\r\nConnection: close\r\n\r\n"
                ).encode()
                if body_gate is not None:
                    writer.write(response_headers)
                    await writer.drain()
                    await body_gate.wait()
                    writer.write(body)
                else:
                    writer.write(response_headers + body)
                await writer.drain()
        finally:
            writer.close()
            await writer.wait_closed()

    async with asyncio.TaskGroup() as tasks:
        server = await asyncio.start_server(
            lambda reader, writer: tasks.create_task(respond(reader, writer)), "127.0.0.1", 0
        )
        async with server:
            yield f"http://127.0.0.1:{server.sockets[0].getsockname()[1]}", requests


@pytest.mark.parametrize("proxied", [False, True])
@pytest.mark.parametrize("retry", [None, ModelHttpRetryConfig(attempts=1)])
async def test_streaming_model_http_timers_do_not_retain_run_context(monkeypatch, proxied, retry):
    loop = asyncio.get_running_loop()
    body_gate = asyncio.Event()
    # Keep cancelled client timeouts behind a live handle, without changing
    # the loop's scheduler. The server delays the body until headers arrive.
    earlier = loop.call_later(60, lambda: None)
    try:
        async with _http_endpoint(body=b"streamed", body_gate=body_gate) as (endpoint, requests):
            url = f"{endpoint}/model"
            if proxied:
                monkeypatch.setenv("http_proxy", endpoint)
                url = "http://model.invalid/model"
            async with create_model_http_client(
                timeout=600, retry=retry, configuration=RunConfiguration(private_network_access="allow_local")
            ) as client:
                run = RunContext(deps=None, model=TestModel(), usage=RunUsage())
                run_ref = ref(run)
                try:
                    async with asyncio.timeout(5):
                        with set_current_run_context(run):
                            async with client.stream("POST", url, content=b"request") as response:
                                body_gate.set()
                                assert get_current_run_context() is run
                                assert b"".join([chunk async for chunk in response.aiter_bytes()]) == b"streamed"
                                assert get_current_run_context() is run
                finally:
                    body_gate.set()
                assert len(requests) == 1 and requests[0].endswith(b"request")
                del run
                gc.collect()
                assert run_ref() is None
    finally:
        earlier.cancel()


async def test_model_io_clears_run_only_on_the_calling_task_until_stream_cleanup():
    task = asyncio.current_task()
    ambient = ContextVar("model-http-test", default=None)
    stages = []

    def observe(stage: str) -> None:
        assert asyncio.current_task() is task
        assert ambient.get() == "preserved"
        assert get_current_run_context() is None
        stages.append(stage)

    class Stream(httpx2.AsyncByteStream):
        def __aiter__(self):
            observe("iterate")
            return self.chunks()

        async def chunks(self):
            try:
                observe("read")
                yield b"first"
                pytest.fail("Consumer should stop after the first chunk")
            finally:
                observe("iterator cleanup")

        async def aclose(self):
            observe("close")

    async def respond(_request):
        observe("send")
        return httpx2.Response(200, stream=Stream())

    with set_current_run_context(RunContext(deps=None, model=TestModel(), usage=RunUsage())):
        run = get_current_run_context()
        token = ambient.set("preserved")
        try:
            async with create_model_http_client(transport=httpx2.MockTransport(respond), retry=None) as client:
                async with client.stream("GET", "https://model.invalid/model") as response:
                    async with aclosing(response.aiter_raw()) as chunks:
                        assert await anext(chunks) == b"first"
                        assert get_current_run_context() is run
                assert get_current_run_context() is run
        finally:
            ambient.reset(token)
    assert stages == ["send", "iterate", "read", "iterator cleanup", "close"]


@pytest.mark.parametrize("variable", ["http_proxy", "HTTP_PROXY", "all_proxy", "ALL_PROXY"])
async def test_http_proxy_environment(monkeypatch: pytest.MonkeyPatch, variable: str) -> None:
    async with _http_endpoint() as (proxy, requests):
        monkeypatch.setenv(variable, proxy)
        async with create_model_http_client() as client:
            response = await client.get("http://model.invalid/v1/models")
        assert response.text == "ok"
        assert requests[0].startswith(b"GET http://model.invalid/v1/models HTTP/1.1\r\n")


@pytest.mark.parametrize("variable", ["https_proxy", "HTTPS_PROXY", "all_proxy", "ALL_PROXY"])
async def test_https_proxy_environment_uses_connect(monkeypatch: pytest.MonkeyPatch, variable: str) -> None:
    # Reject the tunnel deliberately: observing CONNECT proves proxy selection
    # without external DNS, credentials or disabling TLS certificate validation.
    async with _http_endpoint(statuses=(502,)) as (proxy, requests):
        monkeypatch.setenv(variable, proxy)
        async with create_model_http_client() as client:
            with pytest.raises(httpx2.ProxyError):
                await client.get("https://model.invalid/v1/models")
        assert len(requests) == 1
        assert requests[0].startswith(b"CONNECT model.invalid:443 HTTP/1.1\r\n")


@pytest.mark.parametrize("variable", ["no_proxy", "NO_PROXY"])
@pytest.mark.parametrize("bypass", ["127.0.0.1", "*"])
async def test_no_proxy_uses_direct_transport_with_retries(
    monkeypatch: pytest.MonkeyPatch, variable: str, bypass: str
) -> None:
    async with _http_endpoint() as (proxy, proxy_requests), _http_endpoint(statuses=(503, 200)) as (origin, requests):
        monkeypatch.setenv("http_proxy", proxy)
        monkeypatch.setenv(variable, bypass)
        async with create_model_http_client(
            configuration=RunConfiguration(private_network_access="allow_local")
        ) as client:
            response = await client.get(f"{origin}/model")
        assert response.status_code == 200
        assert len(requests) == 2
        assert requests[0].startswith(b"GET /model HTTP/1.1\r\n")
        assert not proxy_requests


async def test_environment_proxy_precedence(monkeypatch: pytest.MonkeyPatch) -> None:
    async with _http_endpoint() as (preferred, requests), _http_endpoint() as (fallback, unused):
        monkeypatch.setenv("all_proxy", fallback)
        monkeypatch.setenv("HTTP_PROXY", fallback)
        monkeypatch.setenv("http_proxy", preferred)
        async with create_model_http_client() as client:
            await client.get("http://model.invalid/model")
        assert len(requests) == 1
        assert not unused


async def test_proxy_retries_preserve_request_body_and_authentication(monkeypatch: pytest.MonkeyPatch) -> None:
    async with _http_endpoint(statuses=(503, 200)) as (proxy, requests):
        monkeypatch.setenv("http_proxy", proxy.replace("://", "://user:password@"))
        async with create_model_http_client() as client:
            response = await client.post("http://model.invalid/model", content=b'{"prompt":"hello"}')
        assert response.status_code == 200
        assert len(requests) == 2
        assert requests[0] == requests[1]
        assert b"Proxy-Authorization: Basic dXNlcjpwYXNzd29yZA==\r\n" in requests[0]
        assert requests[0].endswith(b'{"prompt":"hello"}')


@pytest.mark.parametrize("retry", [None, ModelHttpRetryConfig(attempts=2)])
async def test_proxy_retry_disable_and_exhaustion(
    monkeypatch: pytest.MonkeyPatch, retry: ModelHttpRetryConfig | None
) -> None:
    async with _http_endpoint(statuses=(503,)) as (proxy, requests):
        monkeypatch.setenv("http_proxy", proxy)
        async with create_model_http_client(retry=retry) as client:
            if retry is None:
                response = await client.get("http://model.invalid/model")
                assert response.status_code == 503
            else:
                with pytest.raises(httpx2.HTTPStatusError):
                    await client.get("http://model.invalid/model")
        assert len(requests) == (retry.attempts if retry else 1)


@pytest.mark.parametrize("retry", [None, ModelHttpRetryConfig(attempts=1)])
async def test_custom_transport_keeps_routing_control(
    monkeypatch: pytest.MonkeyPatch, retry: ModelHttpRetryConfig | None
) -> None:
    async with _http_endpoint() as (proxy, requests):
        monkeypatch.setenv("all_proxy", proxy)
        transport = httpx2.MockTransport(lambda request: httpx2.Response(200, text="custom"))
        async with create_model_http_client(transport=transport, retry=retry) as client:
            response = await client.get("https://model.invalid/model")
        assert response.text == "custom"
        assert not requests


@pytest.mark.parametrize("context_manager", [False, True])
async def test_client_closes_direct_and_proxy_transports(
    monkeypatch: pytest.MonkeyPatch, context_manager: bool
) -> None:
    closed: list[httpx2.AsyncHTTPTransport] = []
    original_close = httpx2.AsyncHTTPTransport.aclose
    original_exit = httpx2.AsyncHTTPTransport.__aexit__

    async def close(transport: httpx2.AsyncHTTPTransport) -> None:
        closed.append(transport)
        await original_close(transport)

    async def exit_transport(
        transport: httpx2.AsyncHTTPTransport,
        exc_type: type[BaseException] | None,
        exc_value: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        closed.append(transport)
        await original_exit(transport, exc_type, exc_value, traceback)

    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "aclose", close)
    monkeypatch.setattr(httpx2.AsyncHTTPTransport, "__aexit__", exit_transport)
    async with _http_endpoint() as (proxy, _requests):
        monkeypatch.setenv("http_proxy", proxy)
        monkeypatch.setenv("https_proxy", proxy)
        client = create_model_http_client()
        if context_manager:
            async with client:
                await client.get("http://model.invalid/model")
        else:
            try:
                await client.get("http://model.invalid/model")
            finally:
                await client.aclose()
        assert client.is_closed
        assert len(closed) == len({id(transport) for transport in closed}) == 3


async def test_native_model_reentry_recreates_proxy_client(monkeypatch: pytest.MonkeyPatch) -> None:
    body = (
        b'{"id":"test","model":"test","object":"chat.completion","created":0,'
        b'"choices":[{"index":0,"message":{"role":"assistant","content":"done"},"finish_reason":"stop"}]}'
    )
    async with _http_endpoint(body=body) as (proxy, requests):
        monkeypatch.setenv("http_proxy", proxy)
        model = await build_api_key_model(
            "openai-chat:test", ApiKeyCredential(api_key="fixture"), base_url="http://127.0.0.1:1/v1"
        )
        assert model.provider is not None
        clients: list[httpx2.AsyncClient] = []
        for _ in range(2):
            async with model:
                client = model.provider._own_http_client
                assert isinstance(client, httpx2.AsyncClient)
                clients.append(client)
                response = await model.request(
                    [ModelRequest(parts=[UserPromptPart(content="hello")])], None, ModelRequestParameters()
                )
                assert response.text == "done"
            assert client.is_closed
        assert clients[0] is not clients[1]
        assert len(requests) == 2
        assert all(
            request.startswith(b"POST http://127.0.0.1:1/v1/chat/completions HTTP/1.1\r\n") for request in requests
        )
