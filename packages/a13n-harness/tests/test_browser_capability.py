import json
from unittest.mock import AsyncMock

import pytest
from a13n_harness.capabilities import BrowserUseCapability
from a13n_harness.capabilities.browser import BrowserBackend, BrowserElement, BrowserObservation
from a13n_harness.capabilities.browser.actions import Click, Press, Ref
from pydantic_ai.exceptions import ModelRetry

pytestmark = pytest.mark.anyio


async def test_native_tools_keep_compact_refs_local_and_invalidate_after_navigation():
    backend = AsyncMock(spec=BrowserBackend)
    backend.observe.return_value = BrowserObservation(
        "Page", "revision-a", (BrowserElement("opaque-target", "button Continue"),)
    )
    backend.interact.return_value = "done"
    owner = BrowserUseCapability(backend)
    tools = owner.get_toolset().tools

    async def call(name, **kwargs):
        schema = tools[name].function_schema
        return await schema.call(schema.validator.validate_python(kwargs), None)

    assert "[e1] button Continue" in await call("browser_observe")
    await call("browser_act", action={"kind": "click", "target": {"kind": "ref", "ref": "e1"}})
    backend.interact.assert_awaited_with(
        Click(kind="click", target=Ref(kind="ref", ref="opaque-target")), revision="revision-a"
    )
    await call("browser_navigate", url="https://example.com")
    with pytest.raises(ModelRetry):
        await call("browser_act", action={"kind": "click", "target": {"kind": "ref", "ref": "e1"}})
    another = BrowserUseCapability(backend).get_toolset().tools
    with pytest.raises(ModelRetry):
        await another["browser_act"].function_schema.call(
            {"action": Click(kind="click", target=Ref(kind="ref", ref="e1"))}, None
        )


@pytest.mark.parametrize("grouped", [True])
async def test_browser_tools_compose_in_the_native_harness_model_loop(grouped):
    from a13n_harness import AgentSpec, HarnessBuilder, RunBindings
    from a13n_harness.capabilities import ToolSearchPlan, ToolSearchSelection
    from pydantic_ai.models.function import DeltaToolCall, FunctionModel

    backend = AsyncMock(spec=BrowserBackend)
    backend.observe.return_value = BrowserObservation(
        "Page", "revision-a", (BrowserElement("continue-target", "button Continue"),)
    )
    backend.interact.return_value = "Clicked. Observe to verify."
    calls = 0

    async def model(messages, info):
        nonlocal calls
        calls += 1
        names = {tool.name for tool in info.function_tools}
        assert ("browser_observe" in names) is (not grouped)

        def call(name, arguments, call_id):
            if grouped:
                arguments = {"group": "browser", "tool": name, "arguments": arguments}
                name = "call_tool"
            return {0: DeltaToolCall(name=name, json_args=json.dumps(arguments), tool_call_id=call_id)}

        if calls == 1:
            yield call("browser_observe", {}, "observe")
            return
        if calls == 2:
            yield call("browser_act", {"action": {"kind": "click", "target": {"kind": "ref", "ref": "e1"}}}, "click")
            return
        yield "Done"

    browser = BrowserUseCapability()
    executable = HarnessBuilder().build(
        AgentSpec(),
        model=FunctionModel(stream_function=model),
        capabilities=(browser,),
        tool_search=ToolSearchPlan(groups={"browser": ToolSearchSelection("Browser", capabilities=(browser,))})
        if grouped
        else None,
        output_type=str,
    )
    result = await executable.run("Click Continue", bindings=RunBindings.embedded(browser_backend=backend))
    assert result.output_or_raise() == "Done"
    backend.interact.assert_awaited_once_with(
        Click(kind="click", target=Ref(kind="ref", ref="continue-target")), revision="revision-a"
    )


@pytest.mark.parametrize("grouped,behind_barrier", [(False, True)], ids=["ordered"])
async def test_browser_wait_yields_to_steering_without_replaying_the_observation(grouped, behind_barrier, monkeypatch):
    import asyncio

    from a13n_harness import AgentSpec, HarnessBuilder, RunBindings
    from a13n_harness.capabilities import ToolSearchPlan, ToolSearchSelection
    from a13n_harness.capabilities.tool_execution import ToolExecutionCapability
    from a13n_harness.tool_execution import ToolExecutionRuntime
    from pydantic_ai.messages import ToolReturnPart
    from pydantic_ai.models.function import DeltaToolCall, FunctionModel

    waiting, drained = asyncio.Event(), asyncio.Event()
    backend = AsyncMock(spec=BrowserBackend)

    async def wait(*args, **kwargs):
        waiting.set()
        try:
            await asyncio.Event().wait()
        finally:
            drained.set()

    backend.wait.side_effect = wait

    async def model(messages, info):
        returns = [part for message in messages for part in message.parts if isinstance(part, ToolReturnPart)]
        if returns:
            assert drained.is_set() is (not behind_barrier)
            assert "change of plan" in str(messages)
            assert json.loads(returns[-1].content) == {
                "verification": "unverified",
                "dispatch": "not_dispatched",
                "reason": "steering",
            }
            yield "done"
        else:
            name = "browser_wait"
            args = {"condition": {"kind": "text", "text": "ready"}, "timeout": 60}
            if grouped:
                args = {"group": "browser", "tool": name, "arguments": args}
                name = "call_tool"
            yield {0: DeltaToolCall(name=name, json_args=json.dumps(args), tool_call_id="wait")}

    browser = BrowserUseCapability()
    executable = HarnessBuilder().build(
        AgentSpec(),
        model=FunctionModel(stream_function=model),
        output_type=str,
        capabilities=(browser, ToolExecutionCapability()),
        tool_search=ToolSearchPlan(groups={"browser": ToolSearchSelection("Browser", capabilities=(browser,))})
        if grouped
        else None,
    )
    runtime = ToolExecutionRuntime()
    if behind_barrier:
        inline = runtime.inline

        async def ordered(operation, *, thread_id, sequential):
            runtime.admit(
                asyncio.Event().wait,
                thread_id=thread_id,
                run_id="earlier",
                tool_name="shell_exec",
                tool_call_id="earlier-call",
                sequential=True,
            )
            waiting.set()
            return await inline(operation, thread_id=thread_id, sequential=sequential)

        monkeypatch.setattr(runtime, "inline", ordered)
    bindings = RunBindings.embedded(browser_backend=backend, tool_execution=runtime)
    try:
        async with asyncio.timeout(5), executable.stream("start", bindings=bindings) as stream:

            async def steer():
                await waiting.wait()
                await stream.steer("change of plan", immediate=True)

            async with asyncio.TaskGroup() as group:
                group.create_task(steer())
                async for _ in stream:
                    pass
            assert stream.result.output_or_raise() == "done"
            assert backend.wait.await_count == (0 if behind_barrier else 1)
    finally:
        await runtime.close()


async def test_restrictive_host_policy_cannot_be_bypassed_by_browser_traffic():
    from types import SimpleNamespace

    from a13n_harness.configuration import RunConfiguration
    from a13n_harness.errors import DefinitionError

    backend = AsyncMock(spec=BrowserBackend)
    ctx = SimpleNamespace(deps=SimpleNamespace(configuration=RunConfiguration(allowed_hosts={"example.com"})))
    with pytest.raises(DefinitionError, match="restrictive allowed_hosts"):
        await BrowserUseCapability(backend).for_run(ctx)
    backend.observe.assert_not_awaited()


async def test_human_control_waits_without_polling_or_replaying_the_pending_action():
    import asyncio

    from a13n_harness.capabilities.browser import BrowserHumanControl

    released = asyncio.Event()
    backend = AsyncMock(spec=BrowserBackend)
    backend.interact.side_effect = BrowserHumanControl("Human control")
    backend.wait_for_handback.side_effect = released.wait
    backend.observe.return_value = BrowserObservation("Signed in", "new-revision", ())
    tools = BrowserUseCapability(backend).get_toolset().tools
    pending = asyncio.create_task(
        tools["browser_act"].function_schema.call({"action": Press(kind="press", key="Enter")}, None)
    )
    await asyncio.sleep(0)
    assert not pending.done()
    backend.interact.assert_awaited_once()
    backend.observe.assert_not_awaited()
    released.set()
    assert "fresh browser_observe" in await pending
    backend.interact.assert_awaited_once()  # No silent replay of the pre-takeover action.
    assert "Signed in" in await tools["browser_observe"].function_schema.call({}, None)


@pytest.mark.parametrize("embedded_backend", [True])
async def test_reused_definition_resolves_each_run_backend_and_resets_references(embedded_backend):
    from a13n_harness import AgentSpec, HarnessBuilder, RunBindings
    from pydantic_ai.models.function import DeltaToolCall, FunctionModel

    default = AsyncMock(spec=BrowserBackend)
    first = default if embedded_backend else AsyncMock(spec=BrowserBackend)
    second = AsyncMock(spec=BrowserBackend)
    for backend, label in ((first, "first"), (second, "second")):
        backend.observe.return_value = BrowserObservation(label, label, (BrowserElement(label, "Continue"),))
        backend.interact.return_value = "done"
    calls = 0

    async def model(messages, info):
        nonlocal calls
        calls += 1
        if calls == 5:
            second.interact.assert_not_awaited()
            assert "Unknown browser reference" in str(messages)
        if calls in (1, 5):
            yield {0: DeltaToolCall(name="browser_observe", json_args="{}", tool_call_id=str(calls))}
        elif calls in (2, 4, 6):
            yield {
                0: DeltaToolCall(
                    name="browser_act",
                    json_args='{"action":{"kind":"click","target":{"kind":"ref","ref":"e1"}}}',
                    tool_call_id=str(calls),
                )
            }
        else:
            yield "done"

    owner = BrowserUseCapability(default if embedded_backend else None)
    executable = HarnessBuilder().build(
        AgentSpec(), model=FunctionModel(stream_function=model), capabilities=(owner,), output_type=str
    )
    bindings = RunBindings.embedded() if embedded_backend else RunBindings.embedded(browser_backend=first)
    assert (await executable.run("first", bindings=bindings)).output_or_raise() == "done"
    assert (
        await executable.run("second", bindings=RunBindings.embedded(browser_backend=second))
    ).output_or_raise() == "done"
    first.interact.assert_awaited_once_with(Click(kind="click", target=Ref(kind="ref", ref="first")), revision="first")
    second.interact.assert_awaited_once_with(
        Click(kind="click", target=Ref(kind="ref", ref="second")), revision="second"
    )
    assert owner._references == {}


async def test_element_and_tab_refs_never_alias_later_targets():
    from a13n_harness.capabilities.browser import BrowserTab

    backend = AsyncMock(spec=BrowserBackend)
    backend.observe.side_effect = [
        BrowserObservation("First", "r1", (BrowserElement("first", "Submit"),)),
        BrowserObservation("Second", "r2", (BrowserElement("second", "Delete"),)),
    ]
    backend.tabs.side_effect = [
        (BrowserTab("a", "A", "about:blank", True), BrowserTab("b", "B", "about:blank", False)),
        (BrowserTab("b", "B", "about:blank", True), BrowserTab("c", "C", "about:blank", False)),
    ]
    tools = BrowserUseCapability(backend).get_toolset().tools

    async def call(name, **kwargs):
        schema = tools[name].function_schema
        return await schema.call(schema.validator.validate_python(kwargs), None)

    assert "[e1]" in await call("browser_observe")
    assert "[e2]" in await call("browser_observe")
    with pytest.raises(ModelRetry):
        await call("browser_act", action={"kind": "click", "target": {"kind": "ref", "ref": "e1"}})
    await call("browser_act", action={"kind": "click", "target": {"kind": "ref", "ref": "e2"}})
    backend.interact.assert_awaited_once_with(Click(kind="click", target=Ref(kind="ref", ref="second")), revision="r2")
    assert "[t1]" in await call("browser_tabs")
    listing = await call("browser_tabs")
    assert "[t1]" not in listing
    assert "[t2] selected" in listing and "[t3]" in listing
    with pytest.raises(ModelRetry):
        await call("browser_tabs", action="close", tab="t1")
