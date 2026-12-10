import pytest
from a13n_harness_ui.composition.models import ResolvedAgentNode
from a13n_harness_ui.configuration.models import AgentResource


def native(kind, **options):
    return {"capability": "NativeTool", "configuration": {"tool": {"kind": kind, **options}}}


def web(**configuration):
    return {"capability": "web", "configuration": configuration}


@pytest.mark.parametrize(
    ("legacy", "expected"),
    [
        ({"mode": "off"}, ["native"]),
        ({"mode": "native", "search_context_size": "low"}, ["native"]),
        ({"mode": "host", "backend": "web-provider-one"}, ["native", "web-provider-one"]),
        (
            {"mode": "host", "backend_priority": ["web-provider-one", "default", "web-provider-one"]},
            ["native", "web-provider-one", "default"],
        ),
        ({"mode": "auto"}, ["native", "default"]),
    ],
)
def test_legacy_search_lifts_and_preserves_host_intent(legacy, expected):
    agent = AgentResource.model_validate(
        {
            "schema_version": "1",
            "kind": "agent",
            "id": "agent-test",
            "name": "Test",
            "capabilities": [
                native("web_search", external_web_access=True, max_uses=2),
                web(search=legacy, scrape={"mode": "host"}),
            ],
        }
    )
    [selection] = agent.capabilities
    assert selection.capability == "web"
    search = selection.configuration["search"]
    assert search["backends"] == expected
    assert search["native"] == {
        "max_uses": 2,
        **({"search_context_size": "low"} if "search_context_size" in legacy else {}),
    }
    assert selection.configuration["scrape"] == {"backends": ["default"]}


@pytest.mark.parametrize(
    ("item", "operation", "other"),
    [
        (native("web_search", max_uses=2), "search", "scrape"),
        (native("web_fetch", max_uses=2), "scrape", "search"),
        ({"capability": "WebFetch", "configuration": {"local": False, "max_uses": 2}}, "scrape", "search"),
        ({"capability": "WebSearch", "configuration": {"local": False, "max_uses": 2}}, "search", "scrape"),
    ],
)
def test_standalone_legacy_tools_enable_only_their_operation(item, operation, other):
    agent = AgentResource.model_validate(
        {
            "schema_version": "1",
            "kind": "agent",
            "id": "agent-test",
            "name": "Test",
            "capabilities": [item],
        }
    )
    [selection] = agent.capabilities
    assert selection.configuration == {
        operation: {"backends": ["native"], "native": {"max_uses": 2}},
        other: {"backends": []},
        "fetch": {"enabled": False},
        "download": {"enabled": False},
    }


def test_frozen_legacy_web_projects_without_rewriting_the_capture():
    node = ResolvedAgentNode.model_validate(
        {
            "source_kind": "agent",
            "source_id": "agent-test",
            "roster_name": "test",
            "model": {
                "model_id": "model-test",
                "route": "openai:gpt-5",
                "authentication": {"kind": "api_key", "env": "OPENAI_API_KEY"},
            },
            "capabilities": [web(search={"mode": "off"}), native("web_search", external_web_access=True)],
        }
    )
    original = node.model_dump_json()
    [selection] = node.runtime_capabilities()
    assert selection.configuration == {
        "search": {"backends": ["native"]},
        "scrape": {"backends": ["default"]},
    }
    assert node.model_dump_json() == original


def test_legacy_agent_yaml_with_omitted_scrape_stays_host_only():
    import yaml

    agent = AgentResource.model_validate(
        yaml.safe_load("""
schema_version: "1"
kind: agent
id: agent-test
name: Legacy Web
capabilities:
  - capability: web
    configuration:
      search: {mode: auto}
""")
    )
    [selection] = agent.capabilities
    assert selection.configuration == {
        "search": {"backends": ["native", "default"]},
        "scrape": {"backends": ["default"]},
    }
