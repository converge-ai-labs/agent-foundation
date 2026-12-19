"""Validated, persistent Y CRDT composer state; synchronization never submits input."""

from __future__ import annotations

import base64
import json
import re
from collections.abc import Awaitable, Callable
from datetime import UTC, datetime
from time import monotonic
from typing import Literal
from uuid import uuid4

from anyio import Event, Lock
from pycrdt import Doc, Map, Text
from pydantic import Field

from a13n_harness_ui.acp_sessions import AcpOptionSelection
from a13n_harness_ui.environment_bindings import EnvironmentSelectionPatch
from a13n_harness_ui.errors import HarnessUiError
from a13n_harness_ui.storage.drafts import StoredDraft
from a13n_harness_ui.surfaces import NewThreadDefaults, RunModelOverrides, SurfaceModel, ThreadSummary

MAX_DRAFT_BYTES = 512 * 1024
DRAFT_PRESENCE_TIMEOUT_SECONDS = 30
NEW_DRAFT_ID_PATTERN = r"^draft_[0-9a-f]{32}$"
_INLINE_ATTACHMENT = re.compile(r"\ufffc(inline-[0-9a-f-]{36})\ufffc")


class DraftSummary(SurfaceModel):
    thread_id: str
    draft_id: str
    unsent_since: datetime


class NewDraftSummary(SurfaceModel):
    draft_id: str
    project_id: str | None = None
    coordinator: bool = False
    coordinator_thread_id: str | None = None
    config_version: int = Field(ge=1)
    preview_text: str = ""
    attachment_count: int = Field(default=0, ge=0)
    unsent_since: datetime
    created_at: datetime
    updated_at: datetime


class NewDraftDetail(SurfaceModel):
    draft_id: str
    defaults: NewThreadDefaults = Field(default_factory=NewThreadDefaults)
    config_version: int = Field(ge=1)
    coordinator: bool = False
    coordinator_thread_id: str | None = None
    acp_options: AcpOptionSelection | None = None
    preview_text: str = ""
    attachment_count: int = Field(default=0, ge=0)
    unsent_since: datetime | None = None
    converted_thread_id: str | None = None
    conversion_source_id: str | None = None
    created_at: datetime
    updated_at: datetime


class NewDraftCreate(SurfaceModel):
    draft_id: str | None = Field(default=None, pattern=NEW_DRAFT_ID_PATTERN)
    expected_draft_scope: str | None = Field(default=None, min_length=1, max_length=128)
    defaults: NewThreadDefaults = Field(default_factory=NewThreadDefaults)
    coordinator: bool = False
    coordinator_thread_id: str | None = Field(default=None, min_length=1, max_length=80)
    acp_options: AcpOptionSelection | None = None
    update_base64: str | None = Field(default=None, max_length=700000)
    options_update_base64: str | None = Field(default=None, max_length=700000)


class NewDraftPatch(SurfaceModel):
    expected_version: int = Field(ge=1)
    defaults: NewThreadDefaults | None = None
    coordinator: bool | None = None
    coordinator_thread_id: str | None = Field(default=None, min_length=1, max_length=80)
    acp_options: AcpOptionSelection | None = None


class NewDraftPromoteRequest(SurfaceModel):
    expected_version: int | None = Field(default=None, ge=1)
    source_id: str | None = Field(default=None, pattern=r"^input[-_][0-9a-f]{32}$")


class NewDraftPromoted(SurfaceModel):
    draft_id: str
    thread: ThreadSummary
    created_now: bool
    conversion_source_id: str | None = None


class DraftCapture(SurfaceModel):
    """Exact synchronized input to consume only after submission is accepted."""

    draft_id: str = Field(min_length=1, max_length=100)
    update_base64: str = Field(min_length=1, max_length=700000)
    options_update_base64: str | None = Field(default=None, max_length=700000)


class DraftPresence(SurfaceModel):
    name: str = Field(default="", max_length=80)
    color: str = Field(default="#64748b", pattern=r"^#[0-9a-fA-F]{6}$")
    # Opaque base64 Y relative positions, not offsets tied to stale text.
    anchor: str | None = Field(default=None, max_length=1024)
    head: str | None = Field(default=None, max_length=1024)


class DraftCommand(SurfaceModel):
    kind: Literal["sync", "presence"]
    draft_id: str = Field(max_length=100)
    # Complete Yjs v1 update, including dependencies and deletion sets.
    # Full updates keep rejoin and rejected-update recovery stateless.
    update_base64: str | None = Field(default=None, max_length=700000)
    options_update_base64: str | None = Field(default=None, max_length=700000)
    presence: DraftPresence | None = None


class CachedInputPrediction(SurfaceModel):
    continuation_id: str = Field(min_length=1, max_length=128)
    text: str = Field(min_length=1)


class DraftFrame(SurfaceModel):
    kind: Literal["draft"] = "draft"
    draft_id: str
    participant_id: str
    update_base64: str
    options_update_base64: str | None = None
    prediction: CachedInputPrediction | None = None
    participants: dict[str, DraftPresence]
    closed: bool = False
    converted_thread_id: str | None = None


class ComposerOptions(SurfaceModel):
    mode: Literal["normal", "goal", "worktree"] = "normal"
    prediction: CachedInputPrediction | None = None


class _LegacyModelOptions(RunModelOverrides):
    agent: str | None = Field(default=None, min_length=1, max_length=128)
    effective_model: str | None = Field(default=None, min_length=1, max_length=128)


class _StoredComposerOptions(ComposerOptions):
    model: _LegacyModelOptions | None = None
    environment: EnvironmentSelectionPatch | None = None


def composer_document() -> Doc:
    return Doc({"text": Text(), "attachments": Map[str]()})


# Keep Host prediction writes distinguishable from participant run-choice history.
PREDICTION_CLIENT_ID = 1


def options_document(*, prediction: bool = False) -> Doc:
    return Doc({"options": Map()}, client_id=PREDICTION_CLIENT_ID if prediction else None)


def composer_options(document: Doc) -> ComposerOptions:
    if set(document.keys()) != {"options"}:
        raise ValueError("Composer options have only an options root.")
    # Validate legacy fields for mixed-version tabs without making them effective.
    stored = _StoredComposerOptions.model_validate_json(json.dumps(document.get("options", type=Map).to_py()))
    return ComposerOptions(mode=stored.mode, prediction=stored.prediction)


def composer_values(document: Doc) -> tuple[str, tuple[str, ...]]:
    if set(document.keys()) != {"text", "attachments"}:
        raise ValueError("A composer has only text and attachments roots.")
    text = document.get("text", type=Text)
    attachments = document.get("attachments", type=Map[str])
    if any(not isinstance(value, str) or attributes for value, attributes in text.diff()):
        raise ValueError("Composer text must be plain text.")
    prompt = str(text)
    if len(prompt) > 256 * 1024 or "\x00" in prompt:
        raise ValueError("Composer text exceeds its limit or contains NUL.")
    values = attachments.to_py()
    if any(
        not isinstance(key, str) or not 1 <= len(key) <= 100 or not isinstance(value, str) or not 1 <= len(value) <= 100
        for key, value in values.items()
    ):
        raise ValueError("A composer supports up to eight Thread attachment references.")
    # Inline registry entries survive text deletion for native undo/redo. Only
    # live tokens select input; dormant entries remain under the full CRDT cap.
    keys = [match[1] for match in _INLINE_ATTACHMENT.finditer(prompt)]
    if len(keys) > 8:
        raise ValueError("A composer supports up to eight Thread attachment references.")
    return prompt, tuple(values[key] for key in keys if key in values and values[key] not in {"pending", "failed"})


def composer_preview(document: Doc, *, max_length: int = 120) -> tuple[str, int]:
    """Extract a sanitized single-line preview and live inline attachment count."""
    prompt = str(document.get("text", type=Text))
    attachment_count = sum(1 for _ in _INLINE_ATTACHMENT.finditer(prompt))
    plain = _INLINE_ATTACHMENT.sub(" ", prompt)
    preview = ""
    for line in plain.splitlines():
        normalized = " ".join(line.split())
        if normalized:
            preview = normalized[:max_length]
            break
    return preview, attachment_count


def composer_ready_attachment_ids(document: Doc, *, limit: int = 64) -> tuple[str, ...]:
    """Return bounded ready attachment IDs (live in authored order, plus dormant undo handles)."""
    _, live = composer_values(document)
    attachments = document.get("attachments", type=Map[str]).to_py()
    seen: list[str] = []
    seen_set: set[str] = set()
    for attachment_id in live:
        if attachment_id not in seen_set:
            seen_set.add(attachment_id)
            seen.append(attachment_id)
    for key in sorted(attachments):
        value = attachments[key]
        if isinstance(value, str) and value not in {"pending", "failed"} and value not in seen_set:
            seen_set.add(value)
            seen.append(value)
            if len(seen) >= limit:
                break
    return tuple(seen[:limit])


def initial_new_draft_documents(
    update_base64: str | None, options_update_base64: str | None
) -> tuple[bytes, bytes, str, int, bool]:
    """Validate optional initial CRDT state for a brand-new pre-Thread draft."""
    document = composer_document()
    options = options_document()
    if update_base64 is not None:
        raw = base64.b64decode(update_base64, validate=True)
        if len(raw) > MAX_DRAFT_BYTES:
            raise ValueError("Shared draft exceeds 512 KiB of CRDT state.")
        document.apply_update(raw)
    if options_update_base64 is not None:
        raw_options = base64.b64decode(options_update_base64, validate=True)
        if len(raw_options) > MAX_DRAFT_BYTES:
            raise ValueError("Shared draft exceeds 512 KiB of CRDT state.")
        options.apply_update(raw_options)
    prompt, ready_attachments = composer_values(document)
    if ready_attachments:
        raise ValueError("A new draft cannot reference pre-existing attachments before uploading them.")
    if options.get("options", type=Map).get("prediction") is not None:
        raise ValueError("The Host owns the composer prediction.")
    composer_options(options)
    doc_bytes = document.get_update()
    options_bytes = options.get_update()
    if len(doc_bytes) + len(options_bytes) > MAX_DRAFT_BYTES:
        raise ValueError("Shared draft exceeds 512 KiB of CRDT state.")
    preview_text, attachment_count = composer_preview(document)
    nonempty = bool(prompt.strip())
    return doc_bytes, options_bytes, preview_text, attachment_count, nonempty


class SharedDraft:
    def __init__(
        self,
        *,
        thread_id: str = "",
        stored: StoredDraft | None = None,
        persist: Callable[[StoredDraft], Awaitable[None]] | None = None,
    ) -> None:
        self.thread_id = thread_id
        self.draft_id = stored.draft_id if stored else f"draft-{uuid4().hex}"
        self.document = composer_document()
        self.options = options_document()
        if stored:
            self.document.apply_update(stored.document_update)
            self.options.apply_update(stored.options_update)
            composer_values(self.document)
            composer_options(self.options)
        self._options_update = self.options.get_update()
        self._options_update_base64 = base64.b64encode(self._options_update).decode("ascii")
        self._persist = persist
        self._update = self.document.get_update()
        self._update_base64 = base64.b64encode(self._update).decode("ascii")
        self.unsent_since: datetime | None = stored.unsent_since if stored else None
        self.participants: dict[str, DraftPresence] = {}
        self._presence_updated: dict[str, float] = {}
        self.changed = Event()
        self.closed = False
        self.converted_thread_id: str | None = None
        self._lock = Lock()

    def _notify(self) -> None:
        self.changed.set()
        self.changed = Event()

    def attach(self) -> str:
        participant = f"participant-{uuid4().hex}"
        self.participants[participant] = DraftPresence()
        self._notify()
        return participant

    def detach(self, participant: str) -> None:
        self.participants.pop(participant, None)
        self._presence_updated.pop(participant, None)
        self._notify()

    def expire_presence(self) -> None:
        now = monotonic()
        expired = [
            key for key, updated in self._presence_updated.items() if now - updated >= DRAFT_PRESENCE_TIMEOUT_SECONDS
        ]
        for key in expired:
            self._presence_updated.pop(key)
            if key in self.participants:
                self.participants[key] = self.participants[key].model_copy(update={"anchor": None, "head": None})
        if expired:
            self._notify()

    def frame(self, participant: str, *, include_options: bool = True) -> DraftFrame:
        self.expire_presence()
        return DraftFrame(
            draft_id=self.draft_id,
            participant_id=participant,
            update_base64=self._update_base64,
            options_update_base64=self._options_update_base64 if include_options else None,
            prediction=None if include_options else self.prediction,
            participants=dict(self.participants),
            closed=self.closed,
            converted_thread_id=self.converted_thread_id,
        )

    @property
    def prediction(self) -> CachedInputPrediction | None:
        raw = self.options.get("options", type=Map).get("prediction")
        return CachedInputPrediction.model_validate(raw) if raw is not None else None

    async def set_prediction(
        self, prediction: CachedInputPrediction | None, *, admit: Callable[[], bool] | None = None
    ) -> None:
        async with self._lock:
            if self.closed or self.prediction == prediction or (admit is not None and not admit()):
                return
            options = options_document(prediction=True)
            options.apply_update(self._options_update)
            fields = options.get("options", type=Map)
            if prediction is None:
                del fields["prediction"]
            else:
                fields["prediction"] = prediction.model_dump()
            await self._publish(self.document, options, admit=admit)

    def prepare_clear(self, capture: DraftCapture, *, reset_mode: bool = False) -> tuple[bytes, bytes | None]:
        """Validate a synchronized capture without changing the shared draft."""
        if self.closed or capture.draft_id != self.draft_id:
            raise HarnessUiError("The shared draft instance changed.", code="draft_instance_conflict")
        update = base64.b64decode(capture.update_base64, validate=True)
        if len(update) > MAX_DRAFT_BYTES:
            raise ValueError("Shared draft exceeds 512 KiB of CRDT state.")
        captured = composer_document()
        captured.apply_update(update)
        if update != self._update:
            composer_values(captured)
            # A submission may consume an older acknowledged snapshot, but must not
            # introduce edits or deletions which the room has never accepted.
            merged = composer_document()
            merged.apply_update(self._update)
            before = merged.get_update()
            merged.apply_update(update)
            if merged.get_update() != before:
                raise HarnessUiError("Synchronize your edits before sending.", code="draft_not_synchronized")
        options_clear = None
        if capture.options_update_base64 is not None:
            raw_options = base64.b64decode(capture.options_update_base64, validate=True)
            selected = options_document()
            selected.apply_update(raw_options)
            if raw_options != self._options_update:
                composer_options(selected)
                combined = options_document()
                combined.apply_update(self._options_update)
                before_options = combined.get_update()
                combined.apply_update(selected.get_update())
                if combined.get_update() != before_options:
                    raise HarnessUiError("Synchronize your options before sending.", code="draft_not_synchronized")
            if reset_mode and "mode" in selected.get("options", type=Map):
                del selected.get("options", type=Map)["mode"]
                options_clear = selected.get_update()
        if self.prediction is not None:
            # Only consume the host-owned prediction present before admission.
            # A fast Run can publish its successor before this update is applied.
            captured_options = options_document(prediction=True)
            captured_options.apply_update(self._options_update)
            del captured_options.get("options", type=Map)["prediction"]
            if options_clear is not None:
                captured_options.apply_update(options_clear)
            options_clear = captured_options.get_update()
        del captured.get("text", type=Text)[:]
        return captured.get_update(), options_clear

    async def clear(self, updates: tuple[bytes, bytes | None]) -> bool:
        """Consume captured identities while preserving later and concurrent edits."""
        from anyio import to_thread

        async with self._lock:
            if self.closed:
                return False

            def apply_clear() -> tuple[Doc, Doc]:
                candidate = composer_document()
                candidate.apply_update(self._update)
                candidate.apply_update(updates[0])
                options = options_document(prediction=True)
                options.apply_update(self._options_update)
                if updates[1] is not None:
                    options.apply_update(updates[1])
                return candidate, options

            if len(self._update) + len(self._options_update) > 16384:
                candidate, options = await to_thread.run_sync(apply_clear)
            else:
                candidate, options = apply_clear()
            return await self._publish(candidate, options)

    async def _publish(self, candidate: Doc, options: Doc, *, admit: Callable[[], bool] | None = None) -> bool:
        from anyio import CancelScope

        update = candidate.get_update()
        options_update = options.get_update()
        if len(update) + len(options_update) > MAX_DRAFT_BYTES:
            raise ValueError("Shared draft exceeds 512 KiB of CRDT state.")
        was_unsent = self.unsent_since is not None
        since = self.unsent_since
        # Live tokens count even during uploads; dormant entries and options do not.
        if not str(candidate.get("text", type=Text)).strip():
            since = None
        elif since is None:
            since = datetime.now(UTC)
        # Commit and publication are one editing acknowledgment. No peer observes
        # candidate state if saving fails, or an unsaved acknowledgment on cancellation.
        with CancelScope(shield=True):
            if self._persist is not None and (update != self._update or options_update != self._options_update):
                await self._persist(
                    StoredDraft(
                        thread_id=self.thread_id,
                        draft_id=self.draft_id,
                        document_update=update,
                        options_update=options_update,
                        unsent_since=since,
                        updated_at=datetime.now(UTC),
                    )
                )
                if admit is not None and not admit():
                    # Eligibility can change while the save yields. Restore the row before exposing the draft.
                    await self._persist(
                        StoredDraft(
                            thread_id=self.thread_id,
                            draft_id=self.draft_id,
                            document_update=self._update,
                            options_update=self._options_update,
                            unsent_since=self.unsent_since,
                            updated_at=datetime.now(UTC),
                        )
                    )
                    return False
            self.document = candidate
            self.options = options
            self._options_update = options_update
            self._options_update_base64 = base64.b64encode(options_update).decode("ascii")
            self._update = update
            self._update_base64 = base64.b64encode(update).decode("ascii")
            self.unsent_since = since
            self._notify()
        return was_unsent != (self.unsent_since is not None)

    async def command(
        self,
        participant: str,
        command: DraftCommand,
        validate_attachments: Callable[[tuple[str, ...]], Awaitable[None]],
        *,
        edit_options: bool = True,
    ) -> bool:
        """Apply an edit and report a change in nonempty draft membership."""
        async with self._lock:
            was_unsent = self.unsent_since is not None
            if self.closed or participant not in self.participants or command.draft_id != self.draft_id:
                raise HarnessUiError("The shared draft instance changed.", code="draft_instance_conflict")
            if command.kind == "presence":
                if (
                    command.presence is None
                    or command.update_base64 is not None
                    or command.options_update_base64 is not None
                ):
                    raise ValueError("Presence requires only participant presentation.")
                self.participants[participant] = command.presence
                if command.presence.anchor is not None and command.presence.head is not None:
                    self._presence_updated[participant] = monotonic()
                else:
                    self._presence_updated.pop(participant, None)
            else:
                update_base64 = command.update_base64
                if update_base64 is None or command.presence is not None:
                    raise ValueError("Sync requires a complete document update.")
                from anyio import to_thread

                current_prediction = self.prediction

                def validate_sync() -> tuple[Doc, Doc, tuple[str, ...]]:
                    update = base64.b64decode(update_base64, validate=True)
                    if len(update) > MAX_DRAFT_BYTES:
                        raise ValueError("Shared draft exceeds 512 KiB of CRDT state.")
                    candidate = composer_document()
                    candidate.apply_update(self._update)
                    candidate.apply_update(update)
                    _, attachments = composer_values(candidate)
                    options = options_document()
                    options.apply_update(self._options_update)
                    if command.options_update_base64 is not None:
                        if not edit_options:
                            raise HarnessUiError(
                                "Sharing guests cannot change composer options.", code="share_forbidden"
                            )
                        options_update = base64.b64decode(command.options_update_base64, validate=True)
                        if len(options_update) > MAX_DRAFT_BYTES:
                            raise ValueError("Shared draft exceeds 512 KiB of CRDT state.")
                        options.apply_update(options_update)
                    raw_prediction = options.get("options", type=Map).get("prediction")
                    if (raw_prediction is not None and not isinstance(raw_prediction, dict)) or (
                        composer_options(options).prediction != current_prediction
                    ):
                        raise ValueError("The Host owns the composer prediction.")
                    accepted_update = candidate.get_update()
                    if len(accepted_update) > MAX_DRAFT_BYTES:
                        raise ValueError("Shared draft exceeds 512 KiB of CRDT state.")
                    return candidate, options, attachments

                if len(self._update) + len(update_base64) > 16384:
                    candidate, options, attachments = await to_thread.run_sync(validate_sync)
                else:
                    candidate, options, attachments = validate_sync()
                await validate_attachments(attachments)
                # Publish only after the entire composer has validated. Rejected
                # selections cannot partially replace the shared text.
                return await self._publish(candidate, options)
            self._notify()
            return was_unsent != (self.unsent_since is not None)

    def close(self, *, converted_thread_id: str | None = None) -> None:
        self.closed = True
        if converted_thread_id is not None:
            self.converted_thread_id = converted_thread_id
        self.participants.clear()
        self._presence_updated.clear()
        self._notify()
