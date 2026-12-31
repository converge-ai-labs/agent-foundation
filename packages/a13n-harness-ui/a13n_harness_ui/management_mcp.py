"""Expose Thread, Project and Inbox operations to WebUI owner MCP clients."""

from collections.abc import Callable
from typing import Annotated, Any

from fastmcp import Context, FastMCP
from fastmcp.server.http import StarletteWithLifespan
from mcp.types import ToolAnnotations
from pydantic import Field

from a13n_harness_ui.errors import HarnessUiError, ThreadError
from a13n_harness_ui.inbox_models import InboxKind, InboxMessage, InboxTitle
from a13n_harness_ui.management_mcp_tasks import ManagementRunTasks, requests_run_task
from a13n_harness_ui.thread_capability import (
    RemoteProjectRoot,
    ThreadToolController,
    create_project_from_roots,
    thread_tool_failure,
)

_PageLimit = Annotated[int, Field(ge=1, le=100)]
_ReadOnly = ToolAnnotations(read_only_hint=True)


def build_management_mcp(controller: Callable[[], ThreadToolController]) -> StarletteWithLifespan:
    server = FastMCP(
        "Harness UI",
        instructions="Manage Projects and Threads and post to Inbox in this WebUI instance. "
        "Run receipts mean admission, not completion. "
        "Poll MCP Tasks with tasks/get; for receipts, inspect saved results with get_thread. "
        "Reconcile an uncertain write before retrying.",
        tasks=False,
        mask_error_details=True,
    )

    server.add_extension(ManagementRunTasks(controller))

    @server.tool(annotations=_ReadOnly)
    async def list_projects(
        query: str | None = None, cursor: str | None = None, limit: _PageLimit = 20
    ) -> dict[str, Any]:
        """Discover configured Projects by name or ID. Use get_project for roots and creation defaults."""
        try:
            return {
                "ok": True,
                **await controller().resources(kind="projects", query=query, cursor=cursor, limit=limit),
            }
        except HarnessUiError as exc:
            return thread_tool_failure(exc, "resource_list_failed")

    @server.tool(annotations=_ReadOnly)
    async def get_project(project_id: str) -> dict[str, Any]:
        """Inspect a configured Project's roots and creation defaults."""
        try:
            return {"ok": True, **await controller().get_project(project_id)}
        except HarnessUiError as exc:
            return thread_tool_failure(exc, "project_get_failed")

    @server.tool
    async def create_project(
        roots: Annotated[list[str], Field(max_length=64)] | None = None,
        name: Annotated[str, Field(min_length=1, max_length=256)] | None = None,
        remote_roots: Annotated[list[RemoteProjectRoot], Field(max_length=64)] | None = None,
        default_environment: str | None = None,
        environment_profile_id: str | None = None,
    ) -> dict[str, Any]:
        """Create a Project from absolute local roots and/or remote Device directories; creates no Thread or Run.

        Names and aliases derive from directory names. A collision adds distinguishing context.
        The first local directory, or the first remote directory if none are local, is the default
        unless default_environment selects another mount.
        """
        try:
            app = controller()
            return await create_project_from_roots(
                app.create_project,
                roots=roots,
                name=name,
                remote_roots=remote_roots,
                default_environment=default_environment,
                environment_profile_id=environment_profile_id,
                device_names=await app.project_device_names() if remote_roots else None,
            )
        except HarnessUiError as exc:
            return thread_tool_failure(exc, "project_creation_failed")

    @server.tool(annotations=_ReadOnly)
    async def list_threads(
        query: str | None = None,
        cursor: str | None = None,
        limit: _PageLimit = 20,
        project_id: str | None = None,
        projectless: bool = False,
        coordinator_thread_id: str | None = None,
        active_only: bool | None = None,
        include_archived: bool = False,
    ) -> dict[str, Any]:
        """List visible root Threads across Projects, including workers.

        Filter by Project ID or projectless (not both), owning Coordinator, search text, or archive inclusion.
        Set active_only to true for active Runs, false for idle Threads, or omit it for both.
        """
        try:
            return {
                "ok": True,
                **await controller().list_threads(
                    source_thread_id=None,
                    query=query,
                    cursor=cursor,
                    limit=limit,
                    project_id=project_id,
                    projectless=projectless,
                    coordinator_thread_id=coordinator_thread_id,
                    active_only=active_only,
                    include_archived=include_archived,
                ),
            }
        except (HarnessUiError, ValueError) as exc:
            return thread_tool_failure(exc, "thread_list_failed")

    @server.tool(annotations=_ReadOnly)
    async def get_thread(
        thread_id: str, history_cursor: str | None = None, history_limit: _PageLimit = 50
    ) -> dict[str, Any]:
        """Inspect current status, configuration and saved history for a Thread. Read saved output to verify results."""
        try:
            return {
                "ok": True,
                **await controller().get_thread(
                    source_thread_id=None,
                    thread_id=thread_id,
                    history_cursor=history_cursor,
                    history_limit=history_limit,
                ),
            }
        except (HarnessUiError, ValueError) as exc:
            return thread_tool_failure(exc, "thread_get_failed")

    @server.tool
    async def create_thread(
        prompt: str,
        ctx: Context,
        title: str | None = None,
        agent_id: str | None = None,
        project_id: str | None = None,
        model_id: str | None = None,
        coordinator: bool = False,
    ) -> dict[str, Any]:
        """Create an independent root and submit its first prompt.

        Null project_id creates a projectless Thread. Set coordinator=true to create a Coordinator in a Project.
        model_id overrides only the first Run. A returned thread_url identifies the chat even if admission fails.
        """
        try:
            if not prompt.strip():
                raise ThreadError("A non-empty initial prompt is required.", code="thread_prompt_empty")
            return await controller().create_thread(
                source_thread_id=None,
                prompt=prompt,
                title=title,
                agent_id=agent_id,
                project_id=project_id,
                model_id=model_id,
                coordinator=coordinator,
                retain_run=requests_run_task(ctx),
            )
        except (HarnessUiError, ValueError) as exc:
            return thread_tool_failure(exc, "thread_create_failed")

    @server.tool
    async def send_thread_message(thread_id: str, message: str, ctx: Context) -> dict[str, Any]:
        """Send a message to a Thread. Returns acceptance, not completion.

        An idle Thread starts a Run. An active Thread accepts live steering or, for ACP, can queue the
        message for a follow-up Run after successful completion. Inspect rejected or uncertain sends before retrying.
        """
        try:
            return await controller().send_thread_message(
                source_thread_id=None, thread_id=thread_id, message=message, retain_run=requests_run_task(ctx)
            )
        except HarnessUiError as exc:
            return thread_tool_failure(exc, "thread_message_failed")

    @server.tool
    async def stop_thread(thread_id: str, expected_receipt_id: str) -> dict[str, Any]:
        """Request a stop for an exact active Run. Inspect its receipt and settlement with get_thread."""
        try:
            return await controller().stop_thread(
                source_thread_id=None, thread_id=thread_id, expected_receipt_id=expected_receipt_id
            )
        except HarnessUiError as exc:
            return thread_tool_failure(exc, "thread_stop_failed")

    @server.tool(annotations=ToolAnnotations(read_only_hint=False, destructive_hint=False, idempotent_hint=False))
    async def post_to_inbox(
        thread_id: str, kind: InboxKind, title: InboxTitle, message: InboxMessage
    ) -> dict[str, Any]:
        """Post one item to the user's Inbox, linked to the specified Thread.

        Use `result` for a final outcome, `needs_human` for a decision or response, and `milestone`
        for a major checkpoint. Write both `title` and `message` in the user's language. Use standalone
        Markdown for `message`. An Inbox post does not start a Run.
        """
        try:
            item = await controller().post_owner_inbox(thread_id=thread_id, kind=kind, title=title, message=message)
            return {"ok": True, "item_id": item.item_id}
        except HarnessUiError as exc:
            return thread_tool_failure(exc, "inbox_post_failed")

    # The parent WebUI AccessBoundary checks Host, Origin and the instance key before MCP dispatch.
    return server.http_app(path="/mcp", stateless_http=True, json_response=True, host_origin_protection=False)
