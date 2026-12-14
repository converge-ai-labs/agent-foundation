import { mockPage } from "../../tests/page-events";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { createTransport, NetworkError } from "./client";
import { FakeWebSocket, mockWebSocket } from "../../tests/fake-websocket";

beforeEach(() => {
  vi.stubGlobal("window", { location: { origin: "http://localhost:3000" } });
});
afterEach(() => {
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

it("multiplexes roots and summary, resumes independently, and rejects frames from replaced channels", async () => {
  vi.useFakeTimers();
  const socket = mockWebSocket();
  const transport = createTransport("test-only-key", vi.fn());
  const summary = vi.fn(),
    focus = vi.fn();
  let cursor = "root-before";
  const a = transport.realtime.subscribe({
    stream: "summary",
    cursor: () => "summary-before",
    receive: summary,
    state: vi.fn(),
  });
  const b = transport.realtime.subscribe({
    stream: "focus",
    root: "one",
    cursor: () => cursor,
    receive: focus,
    state: vi.fn(),
  });
  expect(FakeWebSocket.instances).toHaveLength(1);
  socket().open();
  expect(socket().url.toString()).not.toContain("test-only-key");
  expect(socket().sent[0]).toEqual({ api_key: "test-only-key" });
  const ids = socket()
    .sent.slice(1)
    .map((item) => item.channel);
  socket().frame({ kind: "open" }, ids[0]);
  socket().frame({ kind: "event" }, ids[1]);
  expect(summary).toHaveBeenCalledOnce();
  expect(focus).toHaveBeenCalledOnce();
  cursor = "root-after";
  b.restart();
  socket().frame({ kind: "obsolete" }, ids[1]);
  expect(focus).toHaveBeenCalledOnce();
  expect(FakeWebSocket.instances).toHaveLength(1);
  socket().close();
  await vi.advanceTimersByTimeAsync(1000);
  socket().open();
  expect(
    socket()
      .sent.slice(1)
      .map((item) => item.after),
  ).toEqual(["summary-before", "root-after"]);
  socket().message({ version: 1, kind: "ping" });
  expect(socket().sent.at(-1)?.kind).toBe("pong");
  a();
  expect(socket().readyState).toBe(1);
  b();
  expect(socket().readyState).toBe(3);
  transport.close();
});

it("terminates the entire access lifetime on rejected authentication after a short tab switch", async () => {
  const page = mockPage();
  const socket = mockWebSocket();
  const rejected = vi.fn();
  const transport = createTransport("invalid", rejected);
  transport.realtime.subscribe({
    stream: "summary",
    cursor: () => undefined,
    receive: vi.fn(),
    state: vi.fn(),
  });
  const current = socket();
  current.open();
  page.hide();
  page.show();
  expect(socket()).toBe(current);
  expect(current.readyState).toBe(1);
  current.close(4401);
  expect(rejected).toHaveBeenCalledOnce();
  await expect(transport.fetch("/api/status")).rejects.toMatchObject({
    name: "AbortError",
  });
  transport.close();
});

it.each([undefined, "share-one"])(
  "preserves secure realtime URLs for owner and guest (%s)",
  (shareId) => {
    vi.stubGlobal("window", { location: { origin: "https://example.test" } });
    const socket = mockWebSocket();
    const transport = createTransport("test-key", vi.fn(), shareId);
    transport.realtime.subscribe({
      stream: "focus",
      root: "thread-one",
      cursor: () => undefined,
      receive: vi.fn(),
      state: vi.fn(),
    });
    expect(String(socket().url)).toBe(
      shareId
        ? "wss://example.test/api/shared/share-one/realtime/connect"
        : "wss://example.test/api/realtime/connect",
    );
    transport.close();
  },
);

it("unsubscribes focus immediately in a background tab without losing its cursor", () => {
  const page = mockPage();
  const current = mockWebSocket();
  const rejected = vi.fn();
  const transport = createTransport("test", rejected);
  const receive = vi.fn();
  const focus = transport.realtime.subscribe({
    stream: "focus",
    root: "one",
    cursor: () => "retained",
    receive,
    state: vi.fn(),
  });
  transport.realtime.subscribe({
    stream: "summary",
    cursor: () => undefined,
    receive: vi.fn(),
    state: vi.fn(),
  });
  try {
    current().open();
    const old = current().sent[1].channel;
    page.hide();
    expect(current().readyState).toBe(1);
    expect(current().sent.at(-1)).toMatchObject({
      kind: "unsubscribe",
      channel: old,
    });
    current().frame({ kind: "event" }, old);
    expect(receive).not.toHaveBeenCalled();
    page.show();
    page.pageshow();
    expect(current().sent.at(-1)).toMatchObject({
      kind: "subscribe",
      stream: "focus",
      after: "retained",
    });
    expect(current().sent.at(-1)?.channel).not.toBe(old);
    expect(
      current().sent.filter(({ stream }) => stream === "focus"),
    ).toHaveLength(2);
  } finally {
    focus();
    transport.close();
  }
});

it("parks reversible sockets, ignores stale authentication callbacks, and reconnects once online", async () => {
  vi.useFakeTimers();
  const page = mockPage(true);
  const current = mockWebSocket();
  const rejected = vi.fn();
  const transport = createTransport("test", rejected);
  transport.realtime.subscribe({
    stream: "summary",
    cursor: () => "retained",
    receive: vi.fn(),
    state: vi.fn(),
  });
  try {
    const old = current();
    old.open();
    transport.realtime.suspend();
    expect(old.readyState).toBe(3);
    old.onclose?.({ code: 4401 });
    expect(rejected).not.toHaveBeenCalled();
    transport.realtime.resume();
    expect(FakeWebSocket.instances).toHaveLength(2);
    current().open();
    expect(current().sent.at(-1)?.after).toBe("retained");
    current().close(1006);
    page.hide();
    page.network(false);
    await vi.advanceTimersByTimeAsync(30000);
    page.show();
    page.pageshow();
    expect(FakeWebSocket.instances).toHaveLength(2);
    page.network(true);
    page.network(true);
    expect(FakeWebSocket.instances).toHaveLength(3);
  } finally {
    transport.close();
  }
});

it("manual retry replaces a hung connecting socket and resumed delivery wakes verification", async () => {
  vi.useFakeTimers();
  const socket = mockWebSocket();
  const transport = createTransport("test-key", vi.fn());
  const probe = vi.fn(async () => () => {});
  const stop = transport.connectivity.start(probe, vi.fn());
  transport.realtime.subscribe({
    stream: "summary",
    cursor: () => "current",
    receive: vi.fn(),
    state: vi.fn(),
  });
  await vi.advanceTimersByTimeAsync(0);
  const stale = socket();
  transport.connectivity.retryNow();
  expect(stale.readyState).toBe(WebSocket.CLOSED);
  expect(socket()).not.toBe(stale);
  await vi.advanceTimersByTimeAsync(0);
  expect(transport.connectivity.getSnapshot().phase).toBe("reachable");
  probe
    .mockRejectedValueOnce(new NetworkError(null))
    .mockRejectedValueOnce(new NetworkError(null));
  await vi.advanceTimersByTimeAsync(10000);
  expect(transport.connectivity.getSnapshot().phase).toBe("unreachable");
  await vi.advanceTimersByTimeAsync(1000);
  socket().open();
  socket().frame({ kind: "open", resumed: true, resume_cursor: "current" });
  await vi.advanceTimersByTimeAsync(0);
  expect(transport.connectivity.getSnapshot()).toMatchObject({
    phase: "reachable",
    recoveryEpoch: 1,
  });
  stop();
  transport.close();
});

it("delivers schedule invalidation and retained Run origin on the existing summary stream", () => {
  const socket = mockWebSocket();
  const transport = createTransport("test-key", vi.fn());
  const receive = vi.fn();
  transport.realtime.subscribe({
    stream: "summary",
    cursor: () => undefined,
    state: vi.fn(),
    receive,
  });
  socket().open();
  const channel = socket().sent[1].channel;
  const origin = {
    schedule_id: "sch_review",
    occurrence_id: "occ_review",
    name_snapshot: "Review",
  };
  const schedule = {
    kind: "schedule",
    epoch: "epoch",
    sequence: 4,
    schedule_id: origin.schedule_id,
    occurrence_id: origin.occurrence_id,
  };
  const notice = {
    kind: "root_operation",
    epoch: "epoch",
    sequence: 5,
    notice: {
      receipt_id: "root_1",
      status: "completed",
      brief: "Reviewed",
      schedule_origin: origin,
    },
  };
  socket().frame(schedule, channel);
  socket().frame(notice, channel);
  expect(receive).toHaveBeenNthCalledWith(1, schedule);
  expect(receive).toHaveBeenNthCalledWith(2, notice);
  transport.close();
});
