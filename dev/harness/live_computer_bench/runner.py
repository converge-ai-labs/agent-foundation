"""Plan or run the Live Computer Use format benchmark (dry-run by default)."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from collections import Counter
from collections.abc import Sequence
from dataclasses import dataclass, field
from pathlib import Path
from time import perf_counter
from typing import Any

from a13n_harness import HarnessEvent, HarnessRunResultEvent, LiveDesktopConfig, RunBindings
from a13n_harness.context import AgentContext
from a13n_harness.live import HarnessLiveStream
from a13n_harness.tools._output import _NESTED_TOOL_EXECUTION
from dotenv import dotenv_values
from pydantic_ai import BinaryImage, ModelRetry, RunContext, ToolReturn
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.exceptions import ModelHTTPError
from pydantic_ai.messages import (
    FunctionToolResultEvent,
    RealtimeSessionErrorEvent,
    RealtimeTurnCompleteEvent,
    ToolCallPart,
    ToolReturnPart,
)
from pydantic_ai.realtime import RealtimeError, RealtimeModel
from pydantic_ai.tools import ToolDefinition
from pydantic_ai.usage import UsageLimits

from .arms import ARMS, KEY_NAMES, MAX_COMMANDS, Arm, ArmSession
from .desktop import DISPLAY, MOUNT, SnapshotDesktop, score
from .models import DEFAULT_MODELS, MODELS, ObservedUsage, key_env, model_adapter
from .tasks import SUITES, TASKS, Scene, Task, load_scenes

REPOSITORY_ROOT = Path(__file__).resolve().parents[3]
DEFAULT_OUTPUT = REPOSITORY_ROOT / "var" / "live-computer-bench"
PROVIDER_ENV = ("GEMINI_API_KEY", "GEMINI_BASE_URL", "OPENAI_API_KEY", "OPENAI_BASE_URL")
MAX_WORK_CALLS = 16
MAX_STARTUP_FAILURES = 3
QUOTA_OR_BILLING = "quota_or_billing"
STARTUP_REALTIME = "startup_realtime"
PROVIDER_LIMIT_CODES = {
    "402",
    "429",
    "insufficient_quota",
    "resource_exhausted",
    "billing_hard_limit_reached",
    "billing_not_active",
    "rate_limit_exceeded",
}
PROVIDER_LIMIT_PHRASES = (
    "quota exceeded",
    "exceeded your current quota",
    "quota exhausted",
    "quota limit",
    "insufficient_quota",
    "resource_exhausted",
    "resource has been exhausted",
    "rate limit exceeded",
    "billing limit",
    "billing hard limit",
    "billing_hard_limit",
    "billing is not active",
    "payment required",
    "http 429",
    "http 402",
)
ARM_ORDERS = (ARMS, ARMS[::-1])
SUPPORT_TOOLS = {
    "computer_observe",
    "computer_zoom",
    "computer_describe",
    "computer_accessibility_describe",
    "computer_accessibility_inspect",
}


@dataclass(frozen=True)
class SessionPlan:
    model: str
    repeat: int
    task: Task
    arm: Arm
    arm_position: int


def session_plan(
    models: Sequence[str], repeats: int, tasks: Sequence[Task], limit: int | None = None
) -> list[SessionPlan]:
    plan = []
    for repeat in range(repeats):
        for index, task in enumerate(tasks):
            for model in models:
                order = ARM_ORDERS[(index + repeat + MODELS.index(model)) % len(ARM_ORDERS)]
                plan.extend(SessionPlan(model, repeat + 1, task, arm, pos) for pos, arm in enumerate(order, 1))
    return plan[:limit] if limit is not None else plan


@dataclass
class SweepGuard:
    """Stop before the next paid connection; do not let a healthy arm mask a crashing one."""

    startup_streaks: Counter[tuple[str, Arm | None]] = field(default_factory=Counter)

    def record(self, job: SessionPlan, failure: str | None) -> str | None:
        if failure == QUOTA_OR_BILLING:
            return "provider quota, rate limit, or billing refusal"
        whole_model = (job.model, None)
        same_arm = (job.model, job.arm)
        if failure == STARTUP_REALTIME:
            for key in (whole_model, same_arm):
                self.startup_streaks[key] += 1
            if self.startup_streaks[whole_model] >= MAX_STARTUP_FAILURES:
                return f"{MAX_STARTUP_FAILURES} consecutive startup realtime errors"
            if self.startup_streaks[same_arm] >= MAX_STARTUP_FAILURES:
                return f"{MAX_STARTUP_FAILURES} consecutive startup realtime errors in {job.arm}"
        else:
            self.startup_streaks[whole_model] = self.startup_streaks[same_arm] = 0
        return None


def provider_limit(message: str, *codes: str | None) -> bool:
    """Classify a refusal without retaining the provider's message, code, or headers."""
    return any(code and code.casefold() in PROVIDER_LIMIT_CODES for code in codes) or any(
        phrase in message.casefold() for phrase in PROVIDER_LIMIT_PHRASES
    )


def failed_provider(error: BaseException, *, startup: bool) -> str | None:
    if isinstance(error, BaseExceptionGroup):
        failures = {failed_provider(cause, startup=startup) for cause in error.exceptions}
        return next((failure for failure in (QUOTA_OR_BILLING, STARTUP_REALTIME) if failure in failures), None)
    if isinstance(error, ModelHTTPError) and error.status_code in {402, 429}:
        return QUOTA_OR_BILLING
    if isinstance(error, RealtimeError | ModelHTTPError) and provider_limit(str(error)):
        return QUOTA_OR_BILLING
    if error.__cause__ is not None and (cause := failed_provider(error.__cause__, startup=startup)) is not None:
        return cause
    return STARTUP_REALTIME if startup and isinstance(error, RealtimeError) else None


@dataclass
class TurnBudget(AbstractCapability[AgentContext]):
    """Admit top-level work calls, including rejected arguments, before dispatch."""

    maximum: int = MAX_WORK_CALLS
    attempts: list[str] = field(default_factory=list)
    input_facts: dict[str, str] = field(default_factory=dict)
    exhausted: bool = False
    codeact_used: bool = False

    async def before_tool_validate(
        self, ctx: RunContext[AgentContext], *, call: ToolCallPart, tool_def: ToolDefinition, args: Any
    ) -> Any:
        name = call.tool_name
        if _NESTED_TOOL_EXECUTION.get():
            return args
        if name == "run_code":
            self.codeact_used = True
        if name in SUPPORT_TOOLS:
            return args
        if call.tool_call_id not in self.attempts:
            if len(self.attempts) >= self.maximum:
                self.exhausted = True
                raise ModelRetry("The benchmark's work-attempt budget is exhausted. Do not issue further tool calls.")
            self.attempts.append(call.tool_call_id)
            if name == "computer_press_keys" and (problem := invalid_key_token(call)):
                self.input_facts[call.tool_call_id] = problem
        return args


@dataclass
class OpenSession:
    stream: HarnessLiveStream
    tools: ArmSession
    desktop: SnapshotDesktop
    budget: TurnBudget

    async def send_first_turn(self, task: Task) -> None:
        assert self.tools.computer is not None
        reference = await self.tools.computer.computer_observe(alias=MOUNT, target_id=DISPLAY)
        if not isinstance(reference, ToolReturn):
            raise RuntimeError(f"Fixture observation failed: {reference}")
        observation_id = reference.return_value["observation_id"]
        prompt = f"Screenshot observation ID: {observation_id}.\n\n{task.prompt}"
        await self.stream.send([BinaryImage(data=self.desktop.png, media_type="image/png"), prompt], respond=True)


def open_session(arm: Arm, model: RealtimeModel, desktop: SnapshotDesktop) -> OpenSession:
    tools = ArmSession(arm)
    budget = TurnBudget()
    stream = tools.executable(extra=(budget,)).live(
        model=model,
        environments={MOUNT: desktop.mount()},
        default_environment=MOUNT,
        desktop=LiveDesktopConfig("control", MOUNT, DISPLAY),
        bindings=RunBindings.embedded(producer_observer=desktop.observe_event),
        usage_limits=UsageLimits(request_limit=24),
        retain_images_max=1,
    )
    return OpenSession(stream, tools, desktop, budget)


def return_content(part: ToolReturnPart) -> Any:
    content = part.content
    if isinstance(content, str):
        try:
            parsed = json.loads(content)
        except ValueError:
            parsed = content
        content = parsed
    return content


def outcome(part: ToolReturnPart) -> str | None:
    content = return_content(part)
    if isinstance(content, dict):
        if isinstance(content.get("codeact"), dict) and content["codeact"].get("status") == "failed":
            return "codeact_runtime"
        if content.get("ok") is False:
            if code := content.get("code"):
                return str(code)
            if isinstance(error := content.get("error"), dict) and (code := error.get("code")):
                return str(code)
            return "computer_execution"
    if part.outcome == "retried":
        error = content.get("error", content) if isinstance(content, dict) else content
        if "commands[" in str(error):
            return "dsl_validation"
        return "schema_validation" if isinstance(error, list) else "tool_retry"
    if part.outcome not in ("success", None):
        return str(part.outcome)
    return None


def invalid_key_token(call: ToolCallPart) -> str | None:
    """Classify case errors separately from unsupported aliases without retaining key labels."""
    keys = call.args_as_dict().get("keys")
    for key in keys if isinstance(keys, list) else ():
        if isinstance(key, str) and key not in KEY_NAMES:
            return "key_case" if key.lower() in KEY_NAMES else "unsupported_key"
    return None


def failure_facts(part: ToolReturnPart, category: str) -> dict[str, str | int]:
    """Record fixed labels and bounded positions, never raw arguments or messages."""
    facts: dict[str, str | int] = {}
    content = return_content(part)
    if not isinstance(content, dict):
        return facts
    if isinstance(failure := content.get("failure"), dict):
        content = failure
    error = content.get("error")
    if not isinstance(error, dict):
        return facts
    if category == "codeact_runtime":
        if error.get("boundary") in ("sandbox", "host_call", "runner", "catalog"):
            facts["boundary"] = error["boundary"]
        if error.get("exception_type") in (
            "AssertionError",
            "AttributeError",
            "KeyError",
            "NameError",
            "SyntaxError",
            "TypeError",
            "ValueError",
            "ZeroDivisionError",
        ):
            facts["exception_type"] = error["exception_type"]
        if isinstance(location := error.get("location"), dict) and type(line := location.get("line")) is int:
            facts["line"] = line
        if isinstance(runner := content.get("codeact"), dict) and type(count := runner.get("tool_call_count")) is int:
            facts["nested_calls"] = count
    elif isinstance(details := error.get("details"), dict):
        if details.get("field") in ("point", "start", "end", "delta_x", "delta_y", "observation_id", "text", "keys"):
            facts["field"] = details["field"]
        if type(step := details.get("step")) is int and 1 <= step <= MAX_COMMANDS:
            facts["step"] = step
        if details.get("dispatch_stage") == "pre_dispatch":
            facts["phase"] = "pre_dispatch"
    return facts


async def discard_audio(stream: HarnessLiveStream) -> None:
    async for _ in stream.stream_audio():
        pass


async def evaluate(
    plan: SessionPlan, scene: Scene, model: RealtimeModel, meter: ObservedUsage, *, timeout: float = 75
) -> dict[str, Any]:
    desktop = SnapshotDesktop(scene, plan.task.clipboard)
    session = open_session(plan.arm, model, desktop)
    t0 = perf_counter()
    started = None
    finished = None
    rounds = 0
    settled_exchange = False
    provider_failure = None
    statuses: dict[str, str | None] = {}
    errors: Counter[str] = Counter()
    diagnostics: list[dict[str, str | int]] = []
    first_try_hit = False
    repair_pending = False
    repairs = 0
    try:
        async with asyncio.timeout(timeout), session.stream as live:
            audio = asyncio.create_task(discard_audio(live))
            try:
                started = perf_counter()
                await session.send_first_turn(plan.task)
                rounds = 1
                async for item in live:
                    if isinstance(item, HarnessRunResultEvent):
                        if item.result.status == "failed":
                            errors[item.result.failure.code if item.result.failure else "run_failed"] += 1
                        break
                    if not isinstance(item, HarnessEvent):
                        continue
                    event = item.event
                    if isinstance(event, FunctionToolResultEvent):
                        problem = outcome(event.part)
                        if event.tool_call_id in session.budget.attempts:
                            if repair_pending:
                                repairs += 1
                            repair_pending = problem is not None
                            statuses[event.tool_call_id] = problem
                        if problem is not None:
                            errors[problem] += 1
                            facts = failure_facts(event.part, problem)
                            if input_issue := session.budget.input_facts.get(event.tool_call_id):
                                facts["input_issue"] = input_issue
                            if facts:
                                diagnostics.append({"category": problem, **facts})
                    if isinstance(event, RealtimeSessionErrorEvent):
                        errors["provider_session_error"] += 1
                        if provider_limit(event.message, event.code, event.type):
                            provider_failure = QUOTA_OR_BILLING
                            await live.close()
                            break
                    if isinstance(event, RealtimeTurnCompleteEvent):
                        settled_exchange = True
                        # The realtime session closes the exchange after pending tool calls,
                        # tool-result responses, and the final model response have settled.
                        grade, _ = score(plan.task, desktop)
                        if grade == "hit" and not errors and rounds == 1:
                            first_try_hit = True
                        if (
                            grade != "incomplete"
                            or session.budget.exhausted
                            or len(session.budget.attempts) >= session.budget.maximum
                            or rounds >= plan.task.max_rounds
                        ):
                            finished = perf_counter()
                            await live.close()
                        else:
                            await live.send(
                                "The requested sequence is incomplete. Continue using the tools from where you stopped; do not repeat any completed action.",
                                respond=True,
                            )
                            rounds += 1
            finally:
                audio.cancel()
                await asyncio.gather(audio, return_exceptions=True)
    except TimeoutError:
        errors["session_timeout"] += 1
        if started is None:
            provider_failure = STARTUP_REALTIME
    except Exception as error:
        # Result rows do not include raw provider messages, headers or model output.
        errors[type(error).__name__] += 1
        provider_failure = provider_failure or failed_provider(
            error, startup=not settled_exchange and not session.budget.attempts
        )
        if provider_failure is None and started is None:
            provider_failure = STARTUP_REALTIME
    end = perf_counter()
    grade, mismatch_detail = score(plan.task, desktop)
    if grade != "hit":
        errors[grade] += 1
    if session.budget.exhausted:
        errors["work_call_budget"] += 1
    first_attempt = session.budget.attempts[0] if session.budget.attempts else None
    return {
        "model": plan.model,
        "arm": plan.arm,
        "tier": plan.task.tier,
        "task": plan.task.id,
        "scene_sha256": scene.sha256,
        "repeat": plan.repeat,
        "arm_position": plan.arm_position,
        "first_try_valid": first_attempt in statuses and statuses[first_attempt] is None,
        "first_try_hit": first_try_hit,
        "final_hit": grade == "hit",
        "work_calls": len(session.budget.attempts),
        "rounds": rounds,
        "codeact_used": session.budget.codeact_used,
        "mismatch_detail": mismatch_detail,
        "provider_failure": provider_failure,
        "repairs": repairs,
        "repair_recovered": repairs > 0 and grade == "hit",
        "error_taxonomy": dict(errors),
        "failure_facts": diagnostics,
        "e2e_ms": None if started is None else round(((finished or end) - started) * 1000, 3),
        "total_ms": round((end - t0) * 1000, 3),
        **meter.totals(),
    }


def output_path(parser: argparse.ArgumentParser, value: Path) -> Path:
    if value.parent == Path("."):
        value = DEFAULT_OUTPUT / value
    resolved = value.resolve()
    if not resolved.is_relative_to(DEFAULT_OUTPUT.resolve()) or resolved.suffix != ".jsonl" or resolved.exists():
        parser.error(f"--output must be a new .jsonl under {DEFAULT_OUTPUT} (a bare filename is placed there)")
    return resolved


async def run(args: argparse.Namespace, plan: list[SessionPlan], destination: Path | None) -> None:
    if destination is None:
        from .offline import capture_declarations

        declarations = [
            await capture_declarations(model, arm, args.thinking_level)
            for model in dict.fromkeys(args.model or DEFAULT_MODELS)
            for arm in ARMS
        ]
        print(
            json.dumps(
                {
                    "mode": "dry-run",
                    "suite": args.suite,
                    "tool_declarations": declarations,
                    "sessions": [
                        {
                            "model": job.model,
                            "repeat": job.repeat,
                            "task": job.task.id,
                            "tier": job.task.tier,
                            "arm": job.arm,
                            "arm_position": job.arm_position,
                            "max_rounds": job.task.max_rounds,
                            "max_work_calls": MAX_WORK_CALLS,
                        }
                        for job in plan
                    ],
                },
                indent=2,
            )
        )
        return
    scenes = load_scenes()
    guard = SweepGuard()
    destination.parent.mkdir(parents=True, exist_ok=True)
    with destination.open("x", encoding="utf-8") as output:
        for index, job in enumerate(plan, 1):
            model, meter = model_adapter(job.model, args.thinking_level)
            row = await evaluate(job, scenes[job.task.scene], model, meter)
            row["thinking_level"] = args.thinking_level if job.model == "gemini-4-live" else None
            output.write(json.dumps(row, ensure_ascii=False) + "\n")
            output.flush()
            print(
                f"{index}/{len(plan)} {job.model} {job.arm} {job.task.id}: {'hit' if row['final_hit'] else 'miss'}",
                flush=True,
            )
            if reason := guard.record(job, row["provider_failure"]):
                raise SystemExit(f"Paid sweep stopped after {index}/{len(plan)} sessions: {job.model}: {reason}.")


def load_provider_env(root: Path) -> None:
    """Read only benchmark provider settings; keep exported values, even empty ones."""
    values = dotenv_values(root / ".env", interpolate=False)
    for name in PROVIDER_ENV:
        if (value := values.get(name)) is not None:
            os.environ.setdefault(name, value)


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--live", action="store_true", help="Authorize paid provider sessions")
    mode.add_argument("--dry-run", action="store_true", help="Print offline plan and wire declaration sizes (default)")
    parser.add_argument("--model", action="append", choices=MODELS, help="Repeat to select multiple models")
    parser.add_argument("--thinking-level", choices=("minimal", "low", "medium", "high"), help="Gemini 4 Live only")
    parser.add_argument("--suite", choices=SUITES, default="full20", help="Task suite (default: full20)")
    parser.add_argument("--task", action="append", choices=[task.id for task in TASKS])
    parser.add_argument("--repeats", type=int, default=1)
    parser.add_argument("--max-sessions", type=int, help="Hard cap across all selected tasks, arms and models")
    parser.add_argument("--output", type=Path, help="New .jsonl filename under var/live-computer-bench/")
    args = parser.parse_args()
    models = tuple(dict.fromkeys(args.model or DEFAULT_MODELS))
    if args.repeats < 1 or (args.max_sessions is not None and args.max_sessions < 1):
        parser.error("Repeat and session counts must be positive")
    if args.thinking_level is not None and "gemini-4-live" not in models:
        parser.error("--thinking-level requires gemini-4-live")
    destination = None
    if args.live:
        if args.max_sessions is None or args.output is None:
            parser.error("--live requires explicit --max-sessions and --output")
        destination = output_path(parser, args.output)
    elif args.output is not None:
        parser.error("--output is only used with --live")
    suite = SUITES[args.suite]
    if args.task and (outside := set(args.task) - {task.id for task in suite}):
        parser.error(f"Tasks outside --suite {args.suite}: {', '.join(sorted(outside))}")
    selected = [task for task in suite if args.task is None or task.id in args.task]
    plan = session_plan(models, args.repeats, selected, args.max_sessions)
    if destination is not None:
        load_provider_env(REPOSITORY_ROOT)
        missing = sorted({key_env(job.model) for job in plan if not os.getenv(key_env(job.model))})
        if missing:
            parser.error(
                f"Set provider credentials in the environment or checkout .env before --live: {', '.join(missing)}"
            )
    asyncio.run(run(args, plan, destination))


if __name__ == "__main__":
    main()
