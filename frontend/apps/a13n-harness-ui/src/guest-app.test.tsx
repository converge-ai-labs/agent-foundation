import { displayFixture } from "./conversations/test-display-fixture";
// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { expectWarning } from "../tests/expected-warnings";
import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import { focusManager } from "@tanstack/react-query";
import { EditorView } from "@codemirror/view";
import { appearanceStore } from "./appearance/store";
import { BrowserApp } from "./app";
import { Realtime } from "./transport/realtime";

const paths: string[] = [];
const sockets: string[] = [];
const closedSockets: string[] = [];
let permission = "view";
let scope = "thread";
let targetRole = "ordinary";
let external = false;
let workerCount = 0;
let workers: (typeof worker)[] = [];
let selectedWorker: typeof worker | undefined;
let leadTitle: string | null;
let leadExcerpt: string;
let leadVersion: number;
let leadActivity: "inactive" | "running";
let accessTitle: string | null | undefined;
let accessExpiry: string | null;
let accessStatus: number;
let priorTitle: string;
const subscriptions = new Map<string, Parameters<Realtime["subscribe"]>[0]>();
const listParams: URLSearchParams[] = [];
const thread = {
  thread_id: "thread-one",
  title: "Design together",
  created_at: "2026-10-19",
  metadata_version: 1,
  archived: false,
  continuation_state: "selected",
  root_activity: { state: "inactive" },
  configuration: {
    version: 1,
    agent_source: { kind: "agent", id: "assistant" },
    project_id: "project-one",
  },
};
const worker = {
  ...thread,
  thread_id: "thread-worker",
  role: "worker",
  title: "Build sidebar",
  coordinator_thread_id: "thread-one",
};
function json(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), {
    status,
    headers: { "Content-Type": "application/json" },
  });
}
beforeEach(() => {
  paths.length = 0;
  sockets.length = 0;
  closedSockets.length = 0;
  permission = "view";
  scope = "thread";
  targetRole = "ordinary";
  external = false;
  workerCount = 0;
  workers = [];
  selectedWorker = undefined;
  leadTitle = thread.title;
  leadExcerpt = "";
  leadVersion = thread.metadata_version;
  leadActivity = "inactive";
  accessTitle = undefined;
  accessExpiry = "2027-10-20";
  accessStatus = 200;
  priorTitle = document.title;
  subscriptions.clear();
  listParams.length = 0;
  localStorage.clear();
  sessionStorage.clear();
  localStorage.setItem("a13n-harness-ui.api-key", "owner-key-untouched");
  window.history.replaceState(null, "", "/share/share-one#key=guest-only");
  vi.stubGlobal(
    "ResizeObserver",
    class {
      observe() {}
      unobserve() {}
      disconnect() {}
    },
  );
  vi.stubGlobal("matchMedia", () => ({
    matches: false,
    addEventListener() {},
    removeEventListener() {},
  }));
  Object.defineProperty(Element.prototype, "getAnimations", {
    configurable: true,
    value: () => [],
  });
  Object.defineProperty(Range.prototype, "getClientRects", {
    configurable: true,
    value: () => [],
  });
  Object.defineProperty(Range.prototype, "getBoundingClientRect", {
    configurable: true,
    value: () => ({
      left: 0,
      top: 0,
      right: 0,
      bottom: 0,
      width: 0,
      height: 0,
    }),
  });
  vi.stubGlobal(
    "WebSocket",
    class {
      static OPEN = 1;
      readyState = 0;
      constructor(private readonly url: URL) {
        sockets.push(String(url));
      }
      close() {
        closedSockets.push(String(this.url));
      }
      send() {}
    },
  );
  vi.spyOn(Realtime.prototype, "subscribe").mockImplementation(
    (subscription) => {
      expect(subscription.stream).toBe("focus");
      subscriptions.set(subscription.root!, subscription);
      const close = () => {};
      close.restart = () => {};
      close.retry = () => {};
      return close;
    },
  );
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const url = new URL(request.url);
      const path = url.pathname;
      paths.push(path);
      expect(window.location.hash).toBe("");
      expect(request.headers.get("Authorization")).toBe("Bearer guest-only");
      const prefix = "/api/shared/share-one";
      const missing = () =>
        json(
          { error: { code: "share_unavailable", message: "Unavailable" } },
          401,
        );
      const lead = {
        ...thread,
        title: leadTitle,
        excerpt: { first_input: leadExcerpt },
        metadata_version: leadVersion,
        root_activity: { state: leadActivity },
        role: targetRole,
        unarchived_worker_count: workerCount,
        configuration: external
          ? {
              ...thread.configuration,
              agent_source: { kind: "acp_agent", id: "external" },
            }
          : thread.configuration,
      };
      if (path === prefix + "/access") {
        if (accessStatus !== 200)
          return json(
            { error: { code: "share_unavailable", message: "Unavailable" } },
            accessStatus,
          );
        return json({
          target_role: scope === "thread" ? targetRole : null,
          title:
            accessTitle !== undefined
              ? accessTitle
              : scope === "thread"
                ? leadTitle || leadExcerpt || null
                : "Design studio",
          grant: {
            share_id: "share-one",
            scope,
            target_id: scope === "thread" ? "thread-one" : "project-one",
            permission,
            created_at: "2026-10-19",
            expires_at: accessExpiry,
          },
        });
      }
      if (path === prefix + "/threads") {
        listParams.push(url.searchParams);
        const list =
          url.searchParams.has("coordinator_thread_id") ||
          url.searchParams.has("query")
            ? workers
            : [lead];
        return json({ threads: list, total: list.length });
      }
      if (path === prefix + "/threads/thread-worker" && !selectedWorker)
        return missing();
      const equivalent = path.replace("/thread-worker", "/thread-one");
      if (equivalent === prefix + "/threads/thread-one")
        return json({
          thread: path === equivalent ? lead : selectedWorker,
          available_actions: permission === "view" ? [] : ["run"],
          continuation_id: "saved",
          model_display: {
            agent_name: "Assistant",
            model_name: "GPT-5.4",
            model_identity: "openai:gpt-5.4",
            thinking_summary: "High",
            fast: "on",
          },
        });
      if (equivalent === prefix + "/threads/thread-one/context-usage")
        return json({
          thread_id: path === equivalent ? "thread-one" : "thread-worker",
          context_window: 200000,
          latest_request_tokens: 18500,
          // Even if the transport were to supply owner-only fields, guests hide them.
          ...(external && {
            peer_reported_session_cost: { amount: 7, currency: "credits" },
            peer_usage_coverage: { cost_partial: true, unknown_model_costs: 3 },
          }),
        });
      if (equivalent === prefix + "/threads/thread-one/usage")
        return json({
          first_observed_at: "2026-10-19",
          root: { model_requests: 1, tokens: [] },
          models: [],
          other_models: { model_requests: 0 },
          combined: {
            provider_receipts: 0,
            model_requests: 1,
            unknown_model_costs: 0,
            model_cost_usd: "0.042",
            tokens: [
              ["input_tokens", 18500],
              ["output_tokens", 1200],
            ],
          },
        });
      if (equivalent === prefix + "/threads/thread-one/display")
        return json(
          displayFixture({
            continuation_id: "saved",
            entries: [],
            turns: [],
            next_cursor: null,
          }),
        );
      if (equivalent === prefix + "/threads/thread-one/work")
        return json({ tasks: { total: 0 }, notes: { total: 0 }, children: {} });
      if (equivalent === prefix + "/threads/thread-one/inputs")
        return json({ turns: [], next_cursor: null });
      if (equivalent === prefix + "/threads/thread-one/children")
        return json({ executions: [], next_cursor: null });
      throw new Error(`Unadmitted guest request: ${request.method} ${path}`);
    }),
  );
});
afterEach(() => {
  cleanup();
  document.title = priorTitle;
  focusManager.setFocused(undefined);
  vi.useRealTimers();
  vi.restoreAllMocks();
  vi.unstubAllGlobals();
});

it("opens a thread guest directly without owner queries or a draft socket", async () => {
  appearanceStore().setCompanion("default");
  render(<BrowserApp />);
  await screen.findByRole("region", { name: "Message composer" });
  const leave = new Event("beforeunload", { cancelable: true });
  window.dispatchEvent(leave);
  expect(leave.defaultPrevented).toBe(false);
  expect(
    screen.getByText("View-only link - Following this thread live."),
  ).toBeTruthy();
  expect(screen.queryByRole("textbox")).toBeNull();
  expect(
    screen.getByRole("button", { name: "Send" }).hasAttribute("disabled"),
  ).toBe(true);
  expect(
    screen
      .getByRole("button", { name: "Attach files" })
      .hasAttribute("disabled"),
  ).toBe(true);
  expect(screen.getByText("GPT-5.4")).toBeTruthy();
  expect(screen.getByText("High")).toBeTruthy();
  expect(await screen.findByText("18.5k")).toBeTruthy();
  expect(
    screen.getByRole("button", { name: "Cost details" }).textContent,
  ).toContain("0.042");
  expect(screen.queryByRole("button", { name: "Start voice" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Share" })).toBeNull();
  expect(localStorage.getItem("a13n-harness-ui.api-key")).toBe(
    "owner-key-untouched",
  );
  expect(sessionStorage.getItem("a13n-harness-ui.share.share-one")).toBe(
    "guest-only",
  );
  expect(screen.queryByRole("button", { name: /Desktop pet/ })).toBeNull();
  act(() => appearanceStore().reset());
  expect(paths.every((path) => path.startsWith("/api/shared/share-one/"))).toBe(
    true,
  );
  expect(
    paths.filter(
      (path) =>
        path.startsWith("/api/app-plugins/") || path.startsWith("/api/apps/"),
    ),
  ).toEqual([]);
  expect(screen.queryByRole("link", { name: "App Plugins" })).toBeNull();
  expect(sockets).toHaveLength(1);
  expect(sockets[0]).toContain("/api/shared/share-one/presence/connect");
});

it("shows the Host estimate without peer session cost or coverage in shared ACP chat", async () => {
  external = true;
  render(<BrowserApp />);
  const cost = await screen.findByRole("button", { name: "Cost details" });
  await waitFor(() => expect(cost.textContent).toContain("0.042"));
  expect(
    screen.queryByRole("button", { name: /Peer-reported session cost/ }),
  ).toBeNull();
  fireEvent.click(cost);
  expect(screen.getByText("Model cost - USD")).toBeTruthy();
  expect(screen.getByText("$0.0420")).toBeTruthy();
  expect(screen.queryByText("Peer-reported session cost")).toBeNull();
  expect(screen.queryByText("Peer cost is partial")).toBeNull();
});

it("mounts the shared composer for prompt guests without owner controls", async () => {
  permission = "prompt";
  targetRole = "coordinator";
  render(<BrowserApp />);
  await screen.findByRole("textbox", { name: "Shared prompt" });
  expect(screen.getByText("Coordinator")).toBeTruthy();
  expect(screen.getByText("GPT-5.4")).toBeTruthy();
  expect(screen.getByText("High")).toBeTruthy();
  expect(await screen.findByText("18.5k")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Goal" })).toBeNull();
  expect(screen.queryByRole("button", { name: /Clear context/i })).toBeNull();
  expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Coordinator" })).toBeNull();
  await waitFor(() =>
    expect(
      sockets.some((url) =>
        url.endsWith("/api/shared/share-one/threads/thread-one/draft/connect"),
      ),
    ).toBe(true),
  );
});

it.each(["view", "denied", "scope refusal"])(
  "does not restore prompt access when an older poll resolves after %s",
  async (outcome) => {
    vi.useFakeTimers();
    permission = "prompt";
    const original = fetch;
    let finishPoll!: (response: Response) => void;
    const delayedPoll = new Promise<Response>((resolve) => {
      finishPoll = resolve;
    });
    let stalePrompt: Response | undefined;
    let pollSignal: AbortSignal | undefined;
    let draftSocket: WebSocket | undefined;
    const MockSocket = WebSocket;
    vi.stubGlobal(
      "WebSocket",
      class extends MockSocket {
        constructor(url: string) {
          super(url);
          if (String(url).endsWith("/draft/connect")) draftSocket = this;
        }
      },
    );
    let reads = 0;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (request: Request) => {
        if (!request.url.endsWith("/access")) return original(request);
        if (++reads === 2) {
          stalePrompt = await original(request);
          pollSignal = request.signal;
          return delayedPoll;
        }
        return original(request);
      }),
    );
    render(<BrowserApp />);
    await vi.waitFor(() =>
      screen.getByRole("textbox", { name: "Shared prompt" }),
    );
    await act(() => vi.advanceTimersByTimeAsync(5_000));
    await vi.waitFor(() => expect(stalePrompt).toBeDefined());
    if (outcome === "scope refusal") {
      await vi.waitFor(() => expect(draftSocket?.onclose).toBeDefined());
      permission = "view";
      act(() =>
        draftSocket!.onclose?.call(
          draftSocket!,
          new CloseEvent("close", { code: 4403 }),
        ),
      );
    } else {
      const online = vi
        .spyOn(navigator, "onLine", "get")
        .mockReturnValue(false);
      act(() => window.dispatchEvent(new Event("offline")));
      permission = "view";
      if (outcome === "denied") accessStatus = 410;
      online.mockReturnValue(true);
      act(() => window.dispatchEvent(new Event("online")));
    }
    const downgraded =
      outcome === "denied"
        ? "This link is unavailable"
        : "View-only link - Following this thread live.";
    await vi.waitFor(() => screen.getByText(downgraded));
    expect(pollSignal?.aborted).toBe(true);
    await act(async () => {
      finishPoll(stalePrompt!);
      await delayedPoll;
    });
    expect(screen.getByText(downgraded)).toBeTruthy();
    expect(screen.queryByRole("textbox", { name: "Shared prompt" })).toBeNull();
  },
);

it("protects a prompt guest's unsynchronized input without enabling the owner preference", async () => {
  permission = "prompt";
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: query === "(display-mode: standalone)",
    addEventListener() {},
    removeEventListener() {},
  }));
  const view = render(<BrowserApp />);
  await screen.findByRole("textbox", { name: "Shared prompt" });
  const clean = new Event("beforeunload", { cancelable: true });
  window.dispatchEvent(clean);
  expect(clean.defaultPrevented).toBe(false);
  const editor = EditorView.findFromDOM(
    view.container.querySelector(".cm-editor")!,
  )!;
  act(() =>
    editor.dispatch({ changes: { from: 0, insert: "Keep this guest input" } }),
  );
  const dirty = new Event("beforeunload", { cancelable: true });
  window.dispatchEvent(dirty);
  expect(dirty.defaultPrevented).toBe(true);
});

it("keeps Project navigation inside the sharing basename", async () => {
  scope = "project";
  render(<BrowserApp />);
  const link = await screen.findByRole("link", { name: /Design together/ });
  expect(link.getAttribute("href")).toBe("/share/share-one/threads/thread-one");
  expect(screen.queryByRole("button", { name: "New thread" })).toBeNull();
  fireEvent.click(link);
  await screen.findByText("View-only link - Following this thread live.");
  expect(window.location.pathname).toBe("/share/share-one/threads/thread-one");
});

it.each([401, 403, 404, 410])(
  "shows sharing access denial (%s) rather than instance login",
  async (status) => {
    accessStatus = status;
    render(<BrowserApp />);
    await screen.findByRole("heading", { name: "This link is unavailable" });
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(localStorage.getItem("a13n-harness-ui.api-key")).toBe(
      "owner-key-untouched",
    );
  },
);

it("recovers uncertain Project creation by reading its exact identity without another create", async () => {
  scope = "project";
  permission = "prompt";
  const originalFetch = vi.mocked(fetch).getMockImplementation()!;
  let createdId = "";
  let writes = 0;
  vi.mocked(fetch).mockImplementation(async (input, init) => {
    const request = input as Request;
    const path = new URL(request.url).pathname;
    if (request.method === "POST" && path.endsWith("/threads")) {
      writes++;
      createdId = (await request.json()).thread_id;
      throw new TypeError("Connection lost after creation");
    }
    if (createdId && path.endsWith(`/threads/${createdId}`))
      return json({
        thread: { ...thread, thread_id: createdId },
        available_actions: ["run"],
      });
    if (createdId && path.includes(createdId))
      return originalFetch(
        new Request(request.url.replace(createdId, "thread-one"), request),
        init,
      );
    return originalFetch(input, init);
  });
  vi.mocked(Realtime.prototype.subscribe).mockImplementation(() => {
    const close = () => {};
    close.restart = close;
    close.retry = close;
    return close;
  });
  render(<BrowserApp />);
  fireEvent.click(
    (await screen.findAllByRole("button", { name: "New thread" }))[0],
  );
  await screen.findByRole("textbox", { name: "Shared prompt" });
  expect(window.location.pathname).toBe(
    `/share/share-one/threads/${createdId}`,
  );
  expect(writes).toBe(1);
});

it("pins an archived worker opened directly and keeps a valid grant when the worker disappears", async () => {
  targetRole = "coordinator";
  selectedWorker = { ...worker, archived: true };
  window.history.replaceState(
    null,
    "",
    "/share/share-one/threads/thread-worker#key=guest-only",
  );
  render(<BrowserApp />);
  await screen.findByRole("link", { name: /Build sidebar/ });
  fireEvent.click(
    await screen.findByRole("link", { name: /^Design together/ }),
  );
  await screen.findByText("View-only link - Following this thread live.");
  expect(
    screen.queryByRole("button", { name: "Ask a side question" }),
  ).toBeNull();
  selectedWorker = undefined;
  window.history.replaceState(
    null,
    "",
    "/share/share-one/threads/thread-worker",
  );
  // The active grant is checked independently of the stale conversation.
  // Returning from history can reuse its fresh cache, so reload the guest tab.
  cleanup();
  const closedBefore = closedSockets.length;
  const accessedBefore = paths.filter((path) =>
    path.endsWith("/access"),
  ).length;
  render(<BrowserApp />);
  await screen.findByRole("heading", { name: "Thread not found" });
  expect(
    screen.getByRole("heading", { level: 1, name: "Thread unavailable" }),
  ).toBeTruthy();
  expect(document.title).toBe("Thread unavailable - Harness UI");
  await waitFor(() =>
    expect(
      paths.filter((path) => path.endsWith("/access")).length,
    ).toBeGreaterThan(accessedBefore + 1),
  );
  expect(screen.queryByText("This link is unavailable")).toBeNull();
  expect(closedSockets.slice(closedBefore)).toEqual([
    expect.stringContaining("/presence/connect"),
  ]);
  const openedBeforeReturn = sockets.length;
  fireEvent.click(screen.getByRole("link", { name: "Back to shared thread" }));
  await screen.findByText("View-only link - Following this thread live.");
  expect(sockets.slice(openedBeforeReturn)).toEqual([
    expect.stringContaining("/presence/connect"),
  ]);
});

it("reconciles a Project guest's uncertain New Chat by its reserved ID without another create", async () => {
  vi.useFakeTimers();
  try {
    permission = "prompt";
    scope = "project";
    let unavailable = false;
    let reserved: string | undefined;
    let creations = 0;
    const requests: string[] = [];
    const fallback = fetch;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (request: Request) => {
        const path = new URL(request.url).pathname;
        const prefix = "/api/shared/share-one";
        requests.push(path);
        if (path === `${prefix}/threads` && request.method === "POST") {
          creations++;
          reserved = (await request.json()).thread_id;
          unavailable = true;
          throw new TypeError("Create acknowledgement lost");
        }
        if (unavailable) throw new TypeError("Listener unavailable");
        if (reserved && path === `${prefix}/threads/${reserved}`)
          return json({
            thread: { ...thread, thread_id: reserved },
            continuation_id: "saved",
          });
        return fallback(request);
      }),
    );
    render(<BrowserApp />);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(100);
    });
    const [create] = screen.getAllByRole("button", { name: "New thread" });
    fireEvent.click(create);
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000);
    });
    expect(
      screen.getByRole("status", { name: "Server connection" }),
    ).toBeTruthy();
    expect(
      screen
        .getAllByRole<HTMLButtonElement>("button", { name: "New thread" })
        .every((button) => button.disabled),
    ).toBe(true);
    unavailable = false;
    fireEvent.click(screen.getByRole("button", { name: "Retry now" }));
    await act(async () => {
      await vi.advanceTimersByTimeAsync(2000);
    });
    expect(window.location.pathname).toBe(
      `/share/share-one/threads/${reserved}`,
    );
    expect(requests).toContain(`/api/shared/share-one/threads/${reserved}`);
    expect(creations).toBe(1);
    expect(localStorage.getItem("a13n-harness-ui.api-key")).toBe(
      "owner-key-untouched",
    );
  } finally {
    vi.useRealTimers();
  }
}, 10000);

it("keeps a shared chat list after a refresh failure and gives only the read a Retry", async () => {
  expectWarning("Sidebar read failed");
  permission = "prompt";
  scope = "project";
  const original = fetch;
  let failRead = false;
  let creates = 0;
  let failedReads = 0;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const path = new URL(request.url).pathname;
      if (
        path === "/api/shared/share-one/threads" &&
        request.method === "POST"
      ) {
        creates++;
        return json(
          { error: { message: "This chat could not be created." } },
          422,
        );
      }
      if (path === "/api/shared/share-one/threads" && failRead) {
        failedReads++;
        return json({ error: { message: "Internal list error" } }, 500);
      }
      return original(request);
    }),
  );
  render(<BrowserApp />);
  const sidebar = await screen.findByRole("complementary", {
    name: "Threads in Design studio",
  });
  const chat = await within(sidebar).findByRole("link", {
    name: /Design together/,
  });
  fireEvent.click(within(sidebar).getByRole("button", { name: "New thread" }));
  await within(sidebar).findByText("This chat could not be created.");
  expect(within(sidebar).queryByRole("button", { name: "Retry" })).toBeNull();
  failRead = true;
  const clock = vi.spyOn(Date, "now").mockReturnValue(Date.now() + 16_000);
  try {
    await act(async () => {
      focusManager.setFocused(false);
      focusManager.setFocused(true);
    });
    await within(sidebar).findByRole("button", { name: "Retry" });
  } finally {
    clock.mockRestore();
    focusManager.setFocused(undefined);
  }
  const retry = within(sidebar).getByRole("button", { name: "Retry" });
  expect(within(sidebar).getByRole("link", { name: /Design together/ })).toBe(
    chat,
  );
  expect(within(sidebar).queryByText("Internal list error")).toBeNull();
  expect(
    within(sidebar).getByText("/api/shared/{share_id}/threads"),
  ).toBeTruthy();
  failRead = false;
  fireEvent.click(retry);
  await waitFor(() =>
    expect(within(sidebar).queryByRole("button", { name: "Retry" })).toBeNull(),
  );
  expect(failedReads).toBe(1);
  expect(creates).toBe(1);
});

it.each([false, true])(
  "preserves failed pagination after creating a chat (lost receipt: %s)",
  async (loseReceipt) => {
    expectWarning("Sidebar read failed");
    scope = "project";
    permission = "prompt";
    const original = fetch;
    const cursors: (string | null)[] = [];
    let createdId = "";
    let failPage = true;
    vi.stubGlobal(
      "fetch",
      vi.fn(async (request: Request) => {
        const url = new URL(request.url);
        if (url.pathname === "/api/shared/share-one/threads") {
          if (request.method === "POST") {
            createdId = (await request.json()).thread_id;
            if (loseReceipt)
              throw new TypeError("Creation acknowledged too late");
            return json({
              ...thread,
              thread_id: createdId,
              title: "New shared chat",
            });
          }
          const cursor = url.searchParams.get("cursor");
          cursors.push(cursor);
          if (!cursor)
            return json({
              threads: [thread],
              total: 2,
              next_cursor: "page-two",
            });
          if (failPage) return json({}, 500);
          return json({
            threads: [
              { ...thread, thread_id: "thread-two", title: "Second chat" },
            ],
            total: 2,
          });
        }
        if (createdId && url.pathname.endsWith(`/threads/${createdId}`))
          return json({
            thread: {
              ...thread,
              thread_id: createdId,
              title: "New shared chat",
            },
            available_actions: ["run"],
            continuation_id: "saved",
          });
        if (createdId && url.pathname.includes(createdId))
          return original(
            new Request(request.url.replace(createdId, "thread-one"), request),
          );
        return original(request);
      }),
    );
    render(<BrowserApp />);
    const sidebar = await screen.findByRole("complementary", {
      name: "Threads in Design studio",
    });
    fireEvent.click(
      await within(sidebar).findByRole("button", { name: "Show more" }),
    );
    await within(sidebar).findByText("Couldn't load more items.");
    fireEvent.click(
      within(sidebar).getByRole("button", { name: "New thread" }),
    );
    await screen.findByRole("textbox", { name: "Shared prompt" });
    expect(window.location.pathname).toBe(
      `/share/share-one/threads/${createdId}`,
    );
    expect(cursors).toEqual([null, "page-two"]);
    expect(within(sidebar).getByText("Couldn't load more items.")).toBeTruthy();
    expect(
      within(sidebar).getByRole("link", { name: /New shared chat/ }),
    ).toBeTruthy();
    failPage = false;
    fireEvent.click(within(sidebar).getByRole("button", { name: "Show more" }));
    await within(sidebar).findByRole("link", { name: /Second chat/ });
    expect(cursors).toEqual([null, "page-two", "page-two"]);
  },
);

it("keeps a shared pagination failure across the polling interval and retries only that cursor", async () => {
  expectWarning("Sidebar read failed");
  scope = "project";
  const original = fetch;
  const cursors: (string | null)[] = [];
  let failPage = true;
  vi.stubGlobal(
    "fetch",
    vi.fn(async (request: Request) => {
      const url = new URL(request.url);
      if (url.pathname !== "/api/shared/share-one/threads")
        return original(request);
      const cursor = url.searchParams.get("cursor");
      cursors.push(cursor);
      if (!cursor)
        return json({ threads: [thread], total: 2, next_cursor: "page-two" });
      if (failPage) return json({}, 500);
      return json({
        threads: [{ ...thread, thread_id: "thread-two", title: "Second chat" }],
        total: 2,
      });
    }),
  );
  vi.useFakeTimers();
  try {
    render(<BrowserApp />);
    const sidebar = await vi.waitFor(() =>
      screen.getByRole("complementary", { name: "Threads in Design studio" }),
    );
    const more = await vi.waitFor(() =>
      within(sidebar).getByRole("button", { name: "Show more" }),
    );
    fireEvent.click(more);
    const failed = "Couldn't load more items.";
    await vi.waitFor(() => within(sidebar).getByText(failed));
    await act(() => vi.advanceTimersByTimeAsync(16_000));
    expect(cursors).toEqual([null, "page-two"]);
    expect(within(sidebar).getByText(failed)).toBeTruthy();
    expect(within(sidebar).queryByRole("button", { name: "Retry" })).toBeNull();
    failPage = false;
    fireEvent.click(more);
    await vi.waitFor(() =>
      within(sidebar).getByRole("link", { name: /Second chat/ }),
    );
    expect(cursors).toEqual([null, "page-two", "page-two"]);
    expect(within(sidebar).queryByText(failed)).toBeNull();
  } finally {
    vi.useRealTimers();
  }
});

it("converges a running Thread's renamed and cleared titles through access polling and restores the title on denial", async () => {
  vi.useFakeTimers();
  leadActivity = "running";
  leadExcerpt = "Saved opening prompt";
  accessTitle = "Stale grant title";
  document.title = "Previous page";
  render(<BrowserApp />);
  const advance = async (ms: number) =>
    act(async () => {
      await vi.advanceTimersByTimeAsync(ms);
    });
  await vi.waitFor(() =>
    screen.getByRole("heading", { level: 1, name: "Design together" }),
  );
  accessTitle = undefined;
  leadTitle = "Untitled conversation";
  leadVersion++;
  await advance(5_100);
  expect(
    screen.getByRole("heading", { level: 1, name: "Untitled conversation" }),
  ).toBeTruthy();
  leadTitle = null;
  leadVersion++;
  await advance(5_100);
  expect(
    screen.getByRole("heading", { level: 1, name: "Saved opening prompt" }),
  ).toBeTruthy();
  expect(document.title).toBe("Saved opening prompt - Harness UI");
  leadExcerpt = "";
  leadVersion++;
  await advance(5_100);
  expect(
    screen.getByRole("heading", { level: 1, name: "Untitled thread" }),
  ).toBeTruthy();
  expect(document.title).toBe("Untitled thread - Harness UI");
  accessStatus = 410;
  await advance(5_100);
  expect(
    screen.getByRole("heading", { name: "This link is unavailable" }),
  ).toBeTruthy();
  expect(document.title).toBe("Previous page");
});

it.each(["project", "thread"])(
  "keeps the %s grant identity separate from a focused worker",
  async (grantScope) => {
    scope = grantScope;
    targetRole = "coordinator";
    workerCount = 1;
    selectedWorker = worker;
    workers = [worker];
    render(<BrowserApp />);
    const parent =
      grantScope === "project" ? "Design studio" : "Design together";
    await screen.findByRole("heading", { level: 1, name: parent });
    expect(
      screen.queryByRole("button", { name: "Ask a side question" }),
    ).toBeNull();
    if (grantScope === "project")
      fireEvent.click(
        await screen.findByRole("button", {
          name: "Workers for Design together",
        }),
      );
    fireEvent.click(
      await screen.findByRole("link", { name: /^Build sidebar/ }),
    );
    await screen.findByRole("heading", { level: 1, name: "Build sidebar" });
    const header = screen.getByRole("banner");
    expect(within(header).getByText(parent)).toBeTruthy();
    expect(
      within(header).getByText(
        `Shared ${grantScope === "project" ? "project" : "coordinator"}`,
      ),
    ).toBeTruthy();
    expect(within(header).getByText("View only")).toBeTruthy();
    expect(
      within(header).queryByRole("button", { name: "Ask a side question" }),
    ).toBeNull();
    expect(document.title).toBe("Build sidebar - Harness UI");
  },
);

it("revalidates a focused running Project Thread when its sidebar metadata advances", async () => {
  vi.useFakeTimers();
  scope = "project";
  leadActivity = "running";
  window.history.replaceState(
    null,
    "",
    "/share/share-one/threads/thread-one#key=guest-only",
  );
  render(<BrowserApp />);
  await act(async () => {
    await vi.advanceTimersByTimeAsync(200);
  });
  expect(
    screen.getByRole("heading", { level: 1, name: "Design together" }),
  ).toBeTruthy();
  leadTitle = null;
  leadExcerpt = "Saved Project input";
  leadVersion++;
  await act(async () => {
    await vi.advanceTimersByTimeAsync(15_100);
  });
  expect(
    screen.getByRole("heading", { level: 1, name: "Saved Project input" }),
  ).toBeTruthy();
});

it("explains a missing credential without network access", async () => {
  window.history.replaceState(null, "", "/share/share-one");
  render(<BrowserApp />);
  await screen.findByRole("heading", {
    name: "This link is missing its access key",
  });
  expect(screen.getByText(/Reopen the original full link/)).toBeTruthy();
  expect(fetch).not.toHaveBeenCalled();
  expect(sockets).toEqual([]);
});

it.each(["project", "thread"])(
  "routes an unsupported %s share path back without forwarding its search",
  async (grantScope) => {
    scope = grantScope;
    sessionStorage.setItem("a13n-harness-ui.share.share-one", "guest-only");
    window.history.replaceState(
      null,
      "",
      "/share/share-one/settings?native=files",
    );
    render(<BrowserApp />);
    await screen.findByRole("heading", {
      name: "This page isn't available in this shared view",
    });
    const back = screen.getByRole("link", {
      name: `Back to shared ${grantScope}`,
    });
    expect(back.getAttribute("href")).toBe(
      grantScope === "project"
        ? "/share/share-one"
        : "/share/share-one/threads/thread-one",
    );
    fireEvent.click(back);
    expect(window.location.search).toBe("");
    expect(
      screen.queryByText("This page isn't available in this shared view"),
    ).toBeNull();
  },
);

function mockMobileViewport(initial: boolean) {
  let mobile = initial;
  const callbacks = new Set<() => void>();
  vi.stubGlobal("matchMedia", (query: string) => ({
    matches: query === "(max-width: 700px)" && mobile,
    addEventListener(_event: string, callback: () => void) {
      if (query === "(max-width: 700px)") callbacks.add(callback);
    },
    removeEventListener(_event: string, callback: () => void) {
      callbacks.delete(callback);
    },
  }));
  return (value: boolean) =>
    act(() => {
      mobile = value;
      callbacks.forEach((callback) => callback());
    });
}

it("shows one reachable creation error when a mobile sidebar opens, closes, and resizes", async () => {
  const resize = mockMobileViewport(true);
  scope = "project";
  permission = "prompt";
  const fallback = vi.mocked(fetch).getMockImplementation()!;
  const ids: string[] = [];
  vi.mocked(fetch).mockImplementation(async (input, init) => {
    const request = input instanceof Request ? input : new Request(input, init);
    const path = new URL(request.url).pathname;
    if (request.method === "POST" && path.endsWith("/threads")) {
      ids.push((await request.json()).thread_id);
      return ids.length === 1
        ? json({ error: { message: "Outcome unknown" } }, 500)
        : json({ error: { message: "Create forbidden" } }, 403);
    }
    if (ids[0] && path.endsWith(`/threads/${ids[0]}`))
      return json({ error: { message: "Not found" } }, 404);
    return fallback(request);
  });
  render(<BrowserApp />);
  const sidebar = await screen.findByRole("complementary", {
    name: "Threads in Design studio",
  });
  const create = screen
    .getAllByRole("button", { name: "New thread" })
    .find((button) => !sidebar.contains(button))!;
  fireEvent.click(create);
  await screen.findByText(/The thread may already exist/);
  expect(screen.getAllByText("Outcome unknown")).toHaveLength(1);
  expect(within(sidebar).queryByText("Outcome unknown")).toBeNull();
  const showThreads = screen.getByRole("button", { name: "Show threads" });
  fireEvent.click(showThreads);
  expect(within(sidebar).getByText("Outcome unknown")).toBeTruthy();
  const sidebarCreate = within(sidebar).getByRole<HTMLButtonElement>("button", {
    name: "New thread",
  });
  await waitFor(() => expect(sidebarCreate.disabled).toBe(false));
  fireEvent.click(sidebarCreate);
  await within(sidebar).findByText("Create forbidden");
  expect(screen.queryByText(/The thread may already exist/)).toBeNull();
  expect(ids).toEqual([ids[0], ids[0]]);
  fireEvent.click(showThreads);
  expect(screen.getAllByText("Create forbidden")).toHaveLength(1);
  expect(within(sidebar).queryByText("Create forbidden")).toBeNull();
  resize(false);
  expect(within(sidebar).getByText("Create forbidden")).toBeTruthy();
  expect(screen.getAllByText("Create forbidden")).toHaveLength(1);
});

it.each([false, true])(
  "exposes full, localized access details when mobile is %s",
  async (mobile) => {
    mockMobileViewport(mobile);
    scope = "project";
    permission = "prompt";
    accessTitle = "A long project scope name that can be read in full";
    render(<BrowserApp />);
    fireEvent.click(
      await screen.findByRole("button", { name: "Access details" }),
    );
    const popover = await screen.findByRole("dialog", {
      name: "Access details",
    });
    expect(within(popover).getByText(accessTitle)).toBeTruthy();
    expect(within(popover).getByText("Can send messages")).toBeTruthy();
    const expiry = new Date("2027-10-20").toLocaleString("en", {
      year: "numeric",
      month: "long",
      day: "numeric",
      hour: "numeric",
      minute: "2-digit",
      timeZoneName: "long",
    });
    expect(within(popover).getByText(expiry).getAttribute("datetime")).toBe(
      "2027-10-20",
    );
  },
);

it("shows no date in the header or access details of a non-expiring link", async () => {
  accessExpiry = null;
  render(<BrowserApp />);
  const trigger = await screen.findByRole("button", { name: "Access details" });
  expect(within(trigger).getByText("Never expires")).toBeTruthy();
  fireEvent.click(trigger);
  const details = await screen.findByRole("dialog", { name: "Access details" });
  expect(within(details).getByText("Never expires")).toBeTruthy();
  expect(details.querySelector("time")).toBeNull();
});

it("clears a definite Welcome creation error when opening an existing Thread", async () => {
  scope = "project";
  permission = "prompt";
  const fallback = vi.mocked(fetch).getMockImplementation()!;
  vi.mocked(fetch).mockImplementation(async (input, init) => {
    const request = input instanceof Request ? input : new Request(input, init);
    return request.method === "POST" && request.url.endsWith("/threads")
      ? json({ error: { message: "Could not create this thread" } }, 403)
      : fallback(request);
  });
  render(<BrowserApp />);
  const [sidebarCreate, welcomeCreate] = await screen.findAllByRole("button", {
    name: "New thread",
  });
  expect(sidebarCreate.closest("aside")).toBeTruthy();
  fireEvent.click(welcomeCreate);
  await screen.findByText("Could not create this thread");
  fireEvent.click(
    await screen.findByRole("link", { name: /^Design together/ }),
  );
  await screen.findByRole("heading", { level: 1, name: "Design together" });
  expect(screen.queryByText("Could not create this thread")).toBeNull();
});

it.each([403, 409])(
  "clears definite creation errors on permission downgrade but retains uncertain recovery (HTTP %s)",
  async (status) => {
    vi.useFakeTimers();
    scope = "project";
    permission = "prompt";
    const fallback = vi.mocked(fetch).getMockImplementation()!;
    let id = "";
    let writes = 0;
    let recoveryReads = 0;
    let releaseRecovery!: () => void;
    const recoveryReady = new Promise<void>((resolve) => {
      releaseRecovery = resolve;
    });
    vi.mocked(fetch).mockImplementation(async (input, init) => {
      const request =
        input instanceof Request ? input : new Request(input, init);
      if (request.method === "POST" && request.url.endsWith("/threads")) {
        writes++;
        id = (await request.json()).thread_id;
        return json(
          { error: { message: "Could not create this thread" } },
          status,
        );
      }
      if (id && request.url.endsWith(`/threads/${id}`)) {
        recoveryReads++;
        await recoveryReady;
        return json({
          thread: { ...thread, thread_id: id },
          available_actions: [],
        });
      }
      if (id && request.url.includes(id))
        return fallback(
          new Request(request.url.replace(id, "thread-one"), request),
        );
      return fallback(request);
    });
    const advance = async (ms: number) =>
      act(async () => {
        await vi.advanceTimersByTimeAsync(ms);
      });
    render(<BrowserApp />);
    await advance(200);
    const [, welcomeCreate] = screen.getAllByRole("button", {
      name: "New thread",
    });
    fireEvent.click(welcomeCreate);
    await advance(200);
    expect(screen.getByText("Could not create this thread")).toBeTruthy();
    permission = "view";
    await advance(5_100);
    expect(screen.queryByRole("button", { name: "New thread" })).toBeNull();
    if (status === 409) {
      expect(screen.getByText(/The thread may already exist/)).toBeTruthy();
      expect(recoveryReads).toBe(1);
      releaseRecovery();
      await advance(200);
      expect(window.location.pathname).toBe(`/share/share-one/threads/${id}`);
      expect(screen.queryByText(/The thread may already exist/)).toBeNull();
    } else {
      expect(screen.queryByText("Could not create this thread")).toBeNull();
      expect(recoveryReads).toBe(0);
    }
    expect(writes).toBe(1);
  },
);
