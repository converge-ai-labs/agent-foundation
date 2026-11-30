import pytest
from a13n_harness_ui.composition.models import ResolvedAgentNode
from a13n_harness_ui.configuration.models import AgentResource
from a13n_harness_ui.model_presets import API_MODEL_SUGGESTIONS
from a13n_harness_ui.tool_presets import starter_web_capability


def native(kind, **options):
    return {"capability": "NativeTool", "configuration": {"tool": {"kind": kind, **options}}}


def web(**configuration):
    return {"capability": "web", "configuration": configuration}


@pytest.mark.parametrize(
    ("legacy", "expected"),
    [
        ({"mode": "off"}, ["native"]),
        ({"mode": "native", "search_context_size": "low"}, ["native"]),
        ({"mode": "host"}, ["native", "default"]),
        ({"mode": "host", "backend": "web-provider-one"}, ["native", "web-provider-one"]),
        (
            {"mode": "host", "backend_priority": ["web-provider-one", "default", "web-provider-one"]},
            ["native", "web-provider-one", "default"],
        ),
        ({"mode": "auto"}, ["native", "default"]),
        ({}, ["native", "default"]),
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
        "external_web_access": True,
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
        "search": {"backends": ["native"], "native": {"external_web_access": True}},
        "scrape": {"backends": ["default"]},
    }
    assert node.model_dump_json() == original


@pytest.mark.parametrize(
    ("provider", "authentication", "endpoint", "search", "scrape"),
    [
        ("openai-responses", "codex_subscription", None, True, False),
        ("grok", "grok_subscription", None, True, False),
        ("anthropic", None, None, True, True),
        ("google", None, None, True, True),
        ("openai-responses", None, None, True, False),
        ("openai-responses", None, "https://custom.test/v1", False, False),
        ("unreviewed", None, None, False, False),
    ],
)
def test_starter_web_routes(provider, authentication, endpoint, search, scrape):
    model = next(iter(API_MODEL_SUGGESTIONS.get(provider, ("unknown",))))
    configuration = starter_web_capability(f"{provider}:{model}", authentication=authentication, base_url=endpoint)[
        "configuration"
    ]
    assert configuration["search"]["backends"] == (["native", "default"] if search else ["default"])
    assert configuration["scrape"]["backends"] == (["native", "default"] if scrape else ["default"])
    assert configuration["search"].get("native") == (
        {"external_web_access": True} if authentication == "codex_subscription" else None
    )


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
