"""External envd targets against the real `a13n-envd` that `A13N_ENVD_TEST_BINARY` names: registration by endpoint
and token, runs acting in the target, the device identity every connection expects, and endpoint and token changes.

`make eip-integration-test`, which CI runs, builds the daemon and sets the variable; the Service suite leaves this
module out, and without the variable its tests are skipped.
"""

import asyncio
import json
import logging
import os
import re
import socket
from collections.abc import AsyncIterator
from dataclasses import dataclass
from pathlib import Path

import pytest
from a13n_harness.environment.errors import EnvironmentProviderError
from a13n_service.runs.environments.adapters import execution_connector

from .environments_support import EXTERNAL_TOKEN as TOKEN
from .environments_support import change, details, register, revealed, stored, target

BINARY = os.environ.get("A13N_ENVD_TEST_BINARY")
# Skip before any fixture builds the service.
pytestmark = [
    pytest.mark.anyio,
    pytest.mark.skipif(
        BINARY is None, reason="set A13N_ENVD_TEST_BINARY to an a13n-envd build to run external targets"
    ),
]


@dataclass
class Daemon:
    device_id: str
    port: int
    workspace: Path
    process: asyncio.subprocess.Process

    @property
    def endpoint(self) -> str:
        return f"http://127.0.0.1:{self.port}"


class Daemons:
    """Real daemons serving HTTP on loopback with full control of their workspace; all stop with the test."""

    def __init__(self, binary: Path, directory: Path) -> None:
        self.binary, self.directory, self.running = binary, directory, list[Daemon]()

    async def start(
        self,
        device_id: str,
        *,
        token: str = TOKEN,
        port: int | None = None,
        monitoring: bool = False,
        daemon_config: str | None = None,
    ) -> Daemon:
        if port is None:
            with socket.socket() as probe:
                probe.bind(("127.0.0.1", 0))
                port = probe.getsockname()[1]
        root = self.directory / f"{device_id}-{port}"
        workspace, runtime = root / "workspace", root / "runtime"
        workspace.mkdir(parents=True, exist_ok=True)
        runtime.mkdir(exist_ok=True)
        (root / "token").write_text(token)
        config = root / "envd.json"
        values = {"default_working_directory": str(workspace), "full_control": True}
        if monitoring:
            values["monitoring"] = {"sample_interval_ms": 1000}
        config.write_text(json.dumps(values))
        process = await asyncio.create_subprocess_exec(
            str(self.binary),
            "--config",
            str(config),
            env={
                "PATH": os.environ["PATH"],
                **({"A13N_ENVD_CONFIG_JSON": daemon_config} if daemon_config is not None else {}),
                "A13N_ENVD_DEVICE_ID": device_id,
                "A13N_ENVD_RUNTIME_DIR": str(runtime),
                "A13N_ENVD_TRANSPORT": "http",
                "A13N_ENVD_HTTP_BIND": f"127.0.0.1:{port}",
                "A13N_ENVD_HTTP_CREDENTIAL_FILE": str(root / "token"),
                "A13N_ENVD_HTTP_PLAINTEXT_SCOPE": "loopback",
            },
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        daemon = Daemon(device_id, port, workspace.resolve(), process)
        self.running.append(daemon)
        async with asyncio.timeout(10):
            while True:
                try:
                    _, writer = await asyncio.open_connection("127.0.0.1", port)
                except OSError:
                    await asyncio.sleep(0.02)
                    continue
                writer.close()
                await writer.wait_closed()
                return daemon

    async def stop(self, daemon: Daemon) -> None:
        if daemon.process.returncode is None:
            daemon.process.terminate()
            await daemon.process.wait()


@pytest.fixture
async def daemons(tmp_path: Path) -> AsyncIterator[Daemons]:
    assert BINARY is not None
    started = Daemons(Path(BINARY), tmp_path / "daemons")
    try:
        yield started
    finally:
        for daemon in started.running:
            await started.stop(daemon)


async def test_managed_sampler_bootstrap_enables_real_envd_without_exporter(daemons):
    from types import SimpleNamespace
    from unittest.mock import AsyncMock

    from a13n_harness import RunConfiguration
    from a13n_harness.providers.endpoint_policy import EndpointPolicy
    from a13n_harness.providers.environment.e2b.shared import E2BProviderRuntime
    from a13n_harness.providers.environment.remote_envd.configuration import (
        HttpEnvdConnectionConfiguration,
        HttpEnvdCredential,
    )
    from a13n_harness.providers.environment.remote_envd.http import HttpEnvdProviderRuntime
    from a13n_service.providers.environment.metrics import MetricsLaunch
    from a13n_service.providers.environment.recipes.e2b import E2BRecipe
    from a13n_service.providers.environments.e2b.management import E2BManagement
    from pydantic import SecretStr

    management = E2BManagement(
        E2BRecipe(execution="envd_http", template="team-envd", envd_management="managed"),
        environment_id="env_sampled",
        state=None,
        runtime=E2BProviderRuntime(SecretStr("test-key")),
        operation_id="create",
    )
    management.configure_metrics(MetricsLaunch({}))
    run = AsyncMock()
    await management._bootstrap_envd(SimpleNamespace(commands=SimpleNamespace(run=run)))
    bootstrap = run.call_args_list[0].kwargs["envs"]
    assert not any(name.startswith("OTEL_") for name in bootstrap)
    daemon = await daemons.start("env_sampled", daemon_config=bootstrap["A13N_ENVD_CONFIG_JSON"])
    policy = EndpointPolicy(configuration=RunConfiguration(private_network_access="allow_local"))
    async with HttpEnvdProviderRuntime(
        HttpEnvdConnectionConfiguration(endpoint=daemon.endpoint).with_endpoint_policy(policy),
        HttpEnvdCredential(token=SecretStr(TOKEN)),
    ) as runtime:
        device = await runtime.acquire_device(expected_device_id="env_sampled")
        assert "device.metrics" in device.descriptor.available_methods
        async with asyncio.timeout(15):
            while True:
                report = await device.metrics()
                if report.sample is not None:
                    break
                await asyncio.sleep(0.05)
        assert report.sample.system.memory_total_bytes > 0
        assert report.sample_interval_ms == 10_000


async def test_proxy_reads_real_envd_without_session_and_exports_selected_source(service, daemons, monkeypatch):
    import time

    from a13n_harness.providers.environment.remote_envd.http import HttpEnvdProviderRuntime
    from a13n_service.infra.db import transaction
    from a13n_service.runs.environments.monitoring import collection
    from a13n_service.runs.environments.monitoring.query import EnvironmentQuery
    from a13n_service.runs.environments.tables import EnvironmentRow

    from .test_monitoring_export import receiver
    from .test_monitoring_proxy import controlled, external_row

    proxy = await controlled(service)
    daemon = await daemons.start("device-test", monitoring=True)

    def no_session(*args, **kwargs):
        pytest.fail("Proxy collection must not open an execution Session")

    monkeypatch.setattr(HttpEnvdProviderRuntime, "open_session", no_session)
    async with receiver() as (endpoint, deliveries):
        created = await service.client.post(
            f"{service.api}/metrics-data-sources",
            json={
                "name": "Real proxy",
                "config": {"collection": "proxy", "export": {"endpoint": endpoint}},
                "export_credentials": {"headers": {"authorization": "Bearer proxy-wire"}},
            },
        )
        assert created.status_code == 201, created.text
        environment = await external_row(service, created.json()["id"], endpoint=daemon.endpoint)
        from a13n_service.runs.environments import external

        async with transaction(service.runtime.storage) as session:
            row = await session.get(EnvironmentRow, environment)
            row.token = external.seal(service.runtime.keys, row, TOKEN)
        original = collection.read

        async def checked_read(runtime, selection, *, credential_cache=None):
            assert runtime.storage.engine.pool.checkedout() == 0
            return await original(runtime, selection, credential_cache=credential_cache)

        monkeypatch.setattr(collection, "read", checked_read)
        async with asyncio.timeout(10):
            while True:
                await proxy.poll(environment)
                entry = proxy.entries[environment]
                if entry.cache.report is not None and entry.cache.report.sample is not None:
                    break
                await asyncio.sleep(0.05)
        assert entry.cache.system_info is not None
        assert entry.cache.status == "ready"
        task = asyncio.create_task(proxy.exporter.run())
        try:
            await asyncio.wait_for(proxy.exporter.queue.join(), timeout=5)
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
            await proxy.exporter.close()
        assert len(deliveries) == 1
        assert deliveries[0][1]["authorization"] == "bearer proxy-wire"
        metrics = deliveries[0][2].resource_metrics[0].scope_metrics[0].metrics
        memory = next(metric for metric in metrics if metric.name == "envd_system_memory_total_bytes")
        point = memory.gauge.data_points[0]
        assert point.as_int > 0
        assert {a.key: a.value.string_value for a in point.attributes}["environment_id"] == environment
        now = time.time()
        body = EnvironmentQuery(metric="system_memory_used_bytes", start=now - 3600, end=now + 1, step=60)
        response = await service.client.post(
            f"{service.api}/environments/{environment}/metrics/query", json=body.model_dump()
        )
        assert response.status_code == 200, response.text
        assert response.json()["source"] == "temporary"
        assert response.json()["history"]["series"][0]["points"][0][2] > 0


async def test_service_native_settings_export_real_envd_samples(tmp_path: Path) -> None:
    from a13n_service.resources.metrics_data_sources.schemas import Export
    from a13n_service.runs.environments.monitoring.launch import exporter_environment
    from a13n_service.runs.environments.tables import EnvironmentRow
    from fastapi import FastAPI, Request, Response
    from opentelemetry.proto.collector.metrics.v1.metrics_service_pb2 import ExportMetricsServiceRequest

    from .conftest import listening

    received = asyncio.Queue()
    app = FastAPI()

    @app.post("/native-metrics")
    async def ingest(request: Request):
        await received.put(
            (request.headers.get("authorization"), ExportMetricsServiceRequest.FromString(await request.body()))
        )
        return Response(content=b"", media_type="application/x-protobuf")

    async with listening(app) as endpoint:
        environment = EnvironmentRow(id="env_native", workspace_id="ws_native", organization_id="org_native")
        values = exporter_environment(
            Export(endpoint=endpoint + "/native-metrics", interval_seconds=5),
            {"authorization": "Bearer write,=% token"},
            environment,
        )
        process = await asyncio.create_subprocess_exec(
            BINARY,
            env={
                **{name: os.environ[name] for name in ("PATH", "SystemRoot") if name in os.environ},
                **values,
                "A13N_ENVD_RUNTIME_DIR": str(tmp_path / "runtime"),
                "A13N_ENVD_CONFIG_JSON": json.dumps(
                    {"device_id": environment.id, "default_working_directory": str(tmp_path)}
                ),
            },
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            authorization, request = await asyncio.wait_for(received.get(), timeout=20)
            assert authorization == "Bearer write,=% token"
            resource = request.resource_metrics[0]
            attributes = {item.key: item.value.string_value for item in resource.resource.attributes}
            assert attributes["environment_id"] == "env_native"
            assert attributes["workspace_id"] == "ws_native"
            assert attributes["service.instance.id"] == "env_native"
            metric = next(
                metric
                for scope in resource.scope_metrics
                for metric in scope.metrics
                if metric.name == "envd_system_memory_total_bytes"
            )
            point = metric.gauge.data_points[0]
            assert {item.key: item.value.string_value for item in point.attributes}["device_id"] == "env_native"
            assert point.as_double > 0
        finally:
            process.stdin.close()
            try:
                _, stderr = await asyncio.wait_for(process.communicate(), timeout=10)
            except TimeoutError:
                process.kill()
                await process.wait()
                raise
        assert process.returncode == 0, stderr.decode()
        assert b"write,=% token" not in stderr


async def test_a_registered_target_serves_runs_and_keeps_its_token_sealed(  # type: ignore[no-untyped-def]
    service, daemons, scripted_model, runs_kit, caplog: pytest.LogCaptureFixture
) -> None:
    caplog.set_level(logging.DEBUG)
    laptop = await daemons.start("device-laptop")
    registered = await register(service, laptop.endpoint + "/")
    assert registered.status_code == 201, registered.text
    view = registered.json()
    fields = ("provider_id", "template_id", "device_id", "endpoint", "name", "status", "owner_principal_id")
    assert [view[name] for name in fields] == [
        None,
        None,
        "device-laptop",
        laptop.endpoint,
        "device-laptop",
        "ready",
        service.tenant.principal_id,
    ]
    listed = await service.client.get(f"{service.api}/environments")
    assert "token" not in view and TOKEN not in registered.text + listed.text
    row = await stored(service, view["id"])
    assert row.token is not None and TOKEN not in json.dumps(row.token) and revealed(service, row) == TOKEN.encode()

    # A run mounting the target acts in the daemon's workspace.
    agent = await runs_kit.create_agent(service, scripted_model)
    command = "echo external-$((6 * 7)) > proof.txt && cat proof.txt"
    scripted_model.call("shell_exec", {"command": command}, call_id="call_write")
    scripted_model.say("Written.")
    mount = {"name": "workspace", "environment_id": view["id"], "working_directory": str(laptop.workspace)}
    submitted = await runs_kit.start_thread(service, agent, "Write the proof", environments=[mount])
    await (await runs_kit.attempt(service))
    run = await runs_kit.sealed(service, submitted["run"]["id"])
    assert run["status"] == "completed", run["failure"]
    await scripted_model.request()
    answered = await scripted_model.request()
    [result] = [message for message in answered["messages"] if message["role"] == "tool"]
    assert "external-42" in result["content"]
    assert (laptop.workspace / "proof.txt").read_text() == "external-42\n"
    assert TOKEN not in caplog.text


@pytest.mark.parametrize("first", ["shell", "relative", "absolute"])
@pytest.mark.parametrize("directory", ["default", "override", "root", "session"])
async def test_external_mount_resolves_working_directory_on_first_use(
    service, daemons, scripted_model, runs_kit, directory, first
):
    from a13n_service.infra.db import short_session
    from a13n_service.resources.environment_instances.tables import EnvironmentBootstrapSnapshotRow
    from a13n_service.runs.environments.tables import ThreadSessionBindingRow

    from .test_skills import DOCUMENT, archive, create

    await runs_kit.pause_sweeps(service)
    laptop = await daemons.start("device-cwd")
    other = laptop.workspace.parent / "override"
    other.mkdir()
    for root, content in ((laptop.workspace, "daemon-default-marker"), (other, "override-marker")):
        (root / "marker.txt").write_text(content + "\n")
        (root / "AGENTS.md").write_text(content + "-guidance\n")

    registered = await register(service, laptop.endpoint)
    assert registered.status_code == 201, registered.text
    environment_id = registered.json()["id"]
    mount = {"name": "workspace", "environment_id": environment_id}
    expected = str(laptop.workspace)
    marker = "marker.txt"
    content = "daemon-default-marker"
    if directory in {"override", "session"}:
        expected, content = str(other), "override-marker"
        mount["session_configuration"] = {
            "working_directory": str(other if directory == "session" else laptop.workspace)
        }
        if directory == "override":
            mount["working_directory"] = expected
    elif directory == "root":
        # Exercise root routing without creating files directly in the host filesystem root.
        expected = mount["working_directory"] = "/"
        marker = (laptop.workspace / marker).as_posix().lstrip("/")

    skills = directory == "default" and first == "relative"
    config = {"lazy_environment": "on_demand"}
    if skills:
        skill = await create(service, archive({"SKILL.md": DOCUMENT}), "external-cwd-skill")
        config.update(skills=[{"skill_id": skill["id"]}], skill_sync={"mode": "isolated"})
    agent = await runs_kit.create_agent(service, scripted_model, **config)

    steps = {
        "shell": ("shell_exec", {"command": "pwd"}, expected),
        "relative": ("view", {"file_path": marker}, content),
        "absolute": ("view", {"file_path": str(Path(expected) / marker)}, content),
    }
    order = (first, *(step for step in steps if step != first))
    gate = asyncio.Event()
    for step in order:
        tool, arguments, _ = steps[step]
        scripted_model.call(tool, arguments, call_id=step, gate=gate if step == first else None)
    if not skills:
        scripted_model.say("Done")
    submitted = await runs_kit.start_thread(service, agent, "Inspect the workspace", environments=[mount])
    thread_id, run_id = submitted["thread"]["id"], submitted["run"]["id"]
    attempt = await runs_kit.attempt(service)
    try:
        initial_request = await scripted_model.request()
        if skills:
            [skill_path] = re.findall(r"<path>(\.agents/[^<>\s]+/code-review)</path>", json.dumps(initial_request))
            scripted_model.call("view", {"file_path": f"{skill_path}/SKILL.md"}, call_id="skill")
            scripted_model.say("Done")
        async with short_session(service.runtime.storage) as session:
            binding = await session.get(ThreadSessionBindingRow, (thread_id, environment_id, "default"))
            assert binding is None or not binding.head or binding.head.get("session") is None
    finally:
        gate.set()
        await attempt
    run = await runs_kit.sealed(service, run_id)
    assert run["status"] == "completed", run["failure"]
    for step in order:
        request = await scripted_model.request()
        result = next(message for message in request["messages"] if message.get("tool_call_id") == step)
        payload = json.loads(result["content"])
        assert payload["ok"] and payload["alias"] == "workspace", payload
        if step == "shell":
            assert payload["stdout"]["text"].strip() == expected, payload
        else:
            assert payload["content"].strip() == steps[step][2]

    if skills:
        request = await scripted_model.request()
        result = next(message for message in request["messages"] if message.get("tool_call_id") == "skill")
        payload = json.loads(result["content"])
        assert payload["ok"] and "# Review" in payload["content"]
        cache = laptop.workspace / ".agents" / "skill-cache"
        [document] = cache.rglob("SKILL.md")
        assert document.read_bytes() == DOCUMENT
        assert not list(cache.glob(".cache/pins/*/*"))

    if directory != "root":
        async with short_session(service.runtime.storage) as session:
            snapshot = await session.get(EnvironmentBootstrapSnapshotRow, (environment_id, expected))
            assert snapshot is not None
            assert snapshot.snapshot["files"][0]["text"].strip() == f"{content}-guidance"
            assert await session.get(EnvironmentBootstrapSnapshotRow, (environment_id, "/")) is None


async def test_every_connection_expects_the_registered_device(service, daemons, scripted_model, runs_kit) -> None:
    from a13n_service.infra.db import transaction
    from a13n_service.runs.environments.bindings import SessionHead
    from a13n_service.runs.environments.tables import ThreadSessionBindingRow

    await runs_kit.pause_sweeps(service)
    laptop = await daemons.start("device-laptop")
    environment_id = (await register(service, laptop.endpoint)).json()["id"]
    agent = await runs_kit.create_agent(service, scripted_model)
    scripted_model.call("shell_exec", {"command": "pwd"}, call_id="before-rotation")
    scripted_model.say("Connected.")
    submitted = await runs_kit.start_thread(
        service,
        agent,
        "Open the original Session",
        environments=[{"name": "workspace", "environment_id": environment_id}],
    )
    await (await runs_kit.attempt(service))
    thread_id = submitted["thread"]["id"]

    async def binding():
        async with transaction(service.runtime.storage) as db:
            row = await db.get_one(ThreadSessionBindingRow, (thread_id, environment_id, "default"))
            return row.version, row.configuration, SessionHead.model_validate(row.head)

    before_version, before_policy, before = await binding()
    assert before.session is not None

    # The endpoint now reaches another daemon: the next connection is refused, and so is re-verifying it.
    await daemons.stop(laptop)
    await daemons.start("device-impostor", port=laptop.port)
    adapter = await execution_connector(service.runtime, await target(service, environment_id))
    with pytest.raises(EnvironmentProviderError) as refused:
        await adapter.open()
    # The daemon refuses a connection that expects another device before any session opens.
    assert refused.value.code == "provider_device_mismatch"
    mismatch = await change(service, environment_id, {"token": TOKEN})
    assert mismatch.status_code == 409 and details(mismatch)["reason"] == "provider_device_mismatch", mismatch.text

    # The device moved and its token rotated: a new endpoint comes with its token, stored once they reach it.
    moved = await daemons.start("device-laptop", token="rotated-token")
    alone = await change(service, environment_id, {"endpoint": moved.endpoint})
    assert alone.status_code == 400 and details(alone)["fields"][0]["field"] == "token"
    # A daemon refusing the token answers no differently from one that cannot be reached.
    refused_token = await change(service, environment_id, {"endpoint": moved.endpoint, "token": TOKEN})
    assert refused_token.status_code == 503, refused_token.text
    assert details(refused_token)["reason"] == "provider_connection_failed"
    changed = await change(
        service, environment_id, {"endpoint": moved.endpoint, "token": "rotated-token", "name": "Mine"}
    )
    assert changed.status_code == 200, changed.text
    assert (changed.json()["endpoint"], changed.json()["name"]) == (moved.endpoint, "Mine")
    row = await stored(service, environment_id)
    assert (row.endpoint, row.provider_identity, row.handle) == (moved.endpoint, None, None)
    assert revealed(service, row) == b"rotated-token" and "rotated-token" not in changed.text
    adapter = await execution_connector(service.runtime, await target(service, environment_id))
    async with await adapter.open():
        pass
    assert await binding() == (before_version, before_policy, before)
    scripted_model.call("shell_exec", {"command": "pwd"}, call_id="after-rotation")
    scripted_model.say("Reconnected.")
    follow = await runs_kit.submit(service, thread_id, runs_kit.message(agent, "Use the moved Device"))
    assert follow.status_code == 201, follow.text
    await (await runs_kit.attempt(service))
    assert (await runs_kit.get_run(service, follow.json()["run"]["id"]))["status"] == "completed"
    version, policy, after = await binding()
    assert (version, policy, after.version) == (before_version, before_policy, before.version)
    # The probe did not change the binding. A new ordinary request can use the
    # authenticated Device's successor Session after the transport moves.
    assert after.session is not None
    assert after.session_version == before.session_version
    assert after.session.configuration_digest == before.session.configuration_digest
    assert after.session.descriptor.device_id == before.session.descriptor.device_id
    assert after.session.descriptor.generation != before.session.descriptor.generation
    assert after.session.descriptor.session_id != before.session.descriptor.session_id


async def test_reverse_device_real_envd_export_cross_replica_query_and_revocation(service, tmp_path, monkeypatch):
    import time
    from dataclasses import replace

    from a13n_envd_client import EIPDeviceConnection
    from a13n_service.runs.environments.monitoring.proxy import Proxy, lease_key
    from websockets.asyncio.client import connect
    from websockets.exceptions import InvalidStatus

    from .conftest import listening
    from .test_monitoring_devices import allow_loopback, registration
    from .test_monitoring_export import receiver
    from .test_monitoring_proxy import controlled

    owner = await controlled(service)
    allow_loopback(service, monkeypatch)
    owner_runtime = service.app.state.runtime
    peer = Proxy(replace(owner_runtime, metrics_proxy=None))
    tasks = [asyncio.create_task(owner.route()), asyncio.create_task(peer.route())]
    await asyncio.wait_for(asyncio.gather(owner.ready.wait(), peer.ready.wait()), timeout=5)

    async def no_session(*args, **kwargs):
        pytest.fail("Reverse monitoring must not create an execution Session")

    monkeypatch.setattr(EIPDeviceConnection, "open_session", no_session)
    original_metrics = EIPDeviceConnection.metrics

    async def metrics(device):
        assert service.runtime.storage.engine.pool.checkedout() == 0
        return await original_metrics(device)

    monkeypatch.setattr(EIPDeviceConnection, "metrics", metrics)
    try:
        async with receiver() as (destination, deliveries), listening(service.app) as endpoint:
            created = await service.client.post(
                f"{service.api}/metrics-data-sources",
                json={
                    "name": "Reverse export",
                    "config": {"collection": "proxy", "export": {"endpoint": destination}},
                    "export_credentials": {"headers": {"authorization": "Bearer reverse-write"}},
                },
            )
            assert created.status_code == 201, created.text
            registered = await registration(service, source=created.json()["id"])
            row, token = registered.json()["device"], registered.json()["token"]
            url = endpoint.replace("http://", "ws://") + f"/api/v1/devices/{row['id']}/connect"
            credential = tmp_path / "reverse-token"
            credential.write_text(token)
            credential.chmod(0o600)
            process = await asyncio.create_subprocess_exec(
                BINARY,
                env={
                    **{name: os.environ[name] for name in ("PATH", "SystemRoot") if name in os.environ},
                    "A13N_ENVD_DEVICE_ID": row["device_id"],
                    "A13N_ENVD_RUNTIME_DIR": str(tmp_path / "reverse-runtime"),
                    "A13N_ENVD_TRANSPORT": "reverse_websocket",
                    "A13N_ENVD_REVERSE_WS_URL": url,
                    "A13N_ENVD_REVERSE_WS_CREDENTIAL_FILE": str(credential),
                    "A13N_ENVD_CONFIG_JSON": json.dumps(
                        {"default_working_directory": str(tmp_path), "monitoring": {"sample_interval_ms": 1000}}
                    ),
                },
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
            )
            try:
                async with asyncio.timeout(10):
                    while row["id"] not in owner.reverse:
                        assert process.returncode is None
                        await asyncio.sleep(0.01)
                    await owner.reverse[row["id"]].acquire_device(expected_device_id=row["device_id"])
                    while True:
                        await owner.poll(row["id"])
                        entry = owner.entries[row["id"]]
                        if entry.cache.report is not None and entry.cache.report.sample is not None:
                            break
                        await asyncio.sleep(0.02)
                # A second replica routes reads to the carrier owner; it never claims or dials the Device.
                service.app.state.runtime = replace(owner_runtime, metrics_proxy=peer)
                now = time.time()
                query = await service.client.post(
                    f"{service.api}/devices/{row['id']}/metrics/query",
                    json={
                        "metric": "system_memory_used_bytes",
                        "start": now - 3600,
                        "end": now + 1,
                        "step": 60,
                    },
                )
                assert query.status_code == 200, query.text
                assert query.json()["history"]["series"][0]["points"][0][2] > 0
                assert not peer.entries
                with pytest.raises(InvalidStatus):
                    async with connect(
                        url,
                        subprotocols=["eip.v1"],
                        additional_headers={"authorization": "Bearer " + token},
                        compression=None,
                    ):
                        pytest.fail("Second replica admitted an already owned Device")
                service.app.state.runtime = owner_runtime
                exporter = asyncio.create_task(owner.exporter.run())
                try:
                    await asyncio.wait_for(owner.exporter.queue.join(), timeout=5)
                finally:
                    exporter.cancel()
                    await asyncio.gather(exporter, return_exceptions=True)
                assert len(deliveries) == 1
                scheme, credential_value = deliveries[0][1]["authorization"].split(" ", 1)
                assert scheme.lower() == "bearer" and credential_value == "reverse-write"
                metric = next(
                    metric
                    for metric in deliveries[0][2].resource_metrics[0].scope_metrics[0].metrics
                    if metric.name == "envd_system_memory_total_bytes"
                )
                attributes = {a.key: a.value.string_value for a in metric.gauge.data_points[0].attributes}
                assert attributes["device_registration_id"] == row["id"]
                assert "environment_id" not in attributes
                rotated = await service.client.post(
                    f"{service.api}/devices/{row['id']}/rotate-credential",
                    headers={"if-match": registered.headers["etag"]},
                )
                assert rotated.status_code == 200, rotated.text
                await owner.poll(row["id"])
                assert row["id"] not in owner.reverse
                assert await service.runtime.redis.get(lease_key(row["id"])) is None
                with pytest.raises(InvalidStatus):
                    async with connect(
                        url,
                        subprotocols=["eip.v1"],
                        additional_headers={"authorization": "Bearer " + token},
                        compression=None,
                    ):
                        pytest.fail("Rotated credential reconnected")
            finally:
                if process.returncode is None:
                    process.terminate()
                _, stderr = await asyncio.wait_for(process.communicate(), timeout=5)
                assert token.encode() not in stderr
    finally:
        service.app.state.runtime = owner_runtime
        for task in tasks:
            task.cancel()
        await asyncio.gather(*tasks, return_exceptions=True)
        for identity, entry in list(owner.entries.items()):
            await owner.drop(identity, expected=entry)
        await owner.exporter.close()
        await peer.exporter.close()


@pytest.mark.parametrize(("lost_cleanup", "successor"), [(False, False), (True, True)])
async def test_thread_sessions_survive_attempt_and_run_replacement(
    service, daemons, scripted_model, runs_kit, monkeypatch, lost_cleanup, successor
):
    from a13n_envd_client import EIPSession
    from a13n_harness.environment.session_recovery import EnvdSessionState
    from a13n_service.infra.db import transaction
    from a13n_service.runs.environments.tables import ThreadSessionBindingRow
    from a13n_service.runs.seal import LeaseExpirer
    from a13n_service.runs.tables import AttemptRow, RunRow
    from sqlalchemy import update

    await runs_kit.pause_sweeps(service)
    laptop = await daemons.start("device-recovery")
    environment_id = (await register(service, laptop.endpoint)).json()["id"]
    agent = await runs_kit.create_agent(service, scripted_model)
    scripted_model.call("shell_exec", {"command": "echo first >> proof.txt"}, call_id="call_first")
    first_gate = asyncio.Event()
    scripted_model.say("Interrupted", gate=first_gate)
    submitted = await runs_kit.start_thread(
        service,
        agent,
        "Write proof",
        environments=[{"name": "workspace", "environment_id": environment_id}],
    )
    run_id = submitted["run"]["id"]

    async def saved_state():
        async with transaction(service.runtime.storage) as session:
            row = await session.get_one(ThreadSessionBindingRow, (submitted["thread"]["id"], environment_id, "default"))
            return EnvdSessionState.model_validate(row.head["session"])

    first = await runs_kit.attempt(service)
    await scripted_model.request()
    await scripted_model.request()
    saved = await saved_state()
    original = saved.descriptor
    assert original.working_directory == str(laptop.workspace)
    assert TOKEN not in saved.model_dump_json()

    async def lose_remote_cleanup(session):
        # Simulate the remote effect of worker loss while still releasing local
        # test tasks/carriers. Production cleanup remains unchanged.
        session._finish()

    with monkeypatch.context() as patch:
        if lost_cleanup:
            patch.setattr(EIPSession, "detach", lose_remote_cleanup)
        first.cancel()
        with pytest.raises(asyncio.CancelledError):
            await first
    first_gate.set()
    async with transaction(service.runtime.storage) as session:
        await session.execute(
            update(AttemptRow).where(AttemptRow.run_id == run_id).values(lease_expires_at=AttemptRow.created_at)
        )
    await LeaseExpirer(service.runtime, batch=10)()
    async with transaction(service.runtime.storage) as session:
        await session.execute(update(RunRow).where(RunRow.id == run_id).values(available_at=RunRow.created_at))

    if successor:
        # A new user turn inherits the Thread's continuing context independently
        # of the Run checkpoint and old worker's transport cleanup.
        response = await service.client.post(f"{service.api}/runs/{run_id}/cancel")
        assert response.status_code == 200, response.text
        assert (await saved_state()).descriptor.session_id == original.session_id
        response = await runs_kit.submit(service, submitted["thread"]["id"], runs_kit.message(agent, "Continue"))
        assert response.status_code == 201, response.text
        run_id = response.json()["run"]["id"]

    scripted_model.call("shell_exec", {"command": "echo second >> proof.txt"}, call_id="call_second")
    gate = asyncio.Event()
    scripted_model.say("Recovered", gate=gate)
    second = await runs_kit.attempt(service)
    try:
        await scripted_model.request()
        await scripted_model.request()
        restored = await saved_state()
        current = restored.descriptor
        assert current.session_id == original.session_id
        assert current.generation == original.generation
        assert current.working_directory == original.working_directory
        assert (laptop.workspace / "proof.txt").read_text() == "first\nsecond\n"
    finally:
        gate.set()
        await second
    assert (await runs_kit.get_run(service, run_id))["status"] == "completed"
    assert (await saved_state()).descriptor.session_id == original.session_id


@pytest.mark.parametrize("outcome", ["complete", "cancel", "transient_cancel", "session_gone"])
async def test_retained_shell_recovers_original_process_after_run_seals(
    service, daemons, scripted_model, runs_kit, outcome, monkeypatch
):
    from dataclasses import replace

    from a13n_envd_client import EIPDeviceConnection, EIPTransportError
    from a13n_envd_client.eip.v1.client import EIPClient
    from a13n_service.infra import outbox
    from a13n_service.infra.db import transaction
    from a13n_service.runs.tables import ToolExecutionRow
    from a13n_service.runs.tool_executions.claims import claim_shells
    from a13n_service.runs.tool_executions.delivery import tool_results
    from sqlalchemy import select

    released = []
    release = EIPClient.process_release

    async def observed_release(client, params):
        result = await release(client, params)
        released.append(params.handle)
        return result

    monkeypatch.setattr(EIPClient, "process_release", observed_release)
    await runs_kit.pause_sweeps(service)
    daemon = await daemons.start("device-retained")
    environment_id = (await register(service, daemon.endpoint)).json()["id"]
    agent = await runs_kit.create_agent(service, scripted_model)
    scripted_model.call(
        "shell_exec",
        {"command": "echo admitted >> admissions; while [ ! -f finish ]; do sleep 0.05; done; echo original-result"},
        call_id="call-retained",
    )
    scripted_model.say("The command is still running.")
    submitted = await runs_kit.start_thread(
        service,
        agent,
        "Start a retained command",
        environments=[
            {"name": "workspace", "environment_id": environment_id, "working_directory": str(daemon.workspace)}
        ],
        options={"execution": {"tools": {"mode": "auto", "foreground_wait_seconds": 0.1}}},
    )
    await (await runs_kit.attempt(service))
    thread_id, run_id = submitted["thread"]["id"], submitted["run"]["id"]
    assert (await runs_kit.get_run(service, run_id))["status"] == "completed"

    async def original():
        async with transaction(service.runtime.storage) as session:
            row = await session.scalar(select(ToolExecutionRow).where(ToolExecutionRow.run_id == run_id))
            assert row is not None
            return row.id, row.shell

    async with asyncio.timeout(10):
        while True:
            execution_id, shell = await original()
            if shell is not None and shell["process"]["identity"] is not None:
                break
            await asyncio.sleep(0.02)
    original_identity = shell["process"]["identity"]
    if outcome == "complete":
        from a13n_service.runs.claim import claim
        from a13n_service.runs.environments.tables import ThreadSessionBindingRow

        async with transaction(service.runtime.storage) as session:
            binding = await session.get_one(ThreadSessionBindingRow, (thread_id, environment_id, "default"))
            original_head = binding.head
        scripted_model.say("The original command is still running.")
        following = await runs_kit.submit(
            service,
            thread_id,
            runs_kit.message(
                agent,
                "Continue while it runs",
                options={
                    "configuration": {
                        "extensions": {"test.partition": "successor"},
                        "private_network_access": "allow_local",
                    },
                },
            ),
        )
        assert following.status_code == 201, following.text
        assert await claim(service.runtime, worker_id="worker-other", worker_build="test", limit=1) == []
        unrelated = await runs_kit.start_thread(service, agent, "Unrelated work")
        (other,) = await claim(service.runtime, worker_id="worker-other", worker_build="test", limit=1)
        assert other.thread_id == unrelated["thread"]["id"]
        await (await runs_kit.attempt(service))
        assert (await runs_kit.get_run(service, following.json()["run"]["id"]))["status"] == "completed"
        assert any(record.execution_id == execution_id for record in service.runtime.executions.active)
        async with transaction(service.runtime.storage) as session:
            binding = await session.get_one(ThreadSessionBindingRow, (thread_id, environment_id, "default"))
            # Run configuration no longer partitions Session identity.
            assert binding.head == original_head

    # A scanner must not rotate the lease of its own still-detaching supervisor.
    async with transaction(service.runtime.storage) as session:
        row = await session.get_one(ToolExecutionRow, execution_id)
        row.lease_expires_at = row.created_at
    assert await claim_shells(service.runtime, worker_id="worker-test", limit=10) == []
    assert service.runtime.executions.yield_shell(execution_id)
    await service.runtime.executions.join()
    if outcome == "complete":
        from a13n_service.infra.db import lock
        from a13n_service.infra.errors import ServiceError
        from a13n_service.runs.environments import bindings
        from a13n_service.runs.environments.schemas import SessionConfiguration
        from a13n_service.runs.schemas import EnvironmentMount
        from a13n_service.runs.tables import ThreadRow

        # No active Run or live supervisor remains. The unfinished durable tool
        # still pins its original binding even after its worker lease expires.
        with pytest.raises(ServiceError) as busy:
            async with transaction(service.runtime.storage) as session:
                thread = await lock(session, ThreadRow, thread_id)
                await bindings.admit(
                    session,
                    thread,
                    [
                        EnvironmentMount(
                            name="workspace",
                            environment_id=environment_id,
                            session_configuration=SessionConfiguration(working_directory=str(daemon.workspace)),
                        )
                    ],
                )
        assert busy.value.details["reason"] == "environment_busy"
        assert busy.value.details["execution_id"] == execution_id
        assert busy.value.details["run_id"] is None
    if outcome == "cancel":
        async with transaction(service.runtime.storage) as session:
            row = await session.get_one(ToolExecutionRow, execution_id)
            row.cancel_requested_at = row.created_at
    elif outcome == "revoked":
        from .test_platform_tools import set_role

        async with transaction(service.runtime.storage) as session:
            await set_role(session, service, "viewer")

    if outcome == "session_gone":
        from a13n_envd_client import HttpTransport
        from a13n_harness.environment.session_recovery import EnvdSessionState
        from a13n_service.runs.environments.tables import ThreadSessionBindingRow

        async with transaction(service.runtime.storage) as session:
            binding = await session.get_one(ThreadSessionBindingRow, (thread_id, environment_id, "default"))
            saved = EnvdSessionState.model_validate(binding.head["session"])
        async with await EIPDeviceConnection.initialize(
            HttpTransport(daemon.endpoint, TOKEN), expected_device_id=daemon.device_id
        ) as device:
            native = await device.attach_session(saved.descriptor)
            await native.close()
        assert daemon.process.returncode is None

    # A fresh Runtime has no in-memory invocation, Session or native process handle.
    successor = replace(service.runtime)
    try:
        if outcome in {"transient", "transient_cancel"}:

            async def unavailable(*args, **kwargs):
                raise EIPTransportError("Temporary carrier outage")

            with monkeypatch.context() as patch:
                patch.setattr(EIPDeviceConnection, "attach_session", unavailable)
                from a13n_service.infra.db import now

                for attempt in range(2):
                    if outcome == "transient_cancel" and attempt == 1:
                        async with transaction(service.runtime.storage) as session:
                            row = await session.get_one(ToolExecutionRow, execution_id)
                            row.cancel_requested_at = row.created_at
                    await successor.executions.recover("worker-successor")
                    await asyncio.wait_for(successor.executions.join(), 10)
                    # Repeated outages wait a lease interval, without losing native identity.
                    assert await claim_shells(successor, worker_id="worker-successor", limit=1) == []
                    async with transaction(service.runtime.storage) as session:
                        row = await session.get_one(ToolExecutionRow, execution_id)
                        current = await now(session)
                        assert (row.lease_expires_at - current).total_seconds() > 0
                        row.lease_expires_at = current
            pending = await successor.executions.store.get(thread_id, execution_id)
            assert pending is not None and not pending.record.terminal
            assert pending.record.cancel_requested is (outcome == "transient_cancel")
            assert pending.shell is not None and pending.shell.process.identity is not None
            assert pending.shell.process.identity.model_dump(mode="json") == original_identity
            assert not released
        await successor.executions.recover("worker-successor")
        assert [record.execution_id for record in successor.executions.active] == [execution_id]
        if outcome in {"complete", "transient"}:
            (daemon.workspace / "finish").touch()
        await asyncio.wait_for(successor.executions.join(), 15)
        result = await successor.executions.result(thread_id, execution_id)
        assert result is not None
        expected = (
            "lost"
            if outcome == "session_gone"
            else "succeeded"
            if outcome in {"complete", "transient"}
            else "cancelled"
        )
        assert result.record.status == expected, result
        if outcome in {"complete", "transient"}:
            assert "original-result" in json.dumps(result.result)
        assert (await original())[1]["process"]["identity"] == original_identity
        assert len(released) == (0 if outcome == "session_gone" else 1)
        assert (daemon.workspace / "admissions").read_text() == "admitted\n"
        deliveries = await outbox.claim(
            successor.storage, "tool_result", owner="control", limit=10, lease_seconds=60, max_attempts=12
        )
        assert len(deliveries) == 1
        await tool_results(service.runtime)(deliveries[0])
    finally:
        (daemon.workspace / "finish").touch()
        await successor.executions.close()


@pytest.mark.parametrize(
    "lose_response,graceful,device_restarted", [(True, False, False), (False, True, False), (True, False, True)]
)
async def test_retained_shell_survives_worker_replacement(
    service, daemons, scripted_model, runs_kit, tmp_path, lose_response, graceful, device_restarted
):
    """Restored work is supervised by a successor Worker, with honest settlement on Device restart."""
    import signal
    import sys
    from contextlib import asynccontextmanager

    import httpx2
    from a13n_service.infra import outbox
    from a13n_service.infra.db import transaction
    from a13n_service.runs.tables import RunRow, ToolExecutionRow
    from a13n_service.runs.tool_executions.delivery import tool_results
    from sqlalchemy import select

    await runs_kit.pause_sweeps(service)
    settings = service.runtime.settings
    environment = {key: value for key, value in os.environ.items() if not key.startswith("A13N_")}
    environment.update(
        A13N_DATABASE__URL=settings.database.url.get_secret_value(),
        A13N_DATABASE__AUTO_MIGRATE="false",
        A13N_REDIS__URL=settings.redis.url.get_secret_value(),
        A13N_OBJECTS__ROOT=str(settings.objects.root.resolve()),
        A13N_OBJECTS__TIMEOUT="0.5",
        A13N_ENCRYPTION__ACTIVE_KEY_ID=settings.encryption.active_key_id,
        A13N_ENCRYPTION__KEYS=json.dumps(
            {key: value.get_secret_value() for key, value in settings.encryption.keys.items()}
        ),
        A13N_PROVIDERS__REQUIRE_HTTPS="false",
        A13N_PROVIDERS__PRIVATE_NETWORK_ACCESS="allow_local",
        A13N_SERVER__HOST="127.0.0.1",
        A13N_SERVER__READINESS_TIMEOUT="30",
        A13N_WORKER__LEASE_SECONDS="6",
        A13N_WORKER__SCAN_SECONDS="0.05",
        A13N_WORKER__AUTHORITY_SECONDS="0.5",
    )
    admitted = tmp_path / "native.json"
    # Stop between native admission and persistence of its response. The successor
    # must resolve the durable start correlation instead of running the command again.
    fault = f"""
import asyncio
from pathlib import Path
from a13n_service.runs.tool_executions.store import Store
save = Store.save
async def hold_response(self, execution):
    if execution.shell is not None and execution.shell.process.identity is not None:
        Path({str(admitted)!r}).write_text(execution.shell.process.model_dump_json())
        await asyncio.Event().wait()
    await save(self, execution)
Store.save = hold_response
"""

    @asynccontextmanager
    async def worker(name, *, lose=False):
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            port = probe.getsockname()[1]
        log = tmp_path / f"{name}.log"
        with log.open("wb") as output:
            process = await asyncio.create_subprocess_exec(
                sys.executable,
                "-c",
                (fault if lose else "") + "\nfrom a13n_service.cli import main; main()",
                "run",
                "--role",
                "worker",
                env={**environment, "A13N_SERVER__PORT": str(port)},
                stdout=output,
                stderr=output,
            )
            try:
                async with httpx2.AsyncClient() as client, asyncio.timeout(30):
                    while True:
                        assert process.returncode is None, log.read_text()
                        try:
                            response = await client.get(f"http://127.0.0.1:{port}/readyz")
                            if response.status_code == 200:
                                break
                        except httpx2.TransportError:
                            pass
                        await asyncio.sleep(0.05)
                yield process
            finally:
                if process.returncode is None:
                    process.kill()
                await asyncio.wait_for(process.wait(), 5)

    daemon = await daemons.start("device-worker-crash")
    environment_id = (await register(service, daemon.endpoint)).json()["id"]
    agent = await runs_kit.create_agent(service, scripted_model)
    scripted_model.call(
        "shell_exec",
        {"command": "echo admitted >> admissions; while [ ! -f finish ]; do sleep 0.05; done; echo original-result"},
        call_id="call-worker-crash",
    )
    scripted_model.say("The command is still running.")
    async with worker("first", lose=lose_response) as first:
        submitted = await runs_kit.start_thread(
            service,
            agent,
            "Start a retained command",
            environments=[
                {"name": "workspace", "environment_id": environment_id, "working_directory": str(daemon.workspace)}
            ],
            options={"execution": {"tools": {"mode": "auto", "foreground_wait_seconds": 0.1}}},
        )
        thread_id, run_id = submitted["thread"]["id"], submitted["run"]["id"]

        async def saved():
            async with transaction(service.runtime.storage) as session:
                row = await session.scalar(select(ToolExecutionRow).where(ToolExecutionRow.run_id == run_id))
                return None if row is None else (row.id, row.worker_id, row.shell)

        async with asyncio.timeout(30):
            while True:
                original = await saved()
                if original is not None and original[2] is not None:
                    if admitted.exists() if lose_response else original[2]["process"]["identity"] is not None:
                        break
                assert first.returncode is None
                await asyncio.sleep(0.05)
            while (await runs_kit.get_run(service, run_id))["status"] != "completed":
                await asyncio.sleep(0.05)
        execution_id, owner, shell = original
        identity = json.loads(admitted.read_text())["identity"] if lose_response else shell["process"]["identity"]
        if lose_response:
            assert shell["process"]["identity"] is None
        async with worker("successor") as successor:
            assert (await saved())[1] == owner
            if graceful:
                first.terminate()
            else:
                first.kill()
            await asyncio.wait_for(first.wait(), 15)
            if graceful:
                # Uvicorn re-raises the captured signal after lifespan shutdown.
                assert first.returncode == -signal.SIGTERM, (tmp_path / "first.log").read_text()
            if device_restarted:
                await daemons.stop(daemon)
                daemon = await daemons.start(daemon.device_id, port=daemon.port)
            async with asyncio.timeout(30):
                while (await saved())[1] == owner:
                    assert successor.returncode is None
                    await asyncio.sleep(0.05)
                if not device_restarted:
                    (daemon.workspace / "finish").touch()
                while True:
                    result = await service.runtime.executions.result(thread_id, execution_id)
                    if result is not None and result.record.terminal:
                        break
                    await asyncio.sleep(0.05)
            if device_restarted:
                assert result.record.status == "lost", result.record.model_dump()
                assert result.record.error is not None
                assert "outcome and side effects are unknown" in result.record.error
                assert (await saved())[2]["process"]["identity"] is None
            else:
                assert result.record.status == "succeeded", result.record.model_dump()
                assert "original-result" in json.dumps(result.result)
                assert (await saved())[2]["process"]["identity"] == identity
            assert (daemon.workspace / "admissions").read_text() == "admitted\n"
            deliveries = await outbox.claim(
                service.runtime.storage, "tool_result", owner="control", limit=10, lease_seconds=60, max_attempts=12
            )
            assert len(deliveries) == 1
            scripted_model.say(
                "The outcome of the original command is unknown."
                if device_restarted
                else "The original command completed after worker replacement."
            )
            await tool_results(service.runtime)(deliveries[0])
            await tool_results(service.runtime)(deliveries[0])
            async with asyncio.timeout(30):
                while True:
                    async with transaction(service.runtime.storage) as session:
                        runs = list(await session.scalars(select(RunRow).where(RunRow.thread_id == thread_id)))
                        assert len(runs) == 2
                        continuation = next(run for run in runs if run.id != run_id)
                        if continuation.status == "completed":
                            row = await session.get_one(ToolExecutionRow, execution_id)
                            assert row.first_delivered_at is not None
                            break
                        assert continuation.status in {"accepted", "running"}, continuation.status
                    assert successor.returncode is None
                    await asyncio.sleep(0.05)


async def test_thread_context_cache_restores_bindings_and_fences_checkpoints(
    service, daemons, scripted_model, runs_kit
):
    import gc
    import weakref

    from a13n_envd_client import EIPDeviceConnection, HttpTransport
    from a13n_envd_client.eip.v1 import SessionConfiguration
    from a13n_service.infra.db import transaction
    from a13n_service.runs.attempts import LeaseLost
    from a13n_service.runs.claim import claim
    from a13n_service.runs.environments.contexts import Contexts
    from a13n_service.runs.environments.tables import ThreadExecutionContextRow, ThreadSessionBindingRow
    from a13n_service.runs.schemas import EnvironmentMount
    from a13n_service.runs.tables import AttemptRow, RunRow

    await runs_kit.pause_sweeps(service)
    daemon = await daemons.start("device-context-cache")
    environment_id = (await register(service, daemon.endpoint)).json()["id"]
    agent = await runs_kit.create_agent(service, scripted_model)
    submitted = await runs_kit.start_thread(
        service,
        agent,
        "Claim a context",
        environments=[
            {"name": "workspace", "environment_id": environment_id, "working_directory": str(daemon.workspace)}
        ],
    )
    (lease,) = await claim(service.runtime, worker_id="worker-context", worker_build="test", limit=1)
    assert lease.thread_id == submitted["thread"]["id"]
    async with transaction(service.runtime.storage) as db:
        run = await db.get_one(RunRow, lease.run_id)
        mount = EnvironmentMount.model_validate(run.environment_mounts[0])
    contexts = Contexts(service.runtime)
    recovery = await contexts.get(lease, mount)
    assert (await contexts.get(lease, mount)).owner is recovery.owner
    changed_mount = await contexts.get(lease, mount.model_copy(update={"name": "other", "working_directory": "/tmp"}))
    assert changed_mount.owner is recovery.owner
    independent = await contexts.get(lease, mount.model_copy(update={"session_binding": "independent"}))
    assert independent.owner is not recovery.owner
    options = dict(
        target=environment_id,
        expected_device_id=daemon.device_id,
        configuration=SessionConfiguration(),
        required_methods=frozenset(),
        expected_boundary=None,
    )
    async with await EIPDeviceConnection.initialize(
        HttpTransport(daemon.endpoint, TOKEN), expected_device_id=daemon.device_id
    ) as device:
        async with recovery.borrow(device, **options) as native:
            async with changed_mount.borrow(device, **options) as shared:
                assert shared is native
            legacy_descriptor = native.descriptor.model_dump(mode="json")
        saved = recovery.owner.recovery.state
        assert saved is not None
    async with transaction(service.runtime.storage) as session:
        row = await session.get_one(ThreadSessionBindingRow, (lease.thread_id, environment_id, mount.session_binding))
        legacy = {key: value for key, value in row.head["session"].items() if key != "schema_version"}
        row.head = {**row.head, "session": {**legacy, "descriptor": legacy_descriptor}}
    reference = weakref.ref(recovery.owner)
    del recovery, changed_mount
    gc.collect()
    assert reference() is None
    restored = await contexts.get(lease, mount)
    async with await EIPDeviceConnection.initialize(
        HttpTransport(daemon.endpoint, TOKEN), expected_device_id=daemon.device_id
    ) as device:
        async with restored.borrow(device, **options) as native:
            assert native.session_id == saved.descriptor.session_id
        saved = restored.owner.recovery.state
        assert saved is not None
    async with transaction(service.runtime.storage) as session:
        binding = await session.get_one(
            ThreadSessionBindingRow, (lease.thread_id, environment_id, mount.session_binding)
        )
        assert binding.head["session"]["schema_version"] == 1
        assert binding.head["session"]["descriptor"]["session_id"] == saved.descriptor.session_id
        assert "boundary" not in binding.head["session"]["descriptor"]
        row = await session.get_one(ThreadExecutionContextRow, lease.thread_id)
        row.generation += 1
    with pytest.raises(LeaseLost):
        await restored.owner._checkpoint(saved)
    current = await contexts.get(lease, mount)
    assert current.owner is not restored.owner
    current.owner._head = await current.owner._read(mount)
    async with transaction(service.runtime.storage) as session:
        attempt = await session.get_one(AttemptRow, lease.attempt_id)
        attempt.lease_expires_at = attempt.created_at
    with pytest.raises(LeaseLost):
        await current.owner._checkpoint(saved)
    async with transaction(service.runtime.storage) as session:
        row = await session.get_one(ThreadExecutionContextRow, lease.thread_id)
        row.worker_id = "worker-replacement"
    with pytest.raises(LeaseLost):
        await contexts.get(lease, mount)


async def test_thread_context_refreshes_on_control_takeover_and_rejects_stale_publication(
    service, daemons, scripted_model, runs_kit
):
    from a13n_envd_client import EIPDeviceConnection, HttpTransport
    from a13n_envd_client.eip.v1 import SessionConfiguration
    from a13n_service.infra.db import transaction
    from a13n_service.runs.attempts import LeaseLost
    from a13n_service.runs.claim import claim
    from a13n_service.runs.environments.contexts import Contexts, binding_key
    from a13n_service.runs.environments.tables import ThreadSessionBindingRow
    from a13n_service.runs.schemas import EnvironmentMount
    from a13n_service.runs.tables import RunRow

    await runs_kit.pause_sweeps(service)
    daemon = await daemons.start("device-control-takeover")
    environment_id = (await register(service, daemon.endpoint)).json()["id"]
    agent = await runs_kit.create_agent(service, scripted_model)
    mounts = [{"name": "workspace", "environment_id": environment_id, "working_directory": str(daemon.workspace)}]
    await runs_kit.start_thread(service, agent, "Claim a context", environments=mounts)
    (lease,) = await claim(service.runtime, worker_id="worker-context", worker_build="test", limit=1)
    async with transaction(service.runtime.storage) as db:
        run = await db.get_one(RunRow, lease.run_id)
        mount = EnvironmentMount.model_validate(run.environment_mounts[0])
    first_control = Contexts(service.runtime)
    cached = await first_control.get(lease, mount)
    second_control = Contexts(service.runtime)
    original = await second_control.for_control(
        lease.thread_id, lease.run_id, lease.worker_id, environment_id, mount.name
    )
    async with await EIPDeviceConnection.initialize(
        HttpTransport(daemon.endpoint, TOKEN), expected_device_id=daemon.device_id
    ) as device:
        options = dict(
            target=environment_id,
            expected_device_id=daemon.device_id,
            configuration=SessionConfiguration(),
            required_methods=frozenset(),
            expected_boundary=None,
        )
        async with original.borrow(device, **options) as session:
            session_id = session.session_id
        assert cached.owner.recovery.state is None
        restored = await first_control.for_control(
            lease.thread_id, lease.run_id, lease.worker_id, environment_id, mount.name
        )
        assert restored.owner is cached.owner
        async with restored.borrow(device, **options) as current:
            assert current.session_id == session_id
            saved_original = original.owner.recovery.state
            assert saved_original is not None
            assert current.descriptor.owner_epoch > saved_original.descriptor.owner_epoch
            with pytest.raises(LeaseLost):
                await original.owner._checkpoint(saved_original)
            async with transaction(service.runtime.storage) as db:
                row = await db.get_one(ThreadSessionBindingRow, (lease.thread_id, *binding_key(mount)))
                saved = row.head
                assert saved["session"]["descriptor"]["owner_epoch"] == current.descriptor.owner_epoch
            await current.close()


@pytest.mark.parametrize("reconnect", ["resume", "restart"])
async def test_client_environment_runs_on_reverse_daemon_and_streams_files(
    service, tmp_path, scripted_model, runs_kit, monkeypatch, reconnect
):
    from contextlib import AsyncExitStack

    from a13n_service.app import open_runtime
    from a13n_service.distribution import OSS
    from a13n_service.infra.db import transaction
    from a13n_service.runs.claim import claim
    from a13n_service.runs.environments.clients.observations import Incarnation
    from a13n_service.runs.environments.clients.schemas import Registration
    from a13n_service.runs.environments.clients.service import register as register_client
    from a13n_service.runs.environments.clients.worker import Target
    from a13n_service.runs.environments.schemas import DEFAULT_MOUNT_PERMISSIONS
    from a13n_service.runs.environments.tables import ThreadSessionBindingRow

    from .client_envd_support import (
        check_cancelled_transfer_open,
        check_client_revocation,
        check_interrupted_upload,
        check_long_client_command,
        check_lost_start_reply,
        check_lost_transfer_open_reply,
        check_retained_client_process,
        check_screen_stream,
        check_stale_client_request,
        check_transfer_cancellation_and_timeout,
        check_wrong_device,
        following_tool_results,
        interrupt_control_subscription,
    )
    from .conftest import listening
    from .test_metrics_queries import builder
    from .test_platform_tools import set_role

    workspace = (tmp_path / "client-project").resolve()
    workspace.mkdir()
    permissions = DEFAULT_MOUNT_PERMISSIONS.model_dump(mode="json")
    permissions["operations"].append("environment.computer.observe")
    created = await register_client(
        service.runtime,
        await builder(service),
        service.tenant.workspace_id,
        Registration.model_validate(
            {
                "device_id": "device-client",
                "name": "My computer",
                "default_working_directory": str(workspace),
                "permission_ceiling": permissions,
            }
        ),
    )
    identity = created.client.environment.id
    token_file = tmp_path / "attachment-token"
    assert created.token is not None
    token_file.write_text(created.token)
    token_file.chmod(0o600)
    agent = await runs_kit.create_agent(service, scripted_model)
    mount = [{"name": "workspace", "environment_id": identity, "permission_ceiling": permissions}]
    # Another principal with Run but no Write permission uses the registered device.
    async with transaction(service.runtime.storage) as session:
        await set_role(session, service, "runner")
    # This run and its directory are accepted before the Device has connected.
    first = await runs_kit.start_thread(service, agent, "Write the proof file", environments=mount)
    assert await service.runtime.client_connections.presence(identity) is None
    async with listening(service.app) as origin, AsyncExitStack() as stack:
        settings = service.runtime.settings
        monkeypatch.setitem(
            settings.__dict__,
            "client_environments",
            settings.client_environments.model_copy(update={"allow_loopback_ws": True}),
        )
        worker = await open_runtime(stack, OSS, settings, executes=True)
        assert worker.client_connections is not service.runtime.client_connections
        decision = asyncio.Event()
        next_decision = asyncio.Event()
        finish = asyncio.Event()
        scripted_model.call("shell_exec", {"command": "touch missed"}, call_id="call_offline")
        scripted_model.call("shell_exec", {"command": "touch cached"}, call_id="call_cached", gate=decision)
        scripted_model.call("shell_exec", {"command": "echo reverse-ok > proof.txt"}, call_id="call_reverse")
        scripted_model.call("shell_exec", {"command": "touch stale"}, call_id="call_stale", gate=next_decision)
        scripted_model.call("shell_exec", {"command": "echo again >> proof.txt"}, call_id="call_again")
        scripted_model.say("Done", gate=finish)
        running = await runs_kit.attempt(service, runtime=worker)
        await scripted_model.request()
        offline = await scripted_model.request()
        assert "client_offline" in json.dumps(offline["messages"])

        async def launch():
            return await asyncio.create_subprocess_exec(
                BINARY,
                env={
                    "PATH": os.environ["PATH"],
                    "A13N_ENVD_DEVICE_ID": "device-client",
                    "A13N_ENVD_RUNTIME_DIR": str(tmp_path / "daemon-state"),
                    "A13N_ENVD_TRANSPORT": "reverse_websocket",
                    "A13N_ENVD_REVERSE_WS_URL": origin.replace("http://", "ws://") + created.connection_path,
                    "A13N_ENVD_REVERSE_WS_CREDENTIAL_FILE": str(token_file),
                    "A13N_ENVD_CONFIG_JSON": json.dumps(
                        {
                            "default_working_directory": str(workspace),
                            "full_control": True,
                            "idle_timeout_ms": 1000 if reconnect == "expired" else 30000,
                            "limits": {"max_concurrent_file_transfers": 1},
                        }
                    ),
                },
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
            )

        process = await launch()
        try:
            async with asyncio.timeout(10):
                while await worker.client_connections.presence(identity) is None:
                    assert process.returncode is None
                    await asyncio.sleep(0.02)
            assert not service.runtime.client_sessions.scopes
            decision.set()
            recovered = await scripted_model.request()
            notice = "Client mount workspace has reconnected."
            assert json.dumps(recovered["messages"]).count(notice) == 1
            after = await scripted_model.request()
            assert notice not in following_tool_results(after)
            owner = service.runtime.client_connections.entries[identity]
            (scope,) = service.runtime.client_sessions.scopes.values()
            if reconnect == "resume":
                from uuid import uuid4

                from a13n_harness.environment.models import EnvironmentAction
                from a13n_service.runs.environments.clients.routing import Failure, Result
                from a13n_service.runs.environments.clients.tables import ClientSettingsRow

                (workspace / "SKILL.md").write_text("routed document\n")

                async def route(method, params):
                    return (
                        await worker.client_routing.call(
                            scope.request.model_copy(
                                update={
                                    "id": uuid4().hex,
                                    "caller": scope.request.caller.model_copy(update={"execution_id": None}),
                                    "method": method,
                                    "params": params,
                                    "eip_max_response_bytes": 4096,
                                }
                            )
                        )
                    ).outcome

                root = {"path": str(workspace)}
                tree = await route(
                    "file.tree",
                    {
                        "context": {"operation_id": "routed-tree"},
                        "root": root,
                        "max_depth": 2,
                        "max_entries": 20,
                        "max_directory_calls": 5,
                        "include_hidden": False,
                        "metadata_byte_limit": 2048,
                        "path_prefix_bytes": 0,
                        "result_byte_limit": 2048,
                    },
                )
                assert isinstance(tree, Result), tree
                assert "SKILL.md" in json.dumps(tree.value)
                discovery = {
                    "context": {"operation_id": "routed-discovery"},
                    "root": root,
                    "basename": "SKILL.md",
                    "max_entries": 20,
                    "line_limit": 10,
                    "max_line_length": 100,
                    "result_byte_limit": 2048,
                }
                documents = await route("file.discover_documents", discovery)
                assert isinstance(documents, Result), documents
                assert "routed document" in json.dumps(documents.value)
                text = await route(
                    "file.read_text",
                    {
                        "context": {"operation_id": "routed-text"},
                        "path": {"path": str(workspace / "SKILL.md")},
                        "line_limit": 10,
                        "max_line_length": 100,
                    },
                )
                assert isinstance(text, Result), text
                assert text.value["text"] == "routed document\n"
                assert "truncated_lines" not in text.value
                async with transaction(service.runtime.storage) as db:
                    row = await db.get_one(ClientSettingsRow, identity)
                    ceiling = row.permission_ceiling
                try:
                    for action in (
                        EnvironmentAction.FILE_STAT,
                        EnvironmentAction.FILE_LIST,
                        EnvironmentAction.FILE_READ_TEXT,
                    ):
                        async with transaction(service.runtime.storage) as db:
                            row = await db.get_one(ClientSettingsRow, identity)
                            row.permission_ceiling = {
                                **ceiling,
                                "operations": [item for item in ceiling["operations"] if item != action.value],
                            }
                        denied = await route("file.discover_documents", discovery)
                        assert (
                            isinstance(denied, Failure) and denied.pre_dispatch and denied.code == "environment_denied"
                        )
                finally:
                    async with transaction(service.runtime.storage) as db:
                        row = await db.get_one(ClientSettingsRow, identity)
                        row.permission_ceiling = ceiling

            binding = (first["thread"]["id"], identity, "default")
            async with transaction(service.runtime.storage) as db:
                original_head = (await db.get_one(ThreadSessionBindingRow, binding)).head
            before = (scope.session.generation, scope.session.session_id)
            assert owner.carrier is not None
            if reconnect == "session":
                from unittest.mock import AsyncMock

                from a13n_service.runs.environments.clients import authority
                from sqlalchemy.exc import OperationalError

                with monkeypatch.context() as patch:
                    patch.setattr(
                        authority,
                        "resolve_many",
                        AsyncMock(side_effect=OperationalError("renew", {}, Exception("temporary database outage"))),
                    )
                    await service.runtime.client_sessions._renew_scope(scope.request.scope_id, scope)
                assert not service.runtime.client_sessions.scopes
                assert (await worker.client_connections.presence(identity)).epoch == owner.epoch
            elif reconnect == "restart":
                process.terminate()
                await asyncio.wait_for(process.communicate(), 5)
                process = await launch()
            elif reconnect == "resume":
                await interrupt_control_subscription(service, owner, monkeypatch)
            else:
                await owner.carrier.close()
            async with asyncio.timeout(10):
                while True:
                    fresh = await worker.client_connections.presence(identity)
                    if fresh is not None and (reconnect == "session" or fresh.epoch != owner.epoch):
                        break
                    await asyncio.sleep(0.02)
            if reconnect == "expired":
                # No borrower keeps the detached native Session alive.
                await asyncio.sleep(1.2)
            next_decision.set()
            pending_request = asyncio.create_task(scripted_model.request())
            try:
                done, _ = await asyncio.wait({pending_request, running}, return_when=asyncio.FIRST_COMPLETED)
                if pending_request not in done:
                    await running
                    pytest.fail(json.dumps(await runs_kit.get_run(service, first["run"]["id"]), default=str))
                again = await pending_request
            finally:
                if not pending_request.done():
                    pending_request.cancel()
                    await asyncio.gather(pending_request, return_exceptions=True)
            expected_notice = (
                "Client mount workspace can prepare a new execution Session." if reconnect == "session" else notice
            )
            assert expected_notice in following_tool_results(again)
            next_result = await scripted_model.request()
            assert expected_notice not in following_tool_results(next_result)
            (reopened,) = service.runtime.client_sessions.scopes.values()
            if reconnect == "restart":
                # A fresh call may prepare a successor, but the stale call was not replayed.
                assert reopened.session.generation != before[0]
                assert reopened.session.session_id != before[1]
                assert reopened.session.descriptor.device_id == scope.session.descriptor.device_id
                async with transaction(service.runtime.storage) as db:
                    current_head = (await db.get_one(ThreadSessionBindingRow, binding)).head
                assert current_head["version"] == current_head["session_version"] == original_head["session_version"]
                assert current_head["session"]["descriptor"]["session_id"] == reopened.session.session_id
            else:
                assert (reopened.session.generation, reopened.session.session_id) == before
            finish.set()
            await asyncio.wait_for(running, 30)
            run = await runs_kit.get_run(service, first["run"]["id"])
            assert run["status"] == "completed", run["failure"]
            assert (workspace / "proof.txt").read_text().splitlines() == ["reverse-ok", "again"]
            assert not any((workspace / path).exists() for path in ("missed", "cached", "stale"))
            assert not service.runtime.client_sessions.scopes

            # The remaining checks exercise explicit management and credential revocation.
            async with transaction(service.runtime.storage) as session:
                await set_role(session, service, "admin")

            if reconnect != "resume":
                return

            # Exercise both binary directions through the same connector under a
            # fresh run lease. The payload is larger than a Pub/Sub control envelope.
            second = await runs_kit.start_thread(service, agent, "Transfer a file", environments=mount)
            (lease,) = await claim(worker, worker_id="stream-worker", worker_build="test", limit=1)
            assert lease.run_id == second["run"]["id"]
            incarnation = Incarnation("device-client")
            connector = Target(identity, "device-client", str(workspace), "workspace").connector(
                worker, lease, None, incarnation
            )
            payload = bytes(range(256)) * 20000

            async def chunks():
                # The EIP writer, not the application iterator, owns frame sizing.
                yield payload

            async with await connector.open() as execution:
                from uuid import uuid4

                sessions = service.runtime.client_sessions
                (original_scope,) = sessions.scopes.values()
                native = original_scope.session
                overlapping_connector = Target(identity, "device-client", str(workspace), "workspace").connector(
                    worker, lease, None
                )
                async with await overlapping_connector.open() as overlap:
                    assert len(sessions.scopes) == 2
                    assert all(scope.session is native for scope in sessions.scopes.values())
                    assert overlap.operations.files is not None
                assert len(sessions.scopes) == 1 and not native.is_closed
                # Simulate scope.open succeeding while its response is lost.
                unclaimed = original_scope.request.model_copy(update={"scope_id": uuid4().hex})
                await sessions.open(unclaimed)
                orphan = sessions.scopes[unclaimed.scope_id]
                assert orphan.session is native
                orphan.first_use_until = 0
                await sessions._renew_scope(unclaimed.scope_id, orphan)
                assert unclaimed.scope_id not in sessions.scopes
                assert not native.is_closed
                files = execution.operations.files
                assert files is not None
                path = str(workspace / "binary.dat")
                result = await files.write_bytes_stream(path, chunks(), mode="create")
                assert result.bytes_written == len(payload)
                assert b"".join([chunk async for chunk in files.read_bytes_stream(path)]) == payload
                # Call the generated EIP methods directly so Harness does not
                # choose binary streaming before exercising the larger control budget.
                from a13n_envd_client import EIPTransportError
                from a13n_envd_client.eip import v1 as eip

                logical = incarnation.session
                assert logical is not None
                assert logical.max_request_bytes == 4 * 2**20 - 64
                assert logical.max_response_bytes == 4 * 2**20
                text_path = eip.EIPPath(path=str(workspace / "control.txt"))
                text = "x" * (logical.max_request_bytes - 1024)
                write = eip.FileWriteTextParams(
                    context=eip.EIPCallContext(operation_id="op-large-request"),
                    path=text_path,
                    mode=eip.FileWriteMode.CREATE,
                    text=text,
                )
                assert (await logical.client.file_write_text(write)).bytes_written == len(text)
                read_size = 2 * 2**20
                read = eip.FileReadTextParams(
                    context=eip.EIPCallContext(operation_id="op-large-response"),
                    path=text_path,
                    line_limit=1,
                    max_line_length=read_size,
                    text_byte_limit=read_size,
                )
                assert (await logical.client.file_read_text(read)).text == text[:read_size]
                with pytest.raises(EIPTransportError, match="exceeds its effective byte limit"):
                    await logical.client.file_write_text(
                        write.model_copy(update={"text": "y" * logical.max_request_bytes})
                    )
                assert (workspace / "control.txt").read_text() == text
                assert not logical.is_closed
                await check_screen_stream(service, logical, workspace, monkeypatch)
                await check_interrupted_upload(files, workspace)
                if reconnect == "resume":
                    await check_transfer_cancellation_and_timeout(files, workspace, service, monkeypatch)
                    await check_cancelled_transfer_open(logical, workspace, service, monkeypatch)
                    await check_lost_transfer_open_reply(logical, workspace, service, monkeypatch)
                await check_long_client_command(execution, workspace)
                await check_lost_start_reply(execution, workspace, worker, monkeypatch)
                await check_stale_client_request(service, worker, workspace)
            assert not service.runtime.client_sessions.scopes
            assert (workspace / "binary.dat").read_bytes() == payload
            await check_retained_client_process(
                service, worker, runs_kit, scripted_model, agent, mount, workspace, recover=reconnect == "resume"
            )
            await check_wrong_device(service, origin, identity)
            await check_client_revocation(service, worker, origin, created, identity)
        finally:
            decision.set()
            next_decision.set()
            finish.set()
            if not running.done():
                running.cancel()
            await asyncio.gather(running, return_exceptions=True)
            if process.returncode is None:
                process.terminate()
            _, stderr = await asyncio.wait_for(process.communicate(), 5)
            assert token_file.read_bytes() not in stderr


@pytest.mark.parametrize("failure", ["session_cleanup", "supervisor"])
async def test_client_service_failure_allows_same_and_other_devices_to_connect(
    service, tmp_path, scripted_model, runs_kit, monkeypatch, failure
):
    from unittest.mock import AsyncMock
    from uuid import uuid4

    from a13n_service.runs.claim import claim
    from a13n_service.runs.environments.clients.worker import Calls, Target

    from .conftest import listening

    await runs_kit.pause_sweeps(service)
    runtime = service.runtime
    pool, sessions = runtime.client_connections, runtime.client_sessions
    agent = await runs_kit.create_agent(service, scripted_model)
    clients = []
    for device_id in ("device-original", "device-other"):
        directory = tmp_path / device_id
        directory.mkdir()
        created = await service.client.post(
            f"{service.api}/client-environments",
            json={"device_id": device_id, "name": device_id, "default_working_directory": str(directory)},
        )
        assert created.status_code == 201, created.text
        registration = created.json()
        identity = registration["client"]["environment"]["id"]
        accepted = await runs_kit.start_thread(
            service, agent, "Inspect directory", environments=[{"name": "workspace", "environment_id": identity}]
        )
        token_file = directory / "token"
        token_file.write_text(registration["token"])
        token_file.chmod(0o600)
        clients.append((registration, Target(identity, device_id, str(directory), "workspace"), accepted["run"]["id"]))
    leases = {
        lease.run_id: lease for lease in await claim(runtime, worker_id="recovery-test", worker_build="test", limit=2)
    }
    processes = []
    async with listening(service.app) as origin:
        monkeypatch.setitem(
            runtime.settings.__dict__,
            "client_environments",
            runtime.settings.client_environments.model_copy(
                update={"allow_loopback_ws": True, "heartbeat_seconds": 0.1}
            ),
        )

        async def launch(client):
            registration, target, _ = client
            processes.append(
                await asyncio.create_subprocess_exec(
                    BINARY,
                    env={
                        "PATH": os.environ["PATH"],
                        "A13N_ENVD_DEVICE_ID": target.device_id,
                        "A13N_ENVD_RUNTIME_DIR": str(tmp_path / target.device_id / "state"),
                        "A13N_ENVD_TRANSPORT": "reverse_websocket",
                        "A13N_ENVD_REVERSE_WS_URL": origin.replace("http://", "ws://")
                        + registration["connection_path"],
                        "A13N_ENVD_REVERSE_WS_CREDENTIAL_FILE": str(tmp_path / target.device_id / "token"),
                        "A13N_ENVD_CONFIG_JSON": json.dumps(
                            {"default_working_directory": target.directory, "full_control": True}
                        ),
                    },
                    stdout=asyncio.subprocess.DEVNULL,
                    stderr=asyncio.subprocess.PIPE,
                )
            )

        async def online_calls(client, previous_epoch=None):
            _, target, run_id = client
            async with asyncio.timeout(15):
                while True:
                    for process in processes:
                        if process.returncode is not None:
                            _, stderr = await process.communicate()
                            pytest.fail(f"Reverse daemon exited: {stderr.decode()}")
                    online = await pool.presence(target.environment_id)
                    if online is not None and online.epoch != previous_epoch:
                        return Calls(runtime, leases[run_id], target, online, uuid4().hex)
                    await asyncio.sleep(0.02)

        try:
            await launch(clients[0])
            original = await online_calls(clients[0])
            await original.call("scope.open", {"working_directory": original.target.directory})
            scope = sessions.scopes[original.scope_id]
            failed = asyncio.Event()
            renew = sessions._renew_batch
            if failure == "session_cleanup":
                monkeypatch.setattr(scope.session, "abort", AsyncMock(side_effect=RuntimeError("Cleanup failed")))

            async def inject(batch):
                if any(candidate is scope for _, candidate in batch) and not failed.is_set():
                    if failure == "supervisor":
                        failed.set()
                        raise RuntimeError("Unexpected Session service failure")
                    scope.first_use_until = 0
                    try:
                        await renew(batch)
                    finally:
                        failed.set()
                    return
                await renew(batch)

            monkeypatch.setattr(sessions, "_renew_batch", inject)
            await asyncio.wait_for(failed.wait(), 15)
            if failure == "session_cleanup":
                # A cleanup error alone must leave the shared routing subscription alive.
                assert await pool.presence(original.target.environment_id) is not None
                await pool.entries[original.target.environment_id].carrier.close()
            reconnected = await online_calls(clients[0], original.online.epoch)
            # This installation has never connected before the failure.
            await launch(clients[1])
            other = await online_calls(clients[1])
            for calls in (reconnected, other):
                await calls.call("scope.open", {"working_directory": calls.target.directory})
                described = await calls.call("environment.describe", {"context": {"operation_id": uuid4().hex}})
                assert described["descriptor"]["working_directory"] == calls.target.directory
                assert await calls.call("scope.close", {}) == {"closed": True}
            assert not sessions.closed and not pool.closed
        finally:
            for process in processes:
                if process.returncode is None:
                    process.terminate()
                await asyncio.wait_for(process.communicate(), 5)


async def test_native_service_first_enrollment_and_saved_reconnect(service, tmp_path, monkeypatch):
    from .conftest import bearer, listening

    token_file = tmp_path / "api-token"
    token_file.write_text((await bearer(service))["authorization"].removeprefix("Bearer "))
    token_file.chmod(0o600)
    workspace = tmp_path / "project"
    workspace.mkdir()
    state = tmp_path / "installation"
    profile_path = state / "instances/default/services/test/service.json"
    process = None
    runtime = service.runtime
    async with listening(service.app) as origin:
        monkeypatch.setitem(
            runtime.settings.__dict__,
            "client_environments",
            runtime.settings.client_environments.model_copy(
                update={"allow_loopback_ws": True, "heartbeat_seconds": 0.1}
            ),
        )

        async def launch(target, *options):
            return await asyncio.create_subprocess_exec(
                BINARY,
                "connect-service",
                target,
                "--host",
                "test",
                "--state-dir",
                str(state),
                "--default-working-directory",
                str(workspace),
                *options,
                env={"PATH": os.environ["PATH"], "A13N_ENVD_FULL_CONTROL": "1"},
                stdout=asyncio.subprocess.DEVNULL,
                stderr=asyncio.subprocess.PIPE,
            )

        async def online(previous_epoch=None):
            async with asyncio.timeout(15):
                while True:
                    if process.returncode is not None:
                        _, stderr = await process.communicate()
                        pytest.fail(f"Enrollment daemon exited: {stderr.decode()}")
                    if profile_path.exists():
                        profile = json.loads(profile_path.read_text())
                        if identity := profile["environment_id"]:
                            presence = await runtime.client_connections.presence(identity)
                            if presence is not None and presence.epoch != previous_epoch:
                                return profile, presence
                    await asyncio.sleep(0.02)

        try:
            process = await launch(
                origin, "--workspace-id", service.tenant.workspace_id, "--api-token-file", str(token_file)
            )
            profile, first = await online()
            identity = profile["environment_id"]
            result = await service.client.get(f"{service.api}/client-environments/{identity}")
            assert result.status_code == 200, result.text
            assert result.json()["environment"]["device_id"] == profile["device_id"]
            assert result.json()["environment"]["owner_principal_id"] == service.tenant.principal_id
            assert result.json()["environment"]["client_connection"]["state"] == "online"
            assert result.json()["configuration"]["default_working_directory"] == str(workspace.resolve())
            process.terminate()
            await process.wait()
            async with asyncio.timeout(10):
                while await runtime.client_connections.presence(identity) is not None:
                    await asyncio.sleep(0.02)
            token_file.unlink()
            process = await launch("test")
            restored, second = await online(first.epoch)
            assert restored == profile and second.epoch != first.epoch
            listed = (await service.client.get(f"{service.api}/environments")).json()["items"]
            assert [item["id"] for item in listed] == [identity]
        finally:
            if process is not None and process.returncode is None:
                process.terminate()
                await process.wait()


@pytest.mark.parametrize("explicit_directory", [False, True])
async def test_managed_outbound_uses_existing_identity_and_executes_without_http(
    service, tmp_path, scripted_model, runs_kit, monkeypatch, explicit_directory
):
    from contextlib import AsyncExitStack

    from a13n_harness.environment.commands import CommandRequest, ShellCommand
    from a13n_harness.environment.retention import EnvironmentOutputPolicy
    from a13n_service.app import open_runtime
    from a13n_service.app_definitions import AppDefinition, InstalledApp
    from a13n_service.app_sdk.hooks import EnvironmentLifecycleHook
    from a13n_service.distribution import OSS
    from a13n_service.infra.db import short_session, transaction
    from a13n_service.runs.environments import lifecycle
    from a13n_service.runs.environments.clients.tables import ClientSettingsRow
    from a13n_service.runs.environments.tables import EnvironmentRow
    from a13n_service.runs.tables import RunRow
    from a13n_service.tenancy.tables import OrganizationRow
    from sqlalchemy import func, select

    from .conftest import listening
    from .test_managed_outbound import managed_state, reserve_outbound

    workspace = tmp_path / "managed-project"
    workspace.mkdir()
    # The native daemon runs on the test host, not inside Docker's /workspace.
    # Give both Service roles the same provider default while keeping the mount omitted.
    from a13n_service.providers.environment.definition import EnvironmentManagementDefinition

    describe = EnvironmentManagementDefinition.describe_environment

    def local_descriptor(definition, recipe):
        descriptor = describe(definition, recipe)
        return (
            descriptor.model_copy(update={"working_directory": str(workspace)})
            if definition.type == "docker"
            else descriptor
        )

    monkeypatch.setattr(EnvironmentManagementDefinition, "describe_environment", local_descriptor)

    async with listening(service.app) as origin, AsyncExitStack() as stack:
        settings = service.runtime.settings
        monkeypatch.setitem(
            settings.__dict__,
            "client_environments",
            settings.client_environments.model_copy(update={"allow_loopback_ws": True}),
        )
        seeded = asyncio.Event()

        async def seed(context):
            assert context.phase == "after_create" and context.owner_app_id is None
            async with short_session(service.runtime.storage) as session:
                row = await session.get_one(EnvironmentRow, context.environment_id)
                assert row.status == "creating" and row.operation_progress["hook_active"]
                assert await session.scalar(select(func.count()).select_from(RunRow)) == 0

            async def content():
                yield b"seeded via Redis"

            path = str(workspace / "seed")
            await context.execution.operations.files.write_bytes_stream(path, content(), mode="create")
            assert await context.execution.operations.files.read_bytes(path) == b"seeded via Redis"
            result = await context.execution.operations.shell.exec(
                CommandRequest(
                    command=ShellCommand(profile_id="default", script="cat seed > hook-proof"),
                    output_policy=EnvironmentOutputPolicy(
                        max_inline_bytes=1024, max_output_bytes=1024, overflow="truncate"
                    ),
                )
            )
            assert result.status.exit_code == 0
            seeded.set()

        installed = InstalledApp(
            AppDefinition(
                "test.seed",
                "Seed",
                environment_hooks=(EnvironmentLifecycleHook("after_create", seed, timeout=10, scope="organization"),),
            ),
            "test",
            "1",
        )
        async with transaction(service.runtime.storage) as session:
            organization = await session.get_one(OrganizationRow, service.tenant.organization_id)
            organization.settings = {**organization.settings, "app_plugins": {"enabled": [installed.app_id]}}
        worker = await open_runtime(stack, OSS, settings, executes=True, apps=(installed,))
        identity, operation = await reserve_outbound(service, runs_kit, monkeypatch, origin, runtime=worker)
        assert operation.hooks is not None
        assert operation.hooks.callbacks[0][0] == installed.app_id
        bootstrap = operation.target.websocket
        assert bootstrap is not None
        token_file = tmp_path / "managed-token"
        token_file.write_text(bootstrap.credential.get_secret_value())
        token_file.chmod(0o600)
        process = await asyncio.create_subprocess_exec(
            BINARY,
            env={
                "PATH": os.environ["PATH"],
                "A13N_ENVD_DEVICE_ID": identity,
                "A13N_ENVD_RUNTIME_DIR": str(tmp_path / "managed-runtime"),
                "A13N_ENVD_TRANSPORT": "reverse_websocket",
                "A13N_ENVD_REVERSE_WS_URL": bootstrap.url,
                "A13N_ENVD_REVERSE_WS_CREDENTIAL_FILE": str(token_file),
                "A13N_ENVD_CONFIG_JSON": json.dumps(
                    {"full_control": True, "default_working_directory": str(workspace)}
                ),
            },
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.PIPE,
        )
        try:
            await asyncio.wait_for(bootstrap.wait_ready(), 10)
            before = await service.client.get(f"{service.api}/environments/{identity}")
            assert before.json()["kind"] == "managed" and before.json()["status"] == "creating"

            async def completed_provider(runtime, claimed):
                assert claimed == operation
                return lifecycle.Outcome(state=managed_state(operation))

            with monkeypatch.context() as patch:
                patch.setattr(lifecycle, "_perform_provider", completed_provider)
                await lifecycle.dispatch(worker, operation)
            assert seeded.is_set(), "The App lifecycle hook did not complete"
            assert (workspace / "hook-proof").read_bytes() == b"seeded via Redis"
            assert not service.runtime.client_sessions.scopes
            assert (await service.client.get(f"{service.api}/environments/{identity}")).json()["status"] == "ready"
            agent = await runs_kit.create_agent(service, scripted_model)
            accepted = await runs_kit.start_thread(
                service,
                agent,
                "Write the proof",
                environments=[
                    {
                        "name": "workspace",
                        "environment_id": identity,
                        **({"working_directory": str(workspace)} if explicit_directory else {}),
                    }
                ],
            )
            scripted_model.call(
                "shell_exec", {"command": "test -f seed && echo managed-ws > managed-proof"}, call_id="managed_ws"
            )
            scripted_model.say("Done")
            await asyncio.wait_for(await runs_kit.attempt(service, runtime=worker), 20)
            assert (await runs_kit.get_run(service, accepted["run"]["id"]))["status"] == "completed"
            await scripted_model.request()
            result = await scripted_model.request()
            assert (workspace / "managed-proof").exists(), json.dumps(result["messages"])
            assert (workspace / "managed-proof").read_text().strip() == "managed-ws"
            async with short_session(service.runtime.storage) as session:
                assert await session.scalar(select(func.count()).select_from(EnvironmentRow)) == 1
                assert await session.scalar(select(func.count()).select_from(ClientSettingsRow)) == 0
                row = await session.get_one(EnvironmentRow, identity)
                assert row.handle["state"]["provider_key"] == "docker"

            # A suspended allocation rejects admission temporarily; its daemon can
            # reconnect with the same private binding when lifecycle starts it again.
            owner = service.runtime.client_connections.entries[identity]
            async with transaction(service.runtime.storage) as session:
                row = await session.get_one(EnvironmentRow, identity)
                await lifecycle.begin(session, row, "stopping")
            stopped = await lifecycle.claim(service.runtime, identity, owner="test-stop")
            assert stopped is not None
            await lifecycle.publish(service.runtime, stopped, lifecycle.Outcome(state=managed_state(operation)))
            assert owner.carrier is not None
            await owner.carrier.close()
            async with asyncio.timeout(5):
                while await worker.client_connections.presence(identity) is not None:
                    await asyncio.sleep(0.02)
            await asyncio.sleep(0.3)
            assert process.returncode is None
            async with transaction(service.runtime.storage) as session:
                row = await session.get_one(EnvironmentRow, identity)
                await lifecycle.begin(session, row, "starting")
            started = await lifecycle.claim(service.runtime, identity, owner="test-start")
            assert started is not None and started.target.websocket is not None
            assert started.target.websocket.credential == bootstrap.credential
            await asyncio.wait_for(started.target.websocket.wait_ready(), 10)
            await lifecycle.publish(service.runtime, started, lifecycle.Outcome(state=managed_state(operation)))
            reconnected = await worker.client_connections.presence(identity)
            assert reconnected is not None and reconnected.epoch != owner.epoch
        finally:
            if process.returncode is None:
                process.terminate()
            await asyncio.wait_for(process.communicate(), 5)


async def test_named_session_bindings_share_views_and_replace_atomically(service, daemons, scripted_model, runs_kit):
    from a13n_envd_client import EIPDeviceConnection, HttpTransport
    from a13n_envd_client.errors import EIPMethodError
    from a13n_service.infra.db import transaction
    from a13n_service.runs.environments.bindings import SessionHead
    from a13n_service.runs.environments.tables import ThreadSessionBindingRow

    await runs_kit.pause_sweeps(service)
    daemon = await daemons.start("device-session-views")
    left, right = daemon.workspace / "left", daemon.workspace / "right"
    left.mkdir()
    right.mkdir()
    environment_id = (await register(service, daemon.endpoint)).json()["id"]
    agent = await runs_kit.create_agent(service, scripted_model)
    mounts = [
        {"name": "workspace", "environment_id": environment_id, "working_directory": str(left)},
        {"name": "right", "environment_id": environment_id, "working_directory": str(right)},
        {
            "name": "independent",
            "environment_id": environment_id,
            "session_binding": "independent",
            "session_configuration": {"working_directory": str(right)},
            "working_directory": str(right),
        },
    ]

    def script():
        for name in ("workspace", "right", "independent"):
            scripted_model.call("shell_exec", {"alias": name, "command": "pwd > location"}, call_id=f"call-{name}")
        scripted_model.say("Both directory views and the independent Session executed.")

    script()
    submitted = await runs_kit.start_thread(service, agent, "Use three views", environments=mounts)
    thread_id = submitted["thread"]["id"]
    await (await runs_kit.attempt(service))
    assert (await runs_kit.get_run(service, submitted["run"]["id"]))["status"] == "completed"
    assert (left / "location").read_text().strip() == str(left)
    assert (right / "location").read_text().strip() == str(right)

    async def heads():
        async with transaction(service.runtime.storage) as db:
            from sqlalchemy import select

            rows = await db.scalars(
                select(ThreadSessionBindingRow).where(ThreadSessionBindingRow.thread_id == thread_id)
            )
            return {(row.environment_id, row.name): SessionHead.model_validate(row.head) for row in rows}

    first = await heads()
    key, other = (environment_id, "default"), (environment_id, "independent")
    assert set(first) == {key, other}
    assert first[key].session.descriptor.session_id != first[other].session.descriptor.session_id
    binding_path = f"{service.api}/threads/{thread_id}/session-bindings/{environment_id}/default"
    current = await service.client.get(binding_path)
    assert current.status_code == 200, current.text
    changed = await service.client.put(
        binding_path,
        headers={"if-match": current.headers["etag"]},
        json={"configuration": {"working_directory": str(left)}},
    )
    assert changed.status_code == 200, changed.text
    assert changed.json()["version"] == current.json()["version"] + 1
    assert changed.headers["etag"] != current.headers["etag"]
    stale = await service.client.put(
        binding_path, headers={"if-match": current.headers["etag"]}, json={"configuration": {}}
    )
    assert stale.status_code == 412, stale.text
    assert await heads() == first  # Desired edits do not mutate the accepted Session.

    script()
    next_run = await runs_kit.submit(
        service,
        thread_id,
        runs_kit.message(
            agent,
            "Use the changed Session",
            options={
                "environment": {"mode": "existing", "environment_id": environment_id, "working_directory": str(left)}
            },
        ),
    )
    assert next_run.status_code == 201, next_run.text
    # A later desired edit cannot replace a binding used by this accepted Run.
    current = await service.client.get(binding_path)
    changed = await service.client.put(
        binding_path, headers={"if-match": current.headers["etag"]}, json={"configuration": {}}
    )
    assert changed.status_code == 200, changed.text
    # Inbox submission would steer the existing Run, not admit another one.
    # Exercise replacement at the acceptance boundary under its owning Thread lock.
    from a13n_service.infra.db import lock
    from a13n_service.infra.errors import ServiceError
    from a13n_service.runs.environments import bindings
    from a13n_service.runs.environments.schemas import SessionConfiguration
    from a13n_service.runs.schemas import EnvironmentMount
    from a13n_service.runs.tables import ThreadRow

    with pytest.raises(ServiceError) as refused:
        async with transaction(service.runtime.storage) as db:
            thread = await lock(db, ThreadRow, thread_id)
            assert thread is not None
            await bindings.admit(
                db,
                thread,
                [
                    EnvironmentMount(
                        name="workspace", environment_id=environment_id, session_configuration=SessionConfiguration()
                    )
                ],
            )
    assert refused.value.details["reason"] == "environment_busy"
    assert refused.value.details["run_id"] == next_run.json()["run"]["id"]
    assert refused.value.details["execution_id"] is None
    await (await runs_kit.attempt(service))
    second = await heads()
    assert second[key].version == 2
    assert second[key].session.descriptor.session_id != first[key].session.descriptor.session_id
    assert second[other].session.descriptor.session_id == first[other].session.descriptor.session_id

    script()
    third_run = await runs_kit.submit(service, thread_id, runs_kit.message(agent, "Return to the original policy"))
    assert third_run.status_code == 201, third_run.text
    await (await runs_kit.attempt(service))
    third = await heads()
    assert third[key].version == 3
    assert third[key].session.descriptor.session_id not in {
        first[key].session.descriptor.session_id,
        second[key].session.descriptor.session_id,
    }
    assert third[other].session.descriptor.session_id == first[other].session.descriptor.session_id
    async with await EIPDeviceConnection.initialize(
        HttpTransport(daemon.endpoint, TOKEN), expected_device_id=daemon.device_id
    ) as device:
        for old in (first[key], second[key]):
            with pytest.raises(EIPMethodError) as error:
                await device.attach_session(old.session.descriptor, owner_epoch=100)
            assert error.value.error.data.error_type.value == "session_not_found"


async def test_session_head_io_is_independent_of_binding_history(service, daemons, scripted_model, runs_kit):
    from a13n_envd_client import EIPDeviceConnection, HttpTransport
    from a13n_envd_client.eip.v1 import SessionConfiguration as NativeConfiguration
    from a13n_service.infra.db import lock, transaction
    from a13n_service.infra.errors import ServiceError
    from a13n_service.runs.claim import claim
    from a13n_service.runs.environments import bindings
    from a13n_service.runs.environments.contexts import Contexts
    from a13n_service.runs.environments.schemas import SessionConfiguration
    from a13n_service.runs.environments.tables import ThreadExecutionContextRow, ThreadSessionBindingRow
    from a13n_service.runs.schemas import EnvironmentMount
    from a13n_service.runs.tables import RunRow, ThreadRow
    from sqlalchemy import event

    await runs_kit.pause_sweeps(service)
    daemon = await daemons.start("device-binding-history")
    environment_id = (await register(service, daemon.endpoint)).json()["id"]
    agent = await runs_kit.create_agent(service, scripted_model)
    scripted_model.say("Ready to select a Session.")
    submitted = await runs_kit.start_thread(service, agent, "Claim without a directory view")
    await (await runs_kit.attempt(service))
    thread_id = submitted["thread"]["id"]
    mount = EnvironmentMount(name="workspace", environment_id=environment_id)
    async with transaction(service.runtime.storage) as db:
        thread = await lock(db, ThreadRow, thread_id)
        # These durable bindings are not selected by any current directory view.
        for index in range(128):
            row = await bindings.ensure(db, thread, environment_id, f"history-{index}")
            row.head = bindings.SessionHead(version=1, configuration=SessionConfiguration()).model_dump(mode="json")
        (first,) = await bindings.admit(db, thread, [mount])
    loaded = []

    def observe(row, context):
        loaded.append((row.environment_id, row.name))

    event.listen(ThreadSessionBindingRow, "load", observe)
    try:
        async with transaction(service.runtime.storage) as db:
            thread = await lock(db, ThreadRow, thread_id)
            changed = mount.model_copy(
                update={"session_configuration": SessionConfiguration(working_directory=str(daemon.workspace))}
            )
            (second,) = await bindings.admit(db, thread, [changed])
            assert second.session_version == first.session_version + 1
        with pytest.raises(ServiceError) as stale:
            async with transaction(service.runtime.storage) as db:
                thread = await lock(db, ThreadRow, thread_id)
                await bindings.admit(db, thread, [first])
        assert stale.value.details["reason"] == "session_binding_changed"
        async with transaction(service.runtime.storage) as db:
            thread = await lock(db, ThreadRow, thread_id)
            (third,) = await bindings.admit(db, thread, [mount])
            assert third.session_version == second.session_version + 1
        submitted = await runs_kit.submit(
            service,
            thread_id,
            runs_kit.message(
                agent,
                "Use the current Session",
                options={"environment": {"mode": "existing", "environment_id": environment_id}},
            ),
        )
        assert submitted.status_code == 201, submitted.text
        (lease,) = await claim(service.runtime, worker_id="worker-history", worker_build="test", limit=1)
        async with transaction(service.runtime.storage) as db:
            run = await db.get_one(RunRow, lease.run_id)
            captured = EnvironmentMount.model_validate(run.environment_mounts[0])
            assert captured.session_version == third.session_version
        owner = await Contexts(service.runtime).get(lease, captured)
        async with await EIPDeviceConnection.initialize(
            HttpTransport(daemon.endpoint, TOKEN), expected_device_id=daemon.device_id
        ) as device:
            async with owner.borrow(
                device,
                target=environment_id,
                expected_device_id=daemon.device_id,
                configuration=NativeConfiguration(),
                required_methods=frozenset(),
                expected_boundary=None,
            ) as native:
                assert native.session_id
        assert loaded and set(loaded) == {(environment_id, "default")}
        assert "sessions" not in ThreadExecutionContextRow.__table__.columns
    finally:
        event.remove(ThreadSessionBindingRow, "load", observe)
    async with transaction(service.runtime.storage) as db:
        untouched = await db.get_one(ThreadSessionBindingRow, (thread_id, environment_id, "history-127"))
        assert untouched.head == bindings.SessionHead(version=1, configuration=SessionConfiguration()).model_dump(
            mode="json"
        )


@pytest.mark.parametrize("failure", ["close_before", "open_rejected", "operator_reset"])
async def test_session_replacement_recovers_from_durable_head(
    service, daemons, scripted_model, runs_kit, monkeypatch, failure
):
    from a13n_envd_client import EIPDeviceConnection, HttpTransport
    from a13n_envd_client.eip.v1 import SessionConfiguration as NativeConfiguration
    from a13n_envd_client.eip.v1.methods import SESSION_CLOSE
    from a13n_envd_client.errors import EIPMethodError, EIPSessionStateError
    from a13n_envd_client.requester import SessionRequester
    from a13n_harness.environment.models import EnvironmentError
    from a13n_service.infra.db import transaction
    from a13n_service.runs.claim import claim
    from a13n_service.runs.environments.bindings import SessionHead
    from a13n_service.runs.environments.contexts import Contexts
    from a13n_service.runs.environments.tables import ThreadSessionBindingRow
    from a13n_service.runs.schemas import EnvironmentMount
    from a13n_service.runs.tables import RunRow

    await runs_kit.pause_sweeps(service)
    daemon = await daemons.start("device-retirement")
    environment_id = (await register(service, daemon.endpoint)).json()["id"]
    agent = await runs_kit.create_agent(service, scripted_model)
    scripted_model.call("shell_exec", {"command": "pwd"}, call_id="call-retirement")
    scripted_model.say("The original Session is ready.")
    submitted = await runs_kit.start_thread(
        service, agent, "Open a Session", environments=[{"name": "workspace", "environment_id": environment_id}]
    )
    await (await runs_kit.attempt(service))
    thread_id = submitted["thread"]["id"]

    async def read_head():
        async with transaction(service.runtime.storage) as db:
            row = await db.get_one(ThreadSessionBindingRow, (thread_id, environment_id, "default"))
            return SessionHead.model_validate(row.head)

    first = await read_head()
    assert first.session is not None
    destination = daemon.workspace / "replacement"
    if failure != "open_rejected":
        destination.mkdir()
    path = f"{service.api}/threads/{thread_id}/session-bindings/{environment_id}/default"
    current = await service.client.get(path)
    changed = await service.client.put(
        path,
        headers={"if-match": current.headers["etag"]},
        json={"configuration": {"working_directory": str(destination)}},
    )
    assert changed.status_code == 200, changed.text
    submitted = await runs_kit.submit(service, thread_id, runs_kit.message(agent, "Replace the Session"))
    assert submitted.status_code == 201, submitted.text
    (lease,) = await claim(service.runtime, worker_id="worker-retirement", worker_build="test", limit=1)
    async with transaction(service.runtime.storage) as db:
        run = await db.get_one(RunRow, lease.run_id)
        captured = EnvironmentMount.model_validate(run.environment_mounts[0])
    borrower = await Contexts(service.runtime).get(lease, captured)
    async with await EIPDeviceConnection.initialize(
        HttpTransport(daemon.endpoint, TOKEN), expected_device_id=daemon.device_id
    ) as device:
        arguments = dict(
            target=environment_id,
            expected_device_id=daemon.device_id,
            configuration=NativeConfiguration(),
            required_methods=frozenset(),
            expected_boundary=None,
        )
        original_request = SessionRequester.request
        attempted = []

        async def uncertain_close(requester, method, params, **kwargs):
            if method is SESSION_CLOSE:
                attempted.append(requester.session_id)
                raise TimeoutError("Injected lost close response")
            return await original_request(requester, method, params, **kwargs)

        with monkeypatch.context() as patch:
            if failure in {"close_before", "operator_reset"}:
                patch.setattr(SessionRequester, "request", uncertain_close)
            with pytest.raises(EIPMethodError if failure == "open_rejected" else TimeoutError):
                async with borrower.borrow(device, **arguments):
                    pytest.fail("A failed replacement must not publish a successor")
        failed = await read_head()
        assert failed.version == 2
        assert failed.session is not None
        assert failed.session.descriptor.session_id == first.session.descriptor.session_id
        if failure == "open_rejected":
            assert failed.session.status == "retired"
            assert failed.session_version == 2
            destination.mkdir()
        else:
            assert attempted == [first.session.descriptor.session_id]
            assert failed.session.status == "retiring"
            assert failed.session_version == 1
        # A fresh owner has no in-memory recovery hints; PostgreSQL alone drives retry.
        restored = await Contexts(service.runtime).get(lease, captured)
        if failure == "operator_reset":
            old = await device.attach_session(failed.session.descriptor, owner_epoch=99)
            await old.close()
            with pytest.raises(EnvironmentError, match="exact Session"):
                await restored.exact(old.session_id).retire_after_reset(failed.session)
            with pytest.raises(EIPSessionStateError, match="no longer matches"):
                await restored.retire_after_reset(first.session)
            await restored.retire_after_reset(failed.session)
            retired = await read_head()
            assert retired.session is not None and retired.session.status == "retired"
        async with restored.borrow(device, **arguments) as successor:
            assert successor.session_id != first.session.descriptor.session_id
            assert successor.descriptor.working_directory == str(destination)
        recovered = await read_head()
        assert recovered.version == recovered.session_version == 2
        assert recovered.session is not None and recovered.session.status == "active"
        assert recovered.session.descriptor.session_id == successor.session_id
        with pytest.raises(EIPMethodError) as gone:
            await device.attach_session(first.session.descriptor, owner_epoch=100)
        assert gone.value.error.data.error_type.value == "session_not_found"


@pytest.mark.parametrize("abort", [False, True])
async def test_app_run_hooks_use_frozen_activation_on_connect_only_environment(
    service, daemons, scripted_model, runs_kit, abort
):
    from contextlib import AsyncExitStack

    from a13n_service.app import open_runtime
    from a13n_service.app_definitions import AppDefinition, InstalledApp
    from a13n_service.app_sdk import EnvironmentHookAbort, threads
    from a13n_service.app_sdk.hooks import EnvironmentRunHook
    from a13n_service.distribution import OSS
    from a13n_service.infra.db import transaction
    from a13n_service.tenancy.tables import OrganizationRow

    from .test_tenancy import new_client

    laptop = await daemons.start("app-run-hooks")
    workspace = service.tenant.workspace_id
    account = await service.client.post(
        f"{service.workspace}/service-accounts", json={"name": "hooks-runner", "role": "builder"}
    )
    assert account.status_code == 201, account.text
    key = await service.client.post(
        f"{service.workspace}/service-accounts/{account.json()['id']}/keys", json={"name": "run"}
    )
    assert key.status_code == 201, key.text
    async with new_client(service, authorization="Bearer " + key.json()["secret"]) as client:
        registered = await client.post(
            f"{service.api}/environments", json={"endpoint": laptop.endpoint, "token": TOKEN}
        )
    assert registered.status_code == 201, registered.text
    external = registered.json()
    assert external["app_id"] is None and external["kind"] == "external_http"
    calls = []

    async def enter(context):
        calls.append("enter")
        if abort:
            raise EnvironmentHookAbort("snapshot_required", "No snapshot is available")
        async with context.environment.open_files(context.environment.select_files("enter.txt")) as files:
            await files.write_text("enter.txt", "entered", mode="create")

    async def exit(context):
        calls.append("exit")
        async with context.environment.open_files(context.environment.select_files("exit.txt")) as files:
            await files.write_text("exit.txt", "collected before close", mode="create")
        raise EnvironmentHookAbort("archive_failed", "The archive could not be published")

    async def unexpected(context):
        pytest.fail(f"Unowned Run called another App for {context.run_id}")

    owner = InstalledApp(
        AppDefinition("test.hooks", "Hooks", environment_run_hooks=(EnvironmentRunHook(enter, exit),)), "test", "1"
    )
    other = InstalledApp(
        AppDefinition("test.other", "Other", environment_run_hooks=(EnvironmentRunHook(on_enter=unexpected),)),
        "test",
        "1",
    )
    agent = await runs_kit.create_agent(service, scripted_model)
    body = threads.NewThread.model_validate(
        {
            **runs_kit.message(agent, "Read the seed"),
            "environments": [
                {"name": "workspace", "environment_id": external["id"], "working_directory": str(laptop.workspace)}
            ],
        }
    )
    async with AsyncExitStack() as stack:
        worker = await open_runtime(stack, OSS, service.runtime.settings, executes=True, apps=(owner, other))
        async with transaction(worker.storage) as db:
            org = await db.get_one(OrganizationRow, service.tenant.organization_id)
            org.settings = {**org.settings, "app_plugins": {"enabled": [owner.app_id, other.app_id]}}
        async with transaction(worker.storage) as db:
            admission = await threads.prepare_admission(
                db, worker, workspace, account.json()["id"], app_id=owner.app_id
            )
            _, submitted = await threads.create_thread_in_transaction(
                db, worker, admission, workspace, body, request_key="owned-hook"
            )
        assert submitted.run is not None and submitted.run.app_id == owner.app_id
        async with transaction(worker.storage) as db:
            org = await db.get_one(OrganizationRow, service.tenant.organization_id)
            org.settings = {**org.settings, "app_plugins": {"enabled": [other.app_id]}}
        if not abort:
            scripted_model.call("shell_exec", {"command": "cat enter.txt > run-proof.txt"}, call_id="check_seed")
            scripted_model.say("Done")
        await asyncio.wait_for(await runs_kit.attempt(service, runtime=worker), 20)
        run = await runs_kit.sealed(service, submitted.run.id)
        if abort:
            assert run["status"] == "failed" and run["failure"]["code"] == "snapshot_required", run
            assert calls == ["enter"]
        else:
            assert run["status"] == "completed", run
            assert (laptop.workspace / "run-proof.txt").read_text() == "entered"
            assert (laptop.workspace / "exit.txt").read_text() == "collected before close"
            assert calls == ["enter", "exit"]


async def test_agent_connects_environment_between_tool_batches(service, daemons, scripted_model, runs_kit):
    from .test_environment_platform_tools import environment_context

    await runs_kit.pause_sweeps(service)
    initial = await daemons.start("initial-device")
    extra = await daemons.start("extra-device")
    initial_response = await register(service, initial.endpoint)
    extra_response = await register(service, extra.endpoint)
    assert initial_response.status_code == 201, initial_response.text
    assert extra_response.status_code == 201, extra_response.text
    initial_id, extra_id = initial_response.json()["id"], extra_response.json()["id"]
    agent = await runs_kit.create_agent(
        service,
        scripted_model,
        toolsets={
            "environments": {"enabled": True, "tools": {"connect_environment": {"permission": "allow"}}},
            "shell": {"enabled": True},
        },
    )
    async with runs_kit.platform_runtime(service) as runtime:
        submitted = await runs_kit.start_thread(
            service,
            agent,
            "Connect then use the new environment",
            environments=[{"name": "workspace", "environment_id": initial_id}],
        )
        # Two calls from one response cannot use a mount accepted in that response.
        calls = [
            ("connect", "connect_environment", {"environment_id": extra_id, "alias": "dev"}),
            ("too-early", "shell_exec", {"command": "printf premature > premature.txt", "alias": "dev"}),
        ]
        scripted_model._script(
            {
                "deltas": [
                    {
                        "tool_calls": [
                            {
                                "index": i,
                                "id": call_id,
                                "type": "function",
                                "function": {"name": name, "arguments": json.dumps(args)},
                            }
                            for i, (call_id, name, args) in enumerate(calls)
                        ]
                    }
                ],
                "chunk_gate": None,
                "finish": "tool_calls",
                "gate": None,
                "to": None,
            }
        )
        scripted_model.call(
            "shell_exec",
            {"command": "printf connected > proof.txt", "alias": "dev"},
            call_id="after",
        )
        scripted_model.say("Done")
        await (await runs_kit.attempt(service, runtime=runtime))
        run = await runs_kit.get_run(service, submitted["run"]["id"])
        assert run["status"] == "completed", run
        requests = [await scripted_model.request() for _ in range(3)]
        early = next(m["content"] for m in requests[1]["messages"] if m.get("tool_call_id") == "too-early")
        assert "environment_selection_invalid" in early, early
        assert "dev" in [m["alias"] for m in environment_context(requests[1])["mounts"]]
        after = next(m["content"] for m in requests[2]["messages"] if m.get("tool_call_id") == "after")
        assert json.loads(after).get("status", {}).get("exit_code") == 0, after
        assert not (extra.workspace / "premature.txt").exists()
        assert (extra.workspace / "proof.txt").exists(), after
        assert (extra.workspace / "proof.txt").read_text() == "connected"
        assert not (initial.workspace / "proof.txt").exists()


async def test_same_project_folder_on_two_mounted_devices(service, daemons, scripted_model, runs_kit):
    devices = {}
    mounts = []
    for name in ("workspace", "second"):
        daemon = await daemons.start(name)
        folder = daemon.workspace / "demo"
        folder.mkdir()
        (folder / "index.html").write_text(name)
        (folder / "outside").symlink_to(daemon.workspace.parent / "token")
        registered = await register(service, daemon.endpoint)
        assert registered.status_code == 201, registered.text
        devices[name] = daemon
        mounts.append(
            {"name": name, "environment_id": registered.json()["id"], "working_directory": str(daemon.workspace)}
        )
    agent = await runs_kit.create_agent(service, scripted_model)
    submitted = await runs_kit.start_thread(service, agent, "Review project files", environments=mounts)
    base = f"{service.api}/threads/{submitted['thread']['id']}/environments"
    for index, mount in enumerate(mounts):
        name = mount["name"]
        url = f"{base}/{name}/files"
        loc = {"environment_id": mount["environment_id"], "path": "demo"}
        page = await service.client.post(url, json={**loc, "action": "list"})
        assert page.status_code == 200, page.text
        assert page.json()["entries"] == [{"name": "index.html", "kind": "file"}]
        loc.update(path="demo/index.html", binding=page.json()["binding"])
        read = await service.client.post(url, json={**loc, "action": "read"})
        assert read.status_code == 200, read.text
        assert read.json()["content"] == name
        located = await service.client.post(url, json={**loc, "action": "locate"})
        assert located.json()["path"] == str(devices[name].workspace / "demo" / "index.html")
        for invalid_path in ("../token", "demo/outside", "/etc/passwd"):
            refused = await service.client.post(url, json={**loc, "path": invalid_path, "action": "read"})
            assert refused.status_code in {400, 404}, refused.text
        edit = {**loc, "action": "write", "revision": read.json()["revision"], "content": name + "-edited"}
        assert (
            await service.client.post(url, json={**edit, "environment_id": mounts[1 - index]["environment_id"]})
        ).status_code == 404
        write = await service.client.post(url, json=edit)
        assert write.status_code == 200, write.text
        assert (await service.client.post(url, json=edit)).status_code == 412
        assert (devices[name].workspace / loc["path"]).read_text() == name + "-edited"
        if index == 0:
            assert (devices["second"].workspace / loc["path"]).read_text() == "second"


@pytest.mark.parametrize("instance", [False, True], ids=["thread", "instance"])
async def test_project_files_on_reverse_connected_device(
    service, tmp_path, scripted_model, runs_kit, monkeypatch, listen, instance
):
    directory = (tmp_path / "project").resolve()
    directory.mkdir()
    (directory / "index.html").write_text("reverse")
    registered = await service.client.post(
        f"{service.api}/client-environments",
        json={
            "device_id": "project-device",
            "name": "Project device",
            "default_working_directory": str(directory),
        },
    )
    assert registered.status_code == 201, registered.text
    registration = registered.json()
    identity = registration["client"]["environment"]["id"]
    token_file = tmp_path / "token"
    token_file.write_text(registration["token"])
    token_file.chmod(0o600)
    if instance:
        url = f"{service.api}/environments/{identity}/files"
    else:
        agent = await runs_kit.create_agent(service, scripted_model)
        thread = await runs_kit.start_thread(
            service, agent, "Review", environments=[{"name": "workspace", "environment_id": identity}]
        )
        url = f"{service.api}/threads/{thread['thread']['id']}/environments/workspace/files"
    settings = service.runtime.settings
    monkeypatch.setitem(
        settings.__dict__,
        "client_environments",
        settings.client_environments.model_copy(update={"allow_loopback_ws": True}),
    )
    async with listen(service.app) as origin:
        process = await asyncio.create_subprocess_exec(
            BINARY,
            env={
                "PATH": os.environ["PATH"],
                "A13N_ENVD_DEVICE_ID": "project-device",
                "A13N_ENVD_RUNTIME_DIR": str(tmp_path / "runtime"),
                "A13N_ENVD_TRANSPORT": "reverse_websocket",
                "A13N_ENVD_REVERSE_WS_URL": origin.replace("http://", "ws://") + registration["connection_path"],
                "A13N_ENVD_REVERSE_WS_CREDENTIAL_FILE": str(token_file),
                "A13N_ENVD_CONFIG_JSON": json.dumps(
                    {"default_working_directory": str(directory), "full_control": True}
                ),
            },
            stdout=asyncio.subprocess.DEVNULL,
            stderr=asyncio.subprocess.DEVNULL,
        )
        try:
            async with asyncio.timeout(10):
                while await service.runtime.client_connections.presence(identity) is None:
                    assert process.returncode is None
                    await asyncio.sleep(0.02)
            loc = {"environment_id": identity, "path": "index.html"}
            page = await service.client.post(url, json={**loc, "action": "list", "path": ""})
            assert page.status_code == 200, page.text
            assert page.json()["entries"] == [{"kind": "file", "name": "index.html"}]
            loc["binding"] = page.json()["binding"]
            location = await service.client.post(url, json={**loc, "action": "locate"})
            assert location.json() == {"binding": loc["binding"], "path": str(directory / "index.html")}
            read = await service.client.post(url, json={**loc, "action": "read"})
            assert read.status_code == 200, read.text
            assert read.json()["content"] == "reverse"
            write = await service.client.post(
                url,
                json={
                    **loc,
                    "action": "write",
                    "content": "changed",
                    "revision": read.json()["revision"],
                    "binding": read.json()["binding"],
                },
            )
            assert write.status_code == 200, write.text
            assert (directory / "index.html").read_text() == "changed"
            stale = await service.client.post(
                url, json={**loc, "action": "write", "revision": read.json()["revision"], "content": "stale"}
            )
            assert stale.status_code == 412, stale.text
            assert (directory / "index.html").read_text() == "changed"
            assert not service.runtime.client_sessions.scopes
        finally:
            process.terminate()
            await process.wait()
