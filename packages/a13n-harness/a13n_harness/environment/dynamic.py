"""Dynamic Environment context, lifecycle, and model-tool composition."""

from __future__ import annotations

from dataclasses import dataclass, replace
from typing import TYPE_CHECKING, Any

from pydantic_ai import RunContext
from pydantic_ai.capabilities import AbstractCapability
from pydantic_ai.toolsets import AbstractToolset, CombinedToolset, DynamicToolset, FunctionToolset

from a13n_harness.context import AgentContext
from a13n_harness.environment.models import EnvironmentAction
from a13n_harness.errors import DefinitionError
from a13n_harness.model_context import (
    AbstractModelContextCapability,
    ModelContextNext,
    ModelContextProjection,
    ModelContextProjectionRequest,
)
from a13n_harness.toolsets._instructions import InstructionFunctionToolset, tool_guidance
from a13n_harness.toolsets._media import resolve_media_understanding
from a13n_harness.toolsets.files import FileToolset
from a13n_harness.toolsets.shell import ShellToolset

from .configuration import DynamicEnvironmentConfiguration
from .providers import BoundEnvironment

if TYPE_CHECKING:
    from a13n_harness.live_desktop import LiveDesktopBinding

DYNAMIC_ENVIRONMENT_CAPABILITY_ID = "a13n.dynamic-environment"


@dataclass(init=False)
class DynamicEnvironmentCapability(AbstractModelContextCapability):
    """Own dynamic Environment context and run-scoped Toolset composition."""

    id = DYNAMIC_ENVIRONMENT_CAPABILITY_ID

    def __init__(self, configuration: DynamicEnvironmentConfiguration, *, mounts: frozenset[str] | None = None) -> None:
        self.mounts = mounts
        if not isinstance(configuration, DynamicEnvironmentConfiguration):
            configuration = DynamicEnvironmentConfiguration.model_validate(configuration, strict=True)
        self.configuration = configuration.model_copy(deep=True)

    async def for_run(self, ctx: RunContext[AgentContext]) -> AbstractCapability[AgentContext]:
        existing = ctx.deps._run_capability(DYNAMIC_ENVIRONMENT_CAPABILITY_ID)
        if existing is not None:
            if not isinstance(existing, _DynamicEnvironmentRunCapability):
                raise DefinitionError(
                    "Dynamic Environment Capability has an incompatible logical-run replacement.",
                    code="capability_type_mismatch",
                )
            if existing.mounts != self.mounts:
                raise DefinitionError(
                    "Dynamic Environment mount scope changed within a Run.", code="capability_scope_invalid"
                )
            return existing
        environment = ctx.deps.environment
        if self.mounts is not None:
            default = environment.snapshot.default_mount
            environment = environment.select_mounts(
                self.mounts, default_mount=default if default in self.mounts else None
            )
        replacement = _DynamicEnvironmentRunCapability(
            self.configuration,
            run_id=ctx.deps.run_id,
            environment=environment,
            live=ctx.deps._live_desktop,
        )
        replacement.mounts = self.mounts
        ctx.deps._record_run_capability(DYNAMIC_ENVIRONMENT_CAPABILITY_ID, replacement)
        ctx.deps._register_run_cleanup(
            "a13n.dynamic-environment.shell-processes",
            replacement._close_processes,
        )
        return replacement


@dataclass(init=False)
class _DynamicEnvironmentRunCapability(DynamicEnvironmentCapability):
    """Run-scoped dynamic context and owner of reusable File and Shell Toolsets."""

    def __init__(
        self,
        configuration: DynamicEnvironmentConfiguration,
        *,
        run_id: str,
        environment: BoundEnvironment,
        live: LiveDesktopBinding | None,
    ) -> None:
        super().__init__(configuration)
        self._run_id = run_id
        self._environment = environment
        self._shell_toolset = ShellToolset(environment)
        from a13n_harness.toolsets.computer import ComputerToolset

        self._computer_toolset = ComputerToolset(
            environment,
            coordinate_space="normalized_1000" if live is not None else configuration.computer_coordinate_space,
            live=live,
        )
        self._file_toolset = FileToolset(
            environment.files,
            file_scopes=environment,
            media_understanding=resolve_media_understanding,
        )

        self._toolset = DynamicToolset(
            self._toolset_for_current_environment,
            per_run_step=True,
            id="a13n-dynamic-environment-tools",
        )

    def _toolset_for_current_environment(
        self,
        ctx: RunContext[AgentContext],
    ) -> AbstractToolset[AgentContext] | None:
        del ctx
        snapshot = self._environment.snapshot
        mounts = snapshot.mounts
        operations = frozenset(action for mount in mounts for action in mount.permission_ceiling.operations)
        file_names = (
            self._file_toolset.available_names([mount.permission_ceiling.operations for mount in mounts])
            if self.configuration.files_enabled
            else frozenset()
        )
        if self.configuration.file_tools is not None:
            file_names &= self.configuration.file_tools
        has_full_access = self.configuration.shell_enabled and EnvironmentAction.SHELL_EXEC in operations
        shell_supersedes_mutations = (
            self.configuration.shell_enabled
            and len(mounts) == 1
            and EnvironmentAction.SHELL_EXEC in mounts[0].permission_ceiling.operations
        )

        toolsets: list[FunctionToolset[AgentContext]] = []
        if file_names:
            toolsets.append(
                self._file_toolset.get_toolset(
                    shell_active=shell_supersedes_mutations,
                    allowed_names=file_names,
                )
            )
        if self.configuration.shell_enabled and (
            has_full_access or any(action.value.startswith("environment.process.") for action in operations)
        ):
            shell = self._shell_toolset.get_toolset(allowed_names=self.configuration.shell_tools)
            if shell.tools:
                toolsets.append(shell)
        if self.configuration.computer_enabled:
            computer = self._computer_toolset.get_toolset(allowed_names=self.configuration.computer_tools)
            if computer.tools:
                toolsets.append(computer)
        if not toolsets:
            return None
        if len(mounts) > 1 or snapshot.default_mount is None:
            routing = InstructionFunctionToolset(
                id="a13n-environment-routing",
                guidance=tool_guidance("environment-routing"),
                guidance_for=tuple(toolsets),
            )
            toolsets.insert(0, routing)
        return CombinedToolset(toolsets)

    async def for_run(self, ctx: RunContext[AgentContext]) -> AbstractCapability[AgentContext]:
        if ctx.deps.run_id != self._run_id:
            raise DefinitionError(
                "Dynamic Environment run replacement cannot cross logical runs.",
                code="capability_scope_invalid",
            )
        return self

    async def wrap_model_context(
        self, ctx: RunContext[AgentContext], request: ModelContextProjectionRequest, handler: ModelContextNext
    ) -> ModelContextProjection:
        projection = await handler(request)
        if self._environment is ctx.deps.environment:
            return projection
        selected = await self._environment.project_model_context(request)
        excluded = {"a13n.environment-mounts", *(block.source_id for block in selected.blocks)}
        return replace(
            projection,
            blocks=(
                *selected.blocks,
                *(block for block in projection.blocks if block.source_id not in excluded),
            ),
        )

    def get_toolset(self) -> AbstractToolset[AgentContext]:
        return self._toolset

    async def wrap_run(self, ctx: RunContext[AgentContext], *, handler: Any) -> Any:
        return await self._shell_toolset.wrap_run(ctx, handler=handler)

    async def _close_processes(self) -> None:
        await self._shell_toolset.close()


def tool_environment(context: AgentContext) -> BoundEnvironment:
    """Return the mount view used by the Run's Environment tools."""
    capability = context._run_capability(DYNAMIC_ENVIRONMENT_CAPABILITY_ID)
    if isinstance(capability, _DynamicEnvironmentRunCapability):
        return capability._environment
    return context.environment


__all__ = [
    "DynamicEnvironmentCapability",
    "DynamicEnvironmentConfiguration",
    "tool_environment",
]
