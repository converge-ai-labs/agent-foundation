// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { TransportContext } from "../transport/context";
import { ApiError, type Schema, type Transport } from "../transport/client";
import { seedThreadSnapshot, useHistory, useThread } from "./queries";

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
  expect(hook.result.current.hasNextPage).toBe(false);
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
    ]),
  ).toEqual([
    ["C0", undefined],
    ["C0", "older"],
    ["C1", undefined],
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
