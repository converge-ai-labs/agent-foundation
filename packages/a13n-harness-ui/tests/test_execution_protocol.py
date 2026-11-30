"""Public-boundary execution, child and decision lifecycle without provider I/O."""

from __future__ import annotations

import json
from pathlib import Path

import httpx
import pytest
import yaml
from a13n_harness_ui.errors import HarnessUiError
from a13n_harness_ui.model_runtime import HarnessUiModelResolver
from anyio import Event, fail_after
from pydantic_ai.messages import ModelRequest, ToolReturnPart
from pydantic_ai.models.function import DeltaToolCall, FunctionModel
from websockets.asyncio.client import connect

from .test_app import _write_configuration
from .test_configuration_protocol import HEADERS, settled
from .test_interactive_protocol import frame_until, listener, listener_with_app

pytestmark = [pytest.mark.anyio, pytest.mark.usefixtures("migrated_databases")]


@pytest.mark.parametrize(
    "child_output",
    [
        "Long finding.\n\n" * 6000 + "Final retained paragraph.",
    ],
    ids=["paginated-output"],
)
@pytest.mark.parametrize("auto_mark_read", [True, False])
async def test_child_question_competing_response_history_and_restart(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, child_output: str, auto_mark_read: bool
) -> None:
    root = _write_configuration(tmp_path, allow_agent_creation=True)
    config = yaml.safe_load(root.read_text())
    config["inbox"] = {"auto_mark_read": auto_mark_read}
    config["tools"] = {"ask_user_question_mode": "sync"}
    root.write_text(yaml.safe_dump(config))
    agent_path = tmp_path / "agents/assistant.yaml"
    parent = yaml.safe_load(agent_path.read_text())
    parent["subagents"] = [{"agent": "agent-worker"}]
    agent_path.write_text(yaml.safe_dump(parent))
    (tmp_path / "agents/worker.yaml").write_text(
        yaml.safe_dump(
            {"schema_version": "1", "kind": "agent", "id": "agent-worker", "name": "Worker", "model": "model-primary"}
        )
    )
    resumed_started, release = Event(), Event()

    async def stream(messages, info):
        if "delegate" not in {tool.name for tool in info.function_tools}:
            yield child_output
            return
        returned = {
            part.tool_name
            for message in messages
            if isinstance(message, ModelRequest)
            for part in message.parts
            if isinstance(part, ToolReturnPart)
        }
        if "delegate" not in returned:
            name, args = "delegate", {"subagent_name": "agent-worker", "prompt": "Bounded task"}
        elif "wait_subagent" not in returned:
            name, args = "wait_subagent", {"timeout_seconds": 10}
        elif "ask_user_question" not in returned:
            name, args = (
                "ask_user_question",
                {
                    "questions": [
                        {
                            "header": "Option",
                            "question": "Which option?",
                            "options": [
                                {"label": "One", "description": "First"},
                                {"label": "Two", "description": "Second"},
                            ],
                        }
                    ]
                },
            )
        else:
            resumed_started.set()
            await release.wait()
            yield "Root completed after one answer."
            return
        yield {0: DeltaToolCall(name=name, json_args=json.dumps(args), tool_call_id=f"call-{name}")}

    async def resolve(self, context, model_id):
        return FunctionModel(stream_function=stream)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    async with listener_with_app(tmp_path, configuration_path=root) as (http, ws, app):
        async with httpx.AsyncClient(base_url=http, headers=HEADERS, trust_env=False) as api:
            thread_id = (await api.post("/api/threads", json={})).json()["thread_id"]
            prefix = f"/api/threads/{thread_id}"
            inbox_posts = f"/api/inbox/threads/{thread_id}"
            await app.inbox().post_from_mcp(thread_id=thread_id, kind="result", title="Earlier", message="Ready")
            first = (await api.post(prefix + "/submit", json={"parts": ["Delegate then ask"]})).json()["receipt_id"]
            assert ((await api.get(inbox_posts)).json()[0]["read_at"] is not None) is auto_mark_read
            assert (await settled(api, first))["status"] == "suspended"
            children = (await api.get(prefix + "/children")).json()
            assert children["total"] == 1
            child = children["executions"][0]
            assert child["persisted_status"] == "succeeded"
            assert child["parent_thread_id"] == thread_id and child["root_thread_id"] == thread_id
            # A child is inspectable, but cannot create an independent shared root draft.
            async with connect(
                ws + f"/api/threads/{child['child_thread_id']}/draft/connect", proxy=None, origin=http
            ) as connection:
                await connection.send('{"api_key":"test-only-key"}')
                failure = await frame_until(connection, lambda f: "error" in f)
                assert failure["error"]["code"] == "child_thread_scoped"
            decisions = (await api.get(prefix + "/decisions")).json()
            assert len(decisions["requests"]) == 1 and decisions["requests"][0]["kind"] == "question"
            body = {
                "expected_continuation_id": decisions["continuation_id"],
                "responses": [
                    {
                        "kind": "question",
                        "request_id": decisions["requests"][0]["request_id"],
                        "answers": {"Which option?": "One"},
                    }
                ],
            }
            pending = await app.inbox().post_from_mcp(
                thread_id=thread_id, kind="needs_human", title="Decision", message="Choose an option"
            )
            duplicate = await api.post(prefix + "/decisions", json={**body, "responses": body["responses"] * 2})
            assert duplicate.status_code == 400 and duplicate.json()["error"]["code"] == "request_invalid"
            state = {post["item_id"]: post for post in (await api.get(inbox_posts)).json()}
            assert state[pending.item_id]["read_at"] is None
            resumed = await api.post(prefix + "/decisions", json=body)
            assert resumed.status_code == 200, resumed.text
            state = {post["item_id"]: post for post in (await api.get(inbox_posts)).json()}
            assert (state[pending.item_id]["read_at"] is not None) is auto_mark_read
            second = resumed.json()["receipt_id"]
            with fail_after(10):
                await resumed_started.wait()
            # Closing an observation must not cancel or restart the root operation.
            async with connect(ws + "/api/realtime/connect", proxy=None, origin=http) as observation:
                await observation.send('{"api_key":"test-only-key"}')
                await observation.send(
                    json.dumps(
                        {
                            "version": 1,
                            "kind": "subscribe",
                            "channel": "focus",
                            "stream": "focus",
                            "root_thread_id": thread_id,
                        }
                    )
                )
                frames = []
                with fail_after(5):
                    async for message in observation:
                        envelope = json.loads(message)
                        if "frame" not in envelope:
                            continue
                        frame = envelope["frame"]
                        frames.append(frame)
                        if frame["kind"] == "ready" or (
                            frame["kind"] == "snapshot" and frame["resume_cursor"] is not None
                        ):
                            break
                assert frames[0]["kind"] == "snapshot"
            assert (await api.get(f"/api/operations/{second}")).json()["status"] == "running"
            # Another participant targets exactly the same pending batch.
            async with httpx.AsyncClient(base_url=http, headers=HEADERS, trust_env=False) as other:
                conflict = await other.post(prefix + "/decisions", json=body)
                # The resumed request checkpoint already superseded this batch.
                assert (
                    conflict.status_code == 409 and conflict.json()["error"]["code"] == "thread_continuation_conflict"
                )
            release.set()
            assert (await settled(api, second))["status"] == "completed"
            stale = await api.post(prefix + "/decisions", json=body)
            assert stale.status_code == 409 and stale.json()["error"]["code"] == "thread_continuation_conflict"
            history = (await api.get(prefix + "/transcript")).json()
            assert "Root completed after one answer." in json.dumps(history)
            assert (await api.get(prefix + "/decisions")).json() is None
            with pytest.raises(HarnessUiError) as unavailable:
                await app.child_review(parent_thread_id=thread_id, execution_id="execution-missing")
            assert unavailable.value.code == "subagent_execution_unavailable"
            child_review = await app.child_review(parent_thread_id=thread_id, execution_id=child["execution_id"])
            if len(child_output) <= 32 * 1024:
                assert child_review.summary == child_output
                assert child_review.truncated is False
            output_page = await api.get(prefix + f"/children/{child['execution_id']}/saved-output", params={"limit": 1})
            assert output_page.status_code == 200, output_page.text
            output = output_page.json()["outputs"][0]
            assert output["text"] == child_output[: 64 * 1024]
            assert output["total_characters"] == len(child_output)
            assert output["target"]["location"]["activity"] is None
            target = output["target"]
            wrong_parent = await api.get(
                f"/api/threads/{child['child_thread_id']}/children/{child['execution_id']}/saved-output"
            )
            assert wrong_parent.status_code == 400
            usage = (await api.get(prefix + "/usage")).json()
            assert usage["descendants"]["model_requests"] == 1
            assert usage["root"]["model_requests"] == 4
    async with listener_with_app(tmp_path, configuration_path=root) as (http, _, app):
        async with httpx.AsyncClient(base_url=http, headers=HEADERS, trust_env=False) as api:
            restored = (await api.get(prefix + "/transcript")).json()
            assert restored == history
            original = await api.post(prefix + "/saved-output", json=target)
            assert original.status_code == 200
            page = original.json()
            text = page["text"]
            while page["next_offset"] is not None:
                response = await api.post(prefix + "/saved-output", json=target, params={"offset": page["next_offset"]})
                assert response.status_code == 200
                page = response.json()
                text += page["text"]
            assert text == child_output
            assert (await api.get(prefix + "/children")).json()["executions"][0]["execution_id"] == child[
                "execution_id"
            ]
            restored_review = await app.child_review(parent_thread_id=thread_id, execution_id=child["execution_id"])
            if len(child_output) <= 32 * 1024:
                assert restored_review.summary == child_output
                assert restored_review.truncated is False
            assert (await api.get(prefix + "/decisions")).json() is None


async def test_child_streams_provisional_text_before_message_close_and_saved_completion(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    from anyio import create_task_group

    root = _write_configuration(tmp_path, allow_agent_creation=True)
    agent_path = tmp_path / "agents/assistant.yaml"
    parent = yaml.safe_load(agent_path.read_text())
    parent["subagents"] = [{"agent": "agent-worker"}]
    agent_path.write_text(yaml.safe_dump(parent))
    (tmp_path / "agents/worker.yaml").write_text(
        yaml.safe_dump(
            {
                "schema_version": "1",
                "kind": "agent",
                "id": "agent-worker",
                "name": "Worker",
                "model": "model-primary",
                "subagents": [],
            }
        )
    )
    release, observed, subscribed, completed = Event(), Event(), Event(), Event()
    child_events: list[dict] = []

    async def stream(messages, info):
        returned = {
            part.tool_name for message in messages for part in message.parts if isinstance(part, ToolReturnPart)
        }
        if "delegate" not in {tool.name for tool in info.function_tools}:
            yield "Provisional child text. "
            await release.wait()
            yield "Retained final text."
            return
        if "delegate" not in returned:
            name, args = "delegate", {"subagent_name": "agent-worker", "prompt": "Inspect output"}
        elif "wait_subagent" not in returned:
            name, args = "wait_subagent", {"timeout_seconds": 40}
        else:
            yield "Root complete."
            return
        yield {0: DeltaToolCall(name=name, tool_call_id=name, json_args=json.dumps(args))}

    async def resolve(self, context, model_id):
        return FunctionModel(stream_function=stream)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    async with listener(tmp_path, configuration_path=root) as (http, ws):
        async with httpx.AsyncClient(base_url=http, headers=HEADERS, trust_env=False, timeout=30) as api:
            thread_id = (await api.post("/api/threads", json={})).json()["thread_id"]
            prefix = f"/api/threads/{thread_id}"

            async def watch():
                async with connect(ws + "/api/realtime/connect", proxy=None, origin=http) as response:
                    await response.send('{"api_key":"test-only-key"}')
                    await response.send(
                        json.dumps(
                            {
                                "version": 1,
                                "kind": "subscribe",
                                "channel": "focus",
                                "stream": "focus",
                                "root_thread_id": thread_id,
                            }
                        )
                    )
                    async for message in response:
                        envelope = json.loads(message)
                        if "frame" not in envelope:
                            continue
                        frame = envelope["frame"]
                        if frame["kind"] == "snapshot":
                            subscribed.set()
                        if frame["kind"] != "event" or frame["event"]["run_kind"] != "child":
                            continue
                        event = frame["event"]
                        child_events.append(event)
                        if event["event_type"] == "TEXT_MESSAGE_CONTENT" and "Provisional" in event["payload"]["delta"]:
                            observed.set()
                        if event["event_type"] == "RUN_FINISHED":
                            completed.set()
                            return

            async with create_task_group() as group:
                group.start_soon(watch)
                try:
                    with fail_after(10):
                        await subscribed.wait()
                        receipt = (await api.post(prefix + "/submit", json={"parts": ["Delegate"]})).json()[
                            "receipt_id"
                        ]
                        await observed.wait()
                    assert not completed.is_set()
                    child = (await api.get(prefix + "/children")).json()["executions"][0]
                    assert child["persisted_status"] == "running"
                    assert not any(
                        event["event_type"] == "TEXT_MESSAGE_END"
                        and event["payload"].get("message_id") == child_events[-1]["payload"].get("message_id")
                        for event in child_events
                    )
                    saved = await api.get(prefix + f"/children/{child['execution_id']}/saved-output")
                    assert (
                        saved.status_code == 400 and saved.json()["error"]["code"] == "saved_output_source_unavailable"
                    )
                    assert all(
                        event["root_thread_id"] == thread_id and event["execution_id"] == child["execution_id"]
                        for event in child_events
                    )
                    run_ids = {event["run_id"] for event in child_events}
                    assert len(run_ids) == 1
                finally:
                    release.set()
                with fail_after(10):
                    await completed.wait()
                assert (await settled(api, receipt))["status"] == "completed"
                child = (await api.get(prefix + "/children")).json()["executions"][0]
                assert child["persisted_status"] == "succeeded"
                assert child["child_run_id"] == child_events[-1]["run_id"]
                saved = await api.get(prefix + f"/children/{child['execution_id']}/saved-output")
                assert "Retained final text." in saved.text
                assert sum(event["event_type"] == "RUN_FINISHED" for event in child_events) == 1


async def test_realtime_observes_all_active_roots_with_bounded_idle_capacity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    release = Event()

    async def stream(messages, info):
        yield "Running"
        await release.wait()
        yield " done"

    async def resolve(self, context, model_id):
        return FunctionModel(stream_function=stream)

    monkeypatch.setattr(HarnessUiModelResolver, "__call__", resolve)
    async with listener(tmp_path, configuration_path=_write_configuration(tmp_path)) as (http, ws):
        async with httpx.AsyncClient(base_url=http, headers=HEADERS, trust_env=False, timeout=30) as api:
            roots = [(await api.post("/api/threads", json={})).json()["thread_id"] for _ in range(32)]
            receipts = []
            for root in roots[:20]:
                response = await api.post(f"/api/threads/{root}/submit", json={"parts": ["Hold"]})
                assert response.status_code == 200, response.text
                receipts.append(response.json()["receipt_id"])
            try:
                async with connect(ws + "/api/realtime/connect", proxy=None, origin=http) as socket:
                    await socket.send('{"api_key":"test-only-key"}')

                    async def subscribe(channel, root=None, after=None):
                        with fail_after(5):
                            while True:
                                await socket.send(
                                    json.dumps(
                                        {
                                            "kind": "subscribe",
                                            "channel": channel,
                                            "stream": "summary" if root is None else "focus",
                                            "root_thread_id": root,
                                            "after": after,
                                        }
                                    )
                                )
                                envelope = await frame_until(socket, lambda value: value.get("channel") == channel)
                                # Input checkpoint selection may race focused bootstrap.
                                # Reopen the same channel; capacity resets remain failures.
                                if envelope["frame"] != {"kind": "reset", "reason": "live_snapshot_changed"}:
                                    return envelope

                    assert (await subscribe("summary"))["frame"]["kind"] == "open"
                    for index, root in enumerate(roots[:31]):
                        frame = (await subscribe(f"root-{index}", root))["frame"]
                        assert frame["kind"] == "snapshot", frame
                    # Twenty admitted roots do not spend the idle allowance.
                    rejected = (await subscribe("overflow", roots[31]))["frame"]
                    assert rejected == {"kind": "reset", "reason": "channel_limit"}
                    duplicate = (await subscribe("duplicate", roots[0]))["frame"]
                    assert duplicate["reason"] == "channel_limit"
                    await socket.send(json.dumps({"kind": "unsubscribe", "channel": "root-30"}))
                    assert (await subscribe("replacement", roots[31]))["frame"]["kind"] == "snapshot"
            finally:
                release.set()
            for receipt in receipts:
                assert (await settled(api, receipt))["status"] == "completed"


async def test_focus_socket_releases_bootstrap_while_remaining_subscribed(tmp_path, monkeypatch):
    import gc
    import weakref

    from a13n_harness_ui.app import HarnessUiApp
    from a13n_harness_ui.display_history import DisplayPublication
    from a13n_stream_protocol.display import DisplayFold
    from ag_ui.core import CustomEvent
    from anyio import sleep

    captured = []
    original = HarnessUiApp._capture_thread_watch

    async def capture(self, *args):
        watch = await original(self, *args)
        captured.extend([weakref.ref(watch.snapshot), weakref.ref(watch.root_stream.events[-1])])
        return watch

    monkeypatch.setattr(HarnessUiApp, "_capture_thread_watch", capture)
    root = _write_configuration(tmp_path)
    async with listener_with_app(tmp_path, configuration_path=root) as (http, ws, app):
        thread = await app.create_thread()
        fold = DisplayFold("run-memory", full_content=True)
        observations = fold.fold(
            [{"type": "TEXT_MESSAGE_CONTENT", "messageId": f"m-{index}", "delta": "x" * 8192} for index in range(32)]
        )
        await app._live_hub.publish(
            run_kind="root",
            root_thread_id=thread.thread_id,
            parent_thread_id=None,
            thread_id=thread.thread_id,
            run_id="run-memory",
            events=(),
            display=DisplayPublication(tuple(observations), tuple(fold.items.values()), fold.export_continuation()),
        )
        async with connect(ws + "/api/realtime/connect", proxy=None, origin=http) as client:
            await client.send('{"api_key":"test-only-key"}')
            await client.send(
                json.dumps(
                    {
                        "version": 1,
                        "kind": "subscribe",
                        "channel": "focus",
                        "stream": "focus",
                        "root_thread_id": thread.thread_id,
                    }
                )
            )
            replayed = []
            with fail_after(5):
                while True:
                    envelope = json.loads(await client.recv())
                    frame = envelope.get("frame", {})
                    if frame.get("kind") == "root_stream":
                        replayed.extend(frame["events"])
                    if frame.get("kind") == "ready":
                        break
            assert replayed and len(captured) == 2
            with fail_after(5):
                while any(reference() is not None for reference in captured):
                    gc.collect()
                    await sleep(0.01)
            assert app._live_hub._subscribers
            await app._live_hub.publish(
                run_kind="child",
                root_thread_id=thread.thread_id,
                parent_thread_id=thread.thread_id,
                thread_id="child",
                run_id="child-run",
                events=(CustomEvent(name="still-live", value=42),),
            )
            received = await frame_until(client, lambda value: value.get("frame", {}).get("kind") == "event")
            assert received["frame"]["event"]["payload"]["name"] == "still-live"


async def test_idle_focus_resume_acknowledges_attached_cursor_without_skipping_events(tmp_path: Path) -> None:
    from ag_ui.core import CustomEvent

    root = _write_configuration(tmp_path)
    async with listener_with_app(tmp_path, configuration_path=root) as (http, ws, app):
        thread = await app.create_thread()
        command = {
            "version": 1,
            "kind": "subscribe",
            "stream": "focus",
            "root_thread_id": thread.thread_id,
        }

        async def publish(name: str) -> None:
            await app._live_hub.publish(
                run_kind="child",
                root_thread_id=thread.thread_id,
                parent_thread_id=thread.thread_id,
                thread_id="child",
                run_id="child-run",
                events=(CustomEvent(name=name, value=42),),
            )

        async with connect(ws + "/api/realtime/connect", proxy=None, origin=http) as client:
            await client.send('{"api_key":"test-only-key"}')
            await client.send(json.dumps({**command, "channel": "initial"}))
            snapshot = await frame_until(client, lambda frame: frame.get("channel") == "initial")
            assert snapshot["frame"]["kind"] == "snapshot"
            after = snapshot["frame"]["resume_cursor"]
            await client.send('{"version":1,"kind":"unsubscribe","channel":"initial"}')
            await publish("retained")
            await client.send(json.dumps({**command, "channel": "resume", "after": after}))
            ready = await frame_until(client, lambda frame: frame.get("channel") == "resume")
            assert ready["frame"] == {"kind": "ready", "resume_cursor": after}
            await publish("attached")
            for name in ("retained", "attached"):
                observed = await frame_until(client, lambda frame: frame.get("channel") == "resume")
                assert observed["frame"]["kind"] == "event"
                assert observed["frame"]["event"]["payload"]["name"] == name
