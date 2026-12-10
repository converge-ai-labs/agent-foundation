"""Workspace-relative tool labels never rewrite execution payloads or source text."""

from __future__ import annotations

import json
from pathlib import Path

import pytest
from a13n_harness_ui.cli import CliRequest
from a13n_harness_ui.interactive.rendering import Status, StreamRenderer
from a13n_harness_ui.interactive.shell import CliShell
from prompt_toolkit.application import create_app_session
from prompt_toolkit.input import create_pipe_input
from prompt_toolkit.output import DummyOutput


def test_interleaved_child_paths_keep_invocation_base_and_run_identity(tmp_path: Path) -> None:
    renderer = StreamRenderer(Status(directory=tmp_path, mode="detailed"))
    paths = {"root": tmp_path / "file.py", "child": tmp_path.parent / "other" / "file.py"}
    try:
        for run, path in paths.items():
            for kind, payload in (
                ("START", {"toolCallName": "view"}),
                ("ARGS", {"delta": json.dumps({"file_path": str(path)})}),
                ("END", {}),
            ):
                renderer.ingest(
                    f"TOOL_CALL_{kind}", {"toolCallId": "same", **payload}, run_id=run, child=run == "child"
                )
        for run in reversed(paths):
            renderer.ingest(
                "TOOL_CALL_RESULT", {"toolCallId": "same", "content": "done"}, run_id=run, child=run == "child"
            )
        root, child = renderer.transcript.blocks.values()
        assert root.preview == "Read file.py"
        assert "done" not in (root.preview or "") and "done" in root.source
        assert str(tmp_path) not in (root.preview or "")
        assert child.preview == f"Read {paths['child']} · child"
        assert "done" not in (child.preview or "") and "done" in child.source
    finally:
        renderer.transcript.close()


def test_shell_passes_explicit_directory_and_rendering_does_not_follow_chdir(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    elsewhere = tmp_path / "elsewhere"
    elsewhere.mkdir()
    with create_pipe_input() as pipe, create_app_session(input=pipe, output=DummyOutput()):
        shell = CliShell(CliRequest(), directory=tmp_path, status=Status())
        try:
            monkeypatch.chdir(elsewhere)
            assert shell.status.directory == tmp_path
            shell.renderer.ingest(
                "CUSTOM",
                {
                    "name": "a13n.filesystem.edit_applied",
                    "value": {"event": {"file_path": str(tmp_path / "file.py"), "before": "old\n", "after": "new\n"}},
                },
            )
            block = next(iter(shell.renderer.transcript.blocks.values()))
            assert block.source.startswith("Edit · file.py · +1 -1\n")
        finally:
            shell.renderer.transcript.close()
