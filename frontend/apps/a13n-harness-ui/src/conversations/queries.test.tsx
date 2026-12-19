// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { act, cleanup, renderHook, waitFor } from "@testing-library/react";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import type { ReactNode } from "react";
import { TransportContext } from "../transport/context";
import { ApiError, type Schema, type Transport } from "../transport/client";
import {
  seedThreadSnapshot,
  useHistory,
  useThread,
  useTurnHistory,
} from "./queries";

afterEach(cleanup);
it("retains successful history and its identity across replacement loading and error, never across Threads", async () => {
  const page = (id: string) => ({
    continuation_id: id,
    entries: [{ position: 0, text: id }],
    next_cursor: "older",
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

const turn: Schema<"TranscriptTurn"> = {
  turn_id: "turn-one",
  input_position: 2,
  end_position: 6,
  final_position: 5,
  preview: "Task",
  tool_count: 0,
  steering_count: 0,
};
const turnEntry = (position: number): Schema<"TranscriptEntry"> => ({
  position,
  message_kind: "response",
  parts: [{ kind: "assistant", text: `Message ${position}` }],
});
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

it("opens a sparse conversation without fetching details and does not replay its pages on a checkpoint", async () => {
  const GET = vi.fn((path, options) => {
    const source = options.params.query.expected_continuation_id;
    return Promise.resolve({
      data: {
        continuation_id: source,
        entries: [turnEntry(5)],
        turns: [turn],
        total: 6,
        earlier_turns_cursor: path.endsWith("/conversation") ? "older" : null,
      },
    });
  });
  const { wrapper } = turnHistoryHarness(GET);
  const hook = renderHook(
    ({ continuation }) => useHistory("one", continuation, true),
    {
      wrapper,
      initialProps: { continuation: "C0" },
    },
  );
  await waitFor(() =>
    expect(hook.result.current.data?.pages[0].continuation_id).toBe("C0"),
  );
  expect(GET.mock.calls.map(([path]) => path)).toEqual([
    "/api/threads/{thread_id}/conversation",
  ]);
  await act(async () => {
    await hook.result.current.fetchNextPage();
  });
  expect(GET.mock.calls.at(-1)?.[0]).toBe(
    "/api/threads/{thread_id}/transcript",
  );
  hook.rerender({ continuation: "C1" });
  await waitFor(() =>
    expect(hook.result.current.data?.pages[0].continuation_id).toBe("C1"),
  );
  expect(GET.mock.calls.map(([path]) => path)).toEqual([
    "/api/threads/{thread_id}/conversation",
    "/api/threads/{thread_id}/transcript",
    "/api/threads/{thread_id}/conversation",
  ]);
});

it("loads one checkpoint-bound execution page per requested expansion", async () => {
  const GET = vi
    .fn()
    .mockResolvedValueOnce({
      data: { entries: [turnEntry(4), turnEntry(5)], next_cursor: "older" },
    })
    .mockResolvedValueOnce({
      data: {
        entries: [turnEntry(1), turnEntry(2), turnEntry(3)],
        next_cursor: "elsewhere",
      },
    });
  const { wrapper } = turnHistoryHarness(GET);
  const hook = renderHook(
    ({ open }) => useTurnHistory("one", "C0", turn, open),
    {
      wrapper,
      initialProps: { open: false },
    },
  );
  expect(GET).not.toHaveBeenCalled();
  hook.rerender({ open: true });
  await waitFor(() =>
    expect(hook.result.current.data?.map((entry) => entry.position)).toEqual([
      4, 5,
    ]),
  );
  expect(GET).toHaveBeenCalledTimes(1);
  await act(async () => {
    await hook.result.current.fetchNextPage();
  });
  await waitFor(() =>
    expect(hook.result.current.data?.map((entry) => entry.position)).toEqual([
      2, 3, 4, 5,
    ]),
  );
  expect(hook.result.current.hasNextPage).toBe(false);
  expect(GET.mock.calls[1]?.[1].params.query).toMatchObject({
    expected_continuation_id: "C0",
    before_position: 4,
  });
});

it("refreshes detail and opens the selected turn on the current checkpoint after a history conflict", async () => {
  let head = "C1";
  const GET = vi.fn(async (path: string, options) => {
    if (path.endsWith("/transcript")) {
      const q = options.params.query;
      expect(q.turn_id).toBe("input-one");
      if (q.expected_continuation_id === "C1") {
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
          entries: [],
          turns: [],
          next_cursor: null,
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
    GET.mock.calls.filter(([path]) => path.endsWith("/transcript")),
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
