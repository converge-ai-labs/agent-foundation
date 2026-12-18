"""UI selects grants; Envd enforces them across file and process APIs."""

import asyncio
import os
import sys
from contextlib import asynccontextmanager
from pathlib import Path

import pytest
from a13n_harness import RunBindings
from a13n_harness.environment import EnvironmentMount, EnvironmentPermissionSet
from a13n_harness.environment.advanced import create_environment_runtime
from a13n_harness.environment.commands import CommandRequest, ShellCommand
from a13n_harness.environment.models import EnvironmentError
from a13n_harness.environment.retention import EnvironmentOutputPolicy
from a13n_harness.providers.environment.local_envd.configuration import LocalEnvdEnvironmentConfiguration
from a13n_harness.providers.environment.local_envd.provider import LOCAL_ENVD
from a13n_harness_ui.environment_bindings import EnvironmentSelectionPatch
from a13n_harness_ui.environment_runtime import _PreparedMount
from a13n_harness_ui.errors import EnvironmentLifecycleError
from a13n_harness_ui.extensions.environment_adapters import LocalEnvdProfileConfiguration
from a13n_harness_ui.sandbox import create_sandbox_runtime, validate_sandbox_runtime
from anyio import fail_after

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]


@pytest.fixture
def binary():
    if sys.platform not in {"linux", "darwin"}:
        pytest.skip("Native Sandbox integration requires Linux or macOS")
    configured = os.environ.get("A13N_ENVD_TEST_BINARY")
    if configured is None:
        pytest.skip("Set A13N_ENVD_TEST_BINARY for the real Sandbox tests")
    return Path(configured).resolve()


def test_unsupported_platform_fails_before_resolving_posix_paths(tmp_path, monkeypatch):
    monkeypatch.setattr("a13n_harness_ui.sandbox.sys.platform", "unsupported")
    with pytest.raises(EnvironmentLifecycleError, match="not available") as failure:
        create_sandbox_runtime(tmp_path / "envd", roots=(tmp_path / "missing",))
    assert failure.value.code == "sandbox_unavailable"


@pytest.mark.skipif(sys.platform not in {"linux", "darwin"}, reason="POSIX outer sandbox")
def test_protected_host_state_is_not_granted_by_a_broad_project_root(tmp_path):
    state = tmp_path / "state"
    thread_files = state / "threads" / "thread-test"
    thread_files.mkdir(parents=True)
    with pytest.raises(EnvironmentLifecycleError, match="overlaps"):
        create_sandbox_runtime(tmp_path / "envd", roots=(tmp_path,), protected_roots=(state,))
    runtime = create_sandbox_runtime(
        tmp_path / "envd", roots=(thread_files,), protected_roots=(state,), thread_files_root=thread_files
    )
    assert runtime.configuration.sandbox.mode == "restricted"
    assert runtime.configuration.egress.mode == "inherit"
    assert [(grant.path, grant.access) for grant in runtime.configuration.sandbox.grants] == [
        ((thread_files / "attachments").as_posix(), "read_only"),
        ((thread_files / "tmp").as_posix(), "read_write"),
    ]


def test_sandbox_profile_defaults_to_restricted_with_inherited_networking():
    selected = LocalEnvdProfileConfiguration()
    assert selected.launch.sandbox.mode == "disabled"
    assert selected.launch.full_control
    assert selected.session.session.sandbox.mode == "restricted"
    assert selected.session.session.egress_mode == "inherit"
    assert selected.session.session.egress is None


async def test_production_sandbox_preflight_probes_real_boundaries(binary, tmp_path):
    root = tmp_path / "project"
    root.mkdir()
    await validate_sandbox_runtime(binary, root)
    assert list(root.iterdir()) == []


async def test_production_sandbox_preflight_rejects_blocked_host_localhost(binary, tmp_path, monkeypatch):
    from a13n_harness.environment.envd_policy import EnvdNetworkConfiguration

    def denied_runtime(*args, **kwargs):
        from a13n_envd_client.eip.v1 import RestrictedSandbox
        from a13n_harness.providers.environment.local_envd.configuration import LocalEnvdLaunchConfiguration

        launch = LocalEnvdLaunchConfiguration(
            sandbox=RestrictedSandbox(mode="restricted", grants=()), egress=EnvdNetworkConfiguration(mode="deny")
        )
        return create_sandbox_runtime(*args, **kwargs, launch=launch)

    monkeypatch.setattr("a13n_harness_ui.sandbox.create_sandbox_runtime", denied_runtime)
    root = tmp_path / "project"
    root.mkdir()
    with pytest.raises(EnvironmentLifecycleError, match="Host localhost connectivity probe failed"):
        await validate_sandbox_runtime(binary, root)


@pytest.mark.parametrize("mode", [None, "deny"])
async def test_sandbox_profile_host_localhost_access(binary, tmp_path, monkeypatch, mode):
    from a13n_harness_ui.composition.models import ResolvedEnvironmentProfile
    from a13n_harness_ui.environment_runtime import EnvironmentSnapshotReconstructor

    root = tmp_path / "project"
    root.mkdir()
    reconstructor = EnvironmentSnapshotReconstructor()

    async def executable():
        return binary

    monkeypatch.setattr(reconstructor.envd, "resolve_executable", executable)
    profile = ResolvedEnvironmentProfile(
        profile_id="environment-test",
        behavior_digest="a" * 64,
        provider_key="local_envd",
        adapter_key="local_envd_project",
        provider_configuration={
            "session": {"session": {"sandbox": {"mode": "restricted", "grants": []}, "egress_mode": mode or "inherit"}}
        },
    )
    server = await asyncio.start_server(lambda reader, writer: writer.close(), "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        thread_files = tmp_path / "thread-files"
        thread_files.mkdir()
        profile = await reconstructor.envd.session_profile(profile, (root,), thread_files_root=thread_files)
        selected = LocalEnvdProfileConfiguration.model_validate(profile.provider_configuration)
        owner = await reconstructor.sandbox_runtime(profile=profile)
        connector = LOCAL_ENVD.execution_connector(
            LocalEnvdEnvironmentConfiguration(
                working_directory=root.as_posix(), **selected.session.model_dump(exclude={"working_directory"})
            ),
            runtime=owner,
            environment_id="network-test",
        )
        environment = await connector.open()
        try:
            assert environment.descriptor.execution_boundary["egress"] == (mode or "inherit")
            processes = environment.operations.processes
            assert processes is not None
            started = await processes.start(
                CommandRequest(
                    command=ShellCommand(
                        profile_id="default", script=f"bash -c 'echo probe > /dev/tcp/127.0.0.1/{port}'"
                    ),
                    output_policy=EnvironmentOutputPolicy(
                        max_inline_bytes=1024, max_output_bytes=4096, overflow="retain"
                    ),
                )
            )
            result = await processes.wait(started.process.handle, condition="tree_cleaned", timeout_seconds=10)
            assert result.status.exit_code is not None
            assert (result.status.exit_code == 0) is (mode is None)
            await processes.release(started.process.handle)
        finally:
            await environment.close()
    finally:
        server.close()
        await server.wait_closed()
        await reconstructor.close()


async def test_shared_sandbox_sessions_preserve_host_paths_and_hide_unrelated_files(binary, tmp_path, monkeypatch):
    project = tmp_path / "project with 'quotes'"
    scratch = tmp_path / "thread-files"
    forbidden = tmp_path / "configuration"
    for root in (project, scratch, forbidden):
        root.mkdir()
    secret = forbidden / "secret"
    secret.write_text("not granted")
    (project / "escape").symlink_to(secret)
    monkeypatch.setenv("PRIVATE_HOST_TOKEN", "not inherited")
    owner = create_sandbox_runtime(binary, roots=(project, scratch), protected_roots=(forbidden,))
    first_connector, second_connector = [
        LOCAL_ENVD.execution_connector(
            LocalEnvdEnvironmentConfiguration(working_directory=root.as_posix()), runtime=owner, environment_id=name
        )
        for root, name in ((project, "first"), (scratch, "second"))
    ]
    async with owner:
        try:
            first = await first_connector.open()
            second = await second_connector.open()
            device = await owner.acquire_device()
            assert len(device._sessions) == 2
            assert first.descriptor.generation != second.descriptor.generation
            assert first.operations.files is not None and second.operations.files is not None
            # Sibling grants, unlike unrelated paths, remain accessible regardless of cwd.
            await first.operations.files.write_text((scratch / "attachment").as_posix(), "shared", mode="create")
            for path in (secret, project / "escape"):
                with pytest.raises(EnvironmentError):
                    await first.operations.files.read_text(path.as_posix())
            await first.close()
            runtime = create_environment_runtime(
                mounts={
                    "workspace": EnvironmentMount(
                        _PreparedMount("workspace", first_connector, EnvironmentPermissionSet(), None),
                        mount_path=project.as_posix(),
                        provider_root=project.as_posix(),
                    )
                },
                default_mount="workspace",
            )
            async with runtime.bind(
                thread_id="thread-test", run_id="run-test", instance=RunBindings.embedded().instance, host_refs={}
            ) as bound:
                await runtime._activate()
                assert bound.resolve_path("result").path == (project / "result").as_posix()
                assert bound.resolve_path((project / "result").as_posix()).path == (project / "result").as_posix()
                await bound.files.write_text((project / "result").as_posix(), "kept", mode="create")
                assert (await bound.files.stat((project / "result").as_posix())).path == (project / "result").as_posix()
                selected = bound.select_files((project / "result").as_posix())
                async with bound.open_files(selected) as files:
                    assert (await files.read_text((project / "result").as_posix())).text == "kept"
            assert len(device._sessions) == 1
            assert (await second.operations.files.read_text((project / "result").as_posix())).text == "kept"
            assert (await owner.describe()).device_id == device.descriptor.device_id
        finally:
            await first.close()
            await second.close()
        assert not device._sessions
    assert (project / "result").read_text() == "kept"
    assert secret.read_text() == "not granted"


async def test_root_runs_share_captured_sandbox_across_directory_views(binary, tmp_path, monkeypatch):
    """Exercise admission through actual model-issued tools, not a replaced Run plan."""
    import asyncio
    import json
    import shlex

    from a13n_envd_client import EIPDeviceConnection
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.model_runtime import HarnessUiModelResolver
    from a13n_harness_ui.settings import EnvdRuntimeSettings
    from a13n_harness_ui.surfaces import RootOperationStatus
    from pydantic_ai.messages import ToolReturnPart
    from pydantic_ai.models.function import DeltaToolCall, FunctionModel

    from .test_app import _settings, _write_configuration

    configuration = tmp_path / "configuration"
    configuration.mkdir()
    config = _write_configuration(configuration)
    agent = configuration / "agents/assistant.yaml"
    agent.write_text(agent.read_text() + "capabilities:\n  - capability: dynamic_environment\n")
    project = tmp_path / "project"
    project.mkdir()
    project_resource = configuration / "projects/main.yaml"
    project_resource.write_text(project_resource.read_text().replace(str(configuration / "workspace"), str(project)))
    secret = configuration / "host-secret"
    secret.write_text("Host-only fixture")
    settings = _settings(tmp_path / "state").model_copy(update={"envd_runtime": EnvdRuntimeSettings(executable=binary)})
    opened = []
    original = EIPDeviceConnection.open_session

    async def open_session(device, **kwargs):
        session = await original(device, **kwargs)
        opened.append((device.descriptor.device_id, session.session_id))
        return session

    monkeypatch.setattr(EIPDeviceConnection, "open_session", open_session)
    async with open_harness_ui_app(settings, configuration_path=config) as app:
        thread = await app.create_thread()
        scratch = await app._thread_files.touch(thread.thread_id)
        calls = (
            ("write", {"file_path": "result.txt", "content": "Sandbox model result"}),
            ("view", {"file_path": str(project / "result.txt")}),
            (
                "shell_exec",
                {
                    "command": f"test ! -r {shlex.quote(str(secret))} && printf sandbox-shell-ok",
                    "cwd": str(project),
                },
            ),
            ("write", {"file_path": str(scratch / "tmp/result.txt"), "content": "Sandbox thread files"}),
            ("view", {"file_path": str(scratch / "tmp/result.txt")}),
        )
        expected = ("result.txt", "Sandbox model result", "sandbox-shell-ok", "result.txt", "Sandbox thread files")
        model_calls = 0

        async def model(messages, info):
            nonlocal model_calls
            step = model_calls % (len(calls) + 1)
            model_calls += 1
            assert {"write", "view", "shell_exec"} <= {tool.name for tool in info.function_tools}
            if step:
                returns = [
                    part
                    for message in messages
                    if message.kind == "request"
                    for part in message.parts
                    if isinstance(part, ToolReturnPart)
                ]
                assert returns, messages[-1]
                assert expected[step - 1] in str(returns[-1].content), returns[-1]
            if step < len(calls):
                name, arguments = calls[step]
                yield {0: DeltaToolCall(name=name, json_args=json.dumps(arguments), tool_call_id=f"call-{model_calls}")}
            else:
                yield "Verified captured Sandbox file and shell tools."

        async def resolve(self, context, model_id):
            return FunctionModel(stream_function=model)

        monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
        for index in range(2):
            receipt = await app.submit_thread(
                thread_id=thread.thread_id,
                prompt="Exercise Sandbox",
                environment=EnvironmentSelectionPatch(environment_profile_id="environment-sandbox"),
            )
            async with asyncio.timeout(30):
                result = await app.wait_root_operation(receipt.receipt_id)
            assert result.status is RootOperationStatus.completed, result
            capture = await app.inspect_operation_configuration(receipt.receipt_id)
            assert capture is not None and capture.environment_profile_id == "environment-sandbox"
            assert len(opened) == 1
            head = await app._store.envd_sessions.get(thread.thread_id, "local")
            assert head is not None and head.session is not None
            assert head.session.descriptor.session_id == opened[0][1]
            assert head.session.descriptor.owner_epoch >= index + 1
        assert (project / "result.txt").read_text() == "Sandbox model result"
        assert (scratch / "tmp/result.txt").read_text() == "Sandbox thread files"
        assert (
            await app.get_thread(thread.thread_id)
        ).thread.configuration.environment_profile_id == "environment-native"
    assert secret.read_text() == "Host-only fixture"


@pytest.mark.parametrize("replacement", ["app", "restart", "reinstall", "cancelled_stop", "late_exit"])
async def test_idle_sandbox_recovers_after_local_owner_replacement(binary, tmp_path, monkeypatch, replacement):
    from a13n_harness.environment.errors import EnvironmentProviderError
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.managed_runtime import ManagedEnvdRuntime

    from .app_test_support import _settings, _write_configuration

    config_dir = tmp_path / "config"
    config_dir.mkdir()
    config = _write_configuration(config_dir)
    settings = _settings(tmp_path / "state")
    root = tmp_path / "workspace"
    root.mkdir()
    project = config_dir / "projects/main.yaml"
    project.write_text(project.read_text().replace(str(config_dir / "workspace"), str(root)))
    resolutions = []

    async def resolve(self, *, reinstall=False):
        resolutions.append(reinstall)
        return binary

    monkeypatch.setattr(ManagedEnvdRuntime, "resolve", resolve)

    async def capture(app, thread_id):
        executor = app._root_runs._executor
        result = await executor.capture(
            thread_id=thread_id,
            prompt="Capture the Sandbox",
            environment=EnvironmentSelectionPatch(environment_profile_id="environment-sandbox"),
        )
        return result.published.value

    async def open_mount(app, composition, *, exact=None):
        runtime = app._root_runs._executor._environments
        profile = composition.environment_profile
        mount, _ = await runtime._prepare_project_mount(
            composition,
            runtime._reconstructor.reconstruct(profile),
            root=root,
            alias="local",
            mount_path=root.as_posix(),
            local_runtime=await runtime._reconstructor.sandbox_runtime(profile=profile),
            original_session_id=exact,
        )
        return await mount.environment.open()

    async def verify_recovery(app, original, first_composition):
        composition = await capture(app, first_composition.thread_id)
        assert composition.session_versions == first_composition.session_versions
        repo = app._store.envd_sessions
        key = (composition.thread_id, "local")
        with pytest.raises((EnvironmentError, EnvironmentProviderError)):
            await open_mount(app, composition, exact=original.session.descriptor.session_id)
        assert await repo.get(*key) == original
        execution = await open_mount(app, composition)
        await execution.close()
        successor = await repo.get(*key)
        assert successor is not None and successor.session is not None
        assert successor.session.status == "active" and successor.version == original.version
        assert successor.session.descriptor.device_id != original.session.descriptor.device_id
        assert successor.session.descriptor.session_id != original.session.descriptor.session_id

    async with open_harness_ui_app(settings, configuration_path=config) as first:
        thread = await first.create_thread()
        composition = await capture(first, thread.thread_id)
        execution = await open_mount(first, composition)
        await execution.close()
        original = await first._store.envd_sessions.get(thread.thread_id, "local")
        assert original is not None and original.session is not None
        if replacement in {"cancelled_stop", "late_exit"}:
            manager = first._root_runs._executor._environments._reconstructor.envd
            device_id = original.session.descriptor.device_id
            runtime = next(runtime for runtime in manager._runtimes.values() if runtime.device_id == device_id)
            shutdown_started, finish_shutdown = asyncio.Event(), asyncio.Event()
            original_shutdown = runtime._shutdown

            async def blocked_shutdown():
                if replacement == "late_exit":
                    raise TimeoutError("Injected termination timeout")
                shutdown_started.set()
                await finish_shutdown.wait()
                await original_shutdown()

            with monkeypatch.context() as patch, fail_after(10):
                patch.setattr(runtime, "_shutdown", blocked_shutdown)
                stop = asyncio.create_task(manager.stop())
                try:
                    if replacement == "late_exit":
                        with pytest.raises(TimeoutError, match="Injected termination timeout"):
                            await stop
                    else:
                        await shutdown_started.wait()
                        stop.cancel()
                        with pytest.raises(asyncio.CancelledError):
                            await stop
                    with pytest.raises(EnvironmentLifecycleError, match="This App is still stopping"):
                        await manager.retirement_device(device_id)
                    shutdown = manager._pending_shutdowns[device_id]
                finally:
                    finish_shutdown.set()
                    if replacement == "late_exit":
                        await original_shutdown()
                await shutdown
            await verify_recovery(first, original, composition)
        elif replacement != "app":
            manager = first._root_runs._executor._environments._reconstructor.envd
            result = await manager.start(
                "environment-envd", root, restart=replacement == "restart", reinstall=replacement == "reinstall"
            )
            assert result.ready, result
            assert (True in resolutions) == (replacement == "reinstall")
            await verify_recovery(first, original, composition)
        else:
            async with open_harness_ui_app(settings, configuration_path=config) as overlapping:
                captured = await capture(overlapping, thread.thread_id)
                with pytest.raises(EnvironmentProviderError) as busy:
                    await open_mount(overlapping, captured)
                assert isinstance(busy.value.__cause__, EnvironmentLifecycleError)
                assert "Another App still owns" in str(busy.value.__cause__)
                assert await first._store.envd_sessions.get(thread.thread_id, "local") == original

    if replacement == "app":
        async with open_harness_ui_app(settings, configuration_path=config) as second:
            await verify_recovery(second, original, composition)


async def test_thread_sessions_share_device_without_sharing_grants(binary, tmp_path, monkeypatch):
    import shlex

    from a13n_harness_ui.composition.models import ResolvedEnvironmentProfile
    from a13n_harness_ui.environment_runtime import EnvironmentSnapshotReconstructor
    from a13n_harness_ui.settings import EnvdRuntimeSettings

    monkeypatch.setenv("PRIVATE_HOST_TOKEN", "must-not-enter-session")
    reconstructor = EnvironmentSnapshotReconstructor(envd_settings=EnvdRuntimeSettings(executable=binary))
    profile = ResolvedEnvironmentProfile(
        profile_id="environment-sandbox",
        behavior_digest="a" * 64,
        provider_key="local_envd",
        adapter_key="local_envd_project",
    )
    projects = [tmp_path / name for name in ("first", "second")]
    threads = [tmp_path / name for name in ("thread-first", "thread-second")]
    environments = []
    try:
        owners = []
        for index, (project, thread) in enumerate(zip(projects, threads, strict=True)):
            project.mkdir()
            thread.mkdir()
            (project / "private").write_text(str(index))
            selected = await reconstructor.envd.session_profile(profile, (project,), thread_files_root=thread)
            (thread / "attachments/input").write_text("submitted input")
            configuration = LocalEnvdProfileConfiguration.model_validate(selected.provider_configuration)
            owner = await reconstructor.sandbox_runtime(profile=selected)
            owners.append(owner)
            connector = LOCAL_ENVD.execution_connector(
                LocalEnvdEnvironmentConfiguration(
                    working_directory=project.as_posix(),
                    **configuration.session.model_dump(exclude={"working_directory"}),
                ),
                runtime=owner,
                environment_id=f"thread-{index}",
            )
            environments.append(await connector.open())
        assert owners[0] is owners[1]
        assert len((await owners[0].acquire_device())._sessions) == 2
        assert environments[0].descriptor.generation != environments[1].descriptor.generation
        for index, environment in enumerate(environments):
            files, processes = environment.operations.files, environment.operations.processes
            assert files is not None and processes is not None
            assert (await files.read_text("private")).text == str(index)
            with pytest.raises(EnvironmentError):
                await files.read_text((projects[1 - index] / "private").as_posix())
            with pytest.raises(EnvironmentError):
                await files.read_text((threads[1 - index] / "attachments/input").as_posix())
            attachment = threads[index] / "attachments/input"
            assert (await files.read_text(attachment.as_posix())).text == "submitted input"
            with pytest.raises(EnvironmentError):
                await files.write_text(attachment.as_posix(), "changed", mode="replace")
            await files.write_text((threads[index] / "tmp/output").as_posix(), "kept", mode="create")
            started = await processes.start(
                CommandRequest(
                    command=ShellCommand(
                        profile_id="default",
                        script=(
                            'test -z "$PRIVATE_HOST_TOKEN" && '
                            f"test ! -r {shlex.quote(str(projects[1 - index] / 'private'))}"
                        ),
                    ),
                    output_policy=EnvironmentOutputPolicy(
                        max_inline_bytes=1024, max_output_bytes=4096, overflow="retain"
                    ),
                )
            )
            result = await processes.wait(started.process.handle, condition="tree_cleaned", timeout_seconds=10)
            assert result.status.exit_code == 0
            await processes.release(started.process.handle)
    finally:
        for environment in environments:
            await environment.close()
        await reconstructor.close()


async def test_runtime_cache_separates_launch_policy_but_not_session_destinations(tmp_path, monkeypatch):
    from a13n_harness_ui.composition.models import ResolvedEnvironmentProfile
    from a13n_harness_ui.environment_runtime import EnvironmentSnapshotReconstructor

    root = tmp_path / "project"
    root.mkdir()
    reconstructor = EnvironmentSnapshotReconstructor()

    async def executable():
        return tmp_path / "envd"

    monkeypatch.setattr(reconstructor.envd, "resolve_executable", executable)

    def profile(mode, hosts=()):
        return ResolvedEnvironmentProfile(
            profile_id="environment-test",
            behavior_digest="a" * 64,
            provider_key="local_envd",
            adapter_key="local_envd_project",
            provider_configuration={
                "launch": {"sandbox": {"mode": "restricted", "grants": []}, "egress": {"mode": mode}},
                "session": {
                    "session": {
                        "egress_mode": "controlled",
                        "egress": {"destinations": {"mode": "allowlist", "hosts": list(hosts)}},
                    }
                }
                if mode == "controlled"
                else {},
            },
        )

    try:
        denied = await reconstructor.sandbox_runtime(profile=profile("deny"))
        inherited = await reconstructor.sandbox_runtime(profile=profile("inherit"))
        controlled = await reconstructor.sandbox_runtime(profile=profile("controlled", ("a.example.com",)))
        assert denied is not inherited and controlled not in (denied, inherited)
        assert denied.configuration.egress.mode == "deny"
        assert inherited.configuration.egress.mode == "inherit"
        assert controlled.configuration.egress.mode == "controlled"
        assert controlled is await reconstructor.sandbox_runtime(profile=profile("controlled", ("b.example.com",)))
        assert denied is await reconstructor.sandbox_runtime(profile=profile("deny"))
    finally:
        await reconstructor.close()


async def test_thread_attachment_grant_is_read_only(binary, tmp_path):
    thread = tmp_path / "thread"
    (thread / "attachments").mkdir(parents=True)
    (thread / "tmp").mkdir()
    attachment = thread / "attachments/input"
    attachment.write_text("submitted input")
    owner = create_sandbox_runtime(binary, roots=(thread,), thread_files_root=thread)
    environment = LOCAL_ENVD.execution_connector(
        LocalEnvdEnvironmentConfiguration(working_directory=thread.as_posix()),
        runtime=owner,
        environment_id="thread-files",
    )
    async with owner:
        try:
            environment = await environment.open()
            files = environment.operations.files
            assert files is not None
            assert (await files.read_text(attachment.as_posix())).text == "submitted input"
            with pytest.raises(EnvironmentError):
                await files.write_text(attachment.as_posix(), "overwritten", mode="replace")
            await files.write_text((thread / "tmp/result").as_posix(), "output", mode="create")
            assert environment.descriptor.execution_boundary["egress"] == "inherit"
        finally:
            await environment.close()
    assert attachment.read_text() == "submitted input"
    assert (thread / "tmp/result").read_text() == "output"


async def test_real_runtime_restart_replaces_device_and_stop_leaves_no_instances(binary, tmp_path):
    from a13n_harness_ui.envd_runtime import EnvdRuntimeManager
    from a13n_harness_ui.settings import EnvdRuntimeSettings

    manager = EnvdRuntimeManager(settings=EnvdRuntimeSettings(executable=binary), runtime_parent=tmp_path / "runtimes")
    try:
        first = await manager.start("environment-envd", tmp_path)
        assert first.ready, first.message
        before = await manager.status()
        assert before.running_devices == 1
        second = await manager.start("environment-envd", tmp_path, restart=True)
        assert second.ready, second.message
        after = await manager.status()
        assert after.running_devices == 1
        assert after.instances[0].device_id != before.instances[0].device_id
        await manager.stop()
        assert (await manager.status()).instances == ()
    finally:
        await manager.close()


async def test_runtime_exit_releases_owner_when_directory_cleanup_fails(binary, tmp_path, monkeypatch):
    from a13n_harness_ui import envd_runtime
    from a13n_harness_ui.settings import EnvdRuntimeSettings

    allocator = envd_runtime.TemporaryLocalEnvdRuntimeAllocator

    def allocation_with_cleanup_error(*, parent):
        @asynccontextmanager
        async def allocate():
            async with allocator(parent=parent)() as root:
                yield root
            raise OSError("runtime directory cleanup failed")

        return allocate

    manager = envd_runtime.EnvdRuntimeManager(
        settings=EnvdRuntimeSettings(executable=binary), runtime_parent=tmp_path / "runtimes"
    )
    try:
        with monkeypatch.context() as patch:
            patch.setattr(envd_runtime, "TemporaryLocalEnvdRuntimeAllocator", allocation_with_cleanup_error)
            started = await manager.start("environment-envd", tmp_path)
        assert started.ready, started.message
        (instance,) = (await manager.status()).instances
        assert await manager.retirement_device(instance.device_id) is not None
        with pytest.raises(OSError, match="runtime directory cleanup failed"):
            await manager.stop()
        assert await manager.retirement_device(instance.device_id) is None
    finally:
        await manager.close()
