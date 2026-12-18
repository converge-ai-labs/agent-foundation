// @vitest-environment jsdom
import { afterEach, expect, it, vi } from "vitest";
import { useEffect } from "react";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { TransportContext } from "../transport/context";
import { ApiError, type Transport } from "../transport/client";
import { i18n } from "../i18n";
import { BrowserPanel } from "./panel";
vi.mock("./desktop", () => ({
  Desktop: ({
    threadId,
    controlToken,
    scale,
    actions,
    busy,
    onReconnectControl,
    onControlActivity,
    onControlPainted,
    leaseStatus,
    leaseNotice,
    panel,
  }: {
    threadId: string;
    controlToken: string;
    scale: string;
    actions?: React.ReactNode;
    busy: boolean;
    onReconnectControl: () => void;
    onControlActivity: () => void;
    onControlPainted: (painted: boolean) => void;
    leaseStatus?: string;
    leaseNotice?: React.ReactNode;
    panel: React.RefObject<HTMLDivElement | null>;
  }) => {
    useEffect(() => {
      const paint = () => onControlPainted(true);
      document.addEventListener("test:paint-control", paint);
      return () => {
        document.removeEventListener("test:paint-control", paint);
        onControlPainted(false);
      };
    }, [controlToken, onControlPainted]);
    return (
      <>
        <div data-testid="toolbar">
          {leaseStatus && <span role="timer">{leaseStatus}</span>}
          {actions}
        </div>
        <button onClick={onReconnectControl}>Reconnect control</button>
        <button onClick={onControlActivity}>Control activity</button>
        <div
          ref={panel}
          data-testid="stream"
          data-scale={scale}
          data-busy={busy}
        >
          {threadId}:{controlToken || "readonly"}
        </div>
        {leaseNotice}
      </>
    );
  },
}));
afterEach(() => {
  cleanup();
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});
function show({
  platform = "linux",
  resizeAvailable = true,
  status = "ready",
  control = "agent",
  pageCount = 1,
  threadId = "thread-a",
  fullControl = true,
  controlsOnly = false,
  remaining = 300,
} = {}) {
  let state = {
    platform,
    features: controlsOnly
      ? {
          viewer: "none",
          human_control: "pause",
          clipboard: "none",
          viewport_resize: "unknown",
        }
      : platform === "macos"
        ? {
            viewer: "jpeg",
            human_control: "pause",
            clipboard: "none",
            viewport_resize: "native",
          }
        : {
            viewer: "vnc",
            human_control: "remote_input",
            clipboard: "text",
            desktop_resize: resizeAvailable,
            viewport_resize: resizeAvailable ? "native" : "unsupported",
          },
    session_id: status === "disabled" ? "" : "binding-a",
    status,
    page_count: status === "ready" ? pageCount : 0,
    control,
    control_episode: 7,
    control_remaining_seconds: remaining,
    url: "https://example.com",
    runtime_generation: "runtime-a",
    geometry_revision: 1,
    resize_available: resizeAvailable,
    viewport_resize_available: resizeAvailable,
    display_size: { width: 1280, height: 800 },
    page_viewport: { width: 1200, height: 700 },
  };
  let receive: (value: unknown) => void = () => {};
  const realtime = {
    subscribe: vi.fn((subscription: { receive: (value: unknown) => void }) => {
      receive = subscription.receive;
      return () => {};
    }),
  };
  const client = {
    GET: vi.fn(async (_url: string) => ({ data: state })),
    POST: vi.fn(
      async (
        url: string,
        options: {
          body?: { mode: string; size: { width: number; height: number } };
        },
      ) => {
        if (url.endsWith("take-control")) {
          state = {
            ...state,
            control: "human",
            control_remaining_seconds: 300,
          };
          return {
            data: { state, control_token: controlsOnly ? "" : "controller-a" },
          };
        }
        if (url.endsWith("renew-control")) {
          state = { ...state, control_remaining_seconds: 300 };
          return { data: state };
        }
        if (url.endsWith("handback")) {
          state = { ...state, control: "agent" };
          return { data: { state, control_token: "" } };
        }
        if (url.endsWith("close"))
          state = {
            ...state,
            page_count: 0,
            control: "agent",
          };
        if (url.endsWith("reset"))
          state = {
            ...state,
            status: "ready",
            page_count: 1,
            control: "agent",
            session_id: "binding-reset",
          };
        if (url.endsWith("start"))
          state = {
            ...state,
            status: "ready",
            page_count: 1,
            control: "agent",
            session_id: "binding-started",
          };
        if (url.endsWith("geometry") && options.body) {
          const { mode, size } = options.body;
          const actual =
            mode === "desktop"
              ? size
              : { ...size, width: Math.max(500, size.width) };
          state =
            mode === "desktop"
              ? {
                  ...state,
                  display_size: actual,
                  geometry_revision: state.geometry_revision + 1,
                }
              : {
                  ...state,
                  page_viewport: actual,
                  geometry_revision: state.geometry_revision + 1,
                };
          return {
            data: {
              state,
              result: {
                status: actual.width === size.width ? "ok" : "clamped",
                actual,
              },
            },
          };
        }
        return { data: state };
      },
    ),
  };
  const queries = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const view = (threadId: string) => (
    <QueryClientProvider client={queries}>
      <TransportContext value={{ client, realtime } as unknown as Transport}>
        <MemoryRouter>
          <BrowserPanel
            threadId={threadId || undefined}
            fullControl={fullControl}
          />
        </MemoryRouter>
      </TransportContext>
    </QueryClientProvider>
  );
  const result = render(view(threadId));
  return {
    client,
    queries,
    realtime,
    delayNextPost: () => {
      const post = client.POST.getMockImplementation()!;
      let finish!: () => void;
      const delay = new Promise<void>((resolve) => (finish = resolve));
      client.POST.mockImplementationOnce(async (...args) => {
        const response = await post(...args);
        await delay;
        return response;
      });
      return finish;
    },
    push: (changes: Partial<typeof state>) => {
      state = { ...state, ...changes };
      receive({ kind: "browser_state", state });
    },
    switchThread: () => result.rerender(view("thread-b")),
  };
}
async function openBrowser() {
  fireEvent.click(await screen.findByRole("button", { name: "Open browser" }));
}
it("retains browser command error provenance across language switches (local: false)", async () => {
  const { client } = show();
  await screen.findByTestId("stream");
  const raw = "Request failed (500).";
  client.POST.mockRejectedValueOnce(new ApiError(raw, 500, undefined, false));
  fireEvent.click(screen.getByRole("button", { name: "Take control" }));
  expect((await screen.findByRole("alert")).textContent).toBe(raw);
  await act(() => i18n.changeLanguage("zh-CN"));
  expect(screen.getByRole("alert").textContent).toBe(raw);
  expect(client.POST).toHaveBeenCalledTimes(1);
  await act(() => i18n.changeLanguage("en"));
});

it("reopens a failed Thread binding after runtime recovery without submitting a Run", async () => {
  const { client } = show({ status: "failed" });
  await screen.findByText("Browser needs attention");
  expect(client.POST).not.toHaveBeenCalled();
  await openBrowser();
  await screen.findByTestId("stream");
  expect(client.POST.mock.calls.map(([url]) => url)).toEqual([
    "/api/threads/{thread_id}/browser/start",
  ]);
});

it("opens and closes conversation tabs without an enable switch", async () => {
  const { client } = show({ status: "enabled" });
  await openBrowser();
  await screen.findByTestId("stream");
  expect(screen.queryByRole("switch")).toBeNull();
  await userEvent.click(
    screen.getByRole("button", { name: "Browser options" }),
  );
  await userEvent.click(
    await screen.findByRole("menuitem", { name: "Close conversation tabs" }),
  );
  await waitFor(() => expect(screen.queryByTestId("stream")).toBeNull());
  await openBrowser();
  await screen.findByTestId("stream");
  expect(client.POST.mock.calls.map(([url]) => url)).toEqual([
    "/api/threads/{thread_id}/browser/start",
    "/api/threads/{thread_id}/browser/close",
    "/api/threads/{thread_id}/browser/start",
  ]);
  expect(client.POST).toHaveBeenLastCalledWith(
    "/api/threads/{thread_id}/browser/start",
    { params: { path: { thread_id: "thread-a" } } },
  );
});
it("uses one page stream for read-only and explicit control, then clears authority on handback", async () => {
  show();
  expect((await screen.findByTestId("stream")).textContent).toBe(
    "thread-a:readonly",
  );
  fireEvent.click(screen.getByRole("button", { name: "Take control" }));
  await screen.findByRole("button", { name: "Hand back to Agent" });
  expect(screen.getByTestId("stream").textContent).toBe(
    "thread-a:controller-a",
  );
  fireEvent.click(screen.getByRole("button", { name: "Hand back to Agent" }));
  await screen.findByRole("button", { name: "Take control" });
  expect(screen.getByTestId("stream").textContent).toBe("thread-a:readonly");
});

it.each(["linux", "macos"])(
  "hands back globally after switching Threads on %s",
  async (platform) => {
    const view = show({ platform });
    fireEvent.click(
      await screen.findByRole("button", {
        name: platform === "macos" ? "Pause automation" : "Take control",
      }),
    );
    await screen.findByRole("button", {
      name: platform === "macos" ? "Resume automation" : "Hand back to Agent",
    });
    view.switchThread();
    await screen.findByText("thread-b:readonly");
    fireEvent.click(
      screen.getByRole("button", {
        name: platform === "macos" ? "Resume automation" : "Hand back to Agent",
      }),
    );
    await screen.findByRole("button", {
      name: platform === "macos" ? "Pause automation" : "Take control",
    });
    expect(view.client.POST).toHaveBeenLastCalledWith(
      "/api/threads/{thread_id}/browser/handback",
      {
        params: { path: { thread_id: "thread-b" } },
        body: { session_id: "binding-a", control_episode: 7 },
      },
    );
  },
);

it("transfers global control after switching Threads without a handback", async () => {
  const view = show();
  fireEvent.click(await screen.findByRole("button", { name: "Take control" }));
  await screen.findByText("thread-a:controller-a");
  view.switchThread();
  await screen.findByText("thread-b:readonly");
  fireEvent.click(screen.getByRole("button", { name: "Take control here" }));
  await screen.findByText("thread-b:controller-a");
  expect(view.client.POST).toHaveBeenLastCalledWith(
    "/api/threads/{thread_id}/browser/take-control",
    {
      params: { path: { thread_id: "thread-b" } },
      body: { session_id: "binding-a" },
    },
  );
  expect(view.client.POST).toHaveBeenCalledTimes(2);
});

it("keeps global handback available without local pages on linux", async () => {
  const { client } = show({
    platform: "linux",
    pageCount: 0,
    control: "human",
  });
  fireEvent.click(
    await screen.findByRole("button", {
      name: "Hand back to Agent",
    }),
  );
  await screen.findByRole("button", { name: "Open browser" });
  expect(client.POST.mock.calls.map(([url]) => url)).toEqual([
    "/api/threads/{thread_id}/browser/handback",
  ]);
});

it("binds native viewport changes to a painted controller and shows the real clamp", async () => {
  const { client } = show();
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "Take control" }));
  await screen.findByRole("button", { name: "Hand back to Agent" });
  await user.click(screen.getByRole("button", { name: "Display" }));
  const phone = await screen.findByRole<HTMLButtonElement>("button", {
    name: /Phone 390 × 844/,
  });
  expect(phone.disabled).toBe(true);
  fireEvent(document, new Event("test:paint-control"));
  await user.click(phone);
  expect(
    await screen.findByText("Limited by the native browser · 500 × 844"),
  ).toBeTruthy();
  expect(
    screen.getByText(
      (_content, node) =>
        node?.tagName === "DD" &&
        node.textContent?.trim() === "500 × 844 CSS px",
    ),
  ).toBeTruthy();
  expect(client.POST).toHaveBeenLastCalledWith(
    "/api/threads/{thread_id}/browser/geometry",
    {
      params: { path: { thread_id: "thread-a" } },
      body: {
        session_id: "binding-a",
        control_token: "controller-a",
        control_episode: 7,
        runtime_generation: "runtime-a",
        mode: "viewport",
        size: { width: 390, height: 844 },
      },
    },
  );
  expect(client.POST).toHaveBeenCalledTimes(2);
});

it("updates observing geometry from the subscribed browser stream without polling", async () => {
  const { client, push, realtime } = show();
  const user = userEvent.setup();
  await user.click(await screen.findByRole("button", { name: "Display" }));
  expect(
    screen.getByText(
      (_content, node) =>
        node?.tagName === "DD" && node.textContent?.trim() === "1280 × 800 px",
    ),
  ).toBeTruthy();
  expect(realtime.subscribe).toHaveBeenCalledWith(
    expect.objectContaining({ stream: "browser", root: "thread-a" }),
  );
  act(() =>
    push({ geometry_revision: 2, display_size: { width: 900, height: 700 } }),
  );
  expect(
    await screen.findByText(
      (_content, node) =>
        node?.tagName === "DD" && node.textContent?.trim() === "900 × 700 px",
    ),
  ).toBeTruthy();
  expect(client.GET).toHaveBeenCalledTimes(1);
  expect(client.POST).not.toHaveBeenCalled();
});

it("auto-fits only after opt-in and stops when the controlling episode changes", async () => {
  let observe: ResizeObserverCallback = () => {};
  vi.stubGlobal(
    "ResizeObserver",
    class {
      constructor(callback: ResizeObserverCallback) {
        observe = callback;
      }
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
  const { client, push } = show();
  const stream = await screen.findByTestId("stream");
  Object.defineProperties(stream, {
    clientWidth: { value: 759, configurable: true },
    clientHeight: { value: 619, configurable: true },
  });
  fireEvent.click(screen.getByRole("button", { name: "Take control" }));
  fireEvent.click(await screen.findByRole("button", { name: "Display" }));
  const auto = await screen.findByRole("switch", {
    name: "Auto-fit",
  });
  expect(auto.getAttribute("aria-disabled")).toBe("true");
  fireEvent(document, new Event("test:paint-control"));
  expect(auto.getAttribute("aria-disabled")).not.toBe("true");
  expect(client.POST).toHaveBeenCalledTimes(1);
  await userEvent.click(auto);
  await waitFor(() => expect(auto.getAttribute("aria-checked")).toBe("true"));
  await waitFor(() => expect(client.POST).toHaveBeenCalledTimes(2));
  expect(client.POST).toHaveBeenLastCalledWith(
    expect.stringMatching(/geometry$/),
    expect.objectContaining({
      body: expect.objectContaining({
        mode: "desktop",
        size: { width: 758, height: 618 },
      }),
    }),
  );
  expect(auto.getAttribute("aria-checked")).toBe("true");
  vi.useFakeTimers();
  try {
    Object.defineProperty(stream, "clientWidth", { value: 999 });
    act(() => observe([], {} as ResizeObserver));
    act(() => push({ control_episode: 8 }));
    await act(() => vi.advanceTimersByTimeAsync(300));
  } finally {
    vi.useRealTimers();
  }
  expect(
    await screen.findByText("Take control to resize the page"),
  ).toBeTruthy();
  expect(client.POST).toHaveBeenCalledTimes(2);
});

it("resets and stops only the current conversation and clears its control authority", async () => {
  const { client } = show();
  await screen.findByTestId("stream");
  fireEvent.click(screen.getByRole("button", { name: "Take control" }));
  await screen.findByRole("button", { name: "Hand back to Agent" });
  fireEvent.click(screen.getByRole("button", { name: "Reset browser" }));
  await screen.findByRole("button", { name: "Take control" });
  expect(screen.getByTestId("stream").textContent).toBe("thread-a:readonly");
  expect(client.POST).toHaveBeenCalledWith(
    "/api/threads/{thread_id}/browser/reset",
    expect.objectContaining({
      params: { path: { thread_id: "thread-a" } },
      body: { session_id: "binding-a" },
    }),
  );
  await userEvent.click(
    screen.getByRole("button", { name: "Browser options" }),
  );
  await userEvent.click(
    await screen.findByRole("menuitem", { name: "Close conversation tabs" }),
  );
  await waitFor(() => expect(screen.queryByTestId("stream")).toBeNull());
});

it("keeps the permission explanation for an existing non-Full-Control conversation", () => {
  const { client } = show({ fullControl: false });
  expect(screen.getByText("Use a Full Control conversation.")).toBeTruthy();
  expect(client.GET).not.toHaveBeenCalled();
});
it("routes startup failure to environment settings without setup probes", async () => {
  const message = "Profile is in use";
  const { client } = show({ status: "enabled" });
  client.POST.mockRejectedValueOnce(new Error(message));
  await openBrowser();
  expect((await screen.findByRole("alert")).textContent).toBe(message);
  expect(
    screen.getByRole("link", { name: "Browser settings" }).getAttribute("href"),
  ).toBe("/settings/environments?tab=browser");
  expect(
    screen.queryByRole("list", { name: "Browser requirements" }),
  ).toBeNull();
  expect(screen.queryByRole("button", { name: "Try again" })).toBeNull();
  expect(
    client.GET.mock.calls.every(
      ([url]) => url === "/api/threads/{thread_id}/browser",
    ),
  ).toBe(true);
  expect(client.POST).toHaveBeenCalledTimes(1);
});

it("pauses Mac automation for local operation and resumes it without remote takeover", async () => {
  const { client } = show({ platform: "macos", resizeAvailable: false });
  await screen.findByTestId("stream");
  expect(screen.queryByRole("button", { name: "Take control" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Pause automation" }));
  await screen.findByRole("button", { name: "Resume automation" });
  expect(client.POST).toHaveBeenCalledWith(
    "/api/threads/{thread_id}/browser/take-control",
    expect.objectContaining({ body: { session_id: "binding-a" } }),
  );
  fireEvent.click(screen.getByRole("button", { name: "Resume automation" }));
  await screen.findByRole("button", { name: "Pause automation" });
  expect(client.POST).toHaveBeenLastCalledWith(
    "/api/threads/{thread_id}/browser/handback",
    expect.objectContaining({
      body: { session_id: "binding-a", control_episode: 7 },
    }),
  );
});

it("ignores a stale poll response and keeps the newly acquired authority", async () => {
  const { client, queries } = show();
  await screen.findByTestId("stream");
  const old = queries.getQueryData(["browser", "thread-a"]);
  let finish!: (value: { data: typeof old }) => void;
  client.GET.mockImplementation(() => new Promise(() => {}));
  client.GET.mockImplementationOnce(
    () =>
      new Promise((resolve) => {
        finish = resolve as typeof finish;
      }),
  );
  void queries.invalidateQueries({ queryKey: ["browser", "thread-a"] });
  await waitFor(() => expect(finish).toBeDefined());
  fireEvent.click(screen.getByRole("button", { name: "Take control" }));
  await screen.findByRole("button", { name: "Hand back to Agent" });
  await waitFor(() =>
    expect(screen.getByTestId("stream").getAttribute("data-busy")).toBe(
      "false",
    ),
  );
  expect(screen.getByTestId("stream").textContent).toBe(
    "thread-a:controller-a",
  );
  await act(async () => finish({ data: old }));
  expect(screen.getByTestId("stream").textContent).toBe(
    "thread-a:controller-a",
  );
});

it("renews control directly on explicit reconnect without a handback gap", async () => {
  const { client } = show();
  await screen.findByTestId("stream");
  fireEvent.click(screen.getByRole("button", { name: "Take control" }));
  await screen.findByRole("button", { name: "Hand back to Agent" });
  fireEvent.click(screen.getByRole("button", { name: "Reconnect control" }));
  await waitFor(() => expect(client.POST).toHaveBeenCalledTimes(2));
  expect(client.POST.mock.calls.map(([url]) => url)).toEqual([
    "/api/threads/{thread_id}/browser/take-control",
    "/api/threads/{thread_id}/browser/take-control",
  ]);
});

const advance = (ms: number) => act(() => vi.advanceTimersByTimeAsync(ms));
const input = () =>
  fireEvent.click(screen.getByRole("button", { name: "Control activity" }));

it("wakes at the warning boundary and stops ticking at handback", async () => {
  vi.useFakeTimers();
  const intervals = vi.spyOn(globalThis, "setInterval");
  const { push } = show({ remaining: 62 });
  await advance(1);
  expect(screen.queryByRole("timer")).toBeNull();
  expect(intervals).not.toHaveBeenCalled();
  act(() => push({ control: "human" }));
  await advance(1_999);
  expect(screen.queryByRole("timer")).toBeNull();
  expect(intervals).not.toHaveBeenCalled();
  await advance(1);
  expect(screen.getByRole("timer").textContent).toBe("Auto handback in 1:00");
  expect(intervals).toHaveBeenCalledTimes(1);
  await advance(59_000);
  expect(screen.getByRole("timer").textContent).toBe("Auto handback in 0:01");
  expect(screen.queryByRole("button", { name: "Keep control" })).toBeNull();
  await advance(1_000);
  expect(screen.getByRole("timer").textContent).toBe("Returning control…");
  expect(
    screen.queryByRole("button", { name: "Dismiss countdown" }),
  ).toBeNull();
  act(() => push({ control: "agent" }));
  await advance(1);
  expect(screen.queryByRole("timer")).toBeNull();
});

it("throttles quiet renewal after takeover and updates the cache without another GET", async () => {
  vi.useFakeTimers();
  const { client, queries } = show();
  await advance(1);
  fireEvent.click(screen.getByRole("button", { name: "Take control" }));
  await advance(1);
  const queryKey = ["browser", "thread-a"];
  const acquiredAt = queries.getQueryState(queryKey)!.dataUpdatedAt;
  input();
  await advance(29_998);
  input();
  expect(client.POST).toHaveBeenCalledTimes(1);
  await advance(1);
  input();
  await advance(1);
  expect(client.POST).toHaveBeenCalledTimes(2);
  expect(client.POST).toHaveBeenLastCalledWith(
    expect.stringMatching(/renew-control$/),
    expect.objectContaining({
      body: { session_id: "binding-a", control_token: "controller-a" },
    }),
  );
  expect(queries.getQueryState(queryKey)!.dataUpdatedAt).toBeGreaterThan(
    acquiredAt,
  );
  expect(client.GET).toHaveBeenCalledOnce();
  expect(screen.queryByRole("timer")).toBeNull();
});

it("renews warning-window input immediately and deduplicates an input burst", async () => {
  const { client, push, delayNextPost } = show();
  fireEvent.click(await screen.findByRole("button", { name: "Take control" }));
  await screen.findByText("thread-a:controller-a");
  act(() => push({ control_remaining_seconds: 42 }));
  expect((await screen.findByRole("timer")).textContent).toBe(
    "Auto handback in 0:42",
  );

  const finish = delayNextPost();
  input();
  input();
  fireEvent.click(screen.getByRole("button", { name: "Keep control" }));
  expect(client.POST).toHaveBeenCalledTimes(2);
  expect(client.POST.mock.calls.at(-1)?.[0]).toMatch(/renew-control$/);
  await act(async () => finish());
  await waitFor(() => expect(screen.queryByRole("timer")).toBeNull());
  expect(client.GET).toHaveBeenCalledOnce();
});

it("does not replace newer geometry with a late renewal snapshot", async () => {
  const { client, push, queries, delayNextPost } = show();
  fireEvent.click(await screen.findByRole("button", { name: "Take control" }));
  await screen.findByText("thread-a:controller-a");
  const queryKey = ["browser", "thread-a"];
  act(() => push({ control_remaining_seconds: 42 }));
  await screen.findByRole("timer");
  const finish = delayNextPost();
  input();
  expect(client.POST.mock.calls.at(-1)?.[0]).toMatch(/renew-control$/);
  act(() => push({ geometry_revision: 2, control_remaining_seconds: 298 }));
  const updatedAt = queries.getQueryState(queryKey)!.dataUpdatedAt;
  await act(async () => finish());
  expect(queries.getQueryData(queryKey)).toMatchObject({
    geometry_revision: 2,
    control_remaining_seconds: 298,
  });
  expect(queries.getQueryState(queryKey)!.dataUpdatedAt).toBe(updatedAt);
});

it("keeps the renewed lease when a resize response arrives last", async () => {
  const { client, push, queries, delayNextPost } = show();
  fireEvent.click(await screen.findByRole("button", { name: "Take control" }));
  await screen.findByText("thread-a:controller-a");
  act(() => push({ control_remaining_seconds: 42 }));
  await screen.findByRole("timer");
  fireEvent(document, new Event("test:paint-control"));
  await userEvent.click(screen.getByRole("button", { name: "Display" }));
  const phone = await screen.findByRole("button", { name: /Phone 390 × 844/ });
  const finish = delayNextPost();
  fireEvent.click(phone);
  expect(client.POST.mock.calls.at(-1)?.[0]).toMatch(/geometry$/);
  input();
  await waitFor(() => expect(screen.queryByRole("timer")).toBeNull());
  const queryKey = ["browser", "thread-a"];
  const renewedAt = queries.getQueryState(queryKey)!.dataUpdatedAt;
  await act(async () => finish());
  expect(queries.getQueryData(queryKey)).toMatchObject({
    geometry_revision: 2,
    page_viewport: { width: 500, height: 844 },
    control_remaining_seconds: 300,
  });
  expect(queries.getQueryState(queryKey)!.dataUpdatedAt).toBe(renewedAt);
  expect(screen.queryByRole("timer")).toBeNull();
});

it.each(["renewal", "episode"])(
  "moves a dismissed countdown to the toolbar and restores the overlay after %s",
  async (reset) => {
    const { push } = show();
    fireEvent.click(
      await screen.findByRole("button", { name: "Take control" }),
    );
    await screen.findByText("thread-a:controller-a");
    act(() => push({ control_remaining_seconds: 45 }));
    fireEvent.click(
      await screen.findByRole("button", { name: "Dismiss countdown" }),
    );
    expect(
      screen.queryByRole("button", { name: "Dismiss countdown" }),
    ).toBeNull();
    expect(
      screen.getByTestId("toolbar").contains(screen.getByRole("timer")),
    ).toBe(true);
    if (reset === "renewal") {
      input();
      await waitFor(() => expect(screen.queryByRole("timer")).toBeNull());
      act(() => push({ control_remaining_seconds: 45 }));
    } else {
      act(() => push({ control_episode: 8 }));
    }
    await screen.findByRole("button", { name: "Dismiss countdown" });
    expect(
      screen.getByTestId("toolbar").contains(screen.getByRole("timer")),
    ).toBe(false);
  },
);

it.each([
  {
    platform: "linux",
    name: "Keep control",
    acquire: "Take control",
    endpoint: "renew-control",
    pageCount: 1,
  },
  {
    platform: "macos",
    name: "Keep paused",
    acquire: "Pause automation",
    endpoint: "renew-control",
    pageCount: 1,
  },
  {
    platform: "macos",
    name: "Keep paused",
    acquire: "Pause automation",
    endpoint: "renew-control",
    pageCount: 0,
  },
  {
    platform: "linux",
    name: "Keep paused",
    acquire: "Pause automation",
    endpoint: "take-control",
    pageCount: 0,
    controlsOnly: true,
  },
])(
  "renews $name for $platform ($pageCount tabs, $endpoint)",
  async ({ name, acquire, endpoint, ...options }) => {
    const { client, push } = show({
      ...options,
      pageCount: options.controlsOnly ? 0 : 1,
    });
    fireEvent.click(await screen.findByRole("button", { name: acquire }));
    await screen.findByRole("button", {
      name:
        acquire === "Take control" ? "Hand back to Agent" : "Resume automation",
    });
    act(() =>
      push({ control_remaining_seconds: 45, page_count: options.pageCount }),
    );
    fireEvent.click(await screen.findByRole("button", { name }));
    await waitFor(() => expect(screen.queryByRole("timer")).toBeNull());
    expect(client.POST).toHaveBeenCalledTimes(2);
    expect(client.POST.mock.calls.at(-1)?.[0]).toBe(
      `/api/threads/{thread_id}/browser/${endpoint}`,
    );
    expect(client.GET).toHaveBeenCalledOnce();
  },
);

it("clears cached control on hide and reconnects as a viewer without handing back", async () => {
  const state = vi
    .spyOn(document, "visibilityState", "get")
    .mockReturnValue("visible");
  const { client } = show();
  try {
    await screen.findByText("thread-a:readonly");
    fireEvent.click(screen.getByRole("button", { name: "Take control" }));
    await screen.findByText("thread-a:controller-a");
    state.mockReturnValue("hidden");
    fireEvent(document, new Event("visibilitychange"));
    state.mockReturnValue("visible");
    fireEvent(document, new Event("visibilitychange"));
    await screen.findByText("thread-a:readonly");
    expect(client.POST.mock.calls.map(([path]) => path)).toEqual([
      "/api/threads/{thread_id}/browser/take-control",
    ]);
  } finally {
    state.mockRestore();
  }
});

it("renders a controls-only CDP drawer without mounting a viewer", async () => {
  const { client } = show({ controlsOnly: true, pageCount: 0 });
  expect(await screen.findByText("CDP browser ready")).toBeTruthy();
  expect(screen.getByText("Conversation tabs: 0")).toBeTruthy();
  expect(screen.queryByTestId("stream")).toBeNull();
  expect(screen.queryByRole("button", { name: "Display" })).toBeNull();
  fireEvent.click(screen.getByRole("button", { name: "Pause automation" }));
  fireEvent.click(
    await screen.findByRole("button", { name: "Resume automation" }),
  );
  await screen.findByRole("button", { name: "Pause automation" });
  expect(client.POST.mock.calls.map(([path]) => path)).toEqual([
    "/api/threads/{thread_id}/browser/take-control",
    "/api/threads/{thread_id}/browser/handback",
  ]);
});
