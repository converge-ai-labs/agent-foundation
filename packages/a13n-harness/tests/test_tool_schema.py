from typing import Annotated, Literal
from unittest.mock import AsyncMock, Mock

import pytest
from a13n_harness.capabilities.browser import BrowserBackend, BrowserUseCapability
from a13n_harness.capabilities.overlay import _OverlayRunCapability
from a13n_harness.context import AgentContext
from a13n_harness.environment.accessibility import AccessibilityRootScope
from a13n_harness.environment.advanced import create_environment_runtime
from a13n_harness.environment.models import COMPUTER_ACTIONS
from a13n_harness.tools.schema import HarnessToolJsonSchema
from a13n_harness.toolsets._accessibility_references import AccessibilityReferences
from a13n_harness.toolsets.accessibility import _Roots
from a13n_harness.toolsets.computer import ComputerToolset
from pydantic import BaseModel, Field, ValidationError
from pydantic_ai.realtime.google import _schema_from_json_schema
from pydantic_core import core_schema

from .test_accessibility_environment import _mount
from .test_environment_core import _instance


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


def test_inline_tagged_union_variants_keep_other_defaults():
    def choice(tag):
        return core_schema.typed_dict_schema(
            {
                "kind": core_schema.typed_dict_field(
                    core_schema.with_default_schema(core_schema.literal_schema([tag]), default=tag), required=False
                ),
                "count": core_schema.typed_dict_field(
                    core_schema.with_default_schema(core_schema.int_schema(), default=1), required=False
                ),
            }
        )

    schema = HarnessToolJsonSchema().generate(
        core_schema.tagged_union_schema({"a": choice("a"), "b": choice("b")}, "kind")
    )
    assert "$defs" not in schema
    assert schema["oneOf"] == list(schema["discriminator"]["mapping"].values())
    for variant in schema["oneOf"]:
        _assert_required_tag(variant, "kind")
        assert variant["required"] == ["kind"]
        assert variant["properties"]["count"]["default"] == 1


def test_nested_union_reuses_definitions_only_for_matching_tag_requirements():
    class Start(BaseModel):
        kind: Literal["item"] = "item"
        op: Literal["start"] = "start"

    class Stop(BaseModel):
        kind: Literal["item"] = "item"
        op: Literal["stop"] = "stop"

    class Wait(BaseModel):
        kind: Literal["wait"] = "wait"

    class Request(BaseModel):
        standalone: Start
        by_op: Annotated[Start | Stop, Field(discriminator="op")]
        nested: Annotated[Annotated[Start | Stop, Field(discriminator="op")] | Wait, Field(discriminator="kind")]

    schema = Request.model_json_schema(schema_generator=HarnessToolJsonSchema)
    definitions = schema["$defs"]

    def resolve(ref):
        return definitions[ref.removeprefix("#/$defs/")]

    props = schema["properties"]
    standalone = resolve(props["standalone"]["$ref"])
    assert "required" not in standalone
    assert standalone["properties"]["kind"]["default"] == Start().kind
    assert standalone["properties"]["op"]["default"] == Start().op

    outer = props["nested"]
    nested, wait = outer["oneOf"]
    assert outer["discriminator"]["mapping"]["item"] == nested
    assert wait["$ref"] == outer["discriminator"]["mapping"]["wait"] == "#/$defs/Wait"
    _assert_required_tag(resolve(wait["$ref"]), "kind")
    by_op = props["by_op"]
    for union in (by_op, nested):
        refs = [choice["$ref"] for choice in union["oneOf"]]
        assert set(refs) == set(union["discriminator"]["mapping"].values())
        for ref in refs:
            variant = resolve(ref)
            _assert_required_tag(variant, "op")
            if union is nested:
                _assert_required_tag(variant, "kind")
            else:
                assert "kind" not in variant["required"]
                assert variant["properties"]["kind"]["default"] == "item"
    assert len(definitions) == 6  # Standalone Start, two groups of Start/Stop, and one unshared Wait.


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
