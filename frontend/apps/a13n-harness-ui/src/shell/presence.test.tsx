// @vitest-environment jsdom
import {
  QueryClient,
  QueryClientProvider,
  QueryObserver,
} from "@tanstack/react-query";
import {
  act,
  cleanup,
  render,
  renderHook,
  screen,
} from "@testing-library/react";
import type { ReactNode } from "react";
import { MemoryRouter } from "react-router";
import { afterEach, expect, it, vi } from "vitest";
import { createTransport, type Schema } from "../transport/client";
import { TransportContext } from "../transport/context";
import * as events from "../transport/events";
import { useLiveWorkbench, usePresence, type PresenceStore } from "./presence";

afterEach(() => {
  cleanup();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
  vi.useRealTimers();
});

it.each([true, false])(
  "clears foreground exactly once, parks Presence, and resumes with fine pointer=%s",
  (fine) => {
    vi.useFakeTimers();
    let visibility: DocumentVisibilityState = "visible";
    vi.spyOn(document, "visibilityState", "get").mockImplementation(
      () => visibility,
    );
    vi.spyOn(document, "hasFocus").mockReturnValue(true);
    vi.stubGlobal("matchMedia", (query: string) => ({
      matches: fine && query.includes("any-pointer: fine"),
    }));
    const sockets: Socket[] = [];
    class Socket {
      static OPEN = 1;
      readyState = 0;
      sent: Schema<"PresenceReport">[] = [];
      onopen?: () => void;
      onclose?: (event: { code: number }) => void;
      constructor() {
        sockets.push(this);
      }
      send(raw: string) {
        this.sent.push(JSON.parse(raw));
      }
      open() {
        this.readyState = 1;
        this.onopen?.();
      }
      close(code = 1006) {
        this.readyState = 3;
        this.onclose?.({ code });
      }
    }
    vi.stubGlobal("WebSocket", Socket);
    const queries = new QueryClient();
    const unauthorized = vi.fn();
    const transport = createTransport("fixture", unauthorized, "shared");
    const view = renderHook(
      () =>
        useLiveWorkbench(
          { display_name: "Guest", color: "#2563eb" },
          true,
          unauthorized,
        ),
      {
        wrapper: ({ children }: { children: ReactNode }) => (
          <QueryClientProvider client={queries}>
            <TransportContext value={transport}>
              <MemoryRouter>{children}</MemoryRouter>
            </TransportContext>
          </QueryClientProvider>
        ),
      },
    );
    try {
      const first = sockets[0];
      act(() => first.open());
      expect(first.sent.at(-1)).toMatchObject({
        kind: "presence",
        foreground: true,
        pointer_enabled: fine,
      });
      act(() => {
        visibility = "hidden";
        document.dispatchEvent(new Event("visibilitychange"));
        window.dispatchEvent(new Event("blur"));
      });
      expect(
        first.sent.filter((report) => report.foreground === false),
      ).toHaveLength(1);
      expect(first.readyState).toBe(1);
      act(() => vi.advanceTimersByTime(30_000));
      expect(first.readyState).toBe(3);
      expect(sockets).toHaveLength(1);
      expect(
        view.result.current.presenceStore.getSnapshot().presenceState,
      ).toBe("Reconnecting");
      act(() => {
        visibility = "visible";
        document.dispatchEvent(new Event("visibilitychange"));
        window.dispatchEvent(new Event("pageshow"));
      });
      expect(sockets).toHaveLength(2);
      act(() => sockets[1].open());
      expect(sockets[1].sent.at(-1)).toMatchObject({
        kind: "presence",
        foreground: true,
        pointer_enabled: fine,
      });
      expect(unauthorized).not.toHaveBeenCalled();
      act(() => {
        visibility = "hidden";
        document.dispatchEvent(new Event("visibilitychange"));
        visibility = "visible";
        document.dispatchEvent(new Event("visibilitychange"));
      });
      expect(sockets).toHaveLength(2);
      act(() => sockets[1].close(4401));
      expect(unauthorized).toHaveBeenCalledOnce();
    } finally {
      view.unmount();
      transport.close();
      queries.clear();
    }
  },
);

it("routes ACP option invalidations to the matching active queries without prewarming idle chats", async () => {
  vi.useFakeTimers();
  vi.stubGlobal(
    "fetch",
    vi.fn(
      async () =>
        new Response(JSON.stringify({ sources: [] }), {
          headers: { "Content-Type": "application/json" },
        }),
    ),
  );
  let receive!: (event?: Schema<"SummaryInvalidation">) => void;
  vi.spyOn(events, "watchSummary").mockImplementation(
    (_transport, invalidate) => {
      receive = invalidate;
      return Object.assign(vi.fn(), { restart: vi.fn(), retry: vi.fn() });
    },
  );
  const queries = new QueryClient({
    defaultOptions: { queries: { staleTime: Infinity } },
  });
  const preview = {
    queryKey: ["acp-agent-options", "scope"],
    queryFn: vi.fn(async () => ({})),
  };
  const override = {
    queryKey: ["new-acp-options", "draft", "scope"],
    queryFn: vi.fn(async () => ({})),
  };
  const active = {
    queryKey: ["thread", "active", "acp-options"],
    queryFn: vi.fn(async () => []),
  };
  const idle = {
    queryKey: ["thread", "idle", "acp-options"],
    queryFn: vi.fn(async () => []),
  };
  const detail = {
    queryKey: ["thread", "active", "detail"],
    queryFn: vi.fn(async () => ({})),
  };
  const observers: (() => void)[] = [];
  for (const query of [preview, override, active, idle, detail]) {
    await queries.fetchQuery(query);
    if (query !== idle)
      observers.push(
        new QueryObserver(queries, {
          ...query,
          enabled: query !== preview,
        }).subscribe(() => {}),
      );
  }
  const unauthorized = vi.fn();
  const transport = createTransport("fixture", unauthorized);
  const view = renderHook(
    () =>
      useLiveWorkbench(
        { display_name: "Owner", color: "#2563eb" },
        false,
        unauthorized,
      ),
    {
      wrapper: ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queries}>
          <TransportContext value={transport}>
            <MemoryRouter>{children}</MemoryRouter>
          </TransportContext>
        </QueryClientProvider>
      ),
    },
  );
  try {
    await act(async () => {
      receive({
        kind: "acp_options",
        epoch: "epoch",
        sequence: 1,
        thread_id: "active",
      });
      await vi.advanceTimersByTimeAsync(216);
    });
    expect(active.queryFn).toHaveBeenCalledTimes(2);
    expect(detail.queryFn).toHaveBeenCalledTimes(2);
    expect(preview.queryFn).toHaveBeenCalledOnce();
    expect(override.queryFn).toHaveBeenCalledOnce();
    expect(queries.getQueryState(idle.queryKey)?.isInvalidated).toBe(false);

    await act(async () => {
      receive({ kind: "acp_options", epoch: "epoch", sequence: 2 });
      await vi.advanceTimersByTimeAsync(216);
    });
    expect(active.queryFn).toHaveBeenCalledTimes(2);
    expect(override.queryFn).toHaveBeenCalledTimes(2);
    expect(preview.queryFn).toHaveBeenCalledOnce();
    expect(queries.getQueryState(preview.queryKey)?.isInvalidated).toBe(true);
    expect(queries.getQueryState(idle.queryKey)?.isInvalidated).toBe(false);
    expect(detail.queryFn).toHaveBeenCalledTimes(2);

    await act(async () => {
      receive({ kind: "acp_catalog_reset", epoch: "epoch", sequence: 3 });
      await vi.advanceTimersByTimeAsync(216);
    });
    expect(active.queryFn).toHaveBeenCalledTimes(3);
    expect(override.queryFn).toHaveBeenCalledTimes(3);
    expect(idle.queryFn).toHaveBeenCalledOnce();
    expect(queries.getQueryState(idle.queryKey)?.isInvalidated).toBe(true);
    expect(detail.queryFn).toHaveBeenCalledTimes(2);
  } finally {
    view.unmount();
    for (const stop of observers) stop();
    transport.close();
    queries.clear();
  }
});

it("invalidates loaded ACP option caches on a post-reset summary open without retrying failed reads", async () => {
  vi.useFakeTimers();
  vi.stubGlobal(
    "fetch",
    vi.fn(
      async () =>
        new Response(JSON.stringify({ sources: [] }), {
          headers: { "Content-Type": "application/json" },
        }),
    ),
  );
  let receive!: (event?: Schema<"SummaryInvalidation">) => void;
  vi.spyOn(events, "watchSummary").mockImplementation(
    (_transport, invalidate) => {
      receive = invalidate;
      return Object.assign(vi.fn(), { restart: vi.fn(), retry: vi.fn() });
    },
  );
  const queries = new QueryClient({
    defaultOptions: {
      queries: { staleTime: Infinity, retry: false, retryOnMount: false },
    },
  });
  const loaded = {
    queryKey: ["thread", "loaded", "acp-options"],
    queryFn: vi.fn(async () => []),
  };
  const idle = {
    queryKey: ["thread", "idle", "acp-options"],
    queryFn: vi.fn(async () => []),
  };
  const preview = {
    queryKey: ["new-acp-options", "draft", "scope"],
    queryFn: vi.fn(async () => ({})),
  };
  const failed = {
    queryKey: ["thread", "failed", "acp-options"],
    queryFn: vi.fn(async () => {
      throw new Error("catalog unavailable");
    }),
  };
  await queries.fetchQuery(loaded);
  await queries.fetchQuery(idle);
  await queries.fetchQuery(preview);
  await expect(queries.fetchQuery(failed)).rejects.toThrow(
    "catalog unavailable",
  );
  const observers = [
    new QueryObserver(queries, loaded).subscribe(() => {}),
    new QueryObserver(queries, preview).subscribe(() => {}),
    new QueryObserver(queries, failed).subscribe(() => {}),
  ];
  const unauthorized = vi.fn();
  const transport = createTransport("fixture", unauthorized);
  const view = renderHook(
    () =>
      useLiveWorkbench(
        { display_name: "Owner", color: "#2563eb" },
        false,
        unauthorized,
      ),
    {
      wrapper: ({ children }: { children: ReactNode }) => (
        <QueryClientProvider client={queries}>
          <TransportContext value={transport}>
            <MemoryRouter>{children}</MemoryRouter>
          </TransportContext>
        </QueryClientProvider>
      ),
    },
  );
  try {
    // Initial mount open does not refetch existing or failed ACP option queries.
    await act(async () => {
      receive();
      await vi.advanceTimersByTimeAsync(216);
    });
    expect(loaded.queryFn).toHaveBeenCalledOnce();
    expect(preview.queryFn).toHaveBeenCalledOnce();
    expect(failed.queryFn).toHaveBeenCalledOnce();
    expect(queries.getQueryState(idle.queryKey)?.isInvalidated).toBe(false);

    // A subsequent non-resumed open after reset invalidates loaded caches only.
    await act(async () => {
      receive();
      await vi.advanceTimersByTimeAsync(216);
    });
    expect(loaded.queryFn).toHaveBeenCalledTimes(2);
    expect(preview.queryFn).toHaveBeenCalledTimes(2);
    expect(idle.queryFn).toHaveBeenCalledOnce();
    expect(queries.getQueryState(idle.queryKey)?.isInvalidated).toBe(true);
    expect(failed.queryFn).toHaveBeenCalledOnce();
  } finally {
    view.unmount();
    for (const stop of observers) stop();
    transport.close();
    queries.clear();
  }
});

it("refreshes only the presence consumer on participant changes and accepts idle pings", () => {
  vi.useFakeTimers();
  vi.spyOn(document, "visibilityState", "get").mockReturnValue("visible");
  vi.stubGlobal(
    "fetch",
    vi.fn(async () => Response.json({ sources: [] })),
  );
  let socket!: PresenceSocket;
  class PresenceSocket {
    static OPEN = 1;
    readyState = 1;
    onopen?: () => void;
    onmessage?: (event: { data: string }) => void;
    close = vi.fn();
    send() {}
    constructor() {
      socket = this;
    }
    receive(frame: object) {
      this.onmessage?.({ data: JSON.stringify(frame) });
    }
  }
  vi.stubGlobal("WebSocket", PresenceSocket);
  const queries = new QueryClient();
  const unauthorized = vi.fn();
  const transport = createTransport("fixture", unauthorized, "share");
  const conversationRendered = vi.fn();
  const peopleRendered = vi.fn();
  function ConversationProbe() {
    conversationRendered();
    return <p>Chat body</p>;
  }
  function PeopleProbe({ store }: { store: PresenceStore }) {
    peopleRendered();
    const { presence } = usePresence(store);
    return <p>{presence?.participants.length ?? 0} present</p>;
  }
  function Workbench() {
    const { presenceStore } = useLiveWorkbench(
      { display_name: "Test", color: "#2563eb" },
      true,
      unauthorized,
    );
    return (
      <>
        <ConversationProbe />
        <PeopleProbe store={presenceStore} />
      </>
    );
  }
  render(
    <QueryClientProvider client={queries}>
      <TransportContext value={transport}>
        <MemoryRouter>
          <Workbench />
        </MemoryRouter>
      </TransportContext>
    </QueryClientProvider>,
  );
  act(() => socket.onopen?.());
  const frame = { kind: "presence", participant_id: "own", participants: [] };
  act(() => socket.receive(frame));
  conversationRendered.mockClear();
  peopleRendered.mockClear();
  act(() => {
    vi.advanceTimersByTime(30_000);
    socket.receive({ kind: "ping" });
    socket.receive(frame);
    vi.advanceTimersByTime(30_000);
  });
  expect(socket.close).not.toHaveBeenCalled();
  expect(peopleRendered).not.toHaveBeenCalled();
  act(() =>
    socket.receive({ ...frame, participants: [{ participant_id: "own" }] }),
  );
  expect(screen.getByText("1 present")).toBeTruthy();
  expect(peopleRendered).toHaveBeenCalledOnce();
  expect(conversationRendered).not.toHaveBeenCalled();
});
