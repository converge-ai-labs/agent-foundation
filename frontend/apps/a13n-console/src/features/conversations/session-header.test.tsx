// @vitest-environment jsdom
import { afterEach, beforeEach, expect, it, onTestFinished, vi } from "vitest";
import {
  cleanup,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes, useLocation } from "react-router";
import { createClient, type Client } from "../../service-client";
import { applyThreadState } from "./api";
import { SessionUsage } from "./session-usage";
import { SessionHeader } from "./session-header";
import { RunCollapseProvider } from "./transcript/debug/collapse";
import { DebugRunSection } from "./transcript/debug/run-section";
import {
  fixtureNavigationPage,
  fixtureRun,
  fixtureRunPage,
  fixtureRunAgent,
  fixtureThread,
  fixtureTimeline,
} from "./transcript/fixture";

let client: Client;
let cache: QueryClient;
/** Sessions the Console starts carry its label; applications' do not. */
let labels: Record<string, string>;
let canRun = true;
const toggleBrowser = vi.fn(),
  toggleDesktop = vi.fn();
vi.mock("../../auth/context", () => ({ useClient: () => client }));
vi.mock("../../layout/workspace", () => ({
  useWorkspace: () => ({
    workspace: { id: "workspace" },
    basePath: "/workspace/design",
    can: (action: string) => action !== "run" || canRun,
  }),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, options?: Record<string, unknown>) =>
      options
        ? key.replace(/{{(\w+)}}/g, (_, name) => String(options[name] ?? ""))
        : key,
    i18n: { resolvedLanguage: "en" },
  }),
}));
vi.mock("../agents/queries", () => ({
  useAgent: () => ({
    data: { id: "agt_1", key: "release-bot", name: "Release Bot" },
  }),
}));

const model = (
  name: string,
  requests: number,
  input: number,
  cached: number,
  cost: string | null,
  // Seconds to the first chunk and output tokens per second, when streamed.
  [waited, speed]: [number | null, number | null] = [null, null],
) => ({
  model: name,
  requests,
  input_tokens: input,
  output_tokens: 10 * requests,
  cache_read_tokens: cached,
  cache_write_tokens: 0,
  cost,
  average_time_to_first_chunk_seconds: waited,
  output_tokens_per_second: speed,
});
const usage = {
  models: [
    model("large", 1, 1000, 600, "0.20", [1.2, 48.6]),
    model("small", 2, 3000, 2400, "0.10"),
  ],
  runs: [
    {
      run_id: "run_1",
      run_number: 1,
      thread_id: "thr_1",
      models: [model("small", 1, 1000, 800, "0.04")],
    },
    {
      run_id: "run_2",
      run_number: 2,
      thread_id: "thr_1",
      models: [
        model("large", 1, 1000, 600, "0.20", [1.2, 48.6]),
        model("small", 1, 2000, 1600, "0.06"),
      ],
    },
  ],
};

const child = fixtureThread({
  id: "thr_child",
  origin: "child",
  origin_thread_id: "thr_1",
});

let currentThreads: ReturnType<typeof fixtureThread>[];
let usageRequests: URL[];
let readUsageRuns: (request: Request) => Response | Promise<Response>;
let contextRequests: URL[];

beforeEach(() => {
  currentThreads = [fixtureThread(), child];
  usageRequests = [];
  readUsageRuns = () => Response.json({ items: usage.runs, next_cursor: null });
  contextRequests = [];
  labels = { "a13n.console": "debug" };
  canRun = true;
  toggleBrowser.mockClear();
  toggleDesktop.mockClear();
  cache = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  client = createClient({
    baseUrl: "https://service.example",
    auth: { type: "session" },
    fetch: async (input, init) => {
      const request = new Request(input, init);
      const url = new URL(request.url);
      if (url.pathname.endsWith("/agent"))
        return Response.json(fixtureRunAgent());
      if (url.pathname.endsWith("/usage/runs")) {
        usageRequests.push(url);
        return readUsageRuns(request);
      }
      if (url.pathname.endsWith("/sessions/ses_1/threads"))
        return Response.json(
          fixtureNavigationPage(currentThreads, url.searchParams),
        );
      const thread = currentThreads.find((thread) =>
        url.pathname.endsWith(`/threads/${thread.id}`),
      );
      if (thread) return Response.json(thread);
      if (url.pathname.endsWith("/runs"))
        return Response.json(
          fixtureRunPage([fixtureRun(), fixtureRun({ id: "run_1" })]),
        );
      if (url.pathname.endsWith("/threads"))
        return Response.json({ items: [], next_cursor: null });
      if (url.pathname.endsWith("/usage/context")) {
        contextRequests.push(url);
        return Response.json({
          run_id: "run_2",
          record_id: "record",
          input_tokens: 40000,
          output_tokens: 2000,
          context_window_tokens: 200000,
        });
      }
      if (url.pathname.endsWith("/usage")) {
        usageRequests.push(url);
        const runId = url.searchParams.get("run_id");
        return Response.json({
          models: runId
            ? (usage.runs.find((run) => run.run_id === runId)?.models ?? [])
            : usage.models,
        });
      }
      if (url.pathname.endsWith("/models"))
        return Response.json({
          items: [
            {
              key: "large",
              name: "Large",
              config: { model_name: "claude-opus-5" },
              catalog_ref: { provider: "anthropic", model: "claude-opus-5" },
            },
          ],
          next_cursor: null,
        });
      if (url.pathname.endsWith("/sessions/ses_1"))
        return Response.json({
          id: "ses_1",
          workspace_id: "workspace",
          labels,
          created_by_id: "usr_1",
          last_run_id: "run_2",
          version: 1,
          created_at: "2026-09-20T10:00:00.000Z",
          updated_at: "2026-09-20T10:00:12.000Z",
        });
      return Response.json(fixtureRun({ status: "running" }));
    },
  });
});
afterEach(() => {
  cleanup();
  cache.clear();
  client.close();
});

function Location() {
  const { search } = useLocation();
  return <p>{`level:${search}`}</p>;
}

function show(
  threads: ReturnType<typeof fixtureThread>[],
  path = "/sessions/ses_1/threads/thr_1/runs/run_2",
  section = false,
) {
  currentThreads = threads;
  return render(
    <QueryClientProvider client={cache}>
      <MemoryRouter initialEntries={[path]}>
        <Routes>
          <Route
            path="/sessions/:sessionId/threads/:threadId/runs?/:runId?"
            element={
              <RunCollapseProvider>
                <SessionHeader
                  onToggleBrowser={toggleBrowser}
                  onToggleDesktop={toggleDesktop}
                />
                <Location />
                {section && (
                  <DebugRunSection
                    run={fixtureRun()}
                    thread={fixtureThread()}
                    timeline={fixtureTimeline()}
                    index={1}
                  />
                )}
              </RunCollapseProvider>
            }
          />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

it("identifies the session and switches the level in the URL", async () => {
  show([fixtureThread()]);
  const user = userEvent.setup();
  expect(screen.getByRole("link", { name: /Release Bot/ })).toBeTruthy();
  // The identifier stays one action away instead of leading the header.
  expect(screen.queryByText("ses_1")).toBeNull();
  // How the session started reads the same at both levels.
  expect(await screen.findByText("Debug session · 2 runs")).toBeTruthy();
  // The header reports the followed run's state; stopping belongs to the dock.
  expect(await screen.findByText("state.running")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Stop" })).toBeNull();
  expect(screen.queryByRole("button", { name: "Memory" })).toBeNull();
  expect(screen.getByText("level:")).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Debug" }));
  expect(await screen.findByText("level:?view=debug")).toBeTruthy();
  expect(await screen.findByText("Debug session · 2 runs")).toBeTruthy();
  expect(screen.queryByRole("button", { name: "Memory" })).toBeNull();
  // Chat is written out too: the level a reader chose outlives a reload.
  await user.click(screen.getByRole("button", { name: "Chat" }));
  expect(await screen.findByText("level:?view=chat")).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Session actions" }));
  expect(
    await screen.findByRole("menuitem", { name: "Copy session ID" }),
  ).toBeTruthy();
});

it("opens an application's session in Debug and still offers Chat", async () => {
  labels = {};
  show([fixtureThread()]);
  const user = userEvent.setup();
  expect(await screen.findByText("Started by trigger.input")).toBeTruthy();
  expect(screen.getByText("level:")).toBeTruthy();
  // Only the Debug level collapses runs, so its menu says which level is open.
  await user.click(screen.getByRole("button", { name: "Session actions" }));
  expect(
    await screen.findByRole("menuitem", { name: "Collapse all runs" }),
  ).toBeTruthy();
  await user.keyboard("{Escape}");
  await user.click(screen.getByRole("button", { name: "Chat" }));
  expect(await screen.findByText("level:?view=chat")).toBeTruthy();
});

it("opens a child thread in Debug and still offers Chat", async () => {
  show(
    [fixtureThread(), child],
    "/sessions/ses_1/threads/thr_child/runs/run_2",
  );
  const user = userEvent.setup();
  expect(screen.getByText("level:")).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Chat" }));
  expect(await screen.findByText("level:?view=chat")).toBeTruthy();
});

it("keeps the switch beside the breadcrumb inside a child thread", async () => {
  show(
    [fixtureThread(), child],
    "/sessions/ses_1/threads/thr_child/runs/run_2",
  );
  expect(screen.getByRole("button", { name: "Chat" })).toBeTruthy();
  expect(
    (await screen.findByRole("link", { name: "Root thread" })).getAttribute(
      "href",
    ),
  ).toBe("/workspace/design/sessions/ses_1/threads/thr_1?view=debug");
});

it("collapses and expands every loaded run from the header menu", async () => {
  show(
    [fixtureThread()],
    "/sessions/ses_1/threads/thr_1/runs/run_2?view=debug",
    true,
  );
  const user = userEvent.setup();
  const heading = await screen.findByRole("button", { name: /Run 1/ });
  expect(heading.getAttribute("aria-expanded")).toBe("true");
  await user.click(screen.getByRole("button", { name: "Session actions" }));
  await user.click(
    await screen.findByRole("menuitem", { name: "Collapse all runs" }),
  );
  expect(
    screen.getByRole("button", { name: /Run 1/ }).getAttribute("aria-expanded"),
  ).toBe("false");
  await user.click(screen.getByRole("button", { name: "Session actions" }));
  await user.click(
    await screen.findByRole("menuitem", { name: "Expand all runs" }),
  );
  expect(
    screen.getByRole("button", { name: /Run 1/ }).getAttribute("aria-expanded"),
  ).toBe("true");
});

it("shows the session's spend and breaks it down by model and by run", async () => {
  show(
    [fixtureThread()],
    "/sessions/ses_1/threads/thr_1/runs/run_2?view=debug",
  );
  const user = userEvent.setup();
  await user.click(
    await screen.findByRole("button", { name: "Session usage: $0.30" }),
  );
  const dialog = await screen.findByRole("dialog", { name: "Session usage" });
  expect(await within(dialog).findByText("42k / 200k")).toBeTruthy();
  expect(within(dialog).getByText("21%")).toBeTruthy();
  expect(contextRequests.at(-1)?.searchParams.get("run_id")).toBe("run_2");
  expect(contextRequests.at(-1)?.searchParams.has("thread_id")).toBe(false);
  expect(screen.queryByRole("button", { name: /Context window:/ })).toBeNull();
  // Cached input is part of input, so the rate is weighted by input.
  expect(within(dialog).getByText("3k cached · 75.0% cache hit")).toBeTruthy();
  // The workspace's model decides the logo; an unknown key gets the generic mark.
  const models = within(dialog).getByRole("table", { name: "Usage by model" });
  await waitFor(() =>
    expect(models.querySelector("img")?.getAttribute("src")).toContain(
      "claude-color.svg",
    ),
  );
  expect(models.querySelectorAll("img")).toHaveLength(1);
  const runs = within(dialog).getByRole("table", { name: "Usage by run" });
  const [, first, second, third] = within(runs).getAllByRole("row");
  expect(first!.textContent).toContain("Run 1");
  expect(second!.textContent).toMatch(
    /Run 2large1k60060\.0%101\.2s49 tok\/s\$0\.20/,
  );
  // A Run's second model continues its group under the same label; it was
  // not streamed, so its speed is unknown.
  expect(third!.textContent).toMatch(/^small2k1\.6k80\.0%10——\$0\.06$/);
  expect(
    within(runs).getByRole("link", { name: "Run 2" }).getAttribute("href"),
  ).toBe(
    "/workspace/design/sessions/ses_1/threads/thr_1/runs/run_2?view=debug",
  );
});

it("keeps usage out of Chat", async () => {
  show([fixtureThread()], "/sessions/ses_1/threads/thr_1/runs/run_2?view=chat");
  expect(await screen.findByText("Debug session · 2 runs")).toBeTruthy();
  expect(screen.queryByRole("button", { name: /Session usage/ })).toBeNull();
});

it("uses the latest run of the thread when no run is selected", async () => {
  show([fixtureThread()], "/sessions/ses_1/threads/thr_1?view=debug");
  await userEvent
    .setup()
    .click(await screen.findByRole("button", { name: "Session usage: $0.30" }));
  await screen.findByText("42k / 200k");
  expect(contextRequests.at(-1)?.searchParams.get("thread_id")).toBe("thr_1");
  expect(contextRequests.at(-1)?.searchParams.has("run_id")).toBe(false);
});

it("loads usage pages only on demand and numbers old rows without fetching Run history", async () => {
  const requests: URL[] = [];
  client.close();
  client = createClient({
    baseUrl: "https://test.invalid",
    auth: { type: "session" },
    fetch: async (request) => {
      const url = new URL((request as Request).url),
        path = url.pathname;
      requests.push(url);
      if (path.endsWith("/usage/runs"))
        return Response.json({
          items: url.searchParams.has("cursor")
            ? [{ ...usage.runs[1], run_number: 75 }]
            : [{ ...usage.runs[0], run_number: 42 }],
          next_cursor: url.searchParams.has("cursor") ? null : "next",
        });
      if (path.endsWith("/threads"))
        return Response.json(fixtureNavigationPage([fixtureThread()]));
      if (path.endsWith("/usage"))
        return Response.json({ models: usage.models });
      if (path.endsWith("/models"))
        return Response.json({ items: [], next_cursor: null });
      throw new Error(`Unexpected request ${path}`);
    },
  });
  render(
    <QueryClientProvider client={cache}>
      <MemoryRouter>
        <SessionUsage sessionId="ses_1" />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  const trigger = await screen.findByRole("button", {
    name: "Session usage: $0.30",
  });
  expect(requests.map((url) => url.pathname)).toEqual(["/api/v1/usage"]);
  const user = userEvent.setup();
  await user.click(trigger);
  expect(await screen.findByRole("link", { name: "Run 42" })).toBeTruthy();
  expect(
    requests.filter((url) => url.pathname.endsWith("/usage/runs")),
  ).toHaveLength(1);
  await user.click(screen.getByRole("button", { name: "Load more" }));
  expect(await screen.findByRole("link", { name: "Run 75" })).toBeTruthy();
  expect(screen.getByRole("link", { name: "Run 42" })).toBeTruthy();
  expect(
    requests
      .filter((url) => url.pathname.endsWith("/usage/runs"))
      .map((url) => [
        url.searchParams.get("limit"),
        url.searchParams.get("cursor"),
      ]),
  ).toEqual([
    ["50", null],
    ["50", "next"],
  ]);
  expect(
    requests.some((url) => /\/threads\/[^/]+\/runs$/.test(url.pathname)),
  ).toBe(false);
});

it("does not let Load more interrupt the usage refresh after a Run seals", async () => {
  let releaseRefresh = () => {};
  const refresh = new Promise<void>((resolve) => (releaseRefresh = resolve));
  onTestFinished(() => releaseRefresh());
  const cursors: (string | null)[] = [];
  let refreshSignal: AbortSignal | undefined;
  readUsageRuns = async (request) => {
    const cursor = new URL(request.url).searchParams.get("cursor");
    cursors.push(cursor);
    if (cursor)
      return Response.json({ items: [usage.runs[0]], next_cursor: null });
    if (cursors.length === 1)
      return Response.json({ items: [usage.runs[1]], next_cursor: "next" });
    refreshSignal = request.signal;
    await refresh;
    return Response.json({
      items: [
        { ...usage.runs[1], models: [model("large", 2, 2000, 600, "0.42")] },
      ],
      next_cursor: "next",
    });
  };
  const run = fixtureRun({ status: "running", sealed_at: null });
  const thread = fixtureThread({ current_run_id: run.id, last_run_id: null });
  applyThreadState(cache, "workspace", {
    thread,
    current_run: run,
    last_run: null,
    entries: [],
  });
  render(
    <QueryClientProvider client={cache}>
      <MemoryRouter>
        <SessionUsage sessionId="ses_1" />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  const user = userEvent.setup();
  await user.click(
    await screen.findByRole("button", { name: "Session usage: $0.30" }),
  );
  await screen.findByRole("link", { name: "Run 2" });
  const loadMore = screen.getByRole("button", { name: "Load more" });

  applyThreadState(cache, "workspace", {
    thread: {
      ...thread,
      current_run_id: null,
      last_run_id: run.id,
      version: thread.version + 1,
    },
    current_run: null,
    last_run: fixtureRun({ version: run.version + 1 }),
    entries: [],
  });
  await waitFor(() => expect(refreshSignal).toBeDefined());
  await user.click(loadMore);
  expect(refreshSignal?.aborted).toBe(false);
  expect(loadMore).toHaveProperty("disabled", true);
  expect(cursors).toEqual([null, null]);

  releaseRefresh();
  const table = screen.getByRole("table", { name: "Usage by run" });
  await within(table).findByText("$0.42");
  expect(loadMore).toHaveProperty("disabled", false);
  await user.click(loadMore);
  await within(table).findByRole("link", { name: "Run 1" });
  expect(cursors).toEqual([null, null, "next"]);
});

it("keeps loaded thread names and order while the next usage page resolves new names", async () => {
  const threads = ["first", "second", "third"].map((id, index) =>
    fixtureThread({ id, created_at: `2026-09-21T10:00:0${index}Z` }),
  );
  const names: string[][] = [];
  let finishNames!: (response: Response) => void;
  const pendingNames = new Promise<Response>((resolve) => {
    finishNames = resolve;
  });
  client.close();
  client = createClient({
    baseUrl: "https://test.invalid",
    auth: { type: "session" },
    fetch: async (request) => {
      const url = new URL((request as Request).url);
      if (url.pathname.endsWith("/usage/runs")) {
        const loaded = url.searchParams.has("cursor")
          ? [threads[2]!]
          : threads.slice(0, 2);
        return Response.json({
          items: loaded.map((thread) => ({
            ...usage.runs[0],
            run_id: `run_${thread.id}`,
            thread_id: thread.id,
            run_number: 1,
          })),
          next_cursor: url.searchParams.has("cursor") ? null : "next",
        });
      }
      if (url.pathname.endsWith("/threads")) {
        const ids = url.searchParams.getAll("thread_id");
        names.push(ids);
        if (ids.includes("third")) return pendingNames;
        return Response.json(fixtureNavigationPage(threads, url.searchParams));
      }
      if (url.pathname.endsWith("/usage"))
        return Response.json({ models: usage.models });
      if (url.pathname.endsWith("/models"))
        return Response.json({ items: [], next_cursor: null });
      throw new Error(`Unexpected request ${url.pathname}`);
    },
  });
  render(
    <QueryClientProvider client={cache}>
      <MemoryRouter>
        <SessionUsage sessionId="ses_1" />
      </MemoryRouter>
    </QueryClientProvider>,
  );
  const user = userEvent.setup();
  await user.click(
    await screen.findByRole("button", { name: "Session usage: $0.30" }),
  );
  const first = await screen.findByText("Thread 1");
  const second = await screen.findByText("Thread 2");
  await user.click(screen.getByRole("button", { name: "Load more" }));
  await waitFor(() => expect(names).toEqual([["first", "second"], ["third"]]));
  expect(screen.getByText("Thread 1")).toBe(first);
  expect(screen.getByText("Thread 2")).toBe(second);
  expect(screen.queryByText("Thread")).toBeNull();
  finishNames(
    Response.json(
      fixtureNavigationPage(
        threads,
        new URLSearchParams({ thread_id: "third" }),
      ),
    ),
  );
  await screen.findByText("Thread 3");
  const table = screen.getByRole("table", { name: "Usage by run" });
  expect(
    within(table)
      .getAllByRole("link")
      .map((link) => link.getAttribute("href")),
  ).toEqual(
    threads.map(
      (thread) =>
        `/workspace/design/sessions/ses_1/threads/${thread.id}/runs/run_${thread.id}?view=debug`,
    ),
  );
});

it("exposes compact named Browser and Desktop actions independently of Run status", async () => {
  show([fixtureThread({ current_run_id: null })]);
  const user = userEvent.setup();
  const desktop = await screen.findByRole("button", { name: "Desktop" });
  const browser = screen.getByRole("button", { name: "Browser" });
  expect(desktop.textContent).toBe("");
  expect(browser.textContent).toBe("");
  await user.click(desktop);
  await user.click(browser);
  expect(toggleDesktop).toHaveBeenCalledOnce();
  expect(toggleBrowser).toHaveBeenCalledOnce();
});

it.each(["child", "external", "archived", "permission"])(
  "withholds Desktop for %s Threads",
  async (kind) => {
    if (kind === "external") labels = {};
    if (kind === "permission") canRun = false;
    show([
      fixtureThread({
        ...(kind === "child" ? { origin: "child" as const } : {}),
        ...(kind === "archived" ? { archived_at: "2026-11-01T00:00:00Z" } : {}),
      }),
    ]);
    await screen.findByRole("button", { name: "Browser" });
    expect(screen.queryByRole("button", { name: "Desktop" })).toBeNull();
  },
);
