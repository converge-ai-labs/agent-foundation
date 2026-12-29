"""Real daemon carriers through the App and authenticated browser boundary."""

from __future__ import annotations

import asyncio
import json
import os
import socket
from contextlib import asynccontextmanager
from pathlib import Path

import httpx
import psutil
import pytest
import uvicorn
from a13n_envd_client import EIPDeviceConnection
from a13n_harness import RunBindings
from a13n_harness.model_context import user_prompt_content
from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.composition.models import ResolvedEnvironmentBinding
from a13n_harness_ui.configuration.models import DeviceResource
from a13n_harness_ui.configuration.mutation import ResourceMutationRequest
from a13n_harness_ui.environment_bindings import EnvironmentBindingSelection, EnvironmentSelectionPatch
from a13n_harness_ui.model_runtime import HarnessUiModelResolver
from a13n_harness_ui.surfaces import NewThreadDefaults, RootOperationStatus
from a13n_harness_ui.webui import create_webui
from pydantic_ai.messages import TextContent, ToolReturnPart, UserPromptPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus

from .test_app import _settings, _write_configuration

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]
TOKEN = "fixture-device-token"
HEADERS = {"Authorization": "Bearer test-only-key"}
# Decide before any App or listener starts, so the default suite pays nothing for these tests.
requires_envd = pytest.mark.skipif(
    "A13N_ENVD_TEST_BINARY" not in os.environ, reason="Set A13N_ENVD_TEST_BINARY for real Device integration tests"
)


def device_path(path: Path) -> str:
    value = path.resolve().as_posix()
    return f"/{value}" if os.name == "nt" else value


def resource(carrier: str, endpoint: str) -> DeviceResource:
    return DeviceResource.model_validate(
        {
            "schema_version": "1",
            "kind": "device",
            "id": "device-build",
            "name": "Build",
            "device_id": "native-build",
            "transport": {
                "kind": carrier,
                "configuration": {"endpoint": endpoint} if carrier == "http" else {"connection_timeout": 1},
            },
            "authentication": {"kind": "api_key", "env": "DEVICE_TOKEN"},
        }
    )


@asynccontextmanager
async def app_listener(tmp_path, recipe=None):
    root = _write_configuration(tmp_path)
    if recipe is not None:
        (tmp_path / "devices").mkdir()
        (tmp_path / "devices/build.yaml").write_text(recipe.model_dump_json())
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=root, host_mode="webui") as app:

        @asynccontextmanager
        async def opened():
            yield app

        server = create_webui(opened, api_key="test-only-key")
        with socket.socket() as sock:
            sock.bind(("127.0.0.1", 0))
            port = sock.getsockname()[1]
            native = uvicorn.Server(
                uvicorn.Config(server, log_level="error", ws="websockets-sansio", ws_max_size=1024 * 1024)
            )
            task = asyncio.create_task(native.serve(sockets=[sock]))
            try:
                async with asyncio.timeout(10):
                    while not native.started:
                        if task.done():
                            await task
                            pytest.fail("Listener stopped before startup")
                        await asyncio.sleep(0.01)
                yield app, f"http://127.0.0.1:{port}", f"ws://127.0.0.1:{port}"
            finally:
                native.should_exit = True
                async with asyncio.timeout(10):
                    await task


@asynccontextmanager
async def daemon(tmp_path, carrier, *, endpoint, monitoring=None, full_control=False):
    async with _daemon_process(
        tmp_path, carrier, endpoint=endpoint, monitoring=monitoring, full_control=full_control
    ) as (root, _):
        yield root


@asynccontextmanager
async def ephemeral_http_daemon(tmp_path, *, full_control=False):
    async with _daemon_process(tmp_path, "http", endpoint="http://127.0.0.1:0", full_control=full_control) as (
        root,
        process,
    ):
        # The daemon owns the kernel-assigned socket from bind until teardown.
        # Neither its health endpoint nor the supervisor is enabled in this fixture.
        native = psutil.Process(process.pid)
        async with asyncio.timeout(10):
            while True:
                listeners = await asyncio.to_thread(native.net_connections, kind="tcp")
                bound = [c.laddr for c in listeners if c.status == psutil.CONN_LISTEN and c.laddr.ip == "127.0.0.1"]
                if bound:
                    (address,) = bound
                    break
                await asyncio.sleep(0.01)
        yield root, f"http://{address.ip}:{address.port}"


@asynccontextmanager
async def _daemon_process(tmp_path, carrier, *, endpoint, monitoring=None, full_control=False):
    executable = Path(os.environ["A13N_ENVD_TEST_BINARY"]).resolve()
    root = tmp_path / "remote"
    root.mkdir(exist_ok=True)
    (root / "alpha").mkdir(exist_ok=True)
    (root / "beta").mkdir(exist_ok=True)
    credential = tmp_path / "credential"
    credential.write_text(TOKEN)
    config = tmp_path / "envd.json"
    config.write_text(
        json.dumps(
            {
                "device_id": "native-build",
                "full_control": full_control,
                "default_working_directory": str(root),
                "limits": {"max_sessions": 2},
                "monitoring": monitoring,
            }
        )
    )
    environment = {"A13N_ENVD_RUNTIME_DIR": str(tmp_path / "runtime"), "LANG": "C.UTF-8"}
    if os.name == "nt":
        environment["SYSTEMROOT"] = os.environ["SYSTEMROOT"]
    if carrier == "http":
        environment.update(
            {
                "A13N_ENVD_TRANSPORT": "http",
                "A13N_ENVD_HTTP_BIND": endpoint.removeprefix("http://"),
                "A13N_ENVD_HTTP_CREDENTIAL_FILE": str(credential),
                "A13N_ENVD_HTTP_PLAINTEXT_SCOPE": "loopback",
            }
        )
    else:
        environment.update(
            {
                "A13N_ENVD_TRANSPORT": "reverse_websocket",
                "A13N_ENVD_REVERSE_WS_URL": endpoint + "/api/devices/device-build/connect",
                "A13N_ENVD_REVERSE_WS_CREDENTIAL_FILE": str(credential),
            }
        )
    process = await asyncio.create_subprocess_exec(
        str(executable),
        "--config",
        str(config),
        env=environment,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.PIPE,
    )
    try:
        yield root, process
    finally:
        if process.returncode is None:
            process.terminate()
        try:
            _, stderr = await asyncio.wait_for(process.communicate(), 5)
        except TimeoutError:
            process.kill()
            await process.communicate()
            raise
        assert process.returncode == 0, stderr.decode(errors="replace")
        assert TOKEN.encode() not in stderr


@requires_envd
@pytest.mark.parametrize("carrier", ["http", "websocket"])
async def test_device_browsing_and_independent_sessions_share_carrier(tmp_path, monkeypatch, carrier):
    monkeypatch.setenv("DEVICE_TOKEN", TOKEN)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        endpoint = f"http://127.0.0.1:{sock.getsockname()[1]}"
    recipe = resource(carrier, endpoint)
    opened = []
    original = EIPDeviceConnection.open_session

    async def open_session(self, *args, **kwargs):
        session = await original(self, *args, **kwargs)
        opened.append(session.session_id)
        return session

    monkeypatch.setattr(EIPDeviceConnection, "open_session", open_session)
    async with app_listener(tmp_path, recipe) as (app, http, ws):
        async with daemon(tmp_path, carrier, endpoint=endpoint if carrier == "http" else ws) as root:
            async with httpx.AsyncClient(base_url=http, headers=HEADERS, trust_env=False) as api:
                async with asyncio.timeout(10):
                    while not (await app.device_info(recipe.id)).available:
                        await asyncio.sleep(0.03)
                assert (await api.get("/api/devices", headers={"Authorization": "Bearer wrong"})).status_code == 401
                assert (await api.get("/api/devices")).json() == [
                    {"id": recipe.id, "name": "Build", "transport": carrier, "registration": "configured"}
                ]
                info = await api.get(f"/api/devices/{recipe.id}")
                assert info.status_code == 200, info.text
                assert set(info.json()) == {
                    "id",
                    "name",
                    "transport",
                    "available",
                    "registration",
                    "path_style",
                    "default_working_directory",
                    "directory_discovery",
                    "error_code",
                }
                assert info.json()["default_working_directory"] == device_path(root)
                page = await api.get(f"/api/devices/{recipe.id}/directories", params={"limit": 1})
                assert page.status_code == 200, page.text
                assert len(page.json()["entries"]) == 1
                assert page.json()["next_offset"] == 1
                for forbidden in (TOKEN, "session_id", "generation", "credential_ref", "endpoint"):
                    assert forbidden not in info.text + page.text
                for path, code in (
                    ("relative", "device_directory_query_invalid"),
                    (device_path(root / "absent"), "device_directory_unavailable"),
                ):
                    failed = await api.get(f"/api/devices/{recipe.id}/directories", params={"path": path})
                    assert failed.status_code >= 400, failed.text
                    assert failed.json()["error"]["code"] == code
                assert (await app.device_info(recipe.id)).available
                assert opened == []
                binding = ResolvedEnvironmentBinding(
                    device=recipe,
                    selection=EnvironmentBindingSelection(
                        device_id=recipe.id, alias="build", working_directory=device_path(root)
                    ),
                )
                first, second = await asyncio.gather(
                    *[app._devices.bind(binding, environment_id=name) for name in ("first", "second")]
                )
                try:
                    first, second = await asyncio.gather(first.open(), second.open())
                    assert len(set(opened)) == 2
                    assert first.descriptor.generation != second.descriptor.generation
                    assert first.operations.files is not None and second.operations.files is not None
                    path = (root / "retained.txt").as_posix()
                    await first.operations.files.write_text(path, "retained", mode="create")
                    await first.close()
                    assert (await second.operations.files.read_text(path)).text == "retained"
                    assert (await app.device_info(recipe.id)).available
                    await second.close()
                    third = await app._devices.bind(binding, environment_id="third")
                    try:
                        third = await third.open()
                        assert len(set(opened)) == 3
                    finally:
                        await third.close()
                finally:
                    await first.close()
                    await second.close()
                assert (root / "retained.txt").read_text() == "retained"
                assert (await app.list_threads()).total == 0
                thread = await app.create_thread(
                    defaults=NewThreadDefaults(
                        project_id=None, environment_bindings=(binding.selection,), default_environment="build"
                    )
                )
                executor = app._root_runs._executor
                source = await app.current_configuration()
                assert source is not None
                captured = await executor._compositions.publish(
                    source, await executor._selection(await app._threads.get(thread.thread_id), source)
                )
                service = executor._environments
                admitted = await service.admit(captured.value)
                plan = await service.prepare(admitted)
                try:
                    assert plan.default_environment == "build"
                    async with plan.runtime.bind(
                        thread_id=thread.thread_id,
                        run_id="run-device",
                        instance=RunBindings.embedded().instance,
                        host_refs={},
                    ) as bound:
                        await plan.runtime._activate()
                        selection = await bound.resolve_files("retained.txt")
                        assert selection.require_resolved_path().path == (root / "retained.txt").as_posix()
                        async with bound.open_files(selection) as files:
                            assert (await files.read_text("retained.txt")).text == "retained"
                finally:
                    finalized = plan.finalization
                assert finalized.cleanup_errors == ()
                publication = next(item for item in finalized.state_publications if item.key.alias == "build")
                assert publication.status == "published"
                assert publication.key.adapter_key == f"{carrier}_envd"
                assert publication.key.normalized_root == device_path(root)
                # Preparation is inert; the next acquisition restores the continuing Session.
                restored = await service.prepare(admitted)
                try:
                    assert len(set(opened)) == 4
                finally:
                    finalized = restored.finalization
                assert (
                    next(item for item in finalized.state_publications if item.key.alias == "build").status
                    == "unchanged"
                )


@pytest.mark.parametrize(
    "token,query,protocols",
    [
        ("wrong", "", ["eip.v1"]),
        (TOKEN, "", []),
    ],
)
async def test_reverse_attachment_rejects_invalid_auth_before_upgrade(tmp_path, monkeypatch, token, query, protocols):
    monkeypatch.setenv("DEVICE_TOKEN", TOKEN)
    async with app_listener(tmp_path, resource("websocket", "")) as (_, _, ws):
        with pytest.raises(InvalidStatus) as failure:
            async with connect(
                ws + "/api/devices/device-build/connect" + query,
                additional_headers={"Authorization": f"Bearer {token}"},
                subprotocols=protocols or None,
                proxy=None,
            ):
                pytest.fail("Invalid Device attachment was accepted")
        assert failure.value.response.status_code == 403


@requires_envd
@pytest.mark.parametrize("carrier", ["http", "websocket"])
@pytest.mark.parametrize("default_environment", ["workspace", "build"])
@pytest.mark.parametrize("mode", ["normal", "goal"])
async def test_root_runs_use_remote_tools_skills_and_continue_session(
    tmp_path, monkeypatch, carrier, default_environment, mode
):
    """Only the model is scripted; App preparation and every file call use real providers."""
    monkeypatch.setenv("DEVICE_TOKEN", TOKEN)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        endpoint = f"http://127.0.0.1:{sock.getsockname()[1]}"
    recipe = resource(carrier, endpoint)
    opened = []
    original = EIPDeviceConnection.open_session

    async def open_session(self, *args, **kwargs):
        session = await original(self, *args, **kwargs)
        opened.append(session.session_id)
        return session

    monkeypatch.setattr(EIPDeviceConnection, "open_session", open_session)
    async with app_listener(tmp_path, recipe) as (app, _, ws):
        async with daemon(tmp_path, carrier, endpoint=endpoint if carrier == "http" else ws) as root:
            async with asyncio.timeout(10):
                while not (await app.device_info(recipe.id)).available:
                    await asyncio.sleep(0.03)
            workspace = tmp_path / "workspace"
            (workspace / "source.txt").write_text("Local workspace source")
            (root / "source.txt").write_text("Remote device source")
            skill = root / ".agents/skills/remote-build/SKILL.md"
            skill.parent.mkdir(parents=True)
            skill.write_text(
                "---\nname: remote-build\ndescription: Inspect the remote build fixture.\n---\n\n"
                "Remote build instructions from the Device.\n"
            )
            agent = tmp_path / "agents/assistant.yaml"
            await app.mutate_configuration(
                relative_path="agents/assistant.yaml",
                request=ResourceMutationRequest(
                    content=agent.read_text()
                    + "capabilities:\n  - capability: skills\n"
                    + "  - capability: dynamic_environment\n    configuration: {files_enabled: true}\n"
                ),
            )
            selection = EnvironmentBindingSelection(
                device_id=recipe.id, alias="build", working_directory=device_path(root)
            )
            thread = await app.create_thread(defaults=NewThreadDefaults(project_id="project-main"))
            from a13n_harness_ui.directory_aliases import local_root_aliases

            local = local_root_aliases((str(workspace),), reserved=("build",))[0]
            remote_output = (root / "output.txt").as_posix()
            outside = root.parent / "outside-working-directory.txt"
            outside.write_text("Device files are not confined to the selected cwd")
            calls = (
                ("view", {"file_path": "source.txt"}),
                ("view", {"alias": "build", "file_path": skill.as_posix()}),
                ("view", {"alias": local, "file_path": str(workspace / "source.txt")}),
                ("view", {"alias": "build", "file_path": str(workspace / "source.txt")}),
                ("write", {"alias": "build", "file_path": remote_output, "content": "Written through a model tool"}),
                ("view", {"alias": "build", "file_path": remote_output}),
                ("view", {"alias": "build", "file_path": outside.as_posix()}),
            )
            expected = (
                "Remote device source" if default_environment == "build" else "Local workspace source",
                "Remote build instructions from the Device.",
                "Local workspace source",
                "Local workspace source",
                "output.txt",
                "Written through a model tool",
                "Device files are not confined to the selected cwd",
            )
            model_calls = 0
            observed = []

            async def model(messages, info):
                nonlocal model_calls
                step = model_calls % (len(calls) + 1)
                model_calls += 1
                if step == 0:
                    assert "remote-build" in str(messages) + str(info)
                    assert {"view", "write"} <= {tool.name for tool in info.function_tools}
                else:
                    returns = [
                        part
                        for message in messages
                        if message.kind == "request"
                        for part in message.parts
                        if isinstance(part, ToolReturnPart)
                    ]
                    assert expected[step - 1] in str(returns[-1].content)
                    observed.append(calls[step - 1][0])
                if step < len(calls):
                    name, arguments = calls[step]
                    yield {
                        0: DeltaToolCall(name=name, json_args=json.dumps(arguments), tool_call_id=f"call-{model_calls}")
                    }
                else:
                    output = "Read local and remote files and wrote the remote result."
                    # One Goal follow-up repeats real file operations in the same Session.
                    if mode == "goal" and model_calls % (2 * (len(calls) + 1)) == 0:
                        output += "\n[GOAL_COMPLETE]"
                    yield output

            async def resolve(self, context, model_id):
                return FunctionModel(stream_function=model)

            monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
            captures = []
            for _ in range(2):
                receipt = await app.submit_thread(
                    thread_id=thread.thread_id,
                    prompt="Use remote-build and inspect both environments.",
                    mode=mode,
                    environment=EnvironmentSelectionPatch(
                        local_roots=(str(workspace),),
                        environment_bindings=(selection,),
                        default_environment=default_environment,
                    ),
                )
                async with asyncio.timeout(30):
                    operation = await app.wait_root_operation(receipt.receipt_id)
                assert operation.status is RootOperationStatus.completed, operation
                assert operation.outcome.execution.output.startswith("Read local and remote")
                if mode == "goal":
                    assert operation.goal.status == "verified"
                    assert operation.goal.iteration == 1
                else:
                    assert operation.goal is None
                capture = await app.inspect_operation_configuration(receipt.receipt_id)
                assert capture is not None
                assert capture.environment_bindings == (selection,)
                assert capture.default_environment == default_environment
                captures.append(capture)
                assert len(set(opened)) == 1
                assert (root / "output.txt").read_text() == "Written through a model tool"
                assert not (workspace / "output.txt").exists()
            assert (await app.get_thread(thread.thread_id)).thread.configuration == thread.configuration
            page = await app.get_thread_transcript(thread_id=thread.thread_id)
            results = {
                part.tool_call_id: part for entry in page.entries for part in entry.parts if part.kind == "tool_result"
            }
            assert [loc.alias for loc in results["call-3"].host_locations] == [local]
            assert not results["call-4"].host_locations
            assert observed == [name for name, _ in calls] * (4 if mode == "goal" else 2)
            assert (await app.get_thread(thread.thread_id)).continuation_id is not None
            assert (await app.device_info(recipe.id)).available
            assert captures[0].environment_bindings == captures[1].environment_bindings


@requires_envd
@pytest.mark.parametrize("carrier", ["http", "websocket"])
async def test_optional_remote_is_offline_then_recovers_on_the_same_device(tmp_path, monkeypatch, carrier):
    monkeypatch.setenv("DEVICE_TOKEN", TOKEN)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
    endpoint = f"http://127.0.0.1:{port}"
    recipe = resource(carrier, endpoint)
    if carrier == "http":
        recipe = DeviceResource.model_validate(
            {
                **recipe.model_dump(mode="json"),
                "transport": {"kind": "http", "configuration": {"endpoint": endpoint, "request_timeout": 2.0}},
            }
        )
    requests = []

    async def model(messages, info):
        prefix = "Current Environment mounts (trusted dynamic context):\n"
        latest_mount_context = next(
            item.content.removeprefix(prefix)
            for message in reversed(messages)
            for part in reversed(message.parts)
            if isinstance(part, UserPromptPart)
            for item in reversed(user_prompt_content(part))
            if isinstance(item, TextContent) and item.content.startswith(prefix)
        )
        requests.append((info.instructions or "", json.loads(latest_mount_context)))
        yield "The run reached the model."

    async def resolve(self, context, model_id):
        return FunctionModel(stream_function=model)

    async def wait_for_daemon(app):
        async with asyncio.timeout(10):
            if carrier == "websocket":
                while not (await app.device_info(recipe.id)).available:
                    await asyncio.sleep(0.02)
                return
            while True:
                try:
                    _, writer = await asyncio.open_connection("127.0.0.1", port)
                except ConnectionRefusedError:
                    await asyncio.sleep(0.02)
                else:
                    writer.close()
                    await writer.wait_closed()
                    return

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    async with app_listener(tmp_path, recipe) as (app, _, ws):
        daemon_endpoint = endpoint if carrier == "http" else ws
        agent = tmp_path / "agents/assistant.yaml"
        await app.mutate_configuration(
            relative_path="agents/assistant.yaml",
            request=ResourceMutationRequest(
                content=agent.read_text()
                + "capabilities:\n  - capability: skills\n"
                + "  - capability: dynamic_environment\n    configuration: {files_enabled: true}\n"
            ),
        )
        thread = await app.create_thread(defaults=NewThreadDefaults(project_id="project-main"))
        selection = EnvironmentBindingSelection(
            device_id=recipe.id, alias="build", working_directory=device_path(tmp_path / "remote")
        )
        selected = EnvironmentSelectionPatch(environment_bindings=(selection,), default_environment="build")
        repository = app._store.envd_sessions

        async def submit(prompt, environment=selected):
            receipt = await app.submit_thread(thread_id=thread.thread_id, prompt=prompt, environment=environment)
            async with asyncio.timeout(30):
                operation = await app.wait_root_operation(receipt.receipt_id)
            assert operation.status is RootOperationStatus.completed, operation
            assert operation.outcome.execution.output == "The run reached the model."
            return await app.inspect_operation_configuration(receipt.receipt_id)

        async with daemon(tmp_path, carrier, endpoint=daemon_endpoint) as root:
            skill = root / ".agents/skills/build-fixture/SKILL.md"
            skill.parent.mkdir(parents=True)
            skill.write_text(
                "---\nname: build-fixture\ndescription: Read the build fixture.\n---\n\nBuild instructions.\n"
            )
            await wait_for_daemon(app)
            await submit("Start on the remote Device")
        previous = await repository.get(thread.thread_id, recipe.id)
        assert previous is not None and previous.session is not None
        assert previous.version == previous.session_version == 1
        assert "build-fixture" in requests[-1][0]

        capture = await submit("Continue while the remote Device is offline")
        assert capture.environment_bindings == (selection,)
        assert capture.default_environment == "build"
        assert await repository.get(thread.thread_id, recipe.id) == previous
        instructions, mount_context = requests[-1]
        (build,) = (mount for mount in mount_context["mounts"] if mount["alias"] == "build")
        assert "build-fixture" not in instructions
        assert mount_context["default_mount"] == "build"
        assert build["availability"] == "unavailable"

        if carrier == "websocket":
            await submit(
                "Remove the remote Device", EnvironmentSelectionPatch(environment_bindings=(), default_environment=None)
            )
            removed = await repository.get(thread.thread_id, recipe.id)
            assert removed is not None and removed.configuration_digest is None
            assert removed.version == 2 and removed.session_version == 1
            # A pre-fix installation never persisted the selection that opened the old Session.
            await repository.select(
                thread.thread_id,
                recipe.id,
                expected=removed,
                replacement=removed.model_copy(
                    update={
                        "session_selection_digest": None,
                        "session": removed.session.model_copy(update={"status": "retiring"}),
                    }
                ),
            )

        async with daemon(tmp_path, carrier, endpoint=daemon_endpoint):
            await wait_for_daemon(app)
            await submit("Continue after the Device restarts")
            current = await repository.get(thread.thread_id, recipe.id)
            assert current is not None and current.session is not None
            assert current.version == current.session_version == (3 if carrier == "websocket" else 1)
            assert current.session.status == "active"
            assert current.session.descriptor.device_id == previous.session.descriptor.device_id
            assert current.session.descriptor.generation != previous.session.descriptor.generation
            assert current.session.descriptor.session_id != previous.session.descriptor.session_id
            instructions, mount_context = requests[-1]
            (build,) = (mount for mount in mount_context["mounts"] if mount["alias"] == "build")
            assert "build-fixture" in instructions
            assert build["reason"] == "session_replaced"

        def notices(entries):
            return [
                (part.value["name"], part.value["status"])
                for entry in sorted(entries, key=lambda entry: entry.position)
                for part in entry.parts
                if part.metadata is not None
                and (part.metadata.model_extra or {}).get("a13n.environment.status") is True
            ]

        expected = [("build", "unavailable"), ("build", "session_replaced")]
        # Recovery spans several turns, beyond the recent conversation window.
        page = await app.get_thread_transcript(thread_id=thread.thread_id)
        entries = list(page.entries)
        while page.next_cursor:
            page = await app.get_thread_transcript(thread_id=thread.thread_id, cursor=page.next_cursor)
            entries.extend(page.entries)
        assert notices(entries) == expected


@requires_envd
@pytest.mark.parametrize("mode", ["normal", "goal"])
async def test_restart_reuses_captured_device_recipe_and_session(tmp_path, monkeypatch, mode):
    """A restart restores accepted bindings, not the edited configuration catalog."""
    from anyio import Event, create_task_group, fail_after, sleep
    from pydantic_ai.messages import ModelResponse, TextPart, ToolCallPart

    from .test_restart_recovery import install_model, release_during_shutdown

    monkeypatch.setenv("DEVICE_TOKEN", TOKEN)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        endpoint = f"http://127.0.0.1:{sock.getsockname()[1]}"
    recipe = resource("http", endpoint)
    configuration = _write_configuration(tmp_path)
    (tmp_path / "devices").mkdir()
    device_file = tmp_path / "devices/build.yaml"
    device_file.write_text(recipe.model_dump_json())
    agent_file = tmp_path / "agents/assistant.yaml"
    agent_file.write_text(
        agent_file.read_text()
        + "capabilities:\n  - capability: dynamic_environment\n    configuration: {files_enabled: true}\n"
    )
    settings = _settings(tmp_path / "state")
    started, release = Event(), Event()
    opened, requests = [], []
    original = EIPDeviceConnection.open_session

    async def open_session(self, *args, **kwargs):
        session = await original(self, *args, **kwargs)
        opened.append(session.session_id)
        return session

    monkeypatch.setattr(EIPDeviceConnection, "open_session", open_session)
    async with daemon(tmp_path, "http", endpoint=endpoint) as root:
        (root / "proof.txt").write_text("Captured remote binding survived restart")

        async def model(messages, info):
            requests.append(messages)
            if len(requests) == 1:
                started.set()
                await release.wait()
                return ModelResponse(parts=[ToolCallPart("store", {"key": "once", "value": True}, tool_call_id="once")])
            if len(requests) == 2:
                return ModelResponse(
                    parts=[
                        ToolCallPart(
                            "view",
                            {"alias": "build", "file_path": (root / "proof.txt").as_posix()},
                            tool_call_id="remote",
                        )
                    ]
                )
            returns = [part for message in messages for part in message.parts if isinstance(part, ToolReturnPart)]
            assert sum(part.tool_call_id == "once" for part in returns) == 1
            assert "Captured remote binding survived restart" in str(returns[-1].content)
            return ModelResponse(parts=[TextPart("Restored\n[GOAL_COMPLETE]" if mode == "goal" else "Restored")])

        install_model(monkeypatch, model)
        async with (
            create_task_group() as group,
            open_harness_ui_app(settings, configuration_path=configuration, host_mode="webui") as app,
        ):
            with fail_after(10):
                while not (await app.device_info(recipe.id)).available:
                    await sleep(0.02)
            thread = await app.create_thread(
                defaults=NewThreadDefaults(
                    environment_bindings=(
                        EnvironmentBindingSelection(
                            device_id=recipe.id, alias="build", working_directory=device_path(root)
                        ),
                    ),
                    default_environment="build",
                )
            )
            await app.submit_thread(thread_id=thread.thread_id, prompt="Read once, then continue", mode=mode)
            with fail_after(10):
                await started.wait()
            group.start_soon(release_during_shutdown, app, release)
        assert len(opened) == 1
        device_file.unlink()
        async with open_harness_ui_app(settings, configuration_path=configuration, host_mode="webui") as app:
            with fail_after(10):
                while (await app.get_thread(thread.thread_id)).thread.completion is None:
                    await sleep(0.02)
            assert len(requests) == 3
            assert len(set(opened)) == 1
            goal = (await app.get_thread(thread.thread_id)).thread.goal
            if mode == "goal":
                assert goal.status == "verified"
                assert goal.objective == "Read once, then continue"
                assert goal.iteration == 0
            else:
                assert goal is None


async def test_monitoring_inventory_never_reads_configuration_storage(tmp_path, monkeypatch):
    root = _write_configuration(tmp_path)
    recipe = resource("websocket", "unused")
    (tmp_path / "devices").mkdir()
    (tmp_path / "devices/build.yaml").write_text(recipe.model_dump_json())
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=root) as app:

        async def forbidden_read():
            pytest.fail("Monitoring must use the accepted in-memory Device inventory")

        monkeypatch.setattr(app._configurations, "current", forbidden_read)
        catalog = await app._environment_monitoring.catalog()
        assert recipe.id in {item.id for item in catalog.environments}
        assert (await app._environment_monitoring.detail(recipe.id)).environment.status == "waiting"
        app._devices.update_monitoring_sources(())
        assert recipe.id not in {item.id for item in (await app._environment_monitoring.catalog()).environments}


@requires_envd
@pytest.mark.parametrize("carrier", ["http", "websocket"])
async def test_device_monitoring_uses_authenticated_queries_without_sessions(tmp_path, monkeypatch, carrier):
    monkeypatch.setenv("DEVICE_TOKEN", TOKEN)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        endpoint = f"http://127.0.0.1:{sock.getsockname()[1]}"
    recipe = resource(carrier, endpoint)

    async def forbidden_session(*args, **kwargs):
        pytest.fail("Monitoring must never open a Session")

    monkeypatch.setattr(EIPDeviceConnection, "open_session", forbidden_session)
    async with app_listener(tmp_path, recipe) as (app, http, ws):
        async with daemon(
            tmp_path, carrier, endpoint=endpoint if carrier == "http" else ws, monitoring={"sample_interval_ms": 1000}
        ):
            async with httpx.AsyncClient(base_url=http, headers=HEADERS, trust_env=False) as api:
                for path in ("/api/environment-monitoring", f"/api/environment-monitoring/{recipe.id}"):
                    assert (await api.get(path, headers={"Authorization": "Bearer invalid"})).status_code == 401
                async with asyncio.timeout(15):
                    while True:
                        await app._environment_monitoring.collect()
                        response = await api.get(f"/api/environment-monitoring/{recipe.id}")
                        assert response.status_code == 200, response.text
                        detail = response.json()
                        if detail["environment"]["status"] == "ready":
                            break
                        await asyncio.sleep(0.05)
                assert detail["environment"]["system_info"]["os"]
                assert detail["environment"]["sample"]["system"]["memory_total_bytes"] > 0
                assert detail["history"]
                catalog = (await api.get("/api/environment-monitoring")).json()
                assert len(catalog["environments"]) == 1
                assert catalog["environments"][0]["id"] == recipe.id
                assert TOKEN not in response.text
        await app._environment_monitoring.collect()
        assert (await app.environment_metrics(recipe.id)).environment.status == "offline"


@requires_envd
async def test_local_monitoring_does_not_launch_and_survives_session_close(tmp_path):
    from a13n_harness.providers.environment.local_envd.configuration import (
        LocalEnvdEnvironmentConfiguration,
        LocalEnvdLaunchConfiguration,
        LocalEnvdMonitoringConfiguration,
    )
    from a13n_harness.providers.environment.local_envd.provider import LOCAL_ENVD
    from a13n_harness.providers.environment.local_envd.runtime import (
        LocalEnvdProviderRuntime,
        TemporaryLocalEnvdRuntimeAllocator,
    )
    from a13n_harness_ui.environment_monitoring import EnvironmentMonitoring, MonitoringSource

    allocations = tmp_path / "allocations"
    allocations.mkdir()
    runtime = LocalEnvdProviderRuntime(
        executable=Path(os.environ["A13N_ENVD_TEST_BINARY"]).resolve(),
        allocate_private_runtime=TemporaryLocalEnvdRuntimeAllocator(parent=allocations),
        configuration=LocalEnvdLaunchConfiguration(
            default_working_directory=tmp_path, monitoring=LocalEnvdMonitoringConfiguration(sample_interval_ms=1000)
        ),
    )

    async def acquire():
        return runtime.running_device()

    def sources():
        return [
            MonitoringSource(id=runtime.device_id, name="Sandbox", transport="stdio", revision="one", acquire=acquire)
        ]

    monitor = EnvironmentMonitoring(sources)
    async with runtime:
        await monitor.collect()
        assert (await monitor.detail(runtime.device_id)).environment.status == "not_started"
        assert not list(allocations.iterdir())
        connector = LOCAL_ENVD.execution_connector(
            LocalEnvdEnvironmentConfiguration(), runtime=runtime, environment_id="local"
        )
        execution = await connector.open()
        await execution.close()
        device = runtime.running_device()
        assert device is not None and not device._sessions
        async with asyncio.timeout(10):
            while True:
                await monitor.collect()
                detail = await monitor.detail(runtime.device_id)
                if detail.environment.status == "ready":
                    break
                await asyncio.sleep(0.05)
        assert detail.history and not device._sessions
    await monitor.collect()
    assert runtime.running_device() is None
    assert not list(allocations.iterdir())


@requires_envd
async def test_http_monitoring_recovers_when_daemon_restarts_with_sampling_enabled(tmp_path, monkeypatch):
    monkeypatch.setenv("DEVICE_TOKEN", TOKEN)
    with socket.socket() as sock:
        sock.bind(("127.0.0.1", 0))
        endpoint = f"http://127.0.0.1:{sock.getsockname()[1]}"
    recipe = resource("http", endpoint)
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()
    async with app_listener(tmp_path, recipe) as (app, _, _):
        async with daemon(first, "http", endpoint=endpoint):
            async with asyncio.timeout(10):
                while True:
                    await app._environment_monitoring.collect()
                    if (await app.environment_metrics(recipe.id)).environment.status == "disabled":
                        break
                    await asyncio.sleep(0.05)
        async with daemon(second, "http", endpoint=endpoint, monitoring={"sample_interval_ms": 1000}):
            async with asyncio.timeout(15):
                while True:
                    await app._environment_monitoring.collect()
                    detail = await app.environment_metrics(recipe.id)
                    if detail.environment.status == "ready":
                        break
                    await asyncio.sleep(0.05)
            assert detail.history


@requires_envd
@pytest.mark.parametrize("mixed", [False, True])
async def test_acp_device_tools_and_local_callbacks(tmp_path, monkeypatch, mixed):
    from a13n_harness.capabilities.tool_review import AgentToolReviewer, ToolReviewAssessment, ToolReviewResult
    from a13n_harness_ui.acp_inputs import AcpInputs
    from a13n_harness_ui.acp_sessions import AcpOptionChange, AcpOptionPreviewChange
    from a13n_harness_ui.model_runtime import HarnessUiModelResolver
    from pydantic_ai.models.test import TestModel

    from .acp_execution_support import _latest_reply_text, _selection, _ui_peer_config

    approvals = []
    local_reviews = []
    remote_reviews = []

    async def review(self, request, **kwargs):
        if isinstance(request.arguments.get("command"), list):
            local_reviews.append(request)
            risk = "low"
        else:
            assert "device-shell" in str(request.arguments)
            remote_reviews.append(request)
            risk = "high"
        return ToolReviewResult(assessment=ToolReviewAssessment(risk=risk, reason="Fixture assessment"))

    async def resolve(self, model_id, **kwargs):
        return TestModel()

    async def permission(self, call, options, *, targets):
        assert targets == ("build: .",)
        self.require_active()
        approvals.append(targets)
        return "allow"

    monkeypatch.setattr(AgentToolReviewer, "review", review)
    monkeypatch.setattr(HarnessUiModelResolver, "resolve", resolve)
    monkeypatch.setattr(AcpInputs, "permission", permission)
    monkeypatch.setenv("DEVICE_TOKEN", TOKEN)
    config = _ui_peer_config(
        tmp_path, "option-defaults", "unique-session", f"device-root={(tmp_path / 'remote').as_posix()}"
    )
    if mixed:
        config.write_text(config.read_text() + "tools:\n  execution: {mode: auto, foreground_wait_seconds: 0}\n")
    config.write_text(
        config.read_text()
        + "security:\n  shell_review:\n    enable: true\n    model: model-review\n    risk_threshold: high\n    on_flagged: approval_required\n"
    )
    (tmp_path / "models").mkdir()
    (tmp_path / "models/review.yaml").write_text(
        'schema_version: "1"\nkind: model\nid: model-review\nname: Review\nroute: openai:gpt-5\n'
        "authentication: {kind: api_key, env: FIXTURE_REVIEW_KEY}\n"
    )
    workspace = tmp_path / "primary"
    workspace.mkdir()
    additional = tmp_path / "second"
    if mixed:
        additional.mkdir()
        (tmp_path / "host-guidance.txt").write_text("Host guidance")
        (tmp_path / "projects").mkdir()
        (tmp_path / "projects/main.yaml").write_text(
            f'schema_version: "1"\nkind: project\nid: project-main\nname: Main\nroots:\n  - path: "{workspace.as_posix()}"\n  - path: "{additional.as_posix()}"\n'
        )
    async with ephemeral_http_daemon(tmp_path, full_control=True) as (root, endpoint):
        recipe = resource("http", endpoint)
        (tmp_path / "devices").mkdir()
        (tmp_path / "devices/build.yaml").write_text(recipe.model_dump_json())
        (root / "source.txt").write_text("Device source")
        (root / "large.txt").write_text("large contents" * 2000)
        async with open_harness_ui_app(
            _settings(tmp_path / "data"), configuration_path=config, host_mode="webui"
        ) as app:
            async with asyncio.timeout(10):
                while not (await app.device_info(recipe.id)).available:
                    await asyncio.sleep(0.03)
            defaults = NewThreadDefaults(
                project_id="project-main" if mixed else None,
                environment_bindings=(
                    EnvironmentBindingSelection(
                        device_id=recipe.id, alias="build", working_directory=device_path(root)
                    ),
                ),
                default_environment="workspace" if mixed else "build",
            )
            catalog = await app.acp_agent_options(
                "acp-fixture", defaults.project_id, AcpOptionPreviewChange(defaults=defaults)
            )
            thread = await app.create_thread(defaults=defaults, acp_options=_selection(catalog.scope, mode="plan"))
            prewarmed = None
            if mixed:

                async def no_session(*args, **kwargs):
                    pytest.fail("Prewarm must not open a Device session")

                with monkeypatch.context() as prewarm:
                    prewarm.setattr(EIPDeviceConnection, "open_session", no_session)
                    await app.acp_options(thread.thread_id, AcpOptionChange(id="mode", value="plan"))
                prewarmed = json.loads(await app._store.threads.acp_state(thread.thread_id))["session_id"]
                assert prewarmed
            receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="probe-device")
            async with asyncio.timeout(20):
                outcome = await app.wait_root_operation(receipt.receipt_id)
            assert outcome.status == "completed", outcome.failure
            payload = json.loads(await _latest_reply_text(app, thread.thread_id))
            scratch = tmp_path / "data/threads" / thread.thread_id / "tmp"
            assert Path(payload["cwd"]) == (workspace if mixed else scratch)
            assert Path(payload["local"]) == (workspace if mixed else scratch)
            assert [Path(path) for path in payload["additional"]] == ([additional] if mixed else [])
            if mixed:
                assert payload["session"] == prewarmed
            assert {"run_code", "run_program"} <= set(payload["tools"])
            assert "Device source" in str(payload["remote"])
            assert "device-shell" in str(payload["shell"])
            assert payload["retained"] == mixed
            assert payload["spill"]["alias"] == "thread-files" and Path(payload["spill"]["path"]).is_relative_to(
                scratch
            )
            assert approvals == [("build: .",)]
            # The one remote command is reviewed again after inline approval.
            assert [request.approved for request in remote_reviews] == [False, True]
            assert len({request.tool_call_id for request in remote_reviews}) == 1
            for request in remote_reviews:
                assert [mount["alias"] for mount in request.context["mounts"]] == ["build"]
                assert request.context["default_mount"] == (None if mixed else "build")
            assert len(local_reviews) == (2 if mixed else 1)
            for request in local_reviews:
                names = {mount["alias"] for mount in request.context["mounts"]}
                assert "build" not in names
                assert ({"primary", "second"} if mixed else {"thread-files"}) <= names
                assert request.context["default_mount"] == ("primary" if mixed else "thread-files")
            assert "build" in str(payload["context"]) and "/environment/build" not in str(payload["context"])
            assert "summarize" not in payload["tools"]
            assert {item.id: item.value for item in await app.acp_options(thread.thread_id)}["mode"] == "plan"
            if mixed:
                before = json.loads(await app._store.threads.acp_state(thread.thread_id))
                local = await app.submit_thread(
                    thread_id=thread.thread_id,
                    prompt="echo-tools",
                    environment=EnvironmentSelectionPatch(
                        local_roots=(str(workspace), str(additional)),
                        environment_bindings=(),
                        default_environment="workspace",
                    ),
                )
                assert (await app.wait_root_operation(local.receipt_id)).status == "completed"
                after = json.loads(await app._store.threads.acp_state(thread.thread_id))
                assert before["digest"] != after["digest"]
                assert before["options_scope"] == after["options_scope"]
                assert "shell_exec" not in json.loads(await _latest_reply_text(app, thread.thread_id))["tools"]
