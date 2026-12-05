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
        {actions}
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
      </>
    );
  },
}));
afterEach(() => {
  cleanup();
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
} = {}) {
  let state = {
    platform,
    session_id: status === "disabled" ? "" : "binding-a",
    status,
    page_count: status === "ready" ? pageCount : 0,
    control,
    control_episode: 7,
    control_remaining_seconds: 300,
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
          state = { ...state, control: "human" };
          return { data: { state, control_token: "controller-a" } };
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
it.each([true, false])(
  "retains browser command error provenance across language switches (local: %s)",
  async (local) => {
    const { client } = show();
    await screen.findByTestId("stream");
    const raw = "Request failed (500).";
    client.POST.mockRejectedValueOnce(new ApiError(raw, 500, undefined, local));
    fireEvent.click(screen.getByRole("button", { name: "Take control" }));
    expect((await screen.findByRole("alert")).textContent).toBe(raw);
    await act(() => i18n.changeLanguage("zh-CN"));
    expect(screen.getByRole("alert").textContent).toBe(
      local ? i18n.t("Request failed ({{status}}).", { status: 500 }) : raw,
    );
    expect(client.POST).toHaveBeenCalledTimes(1);
    await act(() => i18n.changeLanguage("en"));
  },
);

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
it("transfers control here with one explicit command and keeps handback available", async () => {
  const { client } = show({ control: "human" });
  const transfer = await screen.findByRole("button", {
    name: "Take control here",
  });
  expect(screen.getByTestId("stream").textContent).toBe("thread-a:readonly");
  expect(
    screen.getByRole("button", { name: "Hand back to Agent" }),
  ).toBeTruthy();
  expect(client.POST).not.toHaveBeenCalled();
  fireEvent.click(transfer);
  await waitFor(() =>
    expect(screen.getByTestId("stream").textContent).toBe(
      "thread-a:controller-a",
    ),
  );
  expect(client.POST.mock.calls.map(([url]) => url)).toEqual([
    "/api/threads/{thread_id}/browser/take-control",
  ]);
  expect(
    screen.queryByRole("button", { name: "Take control here" }),
  ).toBeNull();
});
it("can hand back from a fresh viewer without acquiring control", async () => {
  const { client } = show({ control: "human" });
  fireEvent.click(
    await screen.findByRole("button", { name: "Hand back to Agent" }),
  );
  await screen.findByRole("button", { name: "Take control" });
  expect(client.POST.mock.calls.map(([url]) => url)).toEqual([
    "/api/threads/{thread_id}/browser/handback",
  ]);
});
it("never passes the previous conversation's control token to another stream", async () => {
  const view = show();
  await screen.findByTestId("stream");
  fireEvent.click(screen.getByRole("button", { name: "Take control" }));
  await screen.findByRole("button", { name: "Hand back to Agent" });
  view.switchThread();
  await screen.findByText("thread-b:readonly");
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

it.each(["linux", "macos"])(
  "keeps global handback available without local pages on %s",
  async (platform) => {
    const { client } = show({ platform, pageCount: 0, control: "human" });
    fireEvent.click(
      await screen.findByRole("button", {
        name: platform === "macos" ? "Resume automation" : "Hand back to Agent",
      }),
    );
    await screen.findByRole("button", { name: "Open browser" });
    expect(client.POST.mock.calls.map(([url]) => url)).toEqual([
      "/api/threads/{thread_id}/browser/handback",
    ]);
  },
);

it("keeps local zoom available without control and exposes scoped lifecycle buttons", async () => {
  const { client } = show();
  const user = userEvent.setup();
  await screen.findByTestId("stream");
  expect(screen.getByRole("button", { name: "Reset browser" })).toBeTruthy();
  expect(screen.queryByRole("switch")).toBeNull();
  expect(screen.queryByLabelText("Page address")).toBeNull();
  await user.click(screen.getByRole("button", { name: "Display" }));
  expect(
    await screen.findByText("Take control to resize the page"),
  ).toBeTruthy();
  expect(screen.queryByRole("button", { name: /Phone/ })).toBeNull();
  await user.click(screen.getByLabelText("Viewer zoom"));
  await user.click(await screen.findByRole("option", { name: "150%" }));
  expect(screen.getByTestId("stream").getAttribute("data-scale")).toBe("150");
  expect(client.POST).not.toHaveBeenCalled();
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

it("keeps zoom usable after takeover when the Host cannot resize", async () => {
  const { client } = show({ resizeAvailable: false });
  const user = userEvent.setup();
  await screen.findByTestId("stream");
  await user.click(screen.getByRole("button", { name: "Take control" }));
  await screen.findByRole("button", { name: "Hand back to Agent" });
  await user.click(screen.getByRole("button", { name: "Display" }));
  expect(
    await screen.findByText("Resizing is unavailable on this Host"),
  ).toBeTruthy();
  await user.click(screen.getByLabelText("Viewer zoom"));
  await user.click(await screen.findByRole("option", { name: "75%" }));
  expect(screen.getByTestId("stream").getAttribute("data-scale")).toBe("75");
  expect(client.POST).toHaveBeenCalledTimes(1);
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
  Object.defineProperty(stream, "clientWidth", { value: 999 });
  act(() => {
    observe([], {} as ResizeObserver);
    push({ control_episode: 8 });
  });
  expect(
    await screen.findByText("Take control to resize the page"),
  ).toBeTruthy();
  vi.useFakeTimers();
  try {
    await act(() => vi.advanceTimersByTimeAsync(300));
  } finally {
    vi.useRealTimers();
  }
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

it("asks to start a conversation before checking permissions", () => {
  const { client } = show({ threadId: "", fullControl: false });
  expect(screen.getByText("Start a conversation first")).toBeTruthy();
  expect(screen.queryByText("Browser unavailable")).toBeNull();
  expect(client.GET).not.toHaveBeenCalled();
  expect(client.POST).not.toHaveBeenCalled();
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

it("unblocks input from the takeover response without waiting for another state request", async () => {
  const { client } = show();
  await screen.findByTestId("stream");
  client.GET.mockImplementation(() => new Promise(() => {}));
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
});

it("ignores a stale poll response and keeps the newly acquired authority", async () => {
  const { client, queries } = show();
  await screen.findByTestId("stream");
  const old = queries.getQueryData(["browser", "thread-a"]);
  let finish!: (value: { data: typeof old }) => void;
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

it("renews on controller activity and sends the observed episode on handback", async () => {
  const { client } = show();
  await userEvent.click(
    await screen.findByRole("button", { name: "Take control" }),
  );
  await waitFor(() =>
    expect(screen.getByTestId("stream").textContent).toContain("controller-a"),
  );
  await userEvent.click(
    screen.getByRole("button", { name: "Control activity" }),
  );
  await userEvent.click(
    screen.getByRole("button", { name: "Control activity" }),
  );
  await waitFor(() =>
    expect(
      client.POST.mock.calls.filter(([url]) => url.endsWith("renew-control")),
    ).toHaveLength(1),
  );
  await userEvent.click(
    screen.getByRole("button", { name: "Hand back to Agent" }),
  );
  await waitFor(() =>
    expect(client.POST).toHaveBeenCalledWith(
      expect.stringMatching(/handback$/),
      expect.objectContaining({
        body: { session_id: "binding-a", control_episode: 7 },
      }),
    ),
  );
});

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
