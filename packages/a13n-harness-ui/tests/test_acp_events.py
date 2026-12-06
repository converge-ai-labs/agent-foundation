"""ACP citation projection and wire routing."""

from types import SimpleNamespace
from typing import cast
from unittest.mock import AsyncMock

import pytest
from a13n_harness_ui.acp_events import citation_data
from a13n_harness_ui.acp_server import AcpAgent, _Turn
from a13n_harness_ui.acp_tools import json_size
from a13n_harness_ui.app import HarnessUiApp
from acp import Client
from acp.schema import AgentMessageChunk

from .acp_test_support import PROFILE

_URL = "https://example.test/search?q=agent%20protocol#schema"
_WEB_CITATION = {"sources": [{"kind": "web", "url": _URL}]}


def test_citation_budget_keeps_a_fitting_prefix_and_preserves_url():
    large = {"sources": [{"kind": "document", "document_id": "文" * 2000}] * 2}
    raw = [_WEB_CITATION, large, {"sources": [{"kind": "document", "document_id": "字" * 2000}]}]
    data = citation_data({"message_id": "message-test", "citations": raw, "replace": True})
    assert data is not None and data["replace"] is True
    items = data["citations"]
    assert len(items) == 2 and items[0]["sources"][0]["url"] == _URL
    assert json_size(items) <= 16 * 1024 < json_size(raw)


def test_citation_replacement_clears_only_for_genuinely_empty_list():
    too_large = {"sources": [{"kind": "document", "document_id": "文" * 2000}] * 3}
    payload = {"message_id": "message-test", "replace": True}
    assert citation_data({**payload, "citations": [too_large, _WEB_CITATION]}) is None
    assert citation_data({**payload, "citations": [{"invalid": True}]}) is None
    assert citation_data(payload) is None
    assert citation_data({**payload, "citations": []}) == {
        "messageId": "message-test",
        "citations": [],
        "replace": True,
    }


@pytest.mark.anyio
async def test_citation_patch_uses_only_the_native_message_chunk():
    update, notify = AsyncMock(), AsyncMock()
    agent = AcpAgent(cast(HarnessUiApp, SimpleNamespace()))
    agent.on_connect(cast(Client, SimpleNamespace(session_update=update, ext_notification=notify)))
    await agent.initialize(1, client_capabilities={"_meta": {PROFILE: {"events": True}}})
    await agent._custom_update(
        "session-test",
        _Turn(turn_id="turn-test"),
        {
            "type": "CUSTOM",
            "name": "a13n.text_citations",
            "value": {"event": {"message_id": "message-test", "citations": [_WEB_CITATION]}},
        },
    )

    assert update.await_count == 1
    assert update.await_args is not None
    session_id, chunk = update.await_args.args
    assert session_id == "session-test" and isinstance(chunk, AgentMessageChunk)
    wire = chunk.model_dump(mode="json", by_alias=True)
    assert wire["messageId"] == "message-test" and wire["content"]["text"] == ""
    assert wire["_meta"][PROFILE]["citations"][0]["sources"][0]["url"] == _URL
    notify.assert_not_awaited()
