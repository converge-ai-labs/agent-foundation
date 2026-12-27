import { afterEach, expect, it, vi } from "vitest";
import { QueryClient, QueryObserver } from "@tanstack/react-query";
import { refreshSubmission, refreshThread, scheduleRefresh } from "./refresh";

afterEach(() => vi.useRealTimers());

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
  expect(reads.get("acp-options")).toHaveBeenCalledTimes(1);
  refreshThread(client, "one", "checkpoint");
  await vi.advanceTimersByTimeAsync(200);
  expect(reads.get("configuration")).toHaveBeenCalledTimes(3);
  expect(reads.get("skills")).toHaveBeenCalledTimes(3);
  expect(reads.get("operation")).toHaveBeenCalledTimes(2);
  expect(reads.get("decisions")).toHaveBeenCalledTimes(2);
  expect(reads.get("mcp-inputs")).toHaveBeenCalledTimes(3);
  expect(reads.get("acp-options")).toHaveBeenCalledTimes(1);
  refreshThread(client, "one", "configuration");
  await vi.advanceTimersByTimeAsync(200);
  expect(reads.get("acp-options")).toHaveBeenCalledTimes(2);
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
  const scope = ["one", "shared-grant", 3];
  const recent = ["thread", "one", "inputs", "C0", scope, "recent"];
  const paginated = ["thread", "one", "inputs", "C0", scope, "list"];
  client.setQueryData(paginated, {
    pages: [{}, {}],
    pageParams: [undefined, "older"],
  });
  let resolve!: (value: object) => void;
  const pending = client.fetchQuery({
    queryKey: recent,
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
  expect(client.getQueryState(recent)?.isInvalidated).toBe(false);
  expect(client.getQueryState(paginated)?.isInvalidated).toBe(false);
  expect(
    client.getQueryState(["thread", "one", "turn-history", "C0", "turn-one"])
      ?.isInvalidated,
  ).toBe(false);
  client.clear();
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

it.each(["success", "conflict", "unknown"] as const)(
  "reconciles only the receipt and uncertain detail for %s submissions",
  async (kind) => {
    vi.useFakeTimers();
    const client = new QueryClient();
    const detail = ["thread", "one", "detail"];
    const receipt = ["thread", "one", "operation", "receipt-one"];
    const unrelated = [
      ["thread", "one", "operation", "receipt-two"],
      ["thread", "one", "acp-options"],
      ["thread", "one", "usage"],
      ["thread", "two", "detail"],
    ];
    try {
      for (const queryKey of [detail, receipt, ...unrelated])
        client.setQueryData(queryKey, {});
      refreshSubmission(client, {
        kind,
        threadId: "one",
        receipt: "receipt-one",
      });
      await vi.advanceTimersByTimeAsync(0);
      expect(client.getQueryState(detail)?.isInvalidated).toBe(
        kind !== "success",
      );
      expect(client.getQueryState(receipt)?.isInvalidated).toBe(true);
      for (const key of unrelated)
        expect(client.getQueryState(key)?.isInvalidated).toBe(false);
    } finally {
      client.clear();
    }
  },
);
