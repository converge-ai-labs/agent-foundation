// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { TransportContext } from "../transport/context";
import { ApiError, type Schema, type Transport } from "../transport/client";
import { seedThreadSnapshot, useHistory, useThread } from "./queries";
import { projectDisplay } from "./display-projection";
import type { ReadingAnchor } from "./reading-anchor";

afterEach(cleanup);
it("retains successful history and its identity across replacement loading and error, never across Threads", async () => {
  const page = (id: string) => ({
    continuation_id: id,
    items: [displayItem(1, id)],
    turns: [],
    earlier_cursor: "older",
  });
  let reject!: (reason: Error) => void;
  const GET = vi
    .fn()
    .mockResolvedValueOnce({ data: page("C0") })
    .mockImplementationOnce(
      () =>
        new Promise((_, fail) => {
          reject = fail;
        }),
    )
    .mockResolvedValueOnce({ data: page("C1") })
    .mockImplementation(() => new Promise(() => {}));
  const transport = { client: { GET } } as unknown as Transport;
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const wrapper = ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queryClient}>
      <TransportContext value={transport}>{children}</TransportContext>
    </QueryClientProvider>
  );
  const hook = renderHook(
    ({ thread, continuation }) => useHistory(thread, continuation, true),
    {
      initialProps: { thread: "one", continuation: "C0" },
      wrapper,
    },
  );
  await waitFor(() =>
    expect(hook.result.current.data?.pages[0].continuation_id).toBe("C0"),
  );
  hook.rerender({ thread: "one", continuation: "C1" });
  expect(hook.result.current.data?.pages[0].continuation_id).toBe("C0");
  expect(hook.result.current.hasNextPage).toBe(true);
  expect(hook.result.current.isPreviousHistory).toBe(true);
  await act(async () => reject(new Error("History temporarily unavailable")));
  await waitFor(() => expect(hook.result.current.isError).toBe(true));
  expect(hook.result.current.data?.pages[0].continuation_id).toBe("C0");
  await act(async () => {
    await hook.result.current.refetch();
  });
  await waitFor(() =>
    expect(hook.result.current.data?.pages[0].continuation_id).toBe("C1"),
  );
  hook.rerender({ thread: "two", continuation: "C1" });
  expect(hook.result.current.data).toBeUndefined();
  hook.unmount();
  queryClient.clear();
});

it("bootstraps initial detail and operation from a snapshot and fences a slower initial HTTP read", async () => {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const key = ["thread", "one", "detail"];
  let resolve!: (value: unknown) => void;
  let signal!: AbortSignal;
  const read = client
    .fetchQuery({
      queryKey: key,
      queryFn: (context) => {
        signal = context.signal;
        return new Promise((done) => {
          resolve = done;
        });
      },
    })
    .catch(() => undefined);
  const snapshot = {
    thread: {
      thread: {
        thread_id: "one",
        metadata_version: 1,
        configuration: { version: 1 },
        root_activity: { state: "running" },
      },
    },
    root_operation: {
      receipt: { receipt_id: "receipt-one" },
      status: "running",
    },
  } as Schema<"ThreadFocusSnapshot">;
  seedThreadSnapshot(client, "one", snapshot);
  expect(signal.aborted).toBe(true);
  expect(client.getQueryData(key)).toEqual(snapshot.thread);
  expect(
    client.getQueryData(["thread", "one", "operation", "receipt-one"]),
  ).toEqual(snapshot.root_operation);
  resolve({
    thread: { thread_id: "one", root_activity: { state: "inactive" } },
  });
  await read;
  expect(client.getQueryData(key)).toEqual(snapshot.thread);
  const current = {
    thread: {
      ...snapshot.thread.thread,
      metadata_version: 2,
      title: "Newer observation",
    },
  };
  client.setQueryData(key, current);
  seedThreadSnapshot(client, "one", snapshot);
  expect(client.getQueryData(key)).toEqual(current);
  seedThreadSnapshot(client, "other", snapshot);
  expect(client.getQueryData(["thread", "other", "detail"])).toBeUndefined();
  client.clear();
});

it("keeps an MCP input read in flight while a matching focus snapshot is applied", async () => {
  const client = new QueryClient();
  const key = ["thread", "one", "mcp-inputs"];
  let finish!: (items: object[]) => void;
  let signal!: AbortSignal;
  const read = client.fetchQuery({
    queryKey: key,
    queryFn: (ctx) => {
      signal = ctx.signal;
      return new Promise<object[]>((done) => {
        finish = done;
      });
    },
  });
  const snapshot: Schema<"ThreadFocusSnapshot"> = {
    epoch: "focus",
    cutover_sequence: 0,
    thread: {
      thread: {
        thread_id: "one",
        metadata_version: 1,
        created_at: "2026-01-01T00:00:00Z",
        updated_at: "2026-01-01T00:00:00Z",
        archived: false,
        continuation_state: "initial",
        root_activity: { state: "inactive" },
        configuration: {
          version: 1,
          agent_source: { kind: "agent", id: "agent-one" },
          environment_profile_id: "local",
        },
      },
    },
    mcp_inputs: [],
  };
  seedThreadSnapshot(client, "one", snapshot);
  expect(signal.aborted).toBe(false);
  const pending = [{ request_id: "input-one" }];
  finish(pending);
  await read;
  expect(client.getQueryData(key)).toEqual(pending);
  client.clear();
});

it("adopts a newer continuation from a snapshot despite higher cached versions or an in-flight detail read", async () => {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const key = ["thread", "one", "detail"];
  const current = {
    continuation_id: "C1",
    thread: {
      thread_id: "one",
      metadata_version: 3,
      read_state_version: 5,
      title: "Confirmed title",
      unread: false,
      configuration: {
        version: 2,
        agent_source: { kind: "agent", id: "agent-one" },
        environment_profile_id: "local",
      },
      completion: { version: 1 },
      root_activity: { state: "inactive" },
    },
  } as Schema<"ThreadDetail">;
  client.setQueryData(key, current);
  let signal!: AbortSignal;
  const staleRead = client
    .fetchQuery({
      queryKey: key,
      queryFn: (ctx) => {
        signal = ctx.signal;
        return new Promise(() => {});
      },
    })
    .catch(() => undefined);
  const snapshot = {
    epoch: "focus",
    cutover_sequence: 1,
    thread: {
      continuation_id: "C2",
      thread: {
        ...current.thread,
        metadata_version: 2,
        read_state_version: 4,
        title: "Stale title",
        unread: true,
        configuration: { ...current.thread.configuration, version: 1 },
        completion: { version: 2 },
        root_activity: { state: "running", receipt_id: "rec-2" },
      },
    },
    mcp_inputs: [],
  } as unknown as Schema<"ThreadFocusSnapshot">;
  expect(seedThreadSnapshot(client, "one", snapshot, Date.now() + 1000)).toBe(
    true,
  );
  expect(signal.aborted).toBe(true);
  await staleRead;
  const merged = client.getQueryData<Schema<"ThreadDetail">>(key)!;
  expect(merged.continuation_id).toBe("C2");
  expect(merged.thread.root_activity).toEqual({
    state: "running",
    receipt_id: "rec-2",
  });
  expect(merged.thread.title).toBe("Confirmed title");
  expect(merged.thread.metadata_version).toBe(3);
  expect(merged.thread.read_state_version).toBe(5);
  expect(merged.thread.unread).toBe(false);
  expect(merged.thread.configuration.version).toBe(2);
  expect(merged.thread.completion?.version).toBe(2);
  client.clear();
});

it("falls back only to a cached latest history window, never to an old jump window", async () => {
  const GET = vi.fn(() => new Promise(() => {}));
  const { queryClient, wrapper } = turnHistoryHarness(GET);
  queryClient.setQueryData(["thread", "one", "history", "C1", "jump-turn"], {
    pages: [
      {
        continuation_id: "C1",
        entries: [],
        turns: [],
        total: 1,
        newer_cursor: "later",
      },
    ],
    pageParams: [undefined],
  });
  const withoutLatest = renderHook(() => useHistory("one", "C2", true), {
    wrapper,
  });
  expect(withoutLatest.result.current.data).toBeUndefined();
  withoutLatest.unmount();

  queryClient.setQueryData(["thread", "one", "history", "C1"], {
    pages: [
      {
        continuation_id: "C1",
        entries: [],
        turns: [],
        total: 1,
      },
    ],
    pageParams: [undefined],
  });
  const withLatest = renderHook(() => useHistory("one", "C2", true), {
    wrapper,
  });
  expect(withLatest.result.current.data?.pages[0].continuation_id).toBe("C1");
  withLatest.unmount();
  queryClient.clear();
});

function displayItem(
  ordinal: number,
  body = `Message ${ordinal}`,
): Schema<"Item"> {
  return {
    id: `saved-${ordinal}`,
    ordinal,
    kind: "text_message",
    state: "completed",
    started_at: "2026-12-20T00:00:00Z",
    first_stream_id: "1-1",
    last_stream_id: "1-2",
    content: { role: "assistant", text: body },
  };
}
function turnHistoryHarness(GET: ReturnType<typeof vi.fn>) {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const transport = { client: { GET } } as unknown as Transport;
  return {
    queryClient,
    wrapper: ({ children }: { children: ReactNode }) => (
      <QueryClientProvider client={queryClient}>
        <TransportContext value={transport}>{children}</TransportContext>
      </QueryClientProvider>
    ),
  };
}

it("pages a continuous checkpoint and opens a replacement at the latest window", async () => {
  const GET = vi.fn(async (_path, { params: { query } }) => ({
    data: {
      continuation_id: query.continuation_id,
      items: [displayItem(query.cursor ? 1 : 2)],
      turns: [],
      earlier_cursor: query.cursor ? null : "older",
    },
  }));
  const { wrapper } = turnHistoryHarness(GET);
  const hook = renderHook(
    ({ continuation }) => useHistory("one", continuation, true),
    { wrapper, initialProps: { continuation: "C0" } },
  );
  await waitFor(() =>
    expect(hook.result.current.data?.pages[0].continuation_id).toBe("C0"),
  );
  await act(async () => {
    await hook.result.current.fetchNextPage();
  });
  await waitFor(() =>
    expect(
      hook.result.current.data?.pages.map((page) => page.entries[0].position),
    ).toEqual([2, 1]),
  );
  hook.rerender({ continuation: "C1" });
  await waitFor(() =>
    expect(hook.result.current.data?.pages[0].continuation_id).toBe("C1"),
  );
  expect(GET.mock.calls.map(([path]) => path)).toEqual(
    Array(3).fill("/api/threads/{thread_id}/display"),
  );
  expect(
    GET.mock.calls.map(([, { params }]) => [
      params.query.continuation_id,
      params.query.cursor,
      params.query.window,
      params.query.limit,
    ]),
  ).toEqual([
    ["C0", undefined, "conversation", undefined],
    ["C0", "older", "conversation", undefined],
    ["C1", undefined, "conversation", undefined],
  ]);
});

it("refreshes detail and opens the selected turn on the current checkpoint after a history conflict", async () => {
  let head = "C1";
  const GET = vi.fn(async (path: string, options) => {
    if (path.endsWith("/display")) {
      const q = options.params.query;
      expect(q.turn_id).toBe("input-one");
      if (q.continuation_id === "C1") {
        head = "C2";
        throw new ApiError(
          "History changed",
          400,
          "thread_history_continuation_changed",
        );
      }
      return {
        data: {
          continuation_id: head,
          items: [],
          turns: [],
          earlier_cursor: null,
        },
      };
    }
    return {
      data: {
        thread: { thread_id: "one", configuration: {} },
        continuation_id: head,
      },
    };
  });
  const { wrapper } = turnHistoryHarness(GET);
  const hook = renderHook(
    () => {
      const detail = useThread("one");
      return useHistory(
        "one",
        detail.data?.continuation_id,
        !!detail.data,
        "input-one",
      );
    },
    { wrapper },
  );
  await waitFor(() =>
    expect(hook.result.current.data?.pages[0].continuation_id).toBe("C2"),
  );
  expect(
    GET.mock.calls.filter(([path]) => path.endsWith("/display")),
  ).toHaveLength(2);
});

it("refreshes an idle guest badge through only the current shared Thread detail", async () => {
  let badge = "Original Model";
  const GET = vi.fn(async () => ({
    data: {
      thread: {
        thread_id: "shared-one",
        configuration: {},
        root_activity: { state: "inactive" },
      },
      model_display: {
        model_name: badge,
        thinking_summary: badge === "Original Model" ? "Low" : "High",
      },
    },
  }));
  const { wrapper, queryClient } = turnHistoryHarness(GET);
  vi.useFakeTimers();
  const hook = renderHook(() => useThread("shared-one", undefined, true), {
    wrapper,
  });
  try {
    await act(async () => {
      await vi.advanceTimersByTimeAsync(100);
    });
    expect(hook.result.current.data?.model_display?.model_name).toBe(
      "Original Model",
    );
    badge = "Updated Model";
    await act(async () => {
      await vi.advanceTimersByTimeAsync(5100);
    });
    expect(hook.result.current.data?.model_display).toMatchObject({
      model_name: "Updated Model",
      thinking_summary: "High",
    });
    expect(GET).toHaveBeenCalledTimes(2);
    expect(GET).toHaveBeenLastCalledWith(
      "/api/threads/{thread_id}",
      expect.objectContaining({
        params: { path: { thread_id: "shared-one" } },
      }),
    );
  } finally {
    hook.unmount();
    queryClient.clear();
    vi.useRealTimers();
  }
});

it("adopts a snapshot source while preserving independently newer fields and fencing detail", async () => {
  const client = new QueryClient();
  const key = ["thread", "one", "detail"];
  const summary = {
    thread_id: "one",
    metadata_version: 1,
    title: "Snapshot title",
    read_state_version: 2,
    unread: true,
    configuration: { version: 1 },
    completion: { version: 4 },
    root_activity: { state: "inactive" },
  } as Schema<"ThreadSummary">;
  const cached = {
    continuation_id: "C0",
    thread: {
      ...summary,
      metadata_version: 3,
      title: "Renamed",
      read_state_version: 3,
      unread: false,
      configuration: { ...summary.configuration, version: 2 },
      completion: { ...summary.completion!, version: 5 },
    },
  };
  client.setQueryData(key, cached, { updatedAt: 1 });
  let signal!: AbortSignal;
  let finish!: (value: typeof cached) => void;
  const read = client
    .fetchQuery({
      queryKey: key,
      queryFn: (ctx) => {
        signal = ctx.signal;
        return new Promise<typeof cached>((done) => {
          finish = done;
        });
      },
    })
    .catch(() => undefined);
  seedThreadSnapshot(
    client,
    "one",
    {
      epoch: "focus",
      cutover_sequence: 0,
      thread: { continuation_id: "C1", thread: summary },
    },
    2,
  );
  expect(signal.aborted).toBe(true);
  finish(cached);
  await read;
  expect(client.getQueryData(key)).toEqual({
    ...cached,
    continuation_id: "C1",
  });
  client.clear();
});

it.each([
  {
    abandoned: false,
    description:
      "keeps the old window until the replacement includes the reading item",
  },
  {
    abandoned: true,
    description:
      "ignores a late exact window after the reader leaves the anchor",
  },
])("$description", async ({ abandoned }) => {
  let complete!: () => void;
  const reads: unknown[] = [];
  const GET = vi.fn(async (_path, { params: { query } }) => {
    reads.push(query);
    if (query.item_id)
      await new Promise<void>((resolve) => {
        complete = resolve;
      });
    return {
      data: {
        continuation_id: query.continuation_id,
        turns: [],
        items: [
          displayItem(
            query.item_id || query.continuation_id === "C0" ? 10 : 90,
          ),
        ],
        earlier_cursor: "older",
        later_cursor: query.item_id ? "newer" : null,
      },
    };
  });
  const queryClient = new QueryClient();
  const transport = { client: { GET } } as unknown as Transport;
  const anchor: { current: ReadingAnchor | undefined } = {
    current: {
      id: "row",
      item: { id: "saved-10", ordinal: 10 },
      contentTop: 0,
    },
  };
  const hook = renderHook(
    ({ source }) =>
      useHistory("one", source, true, undefined, undefined, anchor),
    {
      initialProps: { source: "C0" },
      wrapper: ({ children }) => (
        <QueryClientProvider client={queryClient}>
          <TransportContext value={transport}>{children}</TransportContext>
        </QueryClientProvider>
      ),
    },
  );
  await waitFor(() =>
    expect(hook.result.current.data?.pages[0].continuation_id).toBe("C0"),
  );
  hook.rerender({ source: "C1" });
  await waitFor(() => expect(complete).toBeDefined());
  expect(hook.result.current.data?.pages[0].continuation_id).toBe("C0");
  expect(hook.result.current.hasNextPage).toBe(true);
  expect(reads).toEqual([
    { continuation_id: "C0", window: "conversation" },
    { continuation_id: "C1", window: "conversation" },
    {
      continuation_id: "C1",
      item_id: "saved-10",
      ordinal: 10,
      window: "conversation",
    },
  ]);
  await act(async () => {
    if (abandoned) anchor.current = undefined;
    complete();
  });
  if (!abandoned) {
    await waitFor(() =>
      expect(hook.result.current.data?.pages[0].later_turns_cursor).toBe(
        "newer",
      ),
    );
    // A committed window stays selected until the reader explicitly leaves it.
    anchor.current = undefined;
    hook.rerender({ source: "C1" });
    expect(hook.result.current.data?.pages[0].later_turns_cursor).toBe("newer");
    act(() => hook.result.current.clearAnchor());
  }
  await waitFor(() =>
    expect(hook.result.current.data?.pages[0].entries[0].position).toBe(90),
  );
});

it("uses the covered tail even when the last ordinals emitted no row", () => {
  const tail = {
    items: [displayItem(7)],
    turns: [],
    continuation_id: "C0",
    completion_version: 1,
    position: { attempt: 1, sequence: 20 },
  };
  expect(projectDisplay(tail, "one").total).toBe(8);
  expect(projectDisplay({ ...tail, covered_last: 20 }, "one").total).toBe(21);
  expect(
    projectDisplay({ ...tail, items: [], covered_last: 20 }, "one").total,
  ).toBe(21);
});

it("aborts only the speculative request and never inserts its late page", async () => {
  const page = (cursor?: string) => ({
    data: {
      continuation_id: "C0",
      items: [displayItem(cursor ? 1 : 2)],
      turns: [],
      earlier_cursor: cursor ? null : "older",
    },
  });
  let resolve!: (data: ReturnType<typeof page>) => void;
  let openingSignal!: AbortSignal;
  const GET = vi.fn(async (_path, { params, signal }) => {
    if (params.query.cursor && !resolve) {
      openingSignal = signal;
      return new Promise<ReturnType<typeof page>>((finish) => {
        resolve = finish;
      });
    }
    return page(params.query.cursor);
  });
  const { wrapper, queryClient } = turnHistoryHarness(GET);
  const hook = renderHook(() => useHistory("one", "C0", true), { wrapper });
  await waitFor(() => expect(hook.result.current.hasNextPage).toBe(true));
  const request = hook.result.current.loadOpeningEarlier();
  expect(openingSignal.aborted).toBe(false);
  await act(async () => {
    request.cancel();
    resolve(page("older")); // A transport may resolve even if it ignored abort.
    expect(await request.done).toBe(false);
  });
  expect(hook.result.current.data?.pages).toHaveLength(1);
  expect(openingSignal.aborted).toBe(true);
  await act(async () => {
    await hook.result.current.fetchNextPage();
  });
  await waitFor(() => expect(hook.result.current.data?.pages).toHaveLength(2));
  hook.unmount();
  queryClient.clear();
});
