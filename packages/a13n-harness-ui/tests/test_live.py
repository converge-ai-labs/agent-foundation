from __future__ import annotations

import pytest
from a13n_harness_ui.errors import LivePresentationError
from a13n_harness_ui.live import HarnessUiLiveHub, HarnessUiSummaryHub, LiveCursor, SummaryCursor
from ag_ui.core.events import TextMessageContentEvent

pytestmark = pytest.mark.anyio


def _text_event(value: str) -> TextMessageContentEvent:
    return TextMessageContentEvent(timestamp=1, message_id="message-1", delta=value)


async def test_idle_root_byte_budget_keeps_subscribed_roots_until_unsubscribe() -> None:
    hub = HarnessUiLiveHub(epoch="live-test", idle_root_bytes=3000)
    cursor = LiveCursor(epoch="live-test", sequence=0)
    async with hub.subscribe(root_thread_id="root", after=cursor) as subscriber:
        await hub.publish(
            run_kind="root",
            root_thread_id="root",
            parent_thread_id=None,
            thread_id="root",
            run_id="run",
            events=(_text_event("x" * 6000),),
        )
        assert (await subscriber.receive()).payload is not None
        assert await hub.snapshot(root_thread_id="root")
    assert await hub.snapshot(root_thread_id="root") == ()
    with pytest.raises(LivePresentationError) as error:
        async with hub.subscribe(root_thread_id="root", after=cursor):
            pytest.fail("An evicted idle suffix must request fallback")
    assert error.value.code == "live_cursor_expired"


@pytest.mark.parametrize("scope", [None, "root"])
async def test_rich_delta_retention_expires_old_cursors(scope) -> None:
    from ag_ui.core.events import ToolCallArgsEvent

    hub = HarnessUiLiveHub(epoch="live-test", active_root_ring_bytes=50_000)
    for _ in range(3):
        await hub.publish(
            run_kind="root",
            root_thread_id="root",
            parent_thread_id=None,
            thread_id="root",
            run_id="run",
            events=(ToolCallArgsEvent(tool_call_id="call", delta="x", raw_event={"data": "z" * 20_000}),),
        )
    retained = await hub.snapshot(root_thread_id=scope)
    assert retained[-1].payload is not None and "z" * 20_000 in str(retained[-1].payload)
    assert 1 <= len(retained) < 3
    with pytest.raises(LivePresentationError) as error:
        async with hub.subscribe(root_thread_id=scope, after=LiveCursor(epoch="live-test", sequence=0)):
            pytest.fail("The oldest rich delta exceeded the retained byte budget")
    assert error.value.code == "live_cursor_expired"


async def test_simple_delta_still_obeys_the_encoded_payload_limit() -> None:
    hub = HarnessUiLiveHub()
    await hub.publish(
        run_kind="root",
        root_thread_id="root",
        parent_thread_id=None,
        thread_id="root",
        run_id="run",
        events=(_text_event("\x00" * 11_000),),
    )
    [event] = await hub.snapshot(root_thread_id="root")
    assert event.payload is None and event.payload_omitted


async def test_terminal_byte_budget_expires_replay_without_unpinning_an_active_run() -> None:
    from datetime import UTC, datetime

    from a13n_harness import HarnessEvent
    from a13n_harness_ui.display_history import DisplayHistoryCollector
    from pydantic_ai.messages import PartStartEvent, TextPart

    hub = HarnessUiLiveHub(epoch="live-test", terminal_stream_bytes=3000)

    async def publish(thread: str) -> None:
        collector = DisplayHistoryCollector(())
        collector.observe(
            HarnessEvent(
                thread_id=thread,
                run_id=f"run-{thread}",
                sequence=1,
                occurred_at=datetime.now(UTC),
                event=PartStartEvent(index=0, part=TextPart(content="x" * 6000)),
            )
        )
        await hub.publish(
            run_kind="root",
            root_thread_id=thread,
            parent_thread_id=None,
            thread_id=thread,
            run_id=f"run-{thread}",
            events=(),
            display=collector.drain(),
        )

    await publish("terminal")
    await publish("active")
    await hub.finish_root(thread_id="terminal", run_id="run-terminal", saved_continuation_id=None)
    with pytest.raises(LivePresentationError) as error:
        async with hub.subscribe(root_thread_id="terminal", after=LiveCursor(epoch="live-test", sequence=0)):
            pytest.fail("An evicted terminal prefix must request fallback")
    assert error.value.code == "live_cursor_expired"
    async with hub.subscribe(root_thread_id="terminal") as subscriber:
        assert subscriber.take_root_stream() is None
    async with hub.subscribe(root_thread_id="active") as subscriber:
        assert subscriber.take_root_stream() is not None
        cursor = subscriber.cursor
        await hub.finish_root(thread_id="active", run_id="run-active", saved_continuation_id=None)
        assert subscriber.capture_root_stream("run-active") is not None
        async with hub.subscribe(root_thread_id="active", after=cursor) as resumed:
            assert resumed.cursor == cursor


async def test_live_hub_cutover_follows_complete_root_lineage_and_detaches_events() -> None:
    hub = HarnessUiLiveHub(epoch="live-test", ring_size=4, subscriber_buffer_size=2)
    await hub.publish(
        run_kind="root",
        root_thread_id="thread-1",
        parent_thread_id=None,
        thread_id="thread-1",
        run_id="run-1",
        events=(_text_event("before"),),
    )

    async with hub.subscribe(root_thread_id="thread-1") as subscription:
        assert subscription.cursor == LiveCursor(epoch="live-test", sequence=1)
        await hub.publish(
            run_kind="child",
            root_thread_id="thread-1",
            parent_thread_id="thread-1",
            thread_id="thread-child",
            run_id="run-child",
            execution_id="execution-1",
            events=(_text_event("child"),),
        )
        await hub.publish(
            run_kind="root",
            root_thread_id="thread-2",
            parent_thread_id=None,
            thread_id="thread-2",
            run_id="run-2",
            events=(_text_event("other"),),
        )
        retained = await subscription.receive()
        assert retained.sequence == 2
        assert retained.root_thread_id == "thread-1"
        assert retained.parent_thread_id == "thread-1"
        assert retained.thread_id == "thread-child"
        assert retained.payload is not None
        assert retained.payload["delta"] == "child"
        retained.payload["delta"] = "changed"

    snapshot = await hub.snapshot(root_thread_id="thread-1")
    assert snapshot[-1].payload is not None
    assert snapshot[-1].payload["delta"] == "child"
    await hub.close()


async def test_live_hub_requires_reset_when_subscriber_or_cursor_falls_behind() -> None:
    hub = HarnessUiLiveHub(epoch="live-test", ring_size=2, subscriber_buffer_size=1)

    async with hub.subscribe(root_thread_id="thread-1") as subscription:
        for value in ("first", "second"):
            await hub.publish(
                run_kind="root",
                root_thread_id="thread-1",
                parent_thread_id=None,
                thread_id="thread-1",
                run_id="run-1",
                events=(_text_event(value),),
            )
        with pytest.raises(LivePresentationError) as slow:
            await subscription.receive()
        assert subscription.recover_root_stream("run-1") is None
        with pytest.raises(LivePresentationError):
            subscription.drain_pending()
    assert slow.value.code == "live_cursor_expired"

    await hub.publish(
        run_kind="root",
        root_thread_id="thread-1",
        parent_thread_id=None,
        thread_id="thread-1",
        run_id="run-1",
        events=(_text_event("third"),),
    )
    with pytest.raises(LivePresentationError) as expired:
        async with hub.subscribe(after=LiveCursor(epoch="live-test", sequence=0)):
            pass
    assert expired.value.code == "live_cursor_expired"
    await hub.close()


async def test_live_hub_omits_oversized_payloads() -> None:
    hub = HarnessUiLiveHub()
    await hub.publish(
        run_kind="child",
        root_thread_id="thread-root",
        parent_thread_id="thread-root",
        thread_id="thread-1",
        run_id="run-1",
        execution_id="execution-1",
        events=(_text_event("x" * (65 * 1024)),),
    )

    event = (await hub.snapshot())[0]
    assert event.run_kind == "child"
    assert event.execution_id == "execution-1"
    assert event.payload is None
    assert event.payload_omitted
    await hub.close()


async def test_summary_hub_emits_lightweight_replayable_invalidation_hints() -> None:
    hub = HarnessUiSummaryHub(epoch="live-test", ring_size=4, subscriber_buffer_size=2)
    await hub.publish(kind="configuration")

    async with hub.subscribe(after=SummaryCursor(epoch="live-test", sequence=0)) as subscription:
        first = await subscription.receive()
        assert first.kind == "configuration"
        await hub.publish(
            kind="child_execution",
            root_thread_id="thread-root",
            thread_id="thread-child",
            execution_id="execution-1",
        )
        child = await subscription.receive()

    assert child.root_thread_id == "thread-root"
    assert child.thread_id == "thread-child"
    assert child.execution_id == "execution-1"
    await hub.close()


async def test_large_compaction_summary_reaches_live_renderer_without_payload_omission() -> None:
    from datetime import UTC, datetime

    from a13n_harness import HarnessEvent
    from a13n_harness.capabilities import CompactionSummaryEvent
    from a13n_harness_ui.interactive.rendering import Status, StreamRenderer
    from a13n_stream_protocol import HarnessAguiObserver

    summary = "Complete summary.\n" * 8000
    source = HarnessEvent(
        thread_id="thread-1",
        run_id="run-1",
        sequence=0,
        occurred_at=datetime.now(UTC),
        event=CompactionSummaryEvent(operation_id="compact-1", summary=summary),
    )
    hub = HarnessUiLiveHub()
    await hub.publish(
        run_kind="root",
        root_thread_id="thread-1",
        parent_thread_id=None,
        thread_id="thread-1",
        run_id="run-1",
        events=HarnessAguiObserver().observe(source),
    )
    renderer = StreamRenderer(Status())
    for event in await hub.snapshot():
        assert not event.payload_omitted
        renderer.ingest(event.event_type, event.payload, run_id=event.run_id)
    assert next(iter(renderer.transcript.blocks.values())).source == "Compacting context…"
    renderer.ingest(
        "CUSTOM",
        {
            "name": "a13n.harness.context",
            "value": {"event": {"payload": {"type": "compaction_completed", "operation_id": "compact-1"}}},
        },
        run_id="run-1",
    )
    blocks = list(renderer.transcript.blocks.values())
    assert blocks[0].source.endswith(summary)
    assert blocks[0].kind == "compact"
    assert not renderer.assistant_seen


async def test_large_fragment_batch_reaches_an_active_bounded_subscriber() -> None:
    import asyncio
    from datetime import UTC, datetime

    from a13n_harness import HarnessEvent
    from a13n_harness.toolsets.events import FileEditAppliedEvent
    from a13n_stream_protocol import CustomEventAssembler, HarnessAguiObserver

    content = "line\n" * 40000
    source = HarnessEvent(
        thread_id="thread-one",
        run_id="run-one",
        sequence=0,
        occurred_at=datetime.now(UTC),
        event=FileEditAppliedEvent(file_path="large.txt", before=content, after=content + "final"),
    )
    events = HarnessAguiObserver().observe(source)
    assert len(events) > 64
    hub = HarnessUiLiveHub()
    assembler = CustomEventAssembler()
    complete = []
    async with hub.subscribe() as subscription:

        async def consume():
            for _ in events:
                event = await subscription.__anext__()
                assert event.payload is not None
                result = assembler.accept(event.payload)
                if result is not None:
                    complete.append(result)

        consumer = asyncio.create_task(consume())
        try:
            await hub.publish(
                run_kind="root",
                root_thread_id="thread-one",
                parent_thread_id=None,
                thread_id="thread-one",
                run_id="run-one",
                events=events,
            )
            await asyncio.wait_for(consumer, 3)
        finally:
            consumer.cancel()
            await asyncio.gather(consumer, return_exceptions=True)
    assert len(complete) == 1
    assert complete[0]["value"]["event"]["after"] == content + "final"
    assert not assembler.gap
    await hub.close()


async def test_child_display_does_not_treat_input_or_compaction_as_an_answer() -> None:
    from datetime import UTC, datetime

    from a13n_harness import HarnessEvent
    from a13n_harness.capabilities import CompactionSummaryEvent
    from a13n_harness.events import input_events
    from a13n_harness_ui.subagent_operator import CompactChildDisplay, _DisplayCompactor
    from a13n_stream_protocol import HarnessAguiObserver
    from pydantic_ai.messages import PartEndEvent, PartStartEvent, TextContent, TextPart

    observer = HarnessAguiObserver()
    display = _DisplayCompactor(CompactChildDisplay())
    for sequence, event in enumerate(
        [
            *input_events(
                [TextContent("visible question"), TextContent("hidden guidance", metadata={"display": False})],
                source="user",
                input_id="input-one",
            ),
            CompactionSummaryEvent(operation_id="compact-1", summary="summary content"),
            PartStartEvent(index=0, part=TextPart("actual answer")),
            PartEndEvent(index=0, part=TextPart("actual answer")),
        ]
    ):
        source = HarnessEvent(
            thread_id="thread-1", run_id="run-1", sequence=sequence, occurred_at=datetime.now(UTC), event=event
        )
        display.observe(observer.observe(source))
    assert [activity.text for activity in display.snapshot().activities] == ["actual answer"]


async def test_root_compact_bootstrap_survives_ring_eviction_and_publication_races() -> None:
    from datetime import UTC, datetime

    from a13n_harness import HarnessEvent
    from a13n_harness_ui.display_history import DisplayHistoryCollector
    from pydantic_ai.messages import PartDeltaEvent, PartStartEvent, TextPart, TextPartDelta

    collector = DisplayHistoryCollector(())
    hub = HarnessUiLiveHub(ring_size=2)

    def observe(sequence, value):
        collector.observe(
            HarnessEvent(
                thread_id="thread-root",
                run_id="run-root",
                sequence=sequence,
                occurred_at=datetime.now(UTC),
                event=value,
            )
        )
        return collector.drain()

    async def publish(changes):
        await hub.publish(
            run_kind="root",
            root_thread_id="thread-root",
            parent_thread_id=None,
            thread_id="thread-root",
            run_id="run-root",
            events=(),
            display=changes,
            base_continuation_id="saved-before",
        )

    await publish(observe(1, PartStartEvent(index=0, part=TextPart(content="begin"))))
    for index in range(2, 40):
        await publish(observe(index, PartDeltaEvent(index=0, delta=TextPartDelta(content_delta=str(index)))))
    count = len(collector.fold.items)
    # Accumulated but not published yet: this must appear only in subsequent live delivery.
    pending = observe(40, PartDeltaEvent(index=0, delta=TextPartDelta(content_delta="pending")))
    async with hub.subscribe(root_thread_id="thread-root") as subscription:
        replay = subscription.root_stream
        assert replay is not None
        assert collector.fold.observer.event_count == 0
        assert replay.summary.event_count == count + 1
        assert replay.summary.base_continuation_id == "saved-before"
        batches = list(replay.batches())
        events = [item for batch in batches for item in batch]
        assert all(len(batch) <= 16 for batch in batches)
        assert [item.index for item in events] == list(range(count + 1))
        assert events[-1].payload["value"]["position"]["sequence"] < pending.position.sequence
        assert events[0].payload["value"]["items"][0]["content"]["text"].startswith("begin")
        assert "pending" not in str(events[0].payload["value"]["items"])
        await publish(pending)
        delivered = await subscription.receive()
        assert delivered.sequence > subscription.root_stream.summary.event_count
        assert delivered.payload is not None and delivered.payload["delta"] == "pending"
        assert [item for batch in replay.batches() for item in batch] == events
        await hub.finish_root(thread_id="thread-root", run_id="run-root", saved_continuation_id="saved-after")
        assert "thread-root" not in hub._root_streams
        assert list(replay.batches()) == batches  # Existing delivery retains its finite reference.
    async with hub.subscribe(root_thread_id="thread-root") as subscription:
        assert subscription.root_stream is None
    await hub.close()


async def test_unsaved_root_retention_is_bounded_and_never_evicts_active_runs() -> None:
    from datetime import UTC, datetime

    from a13n_harness import HarnessEvent
    from pydantic_ai.messages import PartStartEvent, TextPart

    hub = HarnessUiLiveHub(ring_size=2)

    from a13n_harness_ui.display_history import DisplayHistoryCollector

    async def start(thread_id, run_id):
        collector = DisplayHistoryCollector(())
        collector.observe(
            HarnessEvent(
                thread_id=thread_id,
                run_id=run_id,
                sequence=1,
                occurred_at=datetime.now(UTC),
                event=PartStartEvent(index=0, part=TextPart(content="output")),
            )
        )
        await hub.publish(
            run_kind="root",
            root_thread_id=thread_id,
            parent_thread_id=None,
            thread_id=thread_id,
            run_id=run_id,
            events=(),
            display=collector.drain(),
        )

    for index in range(20):
        await start(f"thread-active-{index}", f"run-active-{index}")
    for index in range(257):
        thread_id = f"thread-{index}"
        await start(thread_id, f"run-{index}")
        await hub.finish_root(thread_id=thread_id, run_id=f"run-{index}", saved_continuation_id=None)
    assert len(hub._terminal_streams) == 256
    assert "thread-0" not in hub._root_streams
    for index in range(20):
        assert f"thread-active-{index}" in hub._root_streams
        assert f"thread-active-{index}" in hub._root_rings
    assert len(hub._root_rings) == 36
    await start("thread-256", "run-replacement")
    await hub.finish_root(thread_id="thread-256", run_id="run-256", saved_continuation_id="old-save")
    async with hub.subscribe(root_thread_id="thread-256") as subscription:
        assert subscription.root_stream is not None
        assert subscription.root_stream.summary.run_id == "run-replacement"
    assert "thread-256" not in hub._terminal_streams
    await hub.close()
    assert not hub._root_streams


async def test_root_replay_is_not_evicted_by_another_roots_events() -> None:
    hub = HarnessUiLiveHub(epoch="live-test", ring_size=2)

    async def publish(root: str) -> None:
        await hub.publish(
            run_kind="root",
            root_thread_id=root,
            parent_thread_id=None,
            thread_id=root,
            run_id="run-one",
            events=(_text_event(root),),
        )

    await publish("quiet")
    async with hub.subscribe(root_thread_id="quiet") as subscription:
        cursor = subscription.cursor
    for _ in range(10):
        await publish("noisy")
    await publish("quiet")
    async with hub.subscribe(root_thread_id="quiet", after=cursor) as resumed:
        assert (await resumed.receive()).root_thread_id == "quiet"
    # Sparse global sequence numbers do not imply that this root lost events.
    async with hub.subscribe(root_thread_id="never-published", after=cursor):
        pass
    await publish("quiet")
    await publish("quiet")
    with pytest.raises(LivePresentationError, match="no longer retained"):
        async with hub.subscribe(root_thread_id="quiet", after=cursor):
            pass
    # Root-ring cardinality is bounded too; evicted roots explicitly reset.
    for index in range(17):
        await publish(f"other-{index}")
    assert len(hub._root_rings) == 16
    with pytest.raises(LivePresentationError, match="no longer retained"):
        async with hub.subscribe(root_thread_id="quiet", after=cursor):
            pass
    await hub.close()


def test_compact_child_display_retains_scoped_media_after_serialization() -> None:
    from a13n_harness_ui.subagent_operator import CompactChildDisplay, _DisplayCompactor
    from ag_ui.core import ImagePart, ToolCallEndEvent, ToolCallResultEvent, ToolCallStartEvent, UrlSource

    display = _DisplayCompactor(CompactChildDisplay())
    for child in (None, "inline-child"):
        display.observe((ToolCallStartEvent(tool_call_id="same", tool_call_name="view", subagent_run_id=child),))
    for child in ("inline-child", None):
        display.observe(
            (
                ToolCallEndEvent(tool_call_id="same", subagent_run_id=child),
                ToolCallResultEvent(
                    tool_call_id="same",
                    message_id="result",
                    subagent_run_id=child,
                    content=[ImagePart(source=UrlSource(value="https://example.com/result.png"))],
                ),
            )
        )
    restored = CompactChildDisplay.model_validate_json(display.snapshot().model_dump_json())
    assert [activity.subagent_run_id for activity in restored.activities] == ["inline-child", None]
    assert all(
        activity.content_parts[0]["source"]["value"] == "https://example.com/result.png"
        for activity in restored.activities
    )


async def test_overflow_installs_one_compact_cut_and_requires_a_fresh_subscription() -> None:
    from datetime import UTC, datetime

    from a13n_harness import HarnessEvent
    from a13n_harness_ui.display_history import DisplayHistoryCollector
    from pydantic_ai.messages import PartDeltaEvent, PartStartEvent, TextPart, TextPartDelta

    collector = DisplayHistoryCollector(())
    hub = HarnessUiLiveHub()

    def observe(sequence, event):
        collector.observe(
            HarnessEvent(
                thread_id="root",
                run_id="run",
                sequence=sequence,
                occurred_at=datetime.now(UTC),
                event=event,
            )
        )

    observe(1, PartStartEvent(index=0, part=TextPart("prefix")))
    for sequence in range(2, 102):
        observe(sequence, PartDeltaEvent(index=0, delta=TextPartDelta("x")))
    assert not collector._observations
    cut = collector.drain()
    assert cut is not None and cut.reset
    async with hub.subscribe(root_thread_id="root") as subscription:
        await hub.publish(
            run_kind="root",
            root_thread_id="root",
            parent_thread_id=None,
            thread_id="root",
            run_id="run",
            events=(),
            display=cut,
        )
        reset = await subscription.receive()
        assert reset.payload["name"] == "a13n.display.reset"
        async with hub.subscribe(root_thread_id="root") as recovered:
            replay = recovered.root_stream
            assert replay is not None
            frames = [frame for batch in replay.batches() for frame in batch]
            assert frames[0].payload["value"]["items"][0]["content"]["text"] == "prefix" + "x" * 100
            assert frames[-1].payload["value"]["position"] == cut.position.model_dump()
            observe(102, PartDeltaEvent(index=0, delta=TextPartDelta("tail")))
            await hub.publish(
                run_kind="root",
                root_thread_id="root",
                parent_thread_id=None,
                thread_id="root",
                run_id="run",
                events=(),
                display=collector.drain(),
            )
            delta = await recovered.receive()
            assert delta.payload["delta"] == "tail"
            assert delta.display_position.sequence == cut.position.sequence + 1
    await hub.close()


async def test_subscribe_never_captures_half_of_a_raw_publication_batch() -> None:
    from a13n_harness_ui.display_history import DisplayPublication
    from a13n_stream_protocol.display import DisplayFold
    from anyio import create_task_group

    fold = DisplayFold("run", full_content=True)
    observations = fold.fold(
        [{"type": "TEXT_MESSAGE_CONTENT", "messageId": "message", "delta": str(index)} for index in range(20)]
    )
    cut = DisplayPublication(tuple(observations), tuple(fold.items.values()), fold.position)
    hub = HarnessUiLiveHub()
    captured = []

    async def publish():
        await hub.publish(
            run_kind="root",
            root_thread_id="root",
            parent_thread_id=None,
            thread_id="root",
            run_id="run",
            events=(),
            display=cut,
        )

    async def subscribe():
        async with hub.subscribe(root_thread_id="root") as subscription:
            if subscription.root_stream is not None:
                captured.append(subscription.root_stream)
                assert subscription.cursor.sequence == len(observations)

    async with create_task_group() as tasks:
        tasks.start_soon(publish)
        tasks.start_soon(subscribe)
    assert len(captured) == 1
    for replay in captured:
        frames = [frame for batch in replay.batches() for frame in batch]
        assert frames[0].payload["value"]["items"][0]["content"]["text"] == "".join(map(str, range(20)))
        assert frames[-1].payload["value"]["position"]["sequence"] == len(observations)
    await hub.close()


async def test_fanout_shares_private_events_and_detaches_each_delivery() -> None:
    from ag_ui.core import CustomEvent

    hub = HarnessUiLiveHub(epoch="epoch")
    source = CustomEvent(name="nested", value={"rows": [{"text": "original"}]})
    async with hub.subscribe(root_thread_id="root") as first, hub.subscribe(root_thread_id="root") as second:
        await hub.publish(
            run_kind="root",
            root_thread_id="root",
            parent_thread_id=None,
            thread_id="root",
            run_id="run",
            events=(source,),
        )
        source.value["rows"][0]["text"] = "producer mutation"
        stored = hub._ring[-1]
        # Queue references are private; consumers only receive detached objects.
        assert first._subscriber.receive._state.buffer[0] is stored
        assert second._subscriber.receive._state.buffer[0] is stored
        delivered = await first.receive()
        delivered.payload["value"]["rows"][0]["text"] = "consumer mutation"
        drained = second.drain_pending()[0]
        assert drained.payload["value"]["rows"][0]["text"] == "original"
        drained.payload["value"]["rows"].clear()
        async with hub.subscribe(root_thread_id="root", after=LiveCursor(epoch="epoch", sequence=0)) as resumed:
            assert (await resumed.receive()).payload["value"]["rows"][0]["text"] == "original"
    await hub.close()


async def test_snapshot_filters_before_detaching_and_preserves_suffix_budget(monkeypatch) -> None:
    from a13n_harness_ui.live import LiveEvent

    hub = HarnessUiLiveHub()
    for index in range(5):
        await hub.publish(
            run_kind="root",
            root_thread_id="root",
            parent_thread_id=None,
            thread_id="root",
            run_id="run",
            events=(_text_event(str(index)),),
        )
    full = await hub.snapshot(root_thread_id="root")
    budget = sum(len(event.model_dump_json().encode()) for event in full[1:4])
    copied = []
    original = LiveEvent.model_copy

    def copy(event, **kwargs):
        copied.append(event.sequence)
        return original(event, **kwargs)

    monkeypatch.setattr(LiveEvent, "model_copy", copy)
    suffix = await hub.snapshot(root_thread_id="root", through_sequence=4, max_bytes=budget)
    assert suffix == full[1:4]
    assert copied == [4, 3, 2]
    assert await hub.snapshot(root_thread_id="root", max_bytes=0) == ()
    await hub.close()


async def test_taken_bootstrap_releases_replay_but_preserves_refresh_and_new_runs() -> None:
    import gc
    import weakref

    from a13n_harness_ui.display_history import DisplayPublication
    from a13n_stream_protocol.display import DisplayFold

    hub = HarnessUiLiveHub()

    async def publish(run):
        fold = DisplayFold(run, full_content=True)
        observations = fold.fold([{"type": "TEXT_MESSAGE_CONTENT", "messageId": "m", "delta": run}])
        await hub.publish(
            run_kind="root",
            root_thread_id="root",
            parent_thread_id=None,
            thread_id="root",
            run_id=run,
            events=(),
            display=DisplayPublication(tuple(observations), tuple(fold.items.values()), fold.position),
        )

    await publish("first")
    async with hub.subscribe(root_thread_id="root") as subscription:
        replay = subscription.take_root_stream()
        reference = weakref.ref(replay.events[0])
        assert subscription.root_stream is None
        assert subscription.take_root_stream() is None
        assert subscription.capture_root_stream("first") == replay
        await hub.finish_root(thread_id="root", run_id="first", saved_continuation_id="saved")
        assert subscription.capture_root_stream("first") == replay
        del replay
        gc.collect()
        assert reference() is None
        await publish("second")
        assert subscription.capture_root_stream("first") is None
        assert subscription.capture_root_stream("second").summary.run_id == "second"
    await hub.close()


async def test_live_hub_drops_progress_under_pressure_without_evicting_real_events() -> None:
    from a13n_stream_protocol.observer import TOOL_PROGRESS_EVENT
    from ag_ui.core.events import CustomEvent
    from anyio import fail_after

    hub = HarnessUiLiveHub(epoch="live-test", ring_size=2, subscriber_buffer_size=2)

    async def publish(*events) -> None:
        await hub.publish(
            run_kind="root",
            root_thread_id="thread",
            parent_thread_id=None,
            thread_id="thread",
            run_id="run",
            events=events,
        )

    await publish(_text_event("before"))
    async with hub.subscribe(root_thread_id="thread") as subscription:
        await publish(*(CustomEvent(name=TOOL_PROGRESS_EVENT, value={"progress": n}) for n in range(20)))
        await publish(_text_event("after"))
        with fail_after(2):
            progress = await subscription.receive()
            after = await subscription.receive()
        assert progress.payload is not None and progress.payload["name"] == TOOL_PROGRESS_EVENT
        assert after.payload is not None and after.payload["delta"] == "after"
    snapshot = await hub.snapshot(root_thread_id="thread")
    assert [item.payload["delta"] for item in snapshot if item.payload is not None] == ["before", "after"]
    await hub.close()


async def test_multi_tab_summary_and_focus_handoff_under_parallel_burst() -> None:
    from a13n_harness_ui.display_history import DisplayPublication
    from a13n_harness_ui.live import RootOperationNotice
    from a13n_stream_protocol.display import DisplayFold
    from anyio import create_task_group, fail_after

    live_hub = HarnessUiLiveHub(epoch="live-burst")
    summary_hub = HarnessUiSummaryHub(epoch="summary-burst")
    thread_ids = tuple(f"thread-{idx}" for idx in range(8))

    async with (
        summary_hub.subscribe() as tab_one_summary,
        summary_hub.subscribe() as tab_two_summary,
        live_hub.subscribe(root_thread_id="thread-0") as tab_one_focus,
    ):
        folds = {tid: DisplayFold(f"run-{tid}", full_content=True) for tid in thread_ids}

        async def burst_thread(tid: str) -> None:
            fold = folds[tid]
            for step in range(25):
                delta = f"{tid}-chunk-{step} "
                evt = _text_event(delta)
                obs = fold.fold([{"type": "TEXT_MESSAGE_CONTENT", "messageId": "message-1", "delta": delta}])
                await live_hub.publish(
                    run_kind="root",
                    root_thread_id=tid,
                    parent_thread_id=None,
                    thread_id=tid,
                    run_id=f"run-{tid}",
                    events=(evt,),
                    display=DisplayPublication(tuple(obs), tuple(fold.items.values()), fold.position),
                )
                await summary_hub.publish(kind="root_operation", root_thread_id=tid, thread_id=tid)

        async with create_task_group() as tg:
            for tid in thread_ids:
                tg.start_soon(burst_thread, tid)

        # Mid-run handoff: Tab 2 switches focus to thread-5 after 25 chunks were already emitted
        from a13n_stream_protocol import CustomEventAssembler

        async with live_hub.subscribe(root_thread_id="thread-5") as tab_two_focus:
            bootstrap = tab_two_focus.take_root_stream()
            assert bootstrap is not None
            assert bootstrap.summary.run_id == "run-thread-5"
            assembler = CustomEventAssembler()
            assembled_items = []
            for replay_event in bootstrap.events:
                assembled = assembler.accept(replay_event.model_dump(mode="json", by_alias=True))
                if assembled is not None:
                    assembled_items.extend(assembled["value"]["items"])
            bootstrap_text = "".join(
                str(item.get("content", {}).get("text", "")) for item in assembled_items if isinstance(item, dict)
            )
            for step in range(25):
                assert f"thread-5-chunk-{step} " in bootstrap_text

            # Emit final chunks and completion notices for all 8 threads
            for tid in thread_ids:
                fold = folds[tid]
                tail = f"{tid}-final"
                obs = fold.fold([{"type": "TEXT_MESSAGE_CONTENT", "messageId": "message-1", "delta": tail}])
                await live_hub.publish(
                    run_kind="root",
                    root_thread_id=tid,
                    parent_thread_id=None,
                    thread_id=tid,
                    run_id=f"run-{tid}",
                    events=(_text_event(tail),),
                    display=DisplayPublication(tuple(obs), tuple(fold.items.values()), fold.position),
                )
                await summary_hub.publish(
                    kind="root_operation",
                    root_thread_id=tid,
                    thread_id=tid,
                    notice=RootOperationNotice(
                        receipt_id=f"receipt-{tid}",
                        status="completed",
                        brief=f"Done {tid}",
                    ),
                )

            with fail_after(2):
                tail_event = await tab_two_focus.receive()
            assert tail_event.payload is not None and tail_event.payload["delta"] == "thread-5-final"

        # Verify Tab 1 received all 26 chunks for thread-0 with zero cross-thread noise
        tab_one_deltas = []
        with fail_after(2):
            for _ in range(26):
                received = await tab_one_focus.receive()
                assert received.root_thread_id == "thread-0"
                assert received.payload is not None
                tab_one_deltas.append(received.payload["delta"])
        assert tab_one_deltas[0] == "thread-0-chunk-0 "
        assert tab_one_deltas[-1] == "thread-0-final"

        # Verify both tabs received all 208 summary events including all 8 completion notices without overflow
        expected_total = len(thread_ids) * 26
        for sub in (tab_one_summary, tab_two_summary):
            notices = {}
            with fail_after(2):
                for _ in range(expected_total):
                    inv = await sub.receive()
                    if inv.notice is not None:
                        notices[inv.root_thread_id] = inv.notice.status
            assert notices == {tid: "completed" for tid in thread_ids}

    await live_hub.close()
    await summary_hub.close()


async def test_guest_patches_apply_after_join_and_hide_forwarded_tool_data() -> None:
    from a13n_harness_ui.display_history import DisplayPublication
    from a13n_harness_ui.sharing import GuestToolEvents
    from a13n_stream_protocol.display import DisplayFold, Item, apply_item_patch

    run_id = "run"
    fold = DisplayFold(run_id, full_content=True)
    hub = HarnessUiLiveHub()

    async def publish(*events):
        observed = fold.fold(events)
        await hub.publish(
            run_kind="root",
            root_thread_id="root",
            parent_thread_id=None,
            thread_id="root",
            run_id=run_id,
            events=(),
            display=DisplayPublication(tuple(observed), tuple(fold.items.values()), fold.position),
        )

    await publish(
        {"type": "TOOL_CALL_START", "toolCallId": "public", "toolCallName": "lookup"},
        {"type": "TOOL_CALL_START", "toolCallId": "forwarded", "toolCallName": "call_tool"},
        {"type": "TEXT_MESSAGE_START", "messageId": "m", "role": "assistant"},
        {"type": "TEXT_MESSAGE_CONTENT", "messageId": "m", "delta": "Use "},
    )
    async with hub.subscribe(root_thread_id="root", guest=True) as subscription:
        assert subscription.root_stream is not None
        baselines = (
            Item.model_validate(value)
            for batch in subscription.root_stream.batches()
            for event in batch
            for value in event.payload["value"]["items"]
        )
        items = {item.id: item for item in baselines}
        assert len(items) == 3
        projection = GuestToolEvents()  # A new guest has not seen either TOOL_CALL_START.
        for delta in ('{"q":', '"London"}'):
            await publish({"type": "TOOL_CALL_ARGS", "toolCallId": "public", "delta": delta})
            event = projection.event(run_id, await subscription.receive())
            items.update((item.id, item) for item in apply_item_patch(items, event.item))
            async with hub.subscribe(root_thread_id="root", guest=True) as joined:
                assert joined.root_stream is not None
                snapshot = {
                    item.id: item
                    for batch in joined.root_stream.batches()
                    for wrapped in batch
                    for value in wrapped.payload["value"]["items"]
                    for item in (Item.model_validate(value),)
                }
            assert items == snapshot
            public = next(item for item in items.values() if item.content.get("toolCallId") == "public")
            assert "arguments" not in public.content
        events = [
            {"type": "TOOL_CALL_END", "toolCallId": "public"},
            {"type": "TOOL_CALL_RESULT", "toolCallId": "public", "messageId": "mp", "content": "public result"},
            {"type": "TEXT_MESSAGE_CONTENT", "messageId": "m", "delta": "tool_execution_result"},
            {"type": "TOOL_CALL_ARGS", "toolCallId": "forwarded", "delta": '{"tool":"tool_exec'},
            {"type": "TOOL_CALL_ARGS", "toolCallId": "forwarded", "delta": 'ution_result","id":"private ID"}'},
            {"type": "TOOL_CALL_END", "toolCallId": "forwarded"},
            {"type": "TOOL_CALL_RESULT", "toolCallId": "forwarded", "messageId": "mf", "content": "private answer"},
            {"type": "RUN_FINISHED", "runId": run_id, "threadId": "root"},
        ]
        await publish(*events)
        for _ in events:
            event = projection.event(run_id, await subscription.receive())
            assert event.payload is None
            assert "private ID" not in event.model_dump_json() and "private answer" not in event.model_dump_json()
            items.update((item.id, item) for item in apply_item_patch(items, event.item))
    calls = {item.content["toolCallId"]: item for item in items.values() if item.kind == "tool_call"}
    assert calls["public"].state == calls["forwarded"].state == "completed"
    assert calls["public"].content["arguments"] == '{"q":"London"}'
    assert calls["public"].content["result"] == "public result"
    assert "arguments" not in calls["forwarded"].content and "result" not in calls["forwarded"].content
    [message] = [item for item in items.values() if item.kind == "text_message"]
    assert message.content["text"] == "Use tool_execution_result"
    async with hub.subscribe(root_thread_id="root", guest=True) as replay:
        assert replay.root_stream is not None
        assert "private answer" not in str(replay.root_stream.events)
        assert "Use tool_execution_result" in str(replay.root_stream.events)
    await hub.close()
