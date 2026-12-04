import { afterEach, expect, it, vi } from "vitest";
import { QueryClient, QueryObserver } from "@tanstack/react-query";
import { refreshThread, scheduleRefresh } from "./refresh";
import { focusRefresh, type FocusFrame } from "./stream";

afterEach(() => vi.useRealTimers());
const event = (event_type: string, payload = {}) =>
  ({ kind: "event", event: { event_type, payload } }) as FocusFrame;
it("does not refresh HTTP queries for presentation events, and routes usage and checkpoints narrowly", () => {
  for (const type of [
    "TEXT_MESSAGE_START",
    "TEXT_MESSAGE_CONTENT",
    "TEXT_MESSAGE_END",
    "TOOL_CALL_START",
    "TOOL_CALL_ARGS",
    "TOOL_CALL_END",
    "TOOL_CALL_RESULT",
    "REASONING_MESSAGE_CONTENT",
  ])
    expect(focusRefresh(event(type))).toBeUndefined();
  expect(
    focusRefresh(event("CUSTOM", { name: "a13n.task.changed", value: {} })),
  ).toBeUndefined();
  expect(
    focusRefresh(
      event("CUSTOM", {
        value: { event: { payload: { type: "usage_report" } } },
      }),
    ),
  ).toBe("usage");
  expect(
    focusRefresh(event("CUSTOM", { name: "a13n.harness_ui.checkpoint" })),
  ).toBe("checkpoint");
  expect(
    focusRefresh(event("CUSTOM", { name: "a13n.harness_ui.root_settled" })),
  ).toBe("lifecycle");
  expect(
    focusRefresh(event("CUSTOM", { name: "a13n.harness_ui.root_ready" })),
  ).toBe("lifecycle");
  expect(focusRefresh(event("RUN_FINISHED"))).toBe("lifecycle");
  expect(focusRefresh({ kind: "reset" } as FocusFrame)).toBe("reconcile");
});

it("coalesces summary and focused transitions, without refetching saved data or unrelated threads", async () => {
  vi.useFakeTimers();
  const client = new QueryClient({
    defaultOptions: { queries: { staleTime: Infinity } },
  });
  const observers: (() => void)[] = [];
  const reads = new Map<string, ReturnType<typeof vi.fn>>();
  for (const section of [
    "detail",
    "configuration",
    "operation",
    "decisions",
    "mcp-inputs",
    "usage",
    "context-usage",
    "acp-options",
    "skills",
    "history",
    "tasks",
    "children",
  ]) {
    const queryFn = vi.fn(async () => ({}));
    reads.set(section, queryFn);
    const options = { queryKey: ["thread", "one", section], queryFn };
    await client.fetchQuery(options);
    observers.push(new QueryObserver(client, options).subscribe(() => {}));
  }
  client.setQueryData(["thread", "other", "detail"], {});
  for (let i = 0; i < 50; i++) refreshThread(client, "one", "usage");
  await vi.advanceTimersByTimeAsync(200);
  expect(reads.get("usage")).toHaveBeenCalledTimes(2);
  expect(reads.get("context-usage")).toHaveBeenCalledTimes(2);
  expect(reads.get("detail")).toHaveBeenCalledTimes(1);
  expect(reads.get("configuration")).toHaveBeenCalledTimes(1);
  refreshThread(client, "one", "lifecycle");
  refreshThread(client, "one", "lifecycle");
  await vi.advanceTimersByTimeAsync(200);
  expect(reads.get("operation")).toHaveBeenCalledTimes(2);
  expect(reads.get("configuration")).toHaveBeenCalledTimes(2);
  expect(reads.get("acp-options")).toHaveBeenCalledTimes(2);
  refreshThread(client, "one", "checkpoint");
  await vi.advanceTimersByTimeAsync(200);
  expect(reads.get("configuration")).toHaveBeenCalledTimes(3);
  expect(reads.get("skills")).toHaveBeenCalledTimes(3);
  expect(reads.get("operation")).toHaveBeenCalledTimes(2);
  expect(reads.get("decisions")).toHaveBeenCalledTimes(2);
  expect(reads.get("mcp-inputs")).toHaveBeenCalledTimes(3);
  expect(reads.get("acp-options")).toHaveBeenCalledTimes(2);
  refreshThread(client, "one", "configuration");
  await vi.advanceTimersByTimeAsync(200);
  expect(reads.get("acp-options")).toHaveBeenCalledTimes(3);
  for (const section of ["history", "tasks", "children"])
    expect(reads.get(section)).toHaveBeenCalledTimes(1);
  expect(
    client.getQueryState(["thread", "other", "detail"])?.isInvalidated,
  ).toBe(false);
  observers.forEach((close) => close());
  client.clear();
});

it("does not revive a cleared authentication cache after a queued reconciliation", async () => {
  vi.useFakeTimers();
  const client = new QueryClient();
  client.setQueryData(["thread", "one", "detail"], {});
  scheduleRefresh(client, () => true);
  client.clear();
  await vi.advanceTimersByTimeAsync(200);
  expect(client.getQueryCache().getAll()).toHaveLength(0);
});

it("reconciles control truth without refetching immutable pages, including an in-flight first page", async () => {
  vi.useFakeTimers();
  const client = new QueryClient();
  client.setQueryData(["thread", "one", "detail"], {});
  client.setQueryData(["thread", "one", "history", "C0"], {});
  client.setQueryData(["thread", "one", "turn-history", "C0", "turn-one"], []);
  let resolve!: (value: object) => void;
  const pending = client.fetchQuery({
    queryKey: ["thread", "one", "inputs", "C0"],
    queryFn: () =>
      new Promise<object>((done) => {
        resolve = done;
      }),
  });
  refreshThread(client, "one", "reconcile");
  resolve({});
  await pending;
  await vi.advanceTimersByTimeAsync(200);
  expect(client.getQueryState(["thread", "one", "detail"])?.isInvalidated).toBe(
    true,
  );
  expect(
    client.getQueryState(["thread", "one", "history", "C0"])?.isInvalidated,
  ).toBe(false);
  expect(
    client.getQueryState(["thread", "one", "inputs", "C0"])?.isInvalidated,
  ).toBe(false);
  expect(
    client.getQueryState(["thread", "one", "turn-history", "C0", "turn-one"])
      ?.isInvalidated,
  ).toBe(false);
  client.clear();
});

it("dispatches lifecycle refreshes within 25ms and upgrades slower pending timers", async () => {
  vi.useFakeTimers();
  const client = new QueryClient({
    defaultOptions: { queries: { staleTime: Infinity } },
  });
  const usageFn = vi.fn(async () => ({}));
  const options = { queryKey: ["thread", "one", "usage"], queryFn: usageFn };
  await client.fetchQuery(options);
  const unsubscribe = new QueryObserver(client, options).subscribe(() => {});
  try {
    refreshThread(client, "one", "usage");
    await vi.advanceTimersByTimeAsync(10);
    expect(usageFn).toHaveBeenCalledTimes(1);

    // Lifecycle upgrades the pending 200ms usage timer to 25ms.
    refreshThread(client, "one", "lifecycle");
    await vi.advanceTimersByTimeAsync(24);
    expect(usageFn).toHaveBeenCalledTimes(1);
    await vi.advanceTimersByTimeAsync(1);
    expect(usageFn).toHaveBeenCalledTimes(2);
  } finally {
    unsubscribe();
    client.clear();
  }
});

it("routes saved child output hints to the named execution in its root lineage", async () => {
  vi.useFakeTimers();
  const client = new QueryClient();
  const nested = ["child-saved-output", "parent-child", "nested", "one"];
  const sibling = ["child-saved-output", "parent-child", "sibling", "one"];
  const outside = ["child-saved-output", "parent-other", "nested", "two"];
  for (const key of [nested, sibling, outside]) client.setQueryData(key, []);
  refreshThread(client, "one", "children", "nested");
  await vi.advanceTimersByTimeAsync(200);
  expect(client.getQueryState(nested)?.isInvalidated).toBe(true);
  expect(client.getQueryState(sibling)?.isInvalidated).toBe(false);
  expect(client.getQueryState(outside)?.isInvalidated).toBe(false);
  client.clear();
});
