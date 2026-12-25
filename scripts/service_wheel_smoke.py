"""Run with python -I from the Service wheel's isolated installation."""

from __future__ import annotations

import asyncio
import subprocess
import time
from http.client import HTTPConnection
from importlib.metadata import version
from typing import TYPE_CHECKING
from uuid import uuid4

if TYPE_CHECKING:
    from a13n_harness.providers.endpoint_policy import EndpointPolicy

PAGE_SIZE = 4096
DEVICE_ID = "service-wheel-smoke"
LOOPBACK_HOST = "127.0.0.1"


def docker(*args: str) -> str:
    result = subprocess.run(["docker", *args], check=False, capture_output=True, text=True, timeout=180)
    if result.returncode:
        raise RuntimeError(f"docker {' '.join(args)} failed: {result.stderr.strip()}")
    return result.stdout.strip()


def wait_for_envd(port: int) -> None:
    # Docker can accept connections before Envd listens. Check the unauthenticated
    # HTTP endpoint directly, without proxy settings or retries on authenticated EIP.
    deadline = time.monotonic() + 30
    while (remaining := deadline - time.monotonic()) > 0:
        connection = HTTPConnection(LOOPBACK_HOST, port, timeout=min(1, remaining))
        try:
            connection.request("POST", "/eip/control")
            with connection.getresponse() as response:
                if response.status != 401:
                    raise RuntimeError(f"Unexpected Envd readiness status: HTTP {response.status}, expected 401")
                return
        except OSError:
            pass
        finally:
            connection.close()
        time.sleep(min(0.1, max(0, deadline - time.monotonic())))
    raise TimeoutError("Envd did not answer the HTTP readiness probe")


async def check_pair(endpoint: str, token: str, endpoint_policy: EndpointPolicy) -> None:
    from a13n_harness.environment.commands import ArgvCommand, CommandRequest
    from a13n_harness.environment.retention import EnvironmentOutputPolicy
    from a13n_service.providers import envd

    connector = await envd.connect(
        endpoint, token, environment_id=DEVICE_ID, device_id=DEVICE_ID, policy=endpoint_policy
    )
    policy = EnvironmentOutputPolicy(max_inline_bytes=PAGE_SIZE, max_output_bytes=16_384, overflow="retain")
    expected = (b"A" * PAGE_SIZE, b"B" * PAGE_SIZE, b"wheel smoke\n")
    async with asyncio.timeout(30), await connector.open() as execution:
        processes = execution.operations.processes
        outputs = execution.operations.outputs
        assert processes is not None and outputs is not None, "Envd did not expose processes and outputs"
        started = await processes.start(
            CommandRequest(
                command=ArgvCommand(
                    executable="python3",
                    arguments=(
                        "-c",
                        "import sys; size = int(sys.argv[1]); "
                        "sys.stdout.buffer.write(b'A' * size + b'B' * size + b'wheel smoke\\n')",
                        str(PAGE_SIZE),
                    ),
                ),
                output_policy=policy,
            )
        )
        handle = started.process.handle
        finished = await processes.wait(handle, condition="tree_cleaned", timeout_seconds=10)
        assert finished.status.phase == "exited" and finished.status.exit_code == 0, finished.status
        assert finished.output is not None, "Process did not report output"
        stdout = finished.output.stdout
        reference = stdout.reference
        assert stdout.kind == "retained" and reference is not None, "Process stdout was not retained"
        assert stdout.content_complete, "Process stdout was incomplete"

        cursor = None
        offset = 0
        for index, data in enumerate(expected):
            page = await outputs.read(reference, cursor=cursor, policy=policy)
            assert len(page.chunks) == 1, f"Expected one chunk for output page {index + 1}"
            chunk = page.chunks[0]
            assert chunk.start_offset == offset and chunk.data == data, f"Incorrect output page {index + 1}"
            offset += len(data)
            cursor = page.next_cursor
            assert (cursor is not None) == (index < len(expected) - 1), f"Incorrect cursor on page {index + 1}"
        # Harness detaches the streams with process.release, then releases their retained output.
        released = await processes.release(handle)
        assert released.outcome == "succeeded", "Process or retained output release failed"
        print(f"Read and released {offset} retained bytes in {len(expected)} pages (page limit {PAGE_SIZE} bytes).")


async def check_session_recovery(endpoint: str, token: str, endpoint_policy: EndpointPolicy) -> None:
    from a13n_harness.environment.session_recovery import EnvdSessionRecovery, EnvdSessionState
    from a13n_harness.providers.environment.remote_envd.configuration import (
        HttpEnvdConnectionConfiguration,
        HttpEnvdCredential,
    )
    from a13n_harness.providers.environment.remote_envd.http import HttpEnvdProviderRuntime
    from pydantic import SecretStr

    configuration = HttpEnvdConnectionConfiguration(endpoint=endpoint).with_endpoint_policy(endpoint_policy)
    credential = HttpEnvdCredential(token=SecretStr(token))
    required_methods = frozenset({"environment.readiness"})
    async with asyncio.timeout(30), HttpEnvdProviderRuntime(configuration, credential) as runtime:
        recovery = EnvdSessionRecovery()
        async with runtime.open_session(
            expected_device_id=DEVICE_ID, required_methods=required_methods, session_recovery=recovery
        ) as binding:
            original = binding.session
            assert recovery.state is not None, "The original Session was not checkpointed"
            checkpoint = recovery.state.model_dump_json()
            await original.close()
            assert original.is_closed and not original.detached, "The original Session was not closed"

        # Restore a Host checkpoint without retaining a live borrower or retiring the binding.
        recovered = EnvdSessionRecovery(EnvdSessionState.model_validate_json(checkpoint))
        async with runtime.open_session(
            expected_device_id=DEVICE_ID, required_methods=required_methods, session_recovery=recovered
        ) as binding:
            replacement = binding.session
            assert replacement.generation == original.generation, "The Device generation changed"
            assert replacement.session_id != original.session_id, "The closed Session was reused"
            assert (await replacement.readiness()).ready, "The replacement Session was not ready"
            await replacement.close()
    print("Restored an HTTP checkpoint by replacing its closed Session on the same Device generation.")


def check_sandbox(image: str, envd_version: str) -> None:
    from a13n_harness.configuration import RunConfiguration
    from a13n_harness.providers.endpoint_policy import EndpointPolicy

    # The disposable sandbox is exposed only on IPv4 loopback.
    endpoint_policy = EndpointPolicy(
        configuration=RunConfiguration(allowed_hosts=frozenset({LOOPBACK_HOST}), private_network_access="allow_local")
    )
    name = f"a13n-service-wheel-smoke-{uuid4().hex}"
    docker(
        "run",
        "--detach",
        "--name",
        name,
        "--publish",
        f"{LOOPBACK_HOST}::8888",
        "--env",
        f"A13N_ENVD_DEVICE_ID={DEVICE_ID}",
        "--env",
        "A13N_ENVD_TRANSPORT=http",
        "--env",
        "A13N_ENVD_HTTP_BIND=0.0.0.0:8888",
        "--env",
        "A13N_ENVD_HTTP_PLAINTEXT_SCOPE=provider_private_link",
        image,
    )
    try:
        port = int(docker("port", name, "8888/tcp").removeprefix(f"{LOOPBACK_HOST}:"))
        actual_version = docker("exec", name, "a13n-envd", "--version")
        assert actual_version == f"a13n-envd {envd_version}", actual_version
        print(f"Testing {image} ({actual_version})", flush=True)
        wait_for_envd(port)
        token = docker("exec", name, "cat", "/var/lib/a13n-envd/http-token")
        endpoint = f"http://{LOOPBACK_HOST}:{port}"
        asyncio.run(check_pair(endpoint, token, endpoint_policy))
        asyncio.run(check_session_recovery(endpoint, token, endpoint_policy))
    finally:
        docker("rm", "--force", "--volumes", name)


def main() -> None:
    from a13n_service.providers.environment.envd_release import VERSION as ENVD_VERSION
    from a13n_service.providers.environments.docker import default_image

    for distribution in ("a13n-service", "a13n-harness", "a13n-stream-protocol", "a13n-envd-client"):
        print(f"{distribution}=={version(distribution)}", flush=True)
    check_sandbox(default_image(), ENVD_VERSION)


if __name__ == "__main__":
    main()
