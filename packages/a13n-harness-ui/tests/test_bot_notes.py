from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from a13n_harness.errors import DefinitionError
from a13n_harness.model_context import ModelContextProjection, ModelContextProjectionRequest, ModelContextRequestKind
from a13n_harness.tools import HARNESS_TOOL_METADATA_KEY, HarnessToolMetadata
from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.bot_models import BOT_THREAD_ID
from a13n_harness_ui.errors import HarnessUiError
from a13n_harness_ui.storage.database import transaction
from a13n_harness_ui.storage.models import BotNoteRecord, ThreadRecord
from a13n_harness_ui.thread_capability import ThreadCollaborationCapability, ThreadToolController
from anyio import Event, create_task_group

from .test_app import _settings, _write_configuration
from .test_bot import _write_configuration as _bot_configuration
from .test_bot import consumed, ready
from .test_bot_inbox import policy

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]


async def test_bot_note_storage_preserves_lww_clear_archive_fork_and_delete(tmp_path: Path) -> None:
    root = _write_configuration(tmp_path)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=root, host_mode="webui") as app:
        bot = await ready(app)
        assert not (await bot.snapshot()).enabled
        a = await app.create_thread(title="Working")
        b = await app.create_thread(title="Other")
        notes = bot.notes
        assert not (await notes.read(caller=a.thread_id, thread_id=a.thread_id)).content
        first = await notes.write(
            caller=a.thread_id, thread_id=a.thread_id, content="Track release\nhttps://example.test"
        )
        assert first == await notes.write(caller=BOT_THREAD_ID, thread_id=a.thread_id, content=first.content)
        changed = await notes.write(caller=BOT_THREAD_ID, thread_id=a.thread_id, content="Follow up")
        assert changed.last_writer_thread_id == BOT_THREAD_ID
        assert changed.updated_at >= first.updated_at
        assert not (await notes.write(caller=a.thread_id, thread_id=a.thread_id, content=" \n")).content
        await notes.write(caller=BOT_THREAD_ID, thread_id=a.thread_id, content="Recreated")
        async with transaction(app._store.database.sessions) as session:
            row = await session.get(ThreadRecord, a.thread_id)
            row.archived = True
        listing = await notes.list(caller=BOT_THREAD_ID, limit=1)
        assert listing["notes"][0]["archived"]
        assert listing["notes"][0]["project_id"] == a.configuration.project_id
        async with transaction(app._store.database.sessions) as session:
            row = await session.get(ThreadRecord, a.thread_id)
            row.archived = False
        fork = await app.fork_thread(a.thread_id)
        assert not (await notes.read(caller=fork.thread_id, thread_id=fork.thread_id)).content
        await notes.write(caller=BOT_THREAD_ID, thread_id=b.thread_id, content="Other work")
        assert (await notes.list(caller=BOT_THREAD_ID, limit=1))["next_offset"] == 1
        for target in (b.thread_id, BOT_THREAD_ID, "thread-missing"):
            with pytest.raises(HarnessUiError):
                await notes.write(caller=a.thread_id, thread_id=target, content="Forbidden")
        with pytest.raises(HarnessUiError, match="16 KiB"):
            await notes.write(caller=a.thread_id, thread_id=a.thread_id, content="界" * 6000)
        with pytest.raises(HarnessUiError):
            await notes.list(caller=a.thread_id)
        for target in (BOT_THREAD_ID, "thread-missing"):
            with pytest.raises(HarnessUiError):
                await notes.read(caller=BOT_THREAD_ID, thread_id=target)
        await app.delete_thread(thread_id=a.thread_id, expected_version=a.metadata_version)
        async with transaction(app._store.database.sessions) as session:
            assert await session.get(BotNoteRecord, a.thread_id) is None
        assert not (await bot.snapshot()).inputs
        assert not (await bot.snapshot()).thread  # Notes created no Bot root or wake.


async def test_concurrent_note_mutations_follow_commit_order(tmp_path: Path) -> None:
    root = _write_configuration(tmp_path)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=root, host_mode="webui") as app:
        bot = await ready(app)
        thread = await app.create_thread()
        first_done = Event()

        async def owner():
            await bot.notes.write(caller=thread.thread_id, thread_id=thread.thread_id, content="Owner update")
            first_done.set()

        async def coordinator():
            await first_done.wait()
            await bot.notes.write(caller=BOT_THREAD_ID, thread_id=thread.thread_id, content="Bot update")

        async with create_task_group() as group:
            group.start_soon(owner)
            group.start_soon(coordinator)
        assert (await bot.notes.read(caller=thread.thread_id, thread_id=thread.thread_id)).content == "Bot update"


async def test_note_tool_schemas_bind_ordinary_roots_and_recheck_host_context(tmp_path: Path) -> None:
    root = _write_configuration(tmp_path)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=root, host_mode="webui") as app:
        bot = await ready(app)
        thread = await app.create_thread()
        controller = ThreadToolController(
            projections=app._projections,
            threads=app._store.threads,
            root_runs=app._root_runs,
            create_thread=app.create_thread,
            configurations=app._configurations,
            bot=bot,
        )

        async def capability(thread_id: str) -> ThreadCollaborationCapability:
            captured = await app._root_runs._executor.capture(thread_id=thread_id, prompt="Inspect scope")
            return ThreadCollaborationCapability(
                controller=controller, source_thread_id=thread_id, composition=captured.published.value
            )

        async def dynamic_context(cap: ThreadCollaborationCapability) -> str:
            async def empty(request: ModelContextProjectionRequest) -> ModelContextProjection:
                return ModelContextProjection()

            ctx: Any = SimpleNamespace(deps=SimpleNamespace(thread_id=cap.source_thread_id))
            projected = await cap.wrap_model_context(
                ctx, ModelContextProjectionRequest(kind=ModelContextRequestKind.INPUT), empty
            )
            return "\n".join(block.content for block in projected.blocks)

        names = {"read_bot_note", "write_bot_note", "clear_bot_note", "list_bot_notes"}
        context: Any = SimpleNamespace(deps=SimpleNamespace(thread_id=thread.thread_id))
        off = await capability(thread.thread_id)
        assert not names & off.get_toolset().tools.keys()

        await policy(app, root, enabled=True)
        # An older disabled capture stays rejected even after Bot is enabled.
        stale_off = await off.write_bot_note(context, "From disabled capture")
        assert stale_off["ok"] is False and stale_off["error"]["code"] == "bot_note_access_denied"
        ordinary = await capability(thread.thread_id)
        tools = ordinary.get_toolset().tools
        assert "list_bot_notes" not in tools
        assert tools["read_bot_note"].function_schema.json_schema["properties"] == {}
        assert set(tools["write_bot_note"].function_schema.json_schema["properties"]) == {"content"}
        original = await tools["write_bot_note"].function_schema.call({"content": "A handoff"}, context)
        assert original["content"] == "A handoff"
        wrong: Any = SimpleNamespace(deps=SimpleNamespace(thread_id="thread-other"))
        with pytest.raises(DefinitionError):
            await ordinary.write_bot_note(wrong, "Impersonation")
        await app._threads.bot_thread()
        privileged = await capability(BOT_THREAD_ID)
        bot_tools = privileged.get_toolset().tools
        assert "list_bot_notes" in bot_tools
        assert "<bot-collaboration" not in await dynamic_context(privileged)

        lead = await app.create_thread(coordinator=True)
        worker = await app.create_thread(coordinator_thread_id=lead.thread_id)
        bot_report = "send_thread_message(thread_id='thread_bot', kind='report'"
        for thread_id, may_message_bot in ((thread.thread_id, True), (lead.thread_id, True), (worker.thread_id, False)):
            bound = await capability(thread_id)
            assert names - {"list_bot_notes"} <= bound.get_toolset().tools.keys()
            projected = await dynamic_context(bound)
            assert '<bot-collaboration enabled="true"' in projected
            assert (bot_report in projected) == may_message_bot

        scheduled = await app.create_thread()
        async with transaction(app._store.database.sessions) as session:
            row = await session.get(ThreadRecord, scheduled.thread_id)
            assert row is not None
            row.schedule_id = "schedule-fixture"
        bound = await capability(scheduled.thread_id)
        assert not names & bound.get_toolset().tools.keys()
        assert await dynamic_context(bound) == ""
        with pytest.raises(HarnessUiError) as error:
            await bot.notes.write(caller=scheduled.thread_id, thread_id=scheduled.thread_id, content="Not eligible")
        assert error.value.code == "bot_note_target_invalid"

        computer = await app.create_thread()
        async with transaction(app._store.database.sessions) as session:
            from a13n_harness_ui.storage.models import ThreadConfigurationRecord

            cfg = await session.get(ThreadConfigurationRecord, computer.thread_id)
            assert cfg is not None
            cfg.agent_source_kind = "computer"
        with pytest.raises(HarnessUiError) as error:
            await bot.notes.write(caller=BOT_THREAD_ID, thread_id=computer.thread_id, content="Not eligible")
        assert error.value.code == "bot_note_target_invalid"

        await policy(app, root, enabled=False)
        for thread_id in (thread.thread_id, lead.thread_id, worker.thread_id):
            bound = await capability(thread_id)
            assert not names & bound.get_toolset().tools.keys()
            assert await dynamic_context(bound) == ""
        assert await dynamic_context(ordinary) == ""  # even with the older enabled capture
        for name, args in [("read_bot_note", {}), ("write_bot_note", {"content": "Stale"}), ("clear_bot_note", {})]:
            result = await tools[name].function_schema.call(args, context)
            assert result["error"]["code"] == "bot_disabled"
        bot_ctx: Any = SimpleNamespace(deps=SimpleNamespace(thread_id=BOT_THREAD_ID))
        for name, args in [
            ("read_bot_note", {"thread_id": thread.thread_id}),
            ("write_bot_note", {"thread_id": thread.thread_id, "content": "Stale"}),
            ("clear_bot_note", {"thread_id": thread.thread_id}),
            ("list_bot_notes", {}),
        ]:
            result = await bot_tools[name].function_schema.call(args, bot_ctx)
            assert result["error"]["code"] == "bot_disabled"
        assert (await bot.notes.read(caller=thread.thread_id, thread_id=thread.thread_id)).model_dump(
            mode="json"
        ) == original

        for toolset in (tools, bot_tools):
            for name in ("write_bot_note", "clear_bot_note"):
                metadata = toolset[name].metadata[HARNESS_TOOL_METADATA_KEY]
                assert isinstance(metadata, HarnessToolMetadata)
            for name in ("read_bot_note", "list_bot_notes"):
                if name in toolset:
                    metadata = toolset[name].metadata[HARNESS_TOOL_METADATA_KEY]
                    assert isinstance(metadata, HarnessToolMetadata)
        assert set(bot_tools["write_bot_note"].function_schema.json_schema["properties"]) == {"thread_id", "content"}
        with pytest.raises(DefinitionError):
            await privileged.write_thread_bot_note(context, thread.thread_id, "Impersonation")


@pytest.mark.parametrize("is_bot", [False, True])
async def test_native_note_errors_are_recoverable_without_failing_or_pausing_runs(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, is_bot: bool
) -> None:
    import json

    from a13n_harness_ui.bot_models import BotSubmit
    from a13n_harness_ui.model_runtime import HarnessUiModelResolver
    from pydantic_ai.messages import ToolReturnPart
    from pydantic_ai.models.function import DeltaToolCall, FunctionModel

    root = _bot_configuration(tmp_path)
    target_id = ""
    step = 0
    plan: list[tuple[str, dict[str, Any], str | None]] = []

    async def resolve(self, model_id, *, thread_id):
        async def model(messages, info):
            nonlocal step
            if step:
                returns = [part for message in messages for part in message.parts if isinstance(part, ToolReturnPart)]
                observed = returns[-1].content
                error = plan[step - 1][2]
                if error is not None:
                    assert observed["ok"] is False
                    assert observed["error"]["code"] == error
                else:
                    assert observed["content"] == "Recovered handoff"
            if step == len(plan):
                yield "Recovered and continued"
                return
            name, arguments, _ = plan[step]
            step += 1
            yield {0: DeltaToolCall(name=name, json_args=json.dumps(arguments), tool_call_id=f"recover-{step}")}

        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "resolve", resolve)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=root, host_mode="webui") as app:
        bot = await ready(app)
        target = await app.create_thread()
        target_id = target.thread_id
        args = {"thread_id": target_id} if is_bot else {}
        plan = [("write_bot_note", {**args, "content": "x" * 17000}, "bot_note_too_large")]
        if is_bot:
            plan += [
                (name, {"thread_id": "thread-deleted", **extra}, "bot_note_target_invalid")
                for name, extra in (
                    ("read_bot_note", {}),
                    ("write_bot_note", {"content": "Stale handoff"}),
                    ("clear_bot_note", {}),
                )
            ]
            plan.append(("publish_bot_message", {"text": " "}, "bot_message_empty"))
        plan.append(("write_bot_note", {**args, "content": "Recovered handoff"}, None))
        if is_bot:
            await bot.submit(BotSubmit(input_id="recover-tools", text="Recover from ordinary tool errors"))
            item = await consumed(app, "recover-tools")
            assert item.state == "completed", item.error
            assert not (await bot.snapshot()).state.paused
        else:
            receipt = await app.submit_thread(thread_id=target_id, prompt="Recover from ordinary tool errors")
            operation = await app.wait_root_operation(receipt.receipt_id)
            assert operation.status.value == "completed", operation
        assert step == len(plan)
        assert (await bot.notes.read(caller=target_id, thread_id=target_id)).content == "Recovered handoff"


async def test_native_explicit_tool_allowlist_handles_disabled_switches_and_suppresses_excluded_guidance(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    import yaml
    from a13n_harness.content import request_input_content
    from a13n_harness_ui.configuration import ResourceMutationRequest
    from a13n_harness_ui.model_runtime import HarnessUiModelResolver
    from a13n_harness_ui.surfaces import NewThreadDefaults
    from pydantic_ai.models.function import FunctionModel

    root = _write_configuration(tmp_path)
    agent_dir = tmp_path / "agents"
    note_agent = yaml.safe_load((agent_dir / "assistant.yaml").read_text())
    note_agent["id"] = "agent-notes-only"
    note_agent["name"] = "Notes Only"
    note_agent["tools"] = ["list_threads", "read_bot_note", "write_bot_note", "clear_bot_note", "post_to_inbox"]
    (agent_dir / "notes-only.yaml").write_text(yaml.safe_dump(note_agent, sort_keys=False))

    narrow_agent = yaml.safe_load((agent_dir / "assistant.yaml").read_text())
    narrow_agent["id"] = "agent-list-only"
    narrow_agent["name"] = "List Only"
    narrow_agent["tools"] = ["list_threads"]
    (agent_dir / "list-only.yaml").write_text(yaml.safe_dump(narrow_agent, sort_keys=False))

    root_data = yaml.safe_load(root.read_text())
    root_data["inbox"] = {"enabled": False}
    root_data["webui"] = {"bot": {"enabled": False}}
    root.write_text(yaml.safe_dump(root_data, sort_keys=False))

    observed: list[tuple[set[str], str, dict[str | None, Any]]] = []

    async def resolve(self, model_id, *, thread_id):
        async def model(messages, info):
            blocks = {item.metadata.source_id: item.value for item in request_input_content(messages[-1])}
            observed.append(({tool.name for tool in info.function_tools}, str(info.instructions or ""), blocks))
            yield "ok"

        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "resolve", resolve)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=root, host_mode="webui") as app:
        await ready(app)
        notes_thread = await app.create_thread(defaults=NewThreadDefaults(agent_id="agent-notes-only"))
        narrow_thread = await app.create_thread(defaults=NewThreadDefaults(agent_id="agent-list-only"))

        async def run_once(thread_id: str, text: str) -> None:
            receipt = await app.submit_thread(thread_id=thread_id, prompt=text)
            operation = await app.wait_root_operation(receipt.receipt_id)
            assert operation.status.value == "completed", operation

        # With Bot and Inbox off, explicit selectors must not fail with tool_selection_missing.
        gated = {"read_bot_note", "write_bot_note", "clear_bot_note", "post_to_inbox"}
        await run_once(notes_thread.thread_id, "Switches off")
        tools_off, instr_off, blocks_off = observed[-1]
        assert "list_threads" in tools_off and not (gated & tools_off)
        assert "<inbox>" not in instr_off and "post_to_inbox" not in instr_off
        assert "a13n-harness-ui.bot-collaboration" not in blocks_off
        assert "a13n-harness-ui.inbox-reminder" not in blocks_off

        # Enable both switches: notes_thread gets them, narrow_thread keeps only list_threads and gets no write/inbox guidance.
        root_data["inbox"] = {"enabled": True}
        root_data["webui"] = {"bot": {"enabled": True}}
        await app.mutate_configuration(
            relative_path=root.name,
            request=ResourceMutationRequest(content=yaml.safe_dump(root_data, sort_keys=False)),
        )

        await run_once(notes_thread.thread_id, "Switches on")
        tools_on, instr_on, blocks_on = observed[-1]
        assert {"list_threads", *gated} <= tools_on
        assert "<inbox>" in instr_on
        assert "Use write_bot_note early" in blocks_on["a13n-harness-ui.bot-collaboration"]

        await run_once(narrow_thread.thread_id, "Excluded by allowlist")
        narrow_tools, narrow_instr, narrow_blocks = observed[-1]
        assert "list_threads" in narrow_tools and not (gated & narrow_tools)
        assert "<inbox>" not in narrow_instr and "post_to_inbox" not in narrow_instr
        assert "a13n-harness-ui.inbox-reminder" not in narrow_blocks
        assert "a13n-harness-ui.bot-collaboration" not in narrow_blocks
        assert "a13n-harness-ui.bot-note" not in narrow_blocks
