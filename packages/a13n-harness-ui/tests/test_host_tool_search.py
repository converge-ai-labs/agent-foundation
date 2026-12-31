"""Exercise Host grouping on the prepared native model surface."""

import json
from dataclasses import replace
from pathlib import Path
from unittest.mock import AsyncMock

import pytest
import yaml
from a13n_harness import RunBindings
from a13n_harness.capabilities.browser import BrowserBackend, BrowserUseCapability
from a13n_harness.compaction import CompactionInput, CompactionResult
from a13n_harness.content import request_input_content
from a13n_harness.environment import EnvironmentFileRef
from a13n_harness_ui.app import open_harness_ui_app
from a13n_harness_ui.browser_context import BrowserContextCapability
from a13n_harness_ui.composition import AgentCompositionResolver, AgentReconstructor
from a13n_harness_ui.composition.host_tool_search import HOST_TOOL_GROUP_CONTEXT_ID
from a13n_harness_ui.configuration import load_harness_ui_configuration
from a13n_harness_ui.configuration.models import AgentToolSearch
from a13n_harness_ui.extensions import HarnessUiExtensionCatalog
from a13n_harness_ui.model_runtime import HarnessUiModelResolver
from a13n_harness_ui.schedules.capability import ScheduleCapability
from a13n_harness_ui.schedules.controller import ScheduleActor, ScheduleController
from a13n_harness_ui.schedules.models import SchedulePage
from a13n_harness_ui.surfaces import RootOperationStatus
from pydantic import ValidationError
from pydantic_ai.capabilities import Capability
from pydantic_ai.messages import ModelRequest, ToolReturnPart
from pydantic_ai.models import ModelRequestParameters
from pydantic_ai.models.function import DeltaToolCall, FunctionModel

from .app_test_support import _settings, _write_configuration
from .test_composition import _MemoryFactory, _selection, _write_source
from .test_host_browser import browsers as browsers

pytestmark = pytest.mark.anyio

GROUPS = {
    "web": {"description": "Browser automation", "host": "browser"},
    "cron": {"description": "Schedule management", "host": "schedules"},
}
CONTROLS = {"search_name": "find_actions", "list_name": "show_actions", "call_name": "invoke_action"}


def _context(request, source_id):
    assert isinstance(request, ModelRequest)
    return [item.value for item in request_input_content(request) if item.metadata.source_id == source_id]


async def _composition(tmp_path: Path, groups, *, tools=None, codeact=False, children=False):
    path = _write_source(tmp_path)
    agent_path = tmp_path / "agents/assistant.yaml"
    agent = yaml.safe_load(agent_path.read_text())
    agent.update(capabilities=[], tools=tools, mcp_servers=[], harness_plugins=[])
    agent["tool_search"] = {"groups": groups, "config": CONTROLS}
    if children:
        reviewer_path = tmp_path / "agents/reviewer.yaml"
        reviewer = yaml.safe_load(reviewer_path.read_text())
        reviewer.update(tool_search=agent["tool_search"], tools=tools)
        reviewer_path.write_text(yaml.safe_dump(reviewer))
        explorer_path = tmp_path / "subagents/explorer.md"
        explorer_path.write_text(explorer_path.read_text().replace("tools: [glob, grep]\n", ""))
    else:
        agent["subagents"] = []
    agent_path.write_text(yaml.safe_dump(agent))
    path.write_text(
        path.read_text() + f"tools: {{enable_codeact: {str(codeact).lower()}, execution: {{mode: inline}}}}\n"
    )
    catalog = HarnessUiExtensionCatalog(host_plugin_factories=(_MemoryFactory(),))
    source = await load_harness_ui_configuration(path)
    composition = AgentCompositionResolver(catalog).resolve_run(
        source, replace(_selection(), mcp_server_ids=(), harness_plugin_ids=())
    )
    return catalog, composition


@pytest.mark.parametrize("source", ["mcp_servers", "harness_plugins", "capabilities"])
def test_group_rejects_mixing_host_and_catalog(source):
    with pytest.raises(ValidationError, match="cannot combine Host tools"):
        AgentToolSearch.model_validate({"groups": {"web": {**GROUPS["web"], source: ["source-example"]}}})


def test_group_rejects_reusing_host_domain_and_preserves_legacy_shape():
    with pytest.raises(ValidationError, match="Host domain 'browser' is selected more than once"):
        AgentToolSearch.model_validate({"groups": {"web": GROUPS["web"], "other": GROUPS["web"]}})
    legacy = AgentToolSearch.model_validate({"groups": {"docs": {"description": "Docs", "mcp_servers": ["mcp-docs"]}}})
    assert "host" not in legacy.model_dump()["groups"]["docs"]


async def test_host_plan_and_canonical_selectors_stay_on_the_native_root(tmp_path):
    _, composition = await _composition(
        tmp_path, GROUPS, tools=["web__browser_read", "cron__list_schedules", "grep"], children=True
    )
    root = composition.root
    assert [group.host for group in root.tool_search.groups.values()] == ["schedules", "browser"]
    assert root.tools == ("web__browser_read", "cron__list_schedules", "grep")
    assert len(root.children) == 2
    assert all(item.definition.tool_search is None or not item.definition.tool_search.groups for item in root.children)
    assert [item.definition.tools for item in root.children] == [("grep",), ("grep",)]


@pytest.mark.parametrize("present", [True, False])
@pytest.mark.parametrize("unknown", [True, False])
async def test_canonical_allowlist_omits_only_known_dormant_host_tools(tmp_path, present, unknown):
    tools = ["web__browser_read", "cron__list_schedules", "show_actions"]
    if unknown:
        tools.append("cron__imaginary")
    catalog, composition = await _composition(tmp_path, GROUPS, tools=tools)
    backend = AsyncMock(spec=BrowserBackend)
    controller = AsyncMock(spec=ScheduleController)
    capabilities = (
        (BrowserUseCapability(backend), ScheduleCapability(controller, ScheduleActor("thread-1", None)))
        if present
        else ()
    )
    reconstructed = AgentReconstructor(catalog, configuration_root=tmp_path).reconstruct(
        composition, subagent_operator=None, root_capabilities=capabilities
    )

    async def model(messages, info):
        assert not unknown
        assert ("show_actions" in {tool.name for tool in info.function_tools}) is present
        if present and not isinstance(messages[-1].parts[0], ToolReturnPart):
            yield {0: DeltaToolCall(name="show_actions", json_args='{"detail":"full"}', tool_call_id="directory")}
        else:
            yield "done"

    async def resolve(ctx, model_id):
        return FunctionModel(stream_function=model)

    result = await reconstructed.executable.run(
        "inspect", bindings=RunBindings.embedded(model_resolver=resolve, configuration=reconstructed.run_configuration)
    )
    if unknown:
        assert result.status == "failed"
        assert result.failure.details["exception_type"] == "CompositionError"
    else:
        assert result.output_or_raise() == "done"
        if present:
            [directory] = [
                part.content
                for message in result.all_messages()
                if isinstance(message, ModelRequest)
                for part in message.parts
                if isinstance(part, ToolReturnPart)
            ]
            assert {entry["tool"] for entry in directory["tools"]} == {"browser_read", "list_schedules"}


@pytest.mark.parametrize("group_names", [(), ("web",), ("cron",), ("web", "cron")])
async def test_host_domains_project_exact_current_controls_and_preserve_browser_guidance(
    tmp_path, browsers, group_names
):
    catalog, composition = await _composition(tmp_path, {name: GROUPS[name] for name in group_names})
    backend = browsers.backend("thread-a", browsers.bindings["thread-a"].identity)
    controller = AsyncMock(spec=ScheduleController)
    controller.list_for_agent.return_value = SchedulePage(items=(), next_cursor=None)
    actor = ScheduleActor("thread-1", "project-main")
    context = BrowserContextCapability(backend)
    browsers.human_thread = "thread-b"
    browsers.handback.takeover()

    def view() -> str:
        return "Browser handbook"

    reconstructed = AgentReconstructor(catalog, configuration_root=tmp_path).reconstruct(
        composition,
        subagent_operator=None,
        root_capabilities=(
            context,
            BrowserUseCapability(backend),
            ScheduleCapability(controller, actor),
            Capability(tools=[view]),
        ),
    )
    requests = 0

    async def model(messages, info):
        nonlocal requests
        tool_names = {tool.name for tool in info.function_tools}
        assert "browser_notify_on_handback" in tool_names
        assert ("browser_read" in tool_names) == ("web" not in group_names)
        assert ("list_schedules" in tool_names) == ("cron" not in group_names)
        assert ("invoke_action" in tool_names) == bool(group_names)
        browser_instructions = "Browser tools operate the Host browser"
        assert info.instructions.count(browser_instructions) == 1
        assert "builtin-skills, path=/test-guidance/harness/browser.md" in info.instructions
        request = messages[-1]
        updates = _context(request, HOST_TOOL_GROUP_CONTEXT_ID)
        if requests == 0:
            [browser] = _context(request, context.id)
            assert "<browser-context>" in browser and "browser_notify_on_handback" in browser
            if group_names:
                [update] = updates
                context_item = next(
                    item
                    for item in request_input_content(request)
                    if item.metadata.source_id == HOST_TOOL_GROUP_CONTEXT_ID
                )
                assert context_item.metadata.model_extra["model_context"]["placement"] == "request_epilogue"
                assert "find_actions" in update and "show_actions" in update and "invoke_action" in update
                assert all((f'group="{name}"' in update) == (name in group_names) for name in GROUPS)
                assert "schema" not in update and "tool_count" not in update
            else:
                assert not updates
            requests += 1
            yield {
                0: DeltaToolCall(
                    name="invoke_action" if "cron" in group_names else "list_schedules",
                    json_args=json.dumps({"group": "cron", "tool": "list_schedules", "arguments": {}})
                    if "cron" in group_names
                    else "{}",
                    tool_call_id="list",
                )
            }
        else:
            assert not updates
            yield "done"

    async def resolve(ctx, model_id):
        return FunctionModel(stream_function=model)

    # Keep a real file surface so the Browser can point at its release handbook.
    result = await reconstructed.executable.run(
        "inspect",
        bindings=RunBindings.embedded(
            model_resolver=resolve,
            configuration=reconstructed.run_configuration,
            instruction_reference_root=EnvironmentFileRef(alias="builtin-skills", path="/test-guidance"),
        ),
    )
    assert result.output_or_raise() == "done"
    assert controller.list_for_agent.await_args.args == (actor,)


async def test_project_without_browser_bindings_omits_host_group(tmp_path, monkeypatch):
    path = _write_configuration(tmp_path)
    agent_path = tmp_path / "agents/assistant.yaml"
    with agent_path.open("a") as resource:
        resource.write(
            "tools: [web__browser_read]\ntool_search: {groups: {web: {description: Browse, host: browser}}}\n"
        )
    with (tmp_path / "projects/main.yaml").open("a") as resource:
        resource.write("defaults: {browser_bindings: []}\n")
    requests = []

    async def model(messages, info):
        requests.append(messages[-1])
        names = {tool.name for tool in info.function_tools}
        assert not names.intersection({"browser_read", "browser_notify_on_handback", "list_tools", "call_tool"})
        assert not _context(messages[-1], HOST_TOOL_GROUP_CONTEXT_ID)
        yield "done"

    async def resolve(self, ctx, model_id):
        return FunctionModel(stream_function=model)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    async with open_harness_ui_app(_settings(tmp_path / "data"), configuration_path=path, host_mode="webui") as app:
        thread = await app.create_thread()
        receipt = await app.submit_thread(thread_id=thread.thread_id, prompt="Inspect", ingress="owner_browser")
        assert (await app.wait_root_operation(receipt.receipt_id)).status is RootOperationStatus.completed
    assert len(requests) == 1


async def test_host_group_codeact_dispatches_browser_but_not_schedules(tmp_path):
    catalog, composition = await _composition(tmp_path, GROUPS, codeact=True)
    backend = AsyncMock(spec=BrowserBackend)
    backend.read.return_value = {"links": ["browser result"]}
    controller = AsyncMock(spec=ScheduleController)
    reconstructed = AgentReconstructor(catalog, configuration_root=tmp_path).reconstruct(
        composition,
        subagent_operator=None,
        root_capabilities=(
            BrowserUseCapability(backend),
            ScheduleCapability(controller, ScheduleActor("thread-1", None)),
        ),
    )
    commands = iter(
        (
            ("find_actions", {"group": "web", "query": "browser_read", "detail": "summary"}),
            ("find_actions", {"group": "cron", "query": "list_schedules", "detail": "summary"}),
            ("run_code", {"code": "await invoke_action(group='web', tool='browser_read', arguments={'kind':'links'})"}),
            ("run_code", {"code": "await invoke_action(group='cron', tool='list_schedules', arguments={})"}),
        )
    )

    async def model(messages, info):
        assert not {"browser_read", "list_schedules"}.intersection(tool.name for tool in info.function_tools)
        assert "Browser tools operate the Host browser" in info.instructions
        assert "`browser_read`" not in info.instructions
        command = next(commands, None)
        if command is None:
            yield "done"
        else:
            name, arguments = command
            yield {0: DeltaToolCall(name=name, json_args=json.dumps(arguments), tool_call_id=f"call-{len(messages)}")}

    async def resolve(ctx, model_id):
        return FunctionModel(stream_function=model)

    result = await reconstructed.executable.run(
        "inspect", bindings=RunBindings.embedded(model_resolver=resolve, configuration=reconstructed.run_configuration)
    )
    assert result.output_or_raise() == "done"
    [browser, schedule, read, rejected] = [
        part.content
        for message in result.all_messages()
        if isinstance(message, ModelRequest)
        for part in message.parts
        if isinstance(part, ToolReturnPart)
    ]
    assert browser["tools"][0]["codeact_eligible"] is True
    assert schedule["tools"][0]["codeact_eligible"] is False
    assert read == {"links": ["browser result"]}
    assert json.loads(rejected)["codeact"]["status"] == "failed"
    backend.read.assert_awaited_once()
    controller.list_for_agent.assert_not_awaited()


@pytest.mark.parametrize("reason", ["revoked", "direct", "compacted"])
async def test_host_directory_clears_or_reprojects_when_history_changes(tmp_path, reason):
    catalog, composition = await _composition(tmp_path, {"web": GROUPS["web"]})
    reconstructor = AgentReconstructor(catalog, configuration_root=tmp_path)
    backend = AsyncMock(spec=BrowserBackend)
    browser = BrowserUseCapability(backend)
    requests = []

    async def model(messages, info):
        requests.append(messages[-1])
        yield "done"

    async def resolve(ctx, model_id):
        return FunctionModel(stream_function=model)

    async def run(current, capabilities, previous_state=None, compaction_result=None):
        reconstructed = reconstructor.reconstruct(current, subagent_operator=None, root_capabilities=capabilities)
        result = await reconstructed.executable.run(
            "inspect",
            previous_state=previous_state,
            compaction_result=compaction_result,
            bindings=RunBindings.embedded(model_resolver=resolve, configuration=reconstructed.run_configuration),
        )
        assert result.output_or_raise() == "done"
        return result

    first = await run(composition, (browser,))
    [initial] = _context(requests[-1], HOST_TOOL_GROUP_CONTEXT_ID)
    assert 'group="web"' in initial
    compaction = None
    if reason == "revoked":
        capabilities = (BrowserContextCapability(unavailable="Browser disabled for this Project."),)
    elif reason == "direct":
        capabilities = (browser,)
        composition = composition.model_copy(update={"root": composition.root.model_copy(update={"tool_search": None})})
    else:
        capabilities = (browser,)
        compaction = CompactionResult.from_summary(
            CompactionInput.create(
                operation_id="compaction-host-directory",
                thread_id=first.thread_id,
                run_id=first.run_id,
                messages=first.all_messages(),
                model_name="test",
                provider_name="test",
                parameters=ModelRequestParameters(),
            ).basis,
            "Previous work summarized.",
        )
    second = await run(composition, capabilities, first.state, compaction)
    [changed] = _context(requests[-1], HOST_TOOL_GROUP_CONTEXT_ID)
    if reason == "compacted":
        assert changed == initial
    else:
        assert "No Host tools are currently grouped." in changed
        if reason == "revoked":
            assert "disabled for this Project" in _context(requests[-1], "a13n-harness-ui.browser-context")[0]
    await run(composition, capabilities, second.state)
    assert not _context(requests[-1], HOST_TOOL_GROUP_CONTEXT_ID)
