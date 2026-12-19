import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { QueryClient, type InfiniteData } from "@tanstack/react-query";
import { createTransport, type Schema } from "../transport/client";
import { applyActivityUpdates, refreshActivity } from "./activity-updates";

type Row = Schema<"ThreadActivityView">;
type Page = Schema<"ThreadActivityPage"> & { observedAt: number };
const key = (project: string, query = "") => [
  "threads",
  query,
  project,
  false,
  "all",
  5,
  false,
  true,
  true,
];
const row = (id: string, project = "one"): Row =>
  ({
    thread: {
      thread_id: id,
      title: id,
      configuration: { project_id: project },
      root_activity: { state: "inactive" },
      archived: false,
      touched_at: "2026-09-17T00:00:00Z",
    },
  }) as Row;
const page = (rows: Row[]): InfiniteData<Page> => ({
  pages: [{ rows, active_rows: [], total: rows.length, observedAt: 0 }],
  pageParams: [undefined],
});
beforeEach(() => {
  vi.stubGlobal("window", { location: { origin: "http://localhost:3000" } });
});
afterEach(() => {
  vi.useRealTimers();
  vi.unstubAllGlobals();
});

it("patches only dirty loaded rows without invalidating content-only pages or other projects", () => {
  const client = new QueryClient();
  client.setQueryData(key("one"), page([row("changed"), row("stable")]));
  client.setQueryData(key("two"), page([row("other", "two")]));
  const before = client.getQueryData(key("two"));
  const changed = {
    ...row("changed"),
    latest_activity: { kind: "assistant", text: "Updated" },
  } as Row;
  applyActivityUpdates(client, [changed], ["changed"]);
  expect(
    client.getQueryData<InfiniteData<Page>>(key("one"))?.pages[0].rows[0],
  ).toEqual({ ...changed, observedAt: expect.any(Number) });
  expect(client.getQueryState(key("one"))?.isInvalidated).toBe(false);
  expect(client.getQueryData(key("two"))).toBe(before);
  client.clear();
});

it("reconciles old and new project membership, search and active partition without refreshing unrelated lists", async () => {
  vi.useFakeTimers();
  const client = new QueryClient();
  client.setQueryData(key("one"), page([row("moving")]));
  client.setQueryData(key("two"), page([]));
  client.setQueryData(key("three"), page([]));
  client.setQueryData(key("two", "needle"), page([]));
  applyActivityUpdates(client, [row("moving", "two")], ["moving"]);
  await vi.advanceTimersByTimeAsync(200);
  expect(client.getQueryState(key("one"))?.isInvalidated).toBe(true);
  expect(client.getQueryState(key("two"))?.isInvalidated).toBe(true);
  expect(client.getQueryState(key("two", "needle"))?.isInvalidated).toBe(true);
  expect(client.getQueryState(key("three"))?.isInvalidated).toBe(false);
  client.clear();
});

it("coalesces dirty IDs into one lookup and preserves hints arriving during a lookup", async () => {
  vi.useFakeTimers();
  const client = new QueryClient();
  client.setQueryData(key("one"), page([row("a"), row("b")]));
  let release!: () => void;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  const reads: string[][] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const { thread_ids } = await request.json();
      reads.push(thread_ids);
      if (reads.length === 1) await gate;
      return Response.json(thread_ids.map((id: string) => row(id)));
    }),
  );
  const transport = createTransport("", vi.fn());
  refreshActivity(client, transport, "a");
  refreshActivity(client, transport, "a");
  await vi.advanceTimersByTimeAsync(100);
  refreshActivity(client, transport, "b");
  release();
  await vi.advanceTimersByTimeAsync(0);
  expect(reads).toEqual([["a"], ["b"]]);
  client.clear();
  transport.close();
});

it("reconciles empty destination lists after a failed lookup without waiting for another hint", async () => {
  vi.useFakeTimers();
  const client = new QueryClient();
  client.setQueryData(key(""), page([]));
  client.setQueryData(key("destination"), page([]));
  const fetcher = vi.fn(async () => {
    throw new TypeError("Transient lookup failure");
  });
  vi.stubGlobal("fetch", fetcher);
  const transport = createTransport("", vi.fn());
  refreshActivity(client, transport, "new-thread");
  await vi.advanceTimersByTimeAsync(400);
  expect(fetcher).toHaveBeenCalledTimes(1);
  expect(client.getQueryState(key(""))?.isInvalidated).toBe(true);
  expect(client.getQueryState(key("destination"))?.isInvalidated).toBe(true);
  client.clear();
  transport.close();
});

it("reconciles an initial list read that finishes after its activity hint", async () => {
  vi.useFakeTimers();
  const client = new QueryClient();
  let release!: (value: InfiniteData<Page>) => void;
  const pending = client.fetchQuery({
    queryKey: key("one"),
    queryFn: () =>
      new Promise<InfiniteData<Page>>((resolve) => {
        release = resolve;
      }),
  });
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => Response.json([row("new")])),
  );
  const transport = createTransport("", vi.fn());
  try {
    refreshActivity(client, transport, "new");
    await vi.advanceTimersByTimeAsync(300);
    expect(fetch).toHaveBeenCalledOnce();
    expect(client.getQueryData(key("one"))).toBeUndefined();
    release(page([]));
    await pending;
    await vi.advanceTimersByTimeAsync(0);
    expect(client.getQueryState(key("one"))?.isInvalidated).toBe(true);
  } finally {
    release(page([]));
    await pending;
    client.clear();
    transport.close();
  }
});

it("removes a starred supplement row after a remote delete and reconciles membership", async () => {
  vi.useFakeTimers();
  const client = new QueryClient();
  const starred = row("starred");
  starred.thread.starred = true;
  const data = page([row("ordinary")]);
  data.pages[0].starred_rows = [starred];
  client.setQueryData(key("one"), data);
  client.setQueryData(key("two"), page([]));
  const next = row("starred", "one");
  next.thread.starred = true;
  next.thread.archived = false;
  applyActivityUpdates(client, [], ["starred"]);
  expect(
    client.getQueryData<InfiniteData<Page>>(key("one"))?.pages[0].starred_rows,
  ).toEqual([]);
  await vi.advanceTimersByTimeAsync(200);
  expect(client.getQueryState(key("one"))?.isInvalidated).toBe(true);
  expect(client.getQueryState(key("two"))?.isInvalidated).toBe(false);
  client.clear();
});

it("reconciles the ordinary quota when starred changes from false", async () => {
  vi.useFakeTimers();
  const client = new QueryClient();
  const old = row("changed");
  old.thread.starred = false;
  const data = page([old]);
  data.pages[0].starred_rows = [];
  client.setQueryData(key("one"), data);
  client.setQueryData(key("two"), page([]));
  const next = row("changed");
  next.thread.starred = true;
  applyActivityUpdates(client, [next], ["changed"]);
  const updated = client.getQueryData<InfiniteData<Page>>(key("one"))?.pages[0];
  expect(updated?.rows).toEqual([{ ...next, observedAt: Date.now() }]);
  await vi.advanceTimersByTimeAsync(200);
  expect(client.getQueryState(key("one"))?.isInvalidated).toBe(true);
  expect(client.getQueryState(key("two"))?.isInvalidated).toBe(false);
  client.clear();
});

it("reconciles pinned and unpinned queries when a remote pin state changes", async () => {
  vi.useFakeTimers();
  const client = new QueryClient();
  const pinnedKey = [
    "threads",
    "",
    undefined,
    false,
    "all",
    100,
    false,
    false,
    false,
    undefined,
    false,
    true,
  ];
  const unpinnedKey = [
    "threads",
    "",
    "one",
    false,
    "all",
    5,
    false,
    true,
    true,
    undefined,
    false,
    false,
  ];
  const original = row("target");
  original.thread.pinned = false;
  client.setQueryData(pinnedKey, page([]));
  client.setQueryData(unpinnedKey, page([original]));
  const pinned = row("target");
  pinned.thread.pinned = true;
  pinned.thread.pinned_at = "2026-12-02T00:00:00Z";
  applyActivityUpdates(client, [pinned], ["target"]);
  expect(
    client.getQueryData<InfiniteData<Page>>(unpinnedKey)?.pages[0].rows,
  ).toEqual([]);
  await vi.advanceTimersByTimeAsync(200);
  expect(client.getQueryState(pinnedKey)?.isInvalidated).toBe(true);
  expect(client.getQueryState(unpinnedKey)?.isInvalidated).toBe(true);
  client.clear();
});

it.each([false, true])(
  "reconciles Project active partitions when only a Coordinator's workers change (owner archived=%s)",
  async (archived) => {
    vi.useFakeTimers();
    const client = new QueryClient();
    const rootsKey = (project: string, status = false) => [
      ...key(project),
      undefined,
      true,
      false,
      true,
      status,
    ];
    const project = rootsKey("one");
    const other = rootsKey("two");
    const status = rootsKey("one", true);
    const owner: Row = {
      ...row("owner"),
      thread: { ...row("owner").thread, role: "coordinator", archived },
      active_worker_count: 0,
    };
    const initial = page(archived ? [] : [owner]);
    client.setQueryData(project, initial);
    client.setQueryData(status, initial);
    client.setQueryData(other, page([]));

    const active = { ...owner, active_worker_count: 1 };
    applyActivityUpdates(client, [active], ["owner"]);
    await vi.advanceTimersByTimeAsync(200);
    expect(client.getQueryState(project)?.isInvalidated).toBe(true);
    expect(client.getQueryState(other)?.isInvalidated).toBe(false);
    expect(client.getQueryState(status)?.isInvalidated).toBe(!archived);

    client.setQueryData(project, {
      ...initial,
      pages: [{ ...initial.pages[0], rows: [], active_rows: [active] }],
    });
    applyActivityUpdates(client, [owner], ["owner"]);
    await vi.advanceTimersByTimeAsync(200);
    expect(client.getQueryState(project)?.isInvalidated).toBe(true);
    expect(
      client.getQueryData<InfiniteData<Page>>(project)?.pages[0].active_rows,
    ).toEqual(archived ? [] : [{ ...owner, observedAt: expect.any(Number) }]);
    client.clear();
  },
);

it("reconciles the pinned query when a worker owned by a pinned Coordinator starts running", async () => {
  vi.useFakeTimers();
  const client = new QueryClient();
  const pinnedKey = [
    "threads",
    "",
    undefined,
    false,
    "all",
    100,
    false,
    true,
    false,
    undefined,
    false,
    true,
  ];
  const coordinatorRow: Row = {
    thread: {
      ...row("coord-1").thread,
      role: "coordinator",
      pinned: true,
      pinned_at: "2026-12-02T00:00:00Z",
    },
  } as Row;
  client.setQueryData(pinnedKey, page([coordinatorRow]));
  const runningWorker: Row = {
    thread: {
      ...row("worker-1").thread,
      role: "worker",
      coordinator_thread_id: "coord-1",
      root_activity: { state: "running", run_id: "run-1" },
    },
  } as Row;
  applyActivityUpdates(client, [runningWorker], ["worker-1"]);
  await vi.advanceTimersByTimeAsync(200);
  expect(client.getQueryState(pinnedKey)?.isInvalidated).toBe(true);
  client.clear();
});

it("bounds observation bursts and retries while letting explicit actions run immediately", async () => {
  vi.useFakeTimers();
  vi.spyOn(Math, "random").mockReturnValue(1);
  const client = new QueryClient();
  client.setQueryData(key("one"), page([row("a"), row("b")]));
  const transport = createTransport("", vi.fn());
  const reads: string[][] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const { thread_ids } = await request.json();
      reads.push(thread_ids);
      if (reads.length === 2) return new Response(null, { status: 503 });
      return Response.json(thread_ids.map((id: string) => row(id)));
    }),
  );
  try {
    const observe = () =>
      refreshActivity(client, transport, "a", null, "observation");
    observe();
    await vi.advanceTimersByTimeAsync(20);
    expect(reads).toEqual([["a"]]);
    for (let n = 0; n < 100; n++) observe();
    await vi.advanceTimersByTimeAsync(480);
    expect(reads).toHaveLength(1);
    await vi.advanceTimersByTimeAsync(25);
    expect(reads).toEqual([["a"], ["a"]]);
    for (let n = 0; n < 100; n++) observe();
    await vi.advanceTimersByTimeAsync(750);
    expect(reads).toHaveLength(2);
    refreshActivity(client, transport, "b");
    await vi.advanceTimersByTimeAsync(1);
    expect(reads).toEqual([["a"], ["a"], ["b", "a"]]);
  } finally {
    transport.close();
    client.clear();
    vi.restoreAllMocks();
  }
});

it("drops dirty ids when the same cache moves to a different transport", async () => {
  vi.useFakeTimers();
  const client = new QueryClient();
  client.setQueryData(key("one"), page([row("new")]));
  const previous = createTransport("old-key", vi.fn());
  const replacement = createTransport("new-key", vi.fn());
  const requests: string[][] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const { thread_ids } = await request.json();
      requests.push(thread_ids);
      return Response.json(thread_ids.map((id: string) => row(id)));
    }),
  );
  try {
    refreshActivity(client, previous, "old", null, "observation");
    refreshActivity(client, replacement, "new", null, "observation");
    await vi.advanceTimersByTimeAsync(1000);
    expect(requests).toEqual([["new"]]);
  } finally {
    previous.close();
    replacement.close();
    client.clear();
  }
});

it("looks up a worker's owner without reloading unrelated pending lists", async () => {
  vi.useFakeTimers();
  const client = new QueryClient();
  const pendingRoots = [...key("one"), undefined, true, false, true, true];
  client.setQueryData(pendingRoots, page([row("visible")]));
  const transport = createTransport("", vi.fn());
  const requests: string[][] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      expect(request.method).toBe("POST");
      const { thread_ids } = await request.json();
      requests.push(thread_ids);
      const worker = row("worker", "two");
      return Response.json(
        thread_ids.includes("worker")
          ? [
              {
                ...worker,
                thread: {
                  ...worker.thread,
                  role: "worker",
                  coordinator_thread_id: "owner",
                },
              },
            ]
          : [row("owner", "two")],
      );
    }),
  );
  try {
    refreshActivity(client, transport, "worker", null, "observation");
    await vi.advanceTimersByTimeAsync(1000);
    expect(requests).toEqual([["worker"], ["owner"]]);
    expect(client.getQueryState(pendingRoots)?.isInvalidated).toBe(false);
  } finally {
    transport.close();
    client.clear();
  }
});

it("keeps newer data from a completed list fetch and requeues only the overlapping row", async () => {
  vi.useFakeTimers();
  const client = new QueryClient();
  const list = key("one");
  const version = (title: string): Row => ({
    ...row("dirty"),
    thread: { ...row("dirty").thread, title },
  });
  client.setQueryData(list, page([version("v0"), row("other")]));
  let release!: () => void;
  const gate = new Promise<void>((resolve) => {
    release = resolve;
  });
  const reads: string[][] = [];
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const { thread_ids } = await request.json();
      reads.push(thread_ids);
      if (reads.length === 1) {
        await gate;
        return Response.json([version("v1"), row("unrelated", "two")]);
      }
      return Response.json([version("v3")]);
    }),
  );
  const transport = createTransport("", vi.fn());
  const title = () =>
    client.getQueryData<InfiniteData<Page>>(list)?.pages[0].rows[0].thread
      .title;
  try {
    refreshActivity(client, transport, "dirty");
    refreshActivity(client, transport, "unrelated");
    await vi.advanceTimersByTimeAsync(16);
    expect(reads).toEqual([["dirty", "unrelated"]]);
    await client.fetchQuery({
      queryKey: list,
      queryFn: async () => page([version("v2"), row("other")]),
    });
    expect(client.getQueryState(list)?.fetchStatus).toBe("idle");
    release();
    await vi.advanceTimersByTimeAsync(0);
    expect(title()).toBe("v2");
    await vi.advanceTimersByTimeAsync(1000);
    expect(reads).toEqual([["dirty", "unrelated"], ["dirty"]]);
    expect(title()).toBe("v3");
    expect(client.getQueryState(list)?.isInvalidated).toBe(false);
  } finally {
    transport.close();
    client.clear();
  }
});
