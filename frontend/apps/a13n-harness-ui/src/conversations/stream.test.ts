import type { DisplayItem, ItemPatch } from "a13n-ui/display";
import { afterEach, expect, it, vi } from "vitest";
import { createTransport, type Schema } from "../transport/client";
import { activitySummary, describeTool } from "./tool-presentation";
import { mockWebSocket, FakeWebSocket } from "../../tests/fake-websocket";
afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});
function connectedTransport() {
  vi.stubGlobal("window", { location: { origin: "http://localhost" } });
  const socket = mockWebSocket();
  return { socket, transport: createTransport("", vi.fn()) };
}
import {
  FocusDisplay,
  focusFrame as parseFocusFrame,
  showFocusedOutput,
  watchThread,
} from "./stream";

// Fixture envelopes repeat the AG-UI discriminant inside their payload.
function focusFrame(value: unknown) {
  const frame = parseFocusFrame(value);
  const events =
    frame.kind === "root_stream"
      ? frame.events
      : frame.kind === "event"
        ? [frame.event]
        : [];
  for (const event of events) {
    if (event.payload)
      event.payload = { type: event.event_type, ...event.payload };
  }
  return frame;
}

const thread = {
  thread_id: "thread-one",
  created_at: "2026-09-12",
  updated_at: "2026-09-12",
  metadata_version: 1,
  archived: false,
  configuration: {
    version: 1,
    agent_source: { kind: "agent", id: "agent-one" },
    environment_profile_id: "local",
  },
  continuation_state: "initial",
  root_activity: { state: "inactive" },
} as Schema<"ThreadSummary">;
function snapshot(count?: number) {
  return focusFrame({
    kind: "snapshot",
    resume_cursor: count === undefined ? "cursor-one" : null,
    snapshot: {
      epoch: "epoch-one",
      cutover_sequence: 100,
      thread: { thread, continuation_id: null },
      children: { executions: [], total: 0 },
      recent_events: [
        {
          event_type: "TEXT_MESSAGE_CONTENT",
          payload: { type: "TEXT_MESSAGE_CONTENT", delta: "diagnostic only" },
        },
      ],
      root_stream:
        count === undefined
          ? null
          : {
              thread_id: "thread-one",
              run_id: "run-one",
              base_continuation_id: null,
              event_count: count,
            },
    },
  });
}
function event(sequence: number, delta = "live", run_kind = "root") {
  return focusFrame({
    kind: "event",
    resume_cursor: `cursor-${sequence}`,
    event: {
      sequence,
      epoch: "epoch-one",
      run_kind,
      thread_id: "thread-one",
      root_thread_id: "thread-one",
      run_id: "run-one",
      event_type: "TEXT_MESSAGE_CONTENT",
      payload: {
        type: "TEXT_MESSAGE_CONTENT",
        messageId: "message-one",
        delta,
      },
      payload_omitted: false,
    },
  });
}
it("closes and times an ACP thought while the turn is still running", () => {
  const display = new FocusDisplay();
  display.accept(snapshot(3));
  const events = [
    { type: "REASONING_MESSAGE_START", role: "reasoning", timestamp: 1_000 },
    {
      type: "REASONING_MESSAGE_CONTENT",
      timestamp: 1_500,
      delta: "Check the file first.",
    },
    { type: "REASONING_MESSAGE_END", timestamp: 3_250 },
  ];
  display.accept(
    focusFrame({
      kind: "root_stream",
      run_id: "run-one",
      events: events.map((payload, index) => ({
        index,
        event_type: payload.type,
        payload: { ...payload, messageId: "thought" },
        payload_omitted: false,
      })),
    }),
  );
  expect([...display.blocks.values()]).toContainEqual(
    expect.objectContaining({
      kind: "thinking",
      text: "Check the file first.",
      durationMs: 2250,
      done: true,
    }),
  );
});

it("does not turn diagnostics into chat output and only saves cursor after ready", () => {
  const display = new FocusDisplay();
  display.accept(snapshot(2));
  expect(display.cursor).toBeUndefined();
  expect(display.blocks.size).toBe(0);
  display.accept(
    focusFrame({
      kind: "root_stream",
      run_id: "run-one",
      events: [
        {
          index: 0,
          event_type: "TEXT_MESSAGE_START",
          payload: { type: "TEXT_MESSAGE_START", messageId: "message-one" },
          payload_omitted: false,
        },
        {
          index: 1,
          event_type: "TEXT_MESSAGE_CONTENT",
          payload: {
            type: "TEXT_MESSAGE_CONTENT",
            messageId: "message-one",
            delta: "replay",
          },
          payload_omitted: false,
        },
      ],
    }),
  );
  expect(display.cursor).toBeUndefined();
  display.accept(focusFrame({ kind: "ready", resume_cursor: "cursor-ready" }));
  display.accept(event(105));
  display.accept(event(105, "duplicate"));
  expect([...display.blocks.values()][0].text).toBe("replaylive");
  expect(display.cursor).toBe("cursor-105");
});
it("rejects incomplete replay rather than publishing its cutover cursor", () => {
  const display = new FocusDisplay();
  display.accept(snapshot(2));
  expect(() =>
    display.accept(focusFrame({ kind: "ready", resume_cursor: "bad" })),
  ).toThrow("Incomplete");
  expect(display.cursor).toBeUndefined();
});
it("reset discards provisional output without making a new saved transcript", () => {
  const display = new FocusDisplay();
  display.accept(snapshot(0));
  display.accept(focusFrame({ kind: "ready", resume_cursor: "ready" }));
  display.accept(event(110));
  display.accept(focusFrame({ kind: "reset", reason: "live_cursor_expired" }));
  expect(display.blocks.size).toBe(0);
  expect(display.ready).toBe(false);
  expect(display.cursor).toBeUndefined();
});
it("a child event advances the shared cursor but does not become root text", () => {
  const display = new FocusDisplay();
  display.accept(snapshot());
  display.accept(event(110, "child", "child"));
  expect(display.cursor).toBe("cursor-110");
  expect(display.blocks.size).toBe(0);
});
it("rejects incompatible frame envelopes at the boundary", () => {
  for (const value of [
    null,
    { kind: "snapshot" },
    { kind: "event", event: {} },
    { kind: "ready", resume_cursor: 1 },
  ])
    expect(() => focusFrame(value)).toThrow("Invalid");
});

it("honors display metadata, canonical reasoning events and tool result identity", () => {
  const display = new FocusDisplay();
  display.accept(snapshot(8));
  const events = [
    [
      "TEXT_MESSAGE_START",
      { messageId: "hidden", role: "user", metadata: { display: false } },
    ],
    [
      "TEXT_MESSAGE_CONTENT",
      {
        messageId: "hidden",
        delta: "hidden guidance",
        metadata: { display: false },
      },
    ],
    ["REASONING_MESSAGE_START", { messageId: "reason", role: "reasoning" }],
    [
      "REASONING_MESSAGE_CONTENT",
      { messageId: "reason", delta: "reasoning text" },
    ],
    ["REASONING_MESSAGE_END", { messageId: "reason" }],
    ["TOOL_CALL_START", { toolCallId: "call-one", toolCallName: "shell" }],
    ["TOOL_CALL_ARGS", { toolCallId: "call-one", delta: "{}" }],
    [
      "TOOL_CALL_RESULT",
      {
        messageId: "call-one:result",
        toolCallId: "call-one",
        content: "done",
      },
    ],
  ];
  display.accept(
    focusFrame({
      kind: "root_stream",
      run_id: "run-one",
      events: events.map(([event_type, payload], index) => ({
        event_type,
        payload,
        index,
        payload_omitted: false,
      })),
    }),
  );
  display.accept(focusFrame({ kind: "ready", resume_cursor: "ready" }));
  expect([...display.blocks.values()]).toEqual([
    {
      id: "run-one:reason",
      kind: "thinking",
      text: "reasoning text",
      done: true,
    },
    {
      id: "run-one:call-one",
      toolCallId: "call-one",
      kind: "tool",
      name: "shell",
      text: "{}",
      result: "done",
      done: true,
    },
  ]);
});

it("reboots through a root Run and checkpoint race while retaining its authoritative unsaved base", async () => {
  vi.useFakeTimers();
  const display = new FocusDisplay();
  const first = snapshot(0);
  if (first.kind !== "snapshot") throw new Error("fixture");
  first.snapshot.thread.continuation_id = "C0";
  first.snapshot.root_stream!.base_continuation_id = "C0";
  const next = event(120);
  if (next.kind !== "event") throw new Error("fixture");
  next.event.run_id = "run-two";
  const second = snapshot(1);
  if (second.kind !== "snapshot") throw new Error("fixture");
  second.snapshot.thread.continuation_id = "C1";
  second.snapshot.root_stream!.base_continuation_id = "C1";
  second.snapshot.root_stream!.run_id = "run-two";
  const { socket, transport } = connectedTransport();
  const close = watchThread(
    transport,
    "thread-one",
    display,
    vi.fn(),
    vi.fn(),
    vi.fn(),
  );
  try {
    socket().open();
    socket().frame(first);
    socket().frame({ kind: "ready", resume_cursor: "C0-ready" });
    socket().frame(next);
    await vi.advanceTimersByTimeAsync(1);
    socket().frame({ kind: "reset", reason: "live_snapshot_changed" });
    await vi.advanceTimersByTimeAsync(1);
    socket().frame(second);
    socket().frame({
      kind: "root_stream",
      run_id: "run-two",
      events: [
        {
          index: 0,
          event_type: "TEXT_MESSAGE_CONTENT",
          payload: {
            type: "TEXT_MESSAGE_CONTENT",
            messageId: "unsaved",
            delta: "Retained failed output",
          },
          payload_omitted: false,
        },
      ],
    });
    socket().frame({ kind: "ready", resume_cursor: "C1-ready" });
    expect(FakeWebSocket.instances).toHaveLength(1);
    expect(
      socket().sent.filter((item) => item.kind === "subscribe"),
    ).toHaveLength(3);
    expect(display.runId).toBe("run-two");
    expect(display.baseContinuation).toBe("C1");
    expect(display.snapshot!.thread.thread.root_activity.state).toBe(
      "inactive",
    );
    expect([...display.blocks.values()][0].text).toBe("Retained failed output");
  } finally {
    close();
    vi.useRealTimers();
  }
});

it("dispatches native custom payloads and folds task/context operations without diagnostic spam", () => {
  const display = new FocusDisplay();
  const custom = (name: string, event: unknown, extra = {}) => ({
    event_type: "CUSTOM",
    payload: { type: "CUSTOM", name, value: { event }, ...extra },
    payload_omitted: false,
  });
  const events = [
    custom(
      "a13n.input.media",
      {
        source: "user",
        input_id: "input-one",
        content: { kind: "binary", size_bytes: 20 },
      },
      { messageId: "run-one:input:1:0", metadata: { media: true } },
    ),
    custom("a13n.harness.state", {
      payload: {
        type: "task_changed",
        task: { id: "task-one", status: "pending", subject: "Inspect code" },
      },
    }),
    custom("a13n.harness.state", {
      payload: {
        type: "task_changed",
        task: {
          id: "task-one",
          status: "in_progress",
          subject: "Inspect code",
          active_form: "Inspecting code",
        },
      },
    }),
    custom("a13n.harness.context", {
      payload: { type: "compaction_started", operation_id: "compact-one" },
    }),
    custom("a13n.context.compaction_summary", {
      operation_id: "compact-one",
      summary: "Keep this context",
    }),
    custom("a13n.harness.context", {
      payload: { type: "compaction_completed", operation_id: "compact-one" },
    }),
    custom("a13n.harness.lifecycle", { payload: { type: "request_started" } }),
    {
      event_type: "RUN_ERROR",
      payload: {
        type: "RUN_ERROR",
        code: "failed",
        message: "Provider disconnected",
      },
      payload_omitted: false,
    },
  ];
  display.accept(snapshot(events.length));
  display.accept(
    focusFrame({
      kind: "root_stream",
      run_id: "run-one",
      events: events.map((event, index) => ({ ...event, index })),
    }),
  );
  const blocks = [...display.blocks.values()];
  expect(blocks.filter((block) => block.kind === "media")[0].value).toEqual({
    kind: "binary",
    size_bytes: 20,
  });
  expect(blocks.filter((block) => block.kind === "task")).toHaveLength(1);
  expect(blocks.find((block) => block.kind === "task")!.text).toBe(
    "Inspecting code",
  );
  expect(
    blocks.find((block) => block.id.endsWith("context:compact-one")),
  ).toMatchObject({
    name: "Compact Summary",
    context: "compaction",
    contextState: "completed",
    result: "Keep this context",
  });
  expect(blocks.filter((block) => block.diagnostic)).toHaveLength(1);
  expect(display.terminalFailure).toBe("Provider disconnected");
  expect(display.terminalFailureCode).toBe("failed");
  expect(blocks.find((block) => block.id.endsWith(":execution"))).toMatchObject(
    { execution: "failed", text: "Provider disconnected" },
  );
  display.reset();
  expect(display.terminalFailureCode).toBeUndefined();
});
it("reassembles custom fragments before applying hidden metadata and rejects missing fragments", () => {
  const display = new FocusDisplay();
  const hidden = JSON.stringify({
    type: "CUSTOM",
    name: "a13n.input.media",
    metadata: { display: false },
    value: { event: { content: { kind: "binary" } } },
  });
  const visible = JSON.stringify({
    type: "CUSTOM",
    name: "a13n.context.compaction_summary",
    value: { event: { operation_id: "one", summary: "Exact summary" } },
  });
  const fragment = (
    id: string,
    data: string,
    index: number,
    count: number,
  ) => ({
    event_type: "CUSTOM",
    payload: {
      type: "CUSTOM",
      name: "a13n.stream.fragment",
      value: { id, data, index, count },
    },
    payload_omitted: false,
  });
  const events = [
    fragment("hidden", hidden.slice(0, 20), 0, 2),
    fragment("hidden", hidden.slice(20), 1, 2),
    fragment("visible", visible, 0, 1),
    fragment("gap", "{}", 1, 2),
  ];
  display.accept(snapshot(events.length));
  display.accept(
    focusFrame({
      kind: "root_stream",
      run_id: "run-one",
      events: events.map((event, index) => ({ ...event, index })),
    }),
  );
  expect(display.blocks.size).toBe(1);
  expect([...display.blocks.values()][0].result).toBe("Exact summary");
  expect(display.gap).toBe(true);
});

it("retains unsaved initial output and only cuts over after replacement history is rendered", () => {
  const display = new FocusDisplay();
  display.runId = "run-one";
  display.baseContinuation = null;
  expect(showFocusedOutput(display, "initial:immutable-state", null)).toBe(
    true,
  );
  expect(showFocusedOutput(display, undefined, null)).toBe(true);
  expect(showFocusedOutput(display, "C1", null)).toBe(false);
  display.runId = "run-two";
  display.baseContinuation = "C1";
  expect(
    showFocusedOutput(display, "initial:immutable-state", null, true),
  ).toBe(true);
  expect(showFocusedOutput(display, "C1", null)).toBe(true);
  expect(showFocusedOutput(display, "C2", null)).toBe(false);
});

it.each([
  { part_kind: "retry-prompt" },
  { part_kind: "tool-return", outcome: "retried" },
])("folds native applied edits and failed results by exact ID: %j", (retry) => {
  const display = new FocusDisplay();
  const events = [
    ["TOOL_CALL_START", { toolCallId: "outer", toolCallName: "call" }],
    [
      "TOOL_CALL_ARGS",
      { toolCallId: "outer", delta: '{"group":"filesystem","tool":"edit"}' },
    ],
    ["TOOL_CALL_END", { toolCallId: "outer" }],
    [
      "CUSTOM",
      {
        name: "a13n.filesystem.edit_applied",
        value: {
          event: {
            tool_call_id: "inner",
            file_path: "/native/a",
            before: "old",
            after: "new",
          },
        },
      },
    ],
    [
      "CUSTOM",
      {
        name: "a13n.pydantic_ai.function_tool_result",
        value: {
          event: {
            part: {
              part_kind: "tool-return",
              tool_name: "edit",
              tool_call_id: "inner",
              outcome: "failed",
              content: "Failed after write",
            },
          },
        },
      },
    ],
    ["TOOL_CALL_START", { toolCallId: "retry", toolCallName: "view" }],
    [
      "CUSTOM",
      {
        name: "a13n.pydantic_ai.function_tool_result",
        value: {
          event: {
            part: {
              ...retry,
              tool_call_id: "retry",
              content: "Invalid input",
            },
          },
        },
      },
    ],
    [
      "RUN_FINISHED",
      {
        threadId: "thread-one",
        runId: "run-one",
        outcome: { type: "cancelled" },
      },
    ],
  ];
  display.accept(snapshot(events.length));
  display.accept(
    focusFrame({
      kind: "root_stream",
      run_id: "run-one",
      events: events.map(([event_type, payload], index) => ({
        index,
        event_type,
        payload,
        payload_omitted: false,
      })),
    }),
  );
  expect(display.blocks.get("run-one:outer")).toMatchObject({
    done: true,
    stopped: true,
  });
  expect(display.blocks.get("run-one:outer")?.result).toBeUndefined();
  expect(display.blocks.get("run-one:outer")?.edit).toBeUndefined();
  expect(display.blocks.get("run-one:inner")).toMatchObject({
    outcome: "failed",
    result: "Failed after write",
    edit: { before: "old", after: "new" },
    stopped: true,
  });
  expect(display.blocks.get("run-one:retry")?.failure).toBe("Invalid input");
  expect(display.blocks.get("run-one:retry")?.retry).toBe(true);
  expect(
    [...display.blocks.values()].filter((block) => block.diagnostic),
  ).toHaveLength(0);
});

it("folds provider-native search snapshots once, retaining final arguments and separate local call identity", () => {
  const display = new FocusDisplay();
  display.accept(snapshot(0));
  display.accept(focusFrame({ kind: "ready", resume_cursor: "cursor-ready" }));
  let sequence = 101;
  const emit = (event_type: string, payload: Record<string, unknown>) =>
    display.accept(
      focusFrame({
        kind: "event",
        resume_cursor: `cursor-${sequence}`,
        event: {
          sequence: sequence++,
          epoch: "epoch-one",
          run_kind: "root",
          thread_id: "thread-one",
          root_thread_id: "thread-one",
          run_id: "run-one",
          event_type,
          payload,
        },
      }),
    );
  const part = {
    part_kind: "builtin-tool-call",
    tool_name: "web_search",
    tool_call_id: "same",
    provider_name: "openai",
    args: null,
  };
  const native = (name: string, value: Record<string, unknown>) =>
    emit("CUSTOM", {
      name: `a13n.pydantic_ai.${name}`,
      value: { event: { index: 0, part: value } },
    });
  native("part_start", part);
  expect([...display.blocks.values()][0].result).toBeUndefined();
  native("part_end", {
    ...part,
    args: { type: "search", query: "final query" },
  });
  expect([...display.blocks.values()][0].text).toContain("final query");
  expect([...display.blocks.values()][0].result).toBeUndefined();
  const returned = {
    ...part,
    part_kind: "builtin-tool-return",
    content: { status: "completed", sources: [] },
    outcome: "success",
  };
  native("part_start", returned);
  native("part_end", returned);
  emit("TOOL_CALL_START", {
    toolCallId: "same",
    toolCallName: "web_search",
  });
  expect(display.blocks.size).toBe(2);
  const provider = [...display.blocks.values()].find((block) => block.provider);
  expect(provider?.outcome).toBe("success");
  expect(provider?.text).toContain("final query");
  expect(provider?.result).toContain("completed");
  expect([...display.blocks.values()].every((block) => !block.diagnostic)).toBe(
    true,
  );
});

function childEvent(
  sequence: number,
  execution = "execution-one",
  payload = { messageId: "text", delta: "child text" },
) {
  return focusFrame({
    kind: "event",
    resume_cursor: `cursor-${sequence}`,
    event: {
      sequence,
      epoch: "epoch-one",
      run_kind: "child",
      root_thread_id: "thread-one",
      parent_thread_id: "thread-one",
      thread_id: `thread-${execution}`,
      run_id: `run-${execution}`,
      execution_id: execution,
      event_type: "TEXT_MESSAGE_CONTENT",
      payload,
      payload_omitted: false,
    },
  });
}
it("isolates interleaved child output by execution, run and parent, and clears it on reset", () => {
  const display = new FocusDisplay();
  display.accept(snapshot(0));
  display.accept(focusFrame({ kind: "ready", resume_cursor: "ready" }));
  display.accept(childEvent(101));
  display.accept(childEvent(102, "execution-two"));
  display.accept(childEvent(102, "execution-two"));
  const bad = childEvent(103);
  if (bad.kind !== "event") throw new Error("Expected event");
  bad.event.parent_thread_id = "wrong-parent";
  display.accept(bad);
  const nextRun = childEvent(104);
  if (nextRun.kind !== "event") throw new Error("Expected event");
  nextRun.event.run_id = "different-run";
  display.accept(nextRun);
  const unrelated = childEvent(105, "unrelated");
  if (unrelated.kind !== "event") throw new Error("Expected event");
  unrelated.event.root_thread_id = "another-root";
  display.accept(unrelated);
  display.accept(event(106, "root text"));
  expect([...display.blocks.values()].map((block) => block.text)).toEqual([
    "root text",
  ]);
  expect(display.children.size).toBe(2);
  for (const child of display.children.values())
    expect(
      [...child.display.blocks.values()].map((block) => block.text),
    ).toEqual(["child text"]);
  const child = {
    execution_id: "execution-one",
    parent_thread_id: "thread-one",
    child_thread_id: "thread-execution-one",
    child_run_id: "run-execution-one",
  } as Schema<"ChildExecutionView">;
  expect(display.childOutput(child)).toBeDefined();
  // The saved head can still identify the preceding deferred checkpoint.
  expect(display.childOutput(child)?.runId).toBe("different-run");
  expect(display.childOutput(child)?.gap).toBe(true);
  expect(
    display.childOutput({ ...child, parent_thread_id: "wrong-parent" }),
  ).toBeUndefined();
  display.accept(focusFrame({ kind: "reset", reason: "epoch_changed" }));
  expect(display.children.size).toBe(0);
});
it("bounds observed child text and events without pretending it is complete saved history", () => {
  const display = new FocusDisplay();
  display.accept(snapshot());
  display.accept(
    childEvent(101, "execution-one", {
      messageId: "text",
      delta: "x".repeat(200_000),
    }),
  );
  const child = display.children.get("execution-one")!.display;
  expect(child.gap).toBe(true);
  expect([...child.blocks.values()][0].text.length).toBeLessThanOrEqual(
    128 * 1024,
  );
  for (let i = 0; i < 200; i++)
    display.accept(
      childEvent(102 + i, "execution-one", {
        messageId: `text-${i}`,
        delta: "next",
      }),
    );
  expect(child.blocks.size).toBeLessThanOrEqual(128);
  expect([...child.blocks.values()].at(-1)?.id).toContain("text-199");
});
it("keeps task activity in its transcript without mixing private child tasks into root", () => {
  const display = new FocusDisplay();
  const prefix = snapshot(0);
  if (prefix.kind !== "snapshot") throw new Error("Expected snapshot");
  display.accept(prefix);
  display.accept(focusFrame({ kind: "ready", resume_cursor: "ready" }));
  let sequence = 101;
  function emit(
    id: string,
    state: number,
    version: number,
    subject: string,
    child = false,
  ) {
    const frame = child ? childEvent(sequence++) : event(sequence++);
    if (frame.kind !== "event") throw new Error("Expected event");
    frame.event.event_type = "CUSTOM";
    frame.event.payload = {
      type: "CUSTOM",
      name: "a13n.harness.state",
      value: {
        event: {
          payload: {
            type: "task_changed",
            task_state_version: state,
            task: {
              id,
              version,
              subject,
              status: "completed",
              blocks: ["task-next"],
            },
          },
        },
      },
    };
    display.accept(frame);
  }
  emit("task-one", 4, 3, "Updated");
  emit("task-two", 4, 1, "Reciprocal update");
  emit("child-task", 5, 1, "Child task", true);
  expect(
    [...display.blocks.values()]
      .filter((block) => block.kind === "task")
      .map((block) => block.text),
  ).toEqual(["Updated", "Reciprocal update"]);
  expect([...display.children.values()][0].display.blocks.size).toBeGreaterThan(
    0,
  );
  display.accept(snapshot());
});

it.each(["a13n.harness_ui.checkpoint", "plugin.test.fact"])(
  "keeps %s out of chat blocks in live delivery and replay",
  (name) => {
    const payload = {
      type: "CUSTOM",
      name,
      value: {
        event: {
          event_kind: "capability",
          continuation_id: "checkpoint-one",
          message: "internal fact",
        },
      },
    };
    for (const replay of [false, true]) {
      const display = new FocusDisplay();
      display.accept(snapshot(replay ? 1 : 0));
      if (replay) {
        display.accept(
          focusFrame({
            kind: "root_stream",
            run_id: "run-one",
            events: [
              {
                index: 0,
                event_type: "CUSTOM",
                payload,
                payload_omitted: false,
              },
            ],
          }),
        );
      }
      display.accept(focusFrame({ kind: "ready", resume_cursor: "ready" }));
      if (!replay) {
        const frame = event(101);
        if (frame.kind !== "event") throw new Error("Expected event");
        frame.event.event_type = "CUSTOM";
        frame.event.payload = payload;
        display.accept(frame);
      }
      expect(display.blocks.size).toBe(0);
      expect(display.blocksAfter(null)).toEqual([]);
      expect(display.gap).toBe(false);
      expect(display.checkpoints.has("checkpoint-one")).toBe(
        name === "a13n.harness_ui.checkpoint",
      );
    }
  },
);

it("cuts over only the saved checkpoint prefix and reconstructs boundaries on replay", () => {
  const events = [
    {
      event_type: "TEXT_MESSAGE_CONTENT",
      payload: {
        type: "TEXT_MESSAGE_CONTENT",
        messageId: "input",
        delta: "First input",
      },
    },
    {
      event_type: "CUSTOM",
      payload: {
        type: "CUSTOM",
        name: "a13n.harness_ui.checkpoint",
        value: { event: { continuation_id: "checkpoint-a" } },
      },
    },
    {
      event_type: "TEXT_MESSAGE_CONTENT",
      payload: {
        type: "TEXT_MESSAGE_CONTENT",
        messageId: "answer",
        delta: "First answer",
      },
    },
    {
      event_type: "TEXT_MESSAGE_CONTENT",
      payload: {
        type: "TEXT_MESSAGE_CONTENT",
        messageId: "steer",
        delta: "Instruction",
      },
    },
    {
      event_type: "CUSTOM",
      payload: {
        type: "CUSTOM",
        name: "a13n.harness_ui.checkpoint",
        value: { event: { continuation_id: "checkpoint-b" } },
      },
    },
    {
      event_type: "TEXT_MESSAGE_CONTENT",
      payload: {
        type: "TEXT_MESSAGE_CONTENT",
        messageId: "suffix",
        delta: "Still streaming",
      },
    },
  ];
  const display = new FocusDisplay();
  const replay = () => {
    display.accept(snapshot(events.length));
    display.accept(
      focusFrame({
        kind: "root_stream",
        run_id: "run-one",
        events: events.map((event, index) => ({
          ...event,
          index,
          payload_omitted: false,
        })),
      }),
    );
    display.accept(focusFrame({ kind: "ready", resume_cursor: "ready" }));
  };
  replay();
  const text = (head: string | null) =>
    display.blocksAfter(head).map((block) => block.text);
  expect(text(null)).toEqual([
    "First input",
    "First answer",
    "Instruction",
    "Still streaming",
  ]);
  // A slow response for A must not suppress the output that only B saved.
  expect(text("checkpoint-a")).toEqual([
    "First answer",
    "Instruction",
    "Still streaming",
  ]);
  expect(text("checkpoint-b")).toEqual(["Still streaming"]);
  expect(showFocusedOutput(display, "checkpoint-b", "run-one")).toBe(true);
  // A failed terminal save retains its unsaved suffix, even after activity clears.
  expect(showFocusedOutput(display, "checkpoint-b", null)).toBe(true);
  expect(showFocusedOutput(display, "terminal-head", null)).toBe(false);
  expect(showFocusedOutput(display, "unobserved-checkpoint", "run-one")).toBe(
    false,
  );
  replay();
  expect(text("checkpoint-b")).toEqual(["Still streaming"]);
  display.reset();
  expect(display.checkpoints.size).toBe(0);
});

it("updates context from the latest attributed root request, not cumulative or child usage", () => {
  const display = new FocusDisplay();
  const record = (
    response_ordinal: number,
    input_tokens: number,
    extra = {},
  ) => ({
    kind: "model",
    run_id: "run-one",
    response_ordinal,
    request_usage: { input_tokens, output_tokens: 20 },
    ...extra,
  });
  const reports = [
    [record(0, 100)],
    [record(1, 200), record(9, 999, { parent_agent_instance_id: "parent" })],
    [record(0, 100), record(1, 200)],
    [
      record(10, 999, { run_id: "other" }),
      record(11, 999, { delegation_id: "child" }),
      record(12, 999, { source: "files.media_understanding" }),
      record(13, 0, {
        usage_status: "unavailable",
        request_usage: { input_tokens: 0, output_tokens: 0 },
      }),
    ],
  ];
  display.accept(snapshot(reports.length));
  display.accept(
    focusFrame({
      kind: "root_stream",
      run_id: "run-one",
      events: reports.map((records, index) => ({
        index,
        event_type: "CUSTOM",
        payload_omitted: false,
        payload: {
          name: "a13n.harness.usage",
          value: { event: { payload: { type: "usage_report", records } } },
        },
      })),
    }),
  );
  expect(display.contextUsage).toEqual({ tokens: 220, ordinal: 1 });
  expect(display.blocks.size).toBe(0);
  display.reset();
  expect(display.contextUsage).toBeUndefined();
});

it("updates a resumed root generation without accepting forwarded child usage", () => {
  const display = new FocusDisplay();
  display.accept(snapshot(3));
  const records = [
    { sourceRun: "run-one", tokens: 100 },
    { sourceRun: "run-one", tokens: 200 },
    { sourceRun: "child-run", tokens: 999 },
  ];
  display.accept(
    focusFrame({
      kind: "root_stream",
      run_id: "run-one",
      events: records.map(({ sourceRun, tokens }, index) => ({
        index,
        event_type: "CUSTOM",
        payload_omitted: false,
        payload: {
          name: "a13n.harness.usage",
          value: {
            run_id: sourceRun,
            event: {
              payload: {
                type: "usage_report",
                usage_id: "original-scope",
                records: [
                  {
                    kind: "model",
                    run_id: "original-run",
                    response_ordinal: 2,
                    request_usage: { input_tokens: tokens, output_tokens: 20 },
                  },
                ],
              },
            },
          },
        },
      })),
    }),
  );
  expect(display.contextUsage).toEqual({ tokens: 220, ordinal: 2 });
});

it("publishes a replacement snapshot only after its complete replay, retaining the last good presentation", async () => {
  const display = new FocusDisplay();
  display.accept(snapshot(0));
  display.accept(focusFrame({ kind: "ready", resume_cursor: "original" }));
  display.accept(event(110, "Original complete output"));
  vi.useFakeTimers();
  const { socket, transport } = connectedTransport();
  const changed = vi.fn();
  const invalidate = vi.fn();
  const close = watchThread(
    transport,
    "thread-one",
    display,
    changed,
    vi.fn(),
    invalidate,
  );
  const frame = async (value: unknown) => {
    socket().frame(value);
  };
  try {
    socket().open();
    await frame({ kind: "reset", reason: "expired" });
    await vi.advanceTimersByTimeAsync(1000);
    changed.mockClear();
    await frame(snapshot(2));
    expect([...display.blocks.values()][0].text).toBe(
      "Original complete output",
    );
    expect(changed).not.toHaveBeenCalled();
    await frame({
      kind: "root_stream",
      run_id: "run-one",
      events: [
        {
          index: 0,
          event_type: "TEXT_MESSAGE_CONTENT",
          payload: {
            type: "TEXT_MESSAGE_CONTENT",
            messageId: "new",
            delta: "Replacement ",
          },
          payload_omitted: false,
        },
      ],
    });
    expect([...display.blocks.values()][0].text).toBe(
      "Original complete output",
    );
    await frame({
      kind: "root_stream",
      run_id: "run-one",
      events: [
        {
          index: 1,
          event_type: "TEXT_MESSAGE_CONTENT",
          payload: {
            type: "TEXT_MESSAGE_CONTENT",
            messageId: "new",
            delta: "complete output",
          },
          payload_omitted: false,
        },
      ],
    });
    expect(changed).not.toHaveBeenCalled();
    await frame({ kind: "ready", resume_cursor: "replacement" });
    expect([...display.blocks.values()][0].text).toBe(
      "Replacement complete output",
    );
    expect(changed).toHaveBeenCalledTimes(1);
    expect(display.cursor).toBe("replacement");
    expect(invalidate).toHaveBeenCalledWith("reconcile");
  } finally {
    close();
    transport.close();
  }
});

it.each([undefined, "output_token_limit", "future_reason"])(
  "hides recovery instructions and retains supported reason %s until visible progress",
  (reason) => {
    const display = new FocusDisplay();
    display.accept(snapshot(0));
    display.accept(focusFrame({ kind: "ready", resume_cursor: "ready" }));
    let sequence = 110;
    const emit = (event_type: string, payload: unknown) => {
      const frame = event(sequence++);
      if (frame.kind !== "event") throw new Error("Expected event");
      display.accept(
        focusFrame({
          ...frame,
          event: { ...frame.event, event_type, payload },
        }),
      );
    };
    const retry = {
      name: "a13n.harness.recovery",
      value: {
        event: {
          payload: { type: "model_retry_scheduled", attempt: 2, reason },
        },
      },
    };
    emit("CUSTOM", retry);
    emit("TEXT_MESSAGE_CONTENT", {
      messageId: "recovery",
      delta: "Internal instruction",
      metadata: { display: false },
    });
    expect(display.blocks.size).toBe(0);
    expect(display.recovery?.state).toBe("retrying");
    emit("TEXT_MESSAGE_CONTENT", { messageId: "answer", delta: "Continuing" });
    expect(display.recovery?.state).toBe("resumed");
    emit("RUN_FINISHED", {});
    expect(display.recovery).toMatchObject({
      state: "resumed",
      retries: 1,
      reason: reason === "output_token_limit" ? reason : undefined,
    });
  },
);

it("does not resume an interrupted replacement using the old cursor", async () => {
  const display = new FocusDisplay();
  display.accept(snapshot(0));
  display.accept(focusFrame({ kind: "ready", resume_cursor: "old" }));
  display.accept(event(110, "Retained"));
  vi.useFakeTimers();
  const { socket, transport } = connectedTransport();
  const close = watchThread(
    transport,
    "thread-one",
    display,
    vi.fn(),
    vi.fn(),
    vi.fn(),
  );
  try {
    socket().open();
    socket().frame(snapshot(2));
    expect(display.cursor).toBeUndefined();
    expect([...display.blocks.values()][0].text).toBe("Retained");
    socket().close();
    await vi.advanceTimersByTimeAsync(1000);
    socket().open();
    expect(socket().sent.at(-1)?.after).toBeNull();
  } finally {
    close();
  }
});

it.each([false, true])(
  "retains visible output until replacement saved history arrives (next run: %s)",
  async (nextRun) => {
    const display = new FocusDisplay();
    display.accept(snapshot(0));
    display.accept(focusFrame({ kind: "ready", resume_cursor: "old" }));
    display.accept(event(110, "Already visible answer"));
    const replacement = snapshot(nextRun ? 0 : undefined);
    if (replacement.kind !== "snapshot") throw new Error("Expected snapshot");
    replacement.snapshot.thread.continuation_id = "saved-new";
    if (replacement.snapshot.root_stream) {
      replacement.snapshot.root_stream.run_id = "run-two";
      replacement.snapshot.root_stream.base_continuation_id = "saved-new";
    }
    const frames = [
      replacement,
      ...(nextRun ? [{ kind: "ready", resume_cursor: "new-ready" }] : []),
    ];
    const { socket, transport } = connectedTransport();
    const invalidate = vi.fn();
    const close = watchThread(
      transport,
      "thread-one",
      display,
      vi.fn(),
      vi.fn(),
      invalidate,
    );
    try {
      socket().open();
      frames.forEach((frame) => socket().frame(frame));
      expect(invalidate).toHaveBeenCalledWith("reconcile");
      expect(display.cursor).toBe(nextRun ? "new-ready" : "cursor-one");
      expect(display.runId).toBe(nextRun ? "run-two" : undefined);
      // Deferred and failed history reads still select the last successful page.
      for (const staleRead of ["deferred", "failed"]) {
        const shown = display.presentationFor("initial:thread-one");
        expect(
          shown.blocksAfter(null).map((block) => block.text),
          staleRead,
        ).toEqual(["Already visible answer"]);
      }
      expect(display.presentationFor("saved-new")).toBe(display);
      expect(display.retainedPresentation).toBeUndefined();
      expect(display.blocksAfter("saved-new")).toEqual([]);
    } finally {
      close();
    }
  },
);

it("folds root replay and child shell observations into the shared process inspector", () => {
  const display = new FocusDisplay();
  display.accept(snapshot(3));
  display.accept(
    focusFrame({
      kind: "root_stream",
      run_id: "run-one",
      events: [
        {
          index: 0,
          event_type: "TOOL_CALL_START",
          payload: {
            type: "TOOL_CALL_START",
            toolCallId: "shell",
            toolCallName: "shell_exec",
          },
          payload_omitted: false,
        },
        {
          index: 1,
          event_type: "TOOL_CALL_ARGS",
          payload: {
            type: "TOOL_CALL_ARGS",
            toolCallId: "shell",
            delta: JSON.stringify({ command: "pnpm dev" }),
          },
          payload_omitted: false,
        },
        {
          index: 2,
          event_type: "TOOL_CALL_RESULT",
          payload: {
            type: "TOOL_CALL_RESULT",
            messageId: "shell:result",
            toolCallId: "shell",
            content: JSON.stringify({
              process_id: "process-one",
              status: { phase: "running" },
            }),
          },
          payload_omitted: false,
        },
      ],
    }),
  );
  display.accept(focusFrame({ kind: "ready", resume_cursor: "ready" }));
  const send = (
    sequence: number,
    event_type: string,
    payload: Record<string, unknown>,
    child = false,
  ) =>
    display.accept(
      focusFrame({
        kind: "event",
        resume_cursor: `cursor-${sequence}`,
        event: {
          sequence,
          epoch: "epoch-one",
          run_kind: child ? "child" : "root",
          thread_id: child ? "child-one" : "thread-one",
          root_thread_id: "thread-one",
          run_id: child ? "child-run" : "run-one",
          parent_thread_id: child ? "thread-one" : null,
          execution_id: child ? "exec-one" : null,
          event_type,
          payload,
          payload_omitted: false,
        },
      }),
    );
  send(
    101,
    "CUSTOM",
    {
      name: "a13n.pydantic_ai.function_tool_result",
      value: {
        event: {
          part: {
            part_kind: "tool-return",
            tool_name: "shell_exec",
            tool_call_id: "child-shell",
            content: {
              process_id: "process-one",
              status: { phase: "running" },
            },
          },
        },
      },
    },
    true,
  );
  expect(display.processes.background).toHaveLength(2);
  expect(display.processes.background[0].command).toBe("pnpm dev");
  send(
    102,
    "CUSTOM",
    {
      name: "a13n.shell.status",
      value: {
        event: { process_id: "process-one", phase: "exited", exit_code: 2 },
      },
    },
    true,
  );
  send(103, "RUN_FINISHED", {
    threadId: "thread-one",
    runId: "run-one",
    outcome: { type: "success" },
  });
  expect(display.processes.background.map((item) => item.phase)).toEqual([
    "unavailable",
    "exited",
  ]);
  expect(display.processes.background[1].exitCode).toBe(2);
  display.reset();
  expect(display.processes.background).toEqual([]);
});

it("backs off repeated snapshot races after one immediate retry while retaining visible output", async () => {
  vi.useFakeTimers();
  const display = new FocusDisplay();
  display.accept(snapshot(0));
  display.accept({ kind: "ready", resume_cursor: "ready" });
  display.blocks.set("kept", {
    id: "kept",
    kind: "assistant",
    text: "Keep this output",
  });
  const { socket, transport } = connectedTransport();
  const connection = vi.fn();
  const close = watchThread(
    transport,
    "thread-one",
    display,
    vi.fn(),
    connection,
    vi.fn(),
  );
  try {
    socket().open();
    const reset = () =>
      socket().frame({ kind: "reset", reason: "live_snapshot_changed" });
    const count = () =>
      socket().sent.filter((item) => item.kind === "subscribe").length;
    reset();
    await vi.advanceTimersByTimeAsync(1);
    expect(count()).toBe(2);
    reset();
    expect(display.blocks.get("kept")?.text).toBe("Keep this output");
    await vi.advanceTimersByTimeAsync(1000);
    expect(count()).toBe(3);
    reset();
    await vi.advanceTimersByTimeAsync(1000);
    expect(count()).toBe(3);
    await vi.advanceTimersByTimeAsync(1000);
    expect(count()).toBe(4);
    expect(FakeWebSocket.instances).toHaveLength(1);
  } finally {
    close();
    vi.useRealTimers();
  }
});

it("preserves screenshot attachments through native tool result folding and stream replay", () => {
  const display = new FocusDisplay();
  const image = {
    thread_id: "thread-one",
    attachment: {
      attachment_id: "attachment-screen",
      name: "desktop.png",
      media_type: "image/png",
      size: 128,
    },
  };
  const events = [
    {
      event_type: "TOOL_CALL_START",
      payload: {
        type: "TOOL_CALL_START",
        toolCallId: "capture",
        toolCallName: "computer_observe",
      },
    },
    {
      event_type: "CUSTOM",
      payload: {
        type: "CUSTOM",
        name: "a13n.harness-ui.tool_images",
        value: {
          event: {
            tool_call_id: "capture",
            images: [image],
            unavailable: false,
          },
        },
      },
    },
    {
      event_type: "CUSTOM",
      payload: {
        type: "CUSTOM",
        name: "a13n.pydantic_ai.function_tool_result",
        value: {
          event: {
            part: {
              part_kind: "tool-return",
              tool_name: "computer_observe",
              tool_call_id: "capture",
              content: { ok: true, observation_id: "obs-one" },
            },
          },
        },
      },
    },
  ];
  display.accept(snapshot(events.length));
  display.accept(
    focusFrame({
      kind: "root_stream",
      run_id: "run-one",
      events: events.map((item, index) => ({
        ...item,
        index,
        payload_omitted: false,
      })),
    }),
  );
  display.accept(focusFrame({ kind: "ready", resume_cursor: "ready" }));
  expect(display.blocks.size).toBe(1);
  expect(display.blocks.get("run-one:capture")).toMatchObject({
    images: [image],
    imageUnavailable: false,
    name: "computer_observe",
  });
  expect(display.blocks.get("run-one:capture")?.result).toContain("obs-one");
});

it("renders only authored custom input as user text in live and replay views", () => {
  const events = [
    "user",
    "steering",
    "context",
    "recovery",
    "async_subagent",
    "background_process",
  ].map((source, index) => ({
    event_type: "CUSTOM",
    payload: {
      type: "CUSTOM",
      name: `a13n.input.${source}`,
      metadata: { display: true, source_id: "input-one" },
      value: {
        event: {
          message_id: `run-one:input:${index}`,
          role: source === "user" || source === "steering" ? "user" : "system",
          input_id: "input-one",
          source,
          content: `${source} text`,
        },
      },
    },
    payload_omitted: false,
  }));
  const replay = new FocusDisplay();
  replay.accept(snapshot(events.length));
  replay.accept(
    focusFrame({
      kind: "root_stream",
      run_id: "run-one",
      events: events.map((event, index) => ({ index, ...event })),
      next_index: events.length,
      complete: true,
    }),
  );
  const live = new FocusDisplay();
  live.accept(snapshot(0));
  live.accept(focusFrame({ kind: "ready", resume_cursor: "cursor-ready" }));
  for (const [index, input] of events.entries()) {
    const sequence = index + 101;
    live.accept(
      focusFrame({
        kind: "event",
        resume_cursor: `cursor-${sequence}`,
        event: {
          sequence,
          epoch: "epoch-one",
          run_kind: "root",
          thread_id: "thread-one",
          root_thread_id: "thread-one",
          run_id: "run-one",
          ...input,
        },
      }),
    );
  }
  expect([...live.blocks.values()]).toEqual([...replay.blocks.values()]);
  expect(
    [...live.blocks.values()].map((block) => [block.kind, block.text]),
  ).toEqual([
    ["user", "user text"],
    ["user", "steering text"],
  ]);
});

it("isolates inline standard and custom tools without treating child progress as root progress", () => {
  const display = new FocusDisplay();
  display.accept(snapshot(0));
  display.accept(focusFrame({ kind: "ready", resume_cursor: "ready" }));
  let sequence = 100;
  const send = (payload: Record<string, unknown>) => {
    const frame = event(++sequence);
    if (frame.kind !== "event") throw new Error("fixture");
    frame.event.event_type = String(payload.type);
    frame.event.payload = payload;
    display.accept(frame);
  };
  send({ type: "TOOL_CALL_START", toolCallId: "same", toolCallName: "root" });
  send({
    type: "TOOL_CALL_START",
    toolCallId: "same",
    toolCallName: "child",
    subagentRunId: "child-a",
  });
  send({
    type: "CUSTOM",
    name: "a13n.filesystem.edit_applied",
    subagentRunId: "child-a",
    value: {
      event: {
        tool_call_id: "same",
        file_path: "/app",
        before: "a",
        after: "b",
      },
    },
  });
  send({
    type: "CUSTOM",
    name: "a13n.harness.recovery",
    subagentRunId: "child-a",
    value: {
      event: { payload: { type: "model_retry_scheduled", attempt: 2 } },
    },
  });
  send({
    type: "TOOL_CALL_RESULT",
    toolCallId: "same",
    messageId: "result",
    content: [
      {
        type: "image",
        source: { type: "url", value: "https://example.com/a.png" },
      },
    ],
    subagentRunId: "child-a",
  });
  expect(display.blocks.get("run-one:same")?.edit).toBeUndefined();
  expect(display.blocks.get("run-one:child-a:same")).toMatchObject({
    subagentRunId: "child-a",
    edit: { after: "b" },
    resultParts: [{ type: "image" }],
  });
  expect(display.recovery).toBeUndefined();
  send({
    type: "SUBAGENT_FINISHED",
    subagentRunId: "child-a",
    outcome: { type: "suspended" },
  });
  expect(display.blocks.get("run-one:inline:child-a")?.childState).toBe(
    "suspended",
  );
  expect(display.blocks.get("run-one:child-a:same")?.stopped).toBe(true);
  expect(display.blocks.get("run-one:same")?.stopped).toBeUndefined();
  expect(display.gap).toBe(false);
  send({
    type: "TOOL_CALL_RESULT",
    toolCallId: "bad",
    content: "missing required message identity",
  });
  expect(display.gap).toBe(true);
  expect(display.blocks.has("run-one:bad")).toBe(false);
});

function compactItem(
  id: string,
  sequence: number,
  content: Record<string, unknown>,
  kind = "text_message",
) {
  return {
    id,
    ordinal: sequence,
    kind,
    state: "completed",
    first_stream_id: `1-${sequence}`,
    last_stream_id: `1-${sequence}`,
    started_at: "2026-10-04T00:00:00Z",
    ended_at: null,
    content,
  };
}
function compactFrame(
  sequence: number,
  items: ReturnType<typeof compactItem>[],
) {
  const frame = event(sequence);
  if (frame.kind !== "event") throw new Error("event fixture");
  frame.event.event_type = "CUSTOM";
  frame.event.payload = {
    type: "CUSTOM",
    name: "a13n.display.snapshot",
    value: {
      items,
      position: {
        attempt: 1,
        sequence: Math.max(
          ...items.map((item) => Number(item.last_stream_id.split("-")[1])),
        ),
      },
    },
  } as typeof frame.event.payload;
  return frame;
}
function rawFrame(
  sequence: number,
  position: number | null,
  payload: Record<string, unknown>,
  item: ItemPatch | null,
) {
  const frame = event(sequence);
  if (frame.kind !== "event") throw new Error("event fixture");
  return focusFrame({
    ...frame,
    event: {
      ...frame.event,
      event_type: payload.type,
      payload,
      display_position:
        position == null ? null : { attempt: 1, sequence: position },
      item,
    },
  });
}

function creation(
  id: string,
  position: number,
  content: Record<string, unknown>,
  kind: DisplayItem["kind"] = "text_message",
  state: DisplayItem["state"] = "completed",
): ItemPatch["changes"][number] {
  return {
    op: "create",
    item: { ...compactItem(id, position, content, kind), kind, state },
  };
}

function update(
  id: string,
  position: number,
  state: DisplayItem["state"],
  change: {
    set?: Record<string, unknown>;
    append?: { path: string[]; text: string }[];
    unset?: string[];
  } = {},
): ItemPatch["changes"][number] {
  return {
    op: "update",
    id,
    fields: { state, last_stream_id: `1-${position}` },
    ...change,
  };
}

function toolFrame(
  sequence: number,
  position: number,
  payload: Record<string, unknown>,
  id: string,
  state: DisplayItem["state"] = "in_progress",
) {
  let change: ItemPatch["changes"][number];
  switch (payload.type) {
    case "TOOL_CALL_START":
      change = creation(
        id,
        position,
        {
          toolCallId: payload.toolCallId,
          toolCallName: payload.toolCallName,
          arguments: "",
          subagentRunId: payload.subagentRunId,
        },
        "tool_call",
        state,
      );
      break;
    case "TOOL_CALL_ARGS":
      change = update(id, position, state, {
        append: [{ path: ["arguments"], text: String(payload.delta) }],
      });
      break;
    case "TOOL_CALL_END":
      change = update(id, position, state, {
        set: { arguments_complete: true },
      });
      break;
    case "TOOL_CALL_RESULT":
      change = update(id, position, state, {
        set: { result: payload.content },
      });
      break;
    default: {
      const value = payload.value as {
        event?: { part?: Record<string, unknown> };
      };
      const part = value.event?.part;
      change = update(id, position, state, {
        set: part
          ? { value: part.content, outcome: part.outcome }
          : { acp: value },
      });
    }
  }
  return rawFrame(sequence, position, payload, { changes: [change] });
}
it("classifies ACP commands and file reads before the run is saved", () => {
  const display = new FocusDisplay();
  display.accept(snapshot(0));
  display.accept(focusFrame({ kind: "ready", resume_cursor: "ready" }));
  let position = 0;
  const send = (
    id: string,
    payload: Record<string, unknown>,
    state?: DisplayItem["state"],
  ) => {
    position++;
    display.accept(toolFrame(100 + position, position, payload, id, state));
  };
  for (const id of ["ls", "pwd"]) {
    send(id, {
      type: "TOOL_CALL_START",
      toolCallId: id,
      toolCallName: "run_command",
    });
    send(id, {
      type: "TOOL_CALL_ARGS",
      toolCallId: id,
      delta: JSON.stringify({ CommandLine: id }),
    });
    send(id, {
      type: "CUSTOM",
      name: "a13n.acp.tool",
      value: {
        toolCallId: id,
        title: `Run ${id}`,
        kind: "execute",
        status: "in_progress",
      },
    });
  }
  const tool = (id: string) => {
    const block = display.blocks.get(id)!;
    return {
      ...block,
      name: block.name!,
      input: block.text,
      inputComplete: block.done,
      live: true,
    };
  };
  expect(describeTool(tool("pwd"))).toMatchObject({
    label: "Run command",
    summary: "pwd",
    running: true,
  });
  expect(activitySummary([tool("ls"), tool("pwd")]).title).toBe(
    "Running 2 commands",
  );

  for (const id of ["ls", "pwd"]) {
    send(id, { type: "TOOL_CALL_END", toolCallId: id });
    send(
      id,
      { type: "TOOL_CALL_RESULT", toolCallId: id, content: "workspace" },
      "completed",
    );
  }
  expect(activitySummary([tool("ls"), tool("pwd")]).title).toBe(
    "Ran 2 commands",
  );

  const id = "read";
  send(id, {
    type: "TOOL_CALL_START",
    toolCallId: id,
    toolCallName: "read_file",
  });
  send(id, {
    type: "CUSTOM",
    name: "a13n.acp.tool",
    value: {
      toolCallId: id,
      title: "Read README",
      kind: "read",
      status: "in_progress",
      locations: [{ path: "/workspace/README.md" }],
    },
  });
  expect(describeTool(tool(id))).toMatchObject({
    label: "Read",
    summary: "/workspace/README.md",
    running: true,
  });
  expect(display.blocks.size).toBe(3);
});

it("shows a post-checkpoint update to an AppCard only in the owner stream", () => {
  const card = {
    id: `appcard_${"a".repeat(32)}`,
    app_id: "fixture",
    kind: "greeting",
    schema_version: 1,
    anchor: { thread_id: "thread-one", run_id: "run-one" },
    payload: "First",
  };
  const item = (sequence: number, payload: string) =>
    compactItem(
      `card-${sequence}`,
      sequence,
      {
        name: "a13n.app.card",
        value: { event: { card: { ...card, payload } } },
      },
      "observation",
    );
  const checkpoint = compactItem(
    "checkpoint",
    3,
    {
      name: "a13n.harness_ui.checkpoint",
      value: {
        event: { continuation_id: "saved-card", display_position: "1-2" },
      },
    },
    "observation",
  );
  for (const visible of [true, false]) {
    const display = new FocusDisplay(undefined, undefined, visible);
    display.accept(snapshot(0));
    display.accept(focusFrame({ kind: "ready", resume_cursor: "ready" }));
    display.accept(compactFrame(101, [item(2, "First"), checkpoint]));
    expect(display.blocksAfter("saved-card")).toEqual([]);
    display.accept(
      compactFrame(102, [item(2, "First"), checkpoint, item(4, "Updated")]),
    );
    expect(
      display.blocksAfter("saved-card").map((block) => block.card?.payload),
    ).toEqual(visible ? ["Updated"] : []);
    expect(display.blocks.size).toBe(visible ? 1 : 0);
  }
});

it("uses frozen compact coverage, not the later checkpoint notification position", () => {
  const display = new FocusDisplay();
  display.accept(snapshot(0));
  display.accept(focusFrame({ kind: "ready", resume_cursor: "ready" }));
  const changes = [
    compactItem("saved", 2, { role: "assistant", text: "saved text" }),
    compactItem("child", 4, {
      role: "assistant",
      text: "concurrent child",
      subagentRunId: "child-run",
    }),
    compactItem(
      "checkpoint",
      5,
      {
        name: "a13n.harness_ui.checkpoint",
        value: {
          event: {
            continuation_id: "checkpoint-one",
            display_position: "1-3",
          },
        },
      },
      "observation",
    ),
  ];
  display.accept(compactFrame(101, changes));
  expect(
    display.blocksAfter("checkpoint-one").map((block) => block.text),
  ).toEqual(["concurrent child"]);
  display.accept(
    rawFrame(
      102,
      6,
      {
        type: "TEXT_MESSAGE_CONTENT",
        messageId: "child-native",
        subagentRunId: "child-run",
        delta: " done",
      },
      {
        changes: [
          update("child", 6, "in_progress", {
            append: [{ path: ["text"], text: " done" }],
          }),
        ],
      },
    ),
  );
  expect(display.blocks.get("child")?.text).toBe("concurrent child done");
  expect(() =>
    display.accept(
      rawFrame(
        103,
        8,
        {
          type: "TEXT_MESSAGE_CONTENT",
          messageId: "child-native",
          delta: "bad",
        },
        {
          changes: [
            update("child", 8, "in_progress", {
              append: [{ path: ["text"], text: "bad" }],
            }),
          ],
        },
      ),
    ),
  ).toThrow();
  expect(display.blocks.get("child")?.text).toBe("concurrent child done");
});
it("refreshes checkpoint and usage queries from compact observations and resumes retry status", async () => {
  const { focusRefresh } = await import("./stream");
  const checkpoint = compactItem(
    "checkpoint",
    2,
    {
      name: "a13n.harness_ui.checkpoint",
      value: {
        event: {
          continuation_id: "saved",
          display_position: "1-1",
        },
      },
    },
    "observation",
  );
  expect(focusRefresh(compactFrame(101, [checkpoint]))).toBe("checkpoint");
  expect(
    focusRefresh(
      compactFrame(102, [
        compactItem(
          "usage",
          3,
          {
            name: "a13n.harness.usage",
            value: {
              event: {
                payload: { type: "usage_report", records: [] },
              },
            },
          },
          "observation",
        ),
      ]),
    ),
  ).toBe("usage");
  const display = new FocusDisplay();
  display.accept(snapshot(0));
  display.accept(focusFrame({ kind: "ready", resume_cursor: "ready" }));
  display.accept(
    compactFrame(101, [
      compactItem(
        "retry",
        1,
        {
          name: "a13n.harness.recovery",
          value: {
            event: {
              payload: { type: "model_retry_scheduled", attempt: 2 },
            },
          },
        },
        "observation",
      ),
      compactItem("answer", 2, { text: "resumed", role: "assistant" }),
    ]),
  );
  expect(display.recovery?.state).toBe("resumed");
});

it("removes covered compact context summaries without hiding later observations", () => {
  const display = new FocusDisplay();
  display.accept(snapshot(0));
  display.accept(focusFrame({ kind: "ready", resume_cursor: "ready" }));
  const summary = (id: string, sequence: number) =>
    compactItem(
      id,
      sequence,
      {
        name: "a13n.context.compaction_summary",
        value: { event: { operation_id: id, summary: id } },
      },
      "observation",
    );
  display.accept(
    compactFrame(101, [
      summary("saved-context", 5),
      summary("later-context", 10),
      compactItem(
        "checkpoint",
        11,
        {
          name: "a13n.harness_ui.checkpoint",
          value: {
            event: {
              continuation_id: "saved",
              display_position: "1-9",
            },
          },
        },
        "observation",
      ),
    ]),
  );
  expect(display.blocksAfter("saved").map((block) => block.id)).toEqual([
    "context:later-context",
  ]);
});

it("continues active snapshot text and tool arguments without duplicate blocks after a checkpoint", () => {
  const display = new FocusDisplay();
  display.accept(snapshot(0));
  display.accept(focusFrame({ kind: "ready", resume_cursor: "ready" }));
  display.accept(
    compactFrame(101, [
      {
        ...compactItem("text", 1, {
          messageId: "native",
          role: "assistant",
          text: "hello",
        }),
        state: "in_progress",
      },
      {
        ...compactItem(
          "tool",
          2,
          {
            toolCallId: "call",
            toolCallName: "shell_exec",
            arguments: '{"command":"echo',
          },
          "tool_call",
        ),
        state: "in_progress",
      },
      compactItem(
        "checkpoint",
        3,
        {
          name: "a13n.harness_ui.checkpoint",
          value: {
            event: { continuation_id: "saved", display_position: "1-2" },
          },
        },
        "observation",
      ),
    ]),
  );
  expect(display.blocksAfter("saved")).toEqual([]);
  display.accept(
    rawFrame(
      102,
      4,
      { type: "TEXT_MESSAGE_CONTENT", messageId: "native", delta: " world" },
      {
        changes: [
          update("text", 4, "in_progress", {
            append: [{ path: ["text"], text: " world" }],
          }),
        ],
      },
    ),
  );
  display.accept(
    toolFrame(
      103,
      5,
      { type: "TOOL_CALL_ARGS", toolCallId: "call", delta: ' hello"}' },
      "tool",
    ),
  );
  display.accept(
    toolFrame(104, 6, { type: "TOOL_CALL_END", toolCallId: "call" }, "tool"),
  );
  expect(display.blocks.size).toBe(2);
  expect(display.blocksAfter("saved").map((block) => block.text)).toEqual([
    "hello world",
    '{"command":"echo hello"}',
  ]);
  expect(display.gap).toBe(false);
});

it.each([
  { nativeFirst: false, owned: false },
  { nativeFirst: true, owned: false },
  { nativeFirst: false, owned: true },
  { nativeFirst: true, owned: true },
])(
  "preserves shell commands across dual results (native first: $nativeFirst, Host owned: $owned)",
  ({ nativeFirst, owned }) => {
    const display = new FocusDisplay();
    display.accept(snapshot(0));
    display.accept(focusFrame({ kind: "ready", resume_cursor: "ready" }));
    const processId = owned ? "exec-one" : "process-one";
    const result = owned
      ? {
          type: "tool_execution_receipt",
          execution_id: processId,
          tool_name: "shell_exec",
          status: "running",
        }
      : {
          ok: true,
          process_id: processId,
          status: { phase: "running" },
        };
    const native = {
      type: "CUSTOM",
      name: "a13n.pydantic_ai.function_tool_result",
      value: {
        event: {
          part: {
            tool_call_id: "call",
            tool_name: "shell_exec",
            part_kind: "tool-return",
            outcome: "success",
            content: result,
          },
        },
      },
    };
    const protocol = {
      type: "TOOL_CALL_RESULT",
      toolCallId: "call",
      content: JSON.stringify(result),
    };
    const events = [
      {
        type: "TOOL_CALL_START",
        toolCallId: "call",
        toolCallName: "shell_exec",
      },
      {
        type: "TOOL_CALL_ARGS",
        toolCallId: "call",
        delta: '{"command":"server"}',
      },
      { type: "TOOL_CALL_END", toolCallId: "call" },
      ...(nativeFirst ? [native, protocol] : [protocol, native]),
    ];
    events.forEach((payload, index) =>
      display.accept(
        toolFrame(
          101 + index,
          index + 1,
          payload,
          "tool-item",
          index >= 3 ? "completed" : "in_progress",
        ),
      ),
    );
    expect(display.blocks.size).toBe(1);
    expect(display.blocks.get("tool-item")).toMatchObject({
      name: "shell_exec",
      text: '{"command":"server"}',
    });
    if (owned) {
      expect(display.processes.background).toEqual([]);
      display.accept(
        compactFrame(106, [
          compactItem(
            "wait-item",
            6,
            {
              toolCallId: "wait-call",
              toolCallName: "shell_wait",
              arguments: JSON.stringify({ process_id: processId }),
              value: {
                process_id: processId,
                status: { phase: "running" },
              },
            },
            "tool_call",
          ),
        ]),
      );
    }
    expect(display.processes.background).toMatchObject([
      { command: "server", processId, phase: "running" },
    ]);
    if (owned) {
      expect(display.blocks.get("wait-item")?.shellCommand).toBe("server");
      display.accept(
        compactFrame(107, [
          compactItem(
            "retrieval",
            7,
            {
              toolCallId: "retrieval-call",
              toolCallName: "tool_execution_result",
              arguments: JSON.stringify({ execution_id: processId }),
              value: {
                ok: true,
                status: { phase: "exited", exit_code: 7 },
                stderr: { text: "failed" },
              },
            },
            "tool_call",
          ),
        ]),
      );
      expect(display.blocks.get("retrieval")?.shellCommand).toBe("server");
      expect(display.processes.background[0]).toMatchObject({
        phase: "exited",
        exitCode: 7,
      });
    }
  },
);

it("resolves Shell command context at argument completion rather than each delta", () => {
  const display = new FocusDisplay();
  display.accept(snapshot(0));
  display.accept(focusFrame({ kind: "ready", resume_cursor: "ready" }));
  let sequence = 101;
  const emit = (event_type: string, payload: unknown) => {
    const frame = event(sequence++);
    if (frame.kind !== "event") throw new Error("Expected event");
    display.accept(
      focusFrame({ ...frame, event: { ...frame.event, event_type, payload } }),
    );
  };
  const lookup = vi.spyOn(display.processes, "command");
  try {
    emit("TOOL_CALL_START", {
      toolCallId: "start",
      toolCallName: "shell_exec",
    });
    const input = JSON.stringify({ command: "echo done" });
    for (const delta of input)
      emit("TOOL_CALL_ARGS", { toolCallId: "start", delta });
    expect(lookup).not.toHaveBeenCalled();
    emit("TOOL_CALL_END", { toolCallId: "start" });
    expect(lookup).toHaveBeenCalledTimes(1);
    expect(
      [...display.blocks.values()].find((block) => block.toolCallId === "start")
        ?.shellCommand,
    ).toBe("echo done");
  } finally {
    lookup.mockRestore();
  }
});

it("signals successful live native browser use without replaying it after reconnect", () => {
  const display = new FocusDisplay();
  display.accept(snapshot(0));
  display.accept(focusFrame({ kind: "ready", resume_cursor: "ready" }));
  display.accept(
    compactFrame(101, [
      compactItem(
        "browser",
        1,
        {
          toolCallId: "call",
          toolCallName: "browser_navigate",
          arguments: "{}",
          outcome: "success",
        },
        "tool_call",
      ),
    ]),
  );
  expect(display.browserActivityRunId).toBeUndefined();
  display.accept(
    toolFrame(
      102,
      2,
      {
        type: "TOOL_CALL_START",
        toolCallId: "live",
        toolCallName: "browser_navigate",
      },
      "live",
    ),
  );
  display.accept(
    toolFrame(
      103,
      3,
      {
        type: "CUSTOM",
        name: "a13n.pydantic_ai.function_tool_result",
        value: {
          event: {
            part: {
              tool_call_id: "live",
              tool_name: "browser_navigate",
              part_kind: "tool-return",
              outcome: "success",
              content: "navigated",
            },
          },
        },
      },
      "live",
      "completed",
    ),
  );
  expect(display.browserActivityRunId).toBe("run-one");
  display.accept(snapshot(0));
  expect(display.browserActivityRunId).toBe("run-one");
});

it.each([
  ["browser_navigate", {}, "error", false],
  ["browser_tabs", { action: "list" }, "success", false],
  ["browser_tabs", { action: "close" }, "success", false],
  ["browser_tabs", { action: "new" }, "success", true],
  ["browser_tabs", { action: "select", tab: "t1" }, "success", true],
] as const)(
  "browser activity for %s %j (%s)",
  (name, args, outcome, active) => {
    const display = new FocusDisplay();
    display.accept(snapshot(0));
    display.accept(focusFrame({ kind: "ready", resume_cursor: "ready" }));
    display.accept(
      toolFrame(
        101,
        1,
        { type: "TOOL_CALL_START", toolCallId: "call", toolCallName: name },
        "call",
      ),
    );
    display.accept(
      toolFrame(
        102,
        2,
        {
          type: "TOOL_CALL_ARGS",
          toolCallId: "call",
          delta: JSON.stringify(args),
        },
        "call",
      ),
    );
    display.accept(
      toolFrame(
        103,
        3,
        {
          type: "CUSTOM",
          name: "a13n.pydantic_ai.function_tool_result",
          value: {
            event: {
              part: {
                tool_call_id: "call",
                tool_name: name,
                part_kind: "tool-return",
                outcome,
                content: "result",
              },
            },
          },
        },
        "call",
        "completed",
      ),
    );
    expect(display.browserActivityRunId).toBe(active ? "run-one" : undefined);
  },
);

it("retains context recovery warnings after successful recovery without retry state", () => {
  const display = new FocusDisplay();
  display.accept(snapshot(0));
  display.accept(focusFrame({ kind: "ready", resume_cursor: "ready" }));
  let sequence = 110;
  const emit = (event_type: string, payload: unknown) => {
    const frame = event(sequence++);
    if (frame.kind !== "event") throw new Error("Expected event");
    display.accept(
      focusFrame({ ...frame, event: { ...frame.event, event_type, payload } }),
    );
  };
  for (const outcome of ["prepared", "resumed"]) {
    emit("CUSTOM", {
      name: "a13n.harness.recovery",
      value: {
        event: {
          payload: {
            type: "context_recovery",
            outcome,
            warning: "Immediate root-cause investigation is required.",
          },
        },
      },
    });
  }
  emit("TEXT_MESSAGE_CONTENT", { messageId: "answer", delta: "Completed" });
  emit("RUN_FINISHED", {});
  expect(display.recovery).toBeUndefined();
  const warning = [...display.blocks.values()].filter(
    (block) => block.kind === "activity",
  );
  expect(warning).toHaveLength(1);
  expect(warning[0].text).toContain(
    "Immediate root-cause investigation is required.",
  );
  expect(warning[0].recoveryOutcome).toBe("resumed");
});

it.each(["user", "steering", "media"])(
  "preserves %s input ownership through live frames and compact reopen",
  (kind) => {
    const source = kind === "steering" ? "steering" : "user";
    const display = new FocusDisplay();
    display.accept(snapshot(0));
    display.accept(focusFrame({ kind: "ready", resume_cursor: "ready" }));
    display.accept(
      rawFrame(
        101,
        1,
        {
          type: "CUSTOM",
          name: `a13n.input.${kind}`,
          value: {
            event: {
              source,
              input_id: "native-attempt",
              message_id: "input-message",
              content:
                kind === "media"
                  ? { url: "https://example.test/image.png" }
                  : "Prompt",
            },
          },
        },
        {
          changes: [
            creation("input-item", 1, {
              role: "user",
              text: kind === "media" ? "" : "Prompt",
              input_source: source,
              input_group: "native-attempt",
              ...(kind === "media" ? { input_media: true } : {}),
            }),
          ],
        },
      ),
    );
    const live = [...display.blocks.values()].find(
      (block) => block.inputGroup === "native-attempt",
    );
    expect(live).toMatchObject({
      id: "input-item",
      inputSource: source,
      inputGroup: "native-attempt",
    });
    const reopened = new FocusDisplay();
    reopened.accept(snapshot(0));
    reopened.accept(focusFrame({ kind: "ready", resume_cursor: "ready" }));
    reopened.accept(
      compactFrame(102, [
        compactItem("input-item", 1, {
          role: "user",
          text: "Prompt",
          input_source: source,
          input_group: "native-attempt",
        }),
      ]),
    );
    expect(reopened.blocks.get("input-item")).toMatchObject({
      inputSource: source,
      inputGroup: "native-attempt",
    });
  },
);

it("keeps a child's live suffix after the exact selected request checkpoint", () => {
  const display = new FocusDisplay();
  display.accept(snapshot(0));
  display.accept(focusFrame({ kind: "ready", resume_cursor: "ready" }));
  display.accept(childEvent(101));
  const marker = childEvent(102);
  if (marker.kind !== "event") throw new Error("Expected event");
  marker.event.event_type = "CUSTOM";
  marker.event.payload = {
    type: "CUSTOM",
    name: "a13n.harness_ui.checkpoint",
    value: { event: { continuation_id: "child-checkpoint" } },
  };
  display.accept(marker);
  display.accept(
    childEvent(103, "execution-one", {
      messageId: "later",
      delta: "unsaved suffix",
    }),
  );
  const child = display.children.get("execution-one")!.display;
  expect(
    child.blocksAfter("child-checkpoint").map((block) => block.text),
  ).toEqual(["unsaved suffix"]);
});

it("retains displayable execution notices without exposing ordinary hidden input", () => {
  const display = new FocusDisplay();
  display.accept(snapshot(0));
  display.accept(focusFrame({ kind: "ready", resume_cursor: "ready" }));
  const notice = event(101, "original");
  if (notice.kind !== "event") throw new Error("Expected event");
  notice.event.payload = {
    type: "CUSTOM",
    name: "a13n.input.steering",
    metadata: { display: true, "a13n.steering-source": "tool_execution" },
    value: {
      event: {
        message_id: "notification",
        content:
          "Tool notification · shell_exec · execution_id=exec-one · succeeded",
        source: "tool_execution",
      },
    },
  };
  notice.event.event_type = "CUSTOM";
  display.accept(notice);
  const hidden = structuredClone(notice);
  hidden.event.sequence = 102;
  hidden.resume_cursor = "C102";
  hidden.event.payload = {
    type: "CUSTOM",
    name: "a13n.input.steering",
    metadata: { display: false },
    value: {
      event: {
        message_id: "hidden",
        content: "internal guidance",
        source: "steering",
      },
    },
  };
  display.accept(hidden);
  const text = [...display.blocks.values()]
    .map((block) => block.text)
    .join("\n");
  expect(text).toContain("Tool notification");
  expect(text).not.toContain("internal guidance");
});

it("a child checkpoint recovers a trimmed prefix without hiding a later unsaved gap", () => {
  const display = new FocusDisplay();
  display.accept(snapshot(0));
  display.accept(focusFrame({ kind: "ready", resume_cursor: "ready" }));
  for (let i = 0; i < 130; i++)
    display.accept(
      childEvent(101 + i, "execution-one", {
        messageId: `before-${i}`,
        delta: "saved content",
      }),
    );
  const child = display.children.get("execution-one")!.display;
  expect(child.gap).toBe(true);
  const marker = childEvent(231);
  if (marker.kind !== "event") throw new Error("Expected child event");
  marker.event.event_type = "CUSTOM";
  marker.event.payload = {
    type: "CUSTOM",
    name: "a13n.harness_ui.checkpoint",
    value: { event: { continuation_id: "saved-prefix" } },
  };
  display.accept(marker);
  expect(child.gap).toBe(false);
  for (let i = 0; i < 10; i++)
    display.accept(
      childEvent(232 + i, "execution-one", {
        messageId: `after-${i}`,
        delta: "new content",
      }),
    );
  expect(child.gap).toBe(false);
  expect(child.blocksAfter("saved-prefix")).toHaveLength(10);
  for (let i = 10; i < 130; i++)
    display.accept(
      childEvent(232 + i, "execution-one", {
        messageId: `after-${i}`,
        delta: "new content",
      }),
    );
  expect(child.gap).toBe(true);
});

it("starts a clean focus subscription after rewind and ignores late frames from the discarded suffix", () => {
  const display = new FocusDisplay();
  const { socket, transport } = connectedTransport();
  const close = watchThread(
    transport,
    "thread-one",
    display,
    vi.fn(),
    vi.fn(),
    vi.fn(),
  );
  try {
    socket().open();
    const channel = () =>
      socket().sent.findLast((item) => item.kind === "subscribe")!;
    const previous = channel().channel;
    const replay = (text: string, current = channel().channel) => {
      socket().frame(snapshot(1), current);
      socket().frame(
        {
          kind: "root_stream",
          run_id: "run-one",
          events: [
            {
              index: 0,
              event_type: "TEXT_MESSAGE_CONTENT",
              payload_omitted: false,
              payload: {
                type: "TEXT_MESSAGE_CONTENT",
                messageId: "message-one",
                delta: text,
              },
            },
          ],
        },
        current,
      );
      socket().frame({ kind: "ready", resume_cursor: "ready" }, current);
    };
    replay("discarded suffix");
    const texts = () => [...display.blocks.values()].map((block) => block.text);
    expect(texts()).toEqual(["discarded suffix"]);
    close.reset();
    expect(channel().channel).not.toBe(previous);
    expect(channel().after).toBeNull();
    expect(display.blocks.size).toBe(0);
    expect(display.presentationFor(null).blocks.size).toBe(0);
    replay("late discarded frame", previous);
    expect(display.blocks.size).toBe(0);
    replay("replacement output");
    expect(texts()).toEqual(["replacement output"]);
  } finally {
    close();
  }
});

it("retries an expired focus cursor immediately once with a snapshot bootstrap, then backs off", async () => {
  vi.useFakeTimers();
  const display = new FocusDisplay();
  display.cursor = "expired-cursor";
  const { socket, transport } = connectedTransport();
  const close = watchThread(
    transport,
    "thread-one",
    display,
    vi.fn(),
    vi.fn(),
    vi.fn(),
  );
  try {
    socket().open();
    const subscribes = () =>
      socket().sent.filter((item) => item.kind === "subscribe");
    expect(subscribes()).toHaveLength(1);
    expect(subscribes()[0].after).toBe("expired-cursor");

    socket().frame({ kind: "reset", reason: "live_cursor_expired" });
    await vi.advanceTimersByTimeAsync(0);
    expect(subscribes()).toHaveLength(2);
    expect(subscribes()[1].after).toBeNull();

    // A second reset before snapshot completion must not spin in a tight loop.
    socket().frame({ kind: "reset", reason: "live_cursor_expired" });
    await vi.advanceTimersByTimeAsync(999);
    expect(subscribes()).toHaveLength(2);
    await vi.advanceTimersByTimeAsync(1);
    expect(subscribes()).toHaveLength(3);
  } finally {
    close();
  }
});

it("applies transient progress without advancing the suffix and clears it at scope end", () => {
  const display = new FocusDisplay();
  display.accept(snapshot(0));
  display.accept(focusFrame({ kind: "ready", resume_cursor: "ready" }));
  display.accept(
    toolFrame(
      101,
      1,
      {
        type: "TOOL_CALL_START",
        toolCallId: "call",
        toolCallName: "scan",
        subagentRunId: "child",
      },
      "tool",
    ),
  );
  const progress = { progress: 2, total: 4, message: null };
  display.accept(
    rawFrame(
      102,
      null,
      { type: "CUSTOM", name: "a13n.harness.tool_progress" },
      {
        changes: [{ op: "update", id: "tool", set: { progress } }],
      },
    ),
  );
  expect(display.blocks.get("tool")?.progress).toEqual({
    progress: 2,
    total: 4,
    message: null,
  });
  display.accept(
    rawFrame(
      103,
      2,
      { type: "SUBAGENT_FINISHED", subagentRunId: "child" },
      {
        changes: [
          creation(
            "terminal",
            2,
            { type: "SUBAGENT_FINISHED", subagentRunId: "child" },
            "observation",
          ),
          update("tool", 2, "interrupted", { unset: ["progress"] }),
        ],
      },
    ),
  );
  display.accept(
    rawFrame(
      104,
      null,
      {
        type: "CUSTOM",
        name: "a13n.harness.tool_progress",
        subagentRunId: "child",
        value: {
          event: { payload: { tool_call_id: "call", progress: 3, total: 4 } },
        },
      },
      null,
    ),
  );
  expect(display.blocks.get("tool")).toMatchObject({ stopped: true });
  expect(display.blocks.get("tool")?.progress).toBeUndefined();
  expect(display.gap).toBe(false);
});

it("folds a13n.acp.compaction states into context activity and tri-state clears acpContext on completion", () => {
  const display = new FocusDisplay();
  display.accept(snapshot(0));
  display.accept(focusFrame({ kind: "ready", resume_cursor: "ready" }));
  let seq = 100;
  let disp = 0;
  const emit = (name: string, value: Record<string, unknown>, itemId: string) =>
    display.accept(
      rawFrame(
        ++seq,
        ++disp,
        { type: "CUSTOM", name, value },
        {
          changes: [
            creation(`${itemId}-${disp}`, disp, { name, value }, "observation"),
          ],
        },
      ),
    );

  emit("a13n.acp.usage", { used: 800, size: 1000 }, "usage");
  expect(display.acpContext).toEqual({ used: 800, size: 1000 });

  emit(
    "a13n.acp.compaction",
    { compactionId: "c1", status: "in_progress", summary: "Working..." },
    "cmp-c1",
  );
  expect(display.acpContext).toEqual({ used: 800, size: 1000 });
  expect(display.blocks.get("context:c1")).toMatchObject({
    kind: "activity",
    context: "compaction",
    contextState: "in-progress",
    result: "Working...",
  });

  emit(
    "a13n.acp.compaction",
    { compactionId: "c1", status: "completed", summary: "Final summary." },
    "cmp-c1",
  );
  emit("a13n.acp.usage", { cleared: true }, "usage");
  expect(display.acpContext).toBeNull();
  expect(display.blocks.get("context:c1")).toMatchObject({
    contextState: "completed",
    result: "Final summary.",
  });

  emit("a13n.acp.usage", { used: 120, size: 1000 }, "usage");
  expect(display.acpContext).toEqual({ used: 120, size: 1000 });

  emit(
    "a13n.acp.compaction",
    { compactionId: "c2", status: "failed", error: "provider_error" },
    "cmp-c2",
  );
  expect(display.acpContext).toEqual({ used: 120, size: 1000 });
  expect(display.blocks.get("context:c2")).toMatchObject({
    contextState: "failed",
    contextDiagnostics: ["provider_error"],
    result: "",
  });

  emit(
    "a13n.acp.compaction",
    { compactionId: "c3", status: "cancelled" },
    "cmp-c3",
  );
  expect(display.acpContext).toEqual({ used: 120, size: 1000 });
  expect(display.blocks.get("context:c3")).toMatchObject({
    contextState: "cancelled",
    result: "",
  });
});

it("preserves post-compaction acpContext across compact display snapshot replay", () => {
  const replayed = new FocusDisplay();
  replayed.accept(snapshot(0));
  replayed.accept(focusFrame({ kind: "ready", resume_cursor: "ready" }));
  replayed.accept(
    compactFrame(101, [
      compactItem(
        "usage-slot",
        1,
        { name: "a13n.acp.usage", value: { used: 150, size: 1000 } },
        "observation",
      ),
      compactItem(
        "compaction-slot",
        2,
        {
          name: "a13n.acp.compaction",
          value: {
            compactionId: "c1",
            status: "completed",
            summary: "Compacted.",
          },
        },
        "observation",
      ),
    ]),
  );
  expect(replayed.acpContext).toEqual({ used: 150, size: 1000 });
  expect(replayed.blocks.get("context:c1")).toMatchObject({
    context: "compaction",
    contextState: "completed",
    result: "Compacted.",
  });

  const cleared = new FocusDisplay();
  cleared.accept(snapshot(0));
  cleared.accept(focusFrame({ kind: "ready", resume_cursor: "ready" }));
  cleared.accept(
    compactFrame(101, [
      compactItem(
        "usage-slot",
        1,
        { name: "a13n.acp.usage", value: { cleared: true } },
        "observation",
      ),
      compactItem(
        "compaction-slot",
        2,
        {
          name: "a13n.acp.compaction",
          value: { compactionId: "c1", status: "completed" },
        },
        "observation",
      ),
    ]),
  );
  expect(cleared.acpContext).toBeNull();
});

it("marks completed empty-string, truncated, and terminal tool display items as finished rather than running", () => {
  const display = new FocusDisplay();
  display.accept(snapshot(0));
  display.accept(focusFrame({ kind: "ready", resume_cursor: "ready" }));
  let position = 0;
  const send = (
    id: string,
    payload: Record<string, unknown>,
    state:
      "in_progress" | "completed" | "failed" | "interrupted" = "in_progress",
  ) => {
    position++;
    display.accept(toolFrame(100 + position, position, payload, id, state));
  };
  const tool = (id: string) => {
    const block = display.blocks.get(id)!;
    return {
      ...block,
      name: block.name!,
      input: block.text,
      inputComplete: block.done,
      live: true,
    };
  };

  // ACP edit/silent command returning an empty string result.
  send("acp-edit", {
    type: "TOOL_CALL_START",
    toolCallId: "acp-edit",
    toolCallName: "edit_file",
  });
  send("acp-edit", {
    type: "TOOL_CALL_ARGS",
    toolCallId: "acp-edit",
    delta: JSON.stringify({
      Path: "/workspace/checkout.ts",
      Target: "old",
      Replacement: "new",
    }),
  });
  send("acp-edit", {
    type: "CUSTOM",
    name: "a13n.acp.tool",
    value: {
      toolCallId: "acp-edit",
      title: "Edit checkout.ts",
      kind: "edit",
      status: "completed",
      content: [
        {
          type: "diff",
          path: "/workspace/checkout.ts",
          oldText: "old",
          newText: "new",
        },
      ],
    },
  });
  send("acp-edit", { type: "TOOL_CALL_END", toolCallId: "acp-edit" });
  send(
    "acp-edit",
    { type: "TOOL_CALL_RESULT", toolCallId: "acp-edit", content: "" },
    "completed",
  );

  expect(display.blocks.get("acp-edit")?.result).toBe("");
  expect(describeTool(tool("acp-edit"))).toMatchObject({
    phase: "Result received",
    running: false,
  });
  expect(activitySummary([tool("acp-edit")]).running).toBe(false);

  // Compact snapshot items: empty-string result, truncated/omitted results,
  // completed without result, failed without explicit outcome, and interrupted.
  const compacted = new FocusDisplay();
  compacted.accept(snapshot(0));
  compacted.accept(focusFrame({ kind: "ready", resume_cursor: "ready" }));
  compacted.accept(
    compactFrame(101, [
      compactItem(
        "empty-str",
        1,
        {
          toolCallId: "empty-str",
          toolCallName: "run_command",
          arguments: '{"CommandLine":"true"}',
          result: "",
        },
        "tool_call",
      ),
      compactItem(
        "truncated-value",
        2,
        {
          toolCallId: "truncated-value",
          toolCallName: "shell_exec",
          arguments: '{"command":"cat huge.log"}',
          truncated: true,
        },
        "tool_call",
      ),
      compactItem(
        "truncated-parts",
        3,
        {
          toolCallId: "truncated-parts",
          toolCallName: "shell_exec",
          arguments: '{"command":"render"}',
          result_parts: [],
          truncated: true,
        },
        "tool_call",
      ),
      compactItem(
        "completed-no-result",
        4,
        {
          toolCallId: "completed-no-result",
          toolCallName: "browser_navigate",
          arguments: "{}",
          outcome: "success",
        },
        "tool_call",
      ),
      {
        ...compactItem(
          "failed-no-outcome",
          5,
          {
            toolCallId: "failed-no-outcome",
            toolCallName: "shell_exec",
            arguments: '{"command":"false"}',
          },
          "tool_call",
        ),
        state: "failed",
      },
      {
        ...compactItem(
          "interrupted-no-outcome",
          6,
          {
            toolCallId: "interrupted-no-outcome",
            toolCallName: "shell_exec",
            arguments: '{"command":"sleep 10"}',
          },
          "tool_call",
        ),
        state: "interrupted",
      },
    ]),
  );
  const compactTool = (id: string) => {
    const block = compacted.blocks.get(id)!;
    return {
      ...block,
      name: block.name!,
      input: block.text,
      inputComplete: block.done,
      live: true,
    };
  };

  expect(compacted.blocks.get("empty-str")?.result).toBe("");
  expect(describeTool(compactTool("empty-str"))).toMatchObject({
    phase: "Result received",
    running: false,
  });
  expect(compacted.blocks.get("truncated-value")?.resultOmitted).toBe(true);
  expect(describeTool(compactTool("truncated-value"))).toMatchObject({
    phase: "Result received",
    running: false,
  });
  expect(compacted.blocks.get("truncated-parts")?.resultOmitted).toBe(true);
  expect(compacted.blocks.get("truncated-parts")?.resultParts).toBeUndefined();
  expect(describeTool(compactTool("truncated-parts"))).toMatchObject({
    phase: "Result received",
    running: false,
  });
  expect(describeTool(compactTool("completed-no-result"))).toMatchObject({
    phase: "No result recorded",
    running: false,
  });
  expect(describeTool(compactTool("failed-no-outcome"))).toMatchObject({
    phase: "Failed",
    failed: true,
    running: false,
  });
  expect(describeTool(compactTool("interrupted-no-outcome"))).toMatchObject({
    phase: "Interrupted",
    running: false,
  });
});

it("keeps a matching warm focus snapshot without HTTP reconciliation", () => {
  const display = new FocusDisplay();
  display.accept(snapshot());
  display.cursor = undefined;
  const { socket, transport } = connectedTransport();
  const invalidate = vi.fn();
  const merged = vi.fn();
  const close = watchThread(
    transport,
    "thread-one",
    display,
    vi.fn(),
    vi.fn(),
    invalidate,
    merged,
  );
  try {
    socket().open();
    socket().frame(snapshot());
    expect(merged).toHaveBeenCalledTimes(1);
    expect(invalidate).not.toHaveBeenCalled();
    const next = snapshot();
    if (next.kind !== "snapshot") throw new Error("Expected fixture snapshot");
    next.snapshot.thread = {
      ...next.snapshot.thread,
      continuation_id: "b".repeat(64),
    };
    socket().frame(next);
    expect(invalidate).toHaveBeenCalledExactlyOnceWith("reconcile");
  } finally {
    close();
    transport.close();
  }
});

it("folds scoped ACP citations, tool refinements, plans and peer cost without collisions", () => {
  const display = new FocusDisplay();
  display.accept(snapshot(15));
  const child = { subagentRunId: "child", acpSessionId: "child" };
  const source = {
    kind: "web",
    url: "https://example.com/reference",
    title: "Reference",
  };
  const custom = (name: string, value: unknown, scope = {}) => ({
    type: "CUSTOM",
    name,
    value,
    ...scope,
  });
  const citation = (message_id: string, citations: unknown[], scope = {}) =>
    custom(
      "a13n.text_citations",
      { event: { message_id, citations, replace: true } },
      scope,
    );
  const payloads = [
    { type: "TEXT_MESSAGE_START", messageId: "child:reply" },
    {
      type: "TEXT_MESSAGE_CONTENT",
      messageId: "child:reply",
      delta: "Root reply",
    },
    citation("child:reply", [{ sources: [source] }]),
    { type: "TEXT_MESSAGE_START", messageId: "reply", ...child },
    {
      type: "TEXT_MESSAGE_CONTENT",
      messageId: "reply",
      delta: "Child reply",
      ...child,
    },
    citation("reply", [{ sources: [source] }], child),
    citation("reply", [], child),
    { type: "TOOL_CALL_START", toolCallId: "child:call", toolCallName: "root" },
    {
      type: "TOOL_CALL_START",
      toolCallId: "call",
      toolCallName: "child",
      ...child,
    },
    custom(
      "a13n.acp.tool",
      { toolCallId: "call", name: "revised", rawInput: { path: "/demo" } },
      child,
    ),
    custom("a13n.acp.plan", { planId: "p", type: "markdown", content: "Old" }),
    custom("a13n.acp.plan", {
      planId: "p",
      type: "markdown",
      content: "Updated",
    }),
    custom(
      "a13n.acp.plan",
      { planId: "p", type: "markdown", content: "Child plan" },
      child,
    ),
    custom("a13n.acp.plan", { planId: "p", type: "removed" }),
    custom("a13n.acp.usage", {
      used: 60,
      size: 100,
      cost: { amount: 3, currency: "credits" },
    }),
    custom("a13n.acp.usage", { cleared: true }),
  ];
  display.accept(
    focusFrame({
      kind: "root_stream",
      run_id: "run-one",
      events: payloads.map((payload, index) => ({
        index,
        event_type: payload.type,
        payload,
        payload_omitted: false,
      })),
    }),
  );
  const blocks = [...display.blocks.values()];
  expect(
    blocks
      .filter((block) => block.kind === "tool")
      .map((block) => [block.name, block.text]),
  ).toEqual([
    ["root", ""],
    ["revised", '{"path":"/demo"}'],
  ]);
  expect(
    blocks.find((block) => block.text === "Root reply")?.citations?.[0]
      .sources[0],
  ).toMatchObject(source);
  expect(
    blocks.find((block) => block.text === "Child reply")?.citations ?? [],
  ).toHaveLength(0);
  expect(blocks.filter((block) => block.kind === "activity")).toMatchObject([
    { acpSessionId: "child", value: { content: "Child plan" } },
  ]);
  expect(display.acpContext).toBeNull();
  expect(display.acpCost).toEqual({ amount: 3, currency: "credits" });
});
