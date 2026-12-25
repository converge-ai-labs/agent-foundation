"""Service selects presentation; Harness owns discovery and local invocation."""

import json
from pathlib import Path
from types import SimpleNamespace
from typing import Any

import pytest
from a13n_harness import DeferredToolResume, RunBindings
from a13n_harness.capabilities import SkillOverride
from a13n_harness.environment.advanced import create_environment_runtime
from a13n_service.infra.ids import new_object_id
from a13n_service.resources.agents import definition, toolsets
from a13n_service.resources.agents.schemas import AgentConfig, AgentOverride, apply_override
from a13n_service.runs.agent import build
from a13n_service.runs.skill_cache import Cache
from a13n_service.runs.skills import SkillPackage, skills_capability
from pydantic import ValidationError
from pydantic_ai.capabilities import Capability
from pydantic_ai.messages import ModelRequest, ToolReturnPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from pydantic_ai.profiles.anthropic import anthropic_model_profile
from pydantic_ai.toolsets import FunctionToolset

from .test_agents import HELPER, HELPER_REVISION, PLUGINS, config, resolved
from .test_host_capabilities import mount

pytestmark = pytest.mark.anyio
CONNECTION = new_object_id("con")


def selection(**changes: Any) -> AgentConfig:
    return config(
        connection_tools=[{"connection_id": CONNECTION}],
        tool_search={
            "config": {"mode": "proxy"},
            "groups": {"knowledge": {"description": "Knowledge lookup", "connections": [CONNECTION]}},
        },
        **changes,
    )


@pytest.mark.parametrize("search", [None, {"mode": "native"}, {"automatic": {}}])
async def test_agent_validation_rejects_normalized_connection_prefix_conflicts(
    service, scripted_model, runs_kit, search
):
    ids = []
    for prefix in ("foo-bar", "foo_bar"):
        response = await service.client.post(
            f"{service.api}/connections",
            json={"name": prefix, "type": "mcp", "config": {"url": "https://example.test/mcp", "tool_prefix": prefix}},
            headers=runs_kit.fresh_key(),
        )
        assert response.status_code == 201, response.text
        ids.append(response.json()["id"])
    model = await runs_kit.create_model(service, scripted_model)
    response = await service.client.post(
        f"{service.api}/agents/validate",
        json={
            "config": {"model": model, "connection_tools": [{"connection_id": id} for id in ids], "tool_search": search}
        },
    )
    assert response.status_code == 400, response.text
    assert "invalid_argument" in response.text
    assert "connection_tools.1.tool_prefix" in response.text


def test_configuration_preserves_defaults_and_validates_membership() -> None:
    assert "tool_search" not in config().model_dump(mode="json")
    selected = selection()
    assert AgentConfig.model_validate_json(selected.model_dump_json()) == selected
    assert selected.tool_search is not None
    assert selected.tool_search.connection_ids == {CONNECTION}
    for groups, message in (
        ({"bad__name": {"description": "Tools"}}, "ToolSearch group"),
        ({"tools": {"description": " "}}, "non-blank"),
        ({"tools": {"description": "Tools", "connections": [new_object_id("con")]}}, "unselected connection"),
        ({"tools": {"description": "Tools", "plugins": ["missing"]}}, "unselected plugin"),
        (
            {name: {"description": "Tools", "connections": [CONNECTION]} for name in ("one", "two")},
            "multiple groups",
        ),
    ):
        with pytest.raises(ValidationError, match=message):
            AgentConfig.model_validate({**selected.model_dump(), "tool_search": {"groups": groups}})


def test_override_replaces_the_plan_and_validates_the_result() -> None:
    selected = selection()
    for override in ({}, {"tool_search": None}):
        assert apply_override(selected, AgentOverride.model_validate(override)).tool_search == selected.tool_search
    disabled = apply_override(selected, AgentOverride.model_validate({"tool_search": {"groups": {}}}))
    assert disabled.tool_search is not None and not disabled.tool_search.groups
    with pytest.raises(ValidationError, match="unselected connection"):
        apply_override(selected, AgentOverride(connection_tools=()))
    cleared = apply_override(selected, AgentOverride.model_validate({"connection_tools": [], "tool_search": {}}))
    assert not cleared.connection_tools


def test_discovery_rejects_removed_environment_selector() -> None:
    with pytest.raises(ValidationError):
        config(tool_search={"groups": {"tools": {"description": "Tools", "capabilities": ["environment"]}}})


@pytest.mark.parametrize("prefix", [None, "docs"])
def test_automatic_groups_follow_selections_and_preserve_exclusions(prefix: str | None) -> None:
    added = new_object_id("con")
    source = Capability(tools=[lambda: "source"], id="environment")
    platform = Capability(id=toolsets.PLATFORM_SOURCE)
    chosen = {"connection_id": added, "tool_prefix": prefix}
    selected = config(
        connection_tools=[{"connection_id": CONNECTION}, chosen],
        tool_search={"automatic": {"exclude_connections": [CONNECTION], "capabilities": ["computer", "browser"]}},
        plugins=[{"instance_name": "audit", "plugin_key": "test.audit"}],
        toolsets={
            "agents": {"enabled": True, "tools": {"create_agent": {"enabled": False}}},
            "models": {"enabled": True},
            "computer": {"enabled": True},
        },
    )
    selected = AgentConfig.model_validate_json(selected.model_dump_json())
    sources = {
        CONNECTION: source,
        added: source,
        "environment": source,
        "web": source,
        "browser": Capability(id="browser"),
        "platform": platform,
    }
    connections = {
        CONNECTION: toolsets.ConnectionInfo(name="Knowledge", type="mcp"),
        added: toolsets.ConnectionInfo(name="Docs", type="mcp", tool_prefix="new_default"),
    }
    plan = definition.tool_search(selected, sources, connections)
    group = prefix or toolsets.connection_group_name(added)
    assert plan is not None
    assert set(plan.groups) == {group, "computer", "browser", "agents", "models"}
    for name, sample in (("agents", "list_agents"), ("models", "list_models")):
        partition = plan.groups[name]
        assert partition.capabilities == (platform,)
        assert sample in partition.tools[toolsets.PLATFORM_SOURCE]
    agents = plan.groups["agents"].tools[toolsets.PLATFORM_SOURCE]
    assert "create_agent" not in agents
    assert agents.isdisjoint(plan.groups["models"].tools[toolsets.PLATFORM_SOURCE])
    assert plan.groups[group].capabilities == (source,)
    assert plan.groups[group].description == "Tools from Docs."
    for selections in ([chosen, {"connection_id": CONNECTION}], [chosen]):
        reordered = apply_override(selected, AgentOverride.model_validate({"connection_tools": selections}))
        next_plan = definition.tool_search(reordered, sources, connections)
        assert next_plan is not None and next_plan.groups[group] == plan.groups[group]
    renamed = {**connections, added: toolsets.ConnectionInfo(name="Renamed", type="mcp", tool_prefix="renamed")}
    renamed_plan = definition.tool_search(selected, sources, renamed)
    assert renamed_plan is not None and renamed_plan.groups[group].description == "Tools from Renamed."
    assert all(not group.plugins for group in plan.groups.values())
    changed = apply_override(selected, AgentOverride.model_validate({"connection_tools": []}))
    overlay = Capability(id="overlay")
    after = definition.tool_search(changed, {"environment": source, "computer-overlay": overlay}, {})
    assert after is not None and set(after.groups) == {"computer", "browser", "agents", "models"}
    computer = after.groups["computer"]
    assert computer.capabilities == (source, overlay)
    assert computer.tools["overlay"] == {"overlay_set"}
    assert computer.tools["environment"] == frozenset(
        tool.model_name
        for group in toolsets.catalog().items
        if group.key == "computer"
        for tool in group.tools
        if tool.key not in {"overlay", "notify"}
    )
    assert not after.groups["browser"].capabilities
    assert not after.groups["agents"].capabilities
    with pytest.raises(ValidationError, match="cannot also define custom groups"):
        config(tool_search={"automatic": {}, "groups": {"custom": {"description": "Custom"}}})


@pytest.mark.parametrize("exclude_platform", [False, True])
def test_automatic_omits_unavailable_or_excluded_platform_groups(exclude_platform: bool) -> None:
    selected = config(
        tool_search={"automatic": {"exclude_platform": exclude_platform}},
        toolsets={"agents": {"enabled": True}} if exclude_platform else {},
    )
    plan = definition.tool_search(selected, {"platform": Capability(id=toolsets.PLATFORM_SOURCE)}, {})
    assert plan is not None and set(plan.groups) == {"computer", "browser"}


@pytest.mark.parametrize(
    ("first", "second", "message"),
    [
        ({"platform_groups": ["agents", "agents"]}, {}, "multiple groups"),
        ({"platform_groups": ["agents"]}, {"platform_groups": ["agents", "models"]}, "multiple groups"),
        ({"platform": True}, {"platform_groups": ["agents"]}, "multiple groups"),
        ({"platform_groups": ["models"]}, {"platform": True}, "multiple groups"),
        ({"platform": True, "platform_groups": ["skills"]}, {}, "cannot combine platform with platform_groups"),
    ],
)
def test_custom_platform_ownership_is_disjoint(first, second, message) -> None:
    with pytest.raises(ValidationError, match=message):
        config(
            tool_search={"groups": {"one": {"description": "One", **first}, "two": {"description": "Two", **second}}}
        )


def test_custom_platform_groups_select_only_enabled_members() -> None:
    selected = config(
        toolsets={"agents": {"enabled": True}, "models": {"enabled": True}},
        tool_search={
            "groups": {
                "authoring": {"description": "Build", "platform_groups": ["agents", "models"]},
                "dormant": {"description": "Skills", "platform_groups": ["skills"]},
            }
        },
    )
    assert AgentConfig.model_validate_json(selected.model_dump_json()) == selected
    platform = Capability(id=toolsets.PLATFORM_SOURCE)
    plan = definition.tool_search(selected, {"platform": platform}, {})
    assert plan is not None
    assert plan.groups["authoring"].capabilities == (platform,)
    names = plan.groups["authoring"].tools[toolsets.PLATFORM_SOURCE]
    assert {"list_agents", "list_models"} <= names and "list_skills" not in names
    assert not plan.groups["dormant"].capabilities


def test_plan_uses_selected_instances_and_child_has_its_own_configuration() -> None:
    from a13n_service.runs.agent import ResolvedSubagent

    connection = Capability(tools=[lambda: "connection"])
    platform = Capability(tools=[lambda: "platform"])
    environment = Capability(tools=[lambda: "environment"], id="environment")
    selected = config(
        connection_tools=[{"connection_id": CONNECTION}],
        plugins=[{"instance_name": "audit", "plugin_key": "test.audit"}],
        toolsets={"agents": {"enabled": True}},
        tool_search={
            "config": {"mode": "proxy"},
            "groups": {
                "tools": {
                    "description": "Selected tools",
                    "connections": [CONNECTION],
                    "plugins": ["audit"],
                    "platform": True,
                    "capabilities": ["files", "shell", "computer", "web"],
                }
            },
        },
        subagents={"mode": "inline", "named": {"helper": {"agent_id": HELPER, "revision_id": HELPER_REVISION}}},
    )
    sources = {CONNECTION: connection, "platform": platform, "environment": environment}
    plan = definition.tool_search(
        selected, sources, {CONNECTION: toolsets.ConnectionInfo(name="Knowledge", type="mcp")}
    )
    assert plan is not None and plan.config.mode == "proxy"
    # An unavailable optional capability is not activated by group membership.
    assert plan.groups["tools"].capabilities == (connection, environment, platform)
    assert plan.groups["tools"].plugins == ("audit",)
    assert selected.model_dump(mode="json")["tool_search"]["groups"]["tools"]["platform"] is True
    assert "platform_groups" not in selected.model_dump(mode="json")["tool_search"]["groups"]["tools"]
    child = resolved(HELPER, HELPER_REVISION, config())
    root = resolved(
        new_object_id("ap"),
        new_object_id("apr"),
        selected,
        connections={CONNECTION: toolsets.ConnectionInfo(name="Knowledge", type="mcp")},
        subagents={"helper": ResolvedSubagent(selected.subagents.named["helper"], HELPER_REVISION, "Help", child)},
    )
    executable = build(
        root,
        capabilities=lambda node: list(sources.values()) if node is root else [],
        tool_sources=lambda node: sources if node is root else {},
        plugins=PLUGINS,
        instrumentation=None,
    )
    built = executable.definition.tool_search
    assert built is not None
    assert built.groups["tools"].capabilities[0] is connection
    assert built.groups["tools"].capabilities[-1] is platform
    from a13n_harness.environment import DynamicEnvironmentCapability

    assert isinstance(built.groups["tools"].capabilities[1], DynamicEnvironmentCapability)
    assert built.groups["tools"].plugins == ("audit",)
    assert executable.definition.subagents[0].agent.tool_search is None


async def test_pinned_skill_group_trigger_reviews_the_service_proxy_target(tmp_path: Path) -> None:
    effects = []
    checkpoint = []
    placement = []

    def lookup(value: int) -> int:
        effects.append(value)
        return value

    connection = Capability(toolsets=[FunctionToolset([lookup], id=CONNECTION)])
    skill_id = new_object_id("sk")
    selected = selection(
        skills=[
            {
                "skill_id": skill_id,
                "trigger_override": {"mode": "replace", "rules": [{"kind": "tool_group", "group": "knowledge"}]},
            }
        ],
        skill_policy={"instruction_catalog": "none"},
    )
    root = resolved(
        new_object_id("ap"),
        new_object_id("apr"),
        selected,
        connections={CONNECTION: toolsets.ConnectionInfo(name="Knowledge", type="connector")},
    )

    async def prove():
        pytest.fail("A hidden review checkpoint does not open the mount to load skill files")

    override = SkillOverride(trigger_override=selected.skills[0].trigger_override)
    capability = skills_capability(
        (SkillPackage("revision", "a" * 64, "lookup-review", "Review lookup calls", override=override),),
        runtime=SimpleNamespace(),
        workspace_id="workspace",
        prove_lease=prove,
        cache=Cache(),
        skill_policy=selected.skill_policy,
        defer_materialization=placement.append,
    )

    async def stream(messages, info):
        returns = [p for m in messages if isinstance(m, ModelRequest) for p in m.parts if isinstance(p, ToolReturnPart)]
        if returns:
            checkpoint.append(returns[-1].content)
            yield "review required"
        else:
            yield {
                0: DeltaToolCall(
                    name="call_tool",
                    json_args=json.dumps({"group": "knowledge", "tool": "lookup", "arguments": {"value": 4}}),
                    tool_call_id="invoke",
                )
            }

    async def model_resolver(context, model_id):
        return FunctionModel(stream_function=stream)

    executable = build(
        root,
        capabilities=lambda _: [connection, capability],
        tool_sources=lambda _: {CONNECTION: connection},
        plugins=PLUGINS,
        instrumentation=None,
    )
    environment = create_environment_runtime(mounts={"workspace": mount(tmp_path)}, default_mount="workspace")
    result = await executable.run(
        "call", bindings=RunBindings.embedded(environment=environment, model_resolver=model_resolver)
    )
    assert result.output_or_raise() == "review required"
    assert len(placement) == 1
    assert effects == []
    [review] = checkpoint
    assert review["code"] == "skill_review_required" and review["executed"] is False
    assert "lookup-review" in json.dumps(review)


@pytest.mark.parametrize("permission", ["allow", "ask", "deny"])
@pytest.mark.parametrize("automatic", [False, True])
async def test_proxy_discovery_restores_history_and_keeps_connection_permissions(
    permission: str, automatic: bool
) -> None:
    effects = []

    def lookup(value: int) -> int:
        effects.append(value)
        return value * 2

    source = Capability(toolsets=[FunctionToolset([lookup], id=CONNECTION)])
    selected = config(
        toolsets={},
        connection_tools=[{"connection_id": CONNECTION, "permission": permission}],
        tool_search={"automatic": {}} if automatic else selection().tool_search,
    )
    root = resolved(
        new_object_id("ap"),
        new_object_id("apr"),
        selected,
        connections={CONNECTION: toolsets.ConnectionInfo(name="Knowledge", type="connector")},
    )
    phase = "discover"
    calls = 0
    group = toolsets.connection_discovery(CONNECTION, "Knowledge").group_name if automatic else "knowledge"
    assert group is not None
    canonical_name = f"{group.replace('_', '_u')}__lookup"

    async def stream(messages, info):
        nonlocal calls
        tools = {tool.name: tool for tool in info.function_tools}
        assert "load_capability" not in tools
        assert "call_tool" in tools and canonical_name not in tools
        if calls == 0:
            calls += 1
            if phase == "discover":
                yield {
                    0: DeltaToolCall(
                        name="describe_tool",
                        json_args=json.dumps({"group": group, "tool": "lookup"}),
                        tool_call_id="search",
                    )
                }
            else:
                yield {
                    0: DeltaToolCall(
                        name="call_tool",
                        json_args=json.dumps({"group": group, "tool": "lookup", "arguments": {"value": 4}}),
                        tool_call_id="invoke",
                    )
                }
        else:
            yield "found" if phase == "discover" else "done"

    async def model_resolver(context, model_id):
        return FunctionModel(stream_function=stream, profile=anthropic_model_profile("claude-sonnet-4-6"))

    executable = build(
        root,
        capabilities=lambda _: [source],
        tool_sources=lambda _: {CONNECTION: source},
        plugins=PLUGINS,
        instrumentation=None,
    )
    bindings = RunBindings.embedded(model_resolver=model_resolver)
    first = await executable.run("find", bindings=bindings)
    assert first.output_or_raise() == "found"
    state = type(first.state).model_validate_json(first.state.model_dump_json())
    phase = "invoke"
    calls = 0
    result = await executable.run("call", previous_state=state, bindings=bindings)
    if permission == "ask":
        assert result.status == "suspended"
        assert effects == []
        pending = result.deferred
        assert pending is not None and not pending.calls
        [request] = pending.approvals
        assert request.model_call.tool_name == "call_tool"
        assert request.model_call.tool_call_id == "invoke"
        assert request.target_call.tool_name == canonical_name
        assert request.target_call.args_as_dict() == {"value": 4}
        state = type(result.state).model_validate_json(result.state.model_dump_json())
        result = await executable.run(
            previous_state=state,
            bindings=bindings,
            deferred_resume=DeferredToolResume(
                pending,
                pending.build_results(approvals={request.target_call.tool_call_id: True}),
            ),
        )
    assert result.status == "completed"
    assert result.output_or_raise() == "done"
    assert effects == ([] if permission == "deny" else [4])


@pytest.mark.parametrize("mode", ["direct", "proxy", "native"])
async def test_revision_and_host_mcp_keep_dispatch_and_live_connection_checks(service, mode: str) -> None:
    from a13n_service.infra.db import short_session
    from a13n_service.providers.tools import ToolDispatch
    from a13n_service.resources.connections.runtime import open_connections
    from a13n_service.runs.host import resolve_host
    from a13n_service.runs.tables import RunRow
    from a13n_service.tenancy.authorize import execution_authority

    from .test_agents import create_agent, create_model, revision_config
    from .test_connections import SECRET, admin, create, patch, remote, scope

    async with remote() as server:
        connection = await create(
            service,
            {
                "config": {"url": f"{server.url}/mcp", "headers": ["x-api-key"], "tools": ["echo"]},
                "auth": "headers",
                "credential": {"headers": {"x-api-key": SECRET}},
            },
        )
        connection_id = connection["id"]
        catalog_response = await service.client.get(f"{service.api}/toolsets", params={"connection_ids": connection_id})
        assert catalog_response.status_code == 200, catalog_response.text
        descriptor = next(item for item in catalog_response.json()["discovery_sources"] if item["id"] == connection_id)
        assert (
            descriptor == toolsets.connection_discovery(connection_id, connection["name"], prefix="remote").model_dump()
        )
        missing = await service.client.get(f"{service.api}/toolsets", params={"connection_ids": new_object_id("conn")})
        assert missing.status_code == 404
        model_key = await create_model(service)
        agent = await create_agent(
            service,
            f"{mode.title()} tools",
            model_key,
            toolsets={},
            connection_tools=[{"connection_id": connection_id, "permission": "allow"}],
            tool_search=None
            if mode == "direct"
            else {"mode": "native"}
            if mode == "native"
            else {
                "config": {"mode": "proxy"},
                "groups": {
                    "knowledge": {
                        "description": "Knowledge tools",
                        "connections": [connection_id],
                    }
                },
            },
        )
        selected = AgentConfig.model_validate(await revision_config(service, agent))
        root = resolved(
            agent["id"],
            agent["default_revision_id"],
            selected,
            connections={connection_id: toolsets.ConnectionInfo(name="Knowledge", type="mcp")},
        )
        actor, workspace = admin(service), scope(service)
        run = RunRow(
            options={},
            memory_mounts=[],
            environment_mounts=[],
            mcp_headers={connection_id: {"x-trace": "proxy-search"}},
        )
        async with short_session(service.runtime.storage) as session:
            plan = await resolve_host(
                session, run, actor, workspace, root, authority=execution_authority(actor, workspace)
            )
        [planned] = plan.parts[root.revision_id].connections
        dispatches = []

        async def check(dispatch: ToolDispatch) -> None:
            dispatches.append(dispatch)

        runtime = service.runtime
        async with open_connections(
            (planned,),
            check,
            storage=runtime.storage,
            redis=runtime.redis,
            keys=runtime.keys,
            registry=runtime.registry,
            policy=runtime.endpoint_policy,
            settings=runtime.settings.providers,
        ) as capabilities:
            phase = "discover"
            called = False

            async def stream(messages, info):
                nonlocal called
                tools = {tool.name: tool for tool in info.function_tools}
                if mode == "direct":
                    assert "remote_echo" in tools and "call_tool" not in tools and "search_tools" not in tools
                    if not called and phase == "invoke":
                        called = True
                        yield {
                            0: DeltaToolCall(name="remote_echo", json_args='{"text":"hello"}', tool_call_id="invoke")
                        }
                    else:
                        yield "found" if phase == "discover" else "done"
                    return
                if mode == "native":
                    assert "search_tools" in tools and "call_tool" not in tools
                    if not called:
                        called = True
                        if phase == "discover":
                            assert "remote_echo" not in tools
                            yield {
                                0: DeltaToolCall(
                                    name="search_tools", json_args='{"queries":["echo"]}', tool_call_id="search"
                                )
                            }
                        else:
                            assert "remote_echo" in tools
                            name = "remote_echo"
                            yield {0: DeltaToolCall(name=name, json_args='{"text":"hello"}', tool_call_id="invoke")}
                    else:
                        yield "found" if phase == "discover" else "done"
                    return
                assert set(tools) == {"discover_tools", "describe_tool", "call_tool", "list_tools", "list_tool_groups"}
                if not called:
                    called = True
                    if phase == "discover":
                        yield {
                            0: DeltaToolCall(name="list_tools", json_args='{"detail":"full"}', tool_call_id="search")
                        }
                    else:
                        yield {
                            0: DeltaToolCall(
                                name="call_tool",
                                json_args='{"group":"knowledge","tool":"echo","arguments":{"text":"hello"}}',
                                tool_call_id="invoke",
                            )
                        }
                else:
                    yield "found" if phase == "discover" else "done"

            async def model_resolver(context, model_id):
                from pydantic_ai.profiles import ModelProfile

                return FunctionModel(stream_function=stream, profile=ModelProfile(supported_native_tools=frozenset()))

            executable = build(
                root,
                capabilities=lambda _: capabilities,
                tool_sources=lambda _: {connection_id: capabilities[0]},
                plugins=PLUGINS,
                instrumentation=None,
            )
            bindings = RunBindings.embedded(model_resolver=model_resolver)
            found = await executable.run("find", bindings=bindings)
            assert found.output_or_raise() == "found"
            phase = "invoke"
            called = False
            invoked = await executable.run("call", previous_state=found.state, bindings=bindings)
            assert invoked.output_or_raise() == "done"
            assert server.echoed == ["hello"]
            assert len(dispatches) == 1
            assert dispatches[0].connection_id == connection_id
            assert dispatches[0].tool_name == "echo"
            assert server.requests[-1]["x-trace"] == "proxy-search"
            assert server.requests[-1]["x-api-key"] == SECRET
            await patch(service, connection, {"enabled": False})
            called = False
            refused = await executable.run("call again", previous_state=invoked.state, bindings=bindings)
            assert refused.status == "completed"
            assert server.echoed == ["hello"] and len(dispatches) == 1


async def test_plugin_tools_compose_once_for_proxy_search(monkeypatch) -> None:
    from .test_agents import _Plugin

    contributions = []
    effects = []

    def lookup() -> str:
        effects.append("called")
        return "found"

    def get_capabilities(self):
        contributions.append(self.plugin_id)
        return [Capability(tools=[lookup])]

    monkeypatch.setattr(_Plugin, "get_capabilities", get_capabilities)
    selected = config(
        toolsets={},
        plugins=[{"instance_name": "audit", "plugin_key": "test.audit"}],
        tool_search={
            "config": {"mode": "proxy"},
            "groups": {
                "knowledge": {
                    "description": "Knowledge",
                    "plugins": ["audit"],
                }
            },
        },
    )
    root = resolved(new_object_id("ap"), new_object_id("apr"), selected)
    step = 0

    async def stream(messages, info):
        nonlocal step
        step += 1
        if step == 1:
            assert {tool.name for tool in info.function_tools} == {
                "discover_tools",
                "describe_tool",
                "call_tool",
                "list_tools",
                "list_tool_groups",
            }
            yield {
                0: DeltaToolCall(
                    name="call_tool",
                    json_args='{"group":"knowledge","tool":"lookup","arguments":{}}',
                    tool_call_id="call",
                )
            }
        else:
            yield "done"

    async def model_resolver(context, model_id):
        return FunctionModel(stream_function=stream, profile=anthropic_model_profile("claude-sonnet-4-6"))

    executable = build(root, capabilities=lambda _: [], plugins=PLUGINS, instrumentation=None)
    result = await executable.run("go", bindings=RunBindings.embedded(model_resolver=model_resolver))
    assert result.output_or_raise() == "done"
    assert contributions == ["audit"] and effects == ["called"]


@pytest.mark.parametrize(
    "value",
    [
        {"native_search": False, "config": {"mode": "proxy"}},
        {"config": {"mode": "native"}},
        {"config": {"mode": "proxy", "strategy": "regex"}},
    ],
)
def test_search_config_rejects_conflicting_branches(value) -> None:
    with pytest.raises(ValidationError):
        config(tool_search=value)


def test_split_environment_sources_and_opt_in_capabilities() -> None:
    source = Capability(id="environment")
    selected = config(
        tool_search={
            "automatic": {
                "capabilities": ["files", "shell", "web", "memory", "assets"],
                "connections": False,
                "exclude_platform": True,
            }
        }
    )
    sources = {"environment": source, **{key: Capability(id=key) for key in ("web", "memory", "assets")}}
    plan = definition.tool_search(
        selected, sources, {CONNECTION: toolsets.ConnectionInfo(name="Knowledge", type="mcp")}
    )
    assert plan is not None and set(plan.groups) == {"files", "shell", "web", "memory", "assets"}
    assert (
        plan.groups["files"].tools["environment"]
        == toolsets.discovery_members(selected.toolsets, ("files",))["environment"]
    )
    assert (
        plan.groups["shell"].tools["environment"]
        == toolsets.discovery_members(selected.toolsets, ("shell",))["environment"]
    )
    assert plan.groups["memory"].capabilities == (sources["memory"],)
    plan._compose(tuple(sources.values()), {})
    with pytest.raises(ValidationError, match="multiple groups"):
        config(
            tool_search={
                "groups": {
                    "one": {"description": "One", "capabilities": ["files"]},
                    "new": {"description": "New", "capabilities": ["files"]},
                }
            }
        )
    dormant = config(tool_search={"groups": {"platform": {"description": "Platform", "platform": True}}})
    dormant_plan = definition.tool_search(dormant, {}, {})
    assert dormant_plan is not None and not dormant_plan.groups["platform"].capabilities


@pytest.mark.parametrize("key", ["files", "shell", "computer"])
async def test_catalog_discovery_names_match_the_dynamic_environment_surface(key) -> None:
    from types import SimpleNamespace
    from unittest.mock import Mock

    from a13n_harness import AgentContext
    from a13n_harness.environment import DynamicEnvironmentCapability, EnvironmentAction, EnvironmentPermissionSet
    from a13n_harness.environment.advanced import BoundEnvironment
    from pydantic_ai import RunContext
    from pydantic_ai.models.test import TestModel
    from pydantic_ai.usage import RunUsage

    # Grant all operations to inspect the real tool surface without invoking a provider.
    environment = Mock(spec=BoundEnvironment)
    environment.snapshot = SimpleNamespace(
        mounts=(SimpleNamespace(permission_ceiling=EnvironmentPermissionSet(operations=frozenset(EnvironmentAction))),),
        default_mount="workspace",
    )
    deps = Mock(spec=AgentContext, environment=environment, run_id="catalog-contract")
    deps._run_capability.return_value = None
    ctx = RunContext(deps=deps, model=TestModel(), usage=RunUsage())
    selected = config(toolsets={item: {"enabled": item == key} for item in ("files", "shell", "computer")})
    capability = DynamicEnvironmentCapability(toolsets.environment_configuration(selected.toolsets))
    bound = await capability.for_run(ctx)
    native = bound.get_toolset()
    assert native is not None
    native = await native.for_run(ctx)
    async with native:
        step = await native.for_run_step(ctx)
        prepared = await step.get_tools(ctx)
    declared = toolsets.discovery_members(selected.toolsets, (key,))["environment"]
    assert declared and declared == prepared.keys()


async def test_computer_group_includes_service_handback_notifications() -> None:
    from unittest.mock import Mock

    from a13n_service.runs.environments.desktop.notify import HandbackNotifications

    selected = config(toolsets={"computer": {"enabled": True}}, tool_search={"automatic": {}})
    notifications = HandbackNotifications(Mock(), Mock())
    plan = definition.tool_search(selected, {"computer-notify": notifications}, {})
    assert plan is not None
    assert plan.groups["computer"].capabilities == (notifications,)
    assert toolsets.discovery_members(selected.toolsets, ("computer",))["computer-notify"] == {"computer_notify"}
    disabled = config(toolsets={"computer": {"enabled": True, "tools": {"notify": {"enabled": False}}}})
    assert "computer-notify" not in toolsets.discovery_members(disabled.toolsets, ("computer",))


def test_discovered_connections_covers_proxy_automatic_and_native() -> None:
    other = new_object_id("con")
    gated = new_object_id("con")
    connections = {
        CONNECTION: toolsets.ConnectionInfo(name="Knowledge", type="mcp"),
        other: toolsets.ConnectionInfo(name="Other", type="mcp"),
        gated: toolsets.ConnectionInfo(name="Gated", type="mcp", authority="none"),
    }
    both = [{"connection_id": CONNECTION}, {"connection_id": other}]

    def discovered(**changes):
        return definition.discovered_connections(config(connection_tools=both, **changes), connections)

    assert discovered() == frozenset()
    assert discovered(tool_search={"groups": {}}) == frozenset()
    assert discovered(
        tool_search={"groups": {"k": {"description": "Knowledge", "connections": [CONNECTION]}}}
    ) == frozenset({CONNECTION})
    assert discovered(tool_search={"automatic": {"exclude_connections": [other]}}) == frozenset({CONNECTION})
    assert discovered(tool_search={"automatic": {"connections": False}}) == frozenset()
    assert discovered(tool_search={"mode": "native", "sources": {"exclude_connections": [CONNECTION]}}) == frozenset(
        {other}
    )
    assert discovered(tool_search={"mode": "native", "sources": {"connections": False}}) == frozenset()
    selected = config(
        connection_tools=[*both, {"connection_id": gated, "tool_prefix": "safe"}], tool_search={"automatic": {}}
    )
    assert definition.discovered_connections(selected, connections) == frozenset({CONNECTION, other})
    assert definition.connection_tool_prefixes(selected, connections) == {gated: "safe"}


@pytest.mark.parametrize(("before", "after"), [("none", "none"), ("operator", "none"), ("none", "operator")])
async def test_mcp_gate_across_service_approval(executing, scripted_model, runs_kit, before, after):
    from .test_connections import create, patch, remote

    async with remote() as server:
        settings = {"url": f"{server.url}/mcp", "tools": ["echo"], "authority": before}
        connection = await create(executing, {"config": settings})
        agent = await runs_kit.create_agent(
            executing,
            scripted_model,
            connection_tools=[{"connection_id": connection["id"], "permission": "ask"}],
            tool_search={"automatic": {}} if before == after else None,
        )
        submitted = await runs_kit.start_thread(executing, agent, "Echo hello")
        request = await scripted_model.request()
        names = {tool["function"]["name"] for tool in request["tools"]}
        if before == "none":
            (gate,) = (name for name in names if name.startswith("call_mcp_"))
            assert {"call_tool", "remote_echo"}.isdisjoint(names)
            scripted_model.call(
                gate, {"tool_name": "remote_echo", "args_json": '{"text":"hello"}'}, call_id="call_echo"
            )
        else:
            assert "remote_echo" in names
            scripted_model.call("remote_echo", {"text": "hello"}, call_id="call_echo")
        waiting = await runs_kit.sealed(executing, submitted["run"]["id"])
        assert waiting["status"] == "waiting", waiting
        [approval] = waiting["pending"]["approvals"]
        assert approval["tool_name"] == "remote_echo" and server.echoed == []
        if before != after:
            await patch(executing, connection, {"config": {**settings, "authority": after}})
        else:
            scripted_model.say("Done")
        resumed = await executing.client.post(
            f"{executing.api}/runs/{waiting['id']}/resume",
            json={"approvals": {approval["tool_call_id"]: {"action": "approve"}}, "calls": {}},
            headers={"idempotency-key": "approve-mcp"},
        )
        assert resumed.status_code == 201, resumed.text
        successor = await runs_kit.sealed(executing, resumed.json()["id"])
        if before == after:
            assert successor["status"] == "completed" and successor["output"] == "Done", successor
            assert server.echoed == ["hello"]
        else:
            assert successor["status"] == "failed", successor
            assert successor["failure"]["code"] == "deferred_surface_mismatch"
            assert scripted_model.requests.empty() and server.echoed == []


async def test_explicit_proxy_rejects_lowered_mcp_authority(executing, scripted_model, runs_kit):
    from .test_connections import create, patch, remote

    async with remote() as server:
        settings = {"url": f"{server.url}/mcp", "tools": ["echo"]}
        connection = await create(executing, {"config": settings})
        selected = [{"connection_id": connection["id"]}]
        search = {"groups": {"remote": {"connections": [connection["id"]], "description": "Remote tools"}}}
        agent = await runs_kit.create_agent(executing, scripted_model, connection_tools=selected, tool_search=search)
        await patch(executing, connection, {"config": {**settings, "authority": "none"}})
        response = await executing.client.post(
            f"{executing.api}/agents/validate",
            json={"config": {"model": "scripted", "connection_tools": selected, "tool_search": search}},
        )
        assert response.status_code == 400, response.text
        assert (
            "tool_search.groups.remote.connections.0" in response.text
            and "requires operator authority" in response.text
        )
        submitted = await runs_kit.start_thread(executing, agent, "Echo hello")
        run = await runs_kit.sealed(executing, submitted["run"]["id"])
        assert run["status"] == "failed", run
        assert run["failure"]["code"] == "invalid_argument"
        assert "requires operator authority" in run["failure"]["message"]
        assert scripted_model.requests.empty() and server.echoed == []


async def test_checked_toolset_enforces_discovery_max_tools_ceiling() -> None:
    from unittest.mock import Mock

    from a13n_harness import AgentContext, DefinitionError
    from a13n_service.providers.tools import DISCOVERY_MAX_TOOLS, CheckedToolset
    from pydantic import TypeAdapter
    from pydantic_ai import RunContext
    from pydantic_ai.models.test import TestModel
    from pydantic_ai.tools import ToolDefinition
    from pydantic_ai.toolsets import AbstractToolset, ToolsetTool
    from pydantic_ai.usage import RunUsage

    class _StubToolset(AbstractToolset[AgentContext]):
        def __init__(self, count: int):
            self._count = count

        @property
        def id(self) -> str | None:
            return CONNECTION

        async def get_tools(self, ctx: RunContext[AgentContext]) -> dict[str, ToolsetTool[AgentContext]]:
            validator = TypeAdapter(dict[str, Any]).validator
            return {
                name: ToolsetTool(
                    toolset=self, tool_def=ToolDefinition(name=name), max_retries=0, args_validator=validator
                )
                for name in (f"tool_{index}" for index in range(self._count))
            }

        async def call_tool(self, name, tool_args, ctx, tool):
            return None

    async def check(_dispatch) -> None:
        pass

    ctx = RunContext(deps=Mock(spec=AgentContext), model=TestModel(), usage=RunUsage())
    within = CheckedToolset(_StubToolset(DISCOVERY_MAX_TOOLS), CONNECTION, None, check, max_tools=DISCOVERY_MAX_TOOLS)
    assert len(await within.get_tools(ctx)) == DISCOVERY_MAX_TOOLS
    exceeded = CheckedToolset(
        _StubToolset(DISCOVERY_MAX_TOOLS + 1), CONNECTION, None, check, max_tools=DISCOVERY_MAX_TOOLS
    )
    with pytest.raises(DefinitionError) as error:
        await exceeded.get_tools(ctx)
    assert error.value.code == "connection_tools_exceeded"
    assert str(DISCOVERY_MAX_TOOLS) in str(error.value)
    assert "enable Tool Search" not in str(error.value)


async def test_large_mcp_catalog_requires_tool_search_and_isolates_inline_agents(service) -> None:
    from a13n_harness import DefinitionError
    from a13n_service.infra.db import short_session
    from a13n_service.providers.tools import DISCOVERY_MAX_TOOLS, MAX_TOOLS, ToolDispatch
    from a13n_service.resources.agents.schemas import Subagents
    from a13n_service.resources.connections.runtime import open_connections
    from a13n_service.runs.agent import ResolvedSubagent
    from a13n_service.runs.host import resolve_host
    from a13n_service.runs.tables import RunRow
    from a13n_service.tenancy.authorize import execution_authority
    from pydantic_ai.profiles import ModelProfile

    from .test_agents import create_agent, create_model, revision_config
    from .test_connections import admin, create, remote, scope

    async with remote(extra_tools=145) as server:
        connection = await create(service, {"config": {"url": f"{server.url}/mcp"}})
        connection_id = connection["id"]
        model_key = await create_model(service)
        actor, workspace = admin(service), scope(service)
        runtime = service.runtime
        child_config = config(
            toolsets={},
            connection_tools=[{"connection_id": connection_id, "permission": "allow"}],
        )
        child = resolved(
            HELPER,
            HELPER_REVISION,
            child_config,
            connections={connection_id: toolsets.ConnectionInfo(name="Remote", type="mcp")},
        )
        for mode in ("direct", "proxy_group", "proxy_automatic", "native", "native_excluded"):
            tool_search_cfg: dict[str, Any] | None
            if mode == "direct":
                tool_search_cfg = None
            elif mode == "proxy_group":
                tool_search_cfg = {
                    "config": {"mode": "proxy"},
                    "groups": {"catalog": {"description": "Large catalog", "connections": [connection_id]}},
                }
            elif mode == "proxy_automatic":
                tool_search_cfg = {"automatic": {}}
            elif mode == "native":
                tool_search_cfg = {"mode": "native"}
            else:
                tool_search_cfg = {"mode": "native", "sources": {"exclude_connections": [connection_id]}}

            agent = await create_agent(
                service,
                f"Large catalog {mode}",
                model_key,
                toolsets={},
                connection_tools=[{"connection_id": connection_id, "permission": "allow"}],
                **({"tool_search": tool_search_cfg} if tool_search_cfg is not None else {}),
            )
            selected = AgentConfig.model_validate(await revision_config(service, agent))
            # Attach a direct-exposure inline child selecting the same connection to verify per-agent isolation.
            root_config = selected.model_copy(
                update={
                    "subagents": Subagents.model_validate(
                        {
                            "mode": "inline",
                            "named": {"helper": {"agent_id": HELPER, "revision_id": HELPER_REVISION}},
                        }
                    )
                }
            )
            root = resolved(
                agent["id"],
                agent["default_revision_id"],
                root_config,
                connections={connection_id: toolsets.ConnectionInfo(name="Remote", type="mcp")},
                subagents={
                    "helper": ResolvedSubagent(root_config.subagents.named["helper"], HELPER_REVISION, "Helper", child)
                },
            )
            run = RunRow(options={}, memory_mounts=[], environment_mounts=[], mcp_headers={})
            async with short_session(runtime.storage) as session:
                plan = await resolve_host(
                    session, run, actor, workspace, root, authority=execution_authority(actor, workspace)
                )
            [root_planned] = plan.parts[root.definition_id].connections
            [child_planned] = plan.parts[child.definition_id].connections
            expect_discovered = mode in {"proxy_group", "proxy_automatic", "native"}
            assert root_planned.max_tools == (DISCOVERY_MAX_TOOLS if expect_discovered else MAX_TOOLS)
            assert child_planned.max_tools == MAX_TOOLS

            dispatches: list[ToolDispatch] = []

            async def check(dispatch: ToolDispatch, _dispatches=dispatches) -> None:
                _dispatches.append(dispatch)

            async with (
                open_connections(
                    (root_planned,),
                    check,
                    storage=runtime.storage,
                    redis=runtime.redis,
                    keys=runtime.keys,
                    registry=runtime.registry,
                    policy=runtime.endpoint_policy,
                    settings=runtime.settings.providers,
                ) as root_caps,
                open_connections(
                    (child_planned,),
                    check,
                    storage=runtime.storage,
                    redis=runtime.redis,
                    keys=runtime.keys,
                    registry=runtime.registry,
                    policy=runtime.endpoint_policy,
                    settings=runtime.settings.providers,
                ) as child_caps,
            ):
                group = "remote" if mode == "proxy_automatic" else "catalog"
                step = 0

                async def stream(messages, info, _mode=mode, _group=group):
                    nonlocal step
                    step += 1
                    tools = {tool.name: tool for tool in info.function_tools}
                    if _mode == "native":
                        if step == 1:
                            assert "search_tools" in tools and "remote_tool_144" not in tools
                            yield {
                                0: DeltaToolCall(
                                    name="search_tools", json_args='{"queries":["tool_144"]}', tool_call_id="search"
                                )
                            }
                        elif step == 2:
                            assert "remote_tool_144" in tools
                            yield {0: DeltaToolCall(name="remote_tool_144", json_args="{}", tool_call_id="invoke")}
                        else:
                            yield "done"
                    elif _mode in {"proxy_group", "proxy_automatic"}:
                        if step == 1:
                            assert "call_tool" in tools and "tool_144" not in tools
                            yield {
                                0: DeltaToolCall(
                                    name="call_tool",
                                    json_args=json.dumps({"group": _group, "tool": "tool_144", "arguments": {}}),
                                    tool_call_id="invoke",
                                )
                            }
                        else:
                            yield "done"
                    else:
                        yield "unreachable"

                async def model_resolver(context, model_id, _stream=stream):
                    return FunctionModel(
                        stream_function=_stream, profile=ModelProfile(supported_native_tools=frozenset())
                    )

                # Build root alone for execution; verify child fails direct exposure independently.
                root_only = resolved(
                    agent["id"],
                    agent["default_revision_id"],
                    selected,
                    connections={connection_id: toolsets.ConnectionInfo(name="Remote", type="mcp")},
                )
                executable = build(
                    root_only,
                    capabilities=lambda _: root_caps,
                    tool_sources=lambda _: {connection_id: root_caps[0]},
                    plugins=PLUGINS,
                    instrumentation=None,
                )
                bindings = RunBindings.embedded(model_resolver=model_resolver)
                if not expect_discovered:
                    with pytest.raises(DefinitionError) as error:
                        await executable.run("call", bindings=bindings)
                    assert error.value.code == "connection_tools_exceeded"
                    assert "enable Tool Search on the Agent" in str(error.value)
                    assert dispatches == []
                    continue

                result = await executable.run("call", bindings=bindings)
                assert result.output_or_raise() == "done"
                assert [item.tool_name for item in dispatches] == ["tool_144"]

                # Inline child without Tool Search still rejects the same 147-tool connection.
                child_exec = build(
                    child,
                    capabilities=lambda _: child_caps,
                    tool_sources=lambda _: {connection_id: child_caps[0]},
                    plugins=PLUGINS,
                    instrumentation=None,
                )
                with pytest.raises(DefinitionError) as child_error:
                    await child_exec.run("call", bindings=bindings)
                assert child_error.value.code == "connection_tools_exceeded"
