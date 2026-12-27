"""Display page, exact source, content authorization and disposable migration contracts."""

import asyncio
import os
import sys
from contextlib import asynccontextmanager
from datetime import UTC, datetime
from json import dumps
from time import time

import pytest
from a13n_harness import HarnessState
from a13n_harness_ui import display_reader, display_worker
from a13n_harness_ui.app import HarnessUiApp, open_harness_ui_app
from a13n_harness_ui.display_history import _COMPLETED_KEY, DisplayHistory, import_display_history
from a13n_harness_ui.display_projection import display_entries
from a13n_harness_ui.display_reader import DisplayAccess, context_header
from a13n_harness_ui.display_wire import compact_work
from a13n_harness_ui.errors import ThreadError
from a13n_harness_ui.storage import display_index, display_pages, open_local_store
from a13n_harness_ui.storage.continuations import ContinuationDisplayV3, publish_continuation, read_display_payload
from a13n_harness_ui.storage.contracts import Continuation, ReferencedContinuation, ThreadReadModel
from a13n_harness_ui.storage.display import (
    DisplayArchive,
    crop_display_archive,
    prepare_display,
    read_display,
    seal_display,
)
from a13n_harness_ui.storage.display_pages import PAGE_BYTES, PAGE_ITEMS, read_page
from a13n_harness_ui.storage.objects import ObjectKind
from a13n_stream_protocol.display import Item
from pydantic_ai.messages import (
    ModelRequest,
    ModelResponse,
    TextPart,
    ThinkingPart,
    ToolCallPart,
    ToolReturnPart,
    UserPromptPart,
)

from .app_test_support import _settings, _write_configuration
from .object_store_test_support import publish_v1_display
from .test_display_archive import history

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]


async def allowed(_thread_id):
    pass


@asynccontextmanager
async def selected(tmp_path, monkeypatch, original, *, legacy=False):
    monkeypatch.setattr(HarnessUiApp, "_migrate_display_sidecars", allowed)
    monkeypatch.setattr(HarnessUiApp, "_maintain_read_models", allowed)
    settings = _settings(tmp_path)
    configuration = _write_configuration(tmp_path)
    async with open_harness_ui_app(settings, configuration_path=configuration) as app:
        yield app, *await select_history(app, original, legacy=legacy)


async def select_history(app, original, *, legacy):
    store = app._store
    thread = await app.create_thread()
    capture = await app._root_runs._executor.capture(thread_id=thread.thread_id, prompt="Display fixture")
    write = seal_display if legacy else prepare_display
    value = Continuation(
        harness_release="test",
        created_at=datetime.now(UTC),
        run_composition=capture.published.reference,
        harness_state=HarnessState.new(thread_id=thread.thread_id),
        display=await write(store.objects, DisplayArchive(tail=original)),
    )
    publish = publish_v1_display if legacy else publish_continuation
    ref = await publish(store.objects, value)
    await store.threads.select_continuation(
        thread_id=thread.thread_id, expected=None, replacement=ref, read_model=ThreadReadModel()
    )
    return store, thread.thread_id, ref, value


def calls_and_text():
    now = datetime(2026, 1, 1, tzinfo=UTC)
    full = "lossless UTF-8 火\n" * 4000
    arguments = {"zzz": "ordinary " * 5000, "aaa": 1}
    suspended = {"arg": "unclassified " * 5000}
    value = import_display_history(
        [
            ModelRequest(parts=[UserPromptPart("input")], timestamp=now),
            ModelResponse(parts=[TextPart(full)], timestamp=now),
            ModelResponse(parts=[ToolCallPart("public_tool", arguments, "call1")], timestamp=now),
            ModelResponse(parts=[ToolCallPart("public_tool", suspended, "call2")], timestamp=now, state="suspended"),
        ]
    )
    return value, full, arguments


async def test_collection_checks_shared_content_without_decoding_it(tmp_path, monkeypatch):
    original, _, _ = calls_and_text()
    async with selected(tmp_path, monkeypatch, original) as (_, store, thread_id, ref, value):
        replacement = await publish_continuation(store.objects, value)
        content = next(r for r in await store.objects.references() if r.object_kind == ObjectKind.display_content)
        expired = time() - 2 * 86400
        os.utime(store.objects._path_for(content), (expired, expired))
        read = store.objects._read_ref

        def inspect(reference):
            assert reference.object_kind != ObjectKind.display_content
            return read(reference)

        monkeypatch.setattr(store.objects, "_read_ref", inspect)
        gc = store.checkpoints
        result = await gc.sweep(dry_run=True)
        assert result.status == "complete" and result.candidates == 0
        roots = gc._roots

        async def replace_after_snapshot():
            snapshot = await roots()
            monkeypatch.setattr(gc, "_roots", roots)
            await store.threads.select_continuation(
                thread_id=thread_id, expected=ref, replacement=replacement, read_model=ThreadReadModel()
            )
            # Both checkpoints point to the same page. Failure under the old
            # root must not count as a verified subtree under its successor.
            store.objects._path_for(content).unlink()
            return snapshot

        monkeypatch.setattr(gc, "_roots", replace_after_snapshot)
        result = await gc.sweep()
        assert result.status == "incomplete" and result.failure and "object=display-content" in result.failure


async def test_input_previews_skip_pages_and_externalized_tool_values(tmp_path, monkeypatch):
    original, _, _ = calls_and_text()
    async with selected(tmp_path, monkeypatch, original) as (app, store, thread_id, ref, _):
        directory = await app.get_thread_inputs(thread_id=thread_id)
        read_model = store.objects.read_model

        async def manifest_only(reference, model):
            assert reference.object_kind not in {
                ObjectKind.display_page,
                ObjectKind.display_content,
                ObjectKind.continuation_state,
            }
            return await read_model(reference, model)

        monkeypatch.setattr(store.objects, "read_model", manifest_only)
        page = await app.get_thread_input_previews(thread_id=thread_id, expected_continuation_id=ref.logical_digest)
        assert page.continuation_id == ref.logical_digest
        assert page.next_cursor is None
        assert [turn.model_dump() for turn in page.turns] == [
            turn.model_dump(include={"turn_id", "preview", "output_preview"}) for turn in directory.turns
        ]


def navigation_history(count=210):
    original = history(count)
    for index, item in enumerate(original.items[::2]):
        if index in {3, 5}:
            item.content.update(
                schedule_origin={"schedule_id": "s", "occurrence_id": "o", "name_snapshot": "Daily"},
                schedule_quiet=index == 5,
            )
        elif index % 2 or index >= 204:
            item.content["entry"]["parts"][0]["metadata"] = {
                "harness_ui": {"thread_message": {"source_thread_id": "other"}}
            }
    return original


async def test_input_directory_pages_direct_inputs_across_report_only_suffix_without_message_reads(
    tmp_path, monkeypatch
):
    async with selected(tmp_path, monkeypatch, navigation_history()) as (app, store, thread_id, ref, _):
        read_model = store.objects.read_model

        async def manifest_only(reference, model):
            assert reference.object_kind not in {ObjectKind.display_page, ObjectKind.display_content}
            return await read_model(reference, model)

        monkeypatch.setattr(store.objects, "read_model", manifest_only)
        first = await app.get_thread_input_previews(thread_id=thread_id, expected_continuation_id=ref.logical_digest)
        assert len(first.turns) == 100 and first.next_cursor
        last = await app.get_thread_input_previews(thread_id=thread_id, cursor=first.next_cursor, limit=2)
        assert last.next_cursor is None
        assert [turn.preview for turn in first.turns + last.turns] == [f"input {i}" for i in range(0, 204, 2)]
        with pytest.raises(ThreadError, match="Cursor belongs"):
            await app.get_thread_inputs(thread_id=thread_id, cursor=first.next_cursor, navigation_only=True)
        with pytest.raises(ThreadError, match="Cursor belongs"):
            await app.get_thread_input_previews(thread_id="another", cursor=first.next_cursor)


async def test_recent_inputs_skip_report_only_blocks_and_page_backwards(tmp_path, monkeypatch):
    async with selected(tmp_path, monkeypatch, navigation_history(700)) as (app, store, thread_id, ref, _):
        read_model = store.objects.read_model
        blocks = []

        async def manifest_only(reference, model):
            assert reference.object_kind not in {ObjectKind.display_page, ObjectKind.display_content}
            if reference.object_kind is ObjectKind.display_directory:
                blocks.append(reference)
            return await read_model(reference, model)

        monkeypatch.setattr(store.objects, "read_model", manifest_only)
        first = await app.get_thread_input_history(thread_id=thread_id, expected_continuation_id=ref.logical_digest)
        assert [turn.preview for turn in first.turns] == [f"input {i}" for i in range(202, 178, -2)]
        assert first.next_cursor and len(blocks) == 1
        older = await app.get_thread_input_history(thread_id=thread_id, cursor=first.next_cursor, limit=35)
        assert [turn.preview for turn in older.turns] == [f"input {i}" for i in range(178, 108, -2)]
        assert older.next_cursor
        final = await app.get_thread_input_history(thread_id=thread_id, cursor=older.next_cursor, limit=100)
        assert [turn.preview for turn in final.turns] == [f"input {i}" for i in range(108, -1, -2)]
        assert final.next_cursor is None


def pre_flag_prefix(monkeypatch, *, missing_overlay=False):
    write = display_pages._write_span

    def old_prefix(*args, **kwargs):
        span = write(*args, **kwargs)
        if kwargs["first_ordinal"] != 1:
            return span
        turns = tuple(
            display_pages.DisplayTurn.model_validate(turn.model_dump(exclude={"thread_message"})) for turn in span.turns
        )
        return span.model_copy(update={"turns": () if missing_overlay else turns})

    monkeypatch.setattr(display_pages, "_write_span", old_prefix)


async def test_legacy_input_group_crosses_page_before_thread_message_marker(tmp_path, monkeypatch):
    pre_flag_prefix(monkeypatch)
    monkeypatch.setattr(display_pages, "PAGE_ITEMS", 2)
    marker = {"harness_ui": {"thread_message": {"source_thread_id": "sender"}}}

    def user(ordinal, group, metadata, source="user"):
        return Item(
            id=f"part-{ordinal}",
            ordinal=ordinal,
            kind="text_message",
            state="completed",
            first_stream_id="1:1",
            last_stream_id="1:2",
            started_at=datetime.now(UTC),
            content={"role": "user", "text": group, "input_group": group, "input_source": source, "metadata": metadata},
        )

    original = DisplayHistory(
        items=(
            user(1, "first", {}),
            user(2, "report", {"display": False, "harness_ui": {"bot_input_id": "hidden"}}),
            user(3, "report", marker),
            user(4, "second", {}),
            user(5, "steer", marker, "steering"),
            user(6, "last", {}),
        )
    )
    async with selected(tmp_path, monkeypatch, original) as (app, store, thread_id, ref, _):
        read = store.objects.read_model
        pages = []

        async def record(reference, model):
            if reference.object_kind == ObjectKind.display_page:
                pages.append(reference)
            return await read(reference, model)

        monkeypatch.setattr(store.objects, "read_model", record)
        directory = await app.get_thread_input_previews(thread_id=thread_id)
        assert [turn.turn_id for turn in directory.turns] == ["first", "second", "last"]
        assert len(pages) == len(set(pages)) == 3
        reader = store.display_reader
        for window in ("raw", "conversation"):
            result = await reader.read_window(DisplayAccess(allowed), thread_id, ref.logical_digest, window=window)
            assert [turn.thread_message for turn in result.turns] == [False, True, False, False]
        partial = await reader.read_window(
            DisplayAccess(allowed), thread_id, ref.logical_digest, turn_id="report", limit=1
        )
        assert partial.turns[0].thread_message is None


@pytest.mark.parametrize("missing_overlay", [False, True])
async def test_pre_flag_input_directory_reads_only_legacy_spans(tmp_path, monkeypatch, missing_overlay):
    pre_flag_prefix(monkeypatch, missing_overlay=missing_overlay)
    original = history(4)
    original.items[2].content["entry"]["parts"][0]["metadata"] = {
        "harness_ui": {"thread_message": {"source_thread_id": "other"}},
        "large": "private" * 5000,
    }
    original.items[4].content["entry"]["parts"].insert(
        0,
        {
            "kind": "user",
            "text": "Context",
            "metadata": {"display": False, "source_id": "a13n-harness-ui.thread-message-context"},
        },
    )
    original.items[1].content["entry"]["parts"][0]["text"] = "Long prose" * 5000
    async with selected(tmp_path, monkeypatch, original) as (app, store, thread_id, ref, _):
        seen = []
        read_model = store.objects.read_model

        async def record(reference, model):
            seen.append(reference)
            return await read_model(reference, model)

        monkeypatch.setattr(store.objects, "read_model", record)
        page = await app.get_thread_input_previews(thread_id=thread_id)
        assert [turn.preview for turn in page.turns] == ["input 0", "input 3"]
        assert sum(ref.object_kind == ObjectKind.display_page for ref in seen) == 1
        if missing_overlay:
            recent = await app.get_thread_input_history(thread_id=thread_id)
            assert [turn.turn_id for turn in recent.turns] == [turn.turn_id for turn in reversed(page.turns)]
            listed = page.turns[0]
            window = await store.display_reader.read_window(
                DisplayAccess(allowed), thread_id, ref.logical_digest, window="conversation", turn_id=listed.turn_id
            )
            target = next(turn for turn in window.turns if turn.turn_id == listed.turn_id)
            assert window.covered_first <= target.input_ordinal <= window.covered_last
            assert any(item.content.get("text") == "input 0" for item in window.items)
        else:
            (metadata,) = [ref for ref in seen if ref.object_kind == ObjectKind.display_content]
            for window in ("raw", "conversation"):
                seen.clear()
                result = await store.display_reader.read_window(
                    DisplayAccess(allowed), thread_id, ref.logical_digest, window=window
                )
                assert [turn.thread_message for turn in result.turns] == [False, None, True, False]
                assert metadata not in seen


async def test_guest_navigation_keeps_the_scoped_route_and_default_all_turns(tmp_path, monkeypatch):
    from .test_sharing_webui import create_link, shared_server

    monkeypatch.setattr(HarnessUiApp, "_migrate_display_sidecars", allowed)
    async with shared_server(tmp_path) as (_, app, client):
        _, thread_id, _, _ = await select_history(app, navigation_history(), legacy=False)
        prefix, guest = await create_link(client, "thread", thread_id)
        path = f"{prefix}/threads/{thread_id}"
        assert (await client.get(path + "/display/inputs", headers=guest)).status_code == 404
        all_turns = (await client.get(path + "/inputs", headers=guest, params={"limit": 6})).json()
        assert len(all_turns["turns"]) == 6 and all_turns["turns"][1]["thread_message"]
        assert all_turns["turns"][5]["schedule_quiet"]
        navigation = (
            await client.get(path + "/inputs", headers=guest, params={"navigation_only": True, "limit": 4})
        ).json()
        assert [turn["preview"] for turn in navigation["turns"]] == ["input 0", "input 2", "input 4", "input 6"]
        recent = await client.get(path + "/input-history", headers=guest, params={"limit": 3})
        assert recent.status_code == 200, recent.text
        assert [turn["preview"] for turn in recent.json()["turns"]] == ["input 202", "input 200", "input 198"]
        other = await app.create_thread()
        forbidden = await client.get(f"{prefix}/threads/{other.thread_id}/input-history", headers=guest)
        assert forbidden.status_code == 401
        mismatch = await client.get(path + "/inputs", headers=guest, params={"cursor": navigation["next_cursor"]})
        assert mismatch.status_code >= 400 and "thread_history_cursor_mismatch" in mismatch.text


@pytest.mark.parametrize("unindexed_tail", [False, True])
async def test_input_history_lists_native_canonical_targets_and_only_composer_aliases(
    tmp_path, monkeypatch, unindexed_tail
):
    from a13n_harness_ui.storage import continuations

    from .test_sharing_webui import create_link, shared_server

    monkeypatch.setattr(HarnessUiApp, "_migrate_display_sidecars", allowed)
    if unindexed_tail:
        pre_flag_prefix(monkeypatch, missing_overlay=True)
        # Early write_tail recorded counts but did not index input aliases.
        monkeypatch.setattr(continuations, "index_inputs", lambda _history, span: span)

    source = "input_" + "a" * 32
    internal = "private.context"
    original = DisplayHistory(
        items=tuple(
            Item(
                id=f"item_{ordinal}",
                ordinal=ordinal,
                kind="text_message",
                state="completed",
                first_stream_id="1:1",
                last_stream_id="1:2",
                started_at=datetime.now(UTC),
                content={
                    "role": "user",
                    "text": f"input {ordinal}",
                    "input_group": f"run_{ordinal}",
                    "metadata": {"source_id": alias},
                },
            )
            for ordinal, alias in enumerate((source, internal), 1)
        )
    )
    async with shared_server(tmp_path) as (_, app, client):
        _, thread_id, ref, _ = await select_history(app, original, legacy=False)
        prefix, guest = await create_link(client, "thread", thread_id)
        path = f"{prefix}/threads/{thread_id}"
        result = await client.get(path + "/input-history", headers=guest)
        assert result.status_code == 200, result.text
        second, first = result.json()["turns"]
        assert [second["turn_id"], first["turn_id"]] == ["run_2", "run_1"]
        assert "composer_source_id" not in second and internal not in result.text
        if not unindexed_tail:
            assert first["composer_source_id"] == source != first["turn_id"]
        else:
            assert "composer_source_id" not in first
        window = await client.get(
            path + "/display",
            headers=guest,
            params={
                "window": "conversation",
                "continuation_id": ref.logical_digest,
                "turn_id": first["turn_id"],
            },
        )
        assert window.status_code == 200, window.text
        body = window.json()
        target = next(turn for turn in body["turns"] if turn["turn_id"] == first["turn_id"])
        assert body["covered_first"] <= target["input_ordinal"] <= body["covered_last"]
        assert any(item["content"].get("text") == "input 1" for item in body["items"])


async def test_window_walk_and_exact_hydration_do_not_pin_or_expand_unrequested_content(tmp_path, monkeypatch):
    suffix, full, arguments = calls_and_text()
    older = history(200)
    # Import keys describe stable legacy message positions across the source.
    suffix = suffix.model_copy(
        update={
            "items": tuple(
                item.model_copy(update={"id": f"import:{400 + index}"}) for index, item in enumerate(suffix.items)
            ),
            "pending_response": "import:403",
        }
    )
    original = older.model_copy(update={"items": older.items + suffix.items, "pending_response": "import:403"})
    async with selected(tmp_path, monkeypatch, original) as (_, store, thread_id, ref, _):
        seen = []
        read_model = store.objects.read_model

        async def record(reference, model):
            seen.append(reference.object_kind)
            return await read_model(reference, model)

        monkeypatch.setattr(store.objects, "read_model", record)
        reader, scope, source = store.display_reader, DisplayAccess(allowed), ref.logical_digest
        newest = await reader.read_window(scope, thread_id, source, limit=20)
        assert [item.ordinal for item in newest.items] == list(range(385, 405))
        assert newest.earlier_cursor and newest.later_cursor is None
        assert seen.count(ObjectKind.display_page) <= 3
        assert ObjectKind.display_content not in seen and ObjectKind.continuation_state not in seen
        older_page = await reader.read_window(scope, thread_id, source, limit=20, cursor=newest.earlier_cursor)
        assert [item.ordinal for item in older_page.items] == list(range(365, 385))
        assert older_page.later_cursor
        assert (
            await reader.read_window(scope, thread_id, source, limit=20, cursor=older_page.later_cursor)
        ).items == newest.items
        turn_id = older_page.turns[0].turn_id
        assert turn_id in {
            turn.turn_id for turn in (await reader.read_window(scope, thread_id, source, turn_id=turn_id)).turns
        }
        text, call, pending = newest.items[-3:]
        assert text.content["metadata"]["a13n.work_id"]
        assert full not in newest.model_dump_json()
        assert text.content_refs["text"].preview
        by_id = await reader.read_window(scope, thread_id, source, item=(text.id, text.ordinal))
        assert text in by_id.items
        seen.clear()
        hydrated = await reader.read_field_content(
            scope, thread_id, source, text.id, text.ordinal, "text", text.content_refs["text"].id
        )
        assert hydrated.value == full and not hydrated.truncated
        assert seen.count(ObjectKind.display_content) == 1
        data = await reader.read_field_content(
            scope, thread_id, source, call.id, call.ordinal, "arguments", call.content_refs["arguments"].id
        )
        assert data.value == arguments and list(data.value) == ["zzz", "aaa"]
        guest = await reader.read_window(DisplayAccess(allowed, guest=True), thread_id, source, limit=20)
        assert guest.items[-2].content_refs.get("arguments") is not None
        assert guest.items[-1].content == {"redacted": True}
        for field, value_id in (("entry", text.content_refs["text"].id), ("text", "forged")):
            with pytest.raises(ThreadError) as error:
                await reader.read_field_content(scope, thread_id, source, text.id, text.ordinal, field, value_id)
            assert error.value.code == "display_content_missing"
        with pytest.raises(ThreadError, match="unavailable"):
            await reader.read_field_content(
                DisplayAccess(allowed, guest=True),
                thread_id,
                source,
                pending.id,
                pending.ordinal,
                "arguments",
                pending.content_refs["arguments"].id,
            )
        with pytest.raises(ThreadError, match="selected history changed"):
            await reader.read_window(scope, thread_id, "old")
        with pytest.raises(ThreadError, match="Cursor belongs"):
            await reader.read_window(scope, thread_id, "old", cursor=newest.earlier_cursor)

        async def denied(_thread_id):
            raise PermissionError("denied")

        seen.clear()
        with pytest.raises(PermissionError):
            await reader.read_window(DisplayAccess(denied), thread_id, source)
        assert not seen


async def test_http_display_pagination_jumps_and_content_are_scoped(tmp_path, monkeypatch):
    from .test_sharing_webui import create_link, shared_server

    monkeypatch.setattr(HarnessUiApp, "_migrate_display_sidecars", allowed)
    original, full, arguments = calls_and_text()
    async with shared_server(tmp_path) as (_, app, client):
        _, thread_id, _, _ = await select_history(app, original, legacy=False)
        owner = {"Authorization": "Bearer " + "owner-test-key"}
        guest_prefix, guest = await create_link(client, "thread", thread_id)
        path = f"/threads/{thread_id}/display"
        assert (await client.get("/api" + path)).status_code == 401
        latest = await client.get("/api" + path, headers=owner, params={"limit": 2})
        assert latest.status_code == 200, latest.text
        window = latest.json()
        assert window["earlier_cursor"] and window["later_cursor"] is None
        earlier = await client.get(
            "/api" + path, headers=owner, params={"cursor": window["earlier_cursor"], "limit": 2}
        )
        assert earlier.status_code == 200, earlier.text
        older = earlier.json()
        assert older["later_cursor"] and older["items"][-1]["ordinal"] + 1 == window["items"][0]["ordinal"]
        text = next(item for item in older["items"] if "text" in item.get("content_refs", {}))
        jump = await client.get(
            "/api" + path, headers=owner, params={"item_id": text["id"], "ordinal": text["ordinal"]}
        )
        assert jump.status_code == 200 and text in jump.json()["items"]
        invalid = await client.get("/api" + path, headers=owner, params={"item_id": text["id"]})
        assert invalid.status_code == 422

        visible_call, private_call = window["items"]
        for item, field, value in ((text, "text", full), (visible_call, "arguments", arguments)):
            content_path = f"{path}/items/{item['id']}/content/{field}"
            params = {
                "continuation_id": window["continuation_id"],
                "ordinal": item["ordinal"],
                "ref_id": item["content_refs"][field]["id"],
            }
            for prefix, headers in (("/api", owner), (guest_prefix, guest)):
                hydrated = await client.get(prefix + content_path, headers=headers, params=params)
                assert hydrated.status_code == 200, hydrated.text
                assert hydrated.json()["value"] == value
            for changes in ({"ordinal": 999}, {"ref_id": "invalid"}):
                mismatch = await client.get("/api" + content_path, headers=owner, params=params | changes)
                assert mismatch.status_code == 404
            stale = await client.get("/api" + content_path, headers=owner, params=params | {"continuation_id": "other"})
            assert stale.status_code == 409

        guest_window = await client.get(guest_prefix + path, headers=guest)
        assert guest_window.status_code == 200
        assert guest_window.json()["items"][-1]["content"] == {"redacted": True}
        hidden = await client.get(
            f"{guest_prefix}{path}/items/{private_call['id']}/content/arguments",
            headers=guest,
            params={
                "continuation_id": window["continuation_id"],
                "ordinal": private_call["ordinal"],
                "ref_id": private_call["content_refs"]["arguments"]["id"],
            },
        )
        assert hidden.status_code == 404
        other = await app.create_thread()
        assert (await client.get(f"{guest_prefix}/threads/{other.thread_id}/display", headers=guest)).status_code == 401


async def test_display_owner_receipts_do_not_surface_the_hidden_input_or_refs(tmp_path, monkeypatch):
    from .test_sharing_webui import create_link, shared_server

    original, _, _ = calls_and_text()
    receipt = {"execution_id": "exec_asked", "response": "Yes", "private_detail": "Not a public receipt field"}
    hidden = Item(
        id="hidden-completion",
        kind="text_message",
        state="completed",
        ordinal=len(original.items) + 1,
        started_at=datetime.now(UTC),
        first_stream_id="1-5",
        last_stream_id="1-5",
        content={
            "role": "user",
            "text": "Hidden continuation instructions" * 2000,
            "metadata": {
                "display": False,
                "source_id": "tool_execution.completion",
                "unrelated": "Externalized private metadata" * 2000,
                "harness_ui": {"question_receipts": [{"questions": False}, receipt]},
            },
        },
    )
    monkeypatch.setattr(HarnessUiApp, "_migrate_display_sidecars", allowed)
    async with shared_server(tmp_path) as (_, app, client):
        _, thread_id, _, _ = await select_history(
            app, original.model_copy(update={"items": (*original.items, hidden)}), legacy=False
        )
        path = f"/threads/{thread_id}/display"
        owner = {"Authorization": "Bearer owner-test-key"}
        prefix, guest = await create_link(client, "thread", thread_id)
        response = await client.get("/api" + path, headers=owner, params={"window": "conversation"})
        assert response.status_code == 200, response.text
        item = response.json()["items"][-1]
        assert item["id"] == hidden.id
        assert item["content"] == {
            "type": "QUESTION_RECEIPT",
            "metadata": {
                "display": False,
                "source_id": "tool_execution.completion",
                "harness_ui": {
                    "question_receipts": [
                        dict(execution_id="exec_asked", questions=[], response="Yes", truncated=False)
                    ]
                },
            },
        }
        assert not item.get("content_refs")
        response = await client.get(prefix + path, headers=guest, params={"window": "conversation"})
        assert response.status_code == 200, response.text
        item = response.json()["items"][-1]
        assert item["content"] == {"redacted": True}
        assert not item.get("content_refs")


async def test_bounded_app_card_with_externalized_envelope_is_restored_only_for_owner(tmp_path, monkeypatch):
    from a13n_harness_ui.app_cards import APP_CARD_EVENT, AppCard, AppCardAnchor

    original, _, _ = calls_and_text()
    card = AppCard.create(
        app_id="example-tool",
        anchor=AppCardAnchor(thread_id="chat", run_id="run"),
        key="report",
        kind="status",
        schema_version=1,
        payload="",
    )
    card = card.model_copy(update={"payload": "a" * (16 * 1024 - len(card.model_dump_json().encode()))})
    value = {"event": {"card": card.model_dump(mode="json")}}
    item = Item(
        id="app-card-item",
        kind="observation",
        state="completed",
        ordinal=len(original.items) + 1,
        started_at=datetime.now(UTC),
        first_stream_id="1-5",
        last_stream_id="1-5",
        content={"name": APP_CARD_EVENT, "value": value},
    )
    async with selected(tmp_path, monkeypatch, original.model_copy(update={"items": (*original.items, item)})) as (
        _,
        store,
        thread_id,
        ref,
        _,
    ):
        async with store.display_reader.selected(thread_id, ref.logical_digest) as (_, display):
            page = await read_page(store.objects, await anext(display.view(store.objects).pages(reverse=True)))
            assert "value" in page.items[-1].content_refs
        owner = await store.display_reader.read_window(DisplayAccess(allowed), thread_id, ref.logical_digest)
        assert owner.items[-1].content["value"] == value
        assert not owner.items[-1].content_refs
        guest = await store.display_reader.read_window(
            DisplayAccess(allowed, guest=True), thread_id, ref.logical_digest
        )
        assert "value" not in guest.items[-1].content and not guest.items[-1].content_refs


async def test_sidecar_adoption_and_corrupt_graph_is_disposable(tmp_path, monkeypatch):
    async with selected(tmp_path, monkeypatch, history(190), legacy=True) as (_, store, thread_id, ref, value):
        reader = store.display_reader
        source = ref.logical_digest
        manifest = await store.objects.read_model(ref, ReferencedContinuation)
        native_path = store.objects._path_for(manifest.native_state)
        native_before = native_path.read_bytes()
        legacy_path = store.objects._path_for(ref)
        legacy_before = legacy_path.read_bytes()
        owner = DisplayAccess(allowed)
        newest = await reader.read_window(owner, thread_id, source, limit=8)
        earlier = await reader.read_window(owner, thread_id, source, cursor=newest.earlier_cursor, limit=8)
        assert [item.ordinal for item in (*earlier.items, *newest.items)] == list(range(365, 381))
        assert await store.display_index.sidecar(thread_id, source) is None
        assert not list(store.layout.objects.glob("display-page/**/*.zst"))
        assert await reader.migrate_next()
        assert await reader.read_window(owner, thread_id, source, limit=8) == newest
        assert await reader.read_window(owner, thread_id, source, cursor=newest.earlier_cursor, limit=8) == earlier
        sidecar = await store.display_index.sidecar(thread_id, source)
        assert sidecar is not None
        assert native_path.read_bytes() == native_before and legacy_path.read_bytes() == legacy_before
        display = await reader._read_owned_display(sidecar, source)
        first_page = await anext(display.view(store.objects).pages())
        expired = time() - 2 * 86400
        os.utime(store.objects._path_for(first_page.ref), (expired, expired))
        assert not (await store.checkpoints.sweep(dry_run=True)).candidates
        saved = await store.read_continuation(thread_id, ref, include_display=True, for_publication=True)
        assert saved.display and saved.display.directory
        archived = await prepare_display(store.objects, saved.display)
        replacement = await publish_continuation(store.objects, value.model_copy(update={"display": archived}))
        wrapper = await store.objects.read_model(replacement, ReferencedContinuation)
        adopted = await read_display_payload(store.objects, wrapper)
        assert isinstance(adopted, ContinuationDisplayV3)
        assert adopted.directory == display.directory
        # Delete an older sidecar-only page that the newest window never reads.
        store.objects._path_for(first_page.ref).unlink()
        expired = time() - 2 * 86400
        os.utime(store.objects._path_for(replacement), (expired, expired))
        result = await store.checkpoints.sweep()
        assert result.status == "roots_changed"
        assert await store.display_index.sidecar(thread_id, source) is None
        assert (await store.checkpoints.sweep(dry_run=True)).status == "complete"
        assert (await store.read_continuation(thread_id, ref, include_display=True)).display.prefix is not None
        assert await reader.read_window(owner, thread_id, source, limit=8) == newest
        assert await reader.migrate_next()
        assert await store.display_index.sidecar(thread_id, source) is not None


async def test_fork_and_rewind_share_only_earlier_pages(tmp_path, monkeypatch):
    async with selected(tmp_path, monkeypatch, history(250)) as (_, store, _, ref, value):
        wrapper = await store.objects.read_model(ref, ReferencedContinuation)
        original = await read_display_payload(store.objects, wrapper)
        assert isinstance(original, ContinuationDisplayV3)
        pages = [p async for p in original.view(store.objects).pages()]
        assert len(pages) > 3
        for pointer in pages:
            page = await read_page(store.objects, pointer)
            assert len(page.items) <= PAGE_ITEMS
            assert len(page.model_dump_json().encode()) <= PAGE_BYTES
        fork = await publish_continuation(store.objects, value)
        fork_wrapper = await store.objects.read_model(fork, ReferencedContinuation)
        fork_display = await read_display_payload(store.objects, fork_wrapper)
        assert fork_wrapper.native_state != wrapper.native_state and fork_wrapper.display != wrapper.display
        assert (
            isinstance(fork_display, ContinuationDisplayV3)
            and fork_display.directory == original.directory
            and fork_display.tail == original.tail
        )
        boundary = (await anext(original.view(store.objects).cuts())).input_keys[80]
        cut = await crop_display_archive(store.objects, value.display, boundary)
        assert cut is not None
        changed = await publish_continuation(store.objects, value.model_copy(update={"display": cut}))
        changed_wrapper = await store.objects.read_model(changed, ReferencedContinuation)
        cropped = await read_display_payload(store.objects, changed_wrapper)
        assert isinstance(cropped, ContinuationDisplayV3)
        cropped_pages = [p async for p in cropped.view(store.objects).pages()]
        assert cropped_pages[0] == pages[0]
        assert cropped_pages[-1] != pages[1]
        assert cropped.next_ordinal == 161


async def test_guest_redacts_private_target_beyond_argument_preview(tmp_path, monkeypatch):
    now = datetime(2026, 1, 1, tzinfo=UTC)
    arguments = {"note": "public " * 5000, "target": "tool_execution_result"}
    original = import_display_history(
        [
            ModelRequest(parts=[UserPromptPart("input")], timestamp=now),
            ModelResponse(parts=[ToolCallPart("forward", arguments, "forwarded")], timestamp=now),
        ]
    )
    async with selected(tmp_path, monkeypatch, original) as (_, store, thread_id, ref, _):
        reader = store.display_reader
        source = ref.logical_digest
        window = await reader.read_window(DisplayAccess(allowed), thread_id, source)
        tool = window.items[-1]
        arguments_ref = tool.content_refs["arguments"]
        assert "tool_execution_result" not in arguments_ref.preview
        guest = DisplayAccess(allowed, guest=True)
        assert (await reader.read_window(guest, thread_id, source)).items[-1].content == {"redacted": True}
        with pytest.raises(ThreadError, match="unavailable"):
            await reader.read_field_content(
                guest, thread_id, source, tool.id, tool.ordinal, "arguments", arguments_ref.id
            )


async def test_saved_acp_fields_keep_structured_previews_and_hydrate_losslessly_after_restart(tmp_path, monkeypatch):
    now = datetime(2026, 1, 1, tzinfo=UTC)
    long = "Example 火💡 text \n" * 1100
    locations = [{"path": f"src/file-{index}.py", "line": index + 1} for index in range(20)]
    header = {
        "title": "Edit source file",
        "kind": "edit",
        "name": "edit_file",
        "fallbackName": "Edit",
        "status": "completed",
        "hostTool": False,
        "parentToolUseId": "parent-tool",
    }
    acp = {
        **header,
        "locations": locations,
        "content": [
            {"type": "diff", "path": "src/file-0.py", "oldText": None, "newText": long},
            {"type": "session", "sessionId": "child", "title": "Not required for routing"},
        ],
        "rawInput": {"input": long},
        "rawOutput": {"output": long, "private": "tool_execution_result"},
        "terminalPreview": {"text": long},
    }
    observations = {
        "a13n.acp.compaction": ({"compactionId": "compact", "status": "completed"}, "summary"),
        "a13n.acp.plan": ({"planId": "plan", "type": "markdown"}, "content"),
        "a13n.acp.session_message": ({"messageId": "nested", "role": "assistant"}, "text"),
        "a13n.acp.notice": ({"title": "Peer notice", "severity": "warning"}, "description"),
        "a13n.context.compaction_summary": ({"operation_id": "native-compact"}, "summary"),
        "a13n.context.handoff_summary": ({"operation_id": "native-handoff"}, "summary"),
    }
    row_values = []
    for name, (fields, key) in observations.items():
        payload = {**fields, key: long}
        row_values.append((name, {"event": payload} if name.startswith("a13n.context.") else payload))

    def item(ordinal, kind, **content):
        return Item(
            id=f"item-{ordinal}",
            ordinal=ordinal,
            kind=kind,
            state="completed",
            first_stream_id="1:1",
            last_stream_id="1:2",
            started_at=now,
            content=content,
        )

    original = DisplayHistory(
        items=(
            item(1, "tool_call", toolCallId="acp-tool", toolCallName="edit_file", acpPeerTool=True, acp=acp),
            *(item(i, "observation", name=name, value=value) for i, (name, value) in enumerate(row_values, 2)),
            item(8, "reasoning_message", acpSessionId="child", text=long),
            item(9, "text_message", acpSessionId="child", role="assistant", text=long),
        )
    )
    async with selected(tmp_path, monkeypatch, original) as (_, _, thread_id, ref, _):
        pass

    owner, guest = DisplayAccess(allowed), DisplayAccess(allowed, guest=True)
    source = ref.logical_digest
    async with open_local_store(_settings(tmp_path).storage) as store:
        reader = store.display_reader
        window = await reader.read_window(owner, thread_id, source)
        tool, *middle, thinking, answer = window.items
        assert tool.content["acp"] == {
            **header,
            "locations": locations[:16],
            "content": [{"type": "session", "sessionId": "child"}],
        }

        async def hydrate(scope, row, field):
            ref_id = row.content_refs[field].id
            return (await reader.read_field_content(scope, thread_id, source, row.id, row.ordinal, field, ref_id)).value

        assert await hydrate(owner, tool, "acp") == acp
        for row, (name, full) in zip(middle, row_values, strict=True):
            preview = row.content["value"]
            assert isinstance(preview, dict)
            if name.startswith("a13n.context."):
                preview = preview["event"]
            assert isinstance(preview, dict)
            fields, key = observations[name]
            assert {k: preview[k] for k in fields} == fields
            text = preview[key]
            assert isinstance(text, str) and 0 < len(text.encode()) <= 1024 and long.startswith(text)
            assert await hydrate(owner, row, "value") == full
        assert (thinking.kind, answer.kind) == ("reasoning_message", "text_message")
        for row in (thinking, answer):
            assert row.content["acpSessionId"] == "child"
            assert await hydrate(owner, row, "text") == long

        guest_rows = (await reader.read_window(guest, thread_id, source)).items
        assert all(not row.content_refs for row in guest_rows)
        assert guest_rows[0].content == guest_rows[-2].content == guest_rows[-1].content == {"redacted": True}
        for row in window.items:
            for field in row.content_refs:
                with pytest.raises(ThreadError, match="unavailable"):
                    await hydrate(guest, row, field)


@pytest.mark.parametrize("scope_field", ["acpSessionId", "subagentRunId"])
@pytest.mark.parametrize("inline_scope", [True, False], ids=["new-page", "old-page"])
async def test_externalized_scope_never_turns_child_output_into_guest_prose(
    tmp_path, monkeypatch, scope_field, inline_scope
):
    now = datetime(2026, 1, 1, tzinfo=UTC)
    scope_id = "s" * (16 * 1024 + 1)
    text = "Child output " * 1800
    original = DisplayHistory(
        items=tuple(
            Item(
                id=f"child-{ordinal}",
                ordinal=ordinal,
                kind="text_message",
                state="completed",
                first_stream_id="1:1",
                last_stream_id="1:2",
                started_at=now,
                content={scope_field: scope_id, "text": text, "role": "assistant"},
            )
            for ordinal in (1, 2)
        )
    )
    if not inline_scope:
        externalize = display_pages._externalize

        def legacy_externalize(objects, item):
            projected, edges = externalize(objects, item)
            if any(edge.field == scope_field for edge in edges):
                del projected.content[scope_field]
            return projected, edges

        monkeypatch.setattr(display_pages, "_externalize", legacy_externalize)

    async with selected(tmp_path, monkeypatch, original) as (_, store, thread_id, ref, _):
        reader = store.display_reader
        source = ref.logical_digest
        async with reader.selected(thread_id, source) as (_, display):
            page = await read_page(store.objects, await anext(display.view(store.objects).pages()))
            assert all((scope_field in item.content) is inline_scope for item in page.items)
            assert all(
                any(edge.field == scope_field and edge.purpose == "private" for edge in page.fields[item.id])
                for item in page.items
            )
        owner, guest = DisplayAccess(allowed), DisplayAccess(allowed, guest=True)
        first, second = (await reader.read_window(owner, thread_id, source)).items
        scope = first.content[scope_field]
        assert isinstance(scope, str) and scope.startswith("scope_") and len(scope) < 64
        assert second.content[scope_field] == scope
        assert scope_field not in first.content_refs
        target = (thread_id, source, first.id, first.ordinal, "text", first.content_refs["text"].id)
        assert (await reader.read_field_content(owner, *target)).value == text
        assert all(
            item.content == {"redacted": True} and not item.content_refs
            for item in (await reader.read_window(guest, thread_id, source)).items
        )
        with pytest.raises(ThreadError, match="unavailable"):
            await reader.read_field_content(guest, *target)


async def test_saved_structured_previews_fit_json_budget_without_losing_full_values(tmp_path, monkeypatch):
    now = datetime(2026, 1, 1, tzinfo=UTC)
    # A 1 KiB source path can take almost 6 KiB in JSON; a count limit alone is insufficient.
    locations = [{"path": f"src/{i}/" + "\x00" * 1000, "line": i + 1} for i in range(16)]
    locations.insert(0, {"path": "src/entry.py", "line": 1})
    acp = {"title": "Peer read", "kind": "read", "locations": locations}
    entries = [{"content": f"Step {i} " + "\x00" * 900, "status": "pending"} for i in range(16)]
    plan = {"type": "items", "planId": "tasks", "entries": entries}
    failure = {"compactionId": "compact", "status": "failed", "error": "Full diagnostic\n" * 1300}
    original = DisplayHistory(
        items=tuple(
            Item(
                id=f"activity-{ordinal}",
                ordinal=ordinal,
                kind=kind,
                state="completed",
                first_stream_id="1:1",
                last_stream_id="1:2",
                started_at=now,
                content=content,
            )
            for ordinal, (kind, content) in enumerate(
                (
                    ("tool_call", {"toolCallName": "peer", "acp": acp}),
                    ("observation", {"name": "a13n.acp.plan", "value": plan}),
                    ("observation", {"name": "a13n.acp.compaction", "value": failure}),
                ),
                1,
            )
        )
    )
    async with selected(tmp_path, monkeypatch, original) as (_, store, thread_id, ref, _):
        owner = DisplayAccess(allowed)
        source = ref.logical_digest
        tool, tasks, compaction = (await store.display_reader.read_window(owner, thread_id, source)).items
        for row, field, full in ((tool, "acp", acp), (tasks, "value", plan), (compaction, "value", failure)):
            assert len(dumps(row.content[field], ensure_ascii=False, separators=(",", ":")).encode()) <= 4096
            data = await store.display_reader.read_field_content(
                owner, thread_id, source, row.id, row.ordinal, field, row.content_refs[field].id
            )
            assert data.value == full
        assert tool.content["acp"] == {"title": "Peer read", "kind": "read", "locations": locations[:1]}
        preview = tasks.content["value"]
        assert isinstance(preview, dict) and preview["planId"] == "tasks"
        preview_entries = preview["entries"]
        assert isinstance(preview_entries, list) and 0 < len(preview_entries) < len(entries)
        for i, entry in enumerate(preview_entries):
            assert isinstance(entry, dict) and entry["status"] == "pending"
            assert entries[i]["content"].startswith(entry["content"]) and entry["content"].startswith(f"Step {i} ")
        assert "summary" not in compaction.content["value"]


async def test_stale_projection_sidecar_rebuilds_without_changing_selected_history(tmp_path, monkeypatch):
    async with selected(tmp_path, monkeypatch, history(2), legacy=True) as (_, store, thread_id, ref, _):
        source = ref.logical_digest
        owner = DisplayAccess(allowed)
        assert display_index.PROJECTION_VERSION > 1
        with monkeypatch.context() as old:
            old.setattr(display_index, "PROJECTION_VERSION", 1)
            await store.display_reader.materialize(thread_id, source)
            previous = await store.display_reader.read_window(owner, thread_id, source)
            assert await store.display_index.sidecar(thread_id, source) is not None
        assert await store.display_index.sidecar(thread_id, source) is None
        assert await store.display_reader.read_window(owner, thread_id, source) == previous
        assert await store.display_reader.migrate_next()
        assert await store.display_index.sidecar(thread_id, source) is not None


async def test_child_final_exceeds_old_preview_limit_without_truncation(tmp_path):
    from a13n_harness_ui.settings import StorageSettings
    from a13n_harness_ui.storage import open_local_store
    from a13n_harness_ui.storage.child_display import child_history
    from a13n_harness_ui.storage.contracts import CompactChildDisplay
    from a13n_harness_ui.storage.display_pages import read_value, write_tail

    final = "content " * (2 * 1024 * 1024) + "last character"
    history = child_history(CompactChildDisplay(final_answer=final), "run_child", datetime.now(UTC))
    async with open_local_store(StorageSettings(data_root=tmp_path)) as store:
        tail = await write_tail(store.objects, history, first_ordinal=1, anchor=None, row_offset=0)
        page = await read_page(store.objects, tail.chunks[0])
        assert len(page.model_dump_json().encode()) < PAGE_BYTES
        answer = page.items[0]
        ref = answer.content_refs["text"]
        assert not ref.truncated and ref.size_bytes > 16 * 1024 * 1024
        edge = page.fields[answer.id][0]
        assert await read_value(store.objects, edge, ref) == final


async def test_legacy_multipart_sidecar_anchors_answer_and_keeps_compatibility(tmp_path, monkeypatch):
    now = datetime(2026, 1, 1, tzinfo=UTC)
    answer = "Complete assistant answer. " * 2400
    tool_result = "Tool reply. " * 1800
    original = import_display_history(
        [
            ModelRequest(parts=[UserPromptPart("Compare tools")], timestamp=now),
            ModelResponse(
                parts=[ToolCallPart("first", {"index": 1}, "call1"), ToolCallPart("second", {"index": 2}, "call2")],
                timestamp=now,
            ),
            ModelRequest(
                parts=[ToolReturnPart("first", tool_result, "call1"), ToolReturnPart("second", "done", "call2")]
            ),
            ModelResponse(
                parts=[ThinkingPart("Reasoning before answer"), TextPart(answer), ThinkingPart("Another thought")],
                timestamp=now,
                metadata={_COMPLETED_KEY: True},
            ),
        ]
    )
    async with selected(tmp_path, monkeypatch, original, legacy=True) as (_, store, thread_id, ref, _):
        reader, scope, source = store.display_reader, DisplayAccess(allowed), ref.logical_digest
        window = await reader.read_window(scope, thread_id, source)
        assert [item.ordinal for item in window.items] == list(range(1, 9))
        _, first, second, result, other_result, reasoning, text, more_reasoning = window.items
        assert [(item.content["toolCallId"], item.content["arguments"]) for item in (first, second)] == [
            ("call1", {"index": 1}),
            ("call2", {"index": 2}),
        ]
        assert (result.kind, result.content["toolCallId"], other_result.content["value"]) == (
            "tool_call",
            "call1",
            "done",
        )
        assert text.kind == "text_message" and reasoning.kind == more_reasoning.kind == "reasoning_message"
        (turn,) = window.turns
        assert turn.final_ordinal == turn.output_ordinal == text.ordinal
        for item, field, value in ((text, "text", answer), (result, "value", tool_result)):
            assert (
                await reader.read_field_content(
                    scope, thread_id, source, item.id, item.ordinal, field, item.content_refs[field].id
                )
            ).value == value
        assert all("entry" not in item.content and "a13n.legacy_content" not in item.content for item in window.items)
        guest = DisplayAccess(allowed, guest=True)
        assert (await reader.read_window(guest, thread_id, source)).items[3].content == {"redacted": True}
        with pytest.raises(ThreadError, match="unavailable"):
            await reader.read_field_content(
                guest, thread_id, source, result.id, result.ordinal, "value", result.content_refs["value"].id
            )
        assert await store.display_index.sidecar(thread_id, source) is None
        await reader.materialize(thread_id, source)
        assert await reader.read_window(scope, thread_id, source) == window
        sidecar = await store.display_index.sidecar(thread_id, source)
        display = await reader._read_owned_display(sidecar, source)
        links = {
            link.key: (link.item_id, link.field)
            async for pointer in display.view(store.objects).pages()
            for link in (await read_page(store.objects, pointer)).links
            if link.kind == "legacy"
        }
        assert links["1:1"] == (second.id, "arguments")
        assert links["2:0"] == (result.id, "value")
        assert links["3:1"] == (text.id, "text")
        stored = await store.read_continuation(thread_id, ref, include_display=True)
        assert stored.display is not None
        restored = await read_display(store.objects, stored.display)
        assert display_entries(restored) == display_entries(original)
        assert restored.completed == original.completed


@pytest.mark.parametrize("missing", ["page", "content"])
async def test_clear_context_rebuilds_damaged_sidecar_before_durable_publication(tmp_path, monkeypatch, missing):
    original = import_display_history(
        [
            ModelRequest(parts=[UserPromptPart("old input")]),
            ModelResponse(parts=[TextPart("Old full value. " * 3000)]),
            ModelRequest(parts=[UserPromptPart("new input")]),
            ModelResponse(parts=[TextPart("latest reply")]),
        ]
    )
    async with selected(tmp_path, monkeypatch, original, legacy=True) as (app, store, thread_id, ref, _):
        source, reader = ref.logical_digest, store.display_reader
        await reader.materialize(thread_id, source)
        sidecar = await store.display_index.sidecar(thread_id, source)
        display = await reader._read_owned_display(sidecar, source)
        pointer = await anext(display.view(store.objects).pages())
        if missing == "page":
            broken = pointer.ref
        else:
            page = await read_page(store.objects, pointer)
            broken = next(edge.ref for edges in page.fields.values() for edge in edges if edge.field == "text")
        store.objects._path_for(broken).unlink()

        await app.clear_thread_context(thread_id=thread_id, expected_continuation_id=source)
        assert await store.display_index.sidecar(thread_id, source) is None
        assert store.objects._path_for(broken).exists()
        thread = await store.threads.get(thread_id)
        assert thread is not None and thread.continuation is not None and thread.continuation != ref
        saved = await store.read_continuation(thread_id, thread.continuation, include_display=True)
        assert saved.display is not None
        assert display_entries(await read_display(store.objects, saved.display)) == display_entries(original)
        assert (await store.checkpoints.sweep(dry_run=True)).status == "complete"


async def test_context_header_write_does_not_uncheck_concurrent_materialization(tmp_path, monkeypatch):
    async with selected(tmp_path, monkeypatch, history(2), legacy=True) as (app, store, thread_id, ref, _):
        _, other, other_ref, _ = await select_history(app, history(3), legacy=True)
        reader, source = store.display_reader, ref.logical_digest
        write = store.display_index.select

        async def write_after_materialization(thread, source_id, header, display=None):
            if thread == thread_id and not header.materialization_checked:
                await reader.materialize(thread_id, source)
            return await write(thread, source_id, header, display)

        monkeypatch.setattr(store.display_index, "select", write_after_materialization)
        thread = await store.threads.get(thread_id)
        assert thread is not None
        assert (await context_header(store, thread)).context_empty is True
        merged = await store.display_index.read_header(thread_id, source)
        assert merged is not None and merged.materialization_checked and merged.context_empty is True
        reader.request_materialization(thread_id)
        assert await reader.migrate_next()
        assert await store.display_index.sidecar(other, other_ref.logical_digest) is not None


async def test_app_joins_cancelled_display_migration_worker_and_pipes(tmp_path, monkeypatch):
    started = asyncio.Event()
    processes = []
    open_pipes = display_worker.NativeProcessTrees.open_pipes

    @asynccontextmanager
    async def blocked_worker(trees, _argv, cwd, environment):
        # This peer never returns a migration result. App shutdown must reap it.
        argv = (sys.executable, "-c", "import sys, time; sys.stdin.buffer.readline(); time.sleep(60)")
        async with open_pipes(trees, argv, cwd, environment) as process:
            processes.append(process)
            started.set()
            yield process

    monkeypatch.setattr(display_worker.NativeProcessTrees, "open_pipes", blocked_worker)
    async with asyncio.timeout(15), selected(tmp_path, monkeypatch, history(2), legacy=True) as (app, store, *_):
        app._background_tasks.start_soon(store.display_reader.migrate_next)
        await started.wait()
    (process,) = processes
    assert process.returncode is not None
    assert process.stdin.is_closing()
    assert process.stdout.at_eof() and process.stderr.at_eof()


async def test_open_while_workers_build_rejects_superseded_source(tmp_path, monkeypatch):
    async with selected(tmp_path, monkeypatch, history(5), legacy=True) as (app, store, thread_id, ref, value):
        _, other, other_ref, _ = await select_history(app, history(3), legacy=True)
        reader = store.display_reader
        source = ref.logical_digest
        owner = DisplayAccess(allowed)
        started, release = asyncio.Event(), asyncio.Event()
        run = display_reader.build_sidecar_in_worker

        async def build(settings, selected_ref, selected_thread):
            if selected_thread == thread_id:
                started.set()
                await release.wait()
            return await run(settings, selected_ref, selected_thread)

        monkeypatch.setattr(display_reader, "build_sidecar_in_worker", build)
        reader.request_materialization(thread_id)
        async with asyncio.timeout(30), asyncio.TaskGroup() as tasks:
            first = tasks.create_task(reader.migrate_next())
            await started.wait()
            # Scrolling and another worker both make progress under the first source lock.
            window = await reader.read_window(owner, thread_id, source, limit=2)
            assert [item.ordinal for item in window.items] == [9, 10]
            assert await reader.migrate_next(1)
            assert await store.display_index.sidecar(other, other_ref.logical_digest) is not None
            replacement = await publish_continuation(store.objects, value)
            await store.threads.select_continuation(
                thread_id=thread_id, expected=ref, replacement=replacement, read_model=ThreadReadModel()
            )
            release.set()
        assert not first.result()
        assert await store.display_index.sidecar(thread_id, source) is None
        with pytest.raises(ThreadError, match="changed"):
            await reader.read_window(owner, thread_id, source, cursor=window.earlier_cursor)


@pytest.mark.parametrize("legacy", [False, True])
async def test_conversation_window_covers_turns_across_a_long_work_log(tmp_path, monkeypatch, legacy):
    now = datetime(2026, 1, 1, tzinfo=UTC)
    messages = [
        message
        for index in range(7)
        for message in (
            ModelRequest(parts=[UserPromptPart(f"prompt {index}")], timestamp=now),
            ModelResponse(
                parts=[
                    *([ThinkingPart("Plan step") for _ in range(410)] if index == 6 else []),
                    TextPart(f"answer {index}"),
                ],
                timestamp=now,
            ),
        )
    ]
    async with selected(tmp_path, monkeypatch, import_display_history(messages), legacy=legacy) as (
        _,
        store,
        thread_id,
        ref,
        _,
    ):
        reader, scope, source = store.display_reader, DisplayAccess(allowed), ref.logical_digest
        tail = await reader.read_window(scope, thread_id, source, window="conversation")
        assert 410 < len(tail.items) <= 512
        assert len(tail.turns) == 4
        first, last = tail.items[0].ordinal, tail.items[-1].ordinal
        assert first == tail.turns[0].input_ordinal
        assert [item.ordinal for item in tail.items] == list(range(first, last + 1))
        assert tail.later_cursor is None
        prior = await reader.read_window(scope, thread_id, source, cursor=tail.earlier_cursor)
        assert prior.items[-1].ordinal == first - 1
        assert len((await reader.read_window(scope, thread_id, source)).items) == 64


@pytest.mark.parametrize("guest,max_items,max_pages", [(False, 512, 8), (True, 256, 4)])
async def test_conversation_window_stops_at_raw_budget(tmp_path, monkeypatch, guest, max_items, max_pages):
    original = import_display_history(
        [
            ModelRequest(parts=[UserPromptPart("prompt")]),
            ModelResponse(parts=[ThinkingPart("reasoning") for _ in range(640)]),
        ]
    )
    async with selected(tmp_path, monkeypatch, original) as (_, store, thread_id, ref, _):
        seen = []
        read_model = store.objects.read_model

        async def record(reference, model):
            seen.append(reference.object_kind)
            return await read_model(reference, model)

        monkeypatch.setattr(store.objects, "read_model", record)
        reader = store.display_reader
        scope = DisplayAccess(allowed, guest=guest)
        tail = await reader.read_window(scope, thread_id, ref.logical_digest, window="conversation")
        assert len(tail.items) == max_items
        assert tail.earlier_cursor
        assert seen.count(ObjectKind.display_page) <= max_pages
        if guest:
            assert all(not turn.preview and not turn.output_preview for turn in tail.turns)


@pytest.mark.parametrize("preview_size,single_item", [(30_000, False), (600_000, True)])
async def test_conversation_window_accounts_for_encoded_response(tmp_path, monkeypatch, preview_size, single_item):
    original = history(35)
    async with selected(tmp_path, monkeypatch, original) as (_, store, thread_id, ref, _):
        reader = store.display_reader
        project = reader._project

        async def large(scope, page, raw):
            projected = await project(scope, page, raw)
            return projected.model_copy(update={"content": {"text": "火\n" * preview_size}})

        monkeypatch.setattr(reader, "_project", large)
        tail = await reader.read_window(DisplayAccess(allowed), thread_id, ref.logical_digest, window="conversation")
        size = len(tail.model_dump_json().encode())
        if single_item:
            assert len(tail.items) == 1 and size > 512 * 1024
        else:
            assert len(tail.items) > 1 and size <= 512 * 1024
            assert size + preview_size * 5 > 512 * 1024
        assert tail.earlier_cursor


def test_conversation_window_accepts_one_target_without_limit():
    from a13n_harness_ui.surfaces import DisplayQuery
    from pydantic import ValidationError

    for target in ({"cursor": "older"}, {"turn_id": "turn"}, {"item_id": "item", "ordinal": 1}):
        DisplayQuery.model_validate({"window": "conversation", **target})
    with pytest.raises(ValidationError, match="does not accept a limit"):
        DisplayQuery(window="conversation", limit=64)
    with pytest.raises(ValidationError, match="only one"):
        DisplayQuery(window="conversation", cursor="older", turn_id="turn")


def work_history(rows):
    return DisplayHistory(
        items=tuple(
            Item(
                id=f"work-{ordinal}",
                ordinal=ordinal,
                kind=kind,
                state="completed",
                first_stream_id="1-1",
                last_stream_id="1-2",
                started_at=datetime(2026, 1, 1, tzinfo=UTC),
                content=content,
            )
            for ordinal, (kind, content) in enumerate(rows, 1)
        )
    )


@pytest.mark.parametrize("legacy", [False, True])
async def test_conversation_scans_polluted_pages_and_jumps_to_original_coordinates(tmp_path, monkeypatch, legacy):
    noise = ("observation", {"name": "a13n.shell.status", "value": {"phase": "running"}})
    original = work_history(
        [
            ("text_message", {"role": "user", "text": "Old request"}),
            ("observation", {"type": "RUN_FINISHED"}),
            *([noise] * 1400),
            ("text_message", {"role": "user", "text": "Latest request"}),
            ("text_message", {"role": "assistant", "text": "Latest answer"}),
            *([noise] * 2600),
        ]
    )
    async with selected(tmp_path, monkeypatch, original, legacy=legacy) as (_, store, thread_id, ref, _):
        reader, source = store.display_reader, ref.logical_digest
        owner, guest = DisplayAccess(allowed), DisplayAccess(allowed, guest=True)
        count = len(original.items)
        raw = await reader.read_window(owner, thread_id, source)
        assert [row.ordinal for row in raw.items] == list(range(count - 63, count + 1))
        assert all(row.content["name"] == "a13n.shell.status" for row in raw.items)
        tail = await reader.read_window(owner, thread_id, source, window="conversation")
        assert tail.covered_last == count and tail.later_cursor is None
        assert [row.content.get("text") for row in tail.items] == ["Latest request", "Latest answer"]
        assert tail.covered_first and count - tail.covered_first < 3072
        assert tail.earlier_cursor
        first = await reader.read_window(owner, thread_id, source, window="conversation", cursor=tail.earlier_cursor)
        assert first.covered_last == tail.covered_first - 1 and first.covered_first == 1
        assert [row.ordinal for row in first.items] == [1]
        assert first.later_cursor and first.earlier_cursor is None
        later = await reader.read_window(owner, thread_id, source, window="conversation", cursor=first.later_cursor)
        assert (later.covered_first, later.covered_last) == (tail.covered_first, count)
        assert later.items == tail.items

        empty = await reader.read_window(guest, thread_id, source, window="conversation")
        assert not empty.items and empty.covered_last == count and empty.covered_first
        assert count - empty.covered_first < 1024 and empty.earlier_cursor and empty.later_cursor is None
        preceding = await reader.read_window(
            guest, thread_id, source, window="conversation", cursor=empty.earlier_cursor
        )
        assert preceding.covered_last == empty.covered_first - 1 and preceding.later_cursor
        assert all(not turn.preview and turn.output_preview is None for turn in preceding.turns)

        jumped = await reader.read_window(owner, thread_id, source, window="conversation", turn_id="work-1")
        assert jumped.items[0].id == "work-1"
        telemetry = original.items[-121]
        exact = await reader.read_window(
            guest, thread_id, source, window="conversation", item=(telemetry.id, telemetry.ordinal)
        )
        (placeholder,) = exact.items
        assert (placeholder.id, placeholder.ordinal) == (telemetry.id, telemetry.ordinal)
        assert not placeholder.content and not placeholder.content_refs
        with pytest.raises(ThreadError) as missing:
            await reader.read_window(
                owner, thread_id, source, window="conversation", item=("another-item", telemetry.ordinal)
            )
        assert missing.value.code == "display_content_missing"


@pytest.mark.parametrize("legacy", [False, True])
async def test_conversation_skips_nonrenderable_inline_harness_context(tmp_path, monkeypatch, legacy):
    payloads = (
        {"type": "memory_context"},
        {"type": "skills_catalog_resolved"},
        {"type": "environment_changed", "kind": "replaced"},
        {"type": "environment_changed", "kind": "availability_changed"},
        {"type": "memory_context", "large": "x" * 25_000},
    )
    values = [{"event": {"payload": payload}} for payload in payloads] + [{"omitted": True}]
    original = work_history([("observation", {"name": "a13n.harness.context", "value": value}) for value in values])
    async with selected(tmp_path, monkeypatch, original, legacy=legacy) as (_, store, thread_id, ref, _):
        access = DisplayAccess(allowed)
        reader = store.display_reader
        raw = await reader.read_window(access, thread_id, ref.logical_digest)
        assert [item.ordinal for item in raw.items] == list(range(1, 7))
        assert "value" in raw.items[4].content_refs
        window = await reader.read_window(access, thread_id, ref.logical_digest, window="conversation")
        assert (window.covered_first, window.covered_last) == (1, 6)
        assert window.items == raw.items[3:]


async def test_conversation_hydrates_original_json_with_escaped_lone_surrogates(tmp_path, monkeypatch):
    # The persisted string encodes as UTF-8. Decoding its inner JSON is what
    # introduces the lone surrogate into a prospective structured preview.
    payload = dumps({"text": "\ud800", "path": "\udc00", "extra": "x" * 600})
    original = work_history([("tool_call", {"toolCallName": "view", "value": payload})])
    async with selected(tmp_path, monkeypatch, original) as (_, store, thread_id, ref, _):
        reader = store.display_reader
        for guest in (False, True):
            access = DisplayAccess(allowed, guest=guest)
            window = await reader.read_window(access, thread_id, ref.logical_digest, window="conversation")
            (item,) = window.items
            preview = item.content["value"]
            assert isinstance(preview, str) and payload.startswith(preview) and len(preview.encode()) == 512
            value_ref = item.content_refs["value"]
            assert value_ref.id.startswith("inline_") and value_ref.size_bytes == len(payload.encode())
            assert r"\ud800" in window.model_dump_json()
            full = await reader.read_field_content(
                access, thread_id, ref.logical_digest, item.id, item.ordinal, "value", value_ref.id
            )
            assert full.value == payload and not full.truncated


@pytest.mark.parametrize("value", [{"path": "\ud800"}, ["\udfff"]])
async def test_wire_preview_of_unencodable_structured_value_can_be_serialized(value):
    (item,) = work_history([("tool_call", {"toolCallName": "view", "value": value})]).items
    preview = compact_work(item)
    assert preview.content["value"] == ({} if isinstance(value, dict) else [])
    assert not preview.content_refs
    assert preview.model_dump_json()


async def test_wire_work_previews_hydrate_only_authorized_exact_fields(tmp_path, monkeypatch):
    thought = "火 🙂 visible reasoning\n" * 250
    external_thought = "Previously externalized thought\n" * 900
    path = "src/really-important-module.py"
    args = dumps({"path": path, "command": "printf " + "extra " * 300, "payload": thought}, ensure_ascii=False)
    body = {
        "ok": False,
        "execution_id": "exec-exact-id",
        "status": {"phase": "exited", "exit_code": 42},
        "stdout": {"text": thought, "content_complete": False, "omitted_before_bytes": 200},
    }
    parts = [{"type": "text", "text": thought}]
    edit = {"alias": "workspace", "file_path": path, "before": thought, "after": thought[::-1]}
    downloads = [{"ok": True, "url": f"https://example.com/{index}/" + "x" * 250} for index in range(16)]
    executions = [{"execution_id": f"exec-{index}", "tool_name": "shell_exec", "error": "x" * 80} for index in range(8)]
    original = work_history(
        [
            ("reasoning_message", {"text": thought}),
            ("reasoning_message", {"text": external_thought}),
            (
                "tool_call",
                {
                    "toolCallName": "shell_exec",
                    "arguments_complete": True,
                    "arguments": args,
                    "value": body,
                    "result_parts": parts,
                    "applied_edit": edit,
                },
            ),
            ("tool_call", {"toolCallName": "ask_user_question", "arguments_complete": True, "arguments": args}),
            ("tool_call", {"toolCallName": "post_to_inbox", "arguments_complete": True, "arguments": args}),
            ("tool_call", {"toolCallName": "download", "value": downloads}),
            ("tool_call", {"toolCallName": "tool_execution_info", "result": dumps(executions)}),
            (
                "tool_call",
                {
                    "toolCallName": "forward",
                    "arguments_complete": True,
                    "arguments": {
                        "tool": "ask_user_question_async",
                        "padding": thought,
                    },
                },
            ),
        ]
    )
    async with selected(tmp_path, monkeypatch, original) as (_, store, thread_id, ref, _):
        owner, guest = DisplayAccess(allowed), DisplayAccess(allowed, guest=True)
        reader, source = store.display_reader, ref.logical_digest
        raw = await reader.read_window(owner, thread_id, source)
        wire = await reader.read_window(owner, thread_id, source, window="conversation")
        thinking, external, tool, question, inbox, download, execution_list, private = wire.items
        assert not raw.items[0].content_refs and raw.items[0].content["text"] == thought
        assert thought.startswith(thinking.content["text"]) and len(thinking.content["text"].encode()) <= 512
        ref0 = raw.items[1].content_refs["text"]
        assert external.content_refs["text"].model_dump(exclude={"preview"}) == ref0.model_dump(exclude={"preview"})
        assert len(external.content_refs["text"].preview.encode()) <= 512
        assert tool.content["arguments"]["path"] == path
        assert tool.content["arguments"]["command"].startswith("printf ")
        assert tool.content["value"] == {**body, "stdout": {"content_complete": False, "omitted_before_bytes": 200}}
        assert tool.content["result_parts"] == [] and tool.content["applied_edit"] == {
            "alias": "workspace",
            "file_path": path,
            "omitted": True,
        }
        assert question.content["arguments"] == inbox.content["arguments"] == args
        assert not question.content_refs and not inbox.content_refs
        assert download.content["value"] == []
        assert execution_list.content["result"] == {"executions_listed": len(executions)}

        async def hydrate(scope, row, field, *, ref_id=None, source_id=source):
            return await reader.read_field_content(
                scope, thread_id, source_id, row.id, row.ordinal, field, ref_id or row.content_refs[field].id
            )

        for row, field, expected in (
            (thinking, "text", thought),
            (external, "text", external_thought),
            (tool, "arguments", args),
            (tool, "value", body),
            (tool, "result_parts", parts),
            (tool, "applied_edit", edit),
            (download, "value", downloads),
            (execution_list, "result", dumps(executions)),
        ):
            full = await hydrate(owner, row, field)
            assert full.value == expected and not full.truncated
        assert thinking.content_refs["text"].size_bytes == len(thought.encode())
        assert (await hydrate(guest, thinking, "text")).value == thought
        assert (await hydrate(guest, tool, "arguments")).value == args
        guest_wire = await reader.read_window(guest, thread_id, source, window="conversation")
        assert guest_wire.items[-1].content == {"redacted": True}
        for scope, row, field, ref_id in (
            (owner, thinking, "text", "inline_wrong"),
            (owner, tool, "toolCallName", tool.content_refs["arguments"].id),
            (guest, private, "arguments", None),
            (guest, tool, "applied_edit", None),
        ):
            with pytest.raises(ThreadError) as missing:
                await hydrate(scope, row, field, ref_id=ref_id)
            assert missing.value.code == "display_content_missing"
        with pytest.raises(ThreadError) as changed:
            await hydrate(owner, thinking, "text", source_id="another-continuation")
        assert changed.value.code == "thread_history_continuation_changed"


@pytest.mark.parametrize("legacy", [False, True])
async def test_conversation_window_inlines_externalized_assistant_text(tmp_path, monkeypatch, legacy):
    long_input = "Long user prompt: " + "keep user input expandable on demand. " * 600
    peer_reply = "Peer reply: " + "nested peer content " * 1200
    compact_summary = "Compaction summary: " + "collapsed context summary body. " * 600
    long_reply = "Architecture summary\n\n" + "Keep the full assistant reply visible. " * 600 + "\n\nEnd marker."
    original = work_history(
        [
            ("text_message", {"role": "user", "text": long_input}),
            ("text_message", {"role": "assistant", "acpSessionId": "peer-session-1", "text": peer_reply}),
            (
                "text_message",
                {"role": "assistant", "text": compact_summary, "metadata": {"a13n.context": "compaction"}},
            ),
            ("text_message", {"role": "assistant", "text": long_reply}),
        ]
    )
    async with selected(tmp_path, monkeypatch, original, legacy=legacy) as (_, store, thread_id, ref, _):
        reader, source = store.display_reader, ref.logical_digest
        owner, guest = DisplayAccess(allowed), DisplayAccess(allowed, guest=True)

        raw = await reader.read_window(owner, thread_id, source)
        assert all("text" in item.content_refs for item in raw.items)

        owner_wire = await reader.read_window(owner, thread_id, source, window="conversation")
        user_item, peer_item, summary_item, reply_item = owner_wire.items
        assert "text" in user_item.content_refs and user_item.content["text"] != long_input
        assert "text" in peer_item.content_refs and peer_item.content["text"] != peer_reply
        assert "text" in summary_item.content_refs and summary_item.content["text"] != compact_summary
        assert not reply_item.content_refs and reply_item.content["text"] == long_reply

        guest_wire = await reader.read_window(guest, thread_id, source, window="conversation")
        guest_user, guest_peer, guest_summary, guest_reply = guest_wire.items
        assert "text" in guest_user.content_refs
        assert guest_peer.content == {"redacted": True} and not guest_peer.content_refs
        assert "text" in guest_summary.content_refs and guest_summary.content["text"] != compact_summary
        assert not guest_reply.content_refs and guest_reply.content["text"] == long_reply


async def test_conversation_window_respects_budget_when_inlining_assistant_text(tmp_path, monkeypatch):
    older_reply = "Older reply: " + ("甲" * 100 + "\n") * 1000  # ~301 KiB UTF-8
    newer_reply = "Newer reply: " + ("乙" * 100 + "\n") * 1000  # ~301 KiB UTF-8
    oversized_reply = "Oversized reply: " + ("丙" * 100 + "\n") * 1900  # ~572 KiB UTF-8
    original = work_history(
        [
            ("text_message", {"role": "user", "text": "first"}),
            ("text_message", {"role": "assistant", "text": older_reply}),
            ("text_message", {"role": "user", "text": "second"}),
            ("text_message", {"role": "assistant", "text": newer_reply}),
        ]
    )
    async with selected(tmp_path, monkeypatch, original) as (_, store, thread_id, ref, _):
        reader, source = store.display_reader, ref.logical_digest
        owner, guest = DisplayAccess(allowed), DisplayAccess(allowed, guest=True)

        content_reads: list[str] = []
        read_model = store.objects.read_model

        async def record(reference, model):
            if reference.object_kind == ObjectKind.display_content:
                content_reads.append(reference.logical_digest)
            return await read_model(reference, model)

        monkeypatch.setattr(store.objects, "read_model", record)

        tail = await reader.read_window(owner, thread_id, source, window="conversation")
        assert len(content_reads) == 1
        assert [item.content["text"] for item in tail.items] == ["second", newer_reply]
        assert not tail.items[-1].content_refs
        assert tail.earlier_cursor

        earlier = await reader.read_window(owner, thread_id, source, window="conversation", cursor=tail.earlier_cursor)
        assert [item.content["text"] for item in earlier.items] == ["first", older_reply]
        assert not earlier.items[-1].content_refs

        # For a guest (256 KiB budget), a 301 KiB reply exceeds the window cap and stays externalized for auto-load.
        guest_tail = await reader.read_window(guest, thread_id, source, window="conversation")
        guest_reply = guest_tail.items[-1]
        assert "text" in guest_reply.content_refs
        hydrated_guest = await reader.read_field_content(
            guest, thread_id, source, guest_reply.id, guest_reply.ordinal, "text", guest_reply.content_refs["text"].id
        )
        assert hydrated_guest.value == newer_reply and not hydrated_guest.truncated

    oversized_history = work_history(
        [
            ("text_message", {"role": "user", "text": "huge"}),
            ("text_message", {"role": "assistant", "text": oversized_reply}),
        ]
    )
    async with selected(tmp_path, monkeypatch, oversized_history) as (_, store, thread_id, ref, _):
        reader, source = store.display_reader, ref.logical_digest
        owner = DisplayAccess(allowed)
        tail = await reader.read_window(owner, thread_id, source, window="conversation")
        reply = tail.items[-1]
        assert "text" in reply.content_refs
        hydrated = await reader.read_field_content(
            owner, thread_id, source, reply.id, reply.ordinal, "text", reply.content_refs["text"].id
        )
        assert hydrated.value == oversized_reply and not hydrated.truncated

    # Raw UTF-8 fits 512 KiB, but JSON escaping expands it past the wire budget;
    # optional inlining falls back to ContentRef instead of exceeding max_bytes.
    escaped_reply = "a\\" * 220_000  # 440,000 B raw UTF-8 -> ~660,000 B JSON-encoded
    escaped_history = work_history(
        [
            ("text_message", {"role": "user", "text": "escaped"}),
            ("text_message", {"role": "assistant", "text": escaped_reply}),
        ]
    )
    async with selected(tmp_path, monkeypatch, escaped_history) as (_, store, thread_id, ref, _):
        reader, source = store.display_reader, ref.logical_digest
        owner = DisplayAccess(allowed)
        tail = await reader.read_window(owner, thread_id, source, window="conversation")
        assert len(tail.model_dump_json().encode()) <= 512 * 1024
        reply = tail.items[-1]
        assert "text" in reply.content_refs
        hydrated = await reader.read_field_content(
            owner, thread_id, source, reply.id, reply.ordinal, "text", reply.content_refs["text"].id
        )
        assert hydrated.value == escaped_reply and not hydrated.truncated
