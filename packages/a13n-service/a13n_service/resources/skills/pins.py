"""Agent revisions pin exact skill revisions; a pin is validated when it is written."""

from collections.abc import Collection, Mapping

from a13n_harness.capabilities import SkillTrigger, SkillTriggerOverride
from pydantic import TypeAdapter
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from a13n_service.infra.errors import at_field, conflict, invalid, not_found
from a13n_service.resources.skills.schemas import SkillPin
from a13n_service.resources.skills.tables import SkillRevisionRow, SkillRow


async def require_pins(session: AsyncSession, workspace_id: str, pins: Mapping[str, SkillPin]) -> None:
    """New pins, by the field path a failure names, may name only existing revisions of this workspace's
    unarchived skills."""
    if not pins:
        return
    rows = (
        await session.execute(
            select(SkillRevisionRow.id, SkillRevisionRow.skill_id, SkillRow.archived_at)
            .join(SkillRow, SkillRow.id == SkillRevisionRow.skill_id)
            .where(
                SkillRevisionRow.workspace_id == workspace_id,
                SkillRevisionRow.id.in_({pin.revision_id for pin in pins.values()}),
            )
        )
    ).all()
    found = {row.id: row for row in rows}
    for path, pin in pins.items():
        with at_field(path):
            row = found.get(pin.revision_id)
            if row is None or row.skill_id != pin.skill_id:
                raise not_found(SkillRevisionRow.KIND, pin.revision_id)
            if row.archived_at is not None:
                raise conflict(SkillRow.KIND, pin.skill_id, "archived")


_DECLARED_TRIGGERS = TypeAdapter(tuple[SkillTrigger, ...])


async def validate_pin_manifests(
    session: AsyncSession,
    workspace_id: str,
    revisions: Mapping[str, str],
    *,
    reserved: Collection[str] = (),
    append_overrides: Mapping[str, SkillTriggerOverride] | None = None,
) -> None:
    """Check model-facing names and validate appended rules against their pinned defaults."""
    rows = (
        await session.execute(
            select(
                SkillRevisionRow.id, SkillRevisionRow.config["name"].astext, SkillRevisionRow.config["triggers"]
            ).where(SkillRevisionRow.workspace_id == workspace_id, SkillRevisionRow.id.in_(set(revisions.values())))
        )
    ).tuples()
    manifests = {revision: (name, triggers) for revision, name, triggers in rows}
    seen: set[str] = set(reserved)
    for path, revision_id in revisions.items():
        name, triggers = manifests.get(revision_id, (None, None))
        if name is None:
            continue
        if name in seen:
            raise invalid(path, f"another skill of the agent is named {name}")
        seen.add(name)
        if append_overrides is not None and (override := append_overrides.get(path)) is not None:
            declared = _DECLARED_TRIGGERS.validate_python(triggers or [])
            try:
                override.apply(declared)
            except ValueError as exc:
                raise invalid(f"{path}.trigger_override", str(exc)) from None
