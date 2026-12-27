"""Run selection and continuation tests; native Sandbox isolation is tested separately."""

from __future__ import annotations

import os
from contextlib import asynccontextmanager

import pytest
import yaml
from a13n_harness.capabilities.browser import BrowserUseCapability
from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.browser import Binding
from a13n_harness_ui.composition import ResolvedRunComposition
from a13n_harness_ui.environment_bindings import EnvironmentSelectionPatch
from a13n_harness_ui.errors import CompositionError, RunCoordinationError
from a13n_harness_ui.storage import ThreadConfigurationMutation, ThreadConfigurationPatch
from a13n_harness_ui.storage.continuations import read_continuation
from a13n_harness_ui.surfaces import ExternalToolResult, NewThreadDefaults, RootOperationStatus, ThreadDeferredResponse

from .test_app import _CompletedReconstructor, _DeferredReconstructor, _settings
from .test_app import _write_configuration as _write_app_configuration
from .test_device_runtime import requires_envd

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]


def _write_configuration(tmp_path):
    configuration = tmp_path / "configuration"
    configuration.mkdir()
    path = _write_app_configuration(configuration)
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    project = configuration / "projects" / "main.yaml"
    document = yaml.safe_load(project.read_text(encoding="utf-8"))
    document["roots"][0]["path"] = workspace.as_posix()
    project.write_text(yaml.safe_dump(document), encoding="utf-8")
    return path


async def _stub_sandbox_runtime(app, thread_id, monkeypatch):
    executor = app._root_runs._executor
    source = await app.current_configuration()
    assert source is not None
    native = await executor._compositions.publish(
        source, await executor._selection(await app._threads.get(thread_id), source)
    )
    prepare = executor._environments.prepare
    captures = []

    async def prepare_without_isolation(composition):
        captures.append(composition)
        # Exercise real admission, capture, checkpointing and resumption without
        # requiring an envd binary. Only runtime entry uses the native fixture.
        return await prepare(
            composition.model_copy(
                update={"environment_profile": native.value.environment_profile, "session_versions": {}}
            )
        )

    monkeypatch.setattr(executor._environments, "prepare", prepare_without_isolation)
    return captures


@pytest.mark.parametrize("projectless", [False, True])
async def test_run_environment_override_is_captured_without_changing_thread(tmp_path, monkeypatch, projectless):
    async with open_harness_ui_app(
        _settings(tmp_path / "state"), configuration_path=_write_configuration(tmp_path)
    ) as app:
        app._root_runs._executor._agents = _CompletedReconstructor()
        thread = await app.create_thread(defaults=NewThreadDefaults(project_id=None) if projectless else None)
        captures = await _stub_sandbox_runtime(app, thread.thread_id, monkeypatch)
        for override, expected in [("environment-sandbox", "environment-sandbox"), (None, "environment-native")]:
            receipt = await app.submit_thread(
                thread_id=thread.thread_id,
                prompt="Continue",
                environment=None if override is None else EnvironmentSelectionPatch(environment_profile_id=override),
            )
            outcome = await app.wait_root_operation(receipt.receipt_id)
            assert outcome.status is RootOperationStatus.completed
            assert captures[-1].environment_profile.profile_id == expected
            assert captures[-1].thread_configuration_version == thread.configuration.version
            assert (await app.get_thread(thread.thread_id)).thread.configuration == thread.configuration
            stored = await app._threads.get(thread.thread_id)
            assert stored.continuation is not None
            checkpoint = await read_continuation(app._store.objects, stored.continuation, include_display=True)
            saved = await app._store.objects.read_model(checkpoint.run_composition, ResolvedRunComposition)
            assert saved.environment_profile.profile_id == expected


@pytest.fixture
def browser_runtime(monkeypatch):
    from unittest.mock import AsyncMock, Mock

    import a13n_harness_ui.browser as browser_module
    from a13n_harness.capabilities.browser.cdp import Chromium
    from a13n_harness_ui.browser import HostBrowsers
    from a13n_harness_ui.browser_setup import BrowserExecutable, BrowserSetup

    runtime = Chromium(Mock())
    runtime.close = AsyncMock()

    async def launch(host):
        host.runtime = runtime

    monkeypatch.setattr(
        browser_module,
        "require_browser",
        AsyncMock(
            return_value=BrowserSetup(
                platform="macos",
                supported=True,
                ready=True,
                browser=BrowserExecutable(name="Chrome", path="/Applications/Chrome", source="custom"),
            )
        ),
    )
    monkeypatch.setattr(HostBrowsers, "launch", launch)
    return runtime


async def test_sandbox_run_does_not_inherit_host_browser(tmp_path, monkeypatch, browser_runtime):
    capabilities = []

    class Reconstructor(_CompletedReconstructor):
        def reconstruct(self, composition, *, root_capabilities=(), **kwargs):
            capabilities.append(tuple(cap for cap in root_capabilities if isinstance(cap, BrowserUseCapability)))
            return super().reconstruct(composition, root_capabilities=root_capabilities, **kwargs)

    async with open_harness_ui_app(
        _settings(tmp_path / "state"),
        configuration_path=_write_configuration(tmp_path),
        host_mode="webui",
        share_computer=True,
    ) as app:
        app._root_runs._executor._agents = Reconstructor()
        thread = await app.create_thread()
        host = app.browsers()
        await host.prepare()
        binding = await host.admit(thread.thread_id)
        assert binding is not None
        captures = await _stub_sandbox_runtime(app, thread.thread_id, monkeypatch)
        for profile, expected_browser in [("environment-sandbox", False), (None, True)]:
            receipt = await app.submit_thread(
                thread_id=thread.thread_id,
                prompt="Continue",
                environment=None if profile is None else EnvironmentSelectionPatch(environment_profile_id=profile),
            )
            assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
            assert captures[-1].environment_profile.profile_id == (profile or "environment-native")
            assert bool(capabilities[-1]) is expected_browser
            assert (await app.get_thread(thread.thread_id)).thread.configuration == thread.configuration
            assert host.binding(thread.thread_id) == binding


@pytest.mark.parametrize("profile", ["missing-profile", "environment-sandbox"])
async def test_invalid_or_unavailable_run_environment_never_falls_back(tmp_path, monkeypatch, profile):
    async with open_harness_ui_app(
        _settings(tmp_path / "state"), configuration_path=_write_configuration(tmp_path)
    ) as app:
        app._root_runs._executor._agents = _CompletedReconstructor()
        thread = await app.create_thread()
        prepared = []

        async def unavailable(composition):
            prepared.append(composition.environment_profile.profile_id)
            raise RuntimeError("Sandbox unavailable")

        monkeypatch.setattr(app._root_runs._executor._environments, "prepare", unavailable)
        if profile == "missing-profile":
            with pytest.raises(CompositionError) as error:
                await app.submit_thread(
                    thread_id=thread.thread_id,
                    prompt="Run",
                    environment=EnvironmentSelectionPatch(environment_profile_id=profile),
                )
            assert error.value.code == "environment_profile_missing"
            assert prepared == []
        else:
            receipt = await app.submit_thread(
                thread_id=thread.thread_id,
                prompt="Run",
                environment=EnvironmentSelectionPatch(environment_profile_id=profile),
            )
            outcome = await app.wait_root_operation(receipt.receipt_id)
            assert outcome.status is RootOperationStatus.failed
            assert prepared == ["environment-sandbox"]
        assert (await app.get_thread(thread.thread_id)).thread.configuration == thread.configuration


@pytest.mark.parametrize("patch", [None, {"environment_profile_id": "environment-native"}])
async def test_deferred_response_retains_run_environment_unless_explicitly_changed(tmp_path, monkeypatch, patch):
    async with open_harness_ui_app(
        _settings(tmp_path / "state"), configuration_path=_write_configuration(tmp_path)
    ) as app:
        app._root_runs._executor._agents = _DeferredReconstructor()
        thread = await app.create_thread()
        captures = await _stub_sandbox_runtime(app, thread.thread_id, monkeypatch)
        override_root = tmp_path / "run-only"
        override_root.mkdir()
        receipt = await app.submit_thread(
            thread_id=thread.thread_id,
            prompt="Ask",
            environment=EnvironmentSelectionPatch(
                environment_profile_id="environment-sandbox", local_roots=(str(override_root),)
            ),
        )
        assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.suspended
        detail = await app.get_thread(thread.thread_id)
        assert detail.continuation_id is not None
        responses = (ExternalToolResult(request_id=detail.deferred_requests[0].request_id, result="Answer"),)
        with pytest.raises(RunCoordinationError) as error:
            await app.respond_thread(
                thread_id=thread.thread_id,
                response=ThreadDeferredResponse(expected_continuation_id="0" * 64, responses=responses),
            )
        assert error.value.code == "thread_continuation_conflict"
        assert len(captures) == 1
        resumed = await app.respond_thread(
            thread_id=thread.thread_id,
            response=ThreadDeferredResponse(expected_continuation_id=detail.continuation_id, responses=responses),
            mutation=(
                None
                if patch is None
                else ThreadConfigurationMutation(
                    expected_version=thread.configuration.version, patch=ThreadConfigurationPatch(**patch)
                )
            ),
        )
        assert (await app.wait_root_operation(resumed.receipt_id)).status is RootOperationStatus.completed
        expected = "environment-native" if patch and "environment_profile_id" in patch else "environment-sandbox"
        assert [capture.environment_profile.profile_id for capture in captures] == ["environment-sandbox", expected]
        assert [capture.working_directory_mode for capture in captures] == ["custom", "custom"]
        assert captures[0].project_roots == (str(override_root),)
        assert captures[1].project_roots == (() if patch and "local_roots" in patch else (str(override_root),))
        updated = (await app.get_thread(thread.thread_id)).thread.configuration
        assert updated.environment_profile_id == "environment-native"
        assert updated.version == thread.configuration.version + (patch is not None)
        next_run = await app.submit_thread(thread_id=thread.thread_id, prompt="New task")
        assert (await app.wait_root_operation(next_run.receipt_id)).status is RootOperationStatus.completed
        assert captures[-1].environment_profile.profile_id == "environment-native"
        assert captures[-1].working_directory_mode == "project"
        assert captures[-1].project_roots == updated.local_roots


@pytest.mark.parametrize("changed_axis", ["local_roots", "browser_bindings", "working_directory_mode"])
async def test_deferred_preview_and_response_only_override_submitted_directory_axes(
    tmp_path, monkeypatch, changed_axis
):
    from .test_device_configuration import binding, device

    config = _write_configuration(tmp_path)
    agent = config.parent / "agents" / "assistant.yaml"
    agent.write_text(agent.read_text() + "capabilities:\n  - capability: skills\n")
    (config.parent / "devices").mkdir()
    (config.parent / "devices/build.yaml").write_text(device().model_dump_json())
    project_path = config.parent / "projects/main.yaml"
    project = yaml.safe_load(project_path.read_text())
    project.setdefault("defaults", {})["browser_bindings"] = ["device-build", "host"]
    project_path.write_text(yaml.safe_dump(project))
    run_root, new_root = tmp_path / "run-only", tmp_path / "patched"
    run_root.mkdir()
    new_root.mkdir()
    remote = binding()

    async with open_harness_ui_app(_settings(tmp_path / "state"), configuration_path=config) as app:
        executor = app._root_runs._executor
        executor._agents = _DeferredReconstructor()
        thread = await app.create_thread()
        assert thread.configuration.working_directory_mode == "project"
        assert thread.configuration.browser_bindings == ("device-build", "host")
        runtime = executor._environments
        prepare, preview = runtime.prepare, runtime.preview
        run_captures, previews = [], []

        def without_remote(composition):
            # Keep real selection, admission, persistence, and resumption. Skip opening the fixture Device.
            return composition.model_copy(
                update={"environment_bindings": (), "default_environment": None, "session_versions": {}}
            )

        async def prepare_local(composition):
            run_captures.append(composition)
            return await prepare(without_remote(composition))

        @asynccontextmanager
        async def preview_local(composition):
            previews.append(composition)
            async with preview(without_remote(composition)) as bound:
                yield bound

        monkeypatch.setattr(runtime, "prepare", prepare_local)
        monkeypatch.setattr(runtime, "preview", preview_local)
        receipt = await app.submit_thread(
            thread_id=thread.thread_id,
            prompt="Ask with temporary directories and no browser",
            environment=EnvironmentSelectionPatch(
                local_roots=(str(run_root),),
                environment_bindings=(remote,),
                default_environment=remote.alias,
                browser_bindings=(),
            ),
        )
        assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.suspended
        detail = await app.get_thread(thread.thread_id)
        assert detail.continuation_id is not None
        patch, expected = {
            "local_roots": (
                ThreadConfigurationPatch(local_roots=(str(new_root),)),
                ((str(new_root),), (remote,), remote.alias, ()),
            ),
            "browser_bindings": (
                ThreadConfigurationPatch(browser_bindings=("device-build",)),
                ((str(run_root),), (remote,), remote.alias, ("device-build",)),
            ),
            "working_directory_mode": (
                ThreadConfigurationPatch(working_directory_mode="custom"),
                (thread.configuration.local_roots, (), None, ("device-build", "host")),
            ),
        }[changed_axis]
        mutation = ThreadConfigurationMutation(expected_version=thread.configuration.version, patch=patch)
        await app._terminal_projections.skill_catalog(thread_id=thread.thread_id, mutation=mutation)
        resumed = await app.respond_thread(
            thread_id=thread.thread_id,
            response=ThreadDeferredResponse(
                expected_continuation_id=detail.continuation_id,
                responses=(ExternalToolResult(request_id=detail.deferred_requests[0].request_id, result="Answer"),),
            ),
            mutation=mutation,
        )
        assert (await app.wait_root_operation(resumed.receipt_id)).status is RootOperationStatus.completed
        assert len(previews) == 1 and len(run_captures) == 2
        for selected in (previews[0], run_captures[-1]):
            assert (
                selected.project_roots,
                tuple(item.selection for item in selected.environment_bindings),
                selected.default_environment,
                selected.browser_bindings,
            ) == expected


async def test_automatic_interaction_timeout_retains_run_environment(tmp_path, monkeypatch):
    root = _write_configuration(tmp_path)
    root.write_text(root.read_text() + "tools:\n  interaction_timeout_seconds: 120\n")
    async with open_harness_ui_app(_settings(tmp_path / "state"), configuration_path=root, host_mode="webui") as app:
        app._root_runs._executor._agents = _DeferredReconstructor()
        thread = await app.create_thread()
        captures = await _stub_sandbox_runtime(app, thread.thread_id, monkeypatch)
        override_root = tmp_path / "run-only"
        override_root.mkdir()
        receipt = await app.submit_thread(
            thread_id=thread.thread_id,
            prompt="Ask",
            environment=EnvironmentSelectionPatch(
                environment_profile_id="environment-sandbox", local_roots=(str(override_root),)
            ),
        )
        await app.wait_root_operation(receipt.receipt_id)
        pending = app._root_runs._interaction_waits[thread.thread_id]
        with monkeypatch.context() as clock:
            clock.setattr("a13n_harness_ui.root_run.monotonic", lambda: pending.deadline + 1)
            await app._root_runs._expire_interaction(thread.thread_id, pending)
        latest = await app._root_runs.active(thread.thread_id) or await app._root_runs.latest(thread.thread_id)
        assert latest is not None and latest.receipt.receipt_id != receipt.receipt_id
        assert (await app.wait_root_operation(latest.receipt.receipt_id)).status is RootOperationStatus.completed
        assert [capture.environment_profile.profile_id for capture in captures] == ["environment-sandbox"] * 2
        assert (await app.get_thread(thread.thread_id)).thread.configuration == thread.configuration


@pytest.mark.parametrize("failure", ["management_error", "cancel", "execution_error"])
async def test_management_state_is_published_before_execution_and_after_partial_failure(tmp_path, monkeypatch, failure):
    import asyncio
    from types import SimpleNamespace
    from unittest.mock import AsyncMock, Mock

    from a13n_harness import RunBindings
    from a13n_harness.environment.execution import EnvironmentConnector
    from a13n_harness.environment.models import EnvironmentError, EnvironmentState
    from a13n_harness.providers.environment.direct_local.provider import DIRECT_LOCAL
    from a13n_harness_ui.extensions.environment_adapters import EnvironmentBindingCancelled, EnvironmentBindingError
    from a13n_harness_ui.storage import EnvironmentBindingKey, StoredEnvironmentState

    async with open_harness_ui_app(
        _settings(tmp_path / "state"), configuration_path=_write_configuration(tmp_path)
    ) as app:
        thread = await app.create_thread()
        executor = app._root_runs._executor
        source = await app.current_configuration()
        assert source is not None
        captured = await executor._compositions.publish(
            source, await executor._selection(await app._threads.get(thread.thread_id), source)
        )
        composition = captured.value
        profile = composition.environment_profile.model_copy(update={"provider_key": "test_managed"})
        composition = composition.model_copy(update={"environment_profile": profile})
        service = executor._environments
        observed = EnvironmentState(provider_key="test_managed", state_version="1", state={"target_id": "allocated"})
        key = EnvironmentBindingKey(
            thread_id=thread.thread_id,
            environment_profile_id=profile.profile_id,
            profile_digest=profile.behavior_digest,
            adapter_key=profile.adapter_key,
            normalized_root=str(composition.project_roots[0]),
        )
        reconstructed = SimpleNamespace(profile=profile, adapter=SimpleNamespace())
        monkeypatch.setattr(service._reconstructor, "reconstruct", lambda profile: reconstructed)
        connector = Mock(
            spec=EnvironmentConnector,
            state=observed,
            provider_key="test_managed",
            environment_id="env-test",
            descriptor=DIRECT_LOCAL.execution_connector({"root": {"path": str(tmp_path)}}).descriptor,
            open=AsyncMock(side_effect=EnvironmentError("Target unavailable", code="environment_unavailable")),
        )

        async def bind(*args, **kwargs):
            if failure == "cancel":
                raise EnvironmentBindingCancelled(observed)
            if failure == "management_error":
                raise EnvironmentBindingError("Target creation failed", observed)
            return connector

        monkeypatch.setattr(service._reconstructor, "bind", bind)
        if failure == "execution_error":
            plan = await service.prepare(composition)
            connector.open.assert_not_awaited()
            with pytest.raises(EnvironmentError):
                async with plan.runtime.bind(
                    thread_id=thread.thread_id,
                    run_id="run-test",
                    instance=RunBindings.embedded().instance,
                    host_refs={},
                ) as environment:
                    async with environment.open_files(environment.select_files("value.txt")) as files:
                        await files.stat("value.txt")
        else:
            with pytest.raises(asyncio.CancelledError if failure == "cancel" else EnvironmentBindingError):
                await service.prepare(composition)
            connector.open.assert_not_awaited()
        head = await app._store.environment_states.get(key)
        assert head is not None and head.state is not None
        saved = await app._store.objects.read_model(head.state, StoredEnvironmentState)
        assert saved.state == observed


@pytest.mark.parametrize("sandbox_default", [False, True])
async def test_captured_full_control_browser_survives_next_run_default_changes(
    tmp_path, sandbox_default, browser_runtime
):
    import asyncio
    from unittest.mock import AsyncMock

    from a13n_harness.capabilities.browser.cdp import Page
    from a13n_harness.capabilities.browser.scope import CdpBrowserBackend
    from pydantic_ai.messages import ToolReturnPart
    from pydantic_ai.models.function import DeltaToolCall

    from .test_app import _reconstructed

    entered, proceed = asyncio.Event(), asyncio.Event()
    used = []

    class Reconstructor:
        def reconstruct(self, composition, *, root_capabilities=(), **kwargs):
            async def model(messages, info):
                for part in messages[-1].parts:
                    if isinstance(part, ToolReturnPart) and part.tool_name == "browser_tabs":
                        used.append(part.content)
                if len(used) == 1:
                    entered.set()
                    await proceed.wait()
                if len(used) < 2:
                    yield {0: DeltaToolCall(name="browser_tabs", json_args="{}", tool_call_id=f"tabs-{len(used)}")}
                else:
                    yield "done"

            return _reconstructed(model, root_capabilities)

    async with open_harness_ui_app(
        _settings(tmp_path / "state"),
        configuration_path=_write_configuration(tmp_path),
        host_mode="webui",
        share_computer=True,
    ) as app:
        app._root_runs._executor._agents = Reconstructor()
        thread = await app.create_thread(
            defaults=NewThreadDefaults(
                environment_profile_id="environment-sandbox" if sandbox_default else "environment-native"
            )
        )
        host = app.browsers()
        runtime = browser_runtime
        page = Page("tab", "session")
        runtime.pages[page.target] = page
        runtime.send = AsyncMock(
            return_value={"targetInfos": [{"type": "page", "targetId": "tab", "title": "Captured Host tab"}]}
        )
        host.bindings[thread.thread_id] = Binding(status="ready", scope=CdpBrowserBackend(runtime, page))
        receipt = await app.submit_thread(
            thread_id=thread.thread_id,
            prompt="Use browser",
            environment=EnvironmentSelectionPatch(environment_profile_id="environment-native"),
        )
        try:
            await asyncio.wait_for(entered.wait(), 5)
            await app.update_thread_configuration(
                thread_id=thread.thread_id,
                mutation=ThreadConfigurationMutation(
                    expected_version=thread.configuration.version,
                    patch=ThreadConfigurationPatch(environment_profile_id="environment-sandbox"),
                ),
            )
        finally:
            proceed.set()
        assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
        assert len(used) == 2 and used[0] == used[1] and "Captured Host tab" in used[0]


@pytest.mark.parametrize(
    ("alias", "profile"),
    [
        ("workspace-2", "environment-native"),
        ("retained", "environment-native"),
        ("thread-files", "environment-native"),
        pytest.param("workspace-2", "environment-envd", marks=requires_envd),
        pytest.param("retained", "environment-envd", marks=requires_envd),
        pytest.param("thread-files", "environment-envd", marks=requires_envd),
        pytest.param("checkout", "environment-envd", marks=requires_envd),
    ],
)
async def test_recovery_prepares_only_captured_target_without_unrelated_roots(tmp_path, monkeypatch, alias, profile):
    from a13n_harness import AgentIdentityRef, AgentInstanceContext
    from a13n_harness.environment.models import EnvironmentAction

    path = _write_configuration(tmp_path)
    if profile == "environment-envd":
        path.write_text(path.read_text() + f"envd:\n  executable: {os.environ['A13N_ENVD_TEST_BINARY']}\n")
    async with open_harness_ui_app(_settings(tmp_path / "state"), configuration_path=path) as app:
        thread = await app.create_thread(defaults=NewThreadDefaults(environment_profile_id=profile))
        executor = app._root_runs._executor
        source = await app.current_configuration()
        assert source is not None
        published = await executor._compositions.publish(
            source, await executor._selection(await app._threads.get(thread.thread_id), source)
        )
        target = tmp_path / "retained"
        target.mkdir()
        (target / "evidence.txt").write_text("original target")
        thread_root = await executor._environments._thread_files.touch(thread.thread_id)
        (thread_root / "tmp/evidence.txt").write_text("original target")
        removed = tmp_path / "removed-root"
        removed.mkdir()
        root = target
        if alias == "checkout":
            root = tmp_path / "checkout"
            root.symlink_to(target, target_is_directory=True)
        service = executor._environments
        composition = await service.admit(
            published.value.model_copy(update={"project_roots": (str(removed), str(root))})
        )
        if root != target:
            assert composition.admitted_project_roots == (str(removed.resolve()), str(target.resolve()))
            moved = tmp_path / "replacement"
            moved.mkdir()
            (moved / "evidence.txt").write_text("replacement target")
            root.unlink()
            root.symlink_to(moved, target_is_directory=True)
        instance = AgentInstanceContext(
            identity=AgentIdentityRef(issuer="test", subject=thread.thread_id), agent_instance_id="agent-recovery"
        )
        original_session_id = "native"
        if profile == "environment-envd":
            plan = await service.prepare(composition)
            async with plan.runtime.bind(
                thread_id=thread.thread_id, run_id="run-original", instance=instance, host_refs={}
            ) as bound:
                async with bound.open_files(
                    bound.select_files(".", alias=plan.path_layout.project_aliases[1])
                ) as files:
                    assert (await files.read_text(str(target / "evidence.txt"))).text == "original target"
            head = await app._store.envd_sessions.get(thread.thread_id, "local")
            assert head is not None and head.session is not None
            original_session_id = head.session.descriptor.session_id
        removed.rmdir()

        async def unrelated(*args, **kwargs):
            pytest.fail("Recovery must not prepare unrelated mounts or Run extensions")

        monkeypatch.setattr(executor._environments._reconstructor, "create_extensions", unrelated)
        monkeypatch.setattr(executor._environments, "_prepare_host_files_mount", unrelated)
        runtime = await executor._environments.prepare_recovery(
            composition, alias, original_session_id=original_session_id
        )
        async with runtime.bind(
            thread_id=thread.thread_id, run_id="run-recovery", instance=instance, host_refs={}
        ) as bound:
            await runtime._activate()
            assert tuple(item.name for item in bound.snapshot.mounts) == (alias,)
            assert EnvironmentAction.SHELL_EXEC in bound.snapshot.mounts[0].permission_ceiling.operations
            async with bound.open_files(bound.select_files(".")) as files:
                assert (await files.read_text("evidence.txt")).text == "original target"


@pytest.mark.parametrize("remove_management", [False, True])
async def test_management_publication_is_independent_from_sessions_and_rejects_stale_head(tmp_path, remove_management):
    from datetime import UTC, datetime

    from a13n_harness.environment.models import EnvironmentState
    from a13n_harness_ui.errors import StoreConflictError
    from a13n_harness_ui.storage import EnvironmentBindingKey, StoredEnvironmentState
    from a13n_harness_ui.storage.objects import ObjectKind

    async with open_harness_ui_app(
        _settings(tmp_path / "state"), configuration_path=_write_configuration(tmp_path)
    ) as app:
        thread = await app.create_thread()
        environments = app._root_runs._executor._environments
        key = EnvironmentBindingKey(
            thread_id=thread.thread_id,
            environment_profile_id="environment-native",
            profile_digest="a" * 64,
            adapter_key="native",
            normalized_root=str(tmp_path),
        )
        from a13n_harness_ui.storage.envd_sessions import SessionBindingHead

        session_head = SessionBindingHead(version=1, configuration_digest="b" * 64)
        await app._store.envd_sessions.select(thread.thread_id, "local", expected=None, replacement=session_head)
        original = EnvironmentState(provider_key="direct_local", state_version="1", state={"version": 1})
        initial = (
            await app._store.objects.publish_model(
                object_kind=ObjectKind.environment_state,
                value=StoredEnvironmentState(binding=key, state=original, created_at=datetime.now(UTC)),
            )
        ).ref
        await app._store.environment_states.select(key=key, expected=None, replacement=initial)
        observed = None if remove_management else original.model_copy(update={"state": {"version": 2}})
        publication = await environments._publish_state(key, initial, original, observed)
        if remove_management:
            assert publication.replacement is None
        else:
            saved = await app._store.objects.read_model(publication.replacement, StoredEnvironmentState)
            assert saved.state == observed
        assert await app._store.envd_sessions.get(thread.thread_id, "local") == session_head
        with pytest.raises(StoreConflictError):
            await environments._publish_state(key, initial, original, observed)
        assert (await app._store.environment_states.get(key)).state == publication.replacement


@pytest.mark.parametrize("blocked", ["startup", "control_lock", "lifecycle"])
async def test_run_completes_without_waiting_for_browser(tmp_path, monkeypatch, browser_runtime, blocked):
    import asyncio

    import a13n_harness_ui.browser as browser_module
    from a13n_harness_ui.browser_context import BrowserContextCapability
    from a13n_harness_ui.browser_setup import BrowserExecutable, BrowserSetup

    entered, release = asyncio.Event(), asyncio.Event()
    captured = []

    async def slow_require(*_args, **_kwargs):
        entered.set()
        await release.wait()
        return BrowserSetup(
            platform="macos",
            supported=True,
            ready=True,
            browser=BrowserExecutable(name="Chrome", path="/Applications/Chrome", source="custom"),
        )

    class Reconstructor(_CompletedReconstructor):
        def reconstruct(self, composition, *, root_capabilities=(), **kwargs):
            captured.append(root_capabilities)
            return super().reconstruct(composition, root_capabilities=root_capabilities, **kwargs)

    if blocked == "startup":
        monkeypatch.setattr(browser_module, "require_browser", slow_require)
    async with open_harness_ui_app(
        _settings(tmp_path / "state"),
        configuration_path=_write_configuration(tmp_path),
        host_mode="webui",
        share_computer=True,
    ) as app:
        app._root_runs._executor._agents = Reconstructor()
        thread = await app.create_thread()
        host = app.browsers()
        lock = None
        try:
            if blocked == "startup":
                await asyncio.wait_for(entered.wait(), 5)
                assert host.runtime_state().status == "starting"
            else:
                await host.prepare()
                lock = host.control_lock if blocked == "control_lock" else host.lifecycle
                await lock.acquire()
            async with asyncio.timeout(5):
                receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Continue without waiting")
                assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
            context = next(cap for cap in captured[-1] if isinstance(cap, BrowserContextCapability))
            tools = [cap for cap in captured[-1] if isinstance(cap, BrowserUseCapability)]
            assert bool(tools) is (blocked != "startup")
            if blocked == "startup":
                assert context.backend is None and "starting" in context.unavailable
                assert context.get_toolset() is None
                release.set()
                async with asyncio.timeout(5):
                    while host.runtime_state().status != "ready":
                        await asyncio.sleep(0.01)
                assert context.backend is None  # Recovery cannot mutate an admitted Run.
                receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Try the next Run")
                assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
                assert any(isinstance(cap, BrowserUseCapability) for cap in captured[-1])
        finally:
            release.set()
            if lock is not None:
                lock.release()


@pytest.mark.parametrize("projectless", [False, True])
async def test_full_control_file_tools_and_shell_use_host_paths(tmp_path, monkeypatch, projectless):
    import json

    from a13n_harness_ui.model_runtime import HarnessUiModelResolver
    from pydantic_ai.messages import ToolReturnPart
    from pydantic_ai.models.function import DeltaToolCall, FunctionModel

    config = _write_configuration(tmp_path)
    agent = config.parent / "agents/assistant.yaml"
    agent.write_text(
        agent.read_text()
        + "capabilities:\n  - capability: dynamic_environment\n"
        + f"    configuration: {{shell_enabled: {str(not projectless).lower()}}}\n"
    )
    outside = tmp_path / "outside.txt"
    outside.write_text("Host sibling content")
    async with open_harness_ui_app(_settings(tmp_path / "state"), configuration_path=config) as app:
        thread = await app.create_thread(defaults=NewThreadDefaults(project_id=None) if projectless else None)
        scratch = (await app._thread_files.touch(thread.thread_id)) / "tmp"
        (scratch.parent / "scratch-parent.txt").write_text("Thread parent content")
        default_relative = "../scratch-parent.txt" if projectless else "../outside.txt"
        calls = [
            (
                "view",
                {"file_path": default_relative},
                "Thread parent content" if projectless else "Host sibling content",
            ),
            ("view", {"file_path": outside.as_posix()}, "Host sibling content"),
            ("view", {"alias": "configuration", "file_path": outside.as_posix()}, "environment_denied"),
            (
                "write",
                {"file_path": outside.with_name("published.txt").as_posix(), "content": "published"},
                "published.txt",
            ),
        ]
        if not projectless:
            command = "Get-Content -LiteralPath 'outside.txt'" if os.name == "nt" else "cat outside.txt"
            calls.append(("shell_exec", {"command": command, "cwd": ".."}, "Host sibling content"))
        seen = 0

        async def model(messages, info):
            nonlocal seen
            names = {tool.name for tool in info.function_tools}
            assert {"view", "write"} <= names
            assert ("shell_exec" in names) is not projectless
            if seen:
                returns = [
                    part
                    for message in messages
                    if message.kind == "request"
                    for part in message.parts
                    if isinstance(part, ToolReturnPart)
                ]
                assert calls[seen - 1][2] in str(returns[-1].content)
            if seen == len(calls):
                yield "Verified Full Control host paths."
            else:
                name, arguments, _ = calls[seen]
                seen += 1
                yield {0: DeltaToolCall(name=name, json_args=json.dumps(arguments), tool_call_id=f"call-{seen}")}

        async def resolve(self, context, model_id):
            return FunctionModel(stream_function=model)

        monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Read the Host fixtures")
        result = await app.wait_root_operation(receipt.receipt_id)
        assert result.status is RootOperationStatus.completed, result
        assert seen == len(calls)
        assert (tmp_path / "published.txt").read_text() == "published"
