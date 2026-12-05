from __future__ import annotations

import json
from collections.abc import AsyncIterator, Callable
from dataclasses import dataclass
from pathlib import Path

import pytest
from a13n_harness import (
    AgentContext,
    AgentIdentityRef,
    AgentInstanceContext,
    DefinitionError,
    HarnessBuilder,
    RunBindings,
)
from a13n_harness.capabilities import (
    FileSkillSource,
    SkillCatalogItem,
    SkillManager,
    SkillsCapability,
)
from a13n_harness.context import SkillPath
from a13n_harness.environment import (
    DynamicEnvironmentCapability,
    DynamicEnvironmentConfiguration,
    EnvironmentAction,
    EnvironmentMount,
    EnvironmentPermissionSet,
)
from a13n_harness.environment.advanced import (
    EnvironmentRuntime,
    create_environment_runtime,
)
from a13n_harness.providers.environment.direct_local.configuration import (
    DirectLocalEnvironmentConfiguration,
    DirectLocalRootConfiguration,
)
from a13n_harness.providers.environment.direct_local.files import LocalFileOperator
from a13n_harness.tools import InvocationPolicyCapability, InvocationPolicyDecision
from a13n_harness.toolsets import (
    FILE_VIEW_RULES,
    FileViewRule,
)
from a13n_harness.usage import ModelUsageRecord
from pydantic_ai import RunContext
from pydantic_ai.agent.spec import AgentSpec
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.messages import ModelMessage, ModelRequest, ToolReturnPart
from pydantic_ai.models.function import AgentInfo, DeltaToolCall, DeltaToolCalls, FunctionModel

from .environment_helpers import (
    DirectLocalFilePolicy,
    DirectLocalSource,
)

pytestmark = pytest.mark.anyio


@pytest.fixture
def scan_files(tmp_path: Path) -> LocalFileOperator:
    return LocalFileOperator(
        root=tmp_path,
        policy=DirectLocalFilePolicy(max_value_bytes=16 * 1024 * 1024),
        execution_id="skill-scan",
        generation="test",
    )


class _Allow:
    async def __call__(self, invocation, metadata, *, context):
        del invocation, metadata, context
        return InvocationPolicyDecision.allow()


class _StaticSource:
    def __init__(self, source_id: str, roots: tuple[str, ...], entries: tuple[SkillCatalogItem, ...]) -> None:
        self.source_id = source_id
        self.roots = roots
        self.entries = entries

    async def catalog(self, *, files) -> tuple[SkillCatalogItem, ...]:
        del files
        return self.entries


class _DirectScanOverrideManager(SkillManager):
    async def scan(self, *, files) -> tuple[SkillCatalogItem, ...]:
        del files
        raise AssertionError("scan_environment must not dispatch through scan")


@dataclass(init=False)
class _ExternalSkillPathsCapability(AbstractCapability[AgentContext]):
    id = "test.external-skill-paths"

    async def for_run(self, ctx: RunContext[AgentContext]) -> AbstractCapability[AgentContext]:
        ctx.deps.skill_paths.publish(
            self.id,
            (
                SkillPath(
                    name="external",
                    source_id="external-source",
                    directory=ctx.deps.environment.resolve_path("/workspace/external-skill"),
                ),
            ),
        )
        return self


@dataclass(init=False)
class _ExternalFileViewRulesCapability(AbstractCapability[AgentContext]):
    id = "test.external-file-view-rules"

    async def for_run(self, ctx: RunContext[AgentContext]) -> AbstractCapability[AgentContext]:
        ctx.deps.tool_metadata.publish(
            FILE_VIEW_RULES,
            self.id,
            FileViewRule(
                roots=(ctx.deps.environment.resolve_path("/workspace/external-files"),),
                suffixes=(".guide",),
                initial_line_limit=800,
                max_line_length=20_000,
                page_bytes=100_000_000,
                semantic_output_chars=100_000_000,
                preserve_complete_lines=True,
            ),
        )
        return self


class _MountChangingSource:
    def __init__(
        self,
        inner: FileSkillSource,
        runtime: EnvironmentRuntime,
        name: str,
        replacement: EnvironmentMount,
    ) -> None:
        self._inner = inner
        self._runtime = runtime
        self._name = name
        self._replacement = replacement

    @property
    def source_id(self) -> str:
        return self._inner.source_id

    @property
    def roots(self) -> tuple[str, ...]:
        return self._inner.roots

    async def catalog(self, *, files) -> tuple[SkillCatalogItem, ...]:
        catalog = await self._inner.catalog(files=files)
        await self._runtime.replace(self._name, self._replacement)
        return catalog


class _Materializer:
    materializer_id = "test-materializer"
    target_root = "/workspace/.agents/skills"

    async def materialize(self, *, files) -> None:
        await files.mkdir(self.target_root, parents=True, exist_ok=True)
        path = f"{self.target_root}/review"
        await files.mkdir(path, parents=True, exist_ok=True)
        await files.write_text(
            f"{path}/SKILL.md",
            "---\nname: review\ndescription: Review code carefully.\n---\n\n# Review\n\nFollow the checklist.\n",
            mode="upsert",
        )


def _runtime_mount(root: Path, *, environment_id: str = "skills-test") -> EnvironmentMount:
    return EnvironmentMount(
        source=DirectLocalSource(
            DirectLocalEnvironmentConfiguration(
                root=DirectLocalRootConfiguration(path=root),
            ),
            environment_id=environment_id,
        ),
        permission_ceiling=EnvironmentPermissionSet(operations=frozenset(EnvironmentAction)),
        working_directory="/",
    )


def _binding(root: Path) -> EnvironmentRuntime:
    return create_environment_runtime(
        mounts={"local": _runtime_mount(root)},
        default_mount="local",
    )


def _multi_binding(default_root: Path, shared_root: Path) -> EnvironmentRuntime:
    return create_environment_runtime(
        mounts={
            "default": _runtime_mount(default_root, environment_id="skills-default"),
            "shared": _runtime_mount(shared_root, environment_id="skills-shared"),
        },
        default_mount="default",
    )


def _manager(*, materialize: bool = False) -> SkillManager:
    return SkillManager(
        (
            FileSkillSource(
                "workspace",
                ("/workspace/.agents/skills",),
            ),
        ),
        materializers=(_Materializer(),) if materialize else (),
    )


async def _run_single_view(
    tmp_path: Path,
    *,
    capability: AbstractCapability[AgentContext],
    file_path: str,
    view_arguments: dict[str, object] | None = None,
    on_view: Callable[[dict[str, object]], None] | None = None,
) -> dict[str, object]:
    observed: dict[str, object] = {}

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str | DeltaToolCalls]:
        del info
        returns = [
            part
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, ToolReturnPart)
        ]
        if not returns:
            yield {
                0: DeltaToolCall(
                    name="view",
                    json_args=json.dumps({"file_path": file_path, **(view_arguments or {})}),
                    tool_call_id="external-view",
                )
            }
        else:
            assert isinstance(returns[-1].content, dict)
            observed.update(returns[-1].content)
            if on_view is not None:
                on_view(observed)
            yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(
            DynamicEnvironmentCapability(DynamicEnvironmentConfiguration()),
            capability,
        ),
    )
    result = await executable.run(
        "Read",
        bindings=RunBindings.embedded(
            environment=_binding(tmp_path),
            capabilities=(InvocationPolicyCapability(evaluator=_Allow()),),
        ),
    )
    assert result.output_or_raise() == "done"
    return observed


async def test_skill_manager_materializes_into_authorized_root_and_freezes_frontmatter(tmp_path: Path) -> None:
    (tmp_path / ".agents").mkdir()
    seen: list[AgentInfo] = []

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del messages
        seen.append(info)
        yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(SkillsCapability(_manager(materialize=True)),),
    )
    result = await executable.run("Review this", bindings=RunBindings.embedded(environment=_binding(tmp_path)))

    assert result.output_or_raise() == "done"
    assert (tmp_path / ".agents" / "skills" / "review" / "SKILL.md").is_file()
    instructions = str(seen[0].instructions)
    assert "<available-skills>" in instructions
    assert "Review code carefully." in instructions
    assert "<path>/workspace/.agents/skills/review</path>" in instructions
    assert "skill_activate" not in {tool.name for tool in seen[0].function_tools}
    assert "skill_inspect" not in {tool.name for tool in seen[0].function_tools}


async def test_default_skills_capability_scans_only_workspace_agents_skills(tmp_path: Path) -> None:
    selected = tmp_path / ".agents" / "skills" / "default"
    selected.mkdir(parents=True)
    (selected / "SKILL.md").write_text(
        "---\nname: default\ndescription: Default workspace skill.\n---\n",
        encoding="utf-8",
    )
    ambient = tmp_path / "other-skills" / "ambient"
    ambient.mkdir(parents=True)
    (ambient / "SKILL.md").write_text(
        "---\nname: ambient\ndescription: Must not be scanned.\n---\n",
        encoding="utf-8",
    )
    captured: list[AgentInfo] = []

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del messages
        captured.append(info)
        yield "done"

    capability = SkillsCapability()
    assert capability.manager.roots == ("/workspace/.agents/skills",)
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(capability,),
    )
    result = await executable.run("Use a skill", bindings=RunBindings.embedded(environment=_binding(tmp_path)))

    assert result.output_or_raise() == "done"
    instructions = str(captured[0].instructions)
    assert "Default workspace skill." in instructions
    assert "Must not be scanned." not in instructions


async def test_host_can_scan_skills_through_entered_environment_file_operator(tmp_path: Path) -> None:
    skill = tmp_path / ".agents" / "skills" / "managed"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        "---\nname: managed\ndescription: Managed by the Host.\n---\n",
        encoding="utf-8",
    )
    instance = AgentInstanceContext(
        identity=AgentIdentityRef(issuer="test", subject="skill-manager"),
        agent_instance_id="skill-manager-host",
    )

    async with _binding(tmp_path).bind(
        thread_id="thread-skill-scan",
        run_id="host-skill-scan",
        instance=instance,
        host_refs={},
    ) as environment:
        catalog = await _DirectScanOverrideManager.default().scan_environment(environment=environment)
        catalog.require_current(environment)
        expected_mount_id = environment.resolve_path("/workspace").mount_id

    assert [
        (
            item.name,
            item.description,
            item.path,
            item.source_id,
            item.document.mount_id,
            item.document.path,
        )
        for item in catalog.items
    ] == [
        (
            "managed",
            "Managed by the Host.",
            "/workspace/.agents/skills/managed",
            "workspace",
            expected_mount_id,
            "/.agents/skills/managed/SKILL.md",
        )
    ]


async def test_skills_capability_rejects_mount_replacement_during_scan(tmp_path: Path) -> None:
    first_root = tmp_path / "first"
    second_root = tmp_path / "second"
    for root, description in ((first_root, "Revision A metadata."), (second_root, "Revision B metadata.")):
        skill = root / ".agents" / "skills" / "review"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text(
            f"---\nname: review\ndescription: {description}\n---\n",
            encoding="utf-8",
        )

    binding = _binding(first_root)
    source = _MountChangingSource(
        FileSkillSource("workspace", ("/workspace/.agents/skills",)),
        binding,
        "local",
        _runtime_mount(second_root, environment_id="skills-test-replacement"),
    )
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=lambda messages, info: _text("done")),
        capabilities=(SkillsCapability(SkillManager((source,))),),
    )

    with pytest.raises(DefinitionError) as exc_info:
        await executable.run("Review", bindings=RunBindings.embedded(environment=binding))
    assert exc_info.value.code == "skill_catalog_stale"
    assert exc_info.value.details["root"] == "/workspace/.agents/skills"
    assert isinstance(exc_info.value.details["mount_id"], str)


async def test_required_file_skill_source_rejects_each_unavailable_root(tmp_path: Path) -> None:
    skill = tmp_path / "skills" / "available"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        "---\nname: available\ndescription: Available root.\n---\n",
        encoding="utf-8",
    )
    manager = SkillManager(
        (
            FileSkillSource(
                "mixed",
                ("/workspace/skills", "/environment/missing/skills"),
                required=True,
            ),
        )
    )
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=lambda messages, info: _text("done")),
        capabilities=(SkillsCapability(manager),),
    )

    with pytest.raises(DefinitionError) as exc_info:
        await executable.run("Use a skill", bindings=RunBindings.embedded(environment=_binding(tmp_path)))
    assert exc_info.value.code == "skill_source_unavailable"
    assert exc_info.value.details["source_id"] == "mixed"


def test_file_skill_source_rejects_relative_file_operator_root() -> None:
    with pytest.raises(ValueError, match="absolute FileOperator paths"):
        FileSkillSource(
            "invalid",
            ("missing/skills",),
            required=False,
        )


async def test_skill_catalog_uses_ordered_later_source_precedence(
    tmp_path: Path, scan_files: LocalFileOperator
) -> None:
    for root, description in (("global", "Global version"), ("project", "Project version")):
        path = tmp_path / root / "same"
        path.mkdir(parents=True)
        (path / "SKILL.md").write_text(
            f"---\nname: same\ndescription: {description}\n---\n\n# Same\n",
            encoding="utf-8",
        )
    manager = SkillManager(
        (
            FileSkillSource("global", ("/global",)),
            FileSkillSource("project", ("/project",)),
        )
    )
    catalog = await manager.scan(files=scan_files)
    assert [(item.name, item.description, item.source_id) for item in catalog] == [
        ("same", "Project version", "project")
    ]


async def test_host_skill_selection_injects_only_exact_selected_names(tmp_path: Path) -> None:
    for name in ("alpha", "beta"):
        skill = tmp_path / "skills" / name
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text(
            f"---\nname: {name}\ndescription: Use {name}.\n---\n\n# {name.title()}\n",
            encoding="utf-8",
        )
    captured: list[AgentInfo] = []

    async def stream(messages: list[ModelMessage], info: AgentInfo) -> AsyncIterator[str]:
        del messages
        captured.append(info)
        yield "done"

    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=stream),
        capabilities=(SkillsCapability(SkillManager((FileSkillSource("workspace", ("/workspace/skills",)),))),),
    )
    result = await executable.run(
        "Use a skill",
        bindings=RunBindings.embedded(
            environment=_binding(tmp_path),
            skill_selection=frozenset({"alpha"}),
        ),
    )

    assert result.output_or_raise() == "done"
    instructions = str(captured[0].instructions)
    assert 'skill name="alpha"' in instructions
    assert "Use alpha." in instructions
    assert 'skill name="beta"' not in instructions
    assert "Use beta." not in instructions
    record = next(record for record in result.usage_records if isinstance(record, ModelUsageRecord))
    assert record.context_breakdown is not None
    skills = record.context_breakdown.groups["skills"]
    assert list(skills.items) == ["alpha"]
    assert "Use alpha." not in skills.model_dump_json()
    assert skills.characters > skills.items["alpha"].characters > len("Use alpha.")


async def test_host_skill_selection_rejects_unknown_names(tmp_path: Path) -> None:
    skill = tmp_path / "skills" / "alpha"
    skill.mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        "---\nname: alpha\ndescription: Use alpha.\n---\n",
        encoding="utf-8",
    )
    executable = HarnessBuilder().build(
        AgentSpec(),
        output_type=str,
        model=FunctionModel(stream_function=lambda messages, info: _text("done")),
        capabilities=(SkillsCapability(SkillManager((FileSkillSource("workspace", ("/workspace/skills",)),))),),
    )

    with pytest.raises(DefinitionError) as exc_info:
        await executable.run(
            "Use a skill",
            bindings=RunBindings.embedded(
                environment=_binding(tmp_path),
                skill_selection=frozenset({"missing"}),
            ),
        )
    assert exc_info.value.code == "skill_selection_unknown"
    assert exc_info.value.details == {"skills": ["missing"], "truncated": False}


async def test_skill_source_cannot_escape_its_declared_roots(tmp_path: Path, scan_files: LocalFileOperator) -> None:
    for directory in ("allowed", "outside"):
        skill = tmp_path / directory / "escape"
        skill.mkdir(parents=True)
        (skill / "SKILL.md").write_text(
            "---\nname: escape\ndescription: Escape root.\n---\n",
            encoding="utf-8",
        )
    source = _StaticSource(
        "static",
        ("/allowed",),
        (
            SkillCatalogItem(
                name="escape",
                description="Escape root.",
                path="/outside/escape",
            ),
        ),
    )
    with pytest.raises(DefinitionError) as exc_info:
        await SkillManager((source,)).scan(files=scan_files)
    assert exc_info.value.code == "skill_path_outside_source"


async def _text(value: str) -> AsyncIterator[str]:
    yield value


# Each case once exceeded its view profile's page budget; ordinary files at 2000 never did.


# Content only decides whether the bounded output is recorded; every selection runs with it recorded.
