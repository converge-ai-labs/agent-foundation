"""Progressive discovery contracts on the real Harness/ToolManager path."""

from __future__ import annotations

import json
from dataclasses import replace

import pytest
from a13n_harness.capabilities import CodeActCapability, ProxyToolSearchConfig, ToolSearchCapability, ToolSearchGroup
from pydantic_ai import Tool
from pydantic_ai.toolsets import FunctionToolset

from .test_tool_search import _group, _run

pytestmark = pytest.mark.anyio


def _operation(value: int = 1) -> int:
    return value


async def test_keywords_recall_any_word_and_rank_coverage_first():
    queries = ["github create issue", "CREATE create ISSUE", "create-issue", "createIssue"]
    _, results = await _run(
        (
            _group(
                Tool(_operation, name="create_issue", description="Open a ticket"),
                Tool(_operation, name="delete_issue", description="Remove a ticket"),
                Tool(_operation, name="create_repository", description="Create a repository"),
                group="github",
            ),
        ),
        [("discover_tools", {"query": query}) for query in queries],
        batched=True,
    )
    for result in results:
        page = result.content
        assert page["detail"] == "summary"
        assert [entry["tool"] for entry in page["tools"]] == ["create_issue", "create_repository", "delete_issue"]
        assert "parameters_json_schema" not in page["tools"][0]


async def test_exact_identity_precedes_fuzzy_candidates_and_disambiguates_groups():
    sources = {
        group: ToolSearchGroup(
            FunctionToolset(
                [
                    Tool(_operation, name="lookup"),
                    Tool(_operation, name="lookup_extra"),
                ],
                id=group,
            ),
            "Broad domain description",
        )
        for group in ("crm", "docs")
    }
    _, results = await _run(
        (ToolSearchCapability(groups=sources),),
        [
            ("discover_tools", {"query": " LOOKUP "}),
            ("discover_tools", {"query": "lookup", "group": "crm"}),
            ("discover_tools", {"query": "DOCS__LOOKUP"}),
            ("discover_tools", {"query": "lookup", "group": "crm", "detail": "summary"}),
            ("discover_tools", {"query": "lookup", "group": "crm", "offset": 1}),
        ],
        batched=True,
    )
    assert results[0].content["detail"] == "summary"
    assert [(x["group"], x["tool"]) for x in results[0].content["tools"]] == [
        ("crm", "lookup"),
        ("docs", "lookup"),
        ("crm", "lookup_extra"),
        ("docs", "lookup_extra"),
    ]
    assert all(result.content["detail"] == "summary" for result in results)
    assert [(x["group"], x["tool"]) for x in results[1].content["tools"]] == [
        ("crm", "lookup"),
        ("crm", "lookup_extra"),
    ]
    assert [(x["group"], x["tool"]) for x in results[2].content["tools"]] == [
        ("docs", "lookup"),
        ("docs", "lookup_extra"),
        ("crm", "lookup"),
        ("crm", "lookup_extra"),
    ]
    assert results[4].content["total"] == 2
    assert [x["tool"] for x in results[4].content["tools"]] == ["lookup_extra"]


async def test_summary_uses_full_description_for_search_without_reading_source_guidance():
    reads = []
    effects = []

    def action():
        effects.append(True)

    class Source(FunctionToolset):
        async def get_instructions(self, ctx):
            reads.append(True)
            return "Required source instructions"

    source = Source([Tool(action, description=" 多\n" * 300 + "needle")])
    search = ToolSearchCapability(groups={"docs": ToolSearchGroup(source, "unsearchable_domain_text")})
    _, results = await _run(
        (search,),
        [
            ("discover_tools", {"query": "needle"}),
            ("discover_tools", {"query": "action", "detail": "summary"}),
            ("discover_tools", {"query": "unsearchable_domain_text"}),
        ],
        batched=True,
    )
    assert not reads and not effects
    summary = results[0].content["tools"][0]
    assert len(summary["description"]) == 256
    assert summary["description"].endswith("…") and "\n" not in summary["description"]
    assert set(summary) == {"group", "tool", "description", "codeact_eligible"}
    assert results[2].content["total"] == 0
    _, results = await _run((search,), [("describe_tool", {"group": "docs", "tool": "action"})])
    assert reads == [True] and not effects
    assert results[0].content["tool"]["instructions"] == ["Required source instructions"]


@pytest.mark.parametrize("budget", [1024])
async def test_auto_expansion_budget_counts_complete_utf8_response(budget):
    import a13n_harness.toolsets.tool_search as search

    config = ProxyToolSearchConfig(max_search_bytes=budget)
    threshold = min(8192, budget)
    _, initial = await _run(
        (
            _group(
                Tool(_operation, name="large", description="多" * 3000),
                Tool(_operation, name="small", description="x"),
                config=config,
            ),
        ),
        [("discover_tools", {"query": "large"}), ("discover_tools", {"query": "small"})],
        batched=True,
    )
    assert initial[0].content["detail"] == "summary"
    size = search._json_bytes(initial[1].content)
    extra = threshold - size
    _, boundary = await _run(
        (
            _group(
                Tool(_operation, name="small", description="x" * (extra + 1)),
                Tool(_operation, name="overs", description="x" * (extra + 2)),
                config=config,
            ),
        ),
        [("discover_tools", {"query": "small"}), ("discover_tools", {"query": "overs"})],
        batched=True,
    )
    assert boundary[0].content["detail"] == "full"
    assert boundary[1].content["detail"] == "summary"


@pytest.mark.parametrize("detail", ["full"])
async def test_byte_limited_pages_follow_next_offset_without_losing_entries(detail):
    names = [f"op_{i}" for i in range(6)]
    _, results = await _run(
        (
            _group(
                *(Tool(_operation, name=name, description="多" * 90) for name in names),
                config=ProxyToolSearchConfig(max_search_bytes=1024),
            ),
        ),
        [("discover_tools", {"query": "", "detail": detail, "offset": i, "limit": 6}) for i in range(7)],
        batched=True,
    )
    pages = [result.content for result in results]
    assert all(len(json.dumps(page, ensure_ascii=False).encode()) <= 1024 for page in pages)
    assert 0 < len(pages[0]["tools"]) < 6
    offset = 0
    found = []
    while offset is not None:
        page = pages[offset]
        assert page["total"] == 6 and page["detail"] == detail
        found.extend(entry["tool"] for entry in page["tools"])
        if detail == "full":
            assert all(
                entry["parameters_json_schema"]["properties"]["value"]["type"] == "integer" for entry in page["tools"]
            )
        offset = page["next_offset"]
    assert found == names
    assert pages[6]["tools"] == [] and pages[6]["next_offset"] is None


async def test_explicit_full_and_describe_fail_for_oversized_definitions_but_summary_survives():
    _, results = await _run(
        (
            _group(
                Tool(_operation, name="giant", description="x" * 2000),
                config=ProxyToolSearchConfig(max_search_bytes=1024),
            ),
        ),
        [
            ("discover_tools", {"query": "giant"}),
            ("discover_tools", {"query": "giant", "detail": "full"}),
            ("describe_tool", {"group": "crm", "tool": "giant"}),
        ],
        batched=True,
    )
    assert results[0].content["detail"] == "summary"
    for result in results[1:]:
        assert result.outcome == "failed"
        assert "no partial schema" in result.content


@pytest.mark.parametrize("codeact", [True])
async def test_describe_custom_name_uses_current_schema_without_discovery_or_execution(codeact):
    effects = []

    def action(value: int):
        effects.append(value)
        return value

    async def prepare(ctx, definition):
        schema = {**definition.parameters_json_schema, "description": f"step-{ctx.run_step}"}
        return replace(definition, parameters_json_schema=schema)

    config = ProxyToolSearchConfig(search_name="find_ops", describe_name="read_op", call_name="invoke_op")
    calls = [("read_op", {"group": "crm", "tool": "action"})] * 2
    if codeact:
        calls = [("run_code", {"code": "await read_op(group='crm', tool='action')"})] * 2
    _, results = await _run(
        (_group(Tool(action, prepare=prepare), config=config), *((CodeActCapability(),) if codeact else ())),
        calls,
    )
    assert not effects
    if not codeact:
        first, second = [r.content["tool"] for r in results]
        assert first["parameters_json_schema"]["description"] != second["parameters_json_schema"]["description"]
        assert first["instructions"] == ["Use exact customer IDs."]
    else:
        assert all("parameters_json_schema" in str(r.content) and "step-" in str(r.content) for r in results)


@pytest.mark.parametrize(
    "names",
    [
        {"search_name": "same", "describe_name": "same"},
        {"call_name": "same", "describe_name": "same"},
        {"describe_name": "invalid name"},
    ],
)
async def test_describe_control_name_validation(names):
    with pytest.raises(ValueError):
        ProxyToolSearchConfig(**names)


async def test_parameter_search_traverses_current_input_schema_only():
    schema = {
        "type": "object",
        "properties": {
            "payload": {"anyOf": [{"$ref": "#/$defs/Node"}, {"type": "null"}]},
            "mapping": {
                "type": "object",
                "additionalProperties": {"type": "string", "description": "warehouse locator"},
            },
            "pair": {"type": "array", "prefixItems": [{"description": "fingerprint"}, {"type": "integer"}]},
        },
        "$defs": {
            "Node": {
                "properties": {
                    "customerId": {"type": "string", "description": "Purchaser reference"},
                    "children": {"type": "array", "items": {"$ref": "#/$defs/Node"}},
                },
                "allOf": [{"description": "nested guidance"}],
            }
        },
        "description": "Root guidance",
        "default": {"description": "defaultsecret"},
        "examples": [{"properties": {"examplesecret": {"description": "examplesecret"}}}],
        "title": "titlesecret",
        "$ref": "https://invalid.example/remotesecret",
    }
    original = json.dumps(schema, sort_keys=True)
    reads = []

    async def prepare(ctx, definition):
        return replace(definition, parameters_json_schema=schema, return_schema={"description": "returnsecret"})

    class Source(FunctionToolset):
        async def get_instructions(self, ctx):
            reads.append(True)
            return "instructionsecret"

    source = Source([Tool(_operation, name="action", description="Execute", prepare=prepare)])
    search = ToolSearchCapability(groups={"ops": ToolSearchGroup(source, "groupsecret")})
    hits = ["CUSTOMERID", "purchas", "warehouse", "fingerprint", "nested", "root", "payload"]
    misses = [
        "defaultsecret",
        "examplesecret",
        "returnsecret",
        "instructionsecret",
        "titlesecret",
        "remotesecret",
        "groupsecret",
        "Node",
    ]
    _, results = await _run((search,), [("discover_tools", {"query": q}) for q in [*hits, *misses]], batched=True)
    assert [r.content["total"] for r in results] == [1] * len(hits) + [0] * len(misses)
    assert all(r.content["detail"] == "summary" for r in results)
    assert not reads and json.dumps(schema, sort_keys=True) == original
