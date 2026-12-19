"""Human input completes the existing active receipt, not a deferred Run."""

from __future__ import annotations

import asyncio
import json
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.mcp_runtime.inputs import McpInputResponse
from a13n_harness_ui.mcp_runtime.projection import HostToolset
from a13n_harness_ui.model_runtime import HarnessUiModelResolver
from a13n_harness_ui.surfaces import RootOperationStatus
from fastmcp.client.transports import FastMCPTransport, StdioTransport
from pydantic_ai.messages import ModelRequest, ToolReturnPart, UserPromptPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

from .app_test_support import child_configuration
from .mcp_input_server import create_server
from .test_app import _settings, _write_configuration

_INPUT_SERVER = Path(__file__).with_name("mcp_input_server.py")

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]


def input_configuration(tmp_path: Path, *, retained: bool) -> Path:
    root = _write_configuration(tmp_path)
    directory = tmp_path / "mcp"
    directory.mkdir()
    (directory / "input.json").write_text(
        json.dumps(
            {
                "schema_version": "1",
                "kind": "mcp_server",
                "id": "mcp-input",
                "name": "Input",
                "transport": {"command": sys.executable, "arguments": [str(_INPUT_SERVER)]},
            }
        )
    )
    agent = tmp_path / "agents/assistant.yaml"
    agent.write_text(agent.read_text() + "mcp_servers: [mcp-input]\n")
    if retained:
        root.write_text(root.read_text() + "mcp:\n  host_owned_servers: [mcp-input]\n")
    return root


def install_input_model(monkeypatch):
    seen = []

    async def stream(messages, info):
        latest_user = max(
            index
            for index, message in enumerate(messages)
            if isinstance(message, ModelRequest) and any(isinstance(part, UserPromptPart) for part in message.parts)
        )
        returns = [
            part
            for message in messages[latest_user:]
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, ToolReturnPart)
        ]
        if returns:
            seen.append(str(returns[-1].content))
            yield "Confirmed"
        else:
            name = next(
                tool.name for tool in info.function_tools if tool.name.endswith("confirm") and "legacy" not in tool.name
            )
            yield {0: DeltaToolCall(name=name, json_args="{}", tool_call_id="confirm-one")}

    async def resolve(self, context, model_id):
        return FunctionModel(stream_function=stream)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    return seen


async def pending(app, thread_id):
    async with app.summary_events() as events, asyncio.timeout(15):
        while True:
            requests = await app.mcp_input_requests(thread_id)
            if request := next((item for item in requests if item.state == "pending"), None):
                return request
            while (await events.receive()).thread_id != thread_id:
                pass


@pytest.mark.parametrize("retained", [True])
async def test_input_completes_same_receipt_across_runs(tmp_path: Path, monkeypatch, retained: bool):
    root = input_configuration(tmp_path, retained=retained)
    seen = install_input_model(monkeypatch)
    async with open_harness_ui_app(
        _settings(tmp_path / "state"), configuration_path=root, mcp_input_enabled=True
    ) as app:
        thread = await app.create_thread()
        generations = []
        for _index in range(2):
            receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Confirm")
            request = await pending(app, thread.thread_id)
            assert request.run_id and request.tool_call_id == "confirm-one"
            activity = await app.host_activity()
            assert (activity.state, activity.running_count, activity.waiting_threads) == (
                "waiting",
                0,
                (thread.thread_id,),
            )
            active = await app.active_root_operation(thread.thread_id)
            assert active is not None and active.receipt.receipt_id == receipt.receipt_id
            async with app.watch_thread(root_thread_id=thread.thread_id) as watch:
                observed = next(view for view in watch.snapshot.mcp_inputs if view.request_id == request.request_id)
                assert observed.expires_at == request.expires_at and observed.server_time is not None
            answer = McpInputResponse(action="accept", content={"name": "Ada"})
            await app.respond_mcp_input(thread.thread_id, request.request_id, answer)
            assert (await app.respond_mcp_input(thread.thread_id, request.request_id, answer)).state == "accepted"
            result = await app.wait_root_operation(receipt.receipt_id)
            assert result.status is RootOperationStatus.completed
            integrations = await app.mcp_status(thread.thread_id)
            if retained:
                assert len(integrations) == 1 and integrations[0].connected
                generations.append(integrations[0].generation)
            else:
                assert integrations == ()
        if retained:
            assert generations[0] == generations[1]
            await app.close_mcp_integration(thread.thread_id, "mcp-input")
            assert not (await app.mcp_status(thread.thread_id))[0].connected
    assert len(seen) == 2


async def test_headless_does_not_publish_or_wait_for_human_input(tmp_path: Path, monkeypatch):
    root = input_configuration(tmp_path, retained=False)
    install_input_model(monkeypatch)
    async with open_harness_ui_app(_settings(tmp_path / "state"), configuration_path=root) as app:
        thread = await app.create_thread()
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Confirm")
        async with asyncio.timeout(15):
            await app.wait_root_operation(receipt.receipt_id)
        assert await app.mcp_input_requests(thread.thread_id) == ()


async def test_http_input_response_is_authenticated_scoped_and_not_run_admission(tmp_path: Path, monkeypatch):
    from contextlib import asynccontextmanager

    import httpx
    from a13n_harness_ui.webui import create_webui

    root = input_configuration(tmp_path, retained=True)
    install_input_model(monkeypatch)
    async with open_harness_ui_app(_settings(tmp_path / "state"), configuration_path=root, host_mode="webui") as app:

        @asynccontextmanager
        async def borrowed():
            yield app

        server = create_webui(borrowed, api_key="input-test-key")
        async with (
            server.router.lifespan_context(server),
            httpx.AsyncClient(transport=httpx.ASGITransport(app=server), base_url="http://127.0.0.1") as client,
        ):
            thread, other = await app.create_thread(), await app.create_thread()
            receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Confirm")
            request = await pending(app, thread.thread_id)
            base = f"/api/threads/{thread.thread_id}/mcp"
            extend_path = base + f"/inputs/{request.request_id}/extend"
            assert (await client.get(base + "/inputs")).status_code == 401
            assert (await client.post(extend_path)).status_code == 401
            client.headers["Authorization"] = "Bearer input-test-key"
            assert (await client.get(base + "/inputs")).json()[0]["request_id"] == request.request_id
            extension = await client.post(extend_path)
            assert extension.status_code == 200, extension.text
            assert extension.json()["request_id"] == request.request_id
            assert extension.json()["expires_at"] > request.expires_at.isoformat().replace("+00:00", "Z")
            assert extension.json()["can_extend"] is True
            assert (await app.active_root_operation(thread.thread_id)).receipt == receipt
            assert (await client.post(extend_path.replace(thread.thread_id, other.thread_id))).status_code == 404
            assert (await client.post(extend_path.replace(thread.thread_id, "thread_unknown"))).status_code == 404
            response_path = base + f"/inputs/{request.request_id}/response"
            body = {"action": "accept", "content": {"name": "Ada"}}
            assert (
                await client.post(response_path, json=body, headers={"Origin": "https://untrusted.invalid"})
            ).status_code == 403
            wrong_scope = f"/api/threads/{other.thread_id}/mcp/inputs/{request.request_id}/response"
            assert (await client.post(wrong_scope, json=body)).status_code >= 400
            invalid = await client.post(response_path, json={"action": "accept", "content": {"name": 1}})
            assert invalid.status_code >= 400 and invalid.json()["error"]["code"] == "mcp_input_invalid"
            accepted = await client.post(response_path, json=body)
            assert accepted.status_code == 200 and accepted.json()["state"] == "accepted"
            assert (await client.post(response_path, json=body)).json() == accepted.json()
            assert (await client.post(extend_path)).status_code == 409
            assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
            assert (await client.post(base + "/integrations/mcp-input/close")).status_code == 204


async def test_terminal_input_keeps_active_job_and_restores_draft(tmp_path: Path, monkeypatch):
    from a13n_harness_ui.cli import CliRequest
    from a13n_harness_ui.interactive.backend import SessionBackend
    from a13n_harness_ui.interactive.rendering import Status
    from a13n_harness_ui.interactive.shell import CliShell

    root = input_configuration(tmp_path, retained=False)
    install_input_model(monkeypatch)
    async with open_harness_ui_app(
        _settings(tmp_path / "state"), configuration_path=root, mcp_input_enabled=True
    ) as app:
        from prompt_toolkit.application import create_app_session
        from prompt_toolkit.input import DummyInput
        from prompt_toolkit.output import DummyOutput

        with create_app_session(input=DummyInput(), output=DummyOutput()):
            shell = CliShell(CliRequest(), directory=tmp_path)
        shell.backend = SessionBackend(app, CliRequest(), tmp_path, Status())
        thread = await app.create_thread()
        shell.backend.thread_id = thread.thread_id
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Confirm")
        await pending(app, thread.thread_id)
        job = asyncio.create_task(app.wait_root_operation(receipt.receipt_id))
        shell.job = job
        shell.composer.buffer.text = "My unfinished draft"
        await shell._activate_mcp_inputs()
        interaction = shell.mcp_input
        assert interaction is not None
        await shell._answer_mcp_input("Ada")
        assert shell.job is job and not job.done()
        shell.composer.text = "unfinished confirmation"
        external = await app.extend_mcp_input(thread.thread_id, interaction.request.request_id)
        assert external.expires_at > interaction.request.expires_at
        await shell._activate_mcp_inputs()
        assert shell.mcp_input is interaction and interaction.request.expires_at == external.expires_at
        shell._interaction_activity(manual=True)
        async with asyncio.timeout(3):
            while interaction.request.expires_at == external.expires_at:
                await asyncio.sleep(0.01)
        assert interaction.content == {"name": "Ada"} and interaction.position == 1
        assert shell.composer.text == "unfinished confirmation"
        await shell._answer_mcp_input("accept")
        assert shell.job is job
        assert shell.composer.buffer.text == "My unfinished draft"
        assert (await job).status is RootOperationStatus.completed


async def test_child_input_scope_and_sticky_retention_are_not_parent_selection(tmp_path: Path, monkeypatch):
    from a13n_harness_ui.errors import HarnessUiError
    from a13n_harness_ui.mcp_runtime.connections import Operation

    from .test_thread_repository import _initial

    root = input_configuration(tmp_path, retained=True)
    install_input_model(monkeypatch)
    async with open_harness_ui_app(
        _settings(tmp_path / "state"), configuration_path=root, mcp_input_enabled=True
    ) as app:
        parent, unrelated = await app.create_thread(), await app.create_thread()
        parent = await app._store.threads.get(parent.thread_id)
        await app._store.threads.create(
            thread_id="child-input",
            parent_thread_id=parent.thread_id,
            configuration=await child_configuration(app, parent),
            initial_state=_initial(),
        )
        connection = await app._mcp_connections.acquire(
            "child-input",
            "mcp-input",
            "child-binding",
            StdioTransport(command=sys.executable, args=[str(_INPUT_SERVER)]),
        )

        async def authorize():
            pass

        task = asyncio.create_task(
            HostToolset(connection).call_app_tool(
                "confirm", {}, authorize=authorize, operation=Operation(run_id="run-child", tool_call_id="child-call")
            )
        )
        request = await pending(app, parent.thread_id)
        assert request.thread_id == "child-input" and request.run_id == "run-child"
        assert await app.mcp_input_requests(unrelated.thread_id) == ()
        answer = McpInputResponse(action="accept", content={"name": "Ada"})
        with pytest.raises(HarnessUiError, match="unavailable"):
            await app.respond_mcp_input(unrelated.thread_id, request.request_id, answer)
        await app.respond_mcp_input(parent.thread_id, request.request_id, answer)
        assert not (await task)["isError"]

        # A child owns its saved generic selection, not today's parent route.
        await app._store.threads.update_configuration(
            thread_id=parent.thread_id,
            expected_version=parent.configuration.version,
            replacement=parent.configuration.model_copy(update={"version": 2, "mcp_server_ids": ()}),
        )
        await app._mcp_app_owners.retire_unselected(app._mcp_connections)
        assert connection.connected and not connection.retired
        child = await app._store.threads.get("child-input")
        await app._store.threads.update_configuration(
            thread_id="child-input",
            expected_version=child.configuration.version,
            replacement=child.configuration.model_copy(update={"version": 2, "mcp_server_ids": ()}),
        )
        await app._mcp_app_owners.retire_unselected(app._mcp_connections)
        assert connection.retired


@pytest.mark.parametrize("retained", [False, True])
async def test_human_input_answers_original_call_after_foreground_detaches(tmp_path, monkeypatch, retained):
    root = input_configuration(tmp_path, retained=retained)
    root.write_text(root.read_text() + "tools:\n  execution: {mode: auto, foreground_wait_seconds: 0}\n")
    original_connect = StdioTransport.connect_session

    @asynccontextmanager
    async def connect(self, **kwargs):
        if self.args == [str(_INPUT_SERVER)]:
            # This journey tests receipt handoff, not how the peer process is launched.
            async with FastMCPTransport(create_server()).connect_session(**kwargs) as session:
                yield session
        else:
            async with original_connect(self, **kwargs) as session:
                yield session

    monkeypatch.setattr(StdioTransport, "connect_session", connect)
    stage = 0
    execution_id = None
    received = asyncio.Event()
    values = []

    async def model(messages, info):
        nonlocal stage, execution_id
        current = stage
        stage += 1
        if current == 0:
            name = next(
                tool.name for tool in info.function_tools if tool.name.endswith("confirm") and "legacy" not in tool.name
            )
            yield {0: DeltaToolCall(name=name, json_args="{}", tool_call_id="original-confirm")}
        elif current == 1:
            part = next(part for message in messages for part in message.parts if isinstance(part, ToolReturnPart))
            execution_id = part.content["execution_id"]
            yield "Awaiting your answer"
        elif current == 2:
            yield {
                0: DeltaToolCall(
                    name="tool_execution_result",
                    json_args=json.dumps({"execution_id": execution_id}),
                    tool_call_id="retrieval",
                )
            }
        else:
            values.extend(
                part.content
                for message in messages
                for part in message.parts
                if isinstance(part, ToolReturnPart) and part.tool_call_id == "retrieval"
            )
            received.set()
            yield "Confirmed"

    async def resolve(self, context, model_id):
        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    async with open_harness_ui_app(
        _settings(tmp_path / "state"), configuration_path=root, mcp_input_enabled=True
    ) as app:
        thread = await app.create_thread()
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Confirm")
        async with asyncio.timeout(15):
            operation = await app.wait_root_operation(receipt.receipt_id)
            assert operation.status is RootOperationStatus.completed
            request = await pending(app, thread.thread_id)
            assert request.tool_call_id == "original-confirm"
            record = await app._tool_executions.runtime.info(thread.thread_id, execution_id)
            assert request.run_id == record.run_id
            assert await app.active_root_operation(thread.thread_id) is None
            await app.respond_mcp_input(
                thread.thread_id, request.request_id, McpInputResponse(action="accept", content={"name": "Ada"})
            )
            await received.wait()
            while (active := await app.active_root_operation(thread.thread_id)) is not None:
                await app.wait_root_operation(active.receipt.receipt_id)
        assert stage == 4 and "Ada" in str(values)
        assert (await app._tool_executions.runtime.info(thread.thread_id, execution_id)).delivery_acknowledged


@pytest.mark.parametrize("awaiting_input", (False, True), ids=("working", "input-required"))
async def test_local_app_recovers_saved_mcp_task_without_replaying_tool(tmp_path: Path, awaiting_input: bool):
    from datetime import UTC, datetime, timedelta

    from a13n_harness import StoredToolExecution, ToolExecutionRecord
    from a13n_harness.mcp_inputs import McpTaskInputRequest
    from a13n_harness.mcp_task_state import McpTaskExecutionState
    from a13n_harness.mcp_tasks import TASKS_EXTENSION_ID, task_server_id
    from a13n_harness_ui.composition.resolver import ThreadCompositionSelection
    from a13n_harness_ui.storage.objects import ObjectKind
    from a13n_harness_ui.storage.runtime import open_local_store
    from a13n_harness_ui.storage.tool_executions import execution_composition
    from fastmcp import FastMCP
    from fastmcp.server.extensions import MethodBinding, ServerExtension
    from mcp.types import RequestParams
    from pydantic import BaseModel, Field, JsonValue

    from .test_tool_search_integration import _http_mcp

    calls = []
    expected_answer = {"name": {"action": "accept", "content": {"name": "Ada"}}}
    created = datetime.now(UTC)

    class TaskParams(RequestParams):
        task_id: str = Field(alias="taskId")

    class UpdateParams(TaskParams):
        input_responses: dict[str, JsonValue] = Field(alias="inputResponses")

    class Result(BaseModel):
        resultType: str = "complete"
        taskId: str = "task-original"
        status: str = "completed"
        createdAt: str = created.isoformat()
        ttlMs: int = 60000
        result: dict[str, JsonValue] = {"content": [{"type": "text", "text": "original outcome"}]}

    async def get_task(context, params):
        assert params.task_id == context.request.headers["mcp-name"] == "task-original"
        calls.append("get")
        return Result()

    async def update_task(context, params):
        assert params.task_id == context.request.headers["mcp-name"] == "task-original"
        assert params.input_responses == expected_answer
        calls.append("update")
        return {}

    class Tasks(ServerExtension):
        identifier = TASKS_EXTENSION_ID

        def methods(self):
            return (
                MethodBinding("tasks/get", TaskParams, get_task, frozenset({"2026-07-28"})),
                MethodBinding("tasks/update", UpdateParams, update_task, frozenset({"2026-07-28"})),
            )

    server = FastMCP("Task recovery fixture")
    server.add_extension(Tasks())

    @server.tool
    async def original():
        pytest.fail("Recovering an existing remote handle must not call the tool again")

    root = input_configuration(tmp_path, retained=False)
    settings = _settings(tmp_path / "state").model_copy(update={"pricing_auto_update": False})
    async with _http_mcp(server) as url:
        resource = tmp_path / "mcp" / "input.json"
        document = json.loads(resource.read_text())
        document["transport"] = {"url": url}
        resource.write_text(json.dumps(document))
        async with open_harness_ui_app(settings, configuration_path=root, share_computer=False) as first:
            thread_id = (await first.create_thread()).thread_id
            thread = await first._store.threads.get(thread_id)
            assert thread is not None
            owners = first._mcp_app_owners
            source = await owners.configurations.current()
            assert source is not None
            composition = owners.resolver.resolve_run(source, ThreadCompositionSelection.from_thread(thread))
            (recipe,) = composition.root.mcp_servers
            captured = await first._store.objects.publish_model(
                object_kind=ObjectKind.run_composition, value=composition
            )
        assert calls == []

        record = ToolExecutionRecord(
            execution_id="exec-original",
            thread_id=thread_id,
            run_id="run-original",
            tool_call_id="call-original",
            tool_name="original",
            status="running",
            foreground_released=True,
        )
        state = McpTaskExecutionState(
            connection_id=recipe.server_id,
            server_id=task_server_id(recipe.binding_key()),
            mcp_task_id="task-original",
            tool_name="original",
            status="input_required" if awaiting_input else "working",
            expires_at=created + timedelta(minutes=1),
            next_poll_at=created,
            input_required={
                "name": McpTaskInputRequest(
                    mode="form", message="Name?", schema={"type": "object", "properties": {"name": {"type": "string"}}}
                )
            }
            if awaiting_input
            else None,
        )
        # Publish the same durable state a previous owner would leave; no Run or model call is needed.
        async with open_local_store(settings.storage) as store:
            with execution_composition(captured.ref):
                await store.tool_executions.save(StoredToolExecution(record, mcp_task=state))

        async with open_harness_ui_app(
            settings, configuration_path=root, share_computer=False, mcp_input_enabled=True
        ) as resumed:
            if awaiting_input:
                request = await pending(resumed, thread_id)
                assert (request.run_id, request.tool_call_id) == (record.run_id, record.tool_call_id)
                assert calls == []
                await resumed.respond_mcp_input(
                    thread_id, request.request_id, McpInputResponse(action="accept", content={"name": "Ada"})
                )
            async with asyncio.timeout(10):
                await resumed._tool_executions.runtime.join()
            saved = await resumed._store.tool_executions.get(thread_id, record.execution_id)
            assert saved is not None and saved.record.status == "succeeded", saved
            assert saved.result == "original outcome"
        assert calls == (["update", "get"] if awaiting_input else ["get"])
