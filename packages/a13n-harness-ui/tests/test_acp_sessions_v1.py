"""Inbound ACP v1 setup, lifecycle, and per-turn input boundaries."""

from __future__ import annotations

import asyncio
from base64 import b64encode
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from a13n_harness_ui.acp_inspect import AcpInspection
from a13n_harness_ui.acp_prompt import composer_parts
from a13n_harness_ui.acp_server import AcpAgent
from a13n_harness_ui.acp_tools import AcpTool
from a13n_harness_ui.app import HarnessUiApp, open_harness_ui_app
from a13n_harness_ui.settings_loader import load_harness_ui_settings
from a13n_harness_ui.surfaces import ThreadConfigurationMutationInput, ThreadConfigurationPatch
from acp import RequestError, schema
from pydantic_ai import BinaryContent
from pydantic_ai.models.function import FunctionModel

from .acp_test_support import PROFILE, _in_process_agent
from .test_interactive import _seed

pytestmark = pytest.mark.usefixtures("migrated_databases")


async def _call(rpc, method, *, error=None, **params):
    await rpc.send(method, id=42, **params)
    response, _ = await rpc.response(42)
    if error is not None:
        assert response.get("error", {}).get("code") == error, response
        return None
    assert "result" in response, response
    return response["result"]


def _options(result):
    return {item["id"]: item["currentValue"] for item in result["configOptions"]}


@pytest.mark.anyio
async def test_capabilities_options_and_auth_are_read_only(tmp_path, monkeypatch):
    path = await _seed(tmp_path, monkeypatch)
    other = tmp_path / "other"
    other.mkdir()
    for method in ("ensure_cwd_project", "create_thread", "reload_configuration"):
        monkeypatch.setattr(HarnessUiApp, method, AsyncMock(side_effect=AssertionError(method)))
    async with _in_process_agent(path, tmp_path, monkeypatch, initialize=False) as rpc:
        response = await _call(rpc, "initialize", protocolVersion=1)
        assert response["protocolVersion"] == 1
        capabilities = response["agentCapabilities"]
        assert capabilities["auth"]["status"] == {}
        assert capabilities["loadSession"]
        assert capabilities["promptCapabilities"] == {"image": True, "audio": True, "embeddedContext": True}
        assert capabilities["mcpCapabilities"]["http"] and capabilities["mcpCapabilities"]["sse"]
        assert not capabilities["mcpCapabilities"].get("acp")
        assert capabilities["sessionCapabilities"]["systemPrompt"] == {}
        assert {
            "close",
            "archive",
            "delete",
            "additionalDirectories",
            "options",
            "fork",
            "status",
            "title",
            "resume",
            "list",
        } <= capabilities["sessionCapabilities"].keys()
        assert await _call(rpc, "auth/status") == {"state": "authenticated"}
        from a13n_harness_ui.model_accounts.models import Availability

        projection = AsyncMock(return_value=SimpleNamespace(availability=Availability.ABSENT, usable=False))
        monkeypatch.setattr(HarnessUiApp, "inspect_subscription_account", projection)
        assert await _call(rpc, "auth/status") == {"state": "unauthenticated"}
        assert projection.await_args.kwargs == {"enabled_only": True}
        projection.side_effect = OSError("unavailable private details")
        assert await _call(rpc, "auth/status") == {"state": "unknown"}
        result = await _call(rpc, "session/options", cwd=str(other))
        assert _options(result)["model"] == "default"
        categories = {option["id"]: option.get("category") for option in result["configOptions"]}
        assert categories["fast"] == "speed"
        for extra in ([str(other)], ["relative"], [str(tmp_path / "missing")]):
            await _call(rpc, "session/options", cwd=str(other), additionalDirectories=extra, error=-32602)
        assert (await _call(rpc, "session/list"))["sessions"] == []


@pytest.mark.anyio
async def test_saved_lifecycle_roots_fork_and_ordered_options(tmp_path, monkeypatch):
    path = await _seed(tmp_path, monkeypatch)
    cwd = str(tmp_path)
    other, third = tmp_path / "other", tmp_path / "third"
    other.mkdir()
    third.mkdir()
    model = path.parent / "models/codex.yaml"
    (model.parent / "other.yaml").write_text(
        model.read_text(encoding="utf-8").replace("model-codex", "model-other").replace("gpt-5.6-sol", "gpt-5.6-luna"),
        encoding="utf-8",
    )
    setup = {"cwd": cwd, "mcpServers": []}
    option = {"configId": "thought_level", "value": "low"}
    model_option = {"configId": "model", "value": "model-other"}
    async with _in_process_agent(path, tmp_path, monkeypatch) as rpc:
        for invalid in ([option, option], [{"configId": " ", "value": "off"}]):
            await _call(rpc, "session/new", **setup, configOptions=invalid, error=-32602)
        assert not (await _call(rpc, "session/list"))["sessions"]
        new = await _call(
            rpc, "session/new", **setup, additionalDirectories=[str(other)], configOptions=[option, model_option]
        )
        assert _options(new)["thought_level"] == "default"
        assert _options(new)["model"] == "model-other"
        sid = new["sessionId"]
        target = {"sessionId": sid}
        assert (await _call(rpc, "session/status", **target))["status"] == "open"
        assert _options(await _call(rpc, "session/options", cwd=cwd, **target))["model"] == "default"
        await _call(rpc, "session/set_config_option", **target, configId="fast", value="nonsense", error=-32602)
        await _call(rpc, "session/set_title", **target, title="  ", error=-32602)
        assert await _call(rpc, "session/set_title", **target, title="  saved title  ") == {"title": "saved title"}
        for method, extras in [("load", [str(third), str(other)]), ("resume", [])]:
            result = await _call(
                rpc,
                f"session/{method}",
                **target,
                **setup,
                **({"additionalDirectories": extras} if extras else {}),
                configOptions=[
                    model_option,
                    option,
                    {"configId": "fast", "value": "nonsense"},
                    {"configId": "unknown", "value": "value"},
                    {"configId": "reasoning_mode", "type": "boolean", "value": True},
                ],
            )
            assert _options(result)["thought_level"] == "low"
            assert _options(result)["fast"] != "nonsense"
            (listed,) = (await _call(rpc, "session/list"))["sessions"]
            assert listed["additionalDirectories"] == extras and listed["archived"] is False
            assert listed["title"] == "saved title"
            response = await _call(rpc, "session/prompt", **target, prompt=[{"type": "text", "text": "model check"}])
            assert response["_meta"][PROFILE]["finalOutput"] == "gpt-5.6-luna low"
            config = (await _call(rpc, "_a13n/inspect", **target, sections=["config"]))["config"]
            assert config["next_run"]["configuration"]["local_roots"] == [cwd, str(other)]
            assert config["session_environment"]["local_roots"] == config["captured"]["project_roots"] == [cwd, *extras]
        await _call(rpc, "session/close", **target)
        assert (await _call(rpc, "session/status", **target))["status"] == "saved"
        await _call(rpc, "session/prompt", **target, prompt=[{"type": "text", "text": "no"}], error=-32002)
        for cursor in ("", "start"):
            await _call(rpc, "session/fork", **setup, **target, cursorId=cursor, error=-32602)
        await _call(rpc, "session/fork", cwd=str(other), mcpServers=[], **target, error=-32602)
        await rpc.send(
            "session/fork", id=28, **setup, **target, additionalDirectories=[str(third)], configOptions=[option]
        )
        reply, frames = await rpc.response(28)
        assert "result" in reply, reply
        fork = reply["result"]["sessionId"]
        assert fork != sid and not frames and _options(reply["result"])["thought_level"] == "low"
        info = [await rpc.receive(), await rpc.receive()]
        assert all(frame["params"]["sessionId"] == fork for frame in info)
        assert info[1]["params"]["update"]["sessionUpdate"] == "session_info_update"
        fork_config = (await _call(rpc, "_a13n/inspect", sessionId=fork, sections=["config"]))["config"]
        assert fork_config["capture_source"] == "none" and fork_config["captured"] is None
        assert fork_config["next_run"]["configuration"]["local_roots"] == [cwd, str(third)]
        assert (await _call(rpc, "session/prompt", sessionId=fork, prompt=[{"type": "text", "text": "again"}]))[
            "stopReason"
        ] == "end_turn"
        await _call(rpc, "session/close", sessionId=fork)
        for _ in range(2):
            await _call(rpc, "session/archive", **target)
        await _call(rpc, "session/load", **setup, **target, error=-32602)
        assert (await _call(rpc, "session/status", **target))["status"] == "saved"
        assert [s["sessionId"] for s in (await _call(rpc, "session/list"))["sessions"]] == [fork]
        assert [s["sessionId"] for s in (await _call(rpc, "session/list", archived="only"))["sessions"]] == [sid]
        listed = (await _call(rpc, "session/list", archived="include"))["sessions"]
        assert {s["sessionId"]: (s["archived"], s["additionalDirectories"]) for s in listed} == {
            sid: (True, [str(other)]),
            fork: (False, [str(third)]),
        }
        for _ in range(2):
            await _call(rpc, "session/unarchive", **target)
        for _ in range(2):
            await _call(rpc, "session/delete", **target)
        await _call(rpc, "session/close", **target)
        await _call(rpc, "session/status", **target, error=-32002)


@pytest.mark.anyio
async def test_multimodal_input_identity_and_ephemeral_system_prompt(tmp_path, monkeypatch):
    requests = []

    async def stream(messages, info):
        requests.append((messages, info.model_request_parameters.instruction_parts))
        yield "done"

    path = await _seed(tmp_path, monkeypatch)
    setup = {"cwd": str(tmp_path), "mcpServers": []}
    system = {"mode": "append", "content": [{"type": "text", "text": "ephemeral-one"}, {"type": "text", "text": "two"}]}
    from io import BytesIO

    from PIL import Image

    image = BytesIO()
    Image.new("RGB", (2, 2)).save(image, "PNG")
    prompt = [
        {"type": "text", "text": "look"},
        {"type": "image", "mimeType": "image/png", "data": b64encode(image.getvalue()).decode()},
        {"type": "audio", "mimeType": "audio/webm", "data": "YXVkaW8="},
        {"type": "resource", "resource": {"uri": "file:///not-read", "text": "supplied text"}},
        {
            "type": "resource",
            "resource": {"uri": "memory:foo", "mimeType": "application/octet-stream", "blob": "YmxvYg=="},
        },
        {"type": "resource_link", "uri": "file:///not-fetched", "name": "link"},
    ]
    async with _in_process_agent(
        path, tmp_path, monkeypatch, model_factory=lambda *args, **kwargs: FunctionModel(stream_function=stream)
    ) as rpc:
        for invalid in (
            {**system, "mode": "override"},
            {"mode": "append", "content": []},
            {"mode": "append", "content": [prompt[1]]},
            {"mode": "append", "content": [{"type": "text", "text": " "}]},
        ):
            await _call(rpc, "session/new", **setup, systemPrompt=invalid, error=-32602)
        new = await _call(rpc, "session/new", **setup, systemPrompt=system)
        target = {"sessionId": new["sessionId"]}
        ids = [f"id{i}" for i in range(len(prompt))]
        await rpc.send("session/prompt", id=7, **target, prompt=prompt, _meta={PROFILE: {"inputIds": ids}})
        reply, frames = await rpc.response(7)
        assert reply.get("result", {}).get("stopReason") == "end_turn", reply
        assert [f["params"]["inputId"] for f in frames if f.get("method") == "_a13n/input_accepted"] == ids
        messages, instructions = requests[-1]
        assert instructions[-1].content == "ephemeral-one\ntwo" and len(instructions) > 1
        assert "ephemeral-one" not in str(messages)
        content = [
            item
            for msg in messages
            for part in msg.parts
            if part.part_kind == "user-prompt" and isinstance(part.content, list)
            for item in part.content
        ]
        assert any(isinstance(item, BinaryContent) and item.media_type == "image/png" for item in content)
        assert "file:///not-read\nsupplied text" in str(content).replace("\\n", "\n")
        assert "file:///not-fetched" in str(content) and "content.weba" in str(content)
        assert next((tmp_path / "data").rglob("content.weba")).read_bytes() == b"audio"
        await _call(rpc, "session/resume", **target, **setup)
        await _call(rpc, "session/prompt", **target, prompt=[prompt[0]])
        assert "ephemeral-one" not in str(requests[-1])


def test_prompt_rejects_malformed_media_and_limits_before_staging(monkeypatch):
    from a13n_harness_ui import acp_prompt

    monkeypatch.setattr(acp_prompt, "MAX_ATTACHMENT_BYTES", 3)
    monkeypatch.setattr(acp_prompt, "MAX_INPUT_BYTES", 5)
    image = schema.ImageContentBlock(data="YWJj", mime_type="image/png")
    for parts in (
        [image.model_copy(update={"data": "a?=="})],
        [image.model_copy(update={"mime_type": "audio/webm"})],
        [image.model_copy(update={"data": "YWJjZA=="})],
        [image, image],
        [schema.AudioContentBlock(data="YQ==", mime_type="audio/webm")] * 9,
    ):
        with pytest.raises(RequestError) as error:
            composer_parts(parts)
        assert error.value.code == -32602


def test_tool_paths_require_absolute_paths_inside_the_observed_alias_root(tmp_path):
    first, second = tmp_path / "one", tmp_path / "two"
    first.mkdir()
    second.mkdir()
    tool = AcpTool("edit", "edit", {"one": first, "two": second})
    change = (second / "change.py").as_posix()
    for alias, path in (("two", "change.py"), ("one", change), ("device", change), (None, change)):
        tool.add_location(alias, path)
        tool.applied_edit({"alias": alias, "file_path": path, "before": "a", "after": "b"})
        assert not tool.locations and tool.diff is None

    tool.add_location("one", (first / "local.py").as_posix())
    tool.applied_edit({"alias": "two", "file_path": change, "before": "a", "after": "b"})
    assert [location.path for location in tool.locations] == [str(first / "local.py"), str(second / "change.py")]
    assert tool.diff.path == str(second / "change.py")
    assert (tool.diff.old_text, tool.diff.new_text) == ("a", "b")


@pytest.mark.anyio
@pytest.mark.parametrize(
    ("method", "phase"), [("close", "admitted"), ("archive", "admitted"), ("close", "slash"), ("archive", "preparing")]
)
async def test_close_and_archive_join_the_turn_and_block_new_admission(tmp_path, monkeypatch, method, phase):
    from contextlib import asynccontextmanager

    from .acp_test_support import codex

    entered, stopping, release = asyncio.Event(), asyncio.Event(), asyncio.Event()
    path = await _seed(tmp_path, monkeypatch)
    source = await load_harness_ui_settings(path, data_root=tmp_path / "data")

    async def stream(messages, info):
        entered.set()
        yield "waiting"
        await asyncio.Event().wait()

    monkeypatch.setattr(codex, "SubscriptionCodexModel", lambda *args, **kwargs: FunctionModel(stream_function=stream))
    async with open_harness_ui_app(source.settings, configuration_path=source.path) as app, asyncio.timeout(20):
        agent = AcpAgent(app)
        agent.on_connect(AsyncMock())
        await agent.initialize(1)
        sid = (await agent.new_session(str(tmp_path))).session_id
        original = agent.cancel

        async def cancel(session_id):
            await original(session_id)
            stopping.set()
            await release.wait()

        monkeypatch.setattr(agent, "cancel", cancel)
        if phase == "slash":

            async def command(*args):
                entered.set()
                await release.wait()
                return {}, "local"

            monkeypatch.setattr(AcpInspection, "command", command)
        elif phase == "preparing":
            watch = app.watch_thread

            @asynccontextmanager
            async def pause(**kwargs):
                entered.set()
                await release.wait()
                async with watch(**kwargs) as subscription:
                    yield subscription

            monkeypatch.setattr(app, "watch_thread", pause)
        text = "/status" if phase == "slash" else "wait here"
        task = asyncio.create_task(agent.prompt(sid, [schema.TextContentBlock(text=text)]))
        await entered.wait()
        assert (await agent.set_session_title(sid, "during turn")).title == "during turn"
        with pytest.raises(RequestError) as error:
            await agent.delete_session(sid)
        assert error.value.code == -32600
        close = agent.close_session if method == "close" else agent.archive_session
        closing = asyncio.create_task(close(sid))
        try:
            await stopping.wait()
            assert not closing.done()
            with pytest.raises(RequestError) as error:
                await agent.resume_session(sid, str(tmp_path))
            assert error.value.code == -32600
        finally:
            release.set()
        await closing
        assert task.done() and (await task).stop_reason == "cancelled"
        assert await app.active_root_operation(sid) is None
        assert (await agent.session_status(sid)).status == "saved"
        assert (await app.get_thread(sid)).thread.archived == (method == "archive")
        await agent.publish_session_setup(sid)
        assert sid not in agent.sessions


@pytest.mark.anyio
async def test_http_host_bridge_with_bearer_and_unattended_default(tmp_path, monkeypatch):
    from a13n_harness.acp import AcpHostToolBridge, AcpRunBinding, AcpSessionRuntime, AcpSessionSetup
    from a13n_harness.acp.transport import StreamChannel
    from pydantic_ai import FunctionToolset, RunContext
    from pydantic_ai.messages import ToolReturnPart
    from pydantic_ai.models.function import DeltaToolCall
    from pydantic_ai.models.test import TestModel
    from pydantic_ai.usage import RunUsage

    calls = []
    tools = FunctionToolset()

    @tools.tool_plain
    async def identify() -> str:
        calls.append("called")
        return "real bridge result"

    bridge = AcpHostToolBridge([], toolsets=[tools])
    context = RunContext(
        deps=SimpleNamespace(run_id="run-owner", thread_id="thread-owner"), model=TestModel(), usage=RunUsage()
    )

    async def stream(messages, info):
        if any(
            isinstance(part, ToolReturnPart) and "real bridge result" in str(part.content)
            for message in messages
            for part in message.parts
        ):
            yield "result received"
            return
        name = next(tool.name for tool in info.function_tools if tool.name.endswith("_identify"))
        yield {0: DeltaToolCall(name=name, json_args="{}")}

    path = await _seed(tmp_path, monkeypatch)
    async with (
        asyncio.timeout(30),
        _in_process_agent(
            path,
            tmp_path,
            monkeypatch,
            unattended=True,
            initialize=False,
            model_factory=lambda *args, **kwargs: FunctionModel(stream_function=stream),
        ) as rpc,
        AcpSessionRuntime.open(StreamChannel(rpc.reader, rpc.writer), host_tools=bridge, same_network=True) as runtime,
        bridge.prepare(context) as scope,
    ):
        assert runtime.capabilities.mcp_capabilities.http
        await runtime.open_session(AcpSessionSetup(str(tmp_path)), discovery=scope)
        assert not calls
        updates = []
        result = await runtime.prompt(
            [schema.TextContentBlock(text="identify")],
            binding=AcpRunBinding(host_tools=scope, on_update=updates.append),
        )
        assert result.stop_reason == "end_turn"
        assert calls == ["called"]
        assert any(
            isinstance(update, schema.AgentMessageChunk) and update.content.text == "result received"
            for update in updates
        )


def test_session_mcp_url_and_header_validation(tmp_path):
    from a13n_harness_ui.session_mcp import select_session_mcp

    header = schema.HttpHeader(name="Authorization", value="Bearer transient-token")

    def select(url, headers):
        return select_session_mcp(
            tmp_path, [schema.SseMcpServer(name="test", url=url, headers=headers)], None, unattended=True
        )

    for url in ("https://example.com/sse", "http://localhost:1000/sse", "http://[::1]/sse"):
        (entry,), meta = select(url, [header])
        assert entry.transport == "sse" and meta is None and "transient-token" not in repr(entry)
    for url in (
        "http://example.com",
        "http://localhost.invalid",
        "https://user:password@example.com/",
        "https://example.com/?token=secret",
        "http://[broken",
    ):
        with pytest.raises(RequestError) as error:
            select(url, [header])
        assert error.value.code == -32602
    for bad in (
        schema.HttpHeader(name="authorization", value="other"),
        schema.HttpHeader(name="not valid", value="x"),
        schema.HttpHeader(name="X-Tag", value="x\r\ny"),
    ):
        with pytest.raises(RequestError) as error:
            select("https://example.com", [header, bad])
        assert error.value.code == -32602 and "transient-token" not in str(error.value)


def test_empty_unattended_mcp_allowlist_requires_profile_version(tmp_path):
    from a13n_harness_ui.session_mcp import select_session_mcp

    with pytest.raises(RequestError) as error:
        select_session_mcp(tmp_path, [], {"unattendedSafeMcpServers": []}, unattended=True)
    assert error.value.code == -32602


def test_unavailable_thinking_selection_falls_back_to_an_offered_choice():
    from a13n_harness_ui.acp_options import ModelOptions
    from a13n_harness_ui.model_controls import ModelControlSelection
    from a13n_harness_ui.surfaces import RunModelOverrides

    model = SimpleNamespace(route="openai-responses:gpt-5.6-sol", name="Native", settings={})
    source = SimpleNamespace(models={"native": model})
    selection = ModelOptions(source, "native", ModelControlSelection(thinking=True))
    for override in (RunModelOverrides(), RunModelOverrides(thinking="max")):
        effort = next(option for option in selection.render(override) if option.id == "thought_level")
        assert effort.current_value == "default"
        assert effort.current_value in {option.value for option in effort.options}


def test_model_options_include_sticky_controls_and_model_specific_categories():
    from a13n_harness_ui.acp_options import ModelOptions
    from a13n_harness_ui.model_controls import ModelControlSelection
    from a13n_harness_ui.surfaces import RunModelOverrides

    source = SimpleNamespace(
        models={
            "native": SimpleNamespace(route="openai-responses:gpt-5.6-sol", name="Native", settings={}),
            "other": SimpleNamespace(route="openai-codex:gpt-5.6-sol", name="Other", settings={"thinking": "high"}),
        }
    )
    options = ModelOptions(source, "native", ModelControlSelection(fast=True, reasoning_mode="pro", thinking="low"))
    rendered = {item.id: item for item in options.render()}
    assert rendered["fast"].current_value == "on"
    assert rendered["thought_level"].current_value == "low"
    assert rendered["reasoning_mode"].category == "model_config"
    assert rendered["reasoning_mode"].current_value == "pro"
    alternate = {item.id: item for item in options.render(RunModelOverrides(model_id="other"))}
    assert "reasoning_mode" not in alternate and alternate["thought_level"].current_value == "default"


@pytest.mark.anyio
async def test_setup_publishes_title_changed_while_sending_commands(tmp_path, monkeypatch):
    path = await _seed(tmp_path, monkeypatch)
    source = await load_harness_ui_settings(path, data_root=tmp_path / "data")
    entered, release = asyncio.Event(), asyncio.Event()
    updates = []

    async def send(session_id, update):
        updates.append(update)
        if isinstance(update, schema.AvailableCommandsUpdate):
            entered.set()
            await release.wait()

    async with open_harness_ui_app(source.settings, configuration_path=source.path) as app, asyncio.timeout(15):
        agent = AcpAgent(app)
        agent.on_connect(AsyncMock(session_update=send))
        await agent.initialize(1)
        sid = (await agent.new_session(str(tmp_path))).session_id
        setup = asyncio.create_task(agent.publish_session_setup(sid))
        try:
            await entered.wait()
            await agent.set_session_title(sid, "new title")
        finally:
            release.set()
        await setup
        await agent._refresh_session(sid)
        assert [item.title for item in updates if isinstance(item, schema.SessionInfoUpdate)] == ["new title"]


@pytest.mark.anyio
async def test_summary_before_setup_refreshes_changed_model_options(tmp_path, monkeypatch):
    path = await _seed(tmp_path, monkeypatch)
    source = await load_harness_ui_settings(path, data_root=tmp_path / "data")
    async with open_harness_ui_app(source.settings, configuration_path=source.path) as app:
        agent = AcpAgent(app)
        client = AsyncMock()
        agent.on_connect(client)
        await agent.initialize(1)
        sid = (await agent.new_session(str(tmp_path))).session_id
        model = path.parent / "models/codex.yaml"
        (model.parent / "other.yaml").write_text(
            model.read_text(encoding="utf-8").replace("model-codex", "model-other"), encoding="utf-8"
        )
        await app.reload_configuration()
        await agent._refresh_session(sid)
        client.session_update.assert_not_awaited()
        await agent.publish_session_setup(sid)
        updates = [call.args[1] for call in client.session_update.await_args_list]
        assert [item.session_update for item in updates] == [
            "available_commands_update",
            "session_info_update",
            "config_option_update",
        ]
        models = next(item for item in updates[-1].config_options if item.id == "model")
        assert "model-other" in {choice.value for choice in models.options}


@pytest.mark.anyio
async def test_failed_load_keeps_previous_session_and_late_refresh_cannot_reopen(tmp_path, monkeypatch):
    path = await _seed(tmp_path, monkeypatch)
    source = await load_harness_ui_settings(path, data_root=tmp_path / "data")
    other = tmp_path / "other"
    other.mkdir()
    async with open_harness_ui_app(source.settings, configuration_path=source.path) as app, asyncio.timeout(15):
        agent = AcpAgent(app)
        client = AsyncMock()
        agent.on_connect(client)
        await agent.initialize(1)
        sid = (await agent.new_session(str(tmp_path), additional_directories=[str(other)])).session_id
        await agent.publish_session_setup(sid)
        await agent.set_config_option(sid, "thought_level", "low")
        monkeypatch.setattr(agent, "_replay_history", AsyncMock(side_effect=ConnectionError("replay failed")))
        with pytest.raises(ConnectionError):
            await agent.load_session(sid, str(tmp_path))
        assert {opt.id: opt.current_value for opt in agent.sessions[sid].options}["thought_level"] == "low"
        assert (await agent.list_sessions()).sessions[0].additional_directories == [str(other)]
        entered, release = asyncio.Event(), asyncio.Event()
        original = agent._session_snapshot

        async def delayed(session_id):
            data = await original(session_id)
            entered.set()
            await release.wait()
            return data

        monkeypatch.setattr(agent, "_session_snapshot", delayed)
        await agent.set_session_title(sid, "late title")
        client.reset_mock()
        refresh = asyncio.create_task(agent._refresh_session(sid))
        await entered.wait()
        await agent.close_session(sid)
        release.set()
        await refresh
        client.session_update.assert_not_awaited()
        assert (await agent.session_status(sid)).status == "saved"


@pytest.mark.parametrize(
    ("root", "nested", "file"),
    [
        ("/work", "/work/config", "/work/config/a"),
        ("C:/Work", "C:/Work/config", r"c:\work\CONFIG\a"),
        ("//server/share/Work", "//server/share/Work/config", r"\\Server\share\work\config\a"),
    ],
)
def test_acp_peer_requires_native_absolute_paths_and_checks_the_deepest_mount(root, nested, file):
    from a13n_harness.environment.models import (
        ENVIRONMENT_ACTION_DISPATCH,
        FILE_EXECUTION_ACTIONS,
        FILE_READ_ACTIONS,
        EnvironmentDescriptor,
        EnvironmentPermissionSet,
    )
    from a13n_harness.environment.mounts import EnvironmentMountInfo, EnvironmentSnapshot
    from a13n_harness_ui.environment_paths import AcpLocalPaths

    def mount(name, directory, actions):
        permissions = EnvironmentPermissionSet(operations=actions)
        descriptor = EnvironmentDescriptor(
            generation="one",
            permissions=permissions,
            operation_families=frozenset(ENVIRONMENT_ACTION_DISPATCH[action].family for action in actions),
            working_directory=directory,
            path_style="posix" if root == "/work" else "windows",
        )
        return EnvironmentMountInfo(
            name=name,
            provider_type="direct_local",
            descriptor=descriptor,
            permission_ceiling=permissions,
            default_working_directory=directory,
        )

    paths = AcpLocalPaths(
        EnvironmentSnapshot(
            mounts=(mount("main", root, FILE_EXECUTION_ACTIONS), mount("configuration", nested, FILE_READ_ACTIONS)),
            default_mount="main",
        )
    )
    assert paths(None, "terminal").path == root
    assert paths(file, "read").alias == "configuration"
    assert paths(root + "/config-other", "write").alias == "main"
    for operation in ("write", "terminal"):
        with pytest.raises(ValueError, match="permit"):
            paths(file, operation)
    for invalid in ("a", root + "-other/a", root + "/config/../a"):
        with pytest.raises(ValueError, match="absolute path"):
            paths(invalid, "read")


def test_acp_grep_location_requires_a_registered_local_alias(tmp_path):
    results = {"matches": {"a:3": {"file_path": str(tmp_path / "a"), "line_number": 3}}}
    for alias in (None, "build", "primary"):
        tool = AcpTool("one", "grep", {"primary": tmp_path}, tool_id="filesystem.grep")
        tool.finish({"alias": alias, **results}, outcome="success")
        assert [location.line for location in tool.locations] == ([3] if alias == "primary" else [])


@pytest.mark.anyio
async def test_setup_defaults_override_saved_model_and_effort_without_rewriting_thread(tmp_path, monkeypatch):
    path = await _seed(tmp_path, monkeypatch)
    model = path.parent / "models/codex.yaml"
    (model.parent / "other.yaml").write_text(
        model.read_text(encoding="utf-8").replace("model-codex", "model-other").replace("gpt-5.6-sol", "gpt-5.6-luna"),
        encoding="utf-8",
    )
    setup = {"cwd": str(tmp_path), "mcpServers": []}
    async with _in_process_agent(path, tmp_path, monkeypatch) as rpc:
        session = (await _call(rpc, "session/new", **setup))["sessionId"]
        target = {"sessionId": session}
        for key, value in (("model", "model-other"), ("thought_level", "low")):
            await _call(rpc, "session/set_config_option", **target, configId=key, value=value)
        for method, reset, expected in (
            ("load", ["thought_level"], ("model-other", "default", "gpt-5.6-luna high")),
            ("resume", ["model", "thought_level"], ("default", "default", "gpt-5.6-sol high")),
            ("resume", [], ("model-other", "low", "gpt-5.6-luna low")),
        ):
            result = await _call(
                rpc,
                f"session/{method}",
                **setup,
                **target,
                configOptions=[{"configId": key, "value": "default"} for key in reset],
            )
            options = await _call(rpc, "session/options", cwd=setup["cwd"], **target)
            assert _options(result) == _options(options)
            assert (_options(result)["model"], _options(result)["thought_level"]) == expected[:2]
            reply = await _call(rpc, "session/prompt", **target, prompt=[{"type": "text", "text": "model check"}])
            assert reply["_meta"][PROFILE]["finalOutput"] == expected[2]


def _configure_peer(path, peer_id="acp-peer"):
    directory = path.parent / "acp_agents"
    directory.mkdir(exist_ok=True)
    (directory / f"{peer_id}.yaml").write_text(
        f'schema_version: "1"\nkind: acp_agent\nid: {peer_id}\nname: {peer_id}\ncommand: unused-for-this-test\n',
        encoding="utf-8",
    )


@pytest.mark.anyio
async def test_session_options_omit_stale_peer_catalog_after_thread_agent_changes(tmp_path, monkeypatch):
    from a13n_harness_ui.acp_sessions import AcpOption

    path = await _seed(tmp_path, monkeypatch)
    _configure_peer(path)
    _configure_peer(path, "acp-other")
    source = await load_harness_ui_settings(path, data_root=tmp_path / "data")
    catalog = (AcpOption(id="first-only", name="First Peer Only", value=True),)
    async with open_harness_ui_app(source.settings, configuration_path=source.path) as app:
        monkeypatch.setattr(app, "prepare_inbound_acp", AsyncMock(return_value=catalog))
        agent = AcpAgent(app)
        agent.on_connect(AsyncMock())
        await agent.initialize(1)
        setup = await agent.new_session(
            str(tmp_path), config_options=[schema.InitialSessionConfigOption2(config_id="agent", value="acp-peer")]
        )
        assert any(option.id == "first-only" for option in setup.config_options or [])
        sid = setup.session_id
        version = (await app.get_thread(sid)).thread.configuration.version
        await app.patch_thread_configuration(
            thread_id=sid,
            mutation=ThreadConfigurationMutationInput(
                expected_version=version, patch=ThreadConfigurationPatch(agent_id="acp-other")
            ),
        )
        assert agent.sessions[sid].peer == catalog
        options = await agent.session_options(str(tmp_path), session_id=sid)
        values = {option.id: option.current_value for option in options.config_options}
        assert values["agent"] == "acp-other" and "first-only" not in values
        assert options.field_meta == {PROFILE: {"peerOptionsKnown": False}}


@pytest.mark.anyio
async def test_failed_peer_replay_does_not_prepare_or_change_resident_configuration(tmp_path, monkeypatch):
    from a13n_harness_ui.acp_sessions import AcpOption, AcpOptionValue

    path = await _seed(tmp_path, monkeypatch)
    _configure_peer(path)
    source = await load_harness_ui_settings(path, data_root=tmp_path / "data")
    other = tmp_path / "other"
    other.mkdir()
    catalog = (
        AcpOption(
            id="model",
            name="Model",
            value="original",
            choices=(AcpOptionValue(value="original", name="Original"), AcpOptionValue(value="other", name="Other")),
        ),
    )
    async with open_harness_ui_app(source.settings, configuration_path=source.path) as app:
        prepare = AsyncMock(return_value=catalog)
        monkeypatch.setattr(app, "prepare_inbound_acp", prepare)
        agent = AcpAgent(app)
        agent.on_connect(AsyncMock())
        await agent.initialize(1)
        sid = (
            await agent.new_session(
                str(tmp_path), config_options=[schema.InitialSessionConfigOption2(config_id="agent", value="acp-peer")]
            )
        ).session_id
        resident = agent.sessions[sid]
        assert resident.peer == catalog
        prepare.reset_mock()
        monkeypatch.setattr(agent, "_replay_history", AsyncMock(side_effect=ConnectionError("replay failed")))
        with pytest.raises(ConnectionError, match="replay failed"):
            await agent.load_session(
                sid,
                str(tmp_path),
                additional_directories=[str(other)],
                config_options=[schema.InitialSessionConfigOption2(config_id="model", value="other")],
            )
        prepare.assert_not_awaited()
        assert agent.sessions[sid] is resident
        assert resident.peer == catalog and resident.roots == (str(tmp_path),)


@pytest.mark.anyio
async def test_rejected_forks_do_not_create_thread_copies(tmp_path, monkeypatch):
    path = await _seed(tmp_path, monkeypatch)
    _configure_peer(path)
    config = {"cwd": str(tmp_path), "mcpServers": []}
    async with _in_process_agent(path, tmp_path, monkeypatch, initialize=False) as rpc:
        await _call(rpc, "initialize", protocolVersion=1, clientCapabilities={"session": {"cursors": {}}})
        sid = (await _call(rpc, "session/new", **config))["sessionId"]
        await rpc.send("session/prompt", id=3, sessionId=sid, prompt=[{"type": "text", "text": "model check"}])
        response, frames = await rpc.response(3)
        assert response["result"]["stopReason"] == "end_turn"
        cursor = next(
            update["cursorId"]
            for frame in frames
            if (update := frame.get("params", {}).get("update", {})).get("sessionUpdate") == "cursor_update"
        )
        await _call(
            rpc, "session/set_config_option", sessionId=sid, configId="environment", value="environment-sandbox"
        )
        before = (await _call(rpc, "session/list"))["sessions"]
        assert [item["sessionId"] for item in before] == [sid]
        for boundary in ({}, {"cursorId": cursor}):
            for field, selected in (("agent", "acp-peer"), ("agent", "agent-unknown"), ("environment", "env-unknown")):
                await _call(
                    rpc,
                    "session/fork",
                    **config,
                    sessionId=sid,
                    **boundary,
                    error=-32602,
                    configOptions=[{"configId": field, "value": selected}],
                )
                assert (await _call(rpc, "session/list"))["sessions"] == before
