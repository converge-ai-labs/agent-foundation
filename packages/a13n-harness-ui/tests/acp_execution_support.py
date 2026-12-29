"""Shared setup and transcript helpers for outbound ACP App tests."""

from __future__ import annotations

import sys
from pathlib import Path
from typing import Any

from a13n_harness_ui.acp_sessions import AcpOptionSelection
from a13n_harness_ui.configuration.models import AcpAgentResource

_PEER = Path(__file__).resolve().parents[2] / "a13n-harness/tests/fixtures/acp_peer.py"


def _resource(*peer_flags: str) -> AcpAgentResource:
    return AcpAgentResource(
        schema_version="1",
        kind="acp_agent",
        id="acp-fixture",
        name="Fixture",
        command=sys.executable,
        args=(str(_PEER), "http", *peer_flags),
    )


def _ui_peer_config(tmp_path: Path, *flags: str, default_options: dict[str, str | bool] | None = None) -> Path:
    config = tmp_path / "a13n-harness-ui.yaml"
    config.write_text('schema_version: "1"\ndefaults:\n  agent: acp-fixture\n', encoding="utf-8")
    resources = tmp_path / "acp_agents"
    resources.mkdir(exist_ok=True)
    resource = _resource().model_copy(
        update={
            "args": (str(_PEER), "ui", "use-http", *flags),
            "default_options": default_options or {},
        }
    )
    (resources / "fixture.yaml").write_text(resource.model_dump_json(exclude_none=True), encoding="utf-8")
    return config


def _selection(scope: str, **values: str) -> AcpOptionSelection:
    return AcpOptionSelection(scope=scope, values=values)


async def _latest_reply_text(app: Any, thread_id: str) -> str:
    transcript = await app.get_thread_transcript(thread_id=thread_id)
    turn = transcript.turns[-1]
    assert turn.output_position is not None
    entry = next(item for item in transcript.entries if item.position == turn.output_position)
    return "".join(part.text or "" for part in entry.parts if part.kind == "assistant")
