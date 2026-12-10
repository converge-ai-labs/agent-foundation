"""Size and redaction boundaries for public ACP tool values."""

import json

from a13n_harness_ui.public_tool_values import public_tool_value


def test_public_tool_value_redacts_camel_case_and_compact_mcp_credentials():
    private = dict.fromkeys(
        ("accessToken", "clientSecret", "apiKey", "APIKey", "privateKey", "refreshToken", "authorization", "apikey"),
        "test-secret-value",
    )
    value = {"content": [{"text": json.dumps({**private, "credentialConfigured": True, "userId": "user-test"})}]}
    projected = json.loads(public_tool_value(value)["content"][0]["text"])
    assert projected == {**dict.fromkeys(private, "[REDACTED]"), "credentialConfigured": True, "userId": "user-test"}
