"""A Run mount and its tools must reach the same model request."""

import json
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import replace
from types import SimpleNamespace
from unittest.mock import AsyncMock

import pytest
from a13n_harness import AgentSpec, HarnessBuilder, RunBindings
from a13n_harness.environment import DynamicEnvironmentCapability, DynamicEnvironmentConfiguration
from a13n_harness.environment.advanced import create_empty_environment_runtime
from a13n_service.runs.attempts import Lease
from a13n_service.runs.boundaries import Boundaries
from a13n_service.runs.display import DisplayFold, Tail
from a13n_service.runs.environments import live
from a13n_service.runs.environments.clients.recovery import Recovery
from a13n_service.runs.schemas import EnvironmentMount
from a13n_service.runs.tool_executions.store import MOUNTS
from a13n_service.tenancy.authorize import ExecutionAuthority, Principal
from pydantic_ai import Tool
from pydantic_ai.capabilities import Capability
from pydantic_ai.messages import ModelRequest, UserPromptPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

from .test_host_capabilities import ENVIRONMENT, mount

pytestmark = pytest.mark.anyio


@pytest.mark.parametrize("retry_sibling", [False, True])
async def test_live_mount_adds_context_and_callable_tools_on_the_next_ordinary_request(
    tmp_path, monkeypatch, retry_sibling
):
    runtime = SimpleNamespace(storage=object())
    lease = Lease("run", "attempt", "thread", "org", "ws", 1, "worker", "token")
    principal = Principal("user", "user", ())
    authority = ExecutionAuthority(principal_id="user", organization_id="org", workspace_id="ws", verbs={"run"})
    accepted = EnvironmentMount(name="added", environment_id=ENVIRONMENT)
    row = SimpleNamespace(environment_mounts=[], options={})
    in_transaction = False

    @asynccontextmanager
    async def transaction(storage):
        nonlocal in_transaction
        in_transaction = True
        yield storage
        in_transaction = False

    @asynccontextmanager
    async def guard(action):
        assert not in_transaction and MOUNTS.get() == (accepted,)
        yield

    @asynccontextmanager
    async def open_mounts(runtime, lease, principal, authority, additions, *, configuration):
        assert not in_transaction and additions == (accepted,)
        yield {"added": replace(mount(tmp_path), mount_path="/mnt/added", operation_guard=guard)}

    monkeypatch.setattr(live, "transaction", transaction)
    monkeypatch.setattr(live, "lock_lease", AsyncMock(return_value=(row, None, None)))
    monkeypatch.setattr(live, "open_mounts", open_mounts)
    environment = create_empty_environment_runtime()
    boundaries = Boundaries(lambda: {})
    fold = DisplayFold("run", Tail(), attempt=1, page_items=20, page_bytes=65536)
    boundaries.freeze_display = lambda _: fold.snapshot()

    async def connect() -> str:
        row.environment_mounts.append(accepted.model_dump(mode="json"))
        assert MOUNTS.get() == ()
        return "accepted"

    async def echo(value: str) -> str:
        return value

    turn = 0

    async def model(messages, info):
        nonlocal turn
        turn += 1
        names = {tool.name for tool in info.function_tools}
        if turn == 1:
            assert not names & {"view", "write"}
            calls = {0: DeltaToolCall(name="connect", json_args="{}", tool_call_id="connect")}
            if retry_sibling:
                calls[1] = DeltaToolCall(name="echo", json_args="{}", tool_call_id="invalid")
            yield calls
        elif turn == 2 and retry_sibling:
            # Exact retry requests carry no new Harness context.
            assert not names & {"view", "write"}
            yield {0: DeltaToolCall(name="echo", json_args='{"value":"ok"}', tool_call_id="corrected")}
        elif turn == (3 if retry_sibling else 2):
            prefix = "Current Environment mounts (trusted dynamic context):\n"
            contexts = [
                json.loads(part.content.removeprefix(prefix))
                for message in messages
                if isinstance(message, ModelRequest)
                for part in message.parts
                if isinstance(part, UserPromptPart)
                and isinstance(part.content, str)
                and part.content.startswith(prefix)
            ]
            assert [item["name"] for item in contexts[-1]["mounts"]] == ["added"]
            assert {"view", "write"} <= names
            args = {"file_path": "/mnt/added/proof.txt", "content": "written"}
            yield {0: DeltaToolCall(name="write", json_args=json.dumps(args), tool_call_id="write")}
        else:
            yield "done"

    async with AsyncExitStack() as stack, boundaries.process(AsyncMock()):
        recovery = Recovery(runtime, lease, environment, {}, {})
        mounts = live.LiveMounts(runtime, lease, principal, authority, environment, (), stack, recovery, boundaries)
        executable = HarnessBuilder().build(
            AgentSpec(),
            output_type=str,
            model=FunctionModel(stream_function=model),
            capabilities=(
                boundaries,
                mounts,
                recovery,
                Capability(tools=[Tool(connect), Tool(echo, max_retries=1)]),
                DynamicEnvironmentCapability(DynamicEnvironmentConfiguration(shell_enabled=False)),
            ),
        )
        result = await executable.run("connect", bindings=RunBindings.embedded(environment=environment))
        assert result.output_or_raise() == "done"
    assert (tmp_path / ENVIRONMENT / "proof.txt").read_text() == "written"
