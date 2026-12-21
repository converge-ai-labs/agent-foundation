"""Fast controls express requests, not provider entitlement or performance."""

import pytest
from a13n_harness_ui.errors import CompositionError
from a13n_harness_ui.model_fast import apply_fast, describe_fast, fast_state
from a13n_harness_ui.surfaces import RunModelOverrides
from pydantic import ValidationError


@pytest.mark.parametrize(
    "route",
    [
        "grok-build:grok-4",
        "anthropic:claude-sonnet-4-6",
        "anthropic:claude-opus-5-6",
        "anthropic:claude-opus-5-6-20261221",
        "anthropic:claude-sonnet-5-6",
    ],
)
def test_unreviewed_connections_reject_override_but_preserve_defaults(route):
    assert not describe_fast(route, {}).supported
    for selected in (True, False):
        with pytest.raises(CompositionError, match="Fast controls"):
            apply_fast(route, {}, selected)
    assert apply_fast(route, {"custom": True}, None) == {"custom": True}


def test_anthropic_opus_5_5_still_supports_fast():
    route = "anthropic:claude-opus-5-5"
    assert describe_fast(route, {}).supported
    assert apply_fast(route, {}, True) == {"anthropic_speed": "fast"}


@pytest.mark.parametrize(
    "settings",
    [
        {"extra_body": {"service_tier": "priority"}},
        {"extra_headers": {"X-Gemini-Service-Tier": "priority"}},
    ],
)
def test_custom_request_conflicts_cannot_make_a_toggle_ineffective(settings):
    assert not describe_fast("openai:gpt-5", settings).supported
    assert fast_state("openai:gpt-5", settings) == "default"
    with pytest.raises(CompositionError):
        apply_fast("openai:gpt-5", settings, False)
    assert apply_fast("openai:gpt-5", settings, None) == settings


def test_fast_and_raw_tier_overrides_are_unambiguous():
    with pytest.raises(ValidationError, match="either fast or service_tier"):
        RunModelOverrides(fast=False, service_tier="priority")
    assert RunModelOverrides(fast=False).fast is False


@pytest.mark.parametrize(
    "selected,tier,state",
    [("ultrafast", "ultrafast", "ultrafast")],
)
def test_codex_ultrafast_selection_replaces_native_tier_without_changing_other_controls(selected, tier, state):
    from a13n_harness_ui.model_controls import ModelControlSelection, apply_model_controls

    route = "openai-codex:gpt-6-astra"
    settings = {"openai_service_tier": "ultrafast", "service_tier": "flex", "openai_reasoning_summary": "detailed"}
    selection = ModelControlSelection(fast=selected, thinking="high")
    assert selection.controls().fast == selected
    effective = apply_model_controls(route, settings, selection)
    assert effective == {
        "service_tier": tier,
        "openai_reasoning_summary": "detailed",
        "thinking": "high",
        "openai_reasoning_effort": "high",
    }
    assert fast_state(route, effective) == state
    assert describe_fast(route, settings).ultrafast_supported
    assert apply_fast(route, settings, None) == settings
    assert fast_state(route, settings) == "ultrafast"


@pytest.mark.parametrize("route", ["openai-responses:gpt-6.2-sol", "openai-codex:gpt-6.2-sol"])
def test_ultrafast_respects_conflicts_and_strict_override_validation(route):
    settings = {"extra_body": {"service_tier": "priority"}}
    assert not describe_fast(route, settings).ultrafast_supported
    with pytest.raises(CompositionError):
        apply_fast(route, settings, "ultrafast")
    with pytest.raises(ValidationError, match="either fast or service_tier"):
        RunModelOverrides(fast="ultrafast", service_tier="priority")
    for invalid in ("true", "on", "priority", "ultra", 1):
        with pytest.raises(ValidationError):
            RunModelOverrides.model_validate({"fast": invalid})
    assert RunModelOverrides.model_validate_json('{"fast":"ultrafast"}').fast == "ultrafast"


@pytest.mark.anyio
@pytest.mark.parametrize("selected,tier", [("ultrafast", "ultrafast"), (False, "default")])
@pytest.mark.parametrize("provider", ["openai-responses", "openai-codex"])
async def test_openai_native_request_serializes_speed(provider, selected, tier):
    import json
    from types import SimpleNamespace
    from typing import cast
    from unittest.mock import AsyncMock

    import httpx2
    from a13n_harness.models.codex import CodexRequestModel
    from a13n_harness_ui.model_controls import ModelControlSelection, apply_model_controls
    from pydantic_ai.models import ModelRequestParameters
    from pydantic_ai.models.openai import OpenAIResponsesModel
    from pydantic_ai.providers.openai import OpenAIProvider
    from pydantic_ai.providers.openai_codex import OpenAICodexCredentials
    from pydantic_ai.settings import ModelSettings

    requests = []
    response = {
        "id": "resp_fixture",
        "created_at": 1,
        "model": "gpt-6.2-sol",
        "object": "response",
        "output": [],
        "parallel_tool_calls": True,
        "tool_choice": "auto",
        "tools": [],
    }
    events = [
        {"type": "response.created", "sequence_number": 0, "response": {**response, "status": "in_progress"}},
        {"type": "response.completed", "sequence_number": 1, "response": {**response, "status": "completed"}},
    ]

    def respond(request):
        requests.append(request)
        return httpx2.Response(
            200,
            headers={"content-type": "text/event-stream"},
            content="".join(f"data: {json.dumps(event)}\n\n" for event in events).encode(),
        )

    source = SimpleNamespace(
        load=AsyncMock(
            return_value=OpenAICodexCredentials(
                account_id="fixture", access_token="fixture-access", refresh_token="fixture-refresh"
            )
        ),
        save=AsyncMock(),
    )
    settings = apply_model_controls(
        f"{provider}:gpt-6.2-sol",
        {"openai_service_tier": "ultrafast", "openai_reasoning_summary": "detailed"},
        ModelControlSelection(fast=selected, thinking="high"),
    )
    async with httpx2.AsyncClient(transport=httpx2.MockTransport(respond)) as client:
        if provider == "openai-codex":
            model = CodexRequestModel(
                "gpt-6.2-sol", credential_source=source, http_client=client, thread_id="thread-fixture"
            )
        else:
            model = OpenAIResponsesModel("gpt-6.2-sol", provider=OpenAIProvider(api_key="test", http_client=client))
        async with model.request_stream([], cast(ModelSettings, settings), ModelRequestParameters()) as stream:
            async for _ in stream:
                pass
    assert len(requests) == 1
    body = json.loads(requests[0].content)
    assert body["service_tier"] == tier
    assert body["model"] == "gpt-6.2-sol"
    assert body["reasoning"]["effort"] == "high"
    assert body["reasoning"]["summary"] == "detailed"
    if provider == "openai-codex":
        assert requests[0].headers["x-codex-routing-hint"] == f"model=gpt-6.2-sol;tier={tier}"
    else:
        assert requests[0].url.path == "/v1/responses"
    source.save.assert_not_called()
