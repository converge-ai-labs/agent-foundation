"""App-owned sharing authority over existing Projects, Threads and execution."""

from __future__ import annotations

from typing import TYPE_CHECKING

from a13n_harness.content import ContentMetadata
from a13n_stream_protocol.observer import TOOL_PROGRESS_EVENT

from a13n_harness_ui.errors import HarnessUiError
from a13n_harness_ui.guest_tool_privacy import private_tool_name, private_tool_payload, uncorrelated_tool_observation
from a13n_harness_ui.live import LiveEvent, RootStreamEvent
from a13n_harness_ui.model_controls import apply_model_controls
from a13n_harness_ui.model_fast import FastState, fast_state
from a13n_harness_ui.model_thinking import summarize_thinking
from a13n_harness_ui.share_models import ShareAccess, ShareCreate, ShareCreated, ShareGrant, SharePermission, ShareScope
from a13n_harness_ui.storage.shares import ShareRepository, unavailable
from a13n_harness_ui.surfaces import (
    NewThreadDefaults,
    ThreadDetail,
    ThreadModelDisplay,
    ThreadRole,
    ThreadSummary,
    TranscriptEntry,
    TranscriptPage,
)

if TYPE_CHECKING:
    from a13n_harness_ui.app import HarnessUiApp


def forbidden() -> HarnessUiError:
    return HarnessUiError("This action is not included in the sharing link.", code="share_forbidden")


def guest_thread_summary(thread: ThreadSummary) -> ThreadSummary:
    return thread.model_copy(
        update={
            "configuration": thread.configuration.model_copy(
                update={
                    "working_directories_available": False,
                    "local_roots": (),
                    "environment_bindings": (),
                    "default_environment": None,
                    "browser_bindings": (),
                }
            ),
        }
    )


def guest_transcript(page: TranscriptPage) -> TranscriptPage:
    calls = {
        (part.tool_name, part.tool_call_id): private_tool_name(part.tool_name)
        or private_tool_payload(part.value)
        or part.value_omitted
        for entry in (*page.entries, *page.boundary_entries)
        for part in entry.parts
        if part.kind == "tool_call"
    }

    def scrub(entry: TranscriptEntry) -> TranscriptEntry:
        parts = []
        for part in entry.parts:
            if (
                part.kind == "app_card"
                or part.app_card is not None
                or part.metadata.source_id == "tool_execution.completion"
                or "a13n.acp.scope" in (part.metadata.model_extra or {})
                or uncorrelated_tool_observation(
                    {"name": (part.metadata.model_extra or {}).get("a13n.acp.observation")}
                )
            ):
                continue
            if part.kind in {"tool_call", "tool_result", "retry"} and (
                calls.get((part.tool_name, part.tool_call_id), True)
                or private_tool_payload(part.value)
                or (part.metadata.model_extra or {}).get("a13n.acp.peer_tool")
                or "acp" in (part.metadata.model_extra or {})
            ):
                part = part.model_copy(
                    update={
                        "value": None,
                        "value_omitted": True,
                        "metadata": ContentMetadata(),
                        "text": None,
                        "content_parts": (),
                        "mcp_apps": (),
                        "tool_images": (),
                        "applied_edit": None,
                    }
                )
            if part.host_locations:
                part = part.model_copy(update={"host_locations": ()})
            parts.append(part)
        return entry.model_copy(update={"parts": tuple(parts)})

    return page.model_copy(
        update={
            "entries": tuple(map(scrub, page.entries)),
            "boundary_entries": tuple(map(scrub, page.boundary_entries)),
        }
    )


class GuestToolEvents:
    """Project a guest channel without serializing private tool arguments or results."""

    def __init__(self) -> None:
        self._public_calls: set[tuple[str, str]] = set()
        self._private_messages: set[tuple[str, str]] = set()

    def event[T: (LiveEvent, RootStreamEvent)](self, run_id: str, event: T) -> T:
        payload = event.payload
        if isinstance(event, LiveEvent):
            event = event.model_copy(update={"item": event._guest_item, "app_card": None})

        def omit() -> T:
            return event.model_copy(update={"payload": None, "payload_omitted": True})

        if isinstance(event, LiveEvent) and event.display_position is not None:
            # Positioned guest delivery is the authorized display projection. Raw observations may carry
            # forwarded target results and diagnostics that are not part of that projection.
            return omit()
        if payload is None:
            if event.event_type == "TOOL_CALL_ARGS":
                # An oversized invocation can conceal a forwarded target.
                self._public_calls = {key for key in self._public_calls if key[0] != run_id}
            return omit()
        if "acpSessionId" in payload or (
            payload.get("acpPeerTool") and event.event_type in {"TOOL_CALL_ARGS", "TOOL_CALL_RESULT"}
        ):
            return omit()
        if (message_id := payload.get("messageId")) and isinstance(message_id, str):
            message = (run_id, message_id)
            if event.event_type == "TEXT_MESSAGE_START" and private_tool_payload(payload.get("metadata")):
                self._private_messages.add(message)
            if message in self._private_messages:
                if event.event_type == "TEXT_MESSAGE_END":
                    self._private_messages.discard(message)
                return omit()
        if isinstance(event, LiveEvent) and payload.get("name") == TOOL_PROGRESS_EVENT:
            # Positionless progress is best effort and a guest needs only its projected overlay.
            return event.model_copy(update={"payload": {"type": "CUSTOM", "name": "a13n.redacted", "value": {}}})
        value = payload.get("value")
        call_id = payload.get("toolCallId")
        if not isinstance(call_id, str) and isinstance(value, dict):
            part = value.get("part")
            call_id = part.get("tool_call_id") if isinstance(part, dict) else value.get("toolCallId")
        if isinstance(call_id, str):
            key = (run_id, call_id)
            if event.event_type == "TOOL_CALL_START":
                if not private_tool_name(payload.get("toolCallName")):
                    self._public_calls.add(key)
                else:
                    self._public_calls.discard(key)
            if event.event_type in {"TOOL_CALL_ARGS", "TOOL_CALL_RESULT"}:
                private = key not in self._public_calls or private_tool_payload(payload)
                if private or event.event_type == "TOOL_CALL_RESULT":
                    self._public_calls.discard(key)
                if private:
                    return omit()
            if event.event_type == "CUSTOM" and key not in self._public_calls:
                return omit()
        if event.event_type == "CUSTOM" and (private_tool_payload(payload) or uncorrelated_tool_observation(payload)):
            return omit()
        return event


class Sharing:
    def __init__(self, app: HarnessUiApp, repository: ShareRepository) -> None:
        self._app = app
        self._repository = repository

    async def _target(self, scope: ShareScope, target_id: str) -> tuple[str | None, ThreadRole | None]:
        if scope == "project":
            project = next((p for p in await self._app.projects() if p.project_id == target_id), None)
            if project is not None:
                return project.name, None
        else:
            try:
                detail = await self._app.get_thread(target_id)
            except HarnessUiError:
                raise unavailable() from None
            thread = detail.thread
            if (
                thread.parent_thread_id is None
                and thread.app_id is None
                and thread.schedule_id is None
                and thread.memory_scope is None
                and thread.configuration.agent_source.kind not in {"live", "bot", "computer"}
            ):
                return thread.title or thread.excerpt.first_input or None, thread.role
        raise unavailable()

    async def create(self, command: ShareCreate) -> ShareCreated:
        await self._target(command.scope, command.target_id)
        return await self._repository.create(command)

    async def list(self, scope: ShareScope, target_id: str) -> tuple[ShareGrant, ...]:
        await self._target(scope, target_id)
        return await self._repository.list(scope, target_id)

    async def update(self, share_id: str, permission: SharePermission) -> ShareGrant:
        return await self._repository.update(share_id, permission)

    async def revoke(self, share_id: str) -> None:
        await self._repository.revoke(share_id)

    async def authenticate(self, share_id: str, key: str) -> ShareAccess:
        grant = await self._repository.authenticate(share_id, key)
        title, role = await self._target(grant.scope, grant.target_id)
        return ShareAccess(grant=grant, title=title, target_role=role)

    async def active(self, share_id: str, *, prompt: bool = False) -> ShareGrant:
        grant = await self._repository.active(share_id)
        await self._target(grant.scope, grant.target_id)
        if prompt and grant.permission != "prompt":
            raise forbidden()
        return grant

    async def thread(
        self, share_id: str, thread_id: str, *, prompt: bool = False, include_display: bool = False
    ) -> ThreadDetail:
        grant = await self.active(share_id, prompt=prompt)
        try:
            detail = await self._app.get_thread(
                thread_id, pending_prompt_scope="guest" if include_display and grant.permission == "prompt" else None
            )
            root = detail.thread
            while root.parent_thread_id is not None:
                root = (await self._app.get_thread(root.parent_thread_id)).thread
        except HarnessUiError:
            raise unavailable() from None
        if (
            root.app_id is not None
            or root.schedule_id is not None
            or root.memory_scope is not None
            or root.configuration.agent_source.kind in {"live", "bot", "computer"}
        ):
            raise unavailable()
        allowed = (
            grant.target_id in (root.thread_id, root.coordinator_thread_id)
            if grant.scope == "thread"
            else root.configuration.project_id == grant.target_id
        )
        if not allowed:
            raise unavailable()
        active = (
            await self._app.active_root_operation(thread_id, guest=True)
            if grant.permission == "prompt" and "steer" in detail.available_actions
            else None
        )
        actions = tuple(
            action
            for action in detail.available_actions
            if action == "wait"
            or (
                grant.permission == "prompt"
                and (
                    action == "run"
                    or (action == "steer" and active is not None and "steer" in active.available_actions)
                )
            )
        )
        thread = detail.thread
        if grant.scope == "thread" and thread.thread_id == grant.target_id and thread.coordinator_thread_id is not None:
            thread = thread.model_copy(update={"coordinator_thread_id": None})
        model_display = await self._model_display(thread_id, thread, detail.model_display) if include_display else None
        return detail.model_copy(
            update={
                "thread": guest_thread_summary(thread),
                "available_actions": actions,
                "model_display": model_display,
                "peer_reported_session_cost": None,
                "peer_tier": None,
            }
        )

    async def _model_display(
        self, thread_id: str, thread: ThreadSummary, acp_display: ThreadModelDisplay | None
    ) -> ThreadModelDisplay | None:
        source = await self._app.current_configuration()
        agent_source = thread.configuration.agent_source
        agent = source.agents.get(agent_source.id) if source is not None and agent_source.kind == "agent" else None
        agent_name = agent.name if agent is not None else agent_source.id
        captured_agent = None
        try:
            inspection = await self._app.inspect_thread_configuration(thread_id)
        except HarnessUiError:
            inspection = None
        if inspection is not None and inspection.capture_source == "active_operation" and inspection.captured:
            captured_agent = inspection.captured.agent
            agent_name = captured_agent.name
            if captured_agent.source_kind == "acp_agent":
                active = await self._app.active_root_operation(thread_id)
                if active is None or active.receipt.receipt_id != inspection.receipt_id:
                    return None
                peer = source.acp_agents.get(captured_agent.source_id) if source is not None else None
                return self._app._projections.active_acp_model_display(
                    thread_id, agent_name=agent_name, preset=peer.preset if peer is not None else None
                )
        elif thread.root_activity.state != "inactive":
            return None
        elif agent_source.kind == "acp_agent":
            return acp_display
        model_id = (
            captured_agent.model_id
            if captured_agent is not None
            else (inspection.next_model_id if inspection is not None else None)
            or thread.configuration.default_model_id
            or (agent.model if agent is not None else None)
        )
        model = source.models.get(model_id) if source is not None and model_id is not None else None
        settings = model.settings if model is not None else {}
        if (
            model is not None
            and captured_agent is None
            and inspection is not None
            and inspection.next_model_controls_error is None
        ):
            settings = apply_model_controls(model.route, settings, inspection.next_run.configuration.model_controls)
        thinking = (
            captured_agent.thinking_summary
            if captured_agent is not None
            else summarize_thinking(model.route, settings)
            if model is not None
            else None
        )
        if thinking == "Provider default":
            thinking = None
        fast: FastState = (
            captured_agent.fast
            if captured_agent is not None
            else fast_state(model.route, settings)
            if model is not None
            else "default"
        )
        return ThreadModelDisplay(
            agent_name=agent_name,
            model_name=model.name if model is not None else model_id,
            model_identity=(model.base_model or model.route) if model is not None else None,
            thinking_summary=thinking,
            fast=fast,
        )

    async def create_thread(self, share_id: str, *, thread_id: str, title: str | None) -> ThreadSummary:
        grant = await self.active(share_id, prompt=True)
        if grant.scope != "project":
            raise forbidden()
        thread = await self._app.create_thread(
            defaults=NewThreadDefaults(project_id=grant.target_id), thread_id=thread_id, title=title
        )
        return guest_thread_summary(thread)
