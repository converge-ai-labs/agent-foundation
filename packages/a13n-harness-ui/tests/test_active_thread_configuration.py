import pytest
from a13n_harness.acp import AcpSessionRuntime
from a13n_harness_ui.acp_sessions import AcpOptionChange, AcpSessionState
from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.errors import HarnessUiError
from a13n_harness_ui.model_runtime import HarnessUiModelResolver
from a13n_harness_ui.share_models import ShareCreate
from a13n_harness_ui.surfaces import (
    NewThreadDefaults,
    ProjectDefaultsApply,
    RootOperationStatus,
    ThreadConfigurationMutationInput,
    ThreadConfigurationPatch,
)
from anyio import Event, fail_after
from pydantic_ai.models.function import FunctionModel

from .acp_execution_support import _ui_peer_config
from .test_acp_thread_followups import _wait_for_prompt, _wire_frames
from .test_app import _settings
from .test_coordinators import coordinator_configuration

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]


@pytest.mark.parametrize("change", ["cwd", "native", "project-environments"])
async def test_active_acp_update_keeps_prompt_and_retires_before_successor(tmp_path, monkeypatch, change):
    journal, gate = tmp_path / "wire.jsonl", tmp_path / "release-peer"
    _ui_peer_config(tmp_path, "standard-steer", f"steer-journal={journal}", f"steer-gate={gate}")
    config = coordinator_configuration(tmp_path)
    settings = _settings(tmp_path / "data").model_copy(update={"pricing_auto_update": False})

    async def native_reply(messages, info):
        yield "Native reply"

    async def resolve(*args):
        return FunctionModel(stream_function=native_reply)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()
    with fail_after(20):
        async with open_harness_ui_app(settings, configuration_path=config, host_mode="webui") as app:
            saved = await app.create_thread(
                defaults=NewThreadDefaults(project_id="project-main", agent_id="acp-fixture", local_roots=(str(first),))
            )
            thread_id = saved.thread_id
            share = await app.sharing.create(ShareCreate(scope="thread", target_id=thread_id))
            async with app.live_events(root_thread_id=thread_id) as live:
                initial = await app.submit_thread(thread_id=thread_id, prompt="wait-steer")
                await _wait_for_prompt(live)
                assert await app.acp_options(thread_id)
                with pytest.raises(HarnessUiError) as busy:
                    await app.acp_options(thread_id, AcpOptionChange(id="mode", value="plan"))
                assert busy.value.code == "thread_run_active"
                capture = await app.inspect_operation_configuration(initial.receipt_id)
                with fail_after(3):
                    if change == "project-environments":
                        preview = await app.preview_project_defaults(thread_id=thread_id, environments_only=True)
                        updated = await app.apply_project_defaults(
                            thread_id=thread_id,
                            request=ProjectDefaultsApply(expected_version=1, defaults_digest=preview.defaults_digest),
                            environments_only=True,
                        )
                    else:
                        patch = (
                            ThreadConfigurationPatch(local_roots=(str(second),))
                            if change == "cwd"
                            else ThreadConfigurationPatch(agent_id="agent-assistant")
                        )
                        updated = await app.patch_thread_configuration(
                            thread_id=thread_id,
                            mutation=ThreadConfigurationMutationInput(expected_version=1, patch=patch),
                        )
                    assert updated.configuration.version == 2
                    changed_again = await app.patch_thread_configuration(
                        thread_id=thread_id,
                        mutation=ThreadConfigurationMutationInput(
                            expected_version=2, patch=ThreadConfigurationPatch(local_roots=(str(second),))
                        ),
                    )
                    assert changed_again.configuration.version == 3
                assert (await app.active_root_operation(thread_id)).receipt == initial
                assert await app.acp_options(thread_id) == ()
                assert await app.acp_commands(thread_id) == ()
                assert await app.inspect_operation_configuration(initial.receipt_id) == capture
                guest_running = await app.sharing.thread(share.grant.share_id, thread_id, include_display=True)
                assert guest_running.model_display.external
                assert guest_running.model_display.agent_name == capture.agent.name
                gate.touch()
                assert (await app.wait_root_operation(initial.receipt_id)).status == RootOperationStatus.completed
                assert not app._acp_sessions.options(thread_id)
                guest_idle = await app.sharing.thread(share.grant.share_id, thread_id, include_display=True)
                assert guest_idle.model_display.external is (change != "native")
                successor = await app.submit_thread(thread_id=thread_id, prompt="The next run")
                assert (await app.wait_root_operation(successor.receipt_id)).status == RootOperationStatus.completed
                next_capture = await app.inspect_operation_configuration(successor.receipt_id)
                assert next_capture.project_roots == (str(second),)
                assert next_capture.agent.source_kind == ("agent" if change == "native" else "acp_agent")
                assert not any(frame["kind"] == "session/cancel" for frame in _wire_frames(journal))


async def test_active_native_update_to_acp_does_not_start_a_peer_until_admission(tmp_path, monkeypatch):
    journal = tmp_path / "wire.jsonl"
    _ui_peer_config(tmp_path, f"steer-journal={journal}")
    config = coordinator_configuration(tmp_path)
    opened, started, finish = Event(), Event(), Event()
    open_session = AcpSessionRuntime.open_session

    async def observe_open(runtime, *args, **kwargs):
        opened.set()
        return await open_session(runtime, *args, **kwargs)

    async def stream(messages, info):
        started.set()
        await finish.wait()
        yield "Native reply"

    async def resolve(*args):
        return FunctionModel(stream_function=stream)

    monkeypatch.setattr(AcpSessionRuntime, "open_session", observe_open)
    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    with fail_after(20):
        async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=config) as app:
            thread_id = (await app.create_thread()).thread_id
            share = await app.sharing.create(ShareCreate(scope="thread", target_id=thread_id))
            initial = await app.submit_thread(thread_id=thread_id, prompt="Native in flight")
            await started.wait()
            await app.patch_thread_configuration(
                thread_id=thread_id,
                mutation=ThreadConfigurationMutationInput(
                    expected_version=1, patch=ThreadConfigurationPatch(agent_id="acp-fixture")
                ),
            )
            assert not opened.is_set()
            assert await app.acp_options(thread_id) == ()
            native_capture = await app.inspect_operation_configuration(initial.receipt_id)
            assert native_capture.agent.source_kind == "agent"
            guest_running = await app.sharing.thread(share.grant.share_id, thread_id, include_display=True)
            assert not guest_running.model_display.external
            assert guest_running.model_display.agent_name == native_capture.agent.name
            finish.set()
            assert (await app.wait_root_operation(initial.receipt_id)).status == RootOperationStatus.completed
            assert not opened.is_set()
            successor = await app.submit_thread(thread_id=thread_id, prompt="ACP next run")
            assert (await app.wait_root_operation(successor.receipt_id)).status == RootOperationStatus.completed
            assert opened.is_set()


async def test_cancelled_pre_lease_acp_edit_retires_thread_resident_before_next_run(tmp_path, monkeypatch):
    journal = tmp_path / "wire.jsonl"
    _ui_peer_config(tmp_path, f"steer-journal={journal}")
    config = coordinator_configuration(tmp_path)
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()
    preparing, gate = Event(), Event()
    settings = _settings(tmp_path / "data").model_copy(update={"pricing_auto_update": False})
    with fail_after(20):
        async with open_harness_ui_app(settings, configuration_path=config) as app:
            thread = await app.create_thread(
                defaults=NewThreadDefaults(agent_id="acp-fixture", local_roots=(str(first),))
            )
            thread_id = thread.thread_id
            assert await app.acp_options(thread_id)
            assert app._acp_sessions.live_options(thread_id) is None
            await app.acp_options(thread_id, AcpOptionChange(id="mode", value="plan"))
            assert app._acp_sessions.live_options(thread_id)
            executor = app._root_runs._executor
            execute = executor.execute

            async def block_first(admission, **kwargs):
                if not preparing.is_set():
                    preparing.set()
                    await gate.wait()
                return await execute(admission, **kwargs)

            monkeypatch.setattr(executor, "execute", block_first)
            first_receipt = await app.submit_thread(thread_id=thread_id, prompt="Cancelled before opening a lease")
            await preparing.wait()
            assert (await app.active_root_operation(thread_id)).status == RootOperationStatus.preparing
            with fail_after(3):
                await app.patch_thread_configuration(
                    thread_id=thread_id,
                    mutation=ThreadConfigurationMutationInput(
                        expected_version=1, patch=ThreadConfigurationPatch(local_roots=(str(second),))
                    ),
                )
            assert app._acp_sessions.options(thread_id)
            assert await app.acp_options(thread_id) == ()
            assert (await app.cancel_root_operation(first_receipt.receipt_id)).accepted
            assert (await app.wait_root_operation(first_receipt.receipt_id)).status == RootOperationStatus.cancelled
            assert app._acp_sessions.live_options(thread_id) is None
            successor = await app.submit_thread(thread_id=thread_id, prompt="Run following the cancelled receipt")
            assert (await app.wait_root_operation(successor.receipt_id)).status == RootOperationStatus.completed
            assert (await app.inspect_operation_configuration(successor.receipt_id)).project_roots == (str(second),)
            assert await app.acp_options(thread_id)


@pytest.mark.parametrize("legacy", [False, True])
async def test_saved_commands_are_only_used_while_idle_and_only_with_their_acp_scope(tmp_path, monkeypatch, legacy):
    _ui_peer_config(tmp_path)
    config = coordinator_configuration(tmp_path)
    first, second = tmp_path / "first", tmp_path / "second"
    first.mkdir()
    second.mkdir()
    preparing, gate = Event(), Event()
    settings = _settings(tmp_path / "data").model_copy(update={"pricing_auto_update": False})
    with fail_after(20):
        async with open_harness_ui_app(settings, configuration_path=config) as app:
            thread = await app.create_thread(
                defaults=NewThreadDefaults(agent_id="acp-fixture", local_roots=(str(first),))
            )
            thread_id = thread.thread_id
            initial = await app.submit_thread(thread_id=thread_id, prompt="observe")
            assert (await app.wait_root_operation(initial.receipt_id)).status == RootOperationStatus.completed
            raw = await app._store.threads.acp_state(thread_id)
            assert raw is not None
            saved = AcpSessionState.model_validate_json(raw)
            assert [command.name for command in saved.commands] == ["plan"]
            if legacy:
                await app._store.threads.save_acp_state(
                    thread_id, saved.model_copy(update={"options_scope": None}).model_dump_json()
                )
            await app._acp_sessions.retire(thread_id)
            assert [command.name for command in await app.acp_commands(thread_id)] == ["plan"]
            executor = app._root_runs._executor

            async def block_before_lease(admission, **kwargs):
                preparing.set()
                await gate.wait()

            monkeypatch.setattr(executor, "execute", block_before_lease)
            receipt = await app.submit_thread(thread_id=thread_id, prompt="Preparing")
            await preparing.wait()
            assert await app.acp_commands(thread_id) == ()
            assert (await app.cancel_root_operation(receipt.receipt_id)).accepted
            assert (await app.wait_root_operation(receipt.receipt_id)).status == RootOperationStatus.cancelled
            assert [command.name for command in await app.acp_commands(thread_id)] == ["plan"]
            await app.patch_thread_configuration(
                thread_id=thread_id,
                mutation=ThreadConfigurationMutationInput(
                    expected_version=1, patch=ThreadConfigurationPatch(local_roots=(str(second),))
                ),
            )
            assert await app.acp_commands(thread_id) == ()


async def test_cold_acp_open_publishes_restored_commands_even_when_unchanged(tmp_path, monkeypatch):
    _ui_peer_config(tmp_path)
    config = coordinator_configuration(tmp_path)
    settings = _settings(tmp_path / "data").model_copy(update={"pricing_auto_update": False})
    preparing, release, commands_available = Event(), Event(), Event()
    with fail_after(20):
        async with open_harness_ui_app(settings, configuration_path=config) as app:
            thread = await app.create_thread(
                defaults=NewThreadDefaults(agent_id="acp-fixture", local_roots=(str(tmp_path),))
            )
            thread_id = thread.thread_id
            first = await app.submit_thread(thread_id=thread_id, prompt="First turn")
            assert (await app.wait_root_operation(first.receipt_id)).status == RootOperationStatus.completed
            saved = await app.acp_commands(thread_id)
            assert [command.name for command in saved] == ["plan"]
            await app._acp_sessions.retire(thread_id)

            executor = app._root_runs._executor
            execute = executor.execute
            publish = app._summary_hub.publish_nowait

            async def pause_before_lease(admission, **kwargs):
                preparing.set()
                await release.wait()
                return await execute(admission, **kwargs)

            def observe_hint(*, kind, **kwargs):
                if kind == "acp_commands" and kwargs.get("thread_id") == thread_id:
                    commands_available.set()
                return publish(kind=kind, **kwargs)

            monkeypatch.setattr(executor, "execute", pause_before_lease)
            monkeypatch.setattr(app._summary_hub, "publish_nowait", observe_hint)
            second = await app.submit_thread(thread_id=thread_id, prompt="Cold reopen")
            await preparing.wait()
            assert (await app.active_root_operation(thread_id)).status == RootOperationStatus.preparing
            assert await app.acp_commands(thread_id) == ()
            release.set()
            await commands_available.wait()
            assert await app.acp_commands(thread_id) == saved
            assert (await app.wait_root_operation(second.receipt_id)).status == RootOperationStatus.completed


async def test_thread_private_network_access_patch_keeps_or_clears(tmp_path):
    config = coordinator_configuration(tmp_path)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=config, host_mode="webui") as app:
        saved = await app.create_thread(
            defaults=NewThreadDefaults(project_id="project-main", agent_id="agent-assistant")
        )

        async def patch(version, value):
            return await app.patch_thread_configuration(
                thread_id=saved.thread_id,
                mutation=ThreadConfigurationMutationInput(expected_version=version, patch=value),
            )

        denied = await patch(1, ThreadConfigurationPatch(private_network_access="deny"))
        assert denied.configuration.private_network_access == "deny"
        unchanged = await patch(denied.configuration.version, ThreadConfigurationPatch(local_roots=(str(tmp_path),)))
        assert unchanged.configuration.private_network_access == "deny"
        cleared = await patch(unchanged.configuration.version, ThreadConfigurationPatch(private_network_access=None))
        assert cleared.configuration.private_network_access is None
