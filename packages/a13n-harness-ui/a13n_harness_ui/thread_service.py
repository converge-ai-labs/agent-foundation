"""Thread identity, metadata, and sticky configuration commands."""

from __future__ import annotations

from collections.abc import Awaitable, Callable, Iterable
from contextlib import AbstractAsyncContextManager, AsyncExitStack, nullcontext
from dataclasses import dataclass, field, replace
from datetime import UTC, datetime
from enum import Enum
from pathlib import Path
from typing import TYPE_CHECKING, Self

from a13n_harness import HarnessState
from a13n_harness import __version__ as harness_version
from a13n_harness.configuration import PrivateNetworkAccess
from a13n_harness.content import request_input_content
from a13n_harness.state import AgentContextStateSnapshot, encode_messages
from anyio import CancelScope, to_thread
from filelock import AsyncFileLock
from pydantic_ai.messages import ModelMessage, ModelRequest, ToolReturnPart

from a13n_harness_ui.acp_sessions import AcpOptionSelection, AcpSessionState, acp_options_scope
from a13n_harness_ui.bot_models import BOT_THREAD_ID
from a13n_harness_ui.composition import CompositionAcceptanceService
from a13n_harness_ui.configuration import LoadedHarnessUiConfiguration, ProjectDefaults, canonical_digest
from a13n_harness_ui.configuration.models import AgentResource
from a13n_harness_ui.conversation import ConversationExcerpt
from a13n_harness_ui.display_history import (
    DisplayHistoryCollector,
    ordinary_input,
)
from a13n_harness_ui.display_projection import display_turns
from a13n_harness_ui.environment_bindings import (
    DEFAULT_BROWSER_BINDINGS,
    BrowserBindingKeys,
    EnvironmentBindingSelection,
    validate_environment_selection,
)
from a13n_harness_ui.environment_profiles import FULL_CONTROL_PROFILE_ID, built_in_environment_profile
from a13n_harness_ui.errors import CompositionError, ObjectIntegrityError, StoreConflictError, ThreadError
from a13n_harness_ui.goal import GoalState, project_goal, revised_goal, saved_goal, with_goal
from a13n_harness_ui.model_controls import ModelControlSelection, validate_model_controls
from a13n_harness_ui.schedules.models import OccurrenceView
from a13n_harness_ui.storage import (
    AgentResourceSource,
    Continuation,
    LocalStore,
    ObjectKind,
    ObjectRef,
    StoredThreadInitialState,
    Thread,
    ThreadConfiguration,
    ThreadConfigurationMutation,
)
from a13n_harness_ui.storage.checkpoint_lock import checkpoint_lock
from a13n_harness_ui.storage.continuations import publish_continuation, read_continuation
from a13n_harness_ui.storage.contracts import (
    COMPUTER_THREAD_ID,
    DIRECTORY_FIELDS,
    AcpAgentSource,
    AppAgentSource,
    BotAgentSource,
    ComputerAgentSource,
    LiveAgentSource,
    MemoryAgentSource,
    ResolvedThreadConfiguration,
    ThreadReadModel,
    WorkingDirectories,
    WorkingDirectoryMode,
)
from a13n_harness_ui.storage.display import (
    DisplayArchive,
    crop_display_archive,
    prepare_display,
    read_display,
)
from a13n_harness_ui.storage.drafts import PromotedDraftHandoff
from a13n_harness_ui.storage.read_models import project_continuation
from a13n_harness_ui.storage.repositories import DeletedThreadFamily
from a13n_harness_ui.surfaces import (
    BranchPoint,
    BranchPoints,
    BranchRequest,
    ConfigurationOrigin,
    ConfigurationProvenance,
    NewThreadDefaults,
    ProjectDefaultsPatch,
    ProjectDefaultsPreview,
    ThreadConfigurationResolution,
    ThreadDeletionActiveItem,
    ThreadDeletionPreview,
    ThreadMetadataMutation,
)
from a13n_harness_ui.thread_branch import EditableInput, boundaries, branch_prefix, editable_input
from a13n_harness_ui.thread_files import ThreadFiles
from a13n_harness_ui.working_directories import (
    directory_owner,
    persisted_configuration,
    project_working_directories,
    resolve_thread_working_directories,
    resolve_working_directories,
)


@dataclass(frozen=True, slots=True)
class MessageBranchSource:
    thread: Thread
    receipt_id: str
    continuing: bool
    current_input: EditableInput | None
    run_id: str | None

    @property
    def base(self) -> ObjectRef:
        return self.thread.continuation or self.thread.initial_state

    @property
    def input_keys(self) -> tuple[str, ...]:
        if self.current_input is None or self.continuing:
            return ()
        return tuple(key for key in (self.current_input.source_id, self.run_id) if key is not None)


@dataclass(frozen=True, slots=True)
class MessageEditTarget:
    thread: Thread
    saved_ref: ObjectRef
    saved: Continuation | StoredThreadInitialState
    history: tuple[ModelMessage, ...]
    cut: int
    receipt_id: str | None
    display: DisplayArchive | None


@dataclass(frozen=True, slots=True)
class MessageRewind:
    thread: Thread
    state: HarnessState
    excerpt: ConversationExcerpt
    display: DisplayArchive | None
    prior_composition: ObjectRef | None
    acp_state: AcpSessionState | None


class _CreationDefault(Enum):
    global_default = "global_default"


@dataclass(frozen=True, slots=True)
class RootThreadDefaults:
    project_id: str | _CreationDefault | None = _CreationDefault.global_default
    agent_id: str | None = None
    default_model_id: str | None = None
    private_network_access: PrivateNetworkAccess | None = None
    model_controls: ModelControlSelection = field(default_factory=ModelControlSelection)
    local_roots: tuple[str, ...] | None = None
    environment_profile_id: str | None = None
    environment_bindings: tuple[EnvironmentBindingSelection, ...] | None = None
    default_environment: str | _CreationDefault | None = _CreationDefault.global_default
    browser_bindings: BrowserBindingKeys | None = None
    harness_plugin_ids: tuple[str, ...] | None = None
    environment_run_extension_ids: tuple[str, ...] | None = None
    mcp_server_ids: tuple[str, ...] | None = None

    @classmethod
    def from_surface(cls, defaults: NewThreadDefaults) -> Self:
        """Keep typed selections and distinguish omitted fields from explicit values."""
        return cls(**{name: getattr(defaults, name) for name in defaults.model_fields_set})

    def __post_init__(self) -> None:
        if self.environment_bindings is not None:
            object.__setattr__(
                self,
                "environment_bindings",
                tuple(EnvironmentBindingSelection.model_validate(item) for item in self.environment_bindings),
            )


if TYPE_CHECKING:
    from a13n_harness_ui.pending_prompt import SubmittedPrompt
    from a13n_harness_ui.storage.contracts import ThreadExecution
    from a13n_harness_ui.storage.retention import RetentionPlan, RetentionSweep


def side_parent_supported(thread: Thread) -> bool:
    return (
        thread.thread_id != BOT_THREAD_ID
        and thread.parent_thread_id is None
        and thread.schedule_id is None
        and thread.memory_scope is None
        and thread.app_id is None
        and thread.configuration.agent_source.kind in {"agent", "acp_agent"}
    )


class ThreadService:
    """Own Thread identity plus independent metadata and configuration heads."""

    def __init__(
        self,
        *,
        store: LocalStore,
        configurations: CompositionAcceptanceService,
        configuration_root: Path | None = None,
        directories_changed: Callable[[str, bool, bool], Awaitable[None]] | None = None,
    ) -> None:
        self._store = store
        self._configurations = configurations
        self._configuration_root = configuration_root
        self._directories_changed = directories_changed

    async def create(
        self,
        *,
        defaults: RootThreadDefaults | None = None,
        title: str | None = None,
        thread_id: str | None = None,
        coordinator_thread_id: str | None = None,
        coordinator: bool = False,
        acp_options: AcpOptionSelection | None = None,
        app_id: str | None = None,
        app_key: str | None = None,
        hidden: bool = False,
        promoted_draft: PromotedDraftHandoff | None = None,
        stage_before_commit: Callable[[str], AbstractAsyncContextManager[None]] | None = None,
    ) -> Thread:
        source = await self._required_configuration()
        if app_id is None:
            resolution = await self.resolve_creation(source, defaults, coordinator_thread_id)
            resolved = resolution.configuration
            configuration = persisted_configuration(resolved)
        else:
            project_id = defaults.project_id if defaults else None
            if project_id is not None and project_id not in source.projects:
                raise ThreadError("The selected Project is unavailable.", code="thread_project_missing")
            if app_key is not None and not 1 <= len(app_key) <= 128:
                raise ValueError("App Thread key must contain between 1 and 128 characters")
            configuration = ThreadConfiguration(
                version=1,
                project_id=project_id,
                agent_source=AppAgentSource(id=app_id),
                environment_profile_id=FULL_CONTROL_PROFILE_ID,
            )
        if coordinator and configuration.project_id not in source.projects:
            raise ThreadError("A Coordinator requires an available Project.", code="thread_project_missing")
        acp_state = None
        if acp_options is not None and acp_options.values:
            resource = (
                source.acp_agents.get(configuration.agent_source.id)
                if isinstance(configuration.agent_source, AcpAgentSource)
                else None
            )
            if resource is None:
                raise ThreadError("Select an ACP Agent before choosing its options.", code="acp_option_invalid")
            assert app_id is None
            cwd = self.acp_workspace(resolution.configuration)
            if acp_options.scope != acp_options_scope(resource, cwd):
                raise ThreadError(
                    "The ACP Agent or workspace changed. Select its options again.", code="acp_option_invalid"
                )
            acp_state = AcpSessionState(
                digest=acp_options.scope,
                prompted=False,
                options=acp_options.values,
                option_labels={
                    key: label.strip()
                    for key, label in acp_options.labels.items()
                    if key in acp_options.values and label.strip()
                },
                display_option_ids={role: key for role, key in acp_options.roles.items() if key in acp_options.values},
                explicit_options=frozenset(acp_options.values),
            )
        return await self._create(
            configuration=configuration,
            app_id=app_id,
            app_key=app_key,
            hidden=hidden,
            acp_state=acp_state,
            title=title,
            thread_id=thread_id,
            coordinator_thread_id=coordinator_thread_id,
            coordinator=coordinator,
            promoted_draft=promoted_draft,
            stage_before_commit=stage_before_commit,
        )

    async def create_scheduled(
        self, *, configuration: ResolvedThreadConfiguration, title: str, schedule_id: str, occurrence_id: str
    ) -> Thread:
        return await self._create(
            configuration=persisted_configuration(configuration),
            title=title,
            hidden=True,
            schedule_id=schedule_id,
            schedule_occurrence_id=occurrence_id,
        )

    async def bot_thread(self) -> Thread:
        """One instance-global root with built-in policy and its own Host workspace."""
        if self._configuration_root is None:
            raise ThreadError("Bot requires a selected configuration directory.", code="configuration_missing")
        workspace = self._configuration_root.expanduser().resolve() / "bot"
        await to_thread.run_sync(lambda: workspace.mkdir(parents=True, exist_ok=True))
        async with AsyncFileLock(self._store.layout.root / ".bot-thread.lock"):
            existing = await self._store.threads.get(BOT_THREAD_ID)
            if existing is not None:
                return existing
            return await self._create(
                configuration=ThreadConfiguration(
                    version=1,
                    agent_source=BotAgentSource(),
                    local_roots=(str(workspace),),
                    environment_profile_id=FULL_CONTROL_PROFILE_ID,
                ),
                title="Bot",
                thread_id=BOT_THREAD_ID,
            )

    async def computer_thread(self) -> Thread:
        if self._configuration_root is None:
            raise ThreadError("Live Computer needs a configuration directory.", code="configuration_missing")
        workspace = self._configuration_root.resolve() / "computer"
        await to_thread.run_sync(lambda: workspace.mkdir(parents=True, exist_ok=True))
        async with AsyncFileLock(self._store.layout.root / ".computer-thread.lock"):
            existing = await self._store.threads.get(COMPUTER_THREAD_ID)
            if existing is not None:
                return existing
            return await self._create(
                configuration=ThreadConfiguration(
                    version=1,
                    agent_source=ComputerAgentSource(),
                    local_roots=(str(workspace),),
                    environment_profile_id="environment-desktop",
                ),
                title="Live Computer",
                thread_id=COMPUTER_THREAD_ID,
                hidden=True,
            )

    async def live_thread(self, *, configuration_root: Path) -> Thread:
        """One persistent projectless executor for the selected configuration root."""
        root = configuration_root.expanduser().resolve()
        thread_id = "thread_" + canonical_digest({"builtin": "live", "configuration_root": str(root)})[:32]
        workspace = root / "live-workspace"
        await to_thread.run_sync(lambda: workspace.mkdir(parents=True, exist_ok=True))
        async with AsyncFileLock(root / ".live-thread.lock"):
            existing = await self._store.threads.get(thread_id)
            if existing is not None:
                return existing
            return await self._create(
                configuration=ThreadConfiguration(
                    version=1,
                    agent_source=LiveAgentSource(),
                    local_roots=(str(workspace),),
                    environment_profile_id=FULL_CONTROL_PROFILE_ID,
                ),
                title="Live",
                thread_id=thread_id,
            )

    async def memory_thread(self, *, scope: str, project_id: str | None, model_id: str) -> Thread:
        """Create once under the organizer's cross-process scope lock."""
        existing = await self._store.threads.memory_thread(scope)
        if existing is not None:
            return existing
        return await self._create(
            configuration=ThreadConfiguration(
                version=1,
                project_id=project_id,
                agent_source=MemoryAgentSource(),
                default_model_id=model_id,
                environment_profile_id=FULL_CONTROL_PROFILE_ID,
            ),
            title="Memory",
            memory_scope=scope,
        )

    async def require_interactive(self, thread_id: str) -> Thread:
        thread = await self.get(thread_id)
        if thread.memory_scope is not None:
            raise ThreadError("Memory Threads are observation-only.", code="memory_thread_read_only")
        return thread

    async def side_source(self, thread_id: str) -> Thread:
        source = await self.get(thread_id)
        if not side_parent_supported(source):
            raise ThreadError("Side questions require an interactive chat.", code="side_parent_unsupported")
        if source.archived:
            raise ThreadError("Restore the chat before opening a side question.", code="side_parent_archived")
        return source

    async def _fork_source(self, thread_id: str) -> Thread:
        source = await self.get(thread_id)
        if (
            thread_id == BOT_THREAD_ID
            or source.parent_thread_id is not None
            or source.schedule_id is not None
            or source.memory_scope is not None
            or source.configuration.agent_source.kind not in {"agent", "acp_agent", "app"}
            or await self._store.threads.is_coordinator(thread_id)
            or await self._store.threads.worker_owners((thread_id,))
        ):
            raise ThreadError("Only independent ordinary Threads can be forked.", code="thread_fork_unsupported")
        return source

    @staticmethod
    def _strip_acp_state(state: HarnessState) -> HarnessState:
        if state.agent_context_state.get("a13n.acp") is None:
            return state
        return state.model_copy(
            update={
                "agent_context_state": AgentContextStateSnapshot(
                    entries={
                        key: value for key, value in state.agent_context_state.entries.items() if key != "a13n.acp"
                    }
                )
            }
        )

    @staticmethod
    def _source_id(ref: ObjectRef) -> str:
        return (
            f"initial:{ref.logical_digest}"
            if ref.object_kind is ObjectKind.thread_initial_state
            else ref.logical_digest
        )

    async def _read_branch_continuation(
        self, thread_id: str, reference: ObjectRef, *, include_display: bool = False
    ) -> Continuation:
        try:
            return await read_continuation(self._store.objects, reference, include_display=include_display)
        except ObjectIntegrityError:
            current = await self._store.threads.get(thread_id)
            if current is None or current.continuation != reference:
                raise ThreadError(
                    "Conversation history changed. Reopen the message.", code="thread_branch_stale"
                ) from None
            raise

    async def _branch_boundaries(self, source: Thread, ref: ObjectRef, continuing: bool, *, editing: bool = False):
        terminal_run_id = (
            source.last_execution.run_id
            if ref == source.continuation
            and source.last_execution is not None
            and source.last_execution.status in {"cancelled", "failed"}
            else None
        )
        saved = (
            await self._read_branch_continuation(
                source.thread_id, ref, include_display=editing or terminal_run_id is not None
            )
            if ref.object_kind is ObjectKind.continuation
            else await self._store.objects.read_model(ref, StoredThreadInitialState)
        )
        if saved.harness_state.thread_id != source.thread_id:
            raise ThreadError("The selected state belongs to another Thread.", code="thread_continuation_incompatible")
        history = saved.harness_state.message_history
        result = {}

        def add_native(messages, points):
            for key, point in points.items():
                for side, cut in (("before", point.before), ("after", point.after)):
                    if cut is not None:
                        result.setdefault((key, side), (messages, cut))

        add_native(history, await to_thread.run_sync(boundaries, history, continuing))
        display_archive = saved.display if isinstance(saved, Continuation) else None
        display = display_archive.tail if display_archive else None
        terminal_key = None
        if terminal_run_id and not continuing and display and display.run_id == terminal_run_id:
            item = next((item for item in reversed(display.items) if ordinary_input(item)), None)
            if item is not None:
                terminal_key = str(item.content.get("input_group") or item.id)
                result[terminal_key, "after"] = (history, len(history))
        # A compacted checkpoint may no longer contain the original input boundaries.
        # The last completed checkpoint still owns its exact historical prefixes.
        if (
            not continuing
            and source.completion
            and ref == source.continuation
            and source.completion.continuation_id != ref.logical_digest
            and any(
                (m.metadata or {}).get("a13n.context") in {"compaction", "handoff"}
                or (m.metadata or {}).get("keep") == "compact"
                for m in history
            )
        ):
            previous = await read_continuation(
                self._store.objects,
                ref.model_copy(update={"logical_digest": source.completion.continuation_id}),
                include_display=editing and terminal_key is not None,
            )
            if previous.harness_state.thread_id != source.thread_id:
                raise ThreadError(
                    "The selected state belongs to another Thread.", code="thread_continuation_incompatible"
                )
            prior = previous.harness_state.message_history
            add_native(prior, await to_thread.run_sync(boundaries, prior, False))
            if (
                editing
                and terminal_key
                and (terminal_key, "before") not in result
                and previous.display_history
                and display_archive
            ):
                # The durable display spans compaction. The previous completion is an exact
                # edit prefix only for the immediately following ordinary input.
                archive = await read_display(self._store.objects, display_archive)
                marks = set(previous.display_history.completed)
                last = next((i for i in range(len(archive.items) - 1, -1, -1) if archive.items[i].id in marks), None)
                if last is not None:
                    inputs = [item for item in archive.items[last + 1 :] if ordinary_input(item)]
                    if len(inputs) == 1:
                        item = inputs[0]
                        meta = item.content.get("metadata", {})
                        ui = meta.get("harness_ui", {}) if isinstance(meta, dict) else None
                        composer = ui.get("composer", {}) if isinstance(ui, dict) else None
                        if (
                            str(item.content.get("input_group") or item.id) == terminal_key
                            and item.kind == "text_message"
                            and item.content.get("text")
                            and isinstance(meta, dict)
                            and not meta.get("media")
                            and isinstance(ui, dict)
                            and not (ui.keys() - {"composer"})
                            and isinstance(composer, dict)
                            and not composer.get("skills")
                        ):
                            result[terminal_key, "before"] = (prior, len(prior))
        return result, saved, display_archive

    async def branch_points(self, thread_id: str, active: MessageBranchSource | None) -> BranchPoints:
        async with checkpoint_lock(self._store.layout.root, thread_id):
            thread = await self._fork_source(thread_id)
            source = active.thread if active else thread
            ref = source.continuation or source.initial_state
            can_edit = not thread.archived and (
                active is not None
                or thread.last_execution is None
                or thread.last_execution.status not in {"preparing", "running"}
            )
            points, _, _ = await self._branch_boundaries(source, ref, active.continuing if active else False)
            projected = {
                key: BranchPoint(
                    edit=can_edit and (key, "before") in points,
                    branch=thread.app_id is None and (key, "after") in points,
                )
                for key, _ in points
            }
            if active and can_edit:
                for key in active.input_keys:
                    projected[key] = BranchPoint(edit=key not in projected, branch=False)
        return BranchPoints(
            source=self._source_id(ref),
            edit_source=active.receipt_id if active else self._source_id(ref),
            points=projected,
        )

    async def message_edit_target(
        self,
        thread_id: str,
        *,
        turn_key: str,
        expected_source: str,
        attachment_ids: tuple[str, ...],
        settled_at: ObjectRef | None,
        active: MessageBranchSource | None,
    ) -> MessageEditTarget:
        async with checkpoint_lock(self._store.layout.root, thread_id):
            thread = await self._fork_source(thread_id)
            if thread.archived:
                raise ThreadError("Restore this conversation before editing a message.", code="thread_archived")
            source = active.thread if active else thread
            ref = source.continuation or source.initial_state
            settled_receipt = (
                active is None
                and thread.continuation == settled_at
                and thread.last_execution is not None
                and thread.last_execution.status in {"completed", "suspended", "failed", "cancelled"}
                and thread.last_execution.execution_id == expected_source
            )
            if not settled_receipt and expected_source != (active.receipt_id if active else self._source_id(ref)):
                raise ThreadError("Conversation history changed. Reopen the message.", code="thread_branch_stale")
            if (
                active is None
                and thread.last_execution is not None
                and thread.last_execution.status in {"preparing", "running"}
            ):
                raise ThreadError("The active Run is not controlled by this Host session.", code="thread_run_active")
            points, saved, archive = await self._branch_boundaries(
                source,
                ref,
                active.continuing if active else False,
                editing=True,
            )
            submitted = None
            if active and turn_key in active.input_keys:
                if any(key == turn_key for key, _ in points):
                    raise ThreadError("This message has an ambiguous history boundary.", code="thread_branch_stale")
                history = saved.harness_state.message_history
                cut = len(history)
                submitted = active.current_input
            elif (selected := points.get((turn_key, "before"))) is not None:
                history, cut = selected
                if cut < len(history) and isinstance(message := history[cut], ModelRequest):
                    submitted = editable_input(request_input_content(message))
                if archive is not None:
                    archive = await crop_display_archive(self._store.objects, archive, turn_key)
                    if archive is None:
                        raise ThreadError(
                            "This message has an ambiguous transcript boundary.", code="thread_branch_stale"
                        )
            else:
                raise ThreadError("This message no longer has a usable history boundary.", code="thread_branch_stale")
            if attachment_ids and (submitted is None or not set(attachment_ids) <= submitted.attachment_ids):
                raise ThreadError(
                    "The replacement references an attachment outside this input.", code="run_input_invalid"
                )
            return MessageEditTarget(thread, ref, saved, history, cut, active.receipt_id if active else None, archive)

    async def prepare_message_rewind(self, target: MessageEditTarget, stopped_at: ObjectRef | None) -> MessageRewind:
        thread_id = target.thread.thread_id
        async with checkpoint_lock(self._store.layout.root, thread_id):
            thread = await self._fork_source(thread_id)
            if (
                thread.archived
                or thread.configuration.version != target.thread.configuration.version
                or (
                    target.receipt_id is None
                    and (
                        thread.continuation != target.thread.continuation
                        or thread.last_execution != target.thread.last_execution
                    )
                )
                or (
                    target.receipt_id is not None
                    and (
                        thread.last_execution is None
                        or thread.last_execution.status not in {"completed", "suspended", "failed", "cancelled"}
                        or thread.last_execution.execution_id != target.receipt_id
                        or thread.continuation != stopped_at
                    )
                )
            ):
                raise ThreadError("Conversation history changed. Reopen the message.", code="thread_branch_stale")
            selected = thread.continuation or thread.initial_state
            if selected == target.saved_ref:
                stored = target.saved
            elif thread.continuation is not None:
                stored = await self._read_branch_continuation(thread_id, thread.continuation)
            else:
                stored = await self._store.objects.read_model(thread.initial_state, StoredThreadInitialState)
            if stored.harness_state.thread_id != thread_id:
                raise ThreadError(
                    "The selected state belongs to another Thread.", code="thread_continuation_incompatible"
                )
            acp_state = None
            if isinstance(thread.configuration.agent_source, AcpAgentSource):
                saved_acp = await self._store.threads.acp_state(thread_id)
                if saved_acp is not None:
                    prior = AcpSessionState.model_validate_json(saved_acp)
                    acp_state = AcpSessionState(
                        digest=prior.digest,
                        options_scope=prior.options_scope,
                        thread_id=thread_id,
                        prompted=False,
                        commands=prior.commands,
                        options=prior.options,
                        option_labels=prior.option_labels,
                        display_option_ids=prior.display_option_ids,
                        explicit_options=prior.explicit_options,
                    )
        state, excerpt, _ = await to_thread.run_sync(branch_prefix, target.history, target.cut, stored.harness_state)
        if (
            target.cut == 0
            and target.display is not None
            and (target.display.prefix_digest or target.display.tail.items)
        ):
            display = await read_display(self._store.objects, target.display)
            turns = await to_thread.run_sync(display_turns, display)
            if turns:
                last = turns[-1]
                excerpt = ConversationExcerpt(
                    first_input=turns[0].preview,
                    latest_input=last.preview,
                    latest_reply=last.output_preview or "",
                    reply_kind="none"
                    if not last.output_preview
                    else "final"
                    if last.final_position is not None
                    else "progress",
                )
        return MessageRewind(
            thread,
            state,
            excerpt,
            target.display,
            stored.run_composition if isinstance(stored, Continuation) else None,
            acp_state,
        )

    async def select_message_rewind(
        self,
        rewind: MessageRewind,
        composition: ObjectRef,
        *,
        edit_prompt: tuple[ThreadExecution, SubmittedPrompt] | None = None,
    ) -> Thread:
        replacement = Continuation(
            harness_release=harness_version,
            run_composition=composition,
            harness_state=rewind.state,
            display=rewind.display,
            excerpt=rewind.excerpt,
            created_at=datetime.now(UTC),
        )
        read_model = await to_thread.run_sync(project_continuation, replacement)
        thread_id = rewind.thread.thread_id
        async with checkpoint_lock(self._store.layout.root, thread_id):
            published = await publish_continuation(self._store.objects, replacement)
            thread = await self._store.threads.select_continuation(
                thread_id=thread_id,
                expected=rewind.thread.continuation,
                replacement=published,
                read_model=read_model,
                excerpt=rewind.excerpt,
                clear_compaction=True,
                clear_external=True,
                edit_source=rewind.thread,
                edit_prompt=edit_prompt,
                clear_acp_state=True,
                acp_state_json=rewind.acp_state.model_dump_json() if rewind.acp_state is not None else None,
            )
            await self._store.publish_work(thread_id, published, rewind.state)
            return thread

    async def fork(
        self,
        thread_id: str,
        *,
        files: ThreadFiles,
        local_roots: tuple[str, ...] | None = None,
        default_environment: str | None = None,
        branch: BranchRequest | None = None,
        active: MessageBranchSource | None = None,
    ) -> Thread:
        """Copy the saved continuation, or start fresh from a selected message prefix."""
        async with checkpoint_lock(self._store.layout.root, thread_id):
            source = await self._fork_source(thread_id)
            if source.app_id is not None:
                raise ThreadError("App Threads cannot be copied.", code="thread_fork_unsupported")
            target = source.configuration
            if local_roots is not None:
                generation = await self._required_configuration()
                effective = await self.effective_configuration(source, generation=generation)
                target = ThreadConfiguration.model_validate(
                    {
                        **effective.model_dump(),
                        "working_directory_mode": "custom",
                        "local_roots": local_roots,
                        "default_environment": default_environment,
                    }
                )
                _validate_configuration(generation, target, root=True)
            branch_source = active.thread if active else source
            ref = branch_source.continuation or branch_source.initial_state
            if branch and self._source_id(ref) != branch.expected_continuation_id:
                raise ThreadError("Conversation history changed. Reopen the message.", code="thread_branch_stale")
            baseline = await self._store.objects.read_model(source.initial_state, StoredThreadInitialState)
            excerpt = source.excerpt
            attachments = None
            stored = None
            if branch:
                points, _, _ = await self._branch_boundaries(branch_source, ref, active.continuing if active else False)
                selected = points.get((branch.turn_key, branch.side))
                if selected is None:
                    raise ThreadError(
                        "This message no longer has a usable history boundary.", code="thread_branch_stale"
                    )
                state, excerpt, attachments = await to_thread.run_sync(branch_prefix, *selected)
                initial_state = state
            else:
                stored = (
                    await self._read_branch_continuation(thread_id, ref, include_display=True)
                    if ref.object_kind is ObjectKind.continuation
                    else baseline
                )
                if stored.harness_state.thread_id != thread_id:
                    raise ThreadError(
                        "The selected state belongs to another Thread.", code="thread_continuation_incompatible"
                    )
                state = self._strip_acp_state(await to_thread.run_sync(stored.harness_state.fork))
                initial_state = (
                    self._strip_acp_state(
                        await to_thread.run_sync(lambda: baseline.harness_state.fork(thread_id=state.thread_id))
                    )
                    if source.continuation is not None
                    else state
                )
            acp_state = None
            if isinstance(source.configuration.agent_source, AcpAgentSource):
                saved_acp = await self._store.threads.acp_state(thread_id)
                current = await self._configurations.current()
                resource = current.acp_agents.get(source.configuration.agent_source.id) if current is not None else None
                if saved_acp is not None and resource is not None:
                    prior_acp = AcpSessionState.model_validate_json(saved_acp)
                    acp_state = AcpSessionState(
                        digest=acp_options_scope(
                            resource, self.acp_workspace(await self.effective_configuration(source, generation=current))
                        ),
                        thread_id=state.thread_id,
                        prompted=False,
                        commands=prior_acp.commands,
                        options=prior_acp.options,
                        option_labels=prior_acp.option_labels,
                        display_option_ids=prior_acp.display_option_ids,
                        explicit_options=prior_acp.explicit_options,
                    )
        now = datetime.now(UTC)
        copied: Thread | None = None
        with CancelScope(shield=True):
            initial = await self._store.objects.publish_model(
                object_kind=ObjectKind.thread_initial_state,
                value=StoredThreadInitialState(harness_state=initial_state, created_at=now),
            )
            continuation = None
            read_model = None
            if branch is None and isinstance(stored, Continuation):
                replacement = stored.model_copy(update={"harness_state": state, "created_at": now})
                continuation = await publish_continuation(self._store.objects, replacement)
                read_model = await to_thread.run_sync(project_continuation, replacement)
            async with files.fork(thread_id, state.thread_id, attachments=attachments):
                copied = await self._store.threads.fork(
                    source=source,
                    target_configuration=target,
                    excerpt=excerpt,
                    historical=active is not None,
                    thread_id=state.thread_id,
                    initial_state=initial.ref,
                    continuation=continuation,
                    read_model=read_model,
                    acp_state_json=acp_state.model_dump_json() if acp_state is not None else None,
                )
            await self._store.publish_work(copied.thread_id, continuation or initial.ref, state)
        assert copied is not None
        return copied

    async def promote_coordinator(self, thread_id: str) -> bool:
        if thread_id == BOT_THREAD_ID:
            raise ThreadError("Bot is an independent instance-global root.", code="bot_thread_reserved")
        thread = await self.require_interactive(thread_id)
        if await self._store.threads.is_coordinator(thread_id):
            return False
        source = await self._required_configuration()
        if thread.configuration.project_id not in source.projects:
            raise ThreadError("The selected Project is unavailable.", code="thread_project_missing")
        clear_acp_state = False
        acp_state_json: str | None = None
        if isinstance(thread.configuration.agent_source, AcpAgentSource):
            saved_acp = await self._store.threads.acp_state(thread_id)
            if saved_acp is not None:
                clear_acp_state = True
                prior_acp = AcpSessionState.model_validate_json(saved_acp)
                resource = source.acp_agents.get(thread.configuration.agent_source.id)
                if resource is not None:
                    acp_state_json = AcpSessionState(
                        digest=acp_options_scope(
                            resource, self.acp_workspace(await self.effective_configuration(thread, generation=source))
                        ),
                        thread_id=thread_id,
                        prompted=False,
                        peer_title=prior_acp.peer_title,
                        commands=prior_acp.commands,
                        options=prior_acp.options,
                        option_labels=prior_acp.option_labels,
                        display_option_ids=prior_acp.display_option_ids,
                        explicit_options=prior_acp.explicit_options,
                    ).model_dump_json()
        return await self._store.threads.promote_coordinator(
            thread_id,
            clear_acp_state=clear_acp_state,
            acp_state_json=acp_state_json,
        )

    async def set_auto_followup(self, thread_id: str, auto_followup: bool) -> Thread:
        await self.require_interactive(thread_id)
        await self._store.threads.set_auto_followup(thread_id, auto_followup)
        return await self.get(thread_id)

    async def _create(
        self,
        *,
        configuration: ThreadConfiguration,
        title: str | None,
        thread_id: str | None = None,
        coordinator_thread_id: str | None = None,
        coordinator: bool = False,
        memory_scope: str | None = None,
        app_id: str | None = None,
        app_key: str | None = None,
        hidden: bool = False,
        acp_state: AcpSessionState | None = None,
        schedule_id: str | None = None,
        schedule_occurrence_id: str | None = None,
        promoted_draft: PromotedDraftHandoff | None = None,
        stage_before_commit: Callable[[str], AbstractAsyncContextManager[None]] | None = None,
    ) -> Thread:
        baseline = HarnessState.new(thread_id=thread_id)
        initial = await self._store.objects.publish_model(
            object_kind=ObjectKind.thread_initial_state,
            value=StoredThreadInitialState(harness_state=baseline, created_at=datetime.now(UTC)),
        )
        async with stage_before_commit(baseline.thread_id) if stage_before_commit else nullcontext():
            thread = await self._store.threads.create(
                thread_id=baseline.thread_id,
                memory_scope=memory_scope,
                app_id=app_id,
                app_key=app_key,
                hidden=hidden,
                schedule_id=schedule_id,
                schedule_occurrence_id=schedule_occurrence_id,
                configuration=configuration,
                initial_state=initial.ref,
                acp_state_json=acp_state.model_dump_json() if acp_state is not None else None,
                title=title,
                coordinator_thread_id=coordinator_thread_id,
                coordinator=coordinator,
                promoted_draft=promoted_draft,
            )
        if thread.thread_id == baseline.thread_id:
            await self._store.publish_work(thread.thread_id, initial.ref, baseline)
        return thread

    def acp_workspace(self, configuration: ResolvedThreadConfiguration) -> str | None:
        if configuration.environment_profile_id != FULL_CONTROL_PROFILE_ID:
            raise ThreadError(
                "Launching a local ACP executable requires the Full Control local mode.",
                code="acp_requires_native_environment",
            )
        return configuration.local_roots[0] if configuration.local_roots else None

    async def preview_creation(
        self, defaults: RootThreadDefaults | None = None, *, coordinator_thread_id: str | None = None
    ) -> ResolvedThreadConfiguration:
        return (await self.explain_creation(defaults, coordinator_thread_id=coordinator_thread_id)).configuration

    async def explain_creation(
        self, defaults: RootThreadDefaults | None = None, *, coordinator_thread_id: str | None = None
    ) -> ThreadConfigurationResolution:
        return await self.resolve_creation(await self._required_configuration(), defaults, coordinator_thread_id)

    async def resolve_creation(
        self, source: LoadedHarnessUiConfiguration, defaults: RootThreadDefaults | None, owner_id: str | None
    ) -> ThreadConfigurationResolution:
        owner_configuration = None
        if owner_id is not None:
            owner = await self.require_interactive(owner_id)
            if not await self._store.threads.is_coordinator(owner_id):
                raise ThreadError("Select an available Coordinator.", code="coordinator_worker_invalid")
            if owner.archived:
                raise ThreadError("Restore the Coordinator before adding work.", code="thread_archived")
            if (project_id := owner.configuration.project_id) is None or project_id not in source.projects:
                raise ThreadError("The Coordinator's Project is unavailable.", code="thread_project_missing")
            if defaults is not None and defaults.project_id not in (_CreationDefault.global_default, project_id):
                raise ThreadError("A worker must be in its Coordinator's Project.", code="coordinator_worker_invalid")
            defaults = replace(defaults or RootThreadDefaults(), project_id=project_id)
            owner_configuration = owner.configuration
        return resolve_thread_configuration_details(source, defaults, owner=owner_configuration)

    async def directory_owner(self, thread_id: str) -> Thread | None:
        return await directory_owner(self._store.threads, thread_id)

    async def effective_configuration(
        self, thread: Thread, *, generation: LoadedHarnessUiConfiguration | None = None
    ) -> ResolvedThreadConfiguration:
        if thread.configuration.working_directory_mode == "custom":
            return thread.configuration
        source = generation if generation is not None else await self._configurations.current()
        return await resolve_thread_working_directories(self._store.threads, thread, source)

    async def preview_mutation(
        self, source: LoadedHarnessUiConfiguration, thread: Thread, mutation: ThreadConfigurationMutation
    ) -> ResolvedThreadConfiguration:
        owner = await self.directory_owner(thread.thread_id) if _uses_owner(thread, mutation) else None
        owner_configuration = owner.configuration if owner is not None else None
        replacement = apply_configuration_mutation(source, thread, mutation, owner=owner_configuration)
        return resolve_working_directories(replacement, source, owner=owner_configuration)

    async def preview_project_defaults(
        self, thread_id: str, *, environments_only: bool = False
    ) -> ProjectDefaultsPreview:
        thread = await self.require_interactive(thread_id)
        if thread.parent_thread_id is not None:
            raise ThreadError("Child Threads are managed through their parent execution.", code="child_thread_scoped")
        source = await self._required_configuration()
        project = source.projects.get(thread.configuration.project_id or "")
        if project is None:
            raise ThreadError("The Thread has no available Project.", code="thread_project_missing")
        if environments_only:
            patch = ProjectDefaultsPatch(
                working_directory_mode="project",
                environment_profile_id=(
                    project.defaults.environment_profile
                    or source.document.defaults.environment_profile
                    or FULL_CONTROL_PROFILE_ID
                ),
            )
        else:
            patch = project_defaults_patch(project.defaults)
        current = await self.effective_configuration(thread, generation=source)
        replacement = (
            current
            if patch.is_empty
            else await self.preview_mutation(
                source, thread, ThreadConfigurationMutation(expected_version=thread.configuration.version, patch=patch)
            )
        )
        digest = canonical_digest(project.defaults)
        if patch.working_directory_mode == "project":
            digest = canonical_digest(
                {
                    "defaults": None if environments_only else project.defaults.model_dump(mode="json"),
                    "directories": project_working_directories(project).model_dump(mode="json"),
                    "patch": patch.model_dump(mode="json", exclude_unset=True),
                }
            )
        return ProjectDefaultsPreview(
            thread_id=thread_id,
            project_id=project.id,
            defaults_digest=digest,
            expected_version=thread.configuration.version,
            patch=patch,
            current=current,
            replacement=replacement,
        )

    async def apply_project_defaults(
        self, *, thread_id: str, expected_version: int, defaults_digest: str, environments_only: bool = False
    ) -> Thread:
        preview = await self.preview_project_defaults(thread_id, environments_only=environments_only)
        if preview.expected_version != expected_version or preview.defaults_digest != defaults_digest:
            raise ThreadError(
                "Project defaults or Thread configuration changed; preview again.", code="project_defaults_stale"
            )
        if preview.patch.is_empty:
            raise ThreadError("The Project specifies no defaults to apply.", code="project_defaults_empty")
        return await self.update_configuration(
            thread_id=thread_id,
            mutation=ThreadConfigurationMutation(expected_version=expected_version, patch=preview.patch),
            notify=False,
        )

    async def get(self, thread_id: str) -> Thread:
        thread = await self._store.threads.get(thread_id)
        if thread is None:
            raise ThreadError("Thread does not exist.", code="thread_missing")
        return thread

    async def clear_context(self, *, thread_id: str, expected_continuation_id: str) -> None:
        """Replace root Agent state while retaining inspection history and Environment state.

        The App serializes this command with root admission. Immutable publication
        precedes the ordinary compare-and-select, so failures retain the old head.
        """
        thread = await self.require_interactive(thread_id)
        if thread.parent_thread_id is not None:
            raise ThreadError("Child Threads are managed through their parent execution.", code="child_thread_scoped")
        if thread.archived:
            raise ThreadError("Restore this conversation before clearing context.", code="thread_archived")
        if thread.continuation is None or thread.continuation.logical_digest != expected_continuation_id:
            raise ThreadError(
                "The conversation context changed. Review it before clearing context.",
                code="thread_continuation_conflict",
            )
        stored = await self._store.read_continuation(
            thread.thread_id, thread.continuation, include_display=True, for_publication=True
        )
        previous = stored.harness_state
        if previous.thread_id != thread_id:
            raise ThreadError("The selected state belongs to another Thread.", code="thread_continuation_incompatible")
        saved = stored.display_history
        display = DisplayHistoryCollector(previous.message_history, saved).capture()
        archive = stored.display if stored.display is not None else DisplayArchive(tail=display)
        archive = await prepare_display(self._store.objects, archive)
        state = HarnessState.new(thread_id=thread_id, environment_states=previous.environment_states)
        replacement = Continuation(
            harness_release=harness_version,
            run_composition=stored.run_composition,
            harness_state=state,
            display=archive,
            excerpt=stored.excerpt,
            created_at=datetime.now(UTC),
        )
        read_model = await to_thread.run_sync(project_continuation, replacement)
        with CancelScope(shield=True):
            published = await publish_continuation(self._store.objects, replacement)
            await self._store.threads.select_continuation(
                thread_id=thread_id,
                expected=thread.continuation,
                replacement=published,
                read_model=read_model,
                activity_changed=False,
                clear_compaction=True,
                clear_external=True,
                clear_acp_state=True,
            )
            await self._store.publish_work(thread_id, published, state)

    async def edit_goal(
        self,
        *,
        thread_id: str,
        objective: str,
        expected_revision: int,
        expected_goal_id: str | None,
        expected_continuation_id: str | None,
        notify: bool,
        files: ThreadFiles,
        is_waiting: Callable[[str], bool],
        selected: Callable[[str, str, bool], None],
    ) -> tuple[ObjectRef, HarnessState, GoalState]:
        """CAS the selected inactive checkpoint without modifying its transcript or workers."""
        thread = await self.require_interactive(thread_id)
        reference = thread.continuation
        if thread.archived or reference is None:
            raise StoreConflictError("No editable Goal is selected.", code="goal_edit_conflict")
        stored = await self._store.read_continuation(thread_id, reference, include_display=True, for_publication=True)
        goal = saved_goal(stored.harness_state)
        if goal is None or goal.status not in {"waiting", "suspended"}:
            raise StoreConflictError("No editable Goal is selected.", code="goal_edit_conflict")
        if (
            (expected_continuation_id is not None or goal.status == "waiting")
            and expected_continuation_id != reference.logical_digest
        ) or (goal.status == "waiting" and not is_waiting(reference.logical_digest)):
            raise StoreConflictError("The selected Goal changed. Reload it before saving.", code="goal_edit_conflict")
        if notify and goal.status != "waiting":
            raise StoreConflictError("Only a waiting Goal can be notified.", code="goal_edit_conflict")
        goal = revised_goal(goal, objective, expected_revision=expected_revision, expected_goal_id=expected_goal_id)
        goal = await project_goal(goal, files, thread_id)
        state = await to_thread.run_sync(with_goal, stored.harness_state, goal)
        replacement = stored.model_copy(update={"harness_state": state})
        read_model = await to_thread.run_sync(project_continuation, replacement)
        with CancelScope(shield=True):
            published = await publish_continuation(self._store.objects, replacement)
            await self._store.threads.select_continuation(
                thread_id=thread_id,
                expected=reference,
                replacement=published,
                read_model=read_model,
                activity_changed=False,
            )
            selected(reference.logical_digest, published.logical_digest, goal.status == "waiting")
        return published, state, goal

    async def cancel_goal(
        self, *, thread_id: str, expected_continuation_id: str, selected: Callable[[], None]
    ) -> tuple[ObjectRef, HarnessState]:
        """Select a continuation with only its Goal changed, under the App's inactive fence."""
        thread = await self.require_interactive(thread_id)
        reference = thread.continuation
        if (
            thread.archived
            or reference is None
            or reference.logical_digest != expected_continuation_id
            or thread_id not in await self._store.threads.coordinators((thread_id,))
        ):
            raise StoreConflictError("The selected Goal is no longer waiting.", code="goal_cancel_conflict")
        stored = await self._store.read_continuation(thread_id, reference, include_display=True, for_publication=True)
        goal = saved_goal(stored.harness_state)
        if goal is None or goal.status != "waiting":
            raise StoreConflictError("The selected Goal is no longer waiting.", code="goal_cancel_conflict")
        state = await to_thread.run_sync(
            with_goal, stored.harness_state, goal.model_copy(update={"status": "cancelled"})
        )
        replacement = stored.model_copy(update={"harness_state": state})
        read_model = await to_thread.run_sync(project_continuation, replacement)
        with CancelScope(shield=True):
            published = await publish_continuation(self._store.objects, replacement)
            await self._store.threads.select_continuation(
                thread_id=thread_id,
                expected=reference,
                replacement=published,
                read_model=read_model,
                activity_changed=False,
            )
            selected()
        return published, state

    async def cancel_schedule_decision(self, occurrence: OccurrenceView) -> None:
        """Close the exact suspended checkpoint without executing a tool or the model. Caller fences admission."""
        assert occurrence.thread_id is not None
        thread = await self._store.threads.get(occurrence.thread_id)
        if thread is None or (execution := thread.last_execution) is None:
            return
        reference = thread.continuation
        if (
            execution.execution_id != occurrence.receipt_id
            or execution.schedule_origin != occurrence.origin
            or reference is None
            or reference.logical_digest != occurrence.continuation_digest
        ):
            return
        stored = await self._store.read_continuation(
            thread.thread_id, reference, include_display=True, for_publication=True
        )
        requests = stored.deferred_requests
        if requests is None and stored.accepted_input is not None:
            requests = stored.accepted_input.requests
        if requests is None:
            return

        def close() -> tuple[Continuation, ThreadReadModel]:
            assert requests is not None
            parts = [
                ToolReturnPart(
                    call.model_call.tool_name,
                    "The owner cancelled the Schedule.",
                    call.model_call.tool_call_id,
                    outcome="denied",
                )
                for call in (*requests.approvals, *requests.calls)
            ]
            history = stored.harness_state.message_history
            # Keep the transcript and close unanswered tool calls for the next ordinary prompt.
            replied = {part.tool_call_id for msg in history for part in msg.parts if isinstance(part, ToolReturnPart)}
            remaining = [part for part in parts if part.tool_call_id not in replied]
            state = stored.harness_state.model_copy(
                update={
                    "message_history_json": encode_messages((*history, ModelRequest(parts=remaining)))
                    if remaining
                    else encode_messages(history)
                }
            )
            replacement = stored.model_copy(
                update={"harness_state": state, "deferred_requests": None, "accepted_input": None}
            )
            return replacement, project_continuation(replacement)

        replacement, read_model = await to_thread.run_sync(close)
        published = await publish_continuation(self._store.objects, replacement)
        await self._store.threads.select_continuation(
            thread_id=thread.thread_id,
            expected=reference,
            replacement=published,
            read_model=read_model,
            activity_changed=False,
        )

    async def require_deletable(self, thread_id: str, *, schedule_cleanup: bool = False) -> Thread:
        thread = await self.require_interactive(thread_id)
        if thread.schedule_id is not None and not schedule_cleanup:
            raise ThreadError("Manage generated chats from Schedules.", code="schedule_thread_owned")
        if schedule_cleanup and (
            thread.schedule_id is None
            or (thread.read_model is not None and thread.read_model.deferred_requests is not None)
        ):
            raise ThreadError("This chat is not eligible for schedule cleanup.", code="schedule_thread_busy")
        if thread_id == BOT_THREAD_ID:
            raise ThreadError("Bot is retained for the instance.", code="bot_thread_reserved")
        if thread.parent_thread_id is not None:
            raise ThreadError("Delete subagent history with its parent chat.", code="child_thread_scoped")
        if thread.configuration.agent_source.kind == "computer":
            raise ThreadError("The Live Computer Thread is reserved.", code="computer_thread_reserved")
        if thread.configuration.agent_source.kind == "live":
            raise ThreadError("The Live Thread stays available for voice sessions.", code="live_thread_reserved")
        return thread

    async def preview_deletion(
        self,
        thread_id: str,
        *,
        active_root_ids: Callable[[Iterable[str]], frozenset[str]],
        active_execution_ids: frozenset[str],
        busy_thread_ids: frozenset[str],
    ) -> ThreadDeletionPreview:
        await self.require_deletable(thread_id)
        state = await self._store.threads.deletion_preview(
            thread_id,
            active_root_ids=active_root_ids,
            active_execution_ids=active_execution_ids,
            busy_thread_ids=busy_thread_ids,
        )
        return ThreadDeletionPreview(
            thread_id=state.thread_id,
            expected_version=state.expected_version,
            role=state.role,
            worker_count=state.worker_count,
            archived_worker_count=state.archived_worker_count,
            active_count=state.active_count,
            active_worker_count=state.active_worker_count,
            active_items=tuple(
                ThreadDeletionActiveItem(
                    thread_id=item.thread_id,
                    title=item.title,
                    role=item.role,
                    archived=item.archived,
                    active_root=item.active_root,
                    active_subagents=item.active_subagents,
                    active_tools=item.active_tools,
                )
                for item in state.active_items
            ),
            workers_digest=state.workers_digest,
        )

    async def delete(
        self,
        thread_id: str,
        *,
        expected_version: int,
        active_execution_ids: frozenset[str],
        busy_thread_ids: frozenset[str],
        delete_workers: bool = False,
        workers_digest: str | None = None,
        fenced_worker_ids: frozenset[str] = frozenset(),
        schedule_cleanup: bool = False,
        retention: tuple[RetentionSweep, RetentionPlan] | None = None,
    ) -> DeletedThreadFamily:
        async with AsyncExitStack() as locks:
            for root_id in sorted({thread_id, *fenced_worker_ids}):
                await locks.enter_async_context(checkpoint_lock(self._store.layout.root, root_id))
            await self.require_deletable(thread_id, schedule_cleanup=schedule_cleanup)
            return await self._store.threads.delete(
                thread_id,
                expected_version=expected_version,
                active_execution_ids=active_execution_ids,
                busy_thread_ids=busy_thread_ids,
                delete_workers=delete_workers,
                workers_digest=workers_digest,
                fenced_worker_ids=fenced_worker_ids,
                retention=retention,
            )

    async def mark_unread(self, thread_id: str) -> None:
        thread = await self.require_interactive(thread_id)
        if thread.parent_thread_id is not None:
            raise ThreadError("Child Threads are managed through their parent execution.", code="child_thread_scoped")
        if await self._store.threads.worker_owners((thread_id,)):
            raise ThreadError("Mark the Coordinator unread rather than its workers.", code="worker_unread_unsupported")
        await self._store.threads.mark_unread(thread_id)

    async def update_metadata(
        self,
        *,
        thread_id: str,
        mutation: ThreadMetadataMutation,
    ) -> Thread:
        thread = await self.require_interactive(thread_id)
        if thread.parent_thread_id is not None:
            raise ThreadError("Child Threads are managed through their parent execution.", code="child_thread_scoped")
        patch = mutation.patch
        if thread.schedule_id is not None and patch.model_fields_set & {"archived", "pinned"}:
            raise ThreadError("Manage generated chats from Schedules.", code="schedule_thread_owned")
        if thread_id == BOT_THREAD_ID and (
            patch.archived or "title" in patch.model_fields_set or "pinned" in patch.model_fields_set
        ):
            raise ThreadError("Bot keeps its global identity and remains available.", code="bot_thread_reserved")
        if thread.configuration.agent_source.kind == "computer":
            raise ThreadError("The Live Computer Thread is reserved.", code="computer_thread_reserved")
        if thread.configuration.agent_source.kind == "live" and (patch.archived or "pinned" in patch.model_fields_set):
            raise ThreadError("The Live Thread stays available for voice sessions.", code="live_thread_reserved")
        if "starred" in patch.model_fields_set and await self._store.threads.worker_owners((thread_id,)):
            raise ThreadError("Star the Coordinator rather than its workers.", code="worker_star_unsupported")
        if "pinned" in patch.model_fields_set and await self._store.threads.worker_owners((thread_id,)):
            raise ThreadError("Pin the Coordinator rather than its workers.", code="worker_pin_unsupported")
        title = patch.title if "title" in patch.model_fields_set else thread.title
        archived = patch.archived if "archived" in patch.model_fields_set else thread.archived
        assert archived is not None
        return await self._store.threads.update_metadata(
            thread_id=thread_id,
            expected_version=mutation.expected_version,
            title=title,
            archived=archived,
            starred=patch.starred,
            pinned=patch.pinned,
            hidden=patch.hidden,
        )

    async def update_configuration(
        self,
        *,
        thread_id: str,
        mutation: ThreadConfigurationMutation,
        notify: bool = True,
    ) -> Thread:
        thread = await self.get(thread_id)
        source = await self._required_configuration()
        owner = await self.directory_owner(thread_id) if _uses_owner(thread, mutation) else None
        owner_configuration = owner.configuration if owner is not None else None
        replacement = apply_configuration_mutation(source, thread, mutation, owner=owner_configuration)
        updated = await self._store.threads.update_configuration(
            thread_id=thread_id,
            expected_version=mutation.expected_version,
            replacement=replacement,
        )
        if notify:
            await self.notify_configuration_changed(thread, updated)
        return updated

    async def notify_configuration_changed(self, previous: Thread, updated: Thread) -> None:
        if self._directories_changed is None:
            return
        source = await self._required_configuration()
        try:
            before = await self.effective_configuration(previous, generation=source)
        except ThreadError:
            before = None
        after = await self.effective_configuration(updated, generation=source)
        changed = before is None or before.directory_values() != after.directory_values()
        profile_changed = before is not None and before.environment_profile_id != after.environment_profile_id
        if changed or profile_changed:
            await self._directories_changed(
                updated.thread_id, before is None or before.local_roots != after.local_roots, changed
            )

    async def _required_configuration(self) -> LoadedHarnessUiConfiguration:
        source = await self._configurations.current()
        if source is None:
            raise ThreadError(
                "No accepted Harness UI configuration is selected.",
                code="configuration_not_accepted",
            )
        return source


def _uses_owner(thread: Thread, mutation: ThreadConfigurationMutation) -> bool:
    return "coordinator" in (thread.configuration.working_directory_mode, mutation.patch.working_directory_mode)


def apply_configuration_mutation(
    source: LoadedHarnessUiConfiguration,
    thread: Thread,
    mutation: ThreadConfigurationMutation,
    *,
    owner: ThreadConfiguration | None = None,
) -> ThreadConfiguration:
    """Validate the next configuration without persisting it."""
    if thread.app_id is not None:
        raise ThreadError("Configure the App executor in App Plugins settings.", code="app_thread_reserved")
    if thread.configuration.agent_source.kind in {"live", "computer", "bot"}:
        kind = thread.configuration.agent_source.kind
        raise ThreadError(
            f"Configure the built-in executor in {kind.title()} settings.", code=f"{kind}_thread_reserved"
        )
    if thread.configuration.version != mutation.expected_version:
        raise ThreadError("Thread configuration version changed; read it again.", code="thread_configuration_conflict")
    current = thread.configuration
    patch = mutation.patch
    replacement = patch.apply(current)
    if "model_controls" not in patch.model_fields_set and (
        current.agent_source != replacement.agent_source or current.default_model_id != replacement.default_model_id
    ):
        replacement = replacement.model_copy(update={"model_controls": ModelControlSelection()})
    if owner is not None and replacement.project_id != owner.project_id:
        raise StoreConflictError(
            "A Coordinator worker cannot move to another Project.", code="coordinator_worker_project_locked"
        )
    clearing_project = replacement.project_id is None and current.working_directory_mode == "project"
    if patch.working_directory_mode == "custom" or patch.model_fields_set & DIRECTORY_FIELDS:
        directories = WorkingDirectories().directory_values()
        if not clearing_project and not patch.model_fields_set >= DIRECTORY_FIELDS:
            try:
                directories = resolve_working_directories(current, source, owner=owner).directory_values()
            except ThreadError:
                if not patch.model_fields_set >= DIRECTORY_FIELDS - {"browser_bindings"}:
                    raise
        replacement = replacement.model_copy(
            update={
                **directories,
                **{name: getattr(patch, name) for name in patch.model_fields_set & DIRECTORY_FIELDS},
                "working_directory_mode": "custom",
            }
        )
    elif clearing_project and patch.working_directory_mode is None:
        replacement = replacement.model_copy(
            update={**WorkingDirectories().directory_values(), "working_directory_mode": "custom"}
        )
    elif replacement.working_directory_mode != "custom":
        replacement = replacement.model_copy(update=WorkingDirectories(browser_bindings=()).directory_values())
    if replacement.working_directory_mode != "custom" and replacement.project_id is None:
        raise ThreadError("Following working directories requires a Project.", code="thread_directory_source_invalid")
    if thread.parent_thread_id is not None and replacement.working_directory_mode != "custom":
        raise ThreadError("Child Threads own their working directories.", code="thread_directory_source_invalid")
    if mutation.patch.agent_source is not None and isinstance(replacement.agent_source, AcpAgentSource):
        replacement = replacement.model_copy(update={"default_model_id": None})
    if thread.thread_id == BOT_THREAD_ID and replacement.project_id is not None:
        raise ThreadError("Bot belongs to the instance, not a Project.", code="bot_thread_reserved")
    replacement = ThreadConfiguration.model_validate(replacement.model_dump())
    effective = resolve_working_directories(replacement, source, owner=owner)
    _validate_configuration(source, effective, root=thread.parent_thread_id is None)
    if isinstance(effective.agent_source, AcpAgentSource) and (
        effective.environment_profile_id != FULL_CONTROL_PROFILE_ID
    ):
        raise ThreadError(
            "Launching a local ACP executable requires the Full Control local mode.",
            code="acp_requires_native_environment",
        )
    return replacement


def configured_agent_source(agent_id: str) -> AgentResourceSource | AcpAgentSource:
    return AcpAgentSource(id=agent_id) if agent_id.startswith("acp-") else AgentResourceSource(id=agent_id)


def project_defaults_patch(defaults: ProjectDefaults) -> ProjectDefaultsPatch:
    values: dict[str, object] = {}
    if defaults.agent is not None:
        values["agent_source"] = configured_agent_source(defaults.agent)
        if isinstance(values["agent_source"], AcpAgentSource):
            values["default_model_id"] = None
    for name, value in (
        ("environment_profile_id", defaults.environment_profile),
        ("harness_plugin_ids", defaults.harness_plugins),
        ("environment_run_extension_ids", defaults.environment_run_extensions),
        ("mcp_server_ids", defaults.mcp_servers),
    ):
        if value is not None:
            values[name] = value
    if (
        defaults.environment_bindings is not None
        or defaults.default_environment is not None
        or defaults.browser_bindings is not None
    ):
        values["working_directory_mode"] = "project"
    return ProjectDefaultsPatch.model_validate(values)


def resolve_thread_configuration(
    source: LoadedHarnessUiConfiguration, defaults: RootThreadDefaults | None = None
) -> ResolvedThreadConfiguration:
    """Resolve every creation surface through the same ordered, per-axis defaults."""
    return resolve_thread_configuration_details(source, defaults).configuration


def resolve_thread_configuration_details(
    source: LoadedHarnessUiConfiguration,
    defaults: RootThreadDefaults | None = None,
    *,
    owner: ThreadConfiguration | None = None,
) -> ThreadConfigurationResolution:
    requested = defaults or RootThreadDefaults()
    global_defaults = source.document.defaults
    project_id = global_defaults.project if isinstance(requested.project_id, _CreationDefault) else requested.project_id
    if project_id is not None and project_id not in source.projects:
        raise ThreadError("The selected Project is unavailable.", code="thread_project_missing")
    project = ProjectDefaults() if project_id is None else source.projects[project_id].defaults
    agent_id, agent_origin = _first_selection(
        (requested.agent_id, "explicit"), (project.agent, "project"), (global_defaults.agent, "global")
    )
    if agent_id is None:
        raise ThreadError("A root Thread requires an available Agent.", code="thread_agent_missing")
    agent_source = configured_agent_source(agent_id)
    agent = (source.acp_agents if isinstance(agent_source, AcpAgentSource) else source.agents).get(agent_id)
    if agent is None:
        raise ThreadError("A root Thread requires an available Agent.", code="thread_agent_missing")
    environment, environment_origin = _first_selection(
        (requested.environment_profile_id, "explicit"),
        (project.environment_profile, "project"),
        (global_defaults.environment_profile, "global"),
        (FULL_CONTROL_PROFILE_ID, "builtin"),
    )
    bindings, bindings_origin = _first_selection(
        (requested.environment_bindings, "explicit"), (project.environment_bindings, "project"), ((), "builtin")
    )
    browser_bindings, browser_origin = _first_selection(
        (requested.browser_bindings, "explicit"),
        (project.browser_bindings, "project"),
        (DEFAULT_BROWSER_BINDINGS, "builtin"),
    )
    if isinstance(requested.default_environment, _CreationDefault):
        default_environment, default_origin = _first_selection(
            (project.default_environment, "project"), (None, "builtin")
        )
    else:
        default_environment, default_origin = requested.default_environment, "explicit"
    plugins, plugins_origin = _first_selection(
        (requested.harness_plugin_ids, "explicit"),
        (project.harness_plugins, "project"),
        (agent.harness_plugins if isinstance(agent, AgentResource) else None, "agent"),
        (global_defaults.harness_plugins, "global"),
    )
    extensions, extensions_origin = _first_selection(
        (requested.environment_run_extension_ids, "explicit"),
        (project.environment_run_extensions, "project"),
        (global_defaults.environment_run_extensions, "global"),
    )
    mcp, mcp_origin = _first_selection(
        (requested.mcp_server_ids, "explicit"),
        (project.mcp_servers, "project"),
        (agent.mcp_servers, "agent"),
        (global_defaults.mcp_servers, "global"),
    )
    assert environment is not None and plugins is not None and extensions is not None and mcp is not None
    roots, roots_origin = _first_selection(
        (requested.local_roots, "explicit"),
        (None if project_id is None else tuple(root.path for root in source.projects[project_id].roots), "project"),
        ((), "builtin"),
    )
    explicit_directories = (
        requested.local_roots is not None
        or requested.environment_bindings is not None
        or requested.browser_bindings is not None
        or not isinstance(requested.default_environment, _CreationDefault)
    )
    mode: WorkingDirectoryMode = "custom"
    if owner is not None:
        effective_owner = resolve_working_directories(owner, source)
        if requested.local_roots is None:
            roots, roots_origin = effective_owner.local_roots, "coordinator"
        if requested.environment_bindings is None:
            bindings, bindings_origin = effective_owner.environment_bindings, "coordinator"
        if isinstance(requested.default_environment, _CreationDefault):
            default_environment, default_origin = effective_owner.default_environment, "coordinator"
        if requested.browser_bindings is None:
            browser_bindings, browser_origin = effective_owner.browser_bindings, "coordinator"
        if not explicit_directories:
            mode = "coordinator"
    elif project_id is not None and not explicit_directories:
        mode = "project"
    configuration = ResolvedThreadConfiguration(
        version=1,
        working_directory_mode=mode,
        local_roots=roots or (),
        project_id=project_id,
        agent_source=agent_source,
        default_model_id=requested.default_model_id,
        private_network_access=requested.private_network_access,
        model_controls=requested.model_controls,
        environment_profile_id=environment,
        environment_bindings=bindings or (),
        default_environment=default_environment,
        browser_bindings=DEFAULT_BROWSER_BINDINGS if browser_bindings is None else browser_bindings,
        harness_plugin_ids=plugins,
        environment_run_extension_ids=extensions,
        mcp_server_ids=mcp,
    )
    _validate_configuration(source, configuration, root=True)
    return ThreadConfigurationResolution(
        configuration=configuration,
        provenance=ConfigurationProvenance(
            project_id="global" if isinstance(requested.project_id, _CreationDefault) else "explicit",
            agent_source=agent_origin,
            default_model_id="explicit" if requested.default_model_id is not None else "agent",
            model_controls="explicit" if not requested.model_controls.is_empty() else "agent",
            local_roots=roots_origin,
            environment_profile_id=environment_origin,
            environment_bindings=bindings_origin,
            default_environment=default_origin,
            browser_bindings=browser_origin,
            harness_plugin_ids=plugins_origin,
            environment_run_extension_ids=extensions_origin,
            mcp_server_ids=mcp_origin,
        ),
    )


def _first_selection[T](*candidates: tuple[T | None, ConfigurationOrigin]) -> tuple[T | None, ConfigurationOrigin]:
    for value, origin in candidates:
        if value is not None:
            return value, origin
    return None, candidates[-1][1]


def check_thread_model_controls(source: LoadedHarnessUiConfiguration, value: ResolvedThreadConfiguration) -> None:
    if value.model_controls.is_empty():
        return
    agent = source.agents.get(value.agent_source.id) if value.agent_source.kind == "agent" else None
    model_id = value.default_model_id or (agent.model if agent is not None else None)
    model = source.models.get(model_id) if model_id is not None else None
    if model is None:
        raise ThreadError(
            "Saved model controls require an available Native Model.", code="thread_model_controls_invalid"
        )
    try:
        validate_model_controls(model.route, model.settings, value.model_controls)
    except CompositionError as error:
        raise ThreadError(
            f"Saved controls are incompatible with Model {model.name}: {error}", code="thread_model_controls_invalid"
        ) from error


def _validate_configuration(
    source: LoadedHarnessUiConfiguration,
    value: ResolvedThreadConfiguration,
    *,
    root: bool,
) -> None:
    if value.project_id is not None and value.project_id not in source.projects:
        raise ThreadError("The selected Project is unavailable.", code="thread_project_missing")
    if root and value.agent_source.kind not in {"agent", "acp_agent"}:
        raise ThreadError("A root Thread cannot select a Markdown source.", code="thread_agent_invalid")
    if value.default_model_id is not None:
        if value.agent_source.kind != "agent":
            raise ThreadError("This Agent source does not accept a Harness Model.", code="thread_model_invalid")
        if value.default_model_id not in source.models:
            raise ThreadError("The selected Thread Model is unavailable.", code="thread_model_missing")
    for binding in value.environment_bindings:
        if binding.device_id not in source.devices:
            raise ThreadError("The selected Device is unavailable.", code="thread_device_missing")
    try:
        validate_environment_selection(
            value.environment_bindings,
            value.default_environment,
            local_roots=value.local_roots,
        )
    except ValueError as error:
        raise ThreadError(str(error), code="thread_environment_invalid") from error
    match value.agent_source:
        case AgentResourceSource():
            agent_exists = value.agent_source.id in source.agents
        case AcpAgentSource():
            agent_exists = value.agent_source.id in source.acp_agents
        case _:
            agent_exists = value.agent_source.id in source.subagents
    if not agent_exists:
        raise ThreadError("The selected Agent source is unavailable.", code="thread_agent_missing")
    check_thread_model_controls(source, value)
    if (
        built_in_environment_profile(value.environment_profile_id) is None
        and value.environment_profile_id not in source.environment_profiles
    ):
        raise ThreadError(
            "The selected Environment profile is unavailable.",
            code="thread_environment_missing",
        )
    for selected, resources, code in (
        (value.harness_plugin_ids, source.harness_plugins, "thread_plugin_missing"),
        (
            value.environment_run_extension_ids,
            source.environment_run_extensions,
            "thread_run_extension_missing",
        ),
        (value.mcp_server_ids, source.mcp_servers, "thread_mcp_missing"),
    ):
        if any(item not in resources for item in selected):
            raise ThreadError("A selected Thread resource is unavailable.", code=code)


__all__ = ["RootThreadDefaults", "ThreadService"]
