"""Start an isolated Service, run one SDK command, and remove the entire stack."""

import argparse
import json
import os
import re
import secrets
import signal
import subprocess
import sys
import tempfile
import time
from collections.abc import Iterator, Sequence
from contextlib import ExitStack, contextmanager, nullcontext, suppress
from datetime import datetime
from pathlib import Path
from urllib.error import URLError
from uuid import uuid4

from .http import Client, UnexpectedStatus
from .model import ASYNC_TOOL, BLOCKING_TOOL, JSON_TOOL

ROOT = Path(__file__).resolve().parents[2]
COMPOSE = Path(__file__).with_name("compose.yaml")
RELEASE_SHA = "6c9f400c361bcaf558225097d91c8d1f50f2a008"
DEFAULT_IMAGE = (
    "ghcr.io/converge-ai-labs/a13n-service@sha256:b389993f36ca89883b0dd281b505226d706b86f14e6f91431349dd1b5da75ea3"
)
EMAIL = "sdk-admin@example.com"
DOCKER_TIMEOUT = 120


class Failure(Exception):
    """A safe failure to report without printing a command, payload, or response body."""


class Interrupted(Exception):
    def __init__(self, signum: int):
        self.signum = signum


def interrupt(signum: int, _frame: object) -> None:
    # Let teardown finish even if the caller signals us again.
    ignore_signals()
    raise Interrupted(signum)


def ignore_signals() -> None:
    for sig in (signal.SIGINT, signal.SIGTERM):
        signal.signal(sig, signal.SIG_IGN)


def process(
    args: Sequence[str],
    *,
    timeout: float,
    env: dict[str, str] | None = None,
    cwd: Path | None = None,
    data: bytes | None = None,
    input_path: Path | None = None,
    attached: bool = False,
) -> tuple[int, bytes]:
    with input_path.open("rb") if input_path else nullcontext() as source:
        child = subprocess.Popen(
            args,
            cwd=cwd,
            env=env,
            stdin=source if input_path else subprocess.PIPE if data is not None else subprocess.DEVNULL,
            stdout=None if attached else subprocess.PIPE,
            stderr=None if attached else subprocess.DEVNULL,
            start_new_session=True,
        )
        try:
            output, _ = child.communicate(input=data, timeout=timeout)
        except BaseException:
            with suppress(ProcessLookupError):
                os.killpg(child.pid, signal.SIGTERM)
            try:
                child.communicate(timeout=3)
            except subprocess.TimeoutExpired:
                with suppress(ProcessLookupError):
                    os.killpg(child.pid, signal.SIGKILL)
                child.communicate(timeout=3)
            raise
        return child.returncode, output or b""


def checked(args: Sequence[str], **options) -> bytes:
    status, output = process(args, **options)
    if status:
        raise Failure(f"subprocess exited with status {status}")
    return output


def new_project() -> str:
    return f"a13n-sdk-{uuid4().hex}"


def clean_env() -> dict[str, str]:
    return {name: value for name, value in os.environ.items() if not name.startswith(("A13N_", "COMPOSE_"))}


class Stack:
    def __init__(self, project: str, image: str, environment: dict[str, str]) -> None:
        self.project = project
        self.env = {**environment, "SDK_ENV_IMAGE": image}
        self.command = ["docker", "compose", "--env-file", os.devnull, "-f", str(COMPOSE), "-p", project]

    def compose(self, *args: str, timeout: float = DOCKER_TIMEOUT, data: bytes | None = None) -> bytes:
        return checked([*self.command, *args], env=self.env, timeout=timeout, data=data)

    def exec(self, *args: str, **options) -> bytes:
        return self.compose("exec", "-T", "service", *args, **options)

    def cli(self, *args: str, **options) -> bytes:
        return self.exec("a13n-service", "--config", "/tmp/sdk-env/service.toml", *args, **options)


def wait_ready(client: Client) -> None:
    # Cold Service imports and startup can compete with the build or other runner jobs.
    deadline = time.monotonic() + DOCKER_TIMEOUT
    while time.monotonic() < deadline:
        with suppress(URLError, OSError, UnexpectedStatus):
            client.request("GET", "/readyz", timeout=2)
            return
        time.sleep(0.2)
    raise Failure("Service did not become ready over HTTPS")


def provision(client: Client, organization: str, password: str) -> dict[str, str]:
    login = client.request("POST", "/api/v1/auth/login", body={"email": EMAIL, "password": password})
    client.headers.update({"x-csrf-token": login["csrf_token"], "origin": client.url})
    ws = client.request(
        "POST", f"/api/v1/organizations/{organization}/workspaces", 201, body={"name": "SDK acceptance"}
    )
    client.headers["x-workspace-id"] = workspace = ws["id"]
    provider = client.request(
        "POST",
        "/api/v1/model-providers",
        201,
        body={
            "type": "openai",
            "name": "SDK scripted model",
            "config": {"base_url": "http://model:8080/v1"},
            "credential": {"api_key": "not-a-secret-local-fixture"},
        },
    )
    model = client.request(
        "POST",
        "/api/v1/models",
        201,
        body={
            "provider_id": provider["id"],
            "name": "Scripted",
            "config": {"model_name": "scripted", "model_api": "openai.chat_completions"},
        },
    )["key"]

    def agent(name: str, **config) -> str:
        body = {"name": name, "config": {"model": model, **config}}
        return client.request("POST", "/api/v1/agents", 201, body=body)["id"]

    def tool(name: str, mode: str) -> dict:
        return {
            "name": name,
            "mode": mode,
            "description": "Review the request",
            "parameters_json_schema": {"type": "object"},
        }

    ordinary = agent(
        "Scripted",
        output_spec={
            "alternatives": [
                "text",
                {
                    "kind": "structured",
                    "name": JSON_TOOL,
                    "schema": {
                        "type": "object",
                        "properties": {"ok": {"type": "boolean"}, "answer": {"type": "integer"}},
                        "required": ["ok", "answer"],
                    },
                },
            ]
        },
    )
    blocking = agent("Blocking review", client_tools=[tool(BLOCKING_TOOL, "blocking")])
    asynchronous = agent("Async review", client_tools=[tool(ASYNC_TOOL, "async")])
    key = client.request(
        "POST", "/api/v1/users/me/keys", 201, body={"name": "SDK acceptance", "workspace_id": workspace}
    )
    client.cookies.clear()
    client.headers.clear()
    client.headers["authorization"] = f"Bearer {key['secret']}"
    for agent_id in (ordinary, blocking, asynchronous):
        client.request("GET", f"/api/v1/agents/{agent_id}")
    return {
        "A13N_API_KEY": key["secret"],
        "A13N_WORKSPACE": workspace,
        "A13N_AGENT": ordinary,
        "A13N_CLIENT_TOOL_AGENT": blocking,
        "A13N_ASYNC_TOOL_AGENT": asynchronous,
    }


def source_image(sha: str, image: str, directory: Path, env: dict[str, str]) -> None:
    if not re.fullmatch(r"[a-f0-9]{40}", sha):
        raise Failure("--source-ref requires a full local commit SHA")
    if process(["git", "merge-base", "--is-ancestor", RELEASE_SHA, sha], cwd=ROOT, timeout=10)[0]:
        raise Failure("--source-ref must exist locally and descend from the 0.8.0 release commit")
    archive = directory / "source.tar"
    checked(["git", "archive", "--format=tar", "-o", str(archive), sha], cwd=ROOT, timeout=90)
    checked(
        [
            "docker",
            "build",
            "-t",
            image,
            "--build-arg",
            f"BUILD_REVISION={sha}",
            "-f",
            "deploy/docker/images/a13n-service/Dockerfile",
            "-",
        ],
        env=env,
        input_path=archive,
        timeout=1200,
    )


def redacted_tail(lines: bytes) -> list[dict]:
    """Project only trusted diagnostic fields; free-form messages can contain anything."""
    result = []
    for line in lines.splitlines()[-30:]:
        try:
            record = json.loads(line)
            if record["level"] not in {"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"}:
                continue
            when = datetime.fromisoformat(record["timestamp"]).isoformat()
        except (ValueError, TypeError, KeyError):
            continue
        logger = record.get("logger", "")
        component = "runtime"
        if isinstance(logger, str):
            component = next(
                (part for part in ("a13n_service", "a13n_harness", "uvicorn") if logger.startswith(part)), component
            )
        row = {"timestamp": when, "level": record["level"], "component": component}
        message = record.get("message")
        if message in (
            "Request finished",
            "Worker started",
            "Dependency unavailable",
            "Unhandled error",
            "Attempt stopped",
        ):
            row["event"] = message
        if message == "Request finished" and type(status := record.get("status")) is int and 100 <= status <= 599:
            row["status"] = status
        result.append(row)
    return result


@contextmanager
def stage(outcomes: dict[str, str | int], name: str) -> Iterator[None]:
    print(f"sdk-env: {name}", file=sys.stderr)
    outcomes[name] = "failed"
    yield
    outcomes[name] = "ok"


def run(options: argparse.Namespace, argv: list[str], directory: Path) -> int:
    project = new_project()
    source = options.source_ref
    image = f"{project}:source" if source else options.image or DEFAULT_IMAGE
    env = clean_env()
    stack = Stack(project, image, env)
    outcomes: dict[str, str | int] = {}
    metadata = {"runner_sha": "unknown", "service_ref": source or image, "stage_outcomes": outcomes}
    result = 0
    print(f"sdk-env: project {project}", file=sys.stderr)
    try:
        with stage(outcomes, "image"):
            metadata["runner_sha"] = checked(["git", "rev-parse", "HEAD"], cwd=ROOT, timeout=10).decode().strip()
            if source:
                source_image(source, image, directory, env)
        with stage(outcomes, "infrastructure"):
            stack.compose("up", "-d", "--no-build", "service")
            address = stack.compose("port", "service", "8000").decode().strip()
            if not re.fullmatch(r"127\.0\.0\.1:[0-9]+", address):
                raise Failure("expected a loopback Service port")
            url = f"https://{address}"
        with stage(outcomes, "configure"):
            ca = directory / "ca.pem"
            ca.write_bytes(stack.exec("python", "/fixture/configure.py", url, "source" if source else "image"))
        with stage(outcomes, "migrate"):
            stack.cli("migrate")
        password = secrets.token_urlsafe(24)
        with stage(outcomes, "bootstrap"):
            boot = stack.cli("bootstrap", "--email", EMAIL, "--password-stdin", data=f"{password}\n".encode())
            organization = json.loads(boot)["organization_id"]
        with stage(outcomes, "readiness"):
            stack.exec("touch", "/tmp/sdk-env/start")
            client = Client(url, str(ca))
            wait_ready(client)
        with stage(outcomes, "provision"):
            sdk = provision(client, organization, password)
        with stage(outcomes, "sdk_command"), ExitStack() as private:
            if options.profile == "human":
                credentials = {"email": EMAIL, "password": password, "workspace_id": sdk["A13N_WORKSPACE"]}
                memory = Path(private.enter_context(tempfile.TemporaryDirectory(prefix="a13n-sdk-", dir="/dev/shm")))
                fd, path = tempfile.mkstemp(prefix="login-", suffix=".json", dir=memory)
                with os.fdopen(fd, "w") as stream:
                    json.dump(credentials, stream)
                sdk["A13N_LOGIN_CREDENTIALS_FILE"] = path
            code, _ = process(
                argv,
                cwd=options.cwd,
                env={**env, **sdk, "A13N_SERVICE_URL": url, "A13N_CA_BUNDLE": str(ca)},
                timeout=options.timeout,
                attached=True,
            )
        result = code if code >= 0 else 128 - code
        outcomes["sdk_command"] = result
    except Interrupted as error:
        result = 128 + error.signum
        print(f"sdk-env: interrupted by {signal.Signals(error.signum).name}", file=sys.stderr)
    except (Failure, OSError, ValueError, TypeError, KeyError, UnexpectedStatus, subprocess.TimeoutExpired) as error:
        result = 1
        detail = str(error) if isinstance(error, (Failure, UnexpectedStatus)) else type(error).__name__
        print(f"sdk-env: {detail}", file=sys.stderr)
    finally:
        ignore_signals()
        logs: list[dict] = []
        if options.diagnostics:
            with suppress(Failure, OSError, subprocess.TimeoutExpired):
                logs = redacted_tail(stack.exec("tail", "-n", "30", "/tmp/sdk-env/service.log", timeout=5))
        try:
            with stage(outcomes, "cleanup"):
                if "infrastructure" in outcomes:
                    stack.compose("down", "--volumes", "--remove-orphans", "--timeout", "20", timeout=40)
        except (Failure, OSError, subprocess.TimeoutExpired):
            print(
                f"sdk-env: cleanup failed for {project}; rerun its Compose down before reusing this host",
                file=sys.stderr,
            )
            result = result or 1
        if source:
            try:
                if process(["docker", "image", "inspect", image], env=env, timeout=10)[0] == 0:
                    checked(["docker", "image", "rm", image], env=env, timeout=20)
            except (Failure, OSError, subprocess.TimeoutExpired):
                outcomes["cleanup"] = "failed"
                print(f"sdk-env: could not remove the source image {image}", file=sys.stderr)
                result = result or 1
        if options.diagnostics:
            try:
                options.diagnostics.mkdir(parents=True, exist_ok=True)
                destination = options.diagnostics / project
                destination.mkdir()
                (destination / "run.json").write_text(json.dumps(metadata, indent=2) + "\n")
                (destination / "service.log.jsonl").write_text("".join(json.dumps(row) + "\n" for row in logs))
            except OSError as error:
                print(f"sdk-env: diagnostics unavailable ({type(error).__name__})", file=sys.stderr)
                result = result or 1
    return result


def main(argv: list[str] | None = None) -> int:
    args = sys.argv[1:] if argv is None else argv
    parser = argparse.ArgumentParser(description=__doc__)
    runner = parser.add_subparsers(dest="operation", required=True).add_parser(
        "run", usage="%(prog)s [options] -- command [args ...]"
    )
    source = runner.add_mutually_exclusive_group()
    source.add_argument("--image")
    source.add_argument("--source-ref")
    runner.add_argument("--profile", choices=("human",))
    runner.add_argument("--cwd", type=Path, help="working directory for the SDK command")
    runner.add_argument("--diagnostics", type=Path, help="write redacted diagnostics under this directory")
    runner.add_argument("--timeout", type=int, default=300, help="SDK command timeout in seconds")
    separator = args.index("--") if "--" in args else len(args)
    options = parser.parse_args(args[:separator])
    command = args[separator + 1 :]
    if not command or options.timeout <= 0:
        runner.error("supply a positive --timeout and a command after --")
    previous = {sig: signal.signal(sig, interrupt) for sig in (signal.SIGINT, signal.SIGTERM)}
    try:
        with tempfile.TemporaryDirectory(prefix="a13n-sdk-") as tmp:
            return run(options, command, Path(tmp))
    finally:
        for sig, handler in previous.items():
            signal.signal(sig, handler)


if __name__ == "__main__":
    raise SystemExit(main())
