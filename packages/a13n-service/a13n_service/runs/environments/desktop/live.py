"""Realtime capture and delivery respect the selected native desktop's control episode."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator, Mapping, Sequence
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import TYPE_CHECKING

import anyio
from a13n_harness.environment.computer import COMPUTER_INPUT_ACTIONS
from a13n_harness.environment.models import ACCESSIBILITY_MUTATION_ACTIONS, COMPUTER_ACTIONS, EnvironmentAction
from a13n_harness.tools.identity import ToolIdentity
from sqlalchemy import select

from a13n_service.infra.db import short_session
from a13n_service.resources.agents import definition
from a13n_service.resources.agents.schemas import AgentConfig
from a13n_service.resources.agents.toolsets import enabled_tools
from a13n_service.runs.environments.desktop import admission, freshness, identity
from a13n_service.runs.environments.desktop.tables import DesktopControlRow
from a13n_service.runs.environments.mounts import PRIMARY
from a13n_service.runs.schemas import EnvironmentMount

if TYPE_CHECKING:
    from a13n_harness.live_desktop import LiveDesktopController, LiveDesktopMode

    from a13n_service.runs.environments.execution import Source


def select_desktop(
    config: AgentConfig, mounts: Sequence[EnvironmentMount], *, connection_types: Mapping[str, str]
) -> tuple[EnvironmentMount, LiveDesktopMode] | None:
    enabled = enabled_tools(config.toolsets, "computer")
    if "observe" not in enabled:
        return None
    permissions = definition.tool_permissions(config, connection_types)
    if permissions.resolve(ToolIdentity(EnvironmentAction.COMPUTER_OBSERVE.value)) != "allow":
        return None
    observable = [
        mount for mount in mounts if EnvironmentAction.COMPUTER_OBSERVE in mount.permission_ceiling.operations
    ]
    if not observable:
        return None
    mount = next((mount for mount in observable if mount.name == PRIMARY), observable[0])
    mutable = (mount.permission_ceiling.operations & COMPUTER_ACTIONS) - freshness.READ_ACTIONS
    permitted_input = any(
        tool_id.rsplit(".", 1)[-1] in enabled and permissions.resolve(ToolIdentity(tool_id)) != "deny"
        for tool_id in map(_tool_id, mutable)
    )
    permitted_batch = (
        "batch" in enabled
        and permissions.resolve(ToolIdentity("environment.computer.batch")) != "deny"
        and not mutable.isdisjoint(COMPUTER_INPUT_ACTIONS.values())
    )
    return mount, "control" if permitted_input or permitted_batch else "guide"


def _tool_id(action: EnvironmentAction) -> str:
    if action in ACCESSIBILITY_MUTATION_ACTIONS:
        # Native accessibility tools each dispatch a family of independently permissioned actions.
        namespace, operation = action.value.rsplit(".", 1)
        return f"{namespace}.{operation.split('_', 1)[0]}"
    return action.value


@dataclass(frozen=True, slots=True)
class _Control:
    stamp: freshness.Stamp
    blocked: bool
    lost: bool


class Capture:
    """Watch one attempt's selected mount; only the desktop pump opens the screen stream."""

    def __init__(self, source: Source, provenance: freshness.Freshness) -> None:
        self.source = source
        self.provenance = provenance
        self._cut: tuple[str | None, _Control | None] | None = None
        self._registered: freshness.Stamp | None = None
        self._changed = asyncio.Event()
        self._reconciling = asyncio.Lock()
        self._pause_requested = False
        source.desktop_blocked = self.interrupt

    def wake(self) -> None:
        self._changed.set()

    def interrupt(self) -> None:
        self._pause_requested = True
        self.wake()

    async def _control(self, key: str | None) -> _Control | None:
        if key is None:
            return None
        async with short_session(self.source.runtime.storage) as session:
            row = await session.scalar(select(DesktopControlRow).where(DesktopControlRow.target_key == key))
            if row is None:
                return None
            lost = row.failure == "environment_lost"
            return _Control((row.id, row.generation, row.episode), row.control != "automation" or lost, lost)

    @asynccontextmanager
    async def frame_delivery(self) -> AsyncIterator[bool]:
        key = identity.target_key(self.source.management_state)
        before = await self._control(key)
        if self._pause_requested or (key, before) != self._cut or (before is not None and before.blocked):
            self.interrupt()
            yield False
            return
        yield True
        after = await self._control(key)
        if before != after or key != identity.target_key(self.source.management_state):
            self.interrupt()
        elif before is not None and before.stamp[2] > 0:
            self.provenance.frame_delivered(before.stamp)

    async def reconcile(self, controller: LiveDesktopController) -> None:
        async with self._reconciling:
            await self._reconcile(controller)

    async def _reconcile(self, controller: LiveDesktopController) -> None:
        state = self.source.management_state
        key = identity.target_key(state)
        control = await self._control(key)
        cut = (key, control)
        if self._pause_requested or (self._cut is not None and self._cut != cut) or (control and control.blocked):
            self._pause_requested = False
            await controller.pause()
        self._cut = cut
        if control is None or not control.blocked:
            await controller.resume()
        elif not control.lost and self._registered != control.stamp:
            if await admission.register_handback(self.source.runtime, self.source.lease, self.source.mount.name, state):
                self._registered = control.stamp
            else:
                self.wake()  # Handback raced the registration; re-read before restarting capture.

    async def watch(self, controller: LiveDesktopController) -> None:
        while True:
            self._changed.clear()
            await self.reconcile(controller)
            with anyio.move_on_after(1):
                await self._changed.wait()
