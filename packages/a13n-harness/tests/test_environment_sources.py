from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

import pytest
from a13n_harness import (
    AgentIdentityRef,
    AgentInstanceContext,
    EnvironmentMount,
    HarnessBuilder,
    RunBindings,
)
from a13n_harness.environment import (
    FILE_READ_ACTIONS,
    EnvironmentAction,
    EnvironmentError,
    EnvironmentPermissionSet,
)
from a13n_harness.environment.advanced import create_environment_runtime
from a13n_harness.environment.sources import EnvironmentScope
from a13n_harness.providers.environment.direct_local.configuration import (
    DirectLocalEnvironmentConfiguration,
    DirectLocalRootConfiguration,
)
from a13n_harness.providers.environment.direct_local.provider import DIRECT_LOCAL
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.messages import ModelMessage
from pydantic_ai.models.function import AgentInfo, FunctionModel

from .environment_helpers import Source
from .test_environment_connectors import Connector

pytestmark = pytest.mark.anyio


async def _stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
    del messages, info
    yield "ok"


def _executable():
    return HarnessBuilder().build(
        AgentSpec(name="environment-source-test"),
        output_type=str,
        model=FunctionModel(stream_function=_stream),
    )


def _environment(root: Path, environment_id: str) -> Source:
    provider = DIRECT_LOCAL
    return Source(
        provider.execution_connector(
            environment=DirectLocalEnvironmentConfiguration(
                root=DirectLocalRootConfiguration(path=root),
            ),
            state=None,
            environment_id=environment_id,
            runtime=None,
        )
    )


class _TrackingConnector(Connector):
    def __init__(
        self, root: Path, environment_id: str, *, lifecycle_events: list[str] | None = None, fail_entry: bool = False
    ):
        super().__init__(root, failure=fail_entry)
        self.delegate = _environment(root, environment_id).connector
        self.entry: str | None = None
        self.close_calls = 0
        self._events = lifecycle_events

    async def ensure_ready(self):
        return self

    async def open(self):
        if self._events is not None:
            self._events.append(f"enter:{self.environment_id}")
        execution = await super().open()
        self.entry = execution.execution_id
        close = execution.close

        async def tracked_close():
            self.close_calls += 1
            if self._events is not None:
                self._events.append(f"close:{self.environment_id}")
            await close()

        execution.close = tracked_close
        return execution


async def test_environment_input_is_entered_as_workspace_and_closed_non_destructively(
    tmp_path: Path,
) -> None:
    environment = _TrackingConnector(tmp_path, "workspace-environment")
    observed: list[tuple[str, EnvironmentScope]] = []
    bindings = RunBindings(
        instance=AgentInstanceContext(
            identity=AgentIdentityRef(issuer="test", subject="agent"),
            agent_instance_id="agent-instance-1",
            host_refs={"attempt": "attempt-1"},
        )
    )

    async def prepare(context) -> str:
        snapshot = context.environment.snapshot
        assert snapshot.default_mount == "workspace"
        assert [mount.name for mount in snapshot.mounts] == ["workspace"]
        await context.environment.files.write_text("/workspace/value.txt", "preserved", mode="create")
        return "use environment"

    result = await _executable().run(
        input_factory=prepare,
        environment=EnvironmentMount(environment, observer=lambda event, scope, error: observed.append((event, scope))),
        bindings=bindings,
    )

    assert result.output_or_raise() == "ok"
    assert (tmp_path / "value.txt").read_text() == "preserved"
    assert environment.close_calls == 1
    # Execution identity is independent of the Harness mount identity.
    assert environment.entry is not None and environment.entry.startswith("exec-")
    scope = observed[0][1]
    assert (scope.thread_id, scope.run_id) == (result.thread_id, result.run_id)
    assert scope.agent_instance_id == "agent-instance-1"
    assert scope.mount_id != environment.entry
    assert [event for event, _scope in observed] == ["started", "ready", "closed"]


async def test_multiple_environments_apply_permission_ceiling_and_explicit_default(tmp_path: Path) -> None:
    build_root = tmp_path / "build"
    data_root = tmp_path / "data"
    build_root.mkdir()
    data_root.mkdir()
    (data_root / "input.txt").write_text("source")

    async def prepare(context) -> str:
        snapshot = context.environment.snapshot
        assert snapshot.default_mount == "build"
        assert [mount.name for mount in snapshot.mounts] == ["build", "data"]
        await context.environment.files.write_text("/workspace/output.txt", "result", mode="create")
        source = await context.environment.files.read_text("/environment/data/input.txt")
        assert source.text == "source"
        with pytest.raises(EnvironmentError) as exc_info:
            await context.environment.files.write_text(
                "/environment/data/denied.txt",
                "denied",
                mode="create",
            )
        assert exc_info.value.code == "environment_denied"
        return "mixed"

    result = await _executable().run(
        input_factory=prepare,
        environments={
            "build": _environment(build_root, "build"),
            "data": EnvironmentMount(
                _environment(data_root, "data"),
                permission_ceiling=EnvironmentPermissionSet(operations=FILE_READ_ACTIONS),
            ),
        },
        default_environment="build",
    )

    assert result.output_or_raise() == "ok"
    assert (build_root / "output.txt").read_text() == "result"
    assert not (data_root / "denied.txt").exists()


@pytest.mark.parametrize(
    "kwargs",
    [
        {"environment": object(), "environments": {"other": object()}},
        {"environment": object(), "default_environment": "other"},
        {"environments": {}},
        {"environments": {"one": object()}},
        {"environments": {"one": object()}, "default_environment": "missing"},
    ],
)
def test_environment_source_validation_fails_before_stream_entry(kwargs: dict[str, object]) -> None:
    with pytest.raises(EnvironmentError) as exc_info:
        _executable().stream("hello", **kwargs)  # type: ignore[arg-type]
    assert exc_info.value.code == "environment_request_invalid"


@pytest.mark.parametrize(
    "mount_path",
    ["relative", "/with/../parent", "/double//slash", "/trailing/", "C:\\native\\path"],
)
def test_environment_mount_rejects_noncanonical_mount_path(
    tmp_path: Path,
    mount_path: str,
) -> None:
    with pytest.raises(ValueError, match="mount_path"):
        EnvironmentMount(
            _environment(tmp_path, "invalid-mount-path"),
            mount_path=mount_path,
        )


async def test_connector_opens_fresh_executions_across_runs(tmp_path: Path) -> None:
    connector = _TrackingConnector(tmp_path, "repeated")

    async def prepare(context):
        await context.environment.files.stat("/workspace")
        return "hello"

    for _ in range(2):
        assert (await _executable().run(input_factory=prepare, environment=connector)).output_or_raise() == "ok"
    assert len(connector.opened) == connector.close_calls == 2
    assert connector.opened[0].execution_id != connector.opened[1].execution_id


@pytest.mark.parametrize("explicit_ceiling", [False, True])
async def test_runtime_accepts_environments_with_exact_mount_policy(tmp_path: Path, explicit_ceiling: bool) -> None:
    (tmp_path / "value.txt").write_text("preserved")
    environment = _TrackingConnector(tmp_path, "runtime-input")
    permissions = EnvironmentPermissionSet(operations=frozenset({EnvironmentAction.FILE_READ_TEXT}))
    mount = EnvironmentMount(environment, permission_ceiling=permissions) if explicit_ceiling else environment
    runtime = create_environment_runtime(mounts={"workspace": mount}, default_mount="workspace")

    async def prepare(context) -> str:
        assert (await context.environment.files.read_text("/workspace/value.txt")).text == "preserved"
        if explicit_ceiling:
            assert context.environment.snapshot.mounts[0].permission_ceiling == permissions
            with pytest.raises(EnvironmentError) as denied:
                await context.environment.files.write_text("/workspace/other.txt", "denied", mode="create")
            assert denied.value.code == "environment_denied"
        return "use environment"

    result = await _executable().run(input_factory=prepare, bindings=RunBindings.embedded(environment=runtime))
    assert result.output_or_raise() == "ok"
    assert environment.close_calls == 1
    assert not (tmp_path / "other.txt").exists()


async def test_dynamic_environment_inputs_preserve_transfer_and_replacement(tmp_path: Path) -> None:
    roots = [tmp_path / name for name in ("first", "mounted", "replacement")]
    for root in roots:
        root.mkdir()
    first, mounted, replacement = [_TrackingConnector(root, root.name) for root in roots]
    runtime = create_environment_runtime(mounts={"workspace": first}, default_mount="workspace")
    async with runtime.bind(
        thread_id="thread-1", run_id="run-1", instance=RunBindings.embedded().instance, host_refs={}
    ) as bound:
        await runtime._activate()
        await runtime.mount("mounted", mounted)
        await runtime.replace("workspace", EnvironmentMount(replacement))
        await bound.files.write_text("/workspace/replaced.txt", "new target", mode="create")
        await bound.files.write_text("/environment/mounted/added.txt", "added target", mode="create")
    assert [item.close_calls for item in (first, mounted, replacement)] == [0, 1, 1]
    assert not (roots[0] / "replaced.txt").exists()
    assert (roots[2] / "replaced.txt").read_text() == "new target"
    assert (roots[1] / "added.txt").read_text() == "added target"
