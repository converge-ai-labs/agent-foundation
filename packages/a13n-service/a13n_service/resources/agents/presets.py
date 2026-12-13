"""Deployment-maintained presets with independent workspace identities and model selection."""

from collections.abc import Callable, Sequence

from a13n_harness.plugin_factories import HarnessPluginFactoryCatalog
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from a13n_service.infra.db import Storage, transaction
from a13n_service.infra.errors import ServiceError, conflict, field_issue
from a13n_service.providers.registry import Registry
from a13n_service.resources import revisions
from a13n_service.resources.agents import preset_edits, stored
from a13n_service.resources.agents.schemas import Agent, AgentConfig, AgentCreate
from a13n_service.resources.agents.service import agent_view, insert_head
from a13n_service.resources.agents.tables import AgentRevisionRow, AgentRow, PresetKind
from a13n_service.resources.agents.validation import validate_config
from a13n_service.resources.models.schemas import ModelConfig
from a13n_service.resources.models.service import resolve_model
from a13n_service.resources.models.tables import ModelRow
from a13n_service.resources.rows import audit_row
from a13n_service.settings import DEFAULT_MAX_AGENT_SKILLS
from a13n_service.tenancy.access import workspace_scope
from a13n_service.tenancy.authorize import Principal, WorkspaceScope
from a13n_service.tenancy.tables import WorkspaceRow


async def prepare(
    storage: Storage,
    actor: Principal,
    workspace_id: str,
    *,
    kind: PresetKind,
    name: str,
    description: str,
    configuration: Callable[[str], AgentConfig],
    preferred: Sequence[str],
    registry: Registry,
    plugins: HarnessPluginFactoryCatalog,
    max_agent_skills: int = DEFAULT_MAX_AGENT_SKILLS,
) -> Agent:
    async with transaction(storage) as session:
        scope = await workspace_scope(session, actor, workspace_id, "write")
        return await prepare_in_session(
            session,
            actor,
            scope,
            kind=kind,
            name=name,
            description=description,
            configuration=configuration,
            preferred=preferred,
            registry=registry,
            plugins=plugins,
            max_agent_skills=max_agent_skills,
        )


async def prepare_in_session(
    session: AsyncSession,
    actor: Principal,
    scope: WorkspaceScope,
    *,
    kind: PresetKind,
    name: str,
    description: str,
    configuration: Callable[[str], AgentConfig],
    preferred: Sequence[str],
    registry: Registry,
    plugins: HarnessPluginFactoryCatalog,
    max_agent_skills: int = DEFAULT_MAX_AGENT_SKILLS,
) -> Agent:
    """Prepare within the caller's transaction, including atomic analysis acceptance."""
    # Serialize first creation without blocking rows that only reference the workspace.
    await session.execute(
        select(WorkspaceRow.id).where(WorkspaceRow.id == scope.workspace_id).with_for_update(key_share=True)
    )
    head = await session.scalar(
        select(AgentRow)
        .where(AgentRow.workspace_id == scope.workspace_id, AgentRow.source == "builtin", AgentRow.preset_kind == kind)
        .with_for_update()
    )
    if head is None:
        model = await _model(session, actor, scope, None, preferred, registry)
        body = AgentCreate(name=name, description=description, config=configuration(model))
        head = await insert_head(
            session,
            actor,
            scope,
            body,
            source="builtin",
            preset_kind=kind,
            registry=registry,
            plugins=plugins,
            max_agent_skills=max_agent_skills,
        )
        audit_row(session, actor, head, f"{kind}.prepare")
        return agent_view(head)
    current = (
        None if head.default_revision_id is None else await session.get(AgentRevisionRow, head.default_revision_id)
    )
    await revisions.update_head(session, actor, head, {"name": name, "description": description})
    if kind in preset_edits.EDITABLE_KINDS and current is not None:
        held = stored.read(AgentConfig, current.config, kind=current.KIND, id=current.id)
        config = configuration(held.model)
        # Only supported settings belong to the user; other defaults remain platform-owned.
        settings = dict(held.model_settings)
        if kind == "finding":
            settings = dict(config.model_settings)
            settings.update(
                {key: value for key, value in held.model_settings.items() if key in preset_edits.MODEL_SETTINGS}
            )
        config = config.model_copy(update={"model_settings": settings, "instructions": held.instructions})
        if kind == "composer":
            config = config.model_copy(
                update={field: getattr(held, field) for field in preset_edits.COMPOSER_ENVIRONMENT_FIELDS}
            )
        if config == held:
            return agent_view(head)
        try:
            config = await validate_config(
                session,
                actor,
                scope,
                head.id,
                config,
                registry=registry,
                plugins=plugins,
                max_agent_skills=max_agent_skills,
            )
        except ServiceError as error:
            # A stale workspace default can postpone an official update. Users must still be able to run without it.
            field = field_issue(error).get("field", error.details.get("field"))
            if kind == "composer" and field in {
                "default_environment_id",
                "default_environment_template_id",
            }:
                return agent_view(head)
            raise
        offered = await session.scalar(
            select(AgentRevisionRow)
            .where(
                AgentRevisionRow.agent_id == head.id,
                AgentRevisionRow.digest == revisions.config_digest(config.model_dump(mode="json")),
            )
            .order_by(AgentRevisionRow.number.desc())
            .limit(1)
        )
        # Finding tools are operational requirements, not an optional candidate update.
        automatic = kind == "finding"
        if offered is not None:
            changed = automatic and revisions.set_default(head, offered, actor=actor)
            revision = offered
        else:
            revision, changed = await revisions.publish(
                session,
                head,
                AgentRevisionRow,
                config,
                actor=actor,
                note="Official preset update",
                make_default=automatic,
            )
        if changed:
            audit_row(session, actor, head, f"{kind}.prepare", {"revision_id": revision.id})
            await session.flush()
            await session.refresh(head)
        return agent_view(head)
    model = await _model(session, actor, scope, current, preferred, registry)
    config = await validate_config(
        session,
        actor,
        scope,
        head.id,
        configuration(model),
        registry=registry,
        plugins=plugins,
        max_agent_skills=max_agent_skills,
    )
    revision, created = await revisions.publish(session, head, AgentRevisionRow, config, actor=actor, note=None)
    if created:
        audit_row(session, actor, head, f"{kind}.prepare", {"revision_id": revision.id})
        await session.flush()
        await session.refresh(head)
    return agent_view(head)


async def _model(
    session: AsyncSession,
    actor: Principal,
    scope: WorkspaceScope,
    current: AgentRevisionRow | None,
    preferred: Sequence[str],
    registry: Registry,
) -> str:
    """The current revision's model while usable, else the most preferred usable model, else the first by key."""
    kept = None if current is None else stored.read(AgentConfig, current.config, kind=current.KIND, id=current.id).model
    rows = (
        await session.scalars(
            select(ModelRow).where(ModelRow.workspace_id == scope.workspace_id, ModelRow.enabled).order_by(ModelRow.key)
        )
    ).all()

    def rank(row: ModelRow) -> tuple[int, int]:
        name = ModelConfig.model_validate(row.config).model_name.rsplit("/", 1)[-1]
        return (row.key != kept, preferred.index(name) if name in preferred else len(preferred))

    for row in sorted(rows, key=rank):
        try:
            await resolve_model(session, actor, scope, row.key, verb="read", registry=registry)
        except ServiceError:
            continue
        return row.key
    raise conflict("workspace", scope.workspace_id, "model_required")
