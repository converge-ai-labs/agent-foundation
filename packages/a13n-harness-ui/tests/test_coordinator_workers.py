from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

import pytest
import yaml
from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.errors import StoreConflictError, ThreadError
from a13n_harness_ui.storage import ThreadConfigurationMutation
from a13n_harness_ui.surfaces import NewThreadDefaults, RootOperationStatus, ThreadMetadataMutation, ThreadMetadataPatch
from a13n_harness_ui.thread_capability import ThreadCollaborationCapability
from anyio import Event, fail_after

from .test_app import _CompletedReconstructor, _settings, _SlowReconstructor
from .test_coordinators import coordinator_configuration, create_coordinator
from .test_thread_collaboration import controller

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]


async def test_unarchived_worker_count_updates_navigation_and_invalidates_owner(tmp_path: Path) -> None:
    root = coordinator_configuration(tmp_path)
    settings = _settings(tmp_path / "data")
    defaults = NewThreadDefaults(project_id="project-main")
    async with open_harness_ui_app(settings, configuration_path=root, host_mode="webui") as app:
        lead = await app.create_thread(defaults=defaults, coordinator=True)
        another = await app.create_thread(defaults=defaults, coordinator=True)
        ordinary = await app.create_thread(defaults=defaults)
        ids = (lead.thread_id, another.thread_id, ordinary.thread_id)

        async def assert_counts(expected: int) -> None:
            counts = dict(zip(ids, (expected, 0, 0), strict=True))
            assert (await app.get_thread(lead.thread_id)).thread.unarchived_worker_count == expected
            assert {
                item.thread_id: item.unarchived_worker_count
                for item in (await app.lookup_threads(thread_ids=ids)).threads
            } == counts
            assert {
                row.thread.thread_id: row.thread.unarchived_worker_count
                for row in await app.lookup_thread_activity(thread_ids=ids)
            } == counts
            for project_id in ("project-main", None):
                page = await app.thread_activity(project_id=project_id, independent_only=True)
                assert {row.thread.thread_id: row.thread.unarchived_worker_count for row in page.rows} == counts

        await assert_counts(0)
        async with app._summary_hub.subscribe() as hints:

            async def assert_worker_hints(worker_id: str) -> None:
                pending = {lead.thread_id, worker_id}
                with fail_after(3):
                    while pending:
                        hint = await hints.receive()
                        if hint.kind == "thread" and hint.thread_id is not None:
                            pending.discard(hint.thread_id)

            worker = await app.create_thread(defaults=defaults, coordinator_thread_id=lead.thread_id)
            await assert_worker_hints(worker.thread_id)
            await assert_counts(1)
            second = await app.create_thread(defaults=defaults, coordinator_thread_id=lead.thread_id)
            await assert_worker_hints(second.thread_id)
            await assert_counts(2)
            for item, count in ((worker, 1), (second, 0)):
                archived = await app.update_thread_metadata(
                    thread_id=item.thread_id,
                    mutation=ThreadMetadataMutation(
                        expected_version=item.metadata_version, patch=ThreadMetadataPatch(archived=True)
                    ),
                )
                assert archived.archived
                await assert_worker_hints(item.thread_id)
                await assert_counts(count)
            restored = await app.update_thread_metadata(
                thread_id=second.thread_id,
                mutation=ThreadMetadataMutation(
                    expected_version=archived.metadata_version, patch=ThreadMetadataPatch(archived=False)
                ),
            )
            await assert_worker_hints(second.thread_id)
            await assert_counts(1)
            await app.delete_thread(thread_id=restored.thread_id, expected_version=restored.metadata_version)
            await assert_worker_hints(restored.thread_id)
            await assert_counts(0)


async def test_creation_owns_only_new_lead_workers_and_retains_failed_admission(tmp_path: Path, monkeypatch) -> None:
    root = coordinator_configuration(tmp_path)
    settings = _settings(tmp_path / "data")
    async with open_harness_ui_app(settings, configuration_path=root, host_mode="webui") as app:
        lead = await create_coordinator(app, "project-main")
        ordinary = await app.create_thread(defaults=NewThreadDefaults(project_id="project-main"))
        composition = (await app._root_runs._executor.capture(thread_id=lead.thread_id, prompt="Plan")).published.value
        observed = []

        async def reject(**kwargs):
            created = (await app.get_thread(kwargs["thread_id"])).thread
            observed.append(created)
            raise ThreadError("Admission rejected", code="test_rejected")

        monkeypatch.setattr(app._root_runs, "submit_prompt", reject)
        tools = ThreadCollaborationCapability(
            controller=controller(app), source_thread_id=lead.thread_id, composition=composition
        )
        ctx = SimpleNamespace(deps=SimpleNamespace(thread_id=lead.thread_id))
        managed = await tools.create_worker(ctx, prompt="Work")
        for project_id in ("current", "project-main", "project-other", None):
            peer = await tools.create_thread(ctx, prompt="Independent task", project_id=project_id)
            assert not peer["ok"] and peer["error"]["code"] == "test_rejected"
            assert peer["thread_url"] == f"/threads/{peer['thread_id']}"
            created = observed[-1]
            assert peer["thread_id"] == created.thread_id
            assert created.role == "ordinary"
            assert created.configuration.project_id == ("project-main" if project_id == "current" else project_id)
        other_coordinator = await tools.create_thread(
            ctx, prompt="Coordinate", project_id="project-other", coordinator=True
        )
        assert other_coordinator["error"]["code"] == "test_rejected"
        assert other_coordinator["thread_id"] == observed[-1].thread_id
        assert observed[-1].role == "coordinator" and observed[-1].configuration.project_id == "project-other"
        rejected = await tools.create_thread(ctx, prompt="Coordinate", project_id=None, coordinator=True)
        assert rejected["error"]["code"] == "thread_project_missing" and "thread_id" not in rejected
        with pytest.raises(ThreadError) as conflict:
            await controller(app).create_thread(
                source_thread_id=lead.thread_id,
                prompt="Conflicting role",
                title=None,
                agent_id=None,
                worker=True,
                coordinator=True,
            )
        assert conflict.value.code == "thread_role_conflict"
        ordinary_tools = ThreadCollaborationCapability(controller=controller(app), source_thread_id=ordinary.thread_id)
        ordinary_ctx = SimpleNamespace(deps=SimpleNamespace(thread_id=ordinary.thread_id))
        independent = await ordinary_tools.create_thread(ordinary_ctx, prompt="Independent task")
        refused = await ordinary_tools.create_worker(ordinary_ctx, prompt="Work")
        assert refused["error"]["code"] == "coordinator_required"
        assert not managed["ok"] and not independent["ok"]
        for created in (managed, independent):
            assert created["thread_url"] == f"/threads/{created['thread_id']}"
        worker = observed[0]
        assert worker.thread_id == managed["thread_id"]
        assert worker.coordinator_thread_id == lead.thread_id and worker.parent_thread_id is None
        assert worker.configuration.agent_source.id == "agent-assistant"
        assert worker.configuration.default_model_id is None
        assert observed[-1].coordinator_thread_id is None
        assert (await app.get_thread(ordinary.thread_id)).thread.coordinator_thread_id is None
        assert (await app.list_threads()).total == 9
    async with open_harness_ui_app(settings, configuration_path=root, host_mode="webui") as app:
        assert (await app.get_thread(worker.thread_id)).thread.coordinator_thread_id == lead.thread_id
        assert (await app.get_thread(independent["thread_id"])).thread.coordinator_thread_id is None


async def test_coordinator_opens_a_project_peer_without_ownership_or_followup(tmp_path: Path, monkeypatch) -> None:
    import json

    from a13n_harness.content import request_input_content
    from a13n_harness_ui.model_runtime import HarnessUiModelResolver
    from anyio import Event
    from pydantic_ai.messages import TextContent, ToolReturnPart
    from pydantic_ai.models.function import DeltaToolCall, FunctionModel

    root = coordinator_configuration(tmp_path)
    first_prompt = "Discuss release planning."
    peer_settled = Event()
    created = {}
    peer_inputs = []

    async def resolve(self, context, model_id):
        thread_id = context.deps.thread_id

        async def model(messages, info):
            if thread_id != lead.thread_id:
                peer_inputs.extend(request_input_content(messages[-1]))
                yield "Release outline"
                return
            assert {"create_thread", "create_worker"} <= {tool.name for tool in info.function_tools}
            returns = [part for part in messages[-1].parts if isinstance(part, ToolReturnPart)]
            if returns:
                created.update(returns[0].content)
                yield f"[Release planning]({created['thread_url']})"
            else:
                yield {
                    0: DeltaToolCall(
                        name="create_thread",
                        json_args=json.dumps({"project_id": "project-main", "prompt": first_prompt}),
                        tool_call_id="make-peer",
                    )
                }

        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=root, host_mode="webui") as app:
        lead = await create_coordinator(app)
        await app.set_auto_followup(lead.thread_id, True)
        on_settled = app._root_runs._on_settled
        assert on_settled is not None

        async def observe_settlement(project_id, operation):
            await on_settled(project_id, operation)
            if operation.receipt.thread_id != lead.thread_id:
                peer_settled.set()

        monkeypatch.setattr(app._root_runs, "_on_settled", observe_settlement)
        receipt = await app.submit_thread(thread_id=lead.thread_id, prompt="Open a separate release planning chat.")
        with fail_after(15):
            assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
            assert created["ok"], created
            peer_id = created["thread_id"]
            assert created["thread_url"] == f"/threads/{peer_id}"
            assert (
                await app.wait_root_operation(created["receipt"]["receipt_id"])
            ).status is RootOperationStatus.completed
            await peer_settled.wait()

        hidden = next(
            item for item in peer_inputs if item.metadata.source_id == "a13n-harness-ui.thread-message-context"
        )
        assert isinstance(hidden.value, TextContent)
        assert hidden.value.content == f"Message from Thread {lead.thread_id}. Requesting Project: project-main."
        assert hidden.metadata.display is False
        assert any(
            isinstance(item.value, TextContent) and item.value.content == first_prompt and item.metadata.display
            for item in peer_inputs
        )
        peer = (await app.get_thread(peer_id)).thread
        assert peer.role == "ordinary"
        assert peer.configuration.project_id == "project-main"
        assert peer.parent_thread_id is None and peer.coordinator_thread_id is None
        assert peer.excerpt.first_input == first_prompt
        top_level = await app.thread_activity(project_id="project-main", independent_only=True)
        assert {row.thread.thread_id for row in top_level.rows} == {lead.thread_id, peer_id}
        tools = controller(app)
        workers = await tools.list_threads(
            source_thread_id=lead.thread_id, query=None, cursor=None, limit=20, coordinator_thread_id=lead.thread_id
        )
        assert workers["total"] == 0
        visible_peer = await tools.get_thread(
            source_thread_id=lead.thread_id, thread_id=peer_id, history_cursor=None, history_limit=10
        )
        assert visible_peer["thread"]["thread"]["thread_id"] == peer_id
        latest = await app._root_runs.latest(lead.thread_id)
        assert latest is not None and latest.receipt == receipt
        transcript = await app.get_thread_transcript(thread_id=lead.thread_id)
        assert any(
            part.text == f"[Release planning](/threads/{peer_id})"
            for entry in transcript.entries
            for part in entry.parts
        )


async def test_independent_roots_collaborate_with_peers_and_workers_without_gaining_schedule_authority(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    root = coordinator_configuration(tmp_path)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=root, host_mode="webui") as app:
        app._root_runs._executor._agents = _CompletedReconstructor()
        lead = await create_coordinator(app, "project-main")
        other_lead = await create_coordinator(app, "project-other")
        ordinary = await app.create_thread(defaults=NewThreadDefaults(project_id=None))
        worker = await app.create_thread(coordinator_thread_id=lead.thread_id)
        other_worker = await app.create_thread(coordinator_thread_id=other_lead.thread_id)
        for owner in (lead, other_lead):
            await app.set_auto_followup(owner.thread_id, False)
        calls = []
        submit_prompt = app._root_runs.submit_prompt

        async def capture_admission(**kwargs):
            calls.append((kwargs["thread_id"], kwargs["inherit_interactive_schedules"]))
            return await submit_prompt(**kwargs)

        monkeypatch.setattr(app._root_runs, "submit_prompt", capture_admission)
        tools = controller(app)
        reciprocal_pairs = ((lead, ordinary), (lead, other_lead), (lead, other_worker), (ordinary, worker))
        for source, target in (*reciprocal_pairs, (worker, lead)):
            await tools.get_thread(
                source_thread_id=source.thread_id, thread_id=target.thread_id, history_cursor=None, history_limit=20
            )
            result = await tools.send_thread_message(
                source_thread_id=source.thread_id, thread_id=target.thread_id, message="Continue"
            )
            assert result["ok"] and result["mode"] == "run"
            await app.wait_root_operation(result["receipt"]["receipt_id"])
        assert calls == [(target.thread_id, False) for _, target in reciprocal_pairs] + [(lead.thread_id, True)]


async def test_worker_identity_is_captured_each_run_without_inheriting_lead_role(tmp_path: Path) -> None:
    root = coordinator_configuration(tmp_path)
    settings = _settings(tmp_path / "data")
    async with open_harness_ui_app(settings, configuration_path=root, host_mode="webui") as app:
        lead = await create_coordinator(app, "project-main")
        worker = await app.create_thread(
            defaults=NewThreadDefaults(project_id="project-main"), coordinator_thread_id=lead.thread_id
        )
    async with open_harness_ui_app(settings, configuration_path=root, host_mode="webui") as app:
        for _ in range(2):
            composition = (
                await app._root_runs._executor.capture(thread_id=worker.thread_id, prompt="Continue")
            ).published.value
            assert composition.coordinator_thread_id == lead.thread_id
            assert composition.role == "worker"
            capability = ThreadCollaborationCapability(
                controller=controller(app), source_thread_id=worker.thread_id, composition=composition
            )
            instructions = capability.get_instructions()
            assert f"managed worker of Coordinator {lead.thread_id}" in instructions
            assert "When a user messages you directly" in instructions
            assert "Do not create another root" in instructions
            assert {"create_thread", "create_worker", "stop_thread"}.isdisjoint(capability.get_toolset().tools)
            assert "Agent creation agents:" not in instructions
        with pytest.raises(ThreadError, match="Ask your Coordinator"):
            await controller(app).create_thread(
                source_thread_id=worker.thread_id, prompt="Nested", title=None, agent_id=None
            )
        with pytest.raises(ThreadError, match="own Project"):
            await controller(app).create_thread(
                worker=True,
                source_thread_id=lead.thread_id,
                prompt="Outside",
                title=None,
                agent_id=None,
                project_id="project-other",
            )
        with pytest.raises(StoreConflictError, match="cannot move"):
            await app.update_thread_configuration(
                thread_id=worker.thread_id,
                mutation=ThreadConfigurationMutation.model_validate(
                    {"expected_version": worker.configuration.version, "patch": {"project_id": None}}
                ),
            )
        before = (await app.list_threads()).total
        with pytest.raises(ThreadError, match="Coordinator's Project"):
            await app.create_thread(
                defaults=NewThreadDefaults(project_id="project-other"), coordinator_thread_id=lead.thread_id
            )
        assert (await app.list_threads()).total == before


@pytest.mark.parametrize("lead_is_newest", [False, True])
async def test_ownership_filters_before_pagination_and_binds_cursors(tmp_path: Path, lead_is_newest: bool) -> None:
    root = coordinator_configuration(tmp_path)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=root) as app:
        lead = await create_coordinator(app, "project-main")
        _normal = [
            await app.create_thread(title=f"Normal {index}", defaults=NewThreadDefaults(project_id="project-main"))
            for index in range(5)
        ]
        workers = [
            await app.create_thread(
                title=f"Worker {index}",
                defaults=NewThreadDefaults(project_id="project-main"),
                coordinator_thread_id=lead.thread_id,
            )
            for index in range(7)
        ]
        if lead_is_newest:
            await app._store.threads.touch(lead.thread_id)
        page = await app.thread_activity(project_id="project-main", independent_only=True, limit=5, include_active=True)
        assert len(page.rows) == 5 and page.total == 6 and page.next_cursor is not None
        assert all(row.thread.role != "worker" for row in page.rows)
        children = await app.thread_activity(
            project_id="project-main", coordinator_thread_id=lead.thread_id, limit=5, include_active=True
        )
        assert children.total == 7 and len(children.rows) == 5
        more = await app.thread_activity(
            project_id="project-main",
            coordinator_thread_id=lead.thread_id,
            cursor=children.next_cursor,
            limit=5,
            include_active=True,
        )
        assert len(more.rows) == 2 and more.next_cursor is None
        assert {row.thread.thread_id for row in (*children.rows, *more.rows)} == {
            thread.thread_id for thread in workers
        }
        assert all(row.thread.coordinator_thread_id == lead.thread_id for row in more.rows)
        with pytest.raises(ThreadError, match="another query"):
            await app.thread_activity(
                project_id="project-main", independent_only=True, cursor=children.next_cursor, include_active=True
            )
        with pytest.raises(ThreadError, match="not both"):
            await app.thread_activity(
                project_id="project-main", independent_only=True, coordinator_thread_id=lead.thread_id
            )
        # Search keeps managed roots discoverable, independently of sidebar membership.
        search = await app.thread_activity(project_id=None, query="Worker")
        assert search.total == 7


async def test_thread_discovery_filters_global_scope_and_preserves_worker_scope(tmp_path: Path, monkeypatch) -> None:
    root = coordinator_configuration(tmp_path)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=root, host_mode="webui") as app:
        first = await create_coordinator(app, "project-main")
        second = await create_coordinator(app, "project-other")
        ordinary = await app.create_thread(defaults=NewThreadDefaults(project_id=None))
        own = await app.create_thread(title="Managed task one", coordinator_thread_id=first.thread_id)
        sibling = await app.create_thread(title="Managed task two", coordinator_thread_id=first.thread_id)
        external = await app.create_thread(title="Managed task three", coordinator_thread_id=second.thread_id)
        archived = await app.create_thread(defaults=NewThreadDefaults(project_id=None))
        await app.update_thread_metadata(
            thread_id=archived.thread_id,
            mutation=ThreadMetadataMutation(
                expected_version=archived.metadata_version, patch=ThreadMetadataPatch(archived=True)
            ),
        )
        bot = await app._threads.bot_thread()
        live = await app._threads.live_thread(configuration_root=root.parent)
        tools = controller(app)
        active_reads = 0

        async def active_thread_ids():
            nonlocal active_reads
            active_reads += 1
            return (ordinary.thread_id, own.thread_id)

        monkeypatch.setattr(app._root_runs, "active_thread_ids", active_thread_ids)

        async def list_page(source, **filters):
            return await tools.list_threads(
                source_thread_id=source.thread_id, **({"query": None, "cursor": None, "limit": 20} | filters)
            )

        def thread_ids(page):
            return {item["thread_id"] for item in page["threads"]}

        all_visible = {thread.thread_id for thread in (first, second, ordinary, own, sibling, external, bot, live)}
        for source in (first, ordinary, bot, live):
            assert thread_ids(await list_page(source)) == all_visible
        assert active_reads == 0
        assert thread_ids(await list_page(first, active_only=True)) == {ordinary.thread_id, own.thread_id}
        assert thread_ids(await list_page(ordinary, active_only=False)) == all_visible - {
            ordinary.thread_id,
            own.thread_id,
        }
        assert active_reads == 2
        assert thread_ids(await list_page(first, projectless=True)) == {
            ordinary.thread_id,
            bot.thread_id,
            live.thread_id,
        }
        assert thread_ids(await list_page(first, project_id="project-other")) == {second.thread_id, external.thread_id}
        assert thread_ids(await list_page(first, include_archived=True)) == all_visible | {archived.thread_id}
        with pytest.raises(ThreadError, match="only one Project filter"):
            await list_page(first, projectless=True, project_id="project-main")

        page = await list_page(ordinary, query="Managed task", coordinator_thread_id=first.thread_id, limit=1)
        assert page["total"] == 2 and page["next_cursor"]
        more = await list_page(
            first, query="Managed task", coordinator_thread_id=first.thread_id, cursor=page["next_cursor"]
        )
        assert thread_ids(page) | thread_ids(more) == {own.thread_id, sibling.thread_id}
        for source, overrides in (
            (own, {}),
            (first, {"coordinator_thread_id": second.thread_id}),
            (first, {"active_only": False}),
        ):
            with pytest.raises(ThreadError, match="another query"):
                await list_page(
                    source,
                    **(
                        {
                            "query": "Managed task",
                            "coordinator_thread_id": first.thread_id,
                            "cursor": page["next_cursor"],
                        }
                        | overrides
                    ),
                )
        assert thread_ids(await list_page(own)) == {own.thread_id, first.thread_id}
        assert thread_ids(await list_page(own, active_only=True)) == {own.thread_id}
        assert thread_ids(await list_page(own, coordinator_thread_id=second.thread_id)) == set()
        for target in (own, first, archived):
            source = ordinary if target == archived else own
            assert (
                await tools.get_thread(
                    source_thread_id=source.thread_id, thread_id=target.thread_id, history_cursor=None, history_limit=20
                )
            )["thread"]["thread"]["thread_id"] == target.thread_id
        with pytest.raises(ThreadError) as denied_archive:
            await tools.send_thread_message(
                source_thread_id=first.thread_id, thread_id=archived.thread_id, message="Report"
            )
        assert denied_archive.value.code == "thread_archived"
        for target in (second, ordinary, sibling, external, bot, live):
            with pytest.raises(ThreadError, match="not accessible"):
                await tools.get_thread(
                    source_thread_id=own.thread_id, thread_id=target.thread_id, history_cursor=None, history_limit=20
                )
        for target_id in (
            second.thread_id,
            ordinary.thread_id,
            sibling.thread_id,
            external.thread_id,
            bot.thread_id,
            live.thread_id,
            "bot",
            "live",
        ):
            with pytest.raises(ThreadError) as denied:
                await tools.send_thread_message(source_thread_id=own.thread_id, thread_id=target_id, message="Report")
            assert denied.value.code == "thread_access_denied"


async def test_native_coordinator_creates_and_runs_an_acp_worker(tmp_path: Path) -> None:
    import json

    from .acp_execution_support import _PEER, _resource

    root = coordinator_configuration(tmp_path)
    resources = tmp_path / "acp_agents"
    resources.mkdir()
    resource = _resource().model_copy(
        update={
            "args": (str(_PEER), "ui", "option-defaults"),
            "default_options": {"reasoning_effort": "high", "model": "b"},
        }
    )
    (resources / "fixture.yaml").write_text(json.dumps(resource.model_dump(mode="json", exclude_none=True)))
    other = resource.model_copy(
        update={
            "id": "acp-other",
            "command": "/not-installed/acp",
            "default_options": {
                "mode": False,
                "reasoning_effort": "x" * 150,
                "thought_level": "high",
                "model": "  model\n  a  ",
                "custom": "not profile metadata",
            },
        }
    )
    (resources / "other.yaml").write_text(other.model_dump_json(exclude_none=True))
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=root, host_mode="webui") as app:
        lead = await create_coordinator(app)
        compose = (await app._root_runs._executor.capture(thread_id=lead.thread_id, prompt="Plan")).published.value
        tools = ThreadCollaborationCapability(
            controller=controller(app), source_thread_id=lead.thread_id, composition=compose
        )
        ctx = SimpleNamespace(deps=SimpleNamespace(thread_id=lead.thread_id))
        instructions = tools.get_instructions()
        assert "Fixture; ACP; configured defaults: model=b, reasoning_effort=high" in instructions
        long_label = "x" * 128
        assert f"model=model a, thought_level=high, reasoning_effort={long_label}, mode=false" in instructions
        assert "not profile metadata" not in instructions

        listed = await tools.list_agents(ctx, limit=1)
        assert listed["agents"][0]["id"] == resource.id
        assert listed["agents"][0]["default_options"] == {"model": "b", "reasoning_effort": "high"}
        next_page = await tools.list_agents(ctx, cursor=listed["next_cursor"], limit=1)
        other_summary = next_page["agents"][0]
        assert other_summary["id"] == other.id and other_summary["model_id"] is None
        assert list(other_summary["default_options"].items()) == [
            ("model", "model a"),
            ("thought_level", "high"),
            ("reasoning_effort", long_label),
            ("mode", False),
        ]
        exposed = {item.agent_id: item.model_dump() for item in (await app.thread_selectors()).agents}
        assert exposed[other.id]["default_options"] == other_summary["default_options"]
        assert "default_options" not in exposed["agent-assistant"]

        snapshot = json.loads(compose.model_dump_json())
        assert (
            type(compose).model_validate_json(json.dumps(snapshot, sort_keys=True)).creation_agents
            == compose.creation_agents
        )
        old_choice = next(item for item in snapshot["creation_agents"] if item["id"] == resource.id)
        del old_choice["default_options"]
        legacy = type(compose).model_validate_json(json.dumps(snapshot))
        restored = next(item for item in legacy.creation_agents if item.id == resource.id)
        assert restored.default_options == {} and "default_options" not in restored.model_dump()

        with pytest.raises(ThreadError) as denied:
            await controller(app).create_thread(
                source_thread_id=lead.thread_id,
                prompt="worker task",
                title=None,
                agent_id=resource.id,
                model_id="model-secondary",
                worker=True,
                source_composition=compose,
            )
        assert denied.value.code == "thread_model_invalid"
        created = await tools.create_worker(ctx, prompt="worker task", agent_id=resource.id)
        assert created["ok"], created
        worker = (await app.get_thread(created["thread_id"])).thread
        assert worker.coordinator_thread_id == lead.thread_id
        assert worker.configuration.agent_source.kind == "acp_agent" and worker.configuration.default_model_id is None
        outcome = await app.wait_root_operation(created["receipt"]["receipt_id"])
        assert outcome.status == "completed", outcome.failure
        detail = await app.get_thread(worker.thread_id)
        assert detail.thread.excerpt.latest_reply == "done:worker task"
        assert detail.model_display is not None
        assert (detail.model_display.model_name, detail.model_display.thinking_summary) == ("Model B", "High")


async def test_agent_and_self_creation_work_without_allowed_models_while_model_override_requires_allowlist(
    tmp_path: Path,
) -> None:
    import json

    from .acp_execution_support import _PEER, _resource

    root = coordinator_configuration(tmp_path)
    document = yaml.safe_load(root.read_text())
    document["agent_creation"] = {"allowed_models": []}
    root.write_text(yaml.safe_dump(document))
    resources = tmp_path / "acp_agents"
    resources.mkdir()
    acp = _resource().model_copy(update={"args": (str(_PEER), "ui")})
    (resources / "fixture.yaml").write_text(json.dumps(acp.model_dump(mode="json", exclude_none=True)))

    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=root, host_mode="webui") as app:
        app._root_runs._executor._agents = _CompletedReconstructor()
        lead = await create_coordinator(app)
        await app.set_auto_followup(lead.thread_id, False)
        compose = (await app._root_runs._executor.capture(thread_id=lead.thread_id, prompt="Plan")).published.value
        tools = ThreadCollaborationCapability(
            controller=controller(app), source_thread_id=lead.thread_id, composition=compose
        )
        assert "create_worker" in tools.get_toolset().tools
        ctx = SimpleNamespace(deps=SimpleNamespace(thread_id=lead.thread_id))

        # 1. Self Agent inheritance without model override works with empty allowed_models.
        self_worker = await tools.create_worker(ctx, prompt="self worker")
        assert self_worker["ok"], self_worker
        await app.wait_root_operation(self_worker["receipt"]["receipt_id"])
        saved_self = (await app.get_thread(self_worker["thread_id"])).thread
        assert saved_self.configuration.agent_source.id == "agent-assistant"
        assert saved_self.configuration.default_model_id is None

        # 2. Explicit configured native Agent uses its own configured model without allowed_models.
        named_worker = await tools.create_worker(ctx, prompt="named worker", agent_id="agent-worker")
        assert named_worker["ok"], named_worker
        await app.wait_root_operation(named_worker["receipt"]["receipt_id"])
        saved_named = (await app.get_thread(named_worker["thread_id"])).thread
        assert saved_named.configuration.agent_source.id == "agent-worker"
        assert saved_named.configuration.default_model_id is None

        # 3. Explicit configured ACP Agent works with empty allowed_models.
        acp_worker = await tools.create_worker(ctx, prompt="acp worker", agent_id=acp.id)
        assert acp_worker["ok"], acp_worker
        await app.wait_root_operation(acp_worker["receipt"]["receipt_id"])

        # 4. Explicit model override ("self agent change model") requires allowed_models.
        denied = await tools.create_worker(ctx, prompt="override", model="model-secondary")
        assert not denied["ok"] and denied["error"]["code"] == "creation_model_not_allowed"

        document["agent_creation"] = {"allowed_models": ["model-secondary"]}
        root.write_text(yaml.safe_dump(document))
        await app.reload_configuration()
        reloaded = (await app._root_runs._executor.capture(thread_id=lead.thread_id, prompt="Plan 2")).published.value
        stale_root = reloaded.root.model_copy(
            update={"model": reloaded.root.model.model_copy(update={"model_id": "model-deleted"})}
        )
        allowed_tools = ThreadCollaborationCapability(
            controller=controller(app),
            source_thread_id=lead.thread_id,
            composition=reloaded.model_copy(update={"root": stale_root}),
        )
        overridden = await allowed_tools.create_worker(ctx, prompt="override ok", model="model-secondary")
        assert overridden["ok"], overridden
        await app.wait_root_operation(overridden["receipt"]["receipt_id"])
        saved_overridden = (await app.get_thread(overridden["thread_id"])).thread
        assert saved_overridden.configuration.agent_source.id == "agent-assistant"
        assert saved_overridden.configuration.default_model_id == "model-secondary"


async def test_acp_coordinator_with_native_default_agent_and_allowlist_enforcement(tmp_path: Path) -> None:
    import json

    from .acp_execution_support import _PEER, _resource

    root = coordinator_configuration(tmp_path)
    resources = tmp_path / "acp_agents"
    resources.mkdir()
    acp = _resource().model_copy(update={"args": (str(_PEER), "ui")})
    (resources / "fixture.yaml").write_text(json.dumps(acp.model_dump(mode="json", exclude_none=True)))
    document = yaml.safe_load(root.read_text())
    for name, description in (
        ("agents/worker.yaml", "Review changes\n for correctness."),
        ("models/primary.yaml", "Deep reasoning."),
    ):
        resource_path = tmp_path / name
        resource = yaml.safe_load(resource_path.read_text())
        resource["description"] = description
        resource_path.write_text(yaml.safe_dump(resource))
    document["agent_creation"] = {
        "allowed_agents": ["agent-worker"],
        "default_agent": "agent-worker",
        "allowed_models": ["model-primary"],
        "default_model": "model-primary",
    }
    root.write_text(yaml.safe_dump(document))

    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=root, host_mode="webui") as app:
        app._root_runs._executor._agents = _CompletedReconstructor()
        # ACP Coordinator delegates without agent_id -> resolves native default_agent cleanly (not inheriting_self).
        lead = await app.create_thread(defaults=NewThreadDefaults(project_id="project-main", agent_id=acp.id))
        lead = await app.promote_coordinator(lead.thread_id)
        await app.set_auto_followup(lead.thread_id, False)
        compose = (await app._root_runs._executor.capture(thread_id=lead.thread_id, prompt="Plan")).published.value
        tools = ThreadCollaborationCapability(
            controller=controller(app), source_thread_id=lead.thread_id, composition=compose
        )
        ctx = SimpleNamespace(deps=SimpleNamespace(thread_id=lead.thread_id))

        instructions = tools.get_instructions()
        assert (
            "agent-worker (Worker; native; model: model-secondary) (default): Review changes for correctness."
            in instructions
        )
        assert "Agent creation models:\n- model-primary" in instructions
        assert "fallback for an unbound native Agent): Deep reasoning." in instructions
        assert "If no Model resolves for a native Agent, use model-primary." in instructions
        assert "Omit model to use model-primary." not in instructions

        # list_agents is filtered to allowed_agents; human selectors remain unfiltered.
        listed = await tools.list_agents(ctx, limit=20)
        assert listed["ok"] and listed["total"] == 1
        assert [item["id"] for item in listed["agents"]] == ["agent-worker"]
        assert listed["agents"][0]["description"] == "Review changes\n for correctness."
        listed_models = {item["id"]: item for item in (await tools.list_models(ctx, limit=20))["models"]}
        assert listed_models["model-primary"]["description"] == "Deep reasoning."
        assert listed_models["model-primary"]["allowed_for_creation"] is True
        assert listed_models["model-secondary"]["allowed_for_creation"] is False
        human_selectors = await app.thread_selectors()
        assert {item.agent_id for item in human_selectors.agents} == {"agent-assistant", "agent-worker", acp.id}
        assert (
            next(model for model in human_selectors.models if model.model_id == "model-primary").description
            == "Deep reasoning."
        )
        assert type(compose).model_validate_json(compose.model_dump_json()).creation_agents == compose.creation_agents

        # Omitting agent_id uses agent-worker with its own defaults (not ACP self-inheritance).
        created = await tools.create_worker(ctx, prompt="native worker task")
        assert created["ok"], created
        await app.wait_root_operation(created["receipt"]["receipt_id"])
        worker = (await app.get_thread(created["thread_id"])).thread
        assert worker.configuration.agent_source.kind == "agent"
        assert worker.configuration.agent_source.id == "agent-worker"
        assert worker.configuration.default_model_id is None
        assert worker.configuration.mcp_server_ids == ()

        # Explicit disallowed agent_id (both native and ACP) fails with creation_agent_not_allowed.
        for disallowed in ("agent-assistant", acp.id):
            denied = await tools.create_worker(ctx, prompt="denied", agent_id=disallowed)
            assert not denied["ok"] and denied["error"]["code"] == "creation_agent_not_allowed"
            assert "agent-worker" in denied["error"]["message"]


async def test_native_coordinator_with_acp_default_agent_and_empty_allowed_agents_disables_creation(
    tmp_path: Path,
) -> None:
    import json

    from .acp_execution_support import _PEER, _resource

    root = coordinator_configuration(tmp_path)
    resources = tmp_path / "acp_agents"
    resources.mkdir()
    acp = _resource().model_copy(update={"args": (str(_PEER), "ui")})
    (resources / "fixture.yaml").write_text(json.dumps(acp.model_dump(mode="json", exclude_none=True)))
    document = yaml.safe_load(root.read_text())
    document["agent_creation"] = {
        "allowed_agents": [acp.id],
        "default_agent": acp.id,
        "allowed_models": ["model-primary"],
    }
    root.write_text(yaml.safe_dump(document))

    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=root, host_mode="webui") as app:
        lead = await create_coordinator(app)
        await app.set_auto_followup(lead.thread_id, False)
        compose = (await app._root_runs._executor.capture(thread_id=lead.thread_id, prompt="Plan")).published.value
        assert compose.can_create_threads is True
        tools = ThreadCollaborationCapability(
            controller=controller(app), source_thread_id=lead.thread_id, composition=compose
        )
        ctx = SimpleNamespace(deps=SimpleNamespace(thread_id=lead.thread_id))

        # Native Coordinator omitting agent_id resolves ACP default_agent and rejects Harness model overrides.
        denied_model = await tools.create_worker(ctx, prompt="bad model", model="model-primary")
        assert not denied_model["ok"] and denied_model["error"]["code"] == "thread_model_invalid"
        created = await tools.create_worker(ctx, prompt="acp default task")
        assert created["ok"], created
        worker = (await app.get_thread(created["thread_id"])).thread
        assert worker.configuration.agent_source.kind == "acp_agent"
        assert worker.configuration.agent_source.id == acp.id
        outcome = await app.wait_root_operation(created["receipt"]["receipt_id"])
        assert outcome.status == "completed", outcome.failure

        # Explicit allowed_agents: [] hides both creation tools.
        document["agent_creation"] = {"allowed_agents": [], "allowed_models": ["model-primary"]}
        root.write_text(yaml.safe_dump(document))
        await app.reload_configuration()
        disabled = (await app._root_runs._executor.capture(thread_id=lead.thread_id, prompt="Plan 2")).published.value
        assert disabled.can_create_threads is False
        disabled_tools = ThreadCollaborationCapability(
            controller=controller(app), source_thread_id=lead.thread_id, composition=disabled
        )
        assert {"create_worker", "create_thread"}.isdisjoint(disabled_tools.get_toolset().tools)
        assert "Agent creation is disabled" in disabled_tools.get_instructions()
        assert "Project's + button" in disabled_tools.get_instructions()
        empty_agents = await disabled_tools.list_agents(ctx, limit=20)
        assert empty_agents["ok"] and empty_agents["total"] == 0 and empty_agents["agents"] == []
        for create in (disabled_tools.create_thread, disabled_tools.create_worker):
            blocked = await create(ctx, prompt="blocked")
            assert not blocked["ok"] and blocked["error"]["code"] == "creation_agent_not_allowed"
        assert (await app.list_threads()).total == 2


async def test_archiving_coordinator_is_rejected_while_unarchived_worker_is_active(tmp_path: Path, monkeypatch) -> None:
    from a13n_harness_ui.errors import RunCoordinationError
    from a13n_harness_ui.model_runtime import HarnessUiModelResolver
    from anyio import Event
    from pydantic_ai.models.function import FunctionModel

    root = coordinator_configuration(tmp_path)
    started = Event()
    release = Event()

    async def stream(messages, info):
        started.set()
        await release.wait()
        yield "Worker complete."

    async def model(self, context, model_id):
        return FunctionModel(stream_function=stream)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", model)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=root, host_mode="webui") as app:
        defaults = NewThreadDefaults(project_id="project-main", agent_id="agent-assistant")
        lead = await app.create_thread(defaults=defaults, coordinator=True)
        await app.set_auto_followup(lead.thread_id, False)
        worker = await app.create_thread(defaults=defaults, coordinator_thread_id=lead.thread_id)

        # Idle owned worker does not block archiving eligibility.
        assert "archive" in (await app.get_thread(lead.thread_id)).available_actions
        page = await app.thread_activity(project_id="project-main", include_active=True)
        lead_row = next(row for row in page.rows if row.thread.thread_id == lead.thread_id)
        assert "archive" in lead_row.available_actions

        async with app._summary_hub.subscribe() as hints:

            async def wait_for_coordinator_hint() -> None:
                with fail_after(3):
                    while True:
                        hint = await hints.receive()
                        if hint.kind == "thread" and hint.thread_id == lead.thread_id:
                            return

            receipt = await app.submit_thread(thread_id=worker.thread_id, prompt="Run long task")
            with fail_after(3):
                await started.wait()
            await wait_for_coordinator_hint()

            # Active unarchived worker removes "archive" from detail/activity actions and rejects archive mutations.
            assert "archive" not in (await app.get_thread(lead.thread_id)).available_actions
            active_page = await app.thread_activity(project_id="project-main", include_active=True)
            busy_lead_row = next(row for row in active_page.rows if row.thread.thread_id == lead.thread_id)
            assert "archive" not in busy_lead_row.available_actions
            with pytest.raises(RunCoordinationError, match="active workers") as exc_info:
                await app.update_thread_metadata(
                    thread_id=lead.thread_id,
                    mutation=ThreadMetadataMutation(
                        expected_version=lead.metadata_version,
                        patch=ThreadMetadataPatch(archived=True),
                    ),
                )
            assert exc_info.value.code == "thread_run_active"

            release.set()
            assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
            await wait_for_coordinator_hint()

        # Once the worker settles, archive becomes available and succeeds cleanly.
        assert "archive" in (await app.get_thread(lead.thread_id)).available_actions
        archived = await app.update_thread_metadata(
            thread_id=lead.thread_id,
            mutation=ThreadMetadataMutation(
                expected_version=lead.metadata_version,
                patch=ThreadMetadataPatch(archived=True),
            ),
        )
        assert archived.archived is True

        # An already-archived Coordinator retains no-op/title metadata updates even if an unarchived worker runs later.
        started = Event()
        release = Event()
        second = await app.submit_thread(thread_id=worker.thread_id, prompt="Run while owner archived")
        with fail_after(3):
            await started.wait()
        renamed = await app.update_thread_metadata(
            thread_id=lead.thread_id,
            mutation=ThreadMetadataMutation(
                expected_version=archived.metadata_version,
                patch=ThreadMetadataPatch(title="Archived lead", archived=True),
            ),
        )
        assert renamed.archived is True and renamed.title == "Archived lead"
        release.set()
        assert (await app.wait_root_operation(second.receipt_id)).status is RootOperationStatus.completed


async def test_stop_thread_allowlist_allows_same_agent_for_coordinator_and_worker(tmp_path: Path, monkeypatch) -> None:
    from a13n_harness_ui.model_runtime import HarnessUiModelResolver
    from pydantic_ai.models.function import FunctionModel

    root = coordinator_configuration(tmp_path)
    with (tmp_path / "agents/worker.yaml").open("a") as config:
        config.write("tools: [get_thread, stop_thread]\n")
    observed = []

    async def resolve(self, context, model_id):
        async def model(messages, info):
            observed.append({tool.name for tool in info.function_tools} & {"get_thread", "stop_thread"})
            yield "Done."

        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=root, host_mode="webui") as app:
        defaults = NewThreadDefaults(project_id="project-main", agent_id="agent-worker")
        lead = await app.create_thread(coordinator=True, defaults=defaults)
        await app.set_auto_followup(lead.thread_id, False)
        worker = await app.create_thread(coordinator_thread_id=lead.thread_id, defaults=defaults)
        for thread in (lead, worker):
            receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Inspect tools")
            result = await app.wait_root_operation(receipt.receipt_id, timeout_seconds=10)
            assert result.status is RootOperationStatus.completed, result.failure
        assert observed == [{"get_thread", "stop_thread"}, {"get_thread"}]


async def test_stop_thread_targets_exact_receipt_without_cascading_to_workers(tmp_path: Path) -> None:
    root = coordinator_configuration(tmp_path)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=root, host_mode="webui") as app:
        lead_started = Event()
        app._root_runs._executor._agents = _SlowReconstructor(lead_started)
        lead = await create_coordinator(app)
        peer = await create_coordinator(app, "project-other")
        ordinary = await app.create_thread()
        worker = await app.create_thread(coordinator_thread_id=lead.thread_id)
        tools = controller(app)
        lead_run = await app._root_runs.submit_prompt(thread_id=lead.thread_id, prompt="Lead work")
        with fail_after(10):
            await lead_started.wait()
        worker_run = await app._root_runs.submit_prompt(thread_id=worker.thread_id, prompt="Worker work")
        expected = lead_run.receipt_id

        for source, target, receipt, code in (
            (lead, lead, expected, "thread_self_stop"),
            (worker, lead, expected, "thread_access_denied"),
            (peer, lead, " ", "thread_receipt_required"),
            (peer, lead, worker_run.receipt_id, "thread_receipt_mismatch"),
            (peer, ordinary, expected, "thread_not_active"),
        ):
            capability = ThreadCollaborationCapability(controller=tools, source_thread_id=source.thread_id)
            ctx = SimpleNamespace(deps=SimpleNamespace(thread_id=source.thread_id))
            blocked = await capability.stop_thread(ctx, target.thread_id, receipt)
            assert blocked["error"]["code"] == code
        inspected = await tools.get_thread(
            source_thread_id=ordinary.thread_id, thread_id=lead.thread_id, history_cursor=None, history_limit=10
        )
        assert inspected["thread"]["thread"]["root_activity"]["receipt_id"] == expected
        stopped = await tools.stop_thread(
            source_thread_id=ordinary.thread_id, thread_id=lead.thread_id, expected_receipt_id=expected
        )
        assert stopped == {"ok": True, "thread_id": lead.thread_id, "receipt_id": expected, "accepted": True}
        assert (await app.wait_root_operation(expected, timeout_seconds=10)).status is RootOperationStatus.cancelled
        assert (await app.get_thread(lead.thread_id)).thread.auto_followup == lead.auto_followup
        assert (await app.active_root_operation(worker.thread_id)).receipt == worker_run

        # An unrelated Coordinator may stop the worker; its durable owner does not change.
        cancelled = await tools.stop_thread(
            source_thread_id=peer.thread_id, thread_id=worker.thread_id, expected_receipt_id=worker_run.receipt_id
        )
        assert cancelled["accepted"]
        outcome = await app.wait_root_operation(worker_run.receipt_id, timeout_seconds=10)
        assert outcome.status is RootOperationStatus.cancelled
        assert (await app.get_thread(worker.thread_id)).thread.coordinator_thread_id == lead.thread_id
