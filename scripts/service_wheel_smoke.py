"""Run with python -I from the Service wheel's isolated installation."""

from __future__ import annotations

import asyncio
import subprocess
import time
from http.client import HTTPConnection
from importlib.metadata import version
from uuid import uuid4

PAGE_SIZE = 4096
DEVICE_ID = "service-wheel-smoke"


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
        connection = HTTPConnection("127.0.0.1", port, timeout=min(1, remaining))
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


async def check_pair(endpoint: str, token: str) -> None:
    from a13n_harness.environment.commands import ArgvCommand, CommandRequest
    from a13n_harness.environment.retention import EnvironmentOutputPolicy
    from a13n_harness.providers.endpoint_policy import EndpointPolicy
    from a13n_service.providers import envd

    connector = await envd.connect(
        endpoint, token, environment_id=DEVICE_ID, device_id=DEVICE_ID, policy=EndpointPolicy()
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


def check_sandbox(image: str, envd_version: str) -> None:
    name = f"a13n-service-wheel-smoke-{uuid4().hex}"
    docker(
        "run",
        "--detach",
        "--name",
        name,
        "--publish",
        "127.0.0.1::8888",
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
        port = int(docker("port", name, "8888/tcp").removeprefix("127.0.0.1:"))
        actual_version = docker("exec", name, "a13n-envd", "--version")
        assert actual_version == f"a13n-envd {envd_version}", actual_version
        print(f"Testing {image} ({actual_version})", flush=True)
        wait_for_envd(port)
        token = docker("exec", name, "cat", "/var/lib/a13n-envd/http-token")
        asyncio.run(check_pair(f"http://127.0.0.1:{port}", token))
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
