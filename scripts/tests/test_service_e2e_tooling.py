"""Service E2E support checks that run without Docker."""

import asyncio
import base64
import functools
import json
import os
import shlex
import socket
import subprocess
import sys
import time
from collections.abc import Callable
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager, contextmanager
from pathlib import Path
from types import SimpleNamespace

import httpx2
import pytest
import yaml
from a13n_service.settings import load_settings

from dev.fixtures.process import fixture_process
from e2e.service import __main__ as service_entrypoint
from e2e.service.scripted import user_texts
from e2e.service.selection import LANES, Journey
from e2e.service.stack import LEASE_SECONDS, ServiceProcess, Stores, unavailable, write_config

ROOT = Path(__file__).resolve().parents[2]


@functools.cache
def _load_workflow(name: str) -> dict:
    return yaml.safe_load((ROOT / ".github/workflows" / name).read_text())


@pytest.fixture(scope="module", autouse=True)
def _journey_inventory_process(request: pytest.FixtureRequest, tmp_path_factory):
    """Start journey collection immediately so earlier tests overlap with Python startup."""
    module_path = Path(__file__).resolve()
    needed = any(
        Path(item.path).resolve() == module_path and "journey_inventory" in getattr(item, "fixturenames", ())
        for item in request.session.items
    )
    if not needed:
        yield None
        return
    inventory = tmp_path_factory.mktemp("service-e2e") / "journeys.json"
    process = subprocess.Popen(
        [
            sys.executable,
            "-m",
            "e2e.service",
            "--collect-only",
            "-qq",
            "--require-all",
            "--lane",
            "docker",
            "--inventory",
            str(inventory),
        ],
        cwd=ROOT,
        env={**os.environ, "PYTEST_ADDOPTS": "", "PYTEST_DISABLE_PLUGIN_AUTOLOAD": "1"},
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        text=True,
    )
    try:
        yield process, inventory
    finally:
        if process.poll() is None:
            process.kill()
            process.wait(timeout=10)


@pytest.fixture(scope="module")
def _cluster_stubs(tmp_path_factory: pytest.TempPathFactory) -> Path:
    bin_dir = tmp_path_factory.mktemp("cluster-stubs")
    dispatcher = bin_dir / "_dispatch"
    dispatcher.write_text(
        f"#!{sys.executable}\n"
        "import os, sys, time\n"
        "from pathlib import Path\n"
        "command = Path(sys.argv[0]).name\n"
        "print(command, *sys.argv[1:], flush=True)\n"
        "task = {'kind': 'cluster', 'docker': 'images', 'make': 'sync'}.get(command)\n"
        "if task:\n"
        "    state = Path(os.environ['RUNNER_TEMP'])\n"
        "    (state / (task + '.started')).touch()\n"
        "    deadline = time.monotonic() + 4\n"
        "    while len(list(state.glob('*.started'))) < 3:\n"
        "        if time.monotonic() > deadline:\n"
        "            sys.exit('preparation did not overlap')\n"
        "        time.sleep(0.01)\n"
        "    (state / (task + '.finished')).touch()\n"
        "if command == 'docker' and sys.argv[1] == 'load':\n"
        "    sys.stdin.read()\n"
        "sys.exit(int(os.getenv('MOCK_' + command.upper() + '_STATUS', '0')))\n"
    )
    dispatcher.chmod(0o755)
    for command in ("kind", "kubectl", "docker", "zstd", "make"):
        (bin_dir / command).symlink_to(dispatcher)
    return bin_dir


@pytest.mark.parametrize("override_option", ["-o", "--override-ini"])
def test_service_e2e_timeout_default_precedes_cli_overrides(monkeypatch, override_option):
    forwarded = ["--collect-only", override_option, "timeout_func_only=false"]

    def run(args):
        assert args[-len(forwarded) :] == forwarded
        defaults = args[: -len(forwarded)]
        index = defaults.index("-o")
        assert defaults[index + 1] == "timeout_func_only=true"
        return pytest.ExitCode.OK

    monkeypatch.setattr(sys, "argv", ["e2e.service", *forwarded])
    monkeypatch.setattr(pytest, "main", run)
    with pytest.raises(SystemExit) as exit_info:
        service_entrypoint.main()
    assert exit_info.value.code == pytest.ExitCode.OK


# Both wrappers run the shared preparation script. Exercise success in each
# mode and cover each failure once, including Helm's mode-specific image pull.
@pytest.mark.parametrize(
    "job,failed,status",
    [
        ("helm", "", 0),
        ("journeys", "", 0),
        ("journeys", "KIND", 23),
        ("journeys", "KUBECTL", 24),
        ("helm", "DOCKER", 25),
        ("helm", "MAKE", 26),
    ],
)
def test_cluster_setup_waits_for_ready_nodes_and_propagates_failure(_cluster_stubs, tmp_path, job, failed, status):
    workflow = _load_workflow("ci-deploy-helm.yml" if job == "helm" else "ci-deploy.yml")
    steps = workflow["jobs"][job]["steps"]
    names = [step["name"] for step in steps]
    ready = names.index("Prepare the pinned cluster, images and locked test dependencies")
    assert ready < names.index(
        "Install the Service and smoke-test both revisions with one model fixture"
        if job == "helm"
        else "Load the sandbox into kind"
    )
    assert next(step for step in steps if step.get("uses") == "helm/kind-action@v1")["with"]["install_only"]
    result = subprocess.run(
        ["bash", "-e", "-c", steps[ready]["run"]],
        cwd=ROOT,
        env={
            **os.environ,
            "PATH": os.pathsep.join((str(_cluster_stubs), os.environ["PATH"])),
            "RUNNER_TEMP": str(tmp_path),
            "SANDBOX_DIGEST": "",
            "SERVICE_DIGEST": "registry/service@sha256:123",
            "BROWSER_DIGEST": "",
            f"MOCK_{failed}_STATUS": str(status),
        },
        capture_output=True,
        text=True,
        timeout=8,
    )
    assert result.returncode == status, result.stdout + result.stderr
    assert {path.stem for path in tmp_path.glob("*.finished")} == {"cluster", "images", "sync"}
    assert "kind create cluster" in result.stdout and "docker load" in result.stdout and "make sync" in result.stdout
    assert ("kubectl --context kind-a13n-local wait --for=condition=Ready nodes --all" in result.stdout) == (
        failed != "KIND"
    )
    assert ("docker pull --platform linux/amd64 registry/service@sha256:123" in result.stdout) == (
        job == "helm" and failed != "DOCKER"
    )
    cleanup = next(step for step in steps if step["name"] == "Delete the job-owned kind cluster")
    assert cleanup["if"] == "always()" and "kind delete cluster --name a13n-local" in cleanup["run"]
    diagnostics = next(step for step in steps if step["name"] == "Show the deployment on failure")
    assert diagnostics["if"] == "failure()"


@pytest.mark.parametrize("component, repository", [("a13n-service", "a13n-service"), ("browser", "a13n-browser")])
@pytest.mark.parametrize("source", ["matching", "changed", "unverified"])
def test_deploy_image_reuse_requires_an_immutable_source_match(monkeypatch, component, repository, source):
    from scripts import k8s_local

    base = f"ghcr.io/converge-ai-labs/{repository}"
    digest = "sha256:" + "1" * 64
    revision = "2" * 40
    commands = []

    def run(*args, capture):
        assert capture
        commands.append(args)
        if args[-1] == "--raw":
            assert args[-2] == f"{base}:dev"
            return json.dumps(
                {
                    "manifests": [
                        {"digest": "not-amd64", "platform": {"os": "linux", "architecture": "arm64"}},
                        {"digest": digest, "platform": {"os": "linux", "architecture": "amd64"}},
                    ]
                }
            )
        if args[0] == "docker":
            assert args[4] == f"{base}@{digest}"
            label = "unknown" if source == "unverified" else revision
            return json.dumps({"config": {"Labels": {"org.opencontainers.image.revision": label}}})
        assert args[:6] == ("git", "diff", "--quiet", f"{revision}^{{commit}}", "HEAD", "--")
        assert f"deploy/docker/images/{component}" in args
        if source == "changed":
            raise RuntimeError("source changed")
        return ""

    monkeypatch.setattr(k8s_local, "run", run)
    assert k8s_local.development_image(component) == (f"{base}@{digest}" if source == "matching" else "")
    assert len(commands) == (2 if source == "unverified" else 3)


@pytest.fixture
def environment_journeys(pytestconfig):
    pytestconfig.addinivalue_line("markers", "ci_lane(name): assigns a CI lane")
    pytestconfig.addinivalue_line("markers", "kubernetes: requires an explicit development cluster")
    pytestconfig.addinivalue_line("markers", "hosted(type): requires a hosted sandbox vendor account")
    from e2e.service import test_environments

    return test_environments


@pytest.mark.skipif(sys.platform == "win32", reason="Guest probe invokes POSIX python3")
@pytest.mark.parametrize("empty_executable", [False, True])
def test_environment_probe_checks_real_children_with_minimal_python_environment(environment_journeys, empty_executable):
    _, _, source = shlex.split(environment_journeys.check_defaults())
    if empty_executable:
        source = "import sys; sys.executable=''; " + source
    result = subprocess.run(
        [sys.executable, "-c", source],
        env={**environment_journeys.DEFAULT_VARIABLES, "PATH": str(Path(sys.executable).parent)},
        capture_output=True,
        text=True,
        timeout=10,
    )
    assert result.returncode == 0, result.stderr
    assert result.stdout.strip() == "defaults-ok"


def test_failed_environment_journey_cleans_up_with_its_frozen_recipe(tmp_path, monkeypatch, environment_journeys):
    environments = environment_journeys
    original = environments.Backend("daytona", {}, None, {"snapshot": "fixture-envd"}, tmp_path)
    used = []
    removed = []

    @asynccontextmanager
    async def backend(*args):
        yield original

    async def fail_after_creation(stack, account, cleanup):
        used.append(account)
        cleanup.append("env_created")
        raise AssertionError("guest assertion failed")

    async def remove(account, environment_id):
        removed.append((account, environment_id))

    monkeypatch.setattr(environments, "backend", backend)
    monkeypatch.setattr(environments, "use_environment", fail_after_creation)
    monkeypatch.setattr(environments.Backend, "remove", remove)
    with pytest.raises(AssertionError, match="guest assertion failed"):
        asyncio.run(
            environments.test_a_run_uses_its_environment_across_its_lifecycle(
                SimpleNamespace(directory=tmp_path), "daytona", SimpleNamespace(config=None)
            )
        )
    assert removed == [(used[0], "env_created")]
    assert used[0].recipe["environment"] == environments.DEFAULT_VARIABLES
    assert original.recipe == {"snapshot": "fixture-envd"}


def test_daytona_journey_uses_the_operator_envd_snapshot(monkeypatch, pytestconfig, environment_journeys):
    from a13n_service.providers.environment.recipes.daytona import DaytonaRecipe

    monkeypatch.setenv("DAYTONA_API_KEY", "fixture-key")
    monkeypatch.setenv("DAYTONA_ORGANIZATION_ID", "fixture-org")
    monkeypatch.setenv("DAYTONA_ENVD_SNAPSHOT", "fixture-envd")

    async def check():
        async with environment_journeys.hosted_account("daytona", pytestconfig) as (config, _, recipe):
            assert config["organization_id"] == "fixture-org"
            assert DaytonaRecipe.model_validate(recipe).snapshot == "fixture-envd"

    asyncio.run(check())


@pytest.mark.parametrize("organization", [None, "fixture-org"])
def test_boxd_journey_uses_its_explicit_account(monkeypatch, pytestconfig, environment_journeys, organization):
    from a13n_harness.providers.environment.boxd.shared import BoxdConnectionConfiguration, BoxdEnvironmentConfiguration

    monkeypatch.setenv("BOXD_API_KEY", "fixture-key")
    monkeypatch.setenv("BOXD_REGION", "nyc")
    if organization is None:
        monkeypatch.delenv("BOXD_ORGANIZATION", raising=False)
    else:
        monkeypatch.setenv("BOXD_ORGANIZATION", organization)

    async def check():
        async with environment_journeys.hosted_account("boxd", pytestconfig) as (config, credential, recipe):
            account = BoxdConnectionConfiguration.model_validate(config)
            assert (account.region, account.organization) == ("nyc", organization)
            assert credential == {"api_key": "fixture-key"}
            assert BoxdEnvironmentConfiguration.model_validate(recipe).size == "1x4"

    asyncio.run(check())


@pytest.mark.parametrize("region", [None, "us"])
def test_kosa8_journey_sets_region_on_recipe(monkeypatch, pytestconfig, environment_journeys, region):
    from a13n_harness.providers.environment.kosa8.shared import (
        Kosa8ConnectionConfiguration,
        Kosa8EnvironmentConfiguration,
    )

    monkeypatch.setenv("KOSA8_API_KEY", "fixture-key")
    if region is None:
        monkeypatch.delenv("KOSA8_REGION", raising=False)
    else:
        monkeypatch.setenv("KOSA8_REGION", region)

    async def check():
        async with environment_journeys.hosted_account("kosa8", pytestconfig) as (config, credential, recipe):
            assert Kosa8ConnectionConfiguration.model_validate(config).model_dump() == {}
            assert credential == {"api_key": "fixture-key"}
            validated = Kosa8EnvironmentConfiguration.model_validate(recipe)
            assert validated.size == "2x4" and validated.region == region

    asyncio.run(check())


@pytest.mark.parametrize("structured", [False, True])
def test_user_texts_excludes_runtime_context_without_losing_conversation_order(structured):
    contents = [
        "First question",
        "Current Environment mounts (trusted dynamic context)\n[]",
        '<agent-context source="a13n-harness">\n{"harness_run_id":"run-one"}\n</agent-context>',
        '<service-context source="a13n-service">\n{"service_run_id":"run_one"}\n</service-context>',
        'Explain the <service-context source="a13n-service"> block',
        '<service-context source="a13n-service">\n{"service_run_id":"run_two"}\n</service-context>',
        '<runtime-context source="a13n-harness">\n{"current_time":"2026-11-06T18:07:38Z"}\n</runtime-context>',
        '<memory-context memory="notes" kind="full">\n{"files":[]}\n</memory-context>',
    ]
    messages = [
        {"role": "user", "content": [{"type": "text", "text": content}] if structured else content}
        for content in contents
    ]
    messages.insert(4, {"role": "assistant", "content": "First answer"})
    for text in (
        "Tool executions requiring attention (0)",
        "Tool executions requiring attention (1)\n- exec-1 | shell_exec | running",
        "Tool execution changes (1)\n- exec-1 | shell_exec | finished, result available",
        "Tool executions requiring attention (status only; results are not consumed): []",
    ):
        messages.append({"role": "user", "content": [{"type": "text", "text": text}] if structured else text})
    assert user_texts({"body": {"messages": messages}}) == [contents[0], contents[4]]


@pytest.mark.parametrize(("require_all", "outcome"), [(False, pytest.skip), (True, pytest.fail)])
def test_unavailable_e2e_dependency_fails_closed_when_required(require_all, outcome):
    config = SimpleNamespace(getoption=lambda name: require_all if name == "--require-all" else None)
    with pytest.raises(outcome.Exception, match="dependency unavailable"):
        unavailable(config, "dependency unavailable")


@pytest.fixture(scope="module")
def _kubernetes_report_gate_results(
    request: pytest.FixtureRequest, tmp_path_factory: pytest.TempPathFactory
) -> dict[str, subprocess.CompletedProcess[str]]:
    module_path = Path(__file__).resolve()
    reports = [
        item.callspec.params["report"]
        for item in request.session.items
        if Path(item.path).resolve() == module_path
        and item.originalname == "test_kubernetes_report_gate_rejects_incomplete_or_unsuccessful_journeys"
    ]
    if not reports:
        return {}
    workflow = _load_workflow("ci-deploy.yml")
    [step] = [
        step
        for step in workflow["jobs"]["journeys"]["steps"]
        if step.get("name") == "Require every selected Kubernetes journey without skips"
    ]
    command = (
        ["bash", "--noprofile", "--norc", "-e", "-o", "pipefail"] if step.get("shell") == "bash" else ["bash", "-e"]
    )
    base = tmp_path_factory.mktemp("k8s-report-gate")

    def run_report(report: str) -> subprocess.CompletedProcess[str]:
        work = base / report
        work.mkdir()
        if report != "missing":
            results = work / "test-results"
            results.mkdir()
            count = 2 if report == "short" else 3
            marker = {"skipped": "<skipped/>", "failed": "<failure/>", "error": "<error/>"}.get(report, "")
            cases = "<testcase/>" * (count - 1) + f"<testcase>{marker}</testcase>"
            (results / "kubernetes-e2e.xml").write_text(f"<testsuite>{cases}</testsuite>")
        return subprocess.run(
            [*command, "-c", step["run"]],
            cwd=work,
            env={**os.environ, "GITHUB_STEP_SUMMARY": str(work / "summary.md"), "EXPECTED": "3"},
            capture_output=True,
            text=True,
            timeout=10,
        )

    with ThreadPoolExecutor(max_workers=min(6, len(reports))) as pool:
        futures = {report: pool.submit(run_report, report) for report in reports}
        return {report: future.result() for report, future in futures.items()}


@pytest.mark.skipif(sys.platform == "win32", reason="Deployment CI uses Bash")
@pytest.mark.parametrize("report", ["passed", "short", "skipped", "failed", "error", "missing"])
def test_kubernetes_report_gate_rejects_incomplete_or_unsuccessful_journeys(_kubernetes_report_gate_results, report):
    result = _kubernetes_report_gate_results[report]
    assert (result.returncode == 0) == (report == "passed"), result.stdout + result.stderr


@pytest.mark.parametrize("worker_slots", [1, 4])
@pytest.mark.parametrize("kubernetes", [False, True])
def test_the_e2e_service_configuration_is_valid(tmp_path, monkeypatch, worker_slots, kubernetes):
    for name in [name for name in os.environ if name.startswith("A13N_")]:
        monkeypatch.delenv(name)
    monkeypatch.delenv("E2E_KUBERNETES_PROFILE", raising=False)
    profile = {"namespaces": ["sandboxes"], "ownership_id": "e2e", "sandbox_service_account": "sandbox"}
    if kubernetes:
        path = tmp_path / "kubernetes.json"
        path.write_text(json.dumps(profile))
        monkeypatch.setenv("E2E_KUBERNETES_PROFILE", str(path))
    stores = Stores(
        postgres_url="postgresql+psycopg://e2e:fixture@127.0.0.1:5432/postgres",
        template="e2e_template",
        redis_url="redis://127.0.0.1:6379/0",
        certificate=tmp_path / "certificate.pem",
        key=tmp_path / "key.pem",
        encryption_key=base64.b64encode(bytes(32)).decode(),
        tenant={},
    )
    journey = load_settings(
        write_config(tmp_path / "journey.toml", stores, "e2e_journey", tmp_path / "objects", worker_slots=worker_slots)
    )
    assert bool(journey.environments.kubernetes_clusters) == kubernetes
    if kubernetes:
        assert journey.environments.kubernetes_clusters["e2e"].ownership_id == "e2e"
    assert journey.worker.slots == worker_slots
    assert journey.worker.authority_seconds == 1.0
    assert journey.telemetry.log_format == "json"
    assert journey.worker.lease_seconds == LEASE_SECONDS and journey.server.tls_certificate == stores.certificate


def wait_until(condition: Callable[[], bool]) -> None:
    deadline = time.monotonic() + 5
    while not condition():
        assert time.monotonic() < deadline, "condition not reached"
        time.sleep(0.01)


def test_the_scripted_model_answers_holds_and_records_requests():
    with (
        fixture_process("dev.fixtures.scripted_model") as url,
        httpx2.Client(base_url=url, trust_env=False, timeout=5) as client,
        ThreadPoolExecutor(max_workers=1) as pool,
    ):

        def script(**turn: object) -> None:
            client.post("/fixture/turns", json=turn).raise_for_status()

        def ask(text: str, **options: float) -> list[dict]:
            """The streamed deltas that carry content or tool calls."""
            body = {"model": "scripted", "stream": True, "messages": [{"role": "user", "content": text}]}
            response = client.post("/v1/chat/completions", json=body, **options)
            chunks = [json.loads(line[6:]) for line in response.text.splitlines() if line.startswith("data: {")]
            deltas = [chunk["choices"][0]["delta"] for chunk in chunks if chunk["choices"]]
            return [delta for delta in deltas if delta.get("content") or delta.get("tool_calls")]

        def statuses(marker: str) -> list[str]:
            items = client.get("/fixture/requests", params={"marker": marker}).json()["items"]
            return [item["status"] for item in items]

        script(to="[text]", text="Hello there", chunks=3)
        script(to="[again]", text="Again", repeat=True)
        script(to="[tool]", tool_calls=[{"id": "call_1", "name": "lookup", "arguments": {"q": 1}}], hold="tool")
        script(to="[never]", text="Never", hold="never")
        assert [delta["content"] for delta in ask("[text] Hi")] == ["Hell", "o th", "ere"]
        assert [delta["content"] for delta in ask("[again] One") + ask("[again] Two")] == ["Again", "Again"]

        # A held turn answers once its gate opens.
        answer = pool.submit(ask, "[tool] Look")
        wait_until(lambda: statuses("[tool]") == ["held"])
        client.post("/fixture/gates/tool").raise_for_status()
        assert answer.result(timeout=5)[0]["tool_calls"][0]["id"] == "call_1"
        assert statuses("[tool]") == ["answered"]

        # A client that leaves while its turn is held is recorded as abandoned.
        with pytest.raises(httpx2.ReadTimeout):
            ask("[never] Wait", timeout=0.1)
        wait_until(lambda: statuses("[never]") == ["abandoned"])
        assert statuses("[text]") == ["answered"] and statuses("[again]") == ["answered", "answered"]


def test_worker_restart_uses_a_fresh_port_when_the_previous_port_is_occupied(tmp_path, monkeypatch):
    ports = []

    def start_child(*args, env, **kwargs):
        ports.append(int(env["A13N_SERVER__PORT"]))
        return SimpleNamespace(poll=lambda: 0)

    monkeypatch.setattr(subprocess, "Popen", start_child)
    worker = ServiceProcess("worker", tmp_path / "service.toml", tmp_path / "worker.log", host="127.0.0.1")
    with socket.socket() as occupied:
        occupied.bind((worker.host, 0))
        occupied.listen()
        # Model an exited worker whose remembered port is now owned by another listener.
        old_port = occupied.getsockname()[1]
        worker.port = old_port
        worker.process = SimpleNamespace(poll=lambda: 0)
        worker.start()

    assert worker.port != old_port
    assert ports == [worker.port]


def test_store_startup_failure_joins_parallel_start_before_cleanup(monkeypatch):
    from e2e.service import conftest

    calls = []
    error = RuntimeError("PostgreSQL did not start")

    def fail():
        raise error

    def redis_start():
        calls.append("redis started")

    pending = []

    @contextmanager
    def executor(*, max_workers):
        assert max_workers == 2

        def submit(start):
            if start is redis_start:
                pending.append(start)
            return SimpleNamespace(result=start)

        try:
            yield SimpleNamespace(submit=submit)
        finally:
            for start in pending:
                start()

    monkeypatch.setattr(conftest, "ThreadPoolExecutor", executor)
    pg = SimpleNamespace(start=fail, stop=lambda: calls.append("postgres stopped"))
    redis = SimpleNamespace(start=redis_start, stop=lambda: calls.append("redis stopped"))
    with pytest.raises(RuntimeError) as caught:
        conftest._start_stores(pg, redis)
    assert caught.value is error
    assert calls == ["redis started", "redis stopped", "postgres stopped"]


def test_scripted_model_reset_fences_waiting_held_and_streaming_requests():
    with (
        fixture_process("dev.fixtures.scripted_model") as url,
        httpx2.Client(base_url=url, trust_env=False, timeout=5) as client,
        ThreadPoolExecutor(max_workers=2) as pool,
    ):

        def ask(marker):
            return client.post("/v1/chat/completions", json={"messages": [{"role": "user", "content": marker}]})

        def status(marker):
            return [
                item["status"] for item in client.get("/fixture/requests", params={"marker": marker}).json()["items"]
            ]

        def script(**turn):
            client.post("/fixture/turns", json=turn).raise_for_status()

        script(to="[held]", hold="gate", text="old")
        waiting, held = pool.submit(ask, "[waiting]"), pool.submit(ask, "[held]")
        wait_until(lambda: status("[waiting]") == ["waiting"] and status("[held]") == ["held"])
        script(to="[stream]", text="abcd", chunks=2, pause_after_first_chunk="")
        with client.stream(
            "POST", "/v1/chat/completions", json={"stream": True, "messages": [{"role": "user", "content": "[stream]"}]}
        ) as response:
            lines = response.iter_lines()
            assert any('"content": "ab"' in line for line in lines)
            client.post("/fixture/reset").raise_for_status()
            script(to="[waiting]", text="new")
            assert not any('"content": "cd"' in line or "[DONE]" in line for line in lines)
        for future in (waiting, held):
            stale = future.result(timeout=2)
            assert stale.status_code == 503
            assert stale.json()["error"]["message"] == "Scripted fixture was reset"
        assert client.get("/fixture/requests").json() == {"items": []}
        assert ask("[waiting]").json()["choices"][0]["message"]["content"] == "new"


@pytest.fixture(scope="module")
def journey_inventory(_journey_inventory_process):
    assert _journey_inventory_process is not None
    process, inventory = _journey_inventory_process
    stdout, stderr = process.communicate(timeout=120)
    assert process.returncode == 0, stdout + stderr
    entries = [Journey(**entry) for entry in json.loads(inventory.read_text())]
    # Compare the real CLI selection against the inventory from the same collection.
    assert {line for line in stdout.splitlines() if "::" in line} == {
        entry.nodeid for entry in entries if entry.ci_lane() == "docker"
    }
    return entries


def test_journey_inventory_covers_each_module_and_excludes_hosted_and_kubernetes_by_default(journey_inventory):
    default = [
        entry for entry in journey_inventory if entry.enabled(lane=None, hosted=False, named=set(), markers=set())
    ]
    assert all(not entry.kubernetes and entry.hosted is None for entry in default)
    assert len({entry.nodeid for entry in journey_inventory}) == len(journey_inventory)
    assert {entry.nodeid.split("::")[0] for entry in journey_inventory} == {
        path.relative_to(ROOT).as_posix() for path in (ROOT / "e2e/service").glob("test_*.py")
    }
    assert {entry.hosted for entry in journey_inventory if entry.hosted} >= {"e2b", "modal", "boxd"}
    assert [
        entry
        for entry in journey_inventory
        if entry.enabled(lane=None, hosted=False, named={"boxd"}, markers=set()) and entry.hosted
    ] == [entry for entry in journey_inventory if entry.hosted == "boxd"]
    assert [
        entry
        for entry in journey_inventory
        if entry.enabled(lane=None, hosted=False, named={"kosa8"}, markers=set()) and entry.hosted
    ] == [entry for entry in journey_inventory if entry.hosted == "kosa8"]
    kubernetes = [entry for entry in journey_inventory if entry.kubernetes]
    assert len(kubernetes) == 6
    assert all(entry.enabled(lane=None, hosted=False, named=set(), markers={"kubernetes"}) for entry in kubernetes)
    assert all(entry.enabled(lane=None, hosted=False, named={"kubernetes"}, markers=set()) for entry in kubernetes)


def test_workflow_lanes_partition_all_non_hosted_journeys(journey_inventory):
    service = _load_workflow("ci-a13n-service-e2e.yml")["jobs"]
    deployment = _load_workflow("ci-deploy.yml")["jobs"]
    service_lanes = service["scenarios"]["strategy"]["matrix"]["include"]
    cluster_lanes = deployment["journeys"]["strategy"]["matrix"]["include"]
    lanes = [lane["name"] for lane in service_lanes] + ["docker"] + [lane["lane"] for lane in cluster_lanes]
    assert len(set(lanes)) == len(lanes) and set(lanes) == LANES
    selected = {lane: {entry.nodeid for entry in journey_inventory if entry.ci_lane() == lane} for lane in lanes}
    assert all(selected.values())
    assert sum(map(len, selected.values())) == len([entry for entry in journey_inventory if not entry.hosted])
    assert any(node.endswith("[docker]") for node in selected["docker"])
    assert any(node.endswith("[kubernetes]") for node in selected["kubernetes-recovery"])
    for lane in service_lanes:
        assert len(selected[lane["name"]]) == lane["count"]
    assert len(selected["docker"]) == 3
    for lane in cluster_lanes:
        assert len(selected[lane["lane"]]) == lane["count"]
    slow_link = next(entry for entry in journey_inventory if "test_client_transfer_backpressure.py::" in entry.nodeid)
    assert slow_link.nodeid in selected["other"]
    [native_build] = [step for step in service["scenarios"]["steps"] if "cargo build" in step.get("run", "")]
    assert native_build["if"] == "matrix.name == 'other'"
    assert "--locked --package a13n-envd" in native_build["run"]
    for job, argument, expression in (
        (service["scenarios"], "$LANE", "${{ matrix.name }}"),
        (service["docker"], "docker", None),
        (deployment["journeys"], "$LANE", "${{ matrix.lane }}"),
    ):
        [step] = [step for step in job["steps"] if step.get("run", "").startswith("make service-e2e ")]
        [args] = [
            part.removeprefix("SERVICE_E2E_ARGS=")
            for part in shlex.split(step["run"])
            if part.startswith("SERVICE_E2E_ARGS=")
        ]
        parsed = shlex.split(args)
        assert "--require-all" in parsed and parsed[parsed.index("--lane") + 1] == argument
        if expression:
            assert step["env"]["LANE"] == expression
    assert set(deployment) == {"chart", "journeys"}
    assert deployment["journeys"]["strategy"]["fail-fast"] is False
