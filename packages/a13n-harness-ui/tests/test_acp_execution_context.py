"""Exercise outbound ACP conversation, memory, and Skills projection."""

from __future__ import annotations

import asyncio
import json
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from a13n_harness import HarnessBuilder
from a13n_harness.acp import (
    AcpEnvironmentClient,
    AcpSessionRuntime,
    AcpSessionSetup,
)
from a13n_harness_ui.acp_execution import AcpTurn, _prior_conversation
from a13n_harness_ui.acp_sessions import (
    AcpOptionChange,
    AcpSessions,
    AcpSessionState,
)
from a13n_harness_ui.configuration.models import AcpAgentResource
from acp import RequestError, schema
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.messages import ModelRequest, TextContent, UserPromptPart

from .acp_execution_support import _PEER, _latest_reply_text, _resource, _ui_peer_config
from .acp_test_support import FramePeer, script_local_peer

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]


def test_new_acp_session_prior_conversation_omits_retained_text_preview():
    metadata = {
        "preview": "Authored content belongs to the file",
        "harness_ui": {"long_text": True, "attachment": {"name": "input-text-2.txt"}},
    }
    request = ModelRequest(parts=[UserPromptPart([TextContent("Retained file reference", metadata=metadata)])])
    (context,) = _prior_conversation((request,), AcpSessionState(digest="new-session"))
    assert "input-text-2.txt" in context
    assert "Authored content" not in context


async def test_acp_receives_only_unsynced_visible_history(tmp_path: Path) -> None:
    from a13n_harness import HarnessState
    from pydantic_ai.messages import ModelRequest, ModelResponse, SystemPromptPart, TextPart, UserPromptPart

    sessions = AcpSessions()
    resource = _resource().model_copy(update={"args": (str(_PEER), "ui", "resident")})

    def executable():
        turn = AcpTurn(sessions, resource, "digest", AcpSessionSetup(cwd=str(tmp_path)), lambda _: None)
        return HarnessBuilder().build(AgentSpec(), output_type=str, plugins=(turn,))

    original = HarnessState.new(
        message_history=(
            ModelRequest(
                parts=[SystemPromptPart(content="private system text"), UserPromptPart(content="native-visible")]
            ),
            ModelResponse(parts=[TextPart(content="native answer")]),
        )
    )
    try:
        outcome = await executable().run("handoff-check", previous_state=original)
        assert outcome.output == "verified handoff"
        assert outcome.state.message_history[-1].parts[0].content == "verified handoff"
        resumed = await executable().run("handoff-next", previous_state=outcome.state)
        assert resumed.output == "verified handoff"
    finally:
        await sessions.close()


def test_acp_workspace_agents_md_policy_by_preset(tmp_path: Path) -> None:
    from a13n_harness_ui.acp_execution import workspace_agents_instructions
    from acp import schema

    primary = tmp_path / "primary"
    extra = tmp_path / "extra"
    primary.mkdir()
    extra.mkdir()
    (primary / "AGENTS.md").write_text("Primary workspace rules.\n", encoding="utf-8")
    (extra / "AGENTS.md").write_text("Extra root rules.\n", encoding="utf-8")

    native_sections = (f"Additional project root AGENTS.md files: {extra / 'AGENTS.md'}.",)
    for native_preset in ("antigravity", "codex", "opencode", "github_copilot", "goose", "kimi_cli"):
        assert workspace_agents_instructions(native_preset, str(primary), (str(extra),)) == native_sections

    # The current adapter owns instruction discovery; older peers still receive the file contents.
    current = schema.Implementation(name="@agentclientprotocol/claude-agent-acp", version="0.115.0")
    assert (
        workspace_agents_instructions("claude_code", str(primary), (str(extra),), agent_info=current) == native_sections
    )
    for info in (None, current.model_copy(update={"version": "0.114.0"}), current.model_copy(update={"name": "old"})):
        sections = workspace_agents_instructions("claude_code", str(primary), (str(extra),), agent_info=info)
        assert "Primary workspace rules." in sections[0]
        assert sections[1:] == native_sections

    sections = workspace_agents_instructions("gemini_cli", str(primary), (str(extra),))
    assert len(sections) == 2
    assert "Primary workspace rules." in sections[0]
    assert str(extra / "AGENTS.md") in sections[1]

    custom_sections = workspace_agents_instructions("custom", str(primary), (str(extra),))
    assert len(custom_sections) == 2
    assert str(primary / "AGENTS.md") in custom_sections[0]
    assert "Primary workspace rules." not in custom_sections[0]
    assert str(extra / "AGENTS.md") in custom_sections[1]

    # Oversized AGENTS.md is bounded at 32 KiB for injected presets.
    (primary / "AGENTS.md").write_text("x" * (40 * 1024), encoding="utf-8")
    bounded = workspace_agents_instructions("gemini_cli", str(primary), ())
    assert len(bounded) == 1
    assert "[Truncated at 32 KiB;" in bounded[0]
    assert len(bounded[0].encode("utf-8")) < 34 * 1024


async def test_acp_file_memory_cursors_persist_and_reset_on_compaction_and_fork(tmp_path: Path, monkeypatch) -> None:
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
    from a13n_harness_ui.surfaces import RootOperationStatus

    config = _ui_peer_config(tmp_path)
    memory = tmp_path / "memory" / "global"
    (memory / "topics").mkdir(parents=True)
    (memory / "MEMORY.md").write_text("Fixture memory for ACP.\n", encoding="utf-8")
    new_topic = memory / "topics" / "example.md"
    new_topic.write_text("A file in the memory index.\n", encoding="utf-8")
    contexts = []
    real_prompt = AcpSessionRuntime.prompt

    async def track_prompt(self, content, *, binding, context=(), epilogue=()):
        contexts.append(tuple(text for text in context if text.startswith("<memory-context")))
        return await real_prompt(self, content, binding=binding, context=context, epilogue=epilogue)

    monkeypatch.setattr(AcpSessionRuntime, "prompt", track_prompt)
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
        thread = await app.create_thread()
        await app.acp_options(thread.thread_id)
        assert not contexts

        async def prompt(thread_id, text="hello"):
            receipt = await app.submit_thread(thread_id=thread_id, prompt=text)
            outcome = await app.wait_root_operation(receipt.receipt_id)
            assert outcome.status is RootOperationStatus.completed, outcome.failure
            stored = await app._store.threads.get(thread_id)
            assert stored is not None and stored.continuation is not None
            continuation = await app._store.read_continuation(thread_id, stored.continuation)
            return continuation.memory_cursors

        first_cursor = await prompt(thread.thread_id)
        assert first_cursor["global"] is not None
        (full,) = contexts[-1]
        assert 'kind="full"' in full
        assert "Fixture memory for ACP" in full and "topics/example.md" in full
        assert await prompt(thread.thread_id) == first_cursor
        assert contexts[-1] == ()

        new_topic.write_text("Updated file in the memory index.\n", encoding="utf-8")
        assert await prompt(thread.thread_id) != first_cursor
        (changed,) = contexts[-1]
        # The local directory store uses full resync after a change; journaled stores can return a delta.
        assert 'kind="full"' in changed and "topics/example.md: Updated file" in changed

        restored_cursor = await prompt(thread.thread_id, "compact-and-echo")
        assert restored_cursor == {"global": None}
        assert contexts[-1] == ()
        assert (await prompt(thread.thread_id))["global"] is not None
        assert 'kind="full"' in contexts[-1][0]

        fork = await app.fork_thread(thread.thread_id)
        await app.acp_options(fork.thread_id)
        assert (await prompt(fork.thread_id))["global"] is not None
        assert 'kind="full"' in contexts[-1][0]
        assert "Fixture memory for ACP" in contexts[-1][0]


async def test_file_memory_is_reprojected_when_switching_between_native_and_the_same_acp_session(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.model_runtime import HarnessUiModelResolver
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
    from a13n_harness_ui.storage import ThreadConfigurationMutation, ThreadConfigurationPatch
    from a13n_harness_ui.storage.contracts import AcpAgentSource, AgentResourceSource
    from a13n_harness_ui.surfaces import RootOperationStatus
    from pydantic_ai.messages import ModelMessagesTypeAdapter
    from pydantic_ai.models.function import FunctionModel

    from .test_app import _write_configuration

    native_seen = []

    async def resolve_native(_self, _context, _model_id):
        async def stream(messages, _info):
            native_seen.append(ModelMessagesTypeAdapter.dump_json(messages).decode())
            yield "native reply"

        return FunctionModel(stream_function=stream)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve_native)
    _write_configuration(tmp_path)
    config = _ui_peer_config(tmp_path, "unique-session", "null-model", default_options={"model": "a"})
    memory = tmp_path / "memory" / "global"
    memory.mkdir(parents=True)
    (memory / "MEMORY.md").write_text("First file memory edition.\n", encoding="utf-8")
    seen = []
    sessions = []
    real_prompt = AcpSessionRuntime.prompt

    async def track_prompt(self, content, *, binding, context=(), epilogue=()):
        sessions.append(self.session_id)
        seen.append(tuple(text for text in context if text.startswith("<memory-context")))
        return await real_prompt(self, content, binding=binding, context=context, epilogue=epilogue)

    monkeypatch.setattr(AcpSessionRuntime, "prompt", track_prompt)
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
        thread = await app.create_thread()

        async def prompt(text):
            receipt = await app.submit_thread(thread_id=thread.thread_id, prompt=text)
            outcome = await app.wait_root_operation(receipt.receipt_id)
            assert outcome.status is RootOperationStatus.completed, outcome.failure
            return (await app.get_thread(thread.thread_id)).thread.excerpt.latest_reply

        async def switch(patch):
            current = (await app.get_thread(thread.thread_id)).thread
            await app.update_thread_configuration(
                thread_id=thread.thread_id,
                mutation=ThreadConfigurationMutation(expected_version=current.configuration.version, patch=patch),
            )

        await prompt("first ACP")
        assert sessions[-1] is not None
        assert len(seen[-1]) == 1 and "First file memory edition." in seen[-1][0]
        await switch(
            ThreadConfigurationPatch(
                agent_source=AgentResourceSource(id="agent-assistant"), default_model_id="model-primary"
            )
        )
        assert await prompt("native, unchanged memory") == "native reply"
        assert "First file memory edition." in native_seen[-1]
        (memory / "MEMORY.md").write_text("Second file memory edition.\n", encoding="utf-8")
        assert await prompt("native, changed memory") == "native reply"
        assert "Second file memory edition." in native_seen[-1]
        await switch(ThreadConfigurationPatch(agent_source=AcpAgentSource(id="acp-fixture")))
        await prompt("resumed ACP")
        assert sessions == [sessions[0], sessions[0]]
        assert len(seen[-1]) == 1 and 'kind="full"' in seen[-1][0]
        assert "Second file memory edition." in seen[-1][0]


async def test_acp_unconfirmed_prompt_replays_context_and_idle_compaction_invalidates_it(tmp_path, monkeypatch):
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
    from a13n_harness_ui.surfaces import RootOperationStatus

    config = _ui_peer_config(tmp_path)
    resource_file = tmp_path / "acp_agents" / "fixture.yaml"
    resource = AcpAgentResource.model_validate_json(resource_file.read_text(encoding="utf-8"))
    args = ("context-boundary-peer",)
    resource_file.write_text(resource.model_copy(update={"args": args}).model_dump_json(), encoding="utf-8")
    memory = tmp_path / "memory" / "global"
    memory.mkdir(parents=True)
    (memory / "MEMORY.md").write_text("Validate prompt evidence.\n", encoding="utf-8")
    offered, idle_compacted = asyncio.Event(), asyncio.Event()
    prompts = []
    server_id = first_prompt_id = None

    def handle(frame):
        nonlocal server_id, first_prompt_id
        method = frame.get("method")
        ident = frame.get("id")
        if method == "initialize":
            answer = {"protocolVersion": 1, "agentCapabilities": {"mcpCapabilities": {"acp": True}}}
        elif method == "session/new":
            answer = {"sessionId": "session-context"}
            (server,) = frame["params"]["mcpServers"]
            server_id = server["serverId"]
        elif method == "session/prompt":
            prompts.append("\n".join(block["text"] for block in frame["params"]["prompt"]))
            if len(prompts) == 1:
                assert server_id is not None
                first_prompt_id = ident
                return [
                    {
                        "jsonrpc": "2.0",
                        "id": 700,
                        "method": "mcp/message",
                        "params": {"serverId": server_id, "requestId": "list", "method": "tools/list", "params": {}},
                    }
                ]
            answer = {"stopReason": "end_turn"}
        elif ident == 700 and method is None:
            assert "tools" in frame["result"]["result"]
            offered.set()
            return []
        elif method == "session/cancel":
            assert first_prompt_id is not None
            return [
                {
                    "jsonrpc": "2.0",
                    "id": first_prompt_id,
                    "error": {"code": RequestError.request_cancelled().code, "message": "Cancelled before inference"},
                }
            ]
        else:
            return []
        return [{"jsonrpc": "2.0", "id": ident, "result": answer}]

    peer = FramePeer(handle)
    script_local_peer(monkeypatch, args, lambda: peer)
    open_runtime = AcpSessionRuntime.open

    @asynccontextmanager
    async def open_over_acp(_cls, transport, **kwargs):
        async with open_runtime(transport, **(kwargs | {"same_network": False})) as runtime:
            yield runtime

    monkeypatch.setattr(AcpSessionRuntime, "open", classmethod(open_over_acp))
    observe = AcpEnvironmentClient.session_update

    async def observe_idle(self, session_id, update, **kwargs):
        await observe(self, session_id, update, **kwargs)
        if isinstance(update, schema.SessionUpdateCompactionUpdate) and self.binding is None:
            idle_compacted.set()

    monkeypatch.setattr(AcpEnvironmentClient, "session_update", observe_idle)
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with asyncio.timeout(15), open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
        thread = await app.create_thread()
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="start")
        outcome_task = asyncio.create_task(app.wait_root_operation(receipt.receipt_id))
        offered_task = asyncio.create_task(offered.wait())
        try:
            await asyncio.wait((outcome_task, offered_task), return_when=asyncio.FIRST_COMPLETED)
            assert offered.is_set(), outcome_task.result().failure
            assert (await app.steer_root_operation(receipt_id=receipt.receipt_id, message="replace")).accepted
            assert (await outcome_task).status is RootOperationStatus.completed
        finally:
            offered_task.cancel()
            outcome_task.cancel()
            await asyncio.gather(offered_task, outcome_task, return_exceptions=True)
        assert len(prompts) == 2
        # Discovery did not confirm the first (cancelled) prompt's context.
        for content in prompts:
            assert "Harness UI Host" in content and "<agent-context" in content
            assert "Validate prompt evidence." in content

        peer.incoming.put_nowait(
            {
                "jsonrpc": "2.0",
                "method": "session/update",
                "params": {
                    "sessionId": "session-context",
                    "update": {
                        "sessionUpdate": "compaction_update",
                        "compactionId": "idle",
                        "status": "completed",
                    },
                },
            }
        )
        await idle_compacted.wait()
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="after idle compact")
        assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
        assert "Validate prompt evidence." in prompts[-1]
        assert "<agent-context" in prompts[-1] and "<inbox-reminder>" in prompts[-1]


async def test_acp_prompt_context_deduplication_pruning_and_compaction_reset(tmp_path: Path) -> None:
    from a13n_harness_ui.acp_sessions import AcpSessionState
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
    from a13n_harness_ui.surfaces import RootOperationStatus

    from .test_bot import ready
    from .test_bot_inbox import policy

    config = _ui_peer_config(tmp_path, "null-model")
    (tmp_path / "AGENTS.md").write_text("Global Harness UI guidance.\n", encoding="utf-8")
    config.write_text(
        'schema_version: "1"\ndefaults:\n  agent: acp-fixture\ntools:\n  enable_ask_user_question: false\n',
        encoding="utf-8",
    )
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
        bot = await ready(app)
        thread = await app.create_thread()

        async def reply(prompt: str) -> str:
            receipt = await app.submit_thread(thread_id=thread.thread_id, prompt=prompt, input_surface="webui")
            outcome = await app.wait_root_operation(receipt.receipt_id)
            assert outcome.status is RootOperationStatus.completed, outcome.failure
            return await _latest_reply_text(app, thread.thread_id)

        async def echoed_prompt(prompt: str = "echo-prompt") -> str:
            blocks = json.loads(await reply(prompt))
            assert blocks[-2] == {"type": "text", "text": prompt + "\n\n"}
            reminder = blocks[-1]["text"]
            assert reminder.startswith("<inbox-reminder>Before ending a turn")
            assert "call the harness-host MCP server's post_to_inbox tool once" in reminder
            assert reminder.endswith("</inbox-reminder>")
            text = "".join(item["text"] for item in blocks if item.get("type") == "text")
            assert text.count("<inbox-reminder>") == 1
            return text

        await app.acp_options(thread.thread_id, AcpOptionChange(id="model", value="a"))
        first_text = await echoed_prompt()
        assert "<thread-links" not in first_text
        assert "<bot-collaboration" not in first_text
        assert "<bot-note" not in first_text
        assert first_text.index('<agent-context source="a13n-harness-ui">') < first_text.index("echo-prompt")
        assert "automatic runtime metadata" not in first_text
        assert "Current Model: a\nUse the current Model name when attributing work to a model.\n" in first_text

        unchanged_text = await echoed_prompt()
        assert "Current Environment mounts" not in unchanged_text
        assert "This input was submitted through Harness UI WebUI." not in unchanged_text
        assert "<agent-context" not in unchanged_text
        assert "<surface-context" not in unchanged_text
        assert "<thread-links" not in unchanged_text
        stored = await app._store.threads.acp_state(thread.thread_id)
        assert stored is not None
        delivered = AcpSessionState.model_validate_json(stored).delivered_context
        assert delivered
        assert all(source != "a13n-harness-ui.inbox-reminder" for source, _, _ in delivered)

        await bot.pause(True)
        await policy(app, config, enabled=True)
        enabled_text = await echoed_prompt()
        assert '<bot-collaboration enabled="true"' in enabled_text
        assert "Use write_bot_note early" in enabled_text
        assert "No Bot Note." in enabled_text
        assert "<bot-collaboration" not in await echoed_prompt()
        await policy(app, config, enabled=False)
        disabled_text = await echoed_prompt()
        assert '<bot-collaboration enabled="false"' in disabled_text
        assert "write_bot_note" not in disabled_text and "offline" not in disabled_text
        assert "<bot-note" not in disabled_text
        still_disabled = await echoed_prompt()
        assert "<bot-collaboration" not in still_disabled and "<bot-note" not in still_disabled

        assert await reply("register thread link") == "Registered ACP link"
        await app.acp_options(thread.thread_id, AcpOptionChange(id="model", value="b"))
        changed_text = await echoed_prompt()
        assert '<url url="https://example.com/acp" label="ACP Artifact" />' in changed_text
        assert '<agent-context source="a13n-harness-ui">' in changed_text
        assert "Current Model: b\n" in changed_text
        assert "Current Model: a\n" not in changed_text
        assert "<surface-context" not in changed_text

        await echoed_prompt("compact-and-echo")
        stored = await app._store.threads.acp_state(thread.thread_id)
        assert stored is not None
        assert AcpSessionState.model_validate_json(stored).delivered_context == ()

        refreshed_text = await echoed_prompt()
        assert '<agent-context source="a13n-harness-ui">' in refreshed_text
        assert "Current Model: b\n" in refreshed_text
        assert "<surface-context" in refreshed_text
        assert '<url url="https://example.com/acp" label="ACP Artifact" />' in refreshed_text
        assert "Current Environment mounts" not in refreshed_text
        assert "This input was submitted through Harness UI WebUI." not in refreshed_text

        system_prompt = json.loads(await reply("echo-instructions"))
        joined_instructions = "\n".join(block["text"] for block in system_prompt["content"])
        assert joined_instructions.startswith("## Harness UI Host\n")
        assert joined_instructions.index("refer to harness-host MCP tools") < joined_instructions.index(
            "Global Harness UI guidance."
        )
        assert "Use harness-host post_to_inbox for cross-chat alerts" in joined_instructions
        assert "\n\n<inbox>\nBefore ending a turn" in joined_instructions
        assert "call the harness-host MCP server's post_to_inbox tool once" in joined_instructions
        assert "\n</inbox>" in joined_instructions
        assert "Bot Notes are Agent-managed" not in joined_instructions
        assert "ask_user_question" not in joined_instructions


async def test_acp_skills_discovery_index_direct_slash_and_host_paths(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.environment_paths import (
        BUILTIN_COORDINATOR_SKILLS_ROOT,
        BUILTIN_SKILLS_ROOT,
        acp_skill_host_path,
    )
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
    from a13n_harness_ui.surfaces import NewThreadDefaults, RootOperationStatus, SkillReference

    assert acp_skill_host_path("builtin-coordinator-skills", "/coordinate-worktree-pr") == str(
        (BUILTIN_COORDINATOR_SKILLS_ROOT.resolve() / "coordinate-worktree-pr").as_posix()
    )

    workspace = tmp_path / "workspace"
    project_skill = workspace / ".agents" / "skills" / "proj-workflow"
    project_skill.mkdir(parents=True)
    (project_skill / "SKILL.md").write_text(
        "---\nname: proj-workflow\ndescription: Project workflow guide.\n---\nFollow project steps.\n",
        encoding="utf-8",
    )
    user_skills = tmp_path / "user-skills"
    personal_skill = user_skills / "personal-note"
    personal_skill.mkdir(parents=True)
    (personal_skill / "SKILL.md").write_text(
        "---\nname: personal-note\ndescription: Personal note helper.\n---\nUse personal notes.\n",
        encoding="utf-8",
    )

    config = _ui_peer_config(tmp_path)
    config.write_text(
        'schema_version: "1"\ndefaults:\n  project: project-main\n  agent: acp-fixture\n', encoding="utf-8"
    )
    projects = tmp_path / "projects"
    projects.mkdir()
    (projects / "main.yaml").write_text(
        json.dumps(
            {
                "schema_version": "1",
                "kind": "project",
                "id": "project-main",
                "name": "Main",
                "roots": [{"path": str(workspace)}],
            }
        ),
        encoding="utf-8",
    )
    settings = HarnessUiSettings(
        storage=StorageSettings(data_root=tmp_path / "data"),
        pricing_auto_update=False,
    )
    async with open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
        app._root_runs._executor._environments._user_skills_root = user_skills
        preview = await app.skill_catalog(defaults=NewThreadDefaults(project_id="project-main"))
        names = {item.name for item in preview.items}
        assert {"proj-workflow", "personal-note", "harness-ui-configuration", "harness-ui-operations"} <= names

        thread = await app.create_thread()
        idle_catalog = await app.skill_catalog(thread_id=thread.thread_id)
        assert {item.name for item in idle_catalog.items} == names

        # Hold the ACP lease before subprocess startup. The active catalog is already frozen.
        leasing, release = asyncio.Event(), asyncio.Event()
        sessions = app._root_runs._executor.acp_sessions
        lease = sessions.lease

        @asynccontextmanager
        async def delayed_lease(**kwargs):
            leasing.set()
            await release.wait()
            async with lease(**kwargs) as resident:
                yield resident

        with monkeypatch.context() as patch:
            patch.setattr(sessions, "lease", delayed_lease)
            first = await app.submit_thread(thread_id=thread.thread_id, prompt="echo-instructions")
            await asyncio.wait_for(leasing.wait(), timeout=10)
            active_catalog = await app.skill_catalog(thread_id=thread.thread_id)
            assert active_catalog.context_kind == "active"
            assert active_catalog.receipt_id == first.receipt_id
            assert {item.name for item in active_catalog.items} == names
            release.set()
            assert (await app.wait_root_operation(first.receipt_id)).status is RootOperationStatus.completed

        # Session instructions include <available-skills source="harness-ui"> with real Host paths.
        system_prompt = json.loads(await _latest_reply_text(app, thread.thread_id) or "{}")
        joined = "\n".join(block["text"] for block in system_prompt["content"])
        assert '<available-skills source="harness-ui">' in joined
        assert "proj-workflow" in joined
        assert "personal-note" in joined
        assert "harness-ui-configuration" in joined
        assert 'name="harness-ui-operations"' not in joined
        assert "/environment/builtin-skills" not in joined
        assert str((BUILTIN_SKILLS_ROOT.resolve() / "harness-ui-configuration" / "SKILL.md").as_posix()) in joined

        # Direct leading /skill-name submits resolve built-in skills to real Host paths for ACP.
        builtin_item = next(item for item in idle_catalog.items if item.name == "harness-ui-configuration")
        second = await app.submit_thread(
            thread_id=thread.thread_id,
            prompt="/harness-ui-configuration echo-prompt",
            skill_references=(
                SkillReference(
                    catalog_id=idle_catalog.catalog_id,
                    item_id=builtin_item.item_id,
                    name=builtin_item.name,
                ),
            ),
        )
        assert (await app.wait_root_operation(second.receipt_id)).status is RootOperationStatus.completed
        transcript = await app.get_thread_transcript(thread_id=thread.thread_id)
        user_entry = next(
            entry for entry in transcript.entries if entry.position == transcript.turns[-1].input_position
        )
        assert any(
            (part.metadata.model_extra or {}).get("harness_ui", {}).get("skills")
            == [
                {
                    "name": "harness-ui-configuration",
                    "source_id": builtin_item.source_id,
                    "start": 0,
                    "end": len("/harness-ui-configuration"),
                }
            ]
            for part in user_entry.parts
        )
        # Verify the peer received the real Host path in <skill-selection>, not /environment/builtin-skills.
        prompt_text = await app.submit_thread(
            thread_id=thread.thread_id,
            prompt="echo-prompt",
            skill_references=(
                SkillReference(
                    catalog_id=idle_catalog.catalog_id,
                    item_id=builtin_item.item_id,
                    name=builtin_item.name,
                ),
            ),
        )
        assert (await app.wait_root_operation(prompt_text.receipt_id)).status is RootOperationStatus.completed
        blocks = json.loads(await _latest_reply_text(app, thread.thread_id) or "[]")
        joined_prompt = "\n".join(item["text"] for item in blocks if item.get("type") == "text")
        assert '<skill-selection source="harness-ui">' in joined_prompt
        assert (
            str((BUILTIN_SKILLS_ROOT.resolve() / "harness-ui-configuration" / "SKILL.md").as_posix()) in joined_prompt
        )
        assert "/environment/builtin-skills" not in joined_prompt

        # Active ACP Run publishes its frozen skill catalog for steering validation.
        async with app.live_events(root_thread_id=thread.thread_id) as live:
            waiting = await app.submit_thread(thread_id=thread.thread_id, prompt="wait-steer")
            async with asyncio.timeout(15):
                while "waiting" not in str((await live.receive()).payload):
                    pass
            active_catalog = await app.skill_catalog(thread_id=thread.thread_id)
            assert active_catalog.context_kind == "active"
            proj_item = next(item for item in active_catalog.items if item.name == "proj-workflow")
            steered = await app.steer_root_operation(
                receipt_id=waiting.receipt_id,
                message="$proj-workflow apply",
                skill_references=(
                    SkillReference(
                        catalog_id=active_catalog.catalog_id,
                        item_id=proj_item.item_id,
                        name=proj_item.name,
                    ),
                ),
            )
            assert steered.accepted
            assert (await app.cancel_root_operation(waiting.receipt_id)).accepted
            await app.wait_root_operation(waiting.receipt_id)

        # Coordinator ACP Thread exposes Coordinator built-in Skills with real Host paths.
        coord_thread = await app.create_thread()
        await app.promote_coordinator(coord_thread.thread_id)
        coord_catalog = await app.skill_catalog(thread_id=coord_thread.thread_id)
        assert "coordinate-worktree-pr" in {item.name for item in coord_catalog.items}
        coord_first = await app.submit_thread(thread_id=coord_thread.thread_id, prompt="echo-instructions")
        assert (await app.wait_root_operation(coord_first.receipt_id)).status is RootOperationStatus.completed
        coord_system_prompt = json.loads(await _latest_reply_text(app, coord_thread.thread_id) or "{}")
        coord_joined = "\n".join(block["text"] for block in coord_system_prompt["content"])
        assert "/environment/builtin-coordinator-skills" not in coord_joined
        assert (
            str((BUILTIN_COORDINATOR_SKILLS_ROOT.resolve() / "coordinate-worktree-pr" / "SKILL.md").as_posix())
            in coord_joined
        )


@pytest.mark.parametrize("route", ["native", "no-capability", "oversize"])
async def test_acp_retained_audio_is_negotiated_without_duplicate_blocks(tmp_path, monkeypatch, route):
    from base64 import b64decode

    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.settings import HarnessUiSettings, StorageSettings
    from a13n_harness_ui.surfaces import RootOperationStatus
    from a13n_harness_ui.thread_files import AttachmentUpload

    monkeypatch.setattr("a13n_harness_ui.acp_execution._RETAINED_AUDIO_PROMPT_BYTES", 4 if route == "oversize" else 16)
    flags = () if route == "no-capability" else ("prompt-audio",)
    config = _ui_peer_config(tmp_path, *flags)
    settings = HarnessUiSettings(storage=StorageSettings(data_root=tmp_path / "data"), pricing_auto_update=False)
    async with open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
        thread = await app.create_thread()
        raw = b"audio"
        clip = await app.stage_thread_attachment(
            thread_id=thread.thread_id,
            upload=AttachmentUpload("voice.weba", raw),
        )
        receipt = await app.submit_thread(
            thread_id=thread.thread_id,
            prompt="echo-prompt",
            attachment_ids=(clip.attachment_id,),
        )
        outcome = await app.wait_root_operation(receipt.receipt_id)
        assert outcome.status is RootOperationStatus.completed, outcome.failure
        blocks = json.loads(await _latest_reply_text(app, thread.thread_id) or "[]")
        audio = [block for block in blocks if block["type"] == "audio"]
        if route == "native":
            assert len(audio) == 1 and b64decode(audio[0]["data"]) == raw and audio[0]["mimeType"] == "audio/webm"
        else:
            assert not audio
        assert any(block["type"] == "text" and "content.weba" in block["text"] for block in blocks)
        assert not any(block["type"] in {"resource", "resource_link"} for block in blocks)


def test_merged_acp_prompt_drops_only_over_budget_retained_audio(monkeypatch):
    from a13n_harness_ui.acp_execution import _bound_merged_audio, _RetainedAudioBlock
    from acp import schema

    monkeypatch.setattr("a13n_harness_ui.acp_execution._RETAINED_AUDIO_PROMPT_BYTES", 12)
    raw = schema.AudioContentBlock(data="AAAA", mime_type="audio/ogg")
    retained = _RetainedAudioBlock(data="AAAAAAAA", mime_type="audio/wav")
    header = schema.TextContentBlock(text="Attachment path: content.wav")
    assert _bound_merged_audio([header, retained, header, retained, raw]) == [header, retained, header, raw]


def test_text_only_acp_prompt_keeps_retained_audio_path_without_reading(monkeypatch, tmp_path):
    from a13n_harness_ui.acp_execution import AcpTurn
    from a13n_harness_ui.thread_files import ThreadAttachment
    from acp import schema
    from pydantic_ai import TextContent

    def no_read(*args, **kwargs):
        pytest.fail("text-only steering must not open retained audio")

    turn = AcpTurn(sessions=None, resource=None, digest="test", setup=None, thread_files=tmp_path)
    file = ThreadAttachment(
        attachment_id="clip", name="clip.wav", media_type="audio/wav", size=3, storage_name="content.wav"
    )
    prompt = [
        TextContent(
            "Attachment",
            metadata={
                "harness_ui": {
                    "mount": "thread-files",
                    "path": file.relative_path,
                    "attachment": file.model_dump(),
                }
            },
        )
    ]
    monkeypatch.setattr("a13n_harness_ui.acp_execution.read_retained_attachment", no_read)
    [path], _ = turn.build_prompt_blocks(
        prompt, prompt_capabilities=schema.PromptCapabilities(audio=True), text_only=True
    )
    assert isinstance(path, schema.TextContentBlock) and file.relative_path in path.text
