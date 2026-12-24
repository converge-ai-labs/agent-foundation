"""Measure catalog index build, per-call matching, and time to the first model request.

Run: uv run --locked python dev/harness/benchmark_skill_triggers.py
The linear baseline mirrors the old matcher and adds its equivalent group membership check.
Each catalog assigns one rule of each kind to every skill. Both matchers use the same mount routing,
patterns, commands, and a one-hit query near the end of the catalog. No provider calls are made.
"""

from __future__ import annotations

import argparse
import asyncio
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from functools import partial
from pathlib import PurePosixPath
from statistics import median
from tempfile import TemporaryDirectory
from time import perf_counter
from typing import Literal

from a13n_harness import AgentSpec, HarnessBuilder, RunBindings
from a13n_harness.capabilities import (
    FilePathTrigger,
    ShellCommandTrigger,
    SkillCatalogExposure,
    SkillManager,
    SkillsCapability,
    SkillsPolicy,
    SkillTrigger,
    ToolGroupTrigger,
    ToolTrigger,
)
from a13n_harness.capabilities._skill_matching import (
    _file_paths,
    _resolved_file_path,
    _shell_calls,
    _SkillTriggerIndex,
)
from a13n_harness.capabilities.skills import BoundSkillCatalog, ManifestSkillSource, SkillCatalogItem
from a13n_harness.environment import EnvironmentMount
from a13n_harness.environment.advanced import BoundEnvironment, EnvironmentRuntime, create_environment_runtime
from a13n_harness.environment.execution import EnvironmentConnector
from a13n_harness.providers.environment.direct_local.provider import DIRECT_LOCAL
from pydantic_ai.models.function import FunctionModel


@dataclass(frozen=True)
class ReadySource:
    connector: EnvironmentConnector

    @property
    def provider_key(self):
        return self.connector.provider_key

    @property
    def environment_id(self):
        return self.connector.environment_id

    @property
    def descriptor(self):
        return self.connector.descriptor

    @property
    def state(self):
        return self.connector.state

    async def ensure_ready(self) -> EnvironmentConnector:
        return self.connector


def rules_for(count: int) -> dict[str, tuple[SkillTrigger, ...]]:
    return {
        f"skill-{i:04}": (
            ToolTrigger(tool_id=f"tool/actions/action{i}"),
            ToolTrigger(tool_id=f"mcp/source{i}/*"),
            ToolGroupTrigger(group=f"group{i}"),
            ShellCommandTrigger.command(f"cli{i} publish"),
            FilePathTrigger(path=f"area{i}/**"),
        )
        for i in range(count)
    }


def linear_match(
    rules: Mapping[str, tuple[SkillTrigger, ...]],
    environment: BoundEnvironment,
    tool_id: str,
    args: Mapping[str, str],
    group: str | None,
) -> tuple[str, ...]:
    command = args.get("command")
    shell_calls = tuple(_shell_calls(command)) if tool_id == "environment.shell_exec" and command is not None else ()
    paths = tuple(
        resolved
        for path, alias in _file_paths(tool_id, args)
        if (resolved := _resolved_file_path(environment, path, alias)) is not None
    )

    def matches(rule: SkillTrigger) -> bool:
        if isinstance(rule, ToolTrigger):
            pattern = rule.tool_id
            return tool_id.startswith(pattern[:-1]) if pattern.endswith((".*", "/*")) else tool_id == pattern
        if isinstance(rule, ToolGroupTrigger):
            return rule.group == group
        if isinstance(rule, ShellCommandTrigger):
            return any(
                exe == rule.executable and parts[: len(rule.subcommands)] == rule.subcommands
                for exe, parts in shell_calls
            )
        if (
            isinstance(rule, FilePathTrigger)
            and paths
            and (resolved := _resolved_file_path(environment, rule.path, rule.alias))
        ):
            mount, pattern = resolved
            return any(
                candidate_mount == mount and PurePosixPath(candidate).full_match(pattern)
                for candidate_mount, candidate in paths
            )
        return False

    return tuple(name for name, triggers in rules.items() if any(matches(rule) for rule in triggers))


def time_median(fn: Callable[[], object], *, repeats: int, iterations: int) -> float:
    fn()
    samples = []
    for _ in range(repeats):
        start = perf_counter()
        for _ in range(iterations):
            fn()
        samples.append((perf_counter() - start) / iterations)
    return median(samples)


def matching(environment: BoundEnvironment, repeats: int, iterations: int) -> None:
    print("skills | build ms | rule          | linear µs | indexed µs | speedup")
    for count in (1000, 2000, 5000):
        rules = rules_for(count)
        index = _SkillTriggerIndex.build(rules, environment)
        build_ms = 1000 * time_median(
            partial(_SkillTriggerIndex.build, rules, environment), repeats=repeats, iterations=1
        )
        i = count - 1
        cases = (
            ("exact", f"tool/actions/action{i}", {}, None),
            ("prefix", f"mcp/source{i}/publish", {}, None),
            ("tool_group", "tool/another/action", {}, f"group{i}"),
            ("shell_command", "environment.shell_exec", {"command": f"env CI=1 cli{i} publish --dry-run"}, None),
            ("file_path", "filesystem.edit", {"file_path": f"area{i}/notes.md"}, None),
        )
        for label, tool_id, args, group in cases:
            linear = partial(linear_match, rules, environment, tool_id, args, group)
            indexed = partial(index.match, environment, tool_id, args, group=group)

            assert linear() == indexed() == (f"skill-{i:04}",)
            before = 1e6 * time_median(linear, repeats=repeats, iterations=iterations)
            after = 1e6 * time_median(indexed, repeats=repeats, iterations=iterations)
            print(
                f"{count:>6} | {build_ms:>8.3f} | {label:<13} | {before:>9.3f} | {after:>10.3f} | {before / after:>6.1f}x"
            )


async def first_request(root: str, repeats: int, delay: float) -> None:
    class DelayedManager(SkillManager):
        async def scan_environment(self, *, environment: BoundEnvironment) -> BoundSkillCatalog:
            await asyncio.sleep(delay)
            return await super().scan_environment(environment=environment)

    items = tuple(
        SkillCatalogItem(name=name, description="Review a change.", path=f"skills/{name}", triggers=rules)
        for name, rules in rules_for(5000).items()
    )
    source = ManifestSkillSource("benchmark", ("skills",), items)

    async def measure(mode: Literal["eager", "background"]) -> float:
        first: list[float] = []
        start = 0.0

        async def stream(messages, info):
            first.append((perf_counter() - start) * 1000)
            await asyncio.sleep(0.25)  # Identical simulated model time in both modes.
            yield "done"

        manager = DelayedManager((source,), policy=SkillsPolicy(max_skills=len(items), preparation=mode))
        executable = HarnessBuilder().build(
            AgentSpec(),
            model=FunctionModel(stream_function=stream),
            output_type=str,
            capabilities=(SkillsCapability(manager, exposure=SkillCatalogExposure(mode="none")),),
        )
        for _ in range(repeats + 1):
            bindings = RunBindings.embedded(environment=runtime_for(root))
            start = perf_counter()
            assert (await executable.run("Benchmark", bindings=bindings)).output_or_raise() == "done"
        return median(first[1:])

    print(f"\nFirst-model-request benchmark: {len(items)} manifest skills, {delay * 1000:.0f} ms synthetic scan delay")
    for mode in ("eager", "background"):
        print(f"{mode:>10}: {await measure(mode):.3f} ms median to first model request")


def runtime_for(directory: str) -> EnvironmentRuntime:
    source = ReadySource(
        DIRECT_LOCAL.execution_connector({"root": {"path": directory}}, environment_id="env-benchmark")
    )
    return create_environment_runtime(mounts={"local": EnvironmentMount(source=source)}, default_mount="local")


async def main(repeats: int, iterations: int, delay: float) -> None:
    with TemporaryDirectory() as directory:
        runtime = runtime_for(directory)
        async with runtime.bind(
            thread_id="thread-benchmark", run_id="run-matches", instance=RunBindings.embedded().instance, host_refs={}
        ) as environment:
            matching(environment, repeats, iterations)
        await first_request(directory, repeats, delay)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repeats", type=int, default=5)
    parser.add_argument("--iterations", type=int, default=20)
    parser.add_argument("--scan-delay-ms", type=float, default=100)
    args = parser.parse_args()
    if args.repeats < 1 or args.iterations < 1 or args.scan_delay_ms < 0:
        parser.error("Use positive repeats and iterations and a nonnegative scan delay.")
    asyncio.run(main(args.repeats, args.iterations, args.scan_delay_ms / 1000))
