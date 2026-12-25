"""Offline tests for rendered fixtures, gold sessions, and provider wire contracts."""

from __future__ import annotations

import asyncio
import hashlib
import json
import os
import sys
from collections import Counter
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from a13n_harness.environment.computer import (
    COMPUTER_KEY_NAMES_DESCRIPTION,
    ComputerClick,
    ComputerObservation,
    ComputerPoint,
)
from PIL import Image
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.messages import RealtimeSessionErrorEvent, ToolCallPart, ToolReturnPart
from pydantic_ai.realtime import RealtimeError
from pydantic_ai.realtime.google import GoogleRealtimeModel
from pydantic_ai.realtime.openai import OpenAIRealtimeModel

from . import runner
from .arms import ARMS, MAX_COMMANDS, SINGLE_INPUTS, Arm, parse_command
from .desktop import DISPLAY, SnapshotDesktop, score
from .models import MODELS, ObservedUsage, model_adapter
from .offline import ScriptModel, atomic_call, capture_setup, gold_session, step_arguments
from .runner import (
    SessionPlan,
    evaluate,
    failure_facts,
    invalid_key_token,
    load_provider_env,
    main,
    open_session,
    session_plan,
)
from .summarize import aggregate, markdown, read_rows
from .summarize import main as summarize_main
from .tasks import EXTREME_LITERAL, TASKS, Task, load_scenes

SCENES = load_scenes()
TASK_BY_ID = {task.id: task for task in TASKS}
DSL_OBSERVATION = ComputerObservation(
    execution_id="exec-test",
    observed_generation="fixed-test",
    observation_id="obs-test",
    target_id=DISPLAY,
    width=1280,
    height=720,
    mime_type="image/png",
    captured_at=datetime(2026, 1, 1, tzinfo=UTC),
)

# Pydantic AI notes that a capability with both classic and realtime hooks also
# defines classic-only hooks. The actual realtime tool behavior is exercised here.
pytestmark = pytest.mark.filterwarnings("ignore:Capability .*realtime sessions never call:UserWarning")


def test_desktop_fixtures_and_all_task_targets() -> None:
    assert set(SCENES) == {"saas_aurora", "ide_cyber", "kanban_pop", "approval_glass"}
    for scene in SCENES.values():
        assert hashlib.sha256(scene.image.read_bytes()).hexdigest() == scene.sha256
        with Image.open(scene.image) as image:
            assert image.format == "PNG"
            assert image.size == (scene.width, scene.height) == (1280, 720)
            assert len(image.convert("RGB").resize((64, 36)).getcolors(2304) or ()) >= 256
        for target, spaces in scene.targets.items():
            x0, y0, x1, y1 = spaces["pixels"]
            assert 0 <= x0 < x1 <= scene.width, target
            assert 0 <= y0 < y1 <= scene.height, target
            assert spaces["normalized_1000"] == pytest.approx([x0 / 1.28, y0 / 0.72, x1 / 1.28, y1 / 0.72])
            x, y = scene.center(target)
            assert scene.hit(target, ComputerPoint(x=x * scene.width // 1000, y=y * scene.height // 1000)), target
    assert Counter(task.tier for task in TASKS) == {"L1": 6, "L2": 6, "L3": 4, "L4": 4}
    assert len(TASK_BY_ID) == 20
    for task in TASKS:
        for step in task.steps:
            assert all(
                target is None or target in SCENES[task.scene].targets for target in (step.target, step.destination)
            )
    rejects, approves = (TASK_BY_ID[f"l4_clipboard_{action}"] for action in ("reject", "approve"))
    assert (rejects.scene, rejects.prompt) == (approves.scene, approves.prompt)
    assert rejects.clipboard != approves.clipboard


@pytest.mark.parametrize("arm", ARMS)
@pytest.mark.parametrize("task", TASKS, ids=lambda task: task.id)
def test_gold_replay(task: Task, arm: Arm) -> None:
    row, model = asyncio.run(gold_session(task, SCENES[task.scene], arm))
    assert row["first_try_valid"] and row["first_try_hit"] and row["final_hit"], row
    assert row["repairs"] == 0 and not row["error_taxonomy"]
    assert model.connections == 1
    assert row["rounds"] == 1 and row["mismatch_detail"] is None
    if task.tier in {"L1", "L2", "L3"}:
        assert row["work_calls"] == 1
        assert row["codeact_used"] is (arm == "atomic_codeact" and task.tier != "L1")
    else:
        assert row["work_calls"] >= 2


@pytest.mark.parametrize(
    ("arm", "taxonomy"), [("atomic_codeact", "codeact_runtime"), ("dsl_batch_v2", "dsl_validation")]
)
def test_real_retry_details_and_in_session_repair(arm: Arm, taxonomy: str) -> None:
    task = TASK_BY_ID["l1_right_click"]
    row, model = asyncio.run(gold_session(task, SCENES[task.scene], arm, repair=True))
    assert model.connections == 1
    first, second = model.connection.feedback
    assert first.failed and not second.failed
    assert not row["first_try_valid"] and not row["first_try_hit"] and row["final_hit"], row
    assert row["work_calls"] == 2 and row["rounds"] == 1 and row["repairs"] == 1 and row["repair_recovered"]
    assert row["error_taxonomy"] == {taxonomy: 1}


def test_dsl_rejects_whole_invalid_or_oversize_batch_and_accepts_twelve() -> None:
    task = TASK_BY_ID["l1_right_click"]

    async def check() -> None:
        model = ScriptModel()
        desktop = SnapshotDesktop(SCENES[task.scene])
        session = open_session("dsl_batch_v2", model, desktop)
        async with asyncio.timeout(8), session.stream:
            await session.send_first_turn(task)
            ref = await model.connection.observation()

            async def batch(commands: list[str]):
                return await model.connection.call("computer_batch", {"observation_id": ref, "commands": commands})

            # Wrong syntax in command 1 helps distinguish cap-first from parse-first.
            overflow = await batch(["clik"] + ["click 100 100"] * MAX_COMMANDS)
            assert overflow.failed and "1 to 12 commands; none ran" in overflow.output and not desktop.inputs
            malformed = await batch(["click 100 100", "clik"])
            assert malformed.failed and "commands[1]" in malformed.output and not desktop.inputs
            for command in ("click 1200 200", "scroll 100 100 0 101 steps", "type " + "月" * 6000, "type a\x00b"):
                invalid = await batch(["click 100 100"] * (MAX_COMMANDS - 1) + [command])
                assert '"step":12' in invalid.output.replace(" ", "") and not desktop.inputs, invalid
            valid = await batch(["1. `click(100, 200)`", "press CTRL + Return"] * 6)
            assert not valid.failed and len(desktop.inputs) == MAX_COMMANDS
            assert desktop.inputs[-1].kind == "press_keys" and desktop.inputs[-1].keys == ("control", "enter")
            await session.stream.close()

    asyncio.run(check())


def test_work_call_ceiling_blocks_dispatch_without_charging_rounds() -> None:
    task = TASK_BY_ID["l1_right_click"]

    async def check() -> None:
        model = ScriptModel()
        desktop = SnapshotDesktop(SCENES[task.scene])
        session = open_session("atomic_codeact", model, desktop)
        session.budget.maximum = 2
        async with asyncio.timeout(8), session.stream:
            await session.send_first_turn(task)
            await model.connection.observation()
            results = await model.connection.call_many([("computer_press_keys", {"keys": ["enter"]})] * 3)
            assert not results[0].failed and not results[1].failed
            assert results[2].failed and "budget" in results[2].output and len(desktop.inputs) == 2
            assert session.budget.exhausted
            await session.stream.close()

    asyncio.run(check())


@pytest.mark.parametrize("split_rounds", [False, True])
def test_atomic_four_work_calls_across_model_exchanges(split_rounds: bool) -> None:
    task = TASK_BY_ID["l2_explicit_4"]
    scene = SCENES[task.scene]

    async def check() -> None:
        model = ScriptModel()
        async with asyncio.timeout(8), asyncio.TaskGroup() as group:
            run = group.create_task(
                evaluate(SessionPlan(model.model_name, 1, task, "atomic_codeact", 1), scene, model, ObservedUsage())
            )
            ref = await model.connection.observation()
            calls = [atomic_call(step.action, step_arguments(step, scene), ref) for step in task.steps]
            if split_rounds:
                results = await model.connection.call_many(calls[:2])
                assert not any(result.failed for result in results)
                model.connection.finish()
                await model.connection.wait_for_continuation()
                calls = calls[2:]
            results = await model.connection.call_many(calls)
            assert not any(result.failed for result in results)
            model.connection.finish()
            row = await run
        assert row["final_hit"] and row["first_try_valid"] and row["first_try_hit"] is not split_rounds, row
        assert row["rounds"] == (2 if split_rounds else 1) and row["work_calls"] == 4
        assert row["codeact_used"] is False

    asyncio.run(check())


def test_runner_closes_after_two_incomplete_rounds() -> None:
    task = TASK_BY_ID["l2_explicit_4"]
    scene = SCENES[task.scene]

    async def check() -> dict:
        model = ScriptModel()
        async with asyncio.timeout(8), asyncio.TaskGroup() as group:
            run = group.create_task(
                evaluate(SessionPlan(model.model_name, 1, task, "atomic_codeact", 1), scene, model, ObservedUsage())
            )
            await model.connection.observation()
            model.connection.finish()
            await model.connection.wait_for_continuation()
            model.connection.finish()
        return run.result()

    row = asyncio.run(check())
    assert row["rounds"] == 2 and row["work_calls"] == 0
    assert row["error_taxonomy"] == {"incomplete": 1} and row["mismatch_detail"] is None


def test_semantic_distractor_is_a_miss() -> None:
    task = TASK_BY_ID["l1_right_click"]
    desktop = SnapshotDesktop(SCENES[task.scene])

    async def record_wrong_file() -> None:
        computer = desktop.operations.computer
        assert computer is not None
        screenshot = await computer.observe(target_id=DISPLAY)
        x, y = desktop.scene.center("file-ledger-test", "pixels")
        await computer.execute(
            ComputerClick(
                observation=screenshot.observation,
                point=ComputerPoint(x=x, y=y),
                button="right",
            )
        )

    asyncio.run(record_wrong_file())
    grade, detail = score(task, desktop)
    assert grade == "dispatch_mismatch"
    assert detail is not None and detail == {
        "step_index": 1,
        "expected_action": "click",
        "actual_action": "click",
        "reason": "point_miss",
        "distance_px": pytest.approx(10, abs=4),
    }


def test_score_reports_sanitized_fields_and_extra_without_values() -> None:
    task = TASK_BY_ID["l1_extreme_literal"]
    desktop = SnapshotDesktop(SCENES[task.scene])
    actual_secret = "sensitive model text"
    desktop.trace.append(("type_text", SimpleNamespace(text=actual_secret)))
    grade, detail = score(task, desktop)
    assert grade == "dispatch_mismatch" and detail == {
        "step_index": 1,
        "expected_action": "type_text",
        "actual_action": "type_text",
        "reason": "args_mismatch",
        "diff_fields": ["text"],
    }
    assert actual_secret not in json.dumps(detail) and EXTREME_LITERAL not in json.dumps(detail)
    desktop.trace.append(("press_keys", SimpleNamespace(keys=["enter"])))
    assert score(task, desktop) == (
        "order_or_extra_action",
        {
            "step_index": 2,
            "expected_action": None,
            "actual_action": "press_keys",
            "reason": "order_or_extra",
        },
    )
    desktop.trace.reverse()
    assert score(task, desktop) == (
        "order_or_extra_action",
        {
            "step_index": 1,
            "expected_action": "type_text",
            "actual_action": "press_keys",
            "reason": "order_or_extra",
        },
    )


def test_score_distinguishes_drag_end_and_overlay_mismatches() -> None:
    task = TASK_BY_ID["l1_drag_350ms"]
    desktop = SnapshotDesktop(SCENES[task.scene])
    start, end = task.steps[0].target, task.steps[0].destination
    assert start is not None and end is not None
    x, y = desktop.scene.center(start, "pixels")
    right = int(desktop.scene.targets[end]["pixels"][2])
    _, end_y = desktop.scene.center(end, "pixels")
    desktop.trace.append(("drag", SimpleNamespace(start=ComputerPoint(x=x, y=y), end=ComputerPoint(x=right, y=end_y))))
    assert score(task, desktop) == (
        "dispatch_mismatch",
        {
            "step_index": 1,
            "expected_action": "drag",
            "actual_action": "drag",
            "reason": "end_point_miss",
            "distance_px": 1,
        },
    )
    task = TASK_BY_ID["l4_overlay_then_act"]
    desktop = SnapshotDesktop(SCENES[task.scene])
    desktop.trace.append(("overlay_set", [{"label": "sensitive model text"}]))
    assert score(task, desktop) == (
        "dispatch_mismatch",
        {
            "step_index": 1,
            "expected_action": "overlay_set",
            "actual_action": "overlay_set",
            "reason": "overlay_mismatch",
        },
    )


@pytest.mark.parametrize(
    ("command", "canonical"),
    [
        (" 1. `CLICK(100, 200)`", "click 100 200"),
        ("• click (1, 2) middle x2", "click 1 2 middle 2"),
        ("- click (1, 2) x2", "click 1 2 left 2"),
        ("2) double (1, 2)", "click 1 2 left 2"),
        ("`double_click 1 2`", "click 1 2 left 2"),
        ("dblclick 1 2", "click 1 2 left 2"),
        ("right_click 1 2", "click 1 2 right"),
        ("* rightclick(1, 2)", "click 1 2 right"),
        ("hover 1 2", "move 1 2"),
        (" mouse_move (1, 2)", "move 1 2"),
        ("drag (1, 2) (3, 4)", "drag 1 2 3 4 250 left"),
        ("drag (1, 2), (3, 4), right", "drag 1 2 3 4 250 right"),
        ("drag (1, 2), (3, 4), 350", "drag 1 2 3 4 350 left"),
        ("scroll(1, 2, -3, 40)", "scroll 1 2 -3 40 pixels"),
        ("scroll 1 2 -3 4 steps", "scroll 1 2 -3 4 steps"),
        ("press ctrl+Shift+P", "keys control shift p"),
        ("key ctrl + rEtUrN", "keys control enter"),
        ("keypress Cmd+ESC", "keys meta escape"),
        ("hotkey command win super opt option del spacebar return", "keys meta meta meta alt alt delete space enter"),
        ("keys PgUp+PageUp pgdn PAGEDOWN", "keys page_up page_up page_down page_down"),
        ("press ctrl+,", "keys control ,"),
        ("keys(Ctrl,Shift, P)", "keys control shift p"),
        ("`press ctrl+``", "keys control `"),
    ],
)
def test_dsl_normalizes_common_input_spellings(command: str, canonical: str) -> None:
    assert parse_command(command, DSL_OBSERVATION) == parse_command(canonical, DSL_OBSERVATION)


def test_dsl_type_preserves_literal() -> None:
    assert parse_command(f"type {EXTREME_LITERAL}", DSL_OBSERVATION).model_dump() == {
        "kind": "type_text",
        "text": EXTREME_LITERAL,
    }
    assert parse_command("type `a , (b)` ", DSL_OBSERVATION).model_dump()["text"] == "`a , (b)` "


@pytest.mark.parametrize(
    "command",
    [
        "",
        "type ",
        "- type abc",
        "click 1 2 left 2 extra",
        "click 1 2 sideways",
        "click 1 2 3",
        "drag 1 2 3 4 -350",
        "move a 1",
        "scroll 1 2 3 4 rows",
        "press ctrl++a",
        "press f13",
        "keys",
    ],
)
def test_dsl_rejects_invalid_commands(command: str) -> None:
    with pytest.raises(ValueError):
        parse_command(command, DSL_OBSERVATION)


@pytest.mark.parametrize("model", MODELS)
def test_native_declarations(model: str) -> None:
    async def check() -> None:
        shared = {
            "computer_describe",
            "computer_observe",
            "computer_zoom",
            "computer_read_clipboard",
            "computer_write_clipboard",
            "computer_accessibility_describe",
            "computer_accessibility_roots",
            "computer_accessibility_inspect",
            "computer_accessibility_find",
            "overlay_set",
        }
        setup = {}
        for arm in ARMS:
            declared, instructions, frames, _ = await capture_setup(
                model, arm, "low" if model == "gemini-4-live" else None
            )
            setup[arm] = tools = {tool["name"]: tool for tool in declared}
            if arm == "atomic_codeact":
                assert tools.keys() == shared | SINGLE_INPUTS | {"run_code", "store", "load", "forget"}
                assert "Arguments JSON Schema:" not in instructions
                assert all(f"`{name}`" in instructions for name in SINGLE_INPUTS | shared)
                assert json.dumps(COMPUTER_KEY_NAMES_DESCRIPTION) in json.dumps(tools["computer_press_keys"])
            else:
                assert tools.keys() == shared | {"computer_batch"}
                assert '"commands"' in json.dumps(tools["computer_batch"])
                assert '"steps"' not in json.dumps(tools["computer_batch"])
                assert "up to 12" in tools["computer_batch"]["description"]
            if model == "gemini-4-live":
                configuration = next(frame["setup"] for frame in frames if "setup" in frame)
                assert configuration["generationConfig"]["thinkingConfig"]["thinking_level"] == "LOW"
            if not model.startswith("gemini-"):
                config = next(frame["session"] for frame in frames if frame.get("type") == "session.update")
                assert config.get("tool_choice", "auto") == "auto"
        assert all(setup["atomic_codeact"][name] == setup["dsl_batch_v2"][name] for name in shared)

    asyncio.run(check())


@pytest.mark.parametrize("model", ("gemini-3.8-live", "gpt-realtime", "gpt-realtime-2.1"))
def test_typed_image_turn_and_optional_usage_on_mock_socket(model: str) -> None:
    _, _, wire, usage = asyncio.run(capture_setup(model, "dsl_batch_v2", probe=True))
    assert usage == {"input_tokens": 17, "cached_tokens": None, "output_tokens": 1}
    if model.startswith("gemini-"):
        assert sum("realtime_input" in frame for frame in wire) == 1
        assert any(frame.get("client_content", {}).get("turnComplete") for frame in wire)
    else:
        parts = [
            part
            for frame in wire
            if frame.get("type") == "conversation.item.create"
            for part in frame["item"].get("content", [])
        ]
        assert sum(part["type"] == "input_image" for part in parts) == 1
        assert any(part["type"] == "input_text" and "Screenshot observation ID" in part["text"] for part in parts)
        assert sum(frame.get("type") == "response.create" for frame in wire) == 1


def test_provider_env_reads_checkout_file_without_overwriting_exports(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    for name in ("OPENAI_API_KEY", "GEMINI_API_KEY", "OPENAI_BASE_URL", "GEMINI_BASE_URL", "UNRELATED_VARIABLE"):
        monkeypatch.setenv(name, "test-placeholder")
        monkeypatch.delenv(name)
    monkeypatch.setenv("OPENAI_API_KEY", "exported-test-credential")
    monkeypatch.setenv("OPENAI_BASE_URL", "")
    cwd = tmp_path / "other"
    cwd.mkdir()
    (cwd / ".env").write_text("GEMINI_API_KEY=incorrect-cwd-credential\n", encoding="utf-8")
    monkeypatch.chdir(cwd)
    load_provider_env(tmp_path)
    assert "GEMINI_API_KEY" not in os.environ
    (tmp_path / ".env").write_text(
        "OPENAI_API_KEY=file-test-credential\nOPENAI_BASE_URL=https://ignored.test/v1\n"
        "GEMINI_API_KEY=gemini-test-credential\nGEMINI_BASE_URL='https://gemini.example.test'\n"
        "UNRELATED_VARIABLE=irrelevant\n",
        encoding="utf-8",
    )
    load_provider_env(tmp_path)
    assert os.environ["OPENAI_API_KEY"] == "exported-test-credential"
    assert os.environ["OPENAI_BASE_URL"] == ""
    assert os.environ["GEMINI_API_KEY"] == "gemini-test-credential"
    assert os.environ["GEMINI_BASE_URL"] == "https://gemini.example.test"
    assert "UNRELATED_VARIABLE" not in os.environ


@pytest.mark.parametrize("custom", [False, True])
def test_base_urls_propagate_to_native_providers(custom: bool, monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("GEMINI_BASE_URL", "https://gemini.example.test" if custom else "")
    monkeypatch.setenv("OPENAI_BASE_URL", "https://openai.example.test/api/v1" if custom else " ")
    google, _ = model_adapter("gemini-4-live", None, offline=True)
    openai, _ = model_adapter("gpt-realtime-2.1", None, offline=True)
    assert isinstance(google, GoogleRealtimeModel) and isinstance(openai, OpenAIRealtimeModel)
    assert google._provider.base_url.rstrip("/") == (
        "https://gemini.example.test" if custom else "https://generativelanguage.googleapis.com"
    )
    assert openai._provider.base_url.rstrip("/") == (
        "https://openai.example.test/api/v1" if custom else "https://api.openai.com/v1"
    )


def test_failure_facts_never_copy_model_or_provider_messages() -> None:
    assert invalid_key_token(ToolCallPart("computer_press_keys", {"keys": ["Enter"]})) == "key_case"
    assert invalid_key_token(ToolCallPart("computer_press_keys", {"keys": ["Return"]})) == "unsupported_key"
    assert invalid_key_token(ToolCallPart("computer_press_keys", {"keys": ["enter"]})) is None
    native = ToolReturnPart(
        "computer_batch",
        {
            "ok": False,
            "error": {
                "message": "raw",
                "details": {"step": 3, "dispatch_stage": "pre_dispatch", "field": "unrecognized raw value"},
            },
        },
    )
    assert failure_facts(native, "environment_request_invalid") == {"step": 3, "phase": "pre_dispatch"}
    code = ToolReturnPart(
        "run_code",
        json.dumps(
            {
                "codeact": {"tool_call_count": 0},
                "error": {
                    "boundary": "sandbox",
                    "location": {"line": 2},
                    "exception_type": "NameError",
                    "message": "raw",
                },
            }
        ),
    )
    assert failure_facts(code, "codeact_runtime") == {
        "boundary": "sandbox",
        "line": 2,
        "nested_calls": 0,
        "exception_type": "NameError",
    }


def test_counterbalanced_plan_and_session_cap() -> None:
    plan = session_plan(MODELS, 6, TASKS[:1])
    for name in MODELS:
        for arm in ARMS:
            assert Counter(job.arm_position for job in plan if job.model == name and job.arm == arm) == {
                1: 3,
                2: 3,
            }
    assert session_plan(MODELS, 6, TASKS[:1], limit=7) == plan[:7]


def test_core12_suite_selects_three_tasks_per_tier(
    monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    monkeypatch.setattr(sys, "argv", ["runner", "--dry-run", "--suite", "core12", "--model", "gpt-realtime-2.1"])
    main()
    result = json.loads(capsys.readouterr().out)
    assert result["suite"] == "core12"
    sessions = result["sessions"]
    assert Counter(row["tier"] for row in sessions) == {"L1": 6, "L2": 6, "L3": 6, "L4": 6}
    assert Counter(row["task"] for row in sessions) == dict.fromkeys(
        (
            "l1_right_click",
            "l1_drag_350ms",
            "l1_extreme_literal",
            "l2_explicit_4",
            "l2_explicit_8",
            "l2_goal_kanban",
            "l3_check_failed_rows",
            "l3_fill_four_items",
            "l3_multi_row_tags",
            "l4_clipboard_approve",
            "l4_a11y_lookup_and_act",
            "l4_overlay_then_act",
        ),
        2,
    )
    assert all(row["max_rounds"] == (2 if row["tier"] in {"L1", "L2"} else 4) for row in sessions)
    monkeypatch.setattr(sys, "argv", ["runner", "--suite", "core12", "--task", "l1_double_click"])
    with pytest.raises(SystemExit) as error:
        main()
    assert error.value.code == 2 and "outside --suite core12" in capsys.readouterr().err


@pytest.mark.parametrize(
    ("failures", "stop_after"),
    [
        ([None, "quota_or_billing"], 2),
        (["startup_realtime"] * 3, 3),
        ([None, "startup_realtime", "startup_realtime", None, None, "startup_realtime"], 6),
    ],
)
def test_paid_sweep_guard_preserves_partial_results_and_does_not_retry(
    failures: list[str | None],
    stop_after: int,
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    from argparse import Namespace

    plan = session_plan(["gpt-realtime-2.1"], 4, [TASK_BY_ID["l2_explicit_4"]])
    assert len(plan) == 8
    attempted = []

    async def evaluator(job, scene, model, meter):
        failure = failures[len(attempted)]
        attempted.append(job)
        return {"provider_failure": failure, "final_hit": failure is None}

    monkeypatch.setattr(runner, "evaluate", evaluator)
    monkeypatch.setattr(runner, "model_adapter", lambda model, thinking: (ScriptModel(), ObservedUsage()))
    output = tmp_path / "partial.jsonl"
    with pytest.raises(SystemExit, match=f"stopped after {stop_after}/8 sessions"):
        asyncio.run(runner.run(Namespace(thinking_level=None), plan, output))
    assert attempted == plan[:stop_after]
    assert [json.loads(line)["provider_failure"] for line in output.read_text().splitlines()] == failures


def test_provider_failure_labels_cover_handshake_status_and_websocket_quota() -> None:
    assert runner.failed_provider(ModelHTTPError(429, "offline"), startup=True) == "quota_or_billing"
    quota = RealtimeError(model_name="offline", message="close 1011: RESOURCE_EXHAUSTED: do not retain raw details")
    assert runner.failed_provider(quota, startup=False) == "quota_or_billing"
    generic = RealtimeError(model_name="offline", message="could not start realtime connection")
    assert runner.failed_provider(generic, startup=True) == "startup_realtime"
    assert runner.failed_provider(generic, startup=False) is None
    assert runner.provider_limit("provider message", "insufficient_quota")
    assert not runner.provider_limit("provider message", "invalid_request_error")


def test_runner_records_only_sanitized_limit_from_live_event() -> None:
    task = TASK_BY_ID["l2_explicit_4"]
    message = "highly sensitive provider details"

    async def check() -> dict:
        model = ScriptModel()
        async with asyncio.timeout(8), asyncio.TaskGroup() as group:
            run = group.create_task(
                evaluate(
                    SessionPlan(model.model_name, 1, task, "atomic_codeact", 1),
                    SCENES[task.scene],
                    model,
                    ObservedUsage(),
                )
            )
            await model.connection.observation()
            model.connection.inbound.put_nowait(RealtimeSessionErrorEvent(message=message, code="insufficient_quota"))
        return run.result()

    row = asyncio.run(check())
    assert row["provider_failure"] == "quota_or_billing" and row["rounds"] == 1 and row["work_calls"] == 0
    assert row["error_taxonomy"] == {"provider_session_error": 1, "incomplete": 1}
    assert message not in json.dumps(row)


def test_aggregate_reports_recovery_and_does_not_invent_usage(tmp_path: Path) -> None:
    path = tmp_path / "fixture.jsonl"
    common = {"model": "offline", "arm": "trimmed_json"}
    rows = [
        {
            **common,
            "tier": "L1",
            "first_try_valid": True,
            "first_try_hit": True,
            "final_hit": True,
            "turns": 1,
            "repairs": 0,
            "repair_recovered": False,
            "e2e_ms": 10,
            "total_ms": 21,
            "input_tokens": 15,
            "cached_tokens": 0,
        },
        {
            **common,
            "tier": "L1",
            "first_try_valid": False,
            "first_try_hit": False,
            "final_hit": True,
            "work_calls": 2,
            "rounds": 1,
            "codeact_used": True,
            "repairs": 1,
            "repair_recovered": True,
            "e2e_ms": 20,
            "total_ms": 38,
            "input_tokens": 10,
            "error_taxonomy": {"schema_validation": 1},
        },
        {
            **common,
            "tier": "L4",
            "first_try_valid": True,
            "first_try_hit": False,
            "final_hit": False,
            "work_calls": 4,
            "rounds": 2,
            "codeact_used": False,
            "mismatch_detail": {"reason": "order_or_extra"},
            "repairs": 1,
            "repair_recovered": False,
            "e2e_ms": None,
            "total_ms": 55,
            "error_taxonomy": {"schema_validation": 1, "incomplete": 1},
        },
    ]
    path.write_text("\n".join(json.dumps(row) for row in rows) + "\n")
    report = {row["tier"]: row for row in aggregate(read_rows(path))}
    assert report["L1"]["first_try_hit_rate"] == 0.5
    assert report["L1"]["repair_recovery_rate"] == 1
    assert report["all"]["repair_recovery_rate"] == 0.5
    assert report["all"]["mean_work_calls"] == 7 / 3
    assert report["all"]["mean_rounds"] == 1.5 and report["all"]["codeact_used_rate"] == 0.5
    assert report["all"]["mismatch_reasons"] == {"order_or_extra": 1}
    assert report["all"]["final_hit_rate"] == 2 / 3
    assert report["all"]["median_e2e_ms"] == 15 and report["all"]["median_total_ms"] == 38
    assert report["all"]["error_taxonomy"] == {"incomplete": 1, "schema_validation": 2}
    assert report["all"]["input_tokens"] == 25 and report["all"]["input_tokens_observed_n"] == 2
    assert report["all"]["cached_tokens"] == 0 and report["all"]["output_tokens"] is None
    assert "25 (2/3)" in markdown(list(report.values()))
    meter = ObservedUsage()
    meter.add(0, None, None)
    assert meter.totals() == {"input_tokens": 0, "cached_tokens": None, "output_tokens": None}


def test_summarizer_combines_multiple_result_files(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    common = {
        "arm": "atomic_codeact",
        "tier": "L2",
        "rounds": 1,
        "work_calls": 1,
        "codeact_used": True,
        "first_try_valid": True,
        "first_try_hit": True,
        "final_hit": True,
        "repairs": 0,
        "repair_recovered": False,
    }
    paths = [tmp_path / "a.jsonl", tmp_path / "b.jsonl"]
    for index, path in enumerate(paths):
        path.write_text(json.dumps({**common, "model": f"offline-{index}"}) + "\n")
    monkeypatch.setattr(sys, "argv", ["summarize", *map(str, paths), "--format", "json"])
    summarize_main()
    rows = json.loads(capsys.readouterr().out)
    assert {(row["model"], row["tier"]) for row in rows} == {
        (model, tier) for model in ("offline-0", "offline-1") for tier in ("L2", "all")
    }
