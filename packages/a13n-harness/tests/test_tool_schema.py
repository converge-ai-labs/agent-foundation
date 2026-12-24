from datetime import UTC, datetime
from typing import Annotated, Literal
from unittest.mock import AsyncMock, Mock

import pytest
from a13n_harness.capabilities.browser import BrowserBackend, BrowserUseCapability
from a13n_harness.capabilities.overlay import _OverlayRunCapability
from a13n_harness.context import AgentContext
from a13n_harness.environment.accessibility import AccessibilityRootScope
from a13n_harness.environment.advanced import create_environment_runtime
from a13n_harness.environment.computer import (
    ComputerClick,
    ComputerDrag,
    ComputerMove,
    ComputerObservation,
    ComputerPoint,
    ComputerPressKeys,
    ComputerScroll,
    ComputerTypeText,
)
from a13n_harness.environment.models import COMPUTER_ACTIONS
from a13n_harness.toolsets._accessibility_references import AccessibilityReferences
from a13n_harness.toolsets.accessibility import _Roots
from a13n_harness.toolsets.computer import ComputerToolset
from pydantic import BaseModel, Field, ValidationError
from pydantic_ai.realtime.google import _schema_from_json_schema

from .test_accessibility_environment import _mount
from .test_environment_core import _Binding, _instance


def _assert_required_tag(variant, tag):
    assert tag in variant["required"]
    assert "default" not in variant["properties"][tag]


def _assert_live_choices(schema, *path, tag):
    raw = schema
    live = _schema_from_json_schema(schema).model_dump(by_alias=True, exclude_unset=True)
    for key in path:
        raw = raw[key]
        live = live[key]
    if "$ref" in raw:
        raw = schema["$defs"][raw["$ref"].removeprefix("#/$defs/")]
    assert raw["discriminator"]["propertyName"] == tag
    assert len(raw["oneOf"]) == len(live["anyOf"]) > 1
    for variant in raw["oneOf"]:
        _assert_required_tag(schema["$defs"][variant["$ref"].removeprefix("#/$defs/")], tag)
    for variant in live["anyOf"]:
        _assert_required_tag(variant, tag)
    return raw["discriminator"]["mapping"]


@pytest.fixture
async def computer_tools(anyio_backend):
    mount, _ = _mount("one", actions=COMPUTER_ACTIONS)
    runtime = create_environment_runtime(mounts={"one": mount}, default_mount="one")
    async with runtime.bind(thread_id="thread-one", run_id="run-one", instance=_instance(), host_refs={}) as env:
        yield ComputerToolset(env).get_toolset().tools


@pytest.mark.anyio
async def test_computer_batch_tags_agree_with_gemini_live_and_runtime_validation(computer_tools):
    batch = computer_tools["computer_batch"].function_schema
    tags = _assert_live_choices(batch.json_schema, "properties", "steps", "items", tag="kind")
    point = {"x": 12, "y": 34}
    args_by_kind = {
        "click": {"point": point},
        "move": {"point": point},
        "drag": {"start": point, "end": {"x": 23, "y": 45}},
        "scroll": {"point": point, "delta_y": 3},
        "type_text": {"text": "hello"},
        "press_keys": {"keys": ["Enter"]},
    }
    assert tags.keys() == args_by_kind.keys()
    for kind, args in args_by_kind.items():
        valid = batch.validator.validate_python({"observation_id": "live", "steps": [{"kind": kind, **args}]})
        assert valid["steps"][0].kind == kind
        with pytest.raises(ValidationError) as exc:
            batch.validator.validate_python({"observation_id": "live", "steps": [args]})
        assert exc.value.errors()[0]["type"] == "union_tag_not_found"
        with pytest.raises(ValidationError) as exc:
            batch.validator.validate_python(
                {"observation_id": "live", "steps": [{"kind": kind, **args, "unknown": True}]}
            )
        assert exc.value.errors()[0]["type"] == "extra_forbidden"


@pytest.mark.anyio
@pytest.mark.parametrize(
    "name,parameter,tag",
    [
        ("computer_accessibility_roots", "scope", "kind"),
        ("computer_accessibility_read", "request", "kind"),
        ("computer_accessibility_range", "query", "kind"),
        ("computer_accessibility_range_read", "request", "kind"),
        ("computer_ax", "request", "op"),
        ("computer_uia", "request", "op"),
        ("computer_atspi", "request", "op"),
    ],
)
async def test_accessibility_tools_publish_required_tags_in_raw_and_live_schemas(computer_tools, name, parameter, tag):
    schema = computer_tools[name].function_schema.json_schema
    _assert_live_choices(schema, "properties", parameter, tag=tag)
    assert "title" not in schema["properties"][parameter]


def test_projected_roots_still_accepts_omitted_scope():
    schema, validate = AccessibilityReferences().arguments(_Roots)
    assert "scope" not in schema.get("required", ())
    assert validate({}).scope == AccessibilityRootScope()
    with pytest.raises(ValidationError, match="union_tag_not_found"):
        validate({"scope": {}})


def test_accessibility_projection_preserves_default_for_a_standalone_choice_model():
    class AllRoots(BaseModel):
        kind: Literal["all"] = "all"

    class FocusedRoot(BaseModel):
        kind: Literal["focused"] = "focused"

    class Request(BaseModel):
        standalone: AllRoots
        scope: Annotated[AllRoots | FocusedRoot, Field(discriminator="kind")]

    schema, validate = AccessibilityReferences().arguments(Request)
    properties = schema["properties"]
    standalone_ref = properties["standalone"]["$ref"]
    union_ref = properties["scope"]["discriminator"]["mapping"]["all"]
    assert standalone_ref != union_ref
    standalone = schema["$defs"][standalone_ref.removeprefix("#/$defs/")]
    assert "kind" not in standalone.get("required", ())
    assert standalone["properties"]["kind"]["default"] == "all"
    _assert_required_tag(schema["$defs"][union_ref.removeprefix("#/$defs/")], "kind")
    assert validate({"standalone": {}, "scope": {"kind": "all"}}).standalone == AllRoots()


def test_environment_input_constructors_keep_their_default_tags():
    observation = ComputerObservation(
        execution_id="execution-one",
        observed_generation="generation-one",
        observation_id="observation-one",
        target_id="display-one",
        width=640,
        height=480,
        mime_type="image/png",
        captured_at=datetime(2026, 1, 1, tzinfo=UTC),
    )
    point = ComputerPoint(x=12, y=34)
    assert ComputerClick(observation=observation, point=point).kind == "click"
    assert ComputerMove(observation=observation, point=point).kind == "move"
    assert ComputerDrag(observation=observation, start=point, end=ComputerPoint(x=56, y=78)).kind == "drag"
    assert ComputerScroll(observation=observation, point=point).kind == "scroll"
    assert ComputerTypeText(text="hello").kind == "type_text"
    assert ComputerPressKeys(keys=("enter",)).kind == "press_keys"
    assert AccessibilityRootScope().kind == "windows"


def _tagged_unions(node):
    if isinstance(node, dict):
        if "discriminator" in node:
            yield node
        for key, child in node.items():
            if key not in {"default", "examples", "discriminator"}:
                yield from _tagged_unions(child)
    elif isinstance(node, list):
        for child in node:
            yield from _tagged_unions(child)


@pytest.mark.anyio
async def test_desktop_and_browser_toolsets_publish_no_optional_discriminators(computer_tools):
    overlay = _OverlayRunCapability(Mock(spec=AgentContext)).get_toolset().tools
    browser = BrowserUseCapability(AsyncMock(spec=BrowserBackend)).get_toolset().tools
    tagged_tools = set()
    for name, tool in {**computer_tools, **overlay, **browser}.items():
        schema = tool.function_schema.json_schema
        for union in _tagged_unions(schema):
            tagged_tools.add(name)
            tag = union["discriminator"]["propertyName"]
            for variant in union["oneOf"]:
                if "$ref" in variant:
                    variant = schema["$defs"][variant["$ref"].removeprefix("#/$defs/")]
                _assert_required_tag(variant, tag)
    assert {
        "computer_batch",
        "computer_accessibility_roots",
        "overlay_set",
        "browser_act",
        "browser_wait",
    } <= tagged_tools


def _object_schemas(schema, node, path, active_refs=frozenset()):
    if not isinstance(node, dict):
        return
    if node.get("type") == "object":
        yield path, node
    if "$ref" in node and node["$ref"] not in active_refs:
        ref = node["$ref"]
        assert ref.startswith("#/$defs/"), ref
        definition = ref.removeprefix("#/$defs/").replace("~1", "/").replace("~0", "~")
        yield from _object_schemas(schema, schema["$defs"][definition], path, active_refs | {ref})
    for key in ("properties", "patternProperties", "dependentSchemas"):
        for name, child in node.get(key, {}).items():
            yield from _object_schemas(schema, child, f"{path}/{key}/{name}", active_refs)
    for key in ("anyOf", "oneOf", "allOf", "prefixItems"):
        for index, child in enumerate(node.get(key, ())):
            yield from _object_schemas(schema, child, f"{path}/{key}/{index}", active_refs)
    for key in ("items", "additionalProperties", "contains", "not", "if", "then", "else"):
        yield from _object_schemas(schema, node.get(key), f"{path}/{key}", active_refs)


@pytest.mark.anyio
async def test_harness_tool_input_objects_are_closed():
    from a13n_harness import AgentDefinition, AgentSpec, HarnessBuilder, RunBindings, SubagentDefinition
    from a13n_harness.capabilities import (
        AsyncUserInteractionCapability,
        CodeActCapability,
        DocumentsCapability,
        FileMemoryCapability,
        FileMount,
        OverlayCapability,
        RecordMemoryCapability,
        RecordMount,
        SubagentCapability,
        SubagentOperator,
        ToolSearchPlan,
        ToolSearchSelection,
        UserInteractionCapability,
        WebBinding,
        WebCapability,
        WorkingStateCapability,
    )
    from a13n_harness.capabilities.documents import DocumentConverter
    from a13n_harness.environment import EnvironmentMount
    from a13n_harness.environment.configuration import DynamicEnvironmentConfiguration
    from a13n_harness.environment.dynamic import DynamicEnvironmentCapability
    from a13n_harness.environment.models import ENVIRONMENT_ACTION_DISPATCH, EnvironmentAction
    from a13n_harness.environment.operations import EnvironmentOperations
    from a13n_harness.providers.web.contracts import WebClient, WebPolicy, WebScrapeProvider, WebSearchProvider
    from a13n_harness.tool_execution import ToolExecutionRuntime
    from a13n_harness.toolsets.web import (
        WebConfiguration,
        WebScrapeBackendBinding,
        WebScrapeConfiguration,
        WebSearchBackendBinding,
        WebSearchConfiguration,
    )
    from pydantic_ai.capabilities import Capability
    from pydantic_ai.models.function import FunctionModel

    from .memory_helpers import FakeFileStore, FakeRecordStore

    actions = frozenset(EnvironmentAction)
    source = _Binding(
        "test",
        families=frozenset(ENVIRONMENT_ACTION_DISPATCH[action].family for action in actions),
        permissions=actions,
        operations=EnvironmentOperations(),
    )
    runtime = create_environment_runtime(
        mounts={"test": EnvironmentMount(source, permission_ceiling=source.descriptor.permissions)},
        default_mount="test",
    )
    backend = AsyncMock(spec=BrowserBackend)
    backend.resize_viewport = AsyncMock()

    schemas = {}

    async def capture(_, info):
        schemas.update((tool.name, tool.parameters_json_schema) for tool in info.function_tools)
        yield "done"

    def grouped_tool() -> str:
        return "done"

    grouped = Capability(tools=[grouped_tool])
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=capture),
        capabilities=(
            DynamicEnvironmentCapability(DynamicEnvironmentConfiguration()),
            BrowserUseCapability(backend, on_human_control=AsyncMock()),
            OverlayCapability(),
            WebCapability(
                WebConfiguration(
                    search=WebSearchConfiguration(backends=("test",)),
                    scrape=WebScrapeConfiguration(backends=("test",)),
                )
            ),
            WorkingStateCapability(),
            UserInteractionCapability(),
            AsyncUserInteractionCapability(),
            SubagentCapability(async_enabled=True, operator=Mock(spec=SubagentOperator)),
            CodeActCapability(),
            DocumentsCapability(),
            FileMemoryCapability([FileMount("files", FakeFileStore(), "write")]),
            RecordMemoryCapability([RecordMount("records", FakeRecordStore(), "write", recall=False)]),
            grouped,
        ),
        subagents=(
            SubagentDefinition("worker", "One test subagent.", AgentDefinition(agent=AgentSpec(), output_type=str)),
        ),
        tool_search=ToolSearchPlan(groups={"test": ToolSearchSelection("Schema test group", capabilities=(grouped,))}),
    )
    result = await executable.run(
        "Inspect the tool schemas",
        bindings=RunBindings.embedded(
            environment=runtime,
            document_converter=Mock(spec=DocumentConverter),
            tool_execution=ToolExecutionRuntime(),
            web=WebBinding(
                client=Mock(spec=WebClient),
                policy=Mock(spec=WebPolicy),
                search_backends=(WebSearchBackendBinding("test", Mock(spec=WebSearchProvider)),),
                scrape_backends=(WebScrapeBackendBinding("test", Mock(spec=WebScrapeProvider)),),
            ),
        ),
    )
    assert result.output_or_raise() == "done"
    assert source.entered == 0
    assert {
        "computer_batch",
        "computer_accessibility_roots",
        "browser_act",
        "browser_resize",
        "overlay_set",
        "view",
        "shell_exec",
        "search",
        "scrape",
        "task_create",
        "ask_user_question",
        "ask_user_question_async",
        "delegate",
        "run_code",
        "run_program",
        "pdf_convert",
        "memory_file_view",
        "memory_record_search",
        "call_tool",
    } <= schemas.keys()

    # Only these parameters delegate key names to the caller or downstream contract.
    open_maps = {
        "browser_cdp/properties/params/anyOf/0",
        "call_tool/properties/arguments",
        "computer_accessibility_find/properties/query/properties/states",
        "run_program/properties/inputs/anyOf/0",
        "shell_exec/properties/environment/anyOf/0",
        "task_create/properties/metadata/anyOf/0",
        "task_update/properties/metadata/anyOf/0",
    }
    found_open = set()
    for name, schema in schemas.items():
        for path, node in _object_schemas(schema, schema, name):
            if node.get("additionalProperties") is False:
                continue
            assert path in open_maps, f"Tool input object must declare additionalProperties: false at {path}"
            assert "properties" not in node and "additionalProperties" in node, f"Expected a map at {path}"
            found_open.add(path)
    assert found_open == open_maps
