from __future__ import annotations

import base64

import pytest
from a13n_harness_ui.errors import HarnessUiError
from a13n_harness_ui.shared_drafts import DraftCapture, DraftCommand, SharedDraft, composer_document, composer_values
from pycrdt import Doc, Map, Text

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]


def replica(source: Doc) -> Doc:
    result = composer_document()
    result.apply_update(source.get_update())
    return result


def sync(draft: SharedDraft, document: Doc) -> DraftCommand:
    return DraftCommand(
        kind="sync", draft_id=draft.draft_id, update_base64=base64.b64encode(document.get_update()).decode()
    )


async def valid(_attachments: tuple[str, ...]) -> None:
    pass


@pytest.mark.parametrize("clear_first", [True, False])
async def test_client_capture_clear_merges_only_seen_items(clear_first: bool) -> None:
    """No server Send version: a client-owned clone clears CRDT item identities."""
    draft = SharedDraft()
    participant = draft.attach()
    author = composer_document()
    author.get("text", type=Text).insert(0, "submitted")
    selected, extra = "inline-" + "1" * 36, "inline-" + "2" * 36
    author.get("attachments", type=Map[str])[selected] = "old-capture"
    author.get("text", type=Text).insert(len(str(author["text"])), f"\ufffc{selected}\ufffc")
    await draft.command(participant, sync(draft, author), valid)
    captured = replica(author)
    next_input = replica(author)
    next_input.get("text", type=Text).insert(3, "NEW")
    next_input.get("attachments", type=Map[str])[selected] = "new-capture"
    next_input.get("attachments", type=Map[str])[extra] = "added"
    next_input.get("text", type=Text).insert(0, f"\ufffc{extra}\ufffc\ufffc{selected}\ufffc")
    # The immutable input is read before ordinary HTTP submission. Only after
    # positive acknowledgment does this CLIENT perform its deletion transaction.
    assert composer_values(captured) == (f"submitted\ufffc{selected}\ufffc", ("old-capture",))
    with captured.transaction():
        del captured.get("text", type=Text)[:]
    for incoming in (captured, next_input) if clear_first else (next_input, captured):
        await draft.command(participant, sync(draft, incoming), valid)
    assert composer_values(draft.document) == (
        f"\ufffc{extra}\ufffc\ufffc{selected}\ufffcNEW",
        ("added", "new-capture"),
    )
    for client in (author, captured, next_input):
        client.apply_update(draft.document.get_update())
        assert composer_values(client) == composer_values(draft.document)


async def test_offline_full_replica_updates_converge_and_invalid_selection_is_atomic() -> None:
    draft = SharedDraft()
    first, second = draft.attach(), draft.attach()
    a, b = replica(draft.document), replica(draft.document)
    a.get("text", type=Text).insert(0, "你好")
    b.get("text", type=Text).insert(0, "🌍")
    await draft.command(first, sync(draft, a), valid)
    await draft.command(second, sync(draft, b), valid)
    a.apply_update(draft.document.get_update())
    b.apply_update(draft.document.get_update())
    assert str(a["text"]) == str(b["text"]) and len(str(a["text"])) == 3
    before = draft.document.get_update()
    a.get("text", type=Text).insert(0, "not accepted")
    key = "inline-" + "f" * 36
    a.get("attachments", type=Map[str])[key] = "foreign-thread-attachment"
    a.get("text", type=Text).insert(0, f"\ufffc{key}\ufffc")

    async def missing(ids: tuple[str, ...]) -> None:
        assert ids == ("foreign-thread-attachment",)
        raise ValueError("Attachment not found")

    with pytest.raises(ValueError, match="not found"):
        await draft.command(first, sync(draft, a), missing)
    assert draft.document.get_update() == before
    assert "not accepted" in str(a["text"])  # reject/unknown leaves local draft alone
    draft.detach(first)
    assert set(draft.frame(second).participants) == {second}
    draft.close()
    assert draft.frame(second).closed


@pytest.mark.parametrize("bad", [b"not a CRDT", b"\x01", b""])
async def test_malformed_updates_do_not_mutate_shared_state(bad: bytes) -> None:
    draft = SharedDraft()
    participant = draft.attach()
    with pytest.raises(ValueError):
        await draft.command(
            participant,
            DraftCommand(kind="sync", draft_id=draft.draft_id, update_base64=base64.b64encode(bad).decode()),
            valid,
        )
    assert composer_values(draft.document) == ("", ())


async def test_inline_registry_selects_live_order_and_bounds_pending_tokens() -> None:
    draft = SharedDraft()
    participant = draft.attach()
    author = composer_document()
    registry = author.get("attachments", type=Map[str])
    keys = [f"inline-{index:036x}" for index in range(12)]
    for index, key in enumerate(keys):
        registry[key] = f"attachment-{index}"
    registry[keys[1]] = "pending"
    author.get("text", type=Text).insert(0, f"before \ufffc{keys[2]}\ufffc middle \ufffc{keys[1]}\ufffc after")
    selected = []

    async def validate(ids: tuple[str, ...]) -> None:
        selected.append(ids)

    await draft.command(participant, sync(draft, author), validate)
    assert selected[-1] == ("attachment-2",)
    registry[keys[1]] = "attachment-1"
    await draft.command(participant, sync(draft, author), validate)
    assert selected[-1] == ("attachment-2", "attachment-1")
    with author.transaction():
        del author.get("text", type=Text)[:]
        author.get("text", type=Text).insert(0, "".join(f"\ufffc{key}\ufffc" for key in keys[:9]))
    before = draft.document.get_update()
    with pytest.raises(ValueError, match="eight"):
        await draft.command(participant, sync(draft, author), validate)
    assert draft.document.get_update() == before


async def test_editor_presence_expires_without_changing_draft_or_losing_names(monkeypatch):
    from a13n_harness_ui.shared_drafts import DraftPresence

    clock = 100.0
    monkeypatch.setattr("a13n_harness_ui.shared_drafts.monotonic", lambda: clock)
    draft = SharedDraft()
    first, observer = draft.attach(), draft.attach()
    author = composer_document()
    author.get("text", type=Text).insert(0, "Keep shared input")
    await draft.command(first, sync(draft, author), valid)
    before = draft.document.get_update()
    await draft.command(
        first,
        DraftCommand(
            kind="presence",
            draft_id=draft.draft_id,
            presence=DraftPresence(name="Alice", color="#2563eb", anchor="YQ==", head="Yg=="),
        ),
        valid,
    )
    changed = draft.changed
    clock += 29
    draft.expire_presence()
    assert not changed.is_set()
    assert draft.frame(observer).participants[first].head == "Yg=="
    clock += 1
    draft.expire_presence()
    assert changed.is_set()
    peer = draft.frame(observer).participants[first]
    assert peer.name == "Alice" and peer.color == "#2563eb"
    assert peer.anchor is None and peer.head is None
    assert draft.document.get_update() == before
    # Detached identities have no expiry that can later reintroduce them.
    draft.detach(first)
    clock += 30
    assert first not in draft.frame(observer).participants


async def test_unsent_membership_changes_only_after_validated_content_transitions() -> None:
    from a13n_harness_ui.shared_drafts import DraftPresence

    draft = SharedDraft()
    participant = draft.attach()
    author = composer_document()
    text = author.get("text", type=Text)
    registry = author.get("attachments", type=Map[str])
    text.insert(0, " \n")
    assert not await draft.command(participant, sync(draft, author), valid)
    assert draft.unsent_since is None
    key = "inline-00000000-0000-0000-0000-000000000000"
    registry[key] = "pending"
    # A dormant undo identity does not select input.
    assert not await draft.command(participant, sync(draft, author), valid)
    text.insert(0, f"\ufffc{key}\ufffc")
    assert await draft.command(participant, sync(draft, author), valid)
    since = draft.unsent_since
    assert since is not None
    registry[key] = "failed"
    text.insert(0, "Keep editing")
    assert not await draft.command(participant, sync(draft, author), valid)
    assert draft.unsent_since == since
    assert not await draft.command(
        participant, DraftCommand(kind="presence", draft_id=draft.draft_id, presence=DraftPresence(name="Peer")), valid
    )
    assert draft.unsent_since == since
    del text[:]

    async def reject(_attachments: tuple[str, ...]) -> None:
        raise ValueError("Rejected edit")

    with pytest.raises(ValueError, match="Rejected edit"):
        await draft.command(participant, sync(draft, author), reject)
    assert draft.unsent_since == since
    assert await draft.command(participant, sync(draft, author), valid)
    assert draft.unsent_since is None
    registry["legacy"] = "failed"
    assert not await draft.command(participant, sync(draft, author), valid)
    assert draft.unsent_since is None
    text.insert(0, f"\ufffc{key}\ufffc")
    assert await draft.command(participant, sync(draft, author), valid)
    assert draft.unsent_since is not None
    draft.detach(participant)
    assert draft.unsent_since is not None


async def test_presence_frames_reuse_validated_document_encoding(monkeypatch):
    from a13n_harness_ui.shared_drafts import DraftPresence

    draft = SharedDraft()
    first, second = draft.attach(), draft.attach()
    author = composer_document()
    author.get("text", type=Text).insert(0, "shared text")
    await draft.command(first, sync(draft, author), valid)
    accepted = draft.frame(first).update_base64

    def unexpected_encode(*args, **kwargs):
        raise AssertionError("Presence must not re-encode the document")

    with monkeypatch.context() as patch:
        patch.setattr(Doc, "get_update", unexpected_encode)
        await draft.command(
            first, DraftCommand(kind="presence", draft_id=draft.draft_id, presence=DraftPresence(name="Alice")), valid
        )
        for participant in (first, second):
            frame = draft.frame(participant)
            assert frame.update_base64 == accepted
            assert frame.participants[first].name == "Alice"
    author.get("text", type=Text).insert(0, "next ")
    await draft.command(first, sync(draft, author), valid)
    assert draft.frame(second).update_base64 != accepted


async def test_joined_draft_commands_do_not_repeat_thread_lookup_or_scratch_touch(tmp_path, monkeypatch):
    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.errors import HarnessUiError
    from a13n_harness_ui.shared_drafts import DraftPresence
    from a13n_harness_ui.thread_files import ThreadFiles
    from a13n_harness_ui.thread_service import ThreadService

    from .test_app import _settings, _write_configuration

    async with open_harness_ui_app(_settings(tmp_path), configuration_path=_write_configuration(tmp_path)) as app:
        thread = await app.create_thread()
        draft = await app.shared_draft(thread.thread_id)
        participant = draft.attach()

        async def unexpected(*args, **kwargs):
            raise AssertionError("Joined edits must not repeat join I/O")

        with monkeypatch.context() as patch:
            patch.setattr(ThreadService, "require_interactive", unexpected)
            patch.setattr(ThreadFiles, "touch", unexpected)
            author = composer_document()
            author.get("text", type=Text).insert(0, "typing")
            await app.edit_shared_draft(thread.thread_id, participant, sync(draft, author))
            command = DraftCommand(kind="presence", draft_id=draft.draft_id, presence=DraftPresence(name="Alice"))
            await app.edit_shared_draft(thread.thread_id, participant, command)
            for thread_id, participant_id in (("thread-missing", participant), (thread.thread_id, "foreign")):
                with pytest.raises(HarnessUiError, match="instance changed"):
                    await app.edit_shared_draft(thread_id, participant_id, command)
            draft.detach(participant)
            with pytest.raises(HarnessUiError, match="instance changed"):
                await app.edit_shared_draft(thread.thread_id, participant, command)


def capture(draft: SharedDraft, document: Doc) -> DraftCapture:
    return DraftCapture(draft_id=draft.draft_id, update_base64=base64.b64encode(document.get_update()).decode())


@pytest.mark.parametrize("incoming_first", [True, False])
async def test_server_consumes_only_captured_text_and_attachment_occurrences(incoming_first: bool) -> None:
    draft = SharedDraft()
    participant = draft.attach()
    authored = composer_document()
    key = "inline-" + "1" * 36
    authored.get("attachments", type=Map[str])[key] = "attachment-old"
    authored.get("text", type=Text).insert(0, f"sent你好🌍\ufffc{key}\ufffc")
    await draft.command(participant, sync(draft, authored), valid)
    captured = capture(draft, authored)
    peer = replica(authored)
    peer.get("text", type=Text).insert(0, f"NEXT\ufffc{key}\ufffc")
    peer.get("attachments", type=Map[str])[key] = "attachment-new"
    if incoming_first:
        await draft.command(participant, sync(draft, peer), valid)
    clear = draft.prepare_clear(captured)
    # Capturing does not consume anything before execution accepts the input.
    assert "sent" in str(draft.document["text"])
    changed = draft.changed
    await draft.clear(clear)
    assert changed.is_set()
    if not incoming_first:
        await draft.command(participant, sync(draft, peer), valid)
    assert composer_values(draft.document) == (f"NEXT\ufffc{key}\ufffc", ("attachment-new",))
    assert draft.unsent_since is not None
    # Late delivery from a disconnected peer cannot resurrect consumed identities.
    await draft.command(participant, sync(draft, authored), valid)
    assert composer_values(draft.document) == (f"NEXT\ufffc{key}\ufffc", ("attachment-new",))
    assert await draft.clear(clear) is False


async def test_server_capture_clear_updates_empty_membership_and_is_idempotent() -> None:
    draft = SharedDraft()
    participant = draft.attach()
    authored = composer_document()
    authored.get("text", type=Text).insert(0, "sent")
    await draft.command(participant, sync(draft, authored), valid)
    clear = draft.prepare_clear(capture(draft, authored))
    assert await draft.clear(clear) is True
    assert draft.unsent_since is None
    assert composer_values(draft.document) == ("", ())
    # The browser's acknowledgement cleanup remains safe after server consumption.
    assert await draft.clear(clear) is False
    assert draft.prepare_clear(capture(draft, authored)) == clear


@pytest.mark.parametrize("publish_successor", [False, True])
async def test_draft_clear_consumes_only_the_captured_prediction(publish_successor: bool) -> None:
    from a13n_harness_ui.shared_drafts import CachedInputPrediction

    draft = SharedDraft()
    participant = draft.attach()
    authored = composer_document()
    authored.get("text", type=Text).insert(0, "sent")
    await draft.command(participant, sync(draft, authored), valid)
    previous = CachedInputPrediction(continuation_id="previous", text="Previous suggestion")
    successor = CachedInputPrediction(continuation_id="next", text="Next suggestion")
    await draft.set_prediction(previous)
    clear = draft.prepare_clear(capture(draft, authored))
    if publish_successor:
        await draft.set_prediction(successor)
    assert await draft.clear(clear)
    assert composer_values(draft.document) == ("", ())
    assert draft.prediction == (successor if publish_successor else None)


@pytest.mark.parametrize("edit", ["insert", "delete", "attachment", "incarnation", "malformed"])
async def test_server_rejects_unsynchronized_or_invalid_capture_before_clearing(edit: str) -> None:
    draft = SharedDraft()
    participant = draft.attach()
    authored = composer_document()
    authored.get("text", type=Text).insert(0, "sent")
    await draft.command(participant, sync(draft, authored), valid)
    before = draft.document.get_update()
    if edit == "insert":
        authored.get("text", type=Text).insert(0, "not synchronized")
    elif edit == "delete":
        del authored.get("text", type=Text)[:]
    elif edit == "attachment":
        authored.get("attachments", type=Map[str])["unseen"] = "foreign"
    captured = capture(draft, authored)
    if edit == "incarnation":
        captured = captured.model_copy(update={"draft_id": "old-draft"})
    elif edit == "malformed":
        captured = captured.model_copy(update={"update_base64": "not base64!"})
    with pytest.raises((HarnessUiError, ValueError)):
        draft.prepare_clear(captured)
    assert draft.document.get_update() == before


async def test_persistence_precedes_publication_and_failures_leave_the_room_unchanged() -> None:
    saved = []
    fail = False

    async def persist(value):
        if fail:
            raise OSError("database unavailable")
        assert draft.document.get_update() != value.document_update
        saved.append(value)

    draft = SharedDraft(thread_id="thread-one", persist=persist)
    participant = draft.attach()
    authored = composer_document()
    authored.get("text", type=Text).insert(0, "saved")
    await draft.command(participant, sync(draft, authored), valid)
    assert len(saved) == 1 and saved[0].document_update == draft.document.get_update()
    before = draft.frame(participant)
    changed = draft.changed
    fail = True
    authored.get("text", type=Text).insert(0, "not acknowledged ")
    with pytest.raises(OSError, match="unavailable"):
        await draft.command(participant, sync(draft, authored), valid)
    assert draft.frame(participant) == before
    assert not changed.is_set()


async def test_shared_options_validate_atomically_and_guests_cannot_supply_option_updates() -> None:
    from a13n_harness_ui.shared_drafts import composer_options, options_document

    draft = SharedDraft()
    participant = draft.attach()
    authored = composer_document()
    authored.get("text", type=Text).insert(0, "shared")
    options = options_document()
    options.get("options", type=Map)["model"] = {"model_id": "model-one", "thinking": "high", "fast": False}
    command = sync(draft, authored).model_copy(
        update={"options_update_base64": base64.b64encode(options.get_update()).decode()}
    )
    before = draft.frame(participant)
    with pytest.raises(HarnessUiError, match="cannot change"):
        await draft.command(participant, command, valid, edit_options=False)
    assert draft.frame(participant) == before
    await draft.command(participant, command, valid)
    assert draft.options.get("options", type=Map)["model"]["thinking"] == "high"
    assert "model" not in composer_options(draft.options).model_dump()
    # Even replayed or losing option history is rejected by the separate write boundary.
    with pytest.raises(HarnessUiError, match="cannot change"):
        await draft.command(participant, command, valid, edit_options=False)
    authored.get("text", type=Text).insert(0, "guest ")
    await draft.command(participant, sync(draft, authored), valid, edit_options=False)
    assert str(draft.document["text"]) == "guest shared"
    assert draft.frame(participant, include_options=False).options_update_base64 is None
    options.get("options", type=Map)["model"] = {"thinking": "invalid"}
    before = draft.frame(participant)
    with pytest.raises(ValueError):
        await draft.command(
            participant,
            sync(draft, authored).model_copy(
                update={"options_update_base64": base64.b64encode(options.get_update()).decode()}
            ),
            valid,
        )
    assert draft.frame(participant) == before


async def test_captured_options_clear_only_the_observed_goal_choice() -> None:
    from a13n_harness_ui.shared_drafts import composer_options, options_document

    draft = SharedDraft()
    participant = draft.attach()
    authored = composer_document()
    authored.get("text", type=Text).insert(0, "send")
    options = options_document()
    options.get("options", type=Map)["mode"] = "goal"
    options.get("options", type=Map)["model"] = {"thinking": "low"}
    await draft.command(
        participant,
        sync(draft, authored).model_copy(
            update={"options_update_base64": base64.b64encode(options.get_update()).decode()}
        ),
        valid,
    )
    captured = capture(draft, authored).model_copy(
        update={"options_update_base64": base64.b64encode(options.get_update()).decode()}
    )
    clear = draft.prepare_clear(captured, reset_mode=True)
    options.get("options", type=Map)["mode"] = "goal"
    options.get("options", type=Map)["model"] = {"thinking": "high"}
    await draft.command(
        participant,
        sync(draft, authored).model_copy(
            update={"options_update_base64": base64.b64encode(options.get_update()).decode()}
        ),
        valid,
    )
    await draft.clear(clear)
    assert composer_values(draft.document) == ("", ())
    assert composer_options(draft.options).mode == "goal"
    assert draft.options.get("options", type=Map)["model"]["thinking"] == "high"
    assert "model" not in composer_options(draft.options).model_dump()


async def test_saved_composer_restarts_with_choices_and_protects_unsubmitted_attachments(tmp_path) -> None:
    import os
    import time

    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.shared_drafts import composer_options, options_document
    from a13n_harness_ui.thread_files import AttachmentUpload

    from .test_app import _settings, _write_configuration

    settings, root = _settings(tmp_path), _write_configuration(tmp_path)
    async with open_harness_ui_app(settings, configuration_path=root) as app:
        thread = await app.create_thread()
        attachment = await app.stage_thread_attachment(
            thread_id=thread.thread_id, upload=AttachmentUpload(name="draft.txt", data=b"draft")
        )
        draft = await app.shared_draft(thread.thread_id)
        draft_id = draft.draft_id
        participant = draft.attach()
        authored = composer_document()
        key = "inline-" + "a" * 36
        authored.get("attachments", type=Map[str])[key] = attachment.attachment_id
        authored.get("text", type=Text).insert(0, f"unsent\ufffc{key}\ufffc")
        options = options_document()
        options.get("options", type=Map)["model"] = {"thinking": "high", "fast": False}
        options.get("options", type=Map)["mode"] = "goal"
        await app.edit_shared_draft(
            thread.thread_id,
            participant,
            sync(draft, authored).model_copy(
                update={"options_update_base64": base64.b64encode(options.get_update()).decode()}
            ),
        )
        assert (await app.get_thread(thread.thread_id)).thread.configuration == thread.configuration
    scratch = settings.storage.data_root / "threads" / thread.thread_id / "tmp"
    old = time.time() - 4 * 86400
    os.utime(scratch, (old, old))
    async with open_harness_ui_app(settings, configuration_path=root) as app:
        assert (await app.list_unsent_drafts())[0].draft_id == draft_id
        assert thread.thread_id not in await app.prune_thread_files()
        restored = await app.shared_draft(thread.thread_id)
        assert restored.draft_id == draft_id
        assert composer_values(restored.document)[0].startswith("unsent")
        assert restored.options.get("options", type=Map)["model"]["fast"] is False
        assert composer_options(restored.options).mode == "goal"
        metadata, data = await app.read_thread_attachment(
            thread_id=thread.thread_id, attachment_id=attachment.attachment_id
        )
        assert data == b"draft" and metadata.name == "draft.txt"


async def test_draft_retention_expires_disconnected_documents_but_not_active_editors(tmp_path) -> None:
    from dataclasses import replace
    from datetime import UTC, datetime, timedelta

    from a13n_harness_ui.app import open_harness_ui_app

    from .test_app import _settings, _write_configuration

    async with open_harness_ui_app(_settings(tmp_path), configuration_path=_write_configuration(tmp_path)) as app:
        thread = await app.create_thread()
        draft = await app.shared_draft(thread.thread_id)
        participant = draft.attach()
        authored = composer_document()
        authored.get("text", type=Text).insert(0, "expires")
        await app.edit_shared_draft(thread.thread_id, participant, sync(draft, authored))
        stored = await app._store.drafts.get(thread.thread_id)
        await app._store.drafts.save(replace(stored, updated_at=datetime.now(UTC) - timedelta(days=31)))
        await app._prune_drafts()
        assert await app._store.drafts.get(thread.thread_id) is not None
        draft.detach(participant)
        await app._prune_drafts()
        assert await app._store.drafts.get(thread.thread_id) is None
        assert draft.closed
        restored = await app.shared_draft(thread.thread_id)
        assert restored.draft_id != draft.draft_id
        assert composer_values(restored.document) == ("", ())


@pytest.mark.parametrize("cancel_join", [False, True])
async def test_editor_registration_protects_draft_before_operation_exit(tmp_path, monkeypatch, cancel_join):
    from contextlib import asynccontextmanager
    from dataclasses import replace
    from datetime import UTC, datetime, timedelta

    from a13n_harness_ui.app import open_harness_ui_app
    from anyio import CancelScope, Event, create_task_group, fail_after

    from .test_app import _settings, _write_configuration

    async with open_harness_ui_app(_settings(tmp_path), configuration_path=_write_configuration(tmp_path)) as app:
        thread = await app.create_thread()
        draft = await app.shared_draft(thread.thread_id)
        participant = draft.attach()
        authored = composer_document()
        authored.get("text", type=Text).insert(0, "Keep this editor's input")
        await app.edit_shared_draft(thread.thread_id, participant, sync(draft, authored))
        draft.detach(participant)
        stored = await app._store.drafts.get(thread.thread_id)
        assert stored is not None
        await app._store.drafts.save(replace(stored, updated_at=datetime.now(UTC) - timedelta(days=31)))
        operation = app._operation
        exiting, release, finished = Event(), Event(), Event()
        scope = CancelScope()

        @asynccontextmanager
        async def pause_operation_exit():
            async with operation():
                yield
            exiting.set()
            await release.wait()

        async def join_editor():
            try:
                with scope:
                    async with app.shared_draft_editor(thread.thread_id) as (joined, editor):
                        assert joined is draft and editor in draft.participants
                        assert not draft.closed
            finally:
                finished.set()

        with monkeypatch.context() as patch, fail_after(10):
            patch.setattr(app, "_operation", pause_operation_exit)
            async with create_task_group() as group:
                group.start_soon(join_editor)
                await exiting.wait()
                # Loading has finished and the draft lock is released. Even if
                # operation cleanup suspends here, pruning must see the editor.
                assert draft.participants
                await app._prune_drafts()
                assert await app._store.drafts.get(thread.thread_id) is not None
                assert app._shared_drafts[thread.thread_id] is draft and not draft.closed
                if cancel_join:
                    scope.cancel()
                else:
                    release.set()
                await finished.wait()
        assert not draft.participants
        await app._prune_drafts()
        assert draft.closed and await app._store.drafts.get(thread.thread_id) is None


async def test_editor_waits_for_inflight_pruning_then_joins_a_live_draft(tmp_path, monkeypatch):
    from dataclasses import replace
    from datetime import UTC, datetime, timedelta

    from a13n_harness_ui.app import open_harness_ui_app
    from anyio import Event, create_task_group, fail_after, wait_all_tasks_blocked

    from .test_app import _settings, _write_configuration

    async with open_harness_ui_app(_settings(tmp_path), configuration_path=_write_configuration(tmp_path)) as app:
        thread = await app.create_thread()
        previous = await app.shared_draft(thread.thread_id)
        participant = previous.attach()
        authored = composer_document()
        authored.get("text", type=Text).insert(0, "expired")
        await app.edit_shared_draft(thread.thread_id, participant, sync(previous, authored))
        previous.detach(participant)
        stored = await app._store.drafts.get(thread.thread_id)
        assert stored is not None
        await app._store.drafts.save(replace(stored, updated_at=datetime.now(UTC) - timedelta(days=31)))
        pruning, release, joined = Event(), Event(), Event()
        prune = app._store.drafts.prune

        async def paused_prune(*, active, limit=100):
            assert thread.thread_id not in active
            pruning.set()
            await release.wait()
            return await prune(active=active, limit=limit)

        async def join_editor():
            async with app.shared_draft_editor(thread.thread_id) as (draft, editor):
                assert draft is not previous and not draft.closed
                assert editor in draft.participants
                authored = composer_document()
                authored.get("text", type=Text).insert(0, "new input")
                await app.edit_shared_draft(thread.thread_id, editor, sync(draft, authored))
                assert await app._store.drafts.get(thread.thread_id) is not None
                joined.set()

        with monkeypatch.context() as patch, fail_after(10):
            patch.setattr(app._store.drafts, "prune", paused_prune)
            async with create_task_group() as group:
                group.start_soon(app._prune_drafts)
                await pruning.wait()
                group.start_soon(join_editor)
                await wait_all_tasks_blocked()
                assert not previous.participants and not joined.is_set()
                release.set()
                await joined.wait()
        assert previous.closed


@pytest.mark.parametrize("corruption", ["content", "options", "unsupported_options"])
async def test_draft_restore_failure_preserves_saved_input_and_reports_store_error(tmp_path, corruption):
    from dataclasses import replace

    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.errors import StoreIntegrityError
    from a13n_harness_ui.shared_drafts import options_document

    from .test_app import _settings, _write_configuration

    async with open_harness_ui_app(_settings(tmp_path), configuration_path=_write_configuration(tmp_path)) as app:
        thread = await app.create_thread()
        async with app.shared_draft_editor(thread.thread_id) as (draft, editor):
            authored = composer_document()
            authored.get("text", type=Text).insert(0, "preserve saved input")
            await app.edit_shared_draft(thread.thread_id, editor, sync(draft, authored))
        stored = await app._store.drafts.get(thread.thread_id)
        assert stored is not None
        if corruption == "content":
            broken = replace(stored, document_update=b"bad")
        elif corruption == "options":
            broken = replace(stored, options_update=b"bad")
        else:
            options = options_document()
            options.get("options", type=Map)["model"] = {"thinking": "unsupported"}
            broken = replace(stored, options_update=options.get_update())
        await app._store.drafts.save(broken)
        app._shared_drafts.pop(thread.thread_id)
        with pytest.raises(StoreIntegrityError, match="stored input was preserved") as error:
            async with app.shared_draft_editor(thread.thread_id):
                pytest.fail("A corrupt saved draft must not become an empty editor")
        assert error.value.code == "draft_restore_failed"
        assert thread.thread_id not in app._shared_drafts
        assert await app._store.drafts.get(thread.thread_id) == broken


async def test_accepted_submission_returns_receipt_when_draft_cleanup_cannot_save(tmp_path, monkeypatch, caplog):
    from datetime import UTC, datetime

    from a13n_harness_ui.app import open_harness_ui_app
    from a13n_harness_ui.errors import StoreError
    from a13n_harness_ui.surfaces import RootRunReceipt

    from .test_app import _settings, _write_configuration

    async with open_harness_ui_app(_settings(tmp_path), configuration_path=_write_configuration(tmp_path)) as app:
        thread = await app.create_thread()
        draft = await app.shared_draft(thread.thread_id)
        participant = draft.attach()
        authored = composer_document()
        authored.get("text", type=Text).insert(0, "Accepted exactly once by this test")
        await app.edit_shared_draft(thread.thread_id, participant, sync(draft, authored))
        receipt = RootRunReceipt(
            receipt_id="receipt-accepted", thread_id=thread.thread_id, submitted_at=datetime.now(UTC)
        )
        admitted = []

        async def admit(**kwargs):
            admitted.append(kwargs)
            return receipt

        async def fail_save(_value):
            raise StoreError("Disk unavailable", code="draft_save_failed")

        monkeypatch.setattr(app._root_runs, "submit_prompt", admit)
        draft._persist = fail_save
        result = await app.submit_thread(
            thread_id=thread.thread_id, prompt="Accepted exactly once by this test", draft=capture(draft, authored)
        )
        assert result == receipt and len(admitted) == 1
        assert str(draft.document["text"]) == "Accepted exactly once by this test"
        assert "Accepted input draft cleanup failed" in caplog.text


async def test_clearing_prediction_keeps_shared_run_options_uninitialized() -> None:
    from a13n_harness_ui.shared_drafts import CachedInputPrediction, options_document

    draft = SharedDraft()
    participant = draft.attach()
    authored = composer_document()
    authored.get("text", type=Text).insert(0, "send")
    await draft.command(participant, sync(draft, authored), valid)
    await draft.set_prediction(CachedInputPrediction(continuation_id="head", text="Keep going."))
    prediction_state = draft.options.get_state()
    frame = draft.frame(participant)
    assert frame.options_update_base64 is not None
    submission = capture(draft, authored).model_copy(update={"options_update_base64": frame.options_update_base64})

    await draft.clear(draft.prepare_clear(submission, reset_mode=True))

    cleared = options_document()
    frame = draft.frame(participant)
    assert frame.options_update_base64 is not None
    cleared.apply_update(base64.b64decode(frame.options_update_base64))
    assert cleared.get("options", type=Map).to_py() == {}
    # The browser considers the options pristine when only the Host prediction
    # replica has contributed history, including after the prediction is deleted.
    assert cleared.get_state() == prediction_state == bytes((1, 1, 1))


@pytest.mark.parametrize("change", ["set", "delete", "invalid-type", "guest-options"])
async def test_shared_draft_prediction_remains_host_owned(change: str) -> None:
    from a13n_harness_ui.shared_drafts import CachedInputPrediction, options_document

    draft = SharedDraft()
    participant = draft.attach()
    prediction = CachedInputPrediction(continuation_id="head", text="Keep going.")
    if change != "set":
        await draft.set_prediction(prediction)
    before = draft.frame(participant)
    authored = composer_document()
    authored.get("text", type=Text).insert(0, "Uncommitted input")
    options = options_document()
    options.apply_update(draft.options.get_update())
    fields = options.get("options", type=Map)
    if change == "set":
        fields["prediction"] = prediction.model_dump()
    elif change == "delete":
        del fields["prediction"]
    elif change == "invalid-type":
        fields["prediction"] = Map()
    else:
        fields["mode"] = "goal"
    command = sync(draft, authored).model_copy(
        update={"options_update_base64": base64.b64encode(options.get_update()).decode()}
    )

    if change == "guest-options":
        with pytest.raises(HarnessUiError) as denied:
            await draft.command(participant, command, valid, edit_options=False)
        assert denied.value.code == "share_forbidden"
    else:
        with pytest.raises(ValueError, match="The Host owns the composer prediction"):
            await draft.command(participant, command, valid)
    assert draft.frame(participant) == before
    assert draft.prediction == (None if change == "set" else prediction)
