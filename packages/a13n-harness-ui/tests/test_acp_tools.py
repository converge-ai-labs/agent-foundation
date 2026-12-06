"""Size and redaction boundaries for public ACP tool values."""

import json

import pytest
from a13n_harness_ui.acp_tools import json_preview, json_size
from a13n_harness_ui.public_tool_values import public_tool_value


@pytest.mark.parametrize("limit", [8 * 1024, 32 * 1024])
@pytest.mark.parametrize("text", ["x", '雪\x00\n"\\'])
def test_json_preview_fills_byte_budget_without_splitting_text(limit, text):
    value = text * limit
    preview, clipped = json_preview(value, limit=limit)
    assert clipped and isinstance(preview, str) and value.startswith(preview)
    assert json_size(preview) <= limit < json_size(value[: len(preview) + 1])
    if text == "x":
        assert len(preview) == limit - 2
    assert json_preview(preview, limit=limit) == (preview, False)


def test_public_tool_value_redacts_camel_case_and_compact_mcp_credentials():
    private = dict.fromkeys(
        ("accessToken", "clientSecret", "apiKey", "APIKey", "privateKey", "refreshToken", "authorization", "apikey"),
        "test-secret-value",
    )
    value = {"content": [{"text": json.dumps({**private, "credentialConfigured": True, "userId": "user-test"})}]}
    projected = json.loads(public_tool_value(value)["content"][0]["text"])
    assert projected == {**dict.fromkeys(private, "[REDACTED]"), "credentialConfigured": True, "userId": "user-test"}
