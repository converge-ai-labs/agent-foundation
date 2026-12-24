import {
  fireEvent,
  act,
  cleanup,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter } from "react-router";
import { ApiError } from "../../service-client";
import { afterEach, expect, it, vi } from "vitest";
import type { Schema } from "../../shared/api";
import { TraceDetail } from "./detail";
import { TracesPage } from "./page";
import { UNKNOWN } from "../../shared/unknown";
import { mockIntersections } from "../../../tests/intersection-observer";
const intersect = mockIntersections();

const http = vi.hoisted(() => ({
  GET: vi.fn(),
  POST: vi.fn(),
  can: vi.fn(() => false),
}));
vi.mock("../../auth/context", () => ({
  useClient: () => ({ http, workspace: () => http }),
}));
vi.mock("../../layout/workspace", () => ({
  useWorkspace: () => ({
    workspace: { id: "ws_test" },
    basePath: "/workspaces/test",
    can: http.can,
  }),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, options?: Record<string, string>) =>
      (options?.defaultValue ?? key).replace(
        /{{(\w+)}}/g,
        (_, name) => options?.[name] ?? "",
      ),
    i18n: { resolvedLanguage: "en" },
  }),
}));
const caches: QueryClient[] = [];
afterEach(() => {
  cleanup();
  caches.forEach((cache) => cache.clear());
  caches.length = 0;
  vi.resetAllMocks();
  vi.useRealTimers();
});
/** The list applies edited filters after a 350 ms pause; fake time skips it. */
function typingUser() {
  vi.useFakeTimers({ shouldAdvanceTime: true });
  return userEvent.setup({ advanceTimers: vi.advanceTimersByTime });
}
const pause = () => act(() => vi.advanceTimersByTimeAsync(350));
function mount(element: React.ReactNode, entry = "/", staleTime = 0) {
  const cache = new QueryClient({
    defaultOptions: { queries: { retry: false, staleTime } },
  });
  caches.push(cache);
  render(
    <QueryClientProvider client={cache}>
      <MemoryRouter initialEntries={[entry]}>{element}</MemoryRouter>
    </QueryClientProvider>,
  );
  return cache;
}
function response(value: unknown) {
  return { data: value, response: new Response() };
}
function observation(id: string, parent: string | null = null): Schema["Span"] {
  return {
    trace_id: "trace-1",
    id,
    parent_id: parent,
    kind: "agent",
    name: id,
    started_at: "2026-09-11T00:00:00Z",
    ended_at: null,
    status: "error",
    status_message: "Diagnostic reason",
    level: "error",
    model: "model-version",
    usage: { input: 0, total: 3506 },
    cost_usd: null,
    input: null,
    output: null,
    attributes: { diagnostic: true },
    resource_attributes: { "service.name": "service" },
    scope: { name: "library", version: "1" },
    events: [],
    links: [],
    source_url: null,
  };
}
/** A trace root: it carries the correlation the Service stamps on every span. */
function trace(): Schema["Span"] {
  return {
    ...observation("root"),
    source_url: "https://trace.example/trace-1",
    attributes: {
      "a13n.observation.metadata.organization_id": "org",
      "a13n.observation.metadata.workspace_id": "ws_test",
      "a13n.observation.metadata.session_id": "session",
      "a13n.observation.metadata.service_run_id": "run",
      "a13n.observation.metadata.run_attempt_id": "attempt",
      "a13n.observation.session.id": "thread",
    },
  };
}
const descriptor: Schema["TraceBackend"] = {
  type: "langfuse",
  queryable_since: null,
};
const isBackend = (path: string) => path.endsWith("/trace-backend");
const isSpans = (path: string) => path.endsWith("/spans");
const isSpan = (path: string) => path.endsWith("/spans/{span_id}");

function overview(value: Schema["Span"]): Schema["SpanOverview"] {
  const {
    trace_id,
    id,
    parent_id,
    name,
    kind,
    status,
    level,
    started_at,
    ended_at,
    model,
    cost_usd,
  } = value;
  return {
    view: "overview",
    trace_id,
    id,
    parent_id,
    name,
    kind,
    status,
    level,
    started_at,
    ended_at,
    model,
    cost_usd,
  };
}

function overviewResponse(
  items: Schema["Span"][],
  next_cursor: string | null = null,
) {
  return response({ items: items.map(overview), next_cursor });
}

it("loads the overview alongside the root and fetches full content only for the selected child", async () => {
  const user = userEvent.setup();
  let releaseRoot = () => {};
  let releaseChild = () => {};
  const rootReady = new Promise<void>((resolve) => (releaseRoot = resolve));
  const childReady = new Promise<void>((resolve) => (releaseChild = resolve));
  const child = {
    ...observation("child", "root"),
    name: "Full observation name ".repeat(20),
    input: "Private child input",
    output: "Private child output",
  };
  http.GET.mockImplementation(async (path, options) => {
    if (isBackend(path)) return response(descriptor);
    if (isSpans(path)) {
      expect(options.params.query).toMatchObject({
        view: "overview",
        limit: 50,
      });
      return overviewResponse([child]);
    }
    if (isSpan(path)) {
      await childReady;
      return response(child);
    }
    await rootReady;
    return response(trace());
  });
  mount(<TraceDetail traceId="trace-1" />);
  await waitFor(() =>
    expect(http.GET.mock.calls.some(([path]) => isSpans(path))).toBe(true),
  );
  expect(screen.queryByRole("treeitem")).toBeNull();
  expect(http.GET.mock.calls.some(([path]) => isSpan(path))).toBe(false);
  releaseRoot();
  await user.click(
    await screen.findByRole("treeitem", { name: /Full observation name/ }),
  );
  await waitFor(() =>
    expect(http.GET).toHaveBeenCalledWith(
      "/api/v1/traces/{trace_id}/spans/{span_id}",
      expect.objectContaining({
        params: { path: { trace_id: "trace-1", span_id: "child" } },
      }),
    ),
  );
  const panel = within(await screen.findByRole("complementary"));
  expect(panel.getByText(child.name.trim())).toBeTruthy();
  expect(panel.queryByText("Private child input")).toBeNull();
  releaseChild();
  expect(await panel.findByText("Private child input")).toBeTruthy();
  expect(panel.getByText("Private child output")).toBeTruthy();
  await user.click(screen.getByRole("treeitem", { name: /^root/ }));
  await waitFor(() =>
    expect(screen.queryByText("Private child input")).toBeNull(),
  );
  expect(http.GET.mock.calls.filter(([path]) => isSpan(path))).toHaveLength(1);
});

it("resets visible content and raw mode when switching cached observations", async () => {
  const user = userEvent.setup();
  const input = Array.from({ length: 12 }, (_, index) => ({
    role: "user",
    content: `Retained message ${index}`,
  }));
  const children = ["first-child", "second-child"].map((id) => ({
    ...observation(id, "root"),
    input,
  }));
  http.GET.mockImplementation(async (path, options) => {
    if (isBackend(path)) return response(descriptor);
    if (isSpans(path)) return overviewResponse(children);
    if (isSpan(path))
      return response(
        children.find((child) => child.id === options.params.path.span_id),
      );
    return response(trace());
  });
  const cache = mount(<TraceDetail traceId="trace-1" />);
  cache.setQueryDefaults(["trace-observation"], { staleTime: Infinity });
  await user.click(
    await screen.findByRole("treeitem", { name: /^first-child/ }),
  );
  await screen.findByText("Retained message 0");
  intersect(document.querySelector('[data-content-chunk="11"]')!, true);
  intersect(document.querySelector('[data-content-chunk="0"]')!, false);
  expect(screen.getByText("Retained message 11")).toBeTruthy();
  const scroll = screen
    .getByText("Retained message 11")
    .closest("aside")!
    .querySelector<HTMLElement>(".a13n-scrollbar")!;
  scroll.style.overflowY = "auto";
  scroll.scrollTop = 2000;
  await user.click(screen.getByRole("treeitem", { name: /^second-child/ }));
  await screen.findByText("Retained message 0");
  expect(screen.queryByText("Retained message 11")).toBeNull();
  expect(scroll.scrollTop).toBe(0);
  await user.click(screen.getByRole("button", { name: "Raw JSON" }));
  expect(screen.getByRole("button", { name: "Preview" })).toBeTruthy();
  await user.click(screen.getByRole("treeitem", { name: /^first-child/ }));
  await screen.findByText("Retained message 0");
  expect(screen.getByRole("button", { name: "Raw JSON" })).toBeTruthy();
  expect(http.GET.mock.calls.filter(([path]) => isSpan(path))).toHaveLength(2);
});

it("retries a selected observation failure without losing the loaded call tree", async () => {
  const user = userEvent.setup();
  let fail = true;
  const child = { ...observation("child", "root"), input: "Recovered input" };
  http.GET.mockImplementation(async (path) => {
    if (isBackend(path)) return response(descriptor);
    if (isSpans(path)) return overviewResponse([child]);
    if (isSpan(path)) {
      if (fail) throw new Error("Observation temporarily unavailable");
      return response(child);
    }
    return response(trace());
  });
  mount(<TraceDetail traceId="trace-1" />);
  await user.click(await screen.findByRole("treeitem", { name: /^child/ }));
  await screen.findByText("Observation temporarily unavailable");
  expect(screen.getAllByRole("treeitem")).toHaveLength(2);
  fail = false;
  await user.click(screen.getByRole("button", { name: "Reload" }));
  await screen.findByText("Recovered input");
});

it("hides cached observation content and the trace when detail access is revoked", async () => {
  const user = userEvent.setup();
  let revoked = false;
  const child = {
    ...observation("child", "root"),
    input: "Private cached input",
  };
  http.GET.mockImplementation(async (path) => {
    if (isBackend(path)) return response(descriptor);
    if (isSpans(path)) return overviewResponse([child]);
    if (isSpan(path)) {
      if (revoked)
        throw new ApiError(403, "forbidden", "Access revoked", {}, null);
      return response(child);
    }
    return response(trace());
  });
  const cache = mount(<TraceDetail traceId="trace-1" />);
  await user.click(await screen.findByRole("treeitem", { name: /^child/ }));
  await screen.findByText("Private cached input");
  revoked = true;
  await act(() => cache.invalidateQueries({ queryKey: ["trace-observation"] }));
  await screen.findByText("Access revoked");
  expect(screen.queryByText("Private cached input")).toBeNull();
  expect(screen.queryByRole("treeitem")).toBeNull();
  expect(screen.queryByRole("link", { name: "View run" })).toBeNull();
});

it("searches identifiers automatically and preserves empty-page continuation", async () => {
  const user = typingUser();
  http.GET.mockImplementation(async (path, options) =>
    isSpans(path)
      ? response({ items: [], next_cursor: null })
      : response(
          isBackend(path)
            ? descriptor
            : options.params.query.cursor
              ? { items: [trace()], next_cursor: null }
              : { items: [], next_cursor: "next" },
        ),
  );
  mount(<TracesPage />);
  await screen.findByText("No traces in this range");
  await user.click(screen.getByRole("button", { name: "Next" }));
  await screen.findByRole("link", { name: /root/ }, { timeout: 3000 });
  const search = screen.getByRole("searchbox", { name: "Search by ID" });
  await user.type(search, "thread_abc");
  await pause();
  await waitFor(() =>
    expect(http.GET).toHaveBeenLastCalledWith(
      expect.stringContaining("/traces"),
      expect.objectContaining({
        params: expect.objectContaining({
          query: expect.objectContaining({
            thread_id: "thread_abc",
            run_id: undefined,
            session_id: undefined,
            cursor: undefined,
          }),
        }),
      }),
    ),
  );
  await user.clear(search);
  await user.type(search, "sess_123");
  await pause();
  await waitFor(() =>
    expect(http.GET).toHaveBeenLastCalledWith(
      expect.stringContaining("/traces"),
      expect.objectContaining({
        params: expect.objectContaining({
          query: expect.objectContaining({
            session_id: "sess_123",
            thread_id: undefined,
            run_id: undefined,
          }),
        }),
      }),
    ),
  );
  await user.clear(search);
  await user.type(search, "run_xyz");
  await pause();
  await waitFor(() =>
    expect(http.GET).toHaveBeenLastCalledWith(
      expect.stringContaining("/traces"),
      expect.objectContaining({
        params: expect.objectContaining({
          query: expect.objectContaining({
            thread_id: undefined,
            run_id: "run_xyz",
          }),
        }),
      }),
    ),
  );
});

it("filters by attributes picked from the listed traces", async () => {
  const user = typingUser();
  const root = {
    ...trace(),
    attributes: { ...trace().attributes, scenario: "review", synthetic: true },
  };
  http.GET.mockImplementation(async (path) =>
    isSpans(path)
      ? response({ items: [], next_cursor: null })
      : response(
          isBackend(path) ? descriptor : { items: [root], next_cursor: null },
        ),
  );
  mount(<TracesPage />);
  await screen.findByRole("link", { name: /root/ }, { timeout: 3000 });
  await user.click(screen.getByRole("button", { name: "Metadata" }));
  await user.click(screen.getByRole("combobox", { name: "Metadata key 1" }));
  // Service correlation is searched by ID, so only the other attributes are offered.
  expect(
    (await screen.findAllByRole("option")).map((item) => item.textContent),
  ).toEqual(["scenario", "synthetic"]);
  await user.click(screen.getByRole("option", { name: "scenario" }));
  await user.type(
    screen.getByRole("textbox", { name: "Metadata value 1" }),
    "review",
  );
  await user.click(screen.getByRole("button", { name: "Add filter" }));
  await user.click(screen.getByRole("combobox", { name: "Metadata key 2" }));
  await user.click(await screen.findByRole("option", { name: "synthetic" }));
  await user.type(
    screen.getByRole("textbox", { name: "Metadata value 2" }),
    "true",
  );
  await pause();
  await waitFor(() =>
    expect(http.GET).toHaveBeenCalledWith(
      expect.stringContaining("/traces"),
      expect.objectContaining({
        params: expect.objectContaining({
          query: expect.objectContaining({
            limit: 25,
            attribute: ["scenario:review", "synthetic:true"],
          }),
        }),
      }),
    ),
  );
  await user.click(screen.getByRole("button", { name: "Remove filter 1" }));
  await pause();
  await waitFor(() =>
    expect(http.GET).toHaveBeenCalledWith(
      expect.stringContaining("/traces"),
      expect.objectContaining({
        params: expect.objectContaining({
          query: expect.objectContaining({
            limit: 25,
            attribute: ["synthetic:true"],
          }),
        }),
      }),
    ),
  );
});

it("does not call the backend data routes when query is disabled", async () => {
  http.GET.mockResolvedValue(response({ type: null, queryable_since: null }));
  mount(<TracesPage />);
  await screen.findByText("Trace query disabled");
  expect(http.GET).toHaveBeenCalledTimes(1);
});

it("distinguishes a configured but unavailable backend", async () => {
  http.GET.mockImplementation(async (path) => {
    if (isBackend(path)) return response(descriptor);
    throw new ApiError(503, "unavailable", "Unavailable", {}, null);
  });
  mount(<TracesPage />);
  await screen.findByText("Trace query unavailable");
  expect(screen.queryByText("Trace query disabled")).toBeNull();
});

it.each([
  ["session_id", "sess_linked"],
  ["thread_id", "thread_linked"],
  ["run_id", "run_linked"],
])("opens filtered by a linked %s", async (filter, id) => {
  http.GET.mockImplementation(async (path) =>
    response(isBackend(path) ? descriptor : { items: [], next_cursor: null }),
  );
  mount(<TracesPage />, `/?${filter}=${id}`);
  await screen.findByText("No traces in this range");
  expect(
    screen.getByRole("searchbox", { name: "Search by ID" }),
  ).toHaveProperty("value", id);
  expect(http.GET).toHaveBeenCalledWith(
    "/api/v1/traces",
    expect.objectContaining({
      params: expect.objectContaining({
        query: expect.objectContaining({
          session_id: undefined,
          thread_id: undefined,
          run_id: undefined,
          [filter]: id,
        }),
      }),
    }),
  );
});

it("preserves a short linked Run window when opening and applying its time filter", async () => {
  const user = userEvent.setup();
  http.GET.mockImplementation(async (path) =>
    response(isBackend(path) ? descriptor : { items: [], next_cursor: null }),
  );
  const params = new URLSearchParams({
    run_id: "run_short",
    from: "2026-10-21T20:40:51.802025+08:00",
    to: "2026-10-21T12:40:54.600Z",
  });
  mount(<TracesPage />, `/?${params}`);
  await screen.findByText("No traces in this range");
  const expected = expect.objectContaining({
    params: expect.objectContaining({
      query: expect.objectContaining({
        run_id: "run_short",
        started_after: "2026-10-21T12:40:51.802Z",
        started_before: "2026-10-21T12:40:54.600Z",
      }),
    }),
  });
  expect(http.GET).toHaveBeenCalledWith("/api/v1/traces", expected);
  await user.click(screen.getByRole("button", { name: /Time range:/ }));
  expect(screen.queryByRole("alert")).toBeNull();
  // Even opening a nested field and accepting it without edits must preserve milliseconds.
  await user.click(screen.getByRole("button", { name: "Start time" }));
  const field = within(screen.getByRole("dialog", { name: "Start time" }));
  expect(field.getByRole("combobox", { name: "Second" })).toBeTruthy();
  await user.click(field.getByRole("button", { name: "Apply" }));
  await waitFor(() =>
    expect(screen.queryByRole("dialog", { name: "Start time" })).toBeNull(),
  );
  await user.click(screen.getByRole("button", { name: "Apply" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  await user.click(screen.getByRole("button", { name: "Refresh" }));
  await waitFor(() =>
    expect(
      http.GET.mock.calls.filter(([path]) => path === "/api/v1/traces").length,
    ).toBeGreaterThan(1),
  );
  for (const [path, options] of http.GET.mock.calls)
    if (path === "/api/v1/traces") expect(options).toEqual(expected);
});

it.each([
  ["equal", "2026-10-21T12:40:51Z"],
  ["over 31 days", "2026-11-22T12:40:51Z"],
])(
  "falls back to the default window for an invalid %s linked range",
  async (_, to) => {
    http.GET.mockImplementation(async (path) =>
      response(isBackend(path) ? descriptor : { items: [], next_cursor: null }),
    );
    const params = new URLSearchParams({
      run_id: "run_linked",
      from: "2026-10-21T12:40:51Z",
      to,
    });
    mount(<TracesPage />, `/?${params}`);
    await screen.findByText("No traces in this range");
    expect(
      screen.getByRole("button", { name: "Time range: Last 24 hours" }),
    ).toBeTruthy();
    for (const [path, options] of http.GET.mock.calls) {
      if (path !== "/api/v1/traces") continue;
      const query = options.params.query;
      expect(query.run_id).toBe("run_linked");
      expect(
        Date.parse(query.started_before) - Date.parse(query.started_after),
      ).toBe(86_400_000);
    }
  },
);

it("names the backend and how far back it finds traces", async () => {
  http.GET.mockImplementation(async (path) =>
    response(
      isBackend(path)
        ? { type: "logfire", queryable_since: "2026-08-24T00:00:00Z" }
        : { items: [], next_cursor: null },
    ),
  );
  mount(<TracesPage />);
  const chip = await screen.findByTitle(/^Queryable since /);
  expect(chip.textContent).toBe("by Logfire");
});

it("loads separate observation pages, deduplicates the root, and retains pagination after an empty page and retry", async () => {
  const user = userEvent.setup();
  let fail = true;
  http.GET.mockImplementation(async (path, options) => {
    if (isBackend(path)) return response(descriptor);
    if (isSpan(path)) return response(observation("child", "parent"));
    if (!isSpans(path)) return response(trace());
    expect(options.params.query.view).toBe("overview");
    const cursor = options.params.query.cursor;
    if (!cursor)
      return overviewResponse(
        [observation("child", "parent"), observation("root")],
        "empty",
      );
    if (cursor === "empty")
      return response({ items: [], next_cursor: "parent" });
    if (fail) {
      fail = false;
      throw new Error("Temporary page failure");
    }
    return overviewResponse([observation("parent", "root")]);
  });
  mount(<TraceDetail traceId="trace-1" />);
  await screen.findByRole("treeitem", { name: /child/ });
  expect(screen.getAllByRole("treeitem", { name: /^root/ })).toHaveLength(1);
  expect(screen.queryByText("Attempt outcome")).toBeNull();
  expect(screen.getByText("Loaded cost")).toBeTruthy();
  expect(
    screen.getByRole("link", { name: "View run" }).getAttribute("href"),
  ).toContain(
    "/workspaces/test/sessions/session/threads/thread/runs/run?view=debug",
  );
  await user.click(
    screen.getByRole("button", { name: "Load more observations" }),
  );
  await waitFor(() =>
    expect(
      (
        screen.getByRole("button", {
          name: "Load more observations",
        }) as HTMLButtonElement
      ).disabled,
    ).toBe(false),
  );
  await user.click(
    screen.getByRole("button", { name: "Load more observations" }),
  );
  await screen.findByText("Temporary page failure");
  await user.click(screen.getByRole("button", { name: "Reload" }));
  await screen.findByRole("treeitem", { name: /^parent/ });
  expect(
    screen.queryByRole("button", { name: "Load more observations" }),
  ).toBeNull();
  const labels = screen.getAllByRole("treeitem").map((row) => row.textContent);
  expect(labels.findIndex((label) => label?.startsWith("parent"))).toBeLessThan(
    labels.findIndex((label) => label?.startsWith("child")),
  );
  await user.click(screen.getByRole("treeitem", { name: /^child/ }));
  const panel = within(await screen.findByRole("complementary"));
  expect(await panel.findByText("Diagnostic reason")).toBeTruthy();
  expect(panel.getByText("Model")).toBeTruthy();
  expect(panel.getAllByText(/model-version/).length).toBeGreaterThan(0);
  expect(panel.getAllByText("Error")).toHaveLength(2);
  expect(panel.getByText("Telemetry status")).toBeTruthy();
  expect(panel.getAllByText(UNKNOWN).length).toBeGreaterThan(0);
  for (const name of ["Resource attributes", "Scope", "Events", "Links"])
    expect(panel.getByRole("button", { name })).toBeTruthy();
});

it("links to the provider session and selected observation and shows its diagnostics", async () => {
  const user = userEvent.setup();
  const root = {
    ...trace(),
    session_url: "https://trace.example/sessions/thread",
  };
  const child = {
    ...observation("chat", root.id),
    source_url: `${root.source_url}?observation=chat`,
    time_to_first_token_seconds: 0.245,
    environment: "staging",
    release: "2026.12",
    tags: ["revision"],
  };
  http.GET.mockImplementation(async (path) => {
    if (isBackend(path)) return response(descriptor);
    if (isSpan(path)) return response(child);
    if (isSpans(path)) return overviewResponse([child]);
    return response(root);
  });
  mount(<TraceDetail traceId="trace-1" />);
  expect(
    (
      await screen.findByRole("link", { name: "View session in Langfuse" })
    ).getAttribute("href"),
  ).toBe(root.session_url);
  await user.click(await screen.findByRole("treeitem", { name: /^chat/ }));
  const panel = within(await screen.findByRole("complementary"));
  const link = await panel.findByRole("link", { name: "View in Langfuse" });
  expect(link.getAttribute("href")).toBe(child.source_url);
  expect(link.getAttribute("rel")).toBe("noopener noreferrer");
  for (const text of ["TTFT", "245 ms", "staging", "2026.12", "revision"])
    expect(panel.getByText(text)).toBeTruthy();
});

it("keeps Run navigation local and labels the external Logfire destination", async () => {
  const type = "logfire";
  http.GET.mockImplementation(async (path) =>
    response(
      isBackend(path)
        ? { ...descriptor, type }
        : isSpans(path)
          ? { items: [], next_cursor: null }
          : trace(),
    ),
  );
  mount(<TraceDetail traceId="trace-1" />);
  const backend = await screen.findByRole("link", {
    name: "View in Logfire",
  });
  const run = screen.getByRole("link", { name: "View run" });
  expect(run.getAttribute("href")).toBe(
    "/workspaces/test/sessions/session/threads/thread/runs/run?view=debug",
  );
  expect(run.getAttribute("target")).toBeNull();
  expect(backend.getAttribute("href")).toBe(trace().source_url);
  expect(backend.getAttribute("target")).toBe("_blank");
  expect(backend.getAttribute("rel")).toBe("noopener noreferrer");
  expect(
    document.getElementById(backend.getAttribute("aria-describedby")!)
      ?.textContent,
  ).toBe("Opens in a new tab");
  run.focus();
  await userEvent.setup().tab();
  expect(document.activeElement).toBe(backend);
});

it("omits the backend action when the source is unavailable", async () => {
  const source_url = null;
  http.GET.mockImplementation(async (path) =>
    response(
      isBackend(path)
        ? descriptor
        : isSpans(path)
          ? { items: [], next_cursor: null }
          : { ...trace(), source_url, session_url: "javascript:alert(1)" },
    ),
  );
  mount(<TraceDetail traceId="trace-1" />);
  await screen.findByRole("link", { name: "View run" });
  await waitFor(() =>
    expect(http.GET).toHaveBeenCalledWith(
      "/api/v1/trace-backend",
      expect.anything(),
    ),
  );
  expect(screen.queryByRole("link", { name: /View (session )?in/ })).toBeNull();
});

it("derives the correlation from the root without reading the run", async () => {
  const user = userEvent.setup();
  http.GET.mockImplementation(async (path) =>
    response(
      isBackend(path)
        ? descriptor
        : isSpans(path)
          ? { items: [], next_cursor: null }
          : trace(),
    ),
  );
  mount(<TraceDetail traceId="trace-1" />);
  await screen.findByRole("link", { name: "View run" });
  await user.click(screen.getByRole("tab", { name: "Metadata" }));
  await user.click(screen.getByRole("button", { name: "Correlation" }));
  for (const [key, value] of [
    ["session_id", "session"],
    ["thread_id", "thread"],
    ["run_id", "run"],
  ]) {
    const row = screen.getByText(key).parentElement;
    expect(row && within(row).getByText(value)).toBeTruthy();
  }
  expect(
    http.GET.mock.calls.some(([path]) => String(path).includes("/runs/")),
  ).toBe(false);
});

it("offers no run link when the root does not name the run's session", async () => {
  const root = trace();
  delete root.attributes["a13n.observation.metadata.session_id"];
  http.GET.mockImplementation(async (path) =>
    response(
      isBackend(path)
        ? descriptor
        : isSpans(path)
          ? { items: [], next_cursor: null }
          : root,
    ),
  );
  mount(<TraceDetail traceId="trace-1" />);
  await screen.findByRole("link", { name: "View in Langfuse" });
  expect(screen.queryByRole("link", { name: "View run" })).toBeNull();
});

it("hides cached detail after observation authorization is revoked", async () => {
  const user = userEvent.setup();
  http.GET.mockImplementation(async (path, options) => {
    if (isBackend(path)) return response(descriptor);
    if (!isSpans(path)) return response(trace());
    if (options.params.query.cursor)
      throw new ApiError(404, "trace_not_found", "Trace not found", {}, null);
    return overviewResponse([observation("private-child")], "next");
  });
  mount(<TraceDetail traceId="trace-1" />);
  await screen.findByRole("treeitem", { name: /private-child/ });
  await user.click(
    screen.getByRole("button", { name: "Load more observations" }),
  );
  await screen.findByText("Trace not found");
  expect(screen.queryByRole("treeitem", { name: /private-child/ })).toBeNull();
  expect(screen.queryByRole("link", { name: "View run" })).toBeNull();
});

it("shows a loaded cost subtotal until pagination succeeds, without counting the root twice", async () => {
  const user = userEvent.setup();
  const root = { ...trace(), cost_usd: "0.1" };
  let fail = true;
  http.GET.mockImplementation(async (path, options) => {
    if (isBackend(path)) return response(descriptor);
    if (!isSpans(path)) return response(root);
    if (!options.params.query.cursor)
      return overviewResponse(
        [root, { ...observation("chat", "root"), cost_usd: "0.2" }],
        "next",
      );
    if (fail) {
      fail = false;
      throw new Error("Cost page failed");
    }
    return overviewResponse([
      { ...observation("chat", "root"), cost_usd: "0.2" },
      { ...observation("later", "root"), cost_usd: "0.05" },
    ]);
  });
  mount(<TraceDetail traceId="trace-1" />);
  await screen.findByText("$0.30");
  expect(screen.getByText("Loaded cost")).toBeTruthy();
  expect(screen.queryByText("Cost")).toBeNull();
  await user.click(
    screen.getByRole("button", { name: "Load more observations" }),
  );
  await screen.findByText("Cost page failed");
  expect(screen.getByText("Loaded cost")).toBeTruthy();
  expect(screen.getByText("$0.30")).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Reload" }));
  await screen.findByText("Cost");
  expect(screen.getByText("$0.35")).toBeTruthy();
});

it("shows seconds, normalized levels and paginated aggregate cost in the list", async () => {
  const root = {
    ...trace(),
    level: "default",
    cost_usd: "0.1",
    ended_at: "2026-09-11T00:00:02.5Z",
    input: { content: [{ type: "text", text: "Input preview" }] },
    output: "Output preview",
  };
  http.GET.mockImplementation(async (path, options) => {
    if (isBackend(path)) return response(descriptor);
    if (!isSpans(path)) return response({ items: [root], next_cursor: null });
    expect(options.params.query).toMatchObject({
      view: "overview",
      limit: 100,
    });
    if (!options.params.query.cursor)
      return overviewResponse(
        [root, { ...observation("chat"), cost_usd: "0.2" }],
        "empty",
      );
    if (options.params.query.cursor === "empty")
      return response({ items: [], next_cursor: "last" });
    return overviewResponse([
      { ...observation("chat"), cost_usd: "0.2" },
      { ...observation("tool"), cost_usd: "0.05" },
    ]);
  });
  mount(<TracesPage />);
  await screen.findByText("$0.35");
  expect(screen.getByText("2.50 s")).toBeTruthy();
  expect(screen.getByText("Info")).toBeTruthy();
  expect(
    screen.getAllByRole("columnheader").map((cell) => cell.textContent?.trim()),
  ).toEqual(["Trace", "Run", "Level", "Duration", "Cost", "Started"]);
  expect(
    screen.getByRole("link", { name: "run" }).getAttribute("href"),
  ).toContain("/workspaces/test/sessions/session/threads/thread/runs/run");
  expect(screen.queryByText("Root status")).toBeNull();
  expect(screen.queryByText("Severity")).toBeNull();
  expect(screen.queryByText(/USD|Unavailable/)).toBeNull();
  expect(http.GET).toHaveBeenCalledWith(
    "/api/v1/traces",
    expect.objectContaining({
      params: expect.objectContaining({
        query: expect.objectContaining({ limit: 25 }),
      }),
    }),
  );
  expect(
    http.GET.mock.calls.some(([path]) => String(path).includes("/runs/")),
  ).toBe(false);
});

it("hides the list after a cost read reports revoked access", async () => {
  http.GET.mockImplementation(async (path) => {
    if (isBackend(path)) return response(descriptor);
    if (isSpans(path))
      throw new ApiError(404, "trace_not_found", "Trace not found", {}, null);
    return response({ items: [trace()], next_cursor: null });
  });
  mount(<TracesPage />);
  await screen.findByText("Trace not found");
  expect(screen.queryByRole("table")).toBeNull();
});

it("bounds list cost concurrency and stops pending reads when leaving the list", async () => {
  const pending: { signal: AbortSignal; finish: () => void }[] = [];
  http.GET.mockImplementation(async (path, options) => {
    if (isBackend(path)) return response(descriptor);
    if (!isSpans(path))
      return response({
        items: Array.from({ length: 6 }, (_, index) => ({
          ...trace(),
          id: `root-${index}`,
          trace_id: `trace-${index}`,
        })),
        next_cursor: null,
      });
    await new Promise<void>((resolve) =>
      pending.push({ signal: options.signal, finish: resolve }),
    );
    return response({ items: [], next_cursor: null });
  });
  mount(<TracesPage />);
  await waitFor(() => expect(pending).toHaveLength(4));
  pending[0].finish();
  await waitFor(() => expect(pending).toHaveLength(5));
  cleanup();
  expect(pending.every(({ signal }) => signal.aborted)).toBe(true);
  pending.forEach(({ finish }) => finish());
  await waitFor(() => expect(pending).toHaveLength(5));
});

it("uses one duration format in the detail overview, timeline and observation panel", async () => {
  const user = userEvent.setup();
  const root = { ...trace(), ended_at: "2026-09-11T00:00:02.5Z" };
  http.GET.mockImplementation(async (path) =>
    response(
      isBackend(path)
        ? descriptor
        : isSpans(path)
          ? { items: [overview(root)], next_cursor: null }
          : root,
    ),
  );
  mount(<TraceDetail traceId="trace-1" />);
  await screen.findByRole("treeitem", { name: /^root/ });
  const scale = screen
    .getAllByText("2.50 s")
    .find((node) => node.closest("[aria-hidden]"));
  expect(scale?.parentElement?.textContent).toBe("02.50 s");
  expect(
    within(screen.getByRole("treeitem", { name: /^root/ })).getByText("2.50 s"),
  ).toBeTruthy();
  expect(screen.queryByText("Root status")).toBeNull();
  await user.click(screen.getByRole("treeitem", { name: /^root/ }));
  const panel = within(await screen.findByRole("complementary"));
  expect(panel.getByText("2.50 s")).toBeTruthy();
  expect(panel.queryByText(/\d ms\b/)).toBeNull();
});

it("immediately hides revoked content without waiting for unrelated cost reads or starting more pages", async () => {
  const pending: (() => void)[] = [];
  http.GET.mockImplementation(async (path, options) => {
    if (isBackend(path)) return response(descriptor);
    if (!isSpans(path))
      return response({
        items: Array.from({ length: 5 }, (_, index) => ({
          ...trace(),
          id: `root-${index}`,
          trace_id: `trace-${index}`,
        })),
        next_cursor: null,
      });
    if (options.params.path.trace_id === "trace-0")
      throw new ApiError(404, "trace_not_found", "Access revoked", {}, null);
    await new Promise<void>((resolve) => pending.push(resolve));
    return response({ items: [], next_cursor: "more" });
  });
  const cache = mount(<TracesPage />);
  try {
    await screen.findByText("Access revoked");
    expect(screen.queryByRole("table")).toBeNull();
    expect(pending).toHaveLength(3);
  } finally {
    pending.forEach((resolve) => resolve());
  }
  await waitFor(() => expect(cache.isFetching()).toBe(0));
  expect(http.GET.mock.calls.filter(([path]) => isSpans(path))).toHaveLength(4);
});

it("keeps old rows without allowing their cursor during a filter or page change", async () => {
  const user = typingUser();
  let releaseFiltered = () => {};
  let releaseNextPage = () => {};
  const filtered = new Promise<void>((resolve) => (releaseFiltered = resolve));
  const nextPage = new Promise<void>((resolve) => (releaseNextPage = resolve));
  const root = (name: string) => ({
    ...trace(),
    id: name,
    trace_id: name,
    name,
  });
  http.GET.mockImplementation(async (path, options) => {
    if (isBackend(path)) return response(descriptor);
    if (isSpans(path)) return response({ items: [], next_cursor: null });
    const { cursor, run_id } = options.params.query;
    if (!run_id)
      return response({ items: [root("unfiltered")], next_cursor: "old" });
    if (cursor) {
      await nextPage;
      return response({ items: [root("filtered-page-2")], next_cursor: null });
    }
    await filtered;
    return response({ items: [root("filtered-page-1")], next_cursor: "new" });
  });
  const listCursors = () =>
    http.GET.mock.calls
      .filter(([path]) => path === "/api/v1/traces")
      .map(([, options]) => options.params.query.cursor);
  mount(<TracesPage />, "/", 15_000);
  try {
    await screen.findByRole("link", { name: "unfiltered" });
    expect(screen.getByRole("button", { name: "Next" })).toHaveProperty(
      "disabled",
      false,
    );
    fireEvent.change(screen.getByRole("searchbox", { name: "Search by ID" }), {
      target: { value: "run_filtered" },
    });
    await pause();
    await waitFor(() => expect(listCursors()).toEqual([undefined, undefined]));
    expect(screen.getByRole("link", { name: "unfiltered" })).toBeTruthy();
    const staleNext = screen.getByRole("button", { name: "Next" });
    expect(staleNext).toHaveProperty("disabled", true);
    expect(screen.getByRole("button", { name: "Previous" })).toHaveProperty(
      "disabled",
      true,
    );
    await user.click(staleNext);
    expect(listCursors()).toEqual([undefined, undefined]);

    releaseFiltered();
    await screen.findByRole("link", { name: "filtered-page-1" });
    await user.dblClick(screen.getByRole("button", { name: "Next" }));
    expect(screen.getByRole("button", { name: "Next" })).toHaveProperty(
      "disabled",
      true,
    );
    expect(listCursors()).toEqual([undefined, undefined, "new"]);
    releaseNextPage();
    await screen.findByRole("link", { name: "filtered-page-2" });
    await user.click(screen.getByRole("button", { name: "Previous" }));
    await screen.findByRole("link", { name: "filtered-page-1" });
  } finally {
    releaseFiltered();
    releaseNextPage();
  }
});

it("requests whole-range sorting and resets pagination when the sort changes", async () => {
  const user = userEvent.setup();
  const root = (name: string) => ({
    ...trace(),
    id: name,
    trace_id: name,
    name,
  });
  http.GET.mockImplementation(async (path, options) => {
    if (isBackend(path)) return response(descriptor);
    if (isSpans(path)) return response({ items: [], next_cursor: null });
    const { cursor, order_by, direction } = options.params.query;
    if (path === "/api/v1/traces/search")
      return response({
        items: [
          {
            root: root(cursor ? "second" : `${order_by}-${direction}`),
            cost_usd: "0.25",
            duration_seconds: "10",
          },
        ],
        total: 2,
        collected_at: "2026-09-11T00:00:00Z",
        next_cursor: cursor ? null : "ranked-next",
      });
    return response({ items: [root("latest")], next_cursor: "next" });
  });
  mount(<TracesPage />, "/", 15_000);
  await screen.findByRole("link", { name: "latest" });
  await user.click(screen.getByRole("button", { name: "Next" }));
  await waitFor(() =>
    expect(
      http.GET.mock.calls.some(
        ([, opts]) => opts.params?.query?.cursor === "next",
      ),
    ).toBe(true),
  );
  await user.click(screen.getByRole("button", { name: /^Sort by Duration/ }));
  await screen.findByRole("link", { name: "duration-desc" });
  expect(http.GET).toHaveBeenCalledWith(
    "/api/v1/traces/search",
    expect.objectContaining({
      params: {
        query: expect.objectContaining({
          order_by: "duration",
          direction: "desc",
          cursor: undefined,
        }),
      },
      signal: expect.any(AbortSignal),
    }),
  );
  await user.click(screen.getByRole("button", { name: "Next" }));
  await screen.findByRole("link", { name: "second" });
  const rankedCalls = http.GET.mock.calls.filter(
    ([path]) => path === "/api/v1/traces/search",
  ).length;
  await user.click(screen.getByRole("button", { name: "Previous" }));
  await screen.findByRole("link", { name: "duration-desc" });
  await waitFor(() =>
    expect(
      http.GET.mock.calls.filter(([path]) => path === "/api/v1/traces/search"),
    ).toHaveLength(rankedCalls + 1),
  );
  await user.click(screen.getByRole("button", { name: /^Sort by Cost/ }));
  await screen.findByRole("link", { name: "cost-desc" });
  await user.click(screen.getByRole("button", { name: /^Sort by Cost/ }));
  await screen.findByRole("link", { name: "cost-asc" });
  const searches = http.GET.mock.calls.filter(
    ([path]) => path === "/api/v1/traces/search",
  );
  expect(searches[0][1].params.query.snapshot).toBeUndefined();
  expect(
    searches
      .slice(1)
      .every(([, options]) => options.params.query.snapshot === undefined),
  ).toBe(true);
  expect(
    screen
      .getByRole("columnheader", { name: "Cost" })
      .getAttribute("aria-sort"),
  ).toBe("ascending");
  expect(screen.getByText("$0.25")).toBeTruthy();
});

it("applies duration and exact USD bounds together and validates the draft", async () => {
  const user = userEvent.setup();
  http.GET.mockImplementation(async (path) =>
    response(
      isBackend(path) ? descriptor : { items: [], next_cursor: null, total: 0 },
    ),
  );
  mount(<TracesPage />);
  await screen.findByText("No traces in this range");
  await user.click(
    screen.getByRole("button", { name: "Filter by duration or cost" }),
  );
  fireEvent.change(
    screen.getByRole("spinbutton", { name: "Duration Minimum" }),
    { target: { value: "60" } },
  );
  fireEvent.change(
    screen.getByRole("spinbutton", { name: "Duration Maximum" }),
    { target: { value: "30" } },
  );
  await user.click(screen.getByRole("button", { name: "Apply" }));
  expect(screen.getByRole("alert").textContent).toBe(
    "Minimum must not exceed maximum.",
  );
  fireEvent.change(
    screen.getByRole("spinbutton", { name: "Duration Maximum" }),
    { target: { value: "120" } },
  );
  fireEvent.change(screen.getByRole("spinbutton", { name: "Cost Minimum" }), {
    target: { value: "0.0012" },
  });
  expect(
    http.GET.mock.calls.some(([path]) => path === "/api/v1/traces/search"),
  ).toBe(false);
  await user.click(screen.getByRole("button", { name: "Apply" }));
  await waitFor(() =>
    expect(http.GET).toHaveBeenCalledWith(
      "/api/v1/traces/search",
      expect.objectContaining({
        params: {
          query: expect.objectContaining({
            min_duration_seconds: "60",
            max_duration_seconds: "120",
            min_cost_usd: "0.0012",
            cursor: undefined,
          }),
        },
        signal: expect.any(AbortSignal),
      }),
    ),
  );
  await user.click(
    screen.getByRole("button", { name: /^Remove filter Duration:/ }),
  );
  await waitFor(() =>
    expect(http.GET).toHaveBeenLastCalledWith(
      "/api/v1/traces/search",
      expect.objectContaining({
        params: {
          query: expect.objectContaining({
            min_duration_seconds: undefined,
            max_duration_seconds: undefined,
            min_cost_usd: "0.0012",
          }),
        },
      }),
    ),
  );
  await user.click(
    screen.getByRole("button", { name: "Filter by duration or cost" }),
  );
  fireEvent.change(
    screen.getByRole("spinbutton", { name: "Duration Minimum" }),
    { target: { value: "90" } },
  );
  await user.click(screen.getByRole("button", { name: "Cancel" }));
  expect(
    screen.queryByRole("button", { name: /^Remove filter Duration:/ }),
  ).toBeNull();
});

it("restarts the whole-range query when its cursor is rejected", async () => {
  const user = userEvent.setup();
  let searches = 0;
  http.GET.mockImplementation(async (path, options) => {
    if (isBackend(path)) return response(descriptor);
    if (isSpans(path)) return response({ items: [], next_cursor: null });
    if (path === "/api/v1/traces/search") {
      if (options.params.query.cursor)
        throw new ApiError(
          400,
          "invalid_cursor",
          "Invalid trace search cursor",
          {},
          null,
        );
      expect(options.params.query.snapshot).toBeUndefined();
      searches++;
      return response({
        items: [
          {
            root: { ...trace(), name: `search-${searches}` },
            cost_usd: "0",
            duration_seconds: "10",
          },
        ],
        total: 2,
        next_cursor: "invalid",
      });
    }
    return response({ items: [trace()], next_cursor: null });
  });
  mount(<TracesPage />);
  await screen.findByRole("button", { name: /^Sort by Duration/ });
  await user.click(screen.getByRole("button", { name: /^Sort by Duration/ }));
  await screen.findByRole("link", { name: "search-1" });
  await user.click(screen.getByRole("button", { name: "Next" }));
  await screen.findByText("Invalid trace search cursor");
  await user.click(screen.getByRole("button", { name: "Reload" }));
  await screen.findByRole("link", { name: "search-2" });
});

it("shows a placeholder while costs load, then one decimal count for the page", async () => {
  let release = () => {};
  const loaded = new Promise<void>((resolve) => (release = resolve));
  const makeTrace = (id: string) => ({
    ...trace(),
    id: `${id}-span`,
    trace_id: id,
    name: id,
  });
  http.GET.mockImplementation(async (path, options) => {
    if (isBackend(path)) return response(descriptor);
    if (isSpans(path)) {
      await loaded;
      const id = options.params.path.trace_id;
      return overviewResponse([
        { ...makeTrace(id), cost_usd: id === "small" ? "0.0035" : "0.03" },
      ]);
    }
    return response({
      items: [makeTrace("small"), makeTrace("large")],
      next_cursor: null,
    });
  });
  mount(<TracesPage />);
  await screen.findByRole("link", { name: "small" });
  const costs = () =>
    screen
      .getAllByRole("row")
      .slice(1)
      .map((row) => within(row).getAllByRole("cell")[4]);
  expect(
    costs().every((cell) => cell.querySelector('[aria-busy="true"]')),
  ).toBe(true);
  release();
  await screen.findByText("$0.0035");
  expect(costs().map((cell) => cell.textContent)).toEqual([
    "$0.0035",
    "$0.0300",
  ]);
});

it("opens the root content tab without substituting child output", async () => {
  const user = userEvent.setup();
  const child = {
    ...observation("child", "root"),
    output: "Child only output",
  };
  http.GET.mockImplementation(async (path) =>
    response(
      isBackend(path)
        ? descriptor
        : isSpan(path)
          ? child
          : isSpans(path)
            ? {
                items: [overview(child)],
                next_cursor: null,
              }
            : { ...trace(), input: "Root input" },
    ),
  );
  mount(<TraceDetail traceId="trace-1" />, "/?tab=content");
  await screen.findByText("Root input");
  expect(
    screen
      .getByRole("tab", { name: "Input & output" })
      .getAttribute("aria-selected"),
  ).toBe("true");
  expect(screen.queryByText("Child only output")).toBeNull();
  await user.click(screen.getByRole("tab", { name: "Observations" }));
  await user.click(await screen.findByRole("treeitem", { name: /^child/ }));
  const childPanel = within(await screen.findByRole("complementary"));
  expect(await childPanel.findByText("Child only output")).toBeTruthy();
  expect(childPanel.getByRole("heading", { name: "Output" })).toBeTruthy();
});

it("retains linked Agent and Skill scope through listing, ranking, pagination and edits", async () => {
  const user = typingUser();
  http.GET.mockImplementation(async (path, options) => {
    if (isBackend(path)) return response(descriptor);
    if (isSpans(path)) return response({ items: [], next_cursor: null });
    const root = trace();
    return response({
      items:
        path === "/api/v1/traces/search"
          ? [{ root, cost_usd: "0.25", duration_seconds: "10" }]
          : [root],
      next_cursor: options.params.query.cursor ? null : "next",
      total: 2,
      collected_at: "2026-09-11T00:00:00Z",
    });
  });
  mount(
    <TracesPage />,
    "/?agent_id=ap_target&skill_available=plugin%3Areview&skill_accessed=审查&metadata=order.id%3D123",
    15000,
  );
  await screen.findByRole("link", { name: "root" });
  const queries = () =>
    http.GET.mock.calls.filter(
      ([path]) => path === "/api/v1/traces" || path === "/api/v1/traces/search",
    );
  const expected = {
    agent_id: "ap_target",
    skill_available: "plugin:review",
    skill_accessed: "审查",
    attribute: ["order.id:123"],
  };
  expect(queries().at(-1)![1].params.query).toMatchObject(expected);
  await user.click(screen.getByRole("button", { name: "Next" }));
  await waitFor(() =>
    expect(queries().at(-1)![1].params.query).toMatchObject({
      ...expected,
      cursor: "next",
    }),
  );
  await user.click(screen.getByRole("button", { name: /^Sort by Duration/ }));
  await waitFor(() => {
    expect(queries().at(-1)![0]).toBe("/api/v1/traces/search");
    expect(queries().at(-1)![1].params.query).toMatchObject({
      ...expected,
      cursor: undefined,
      order_by: "duration",
    });
  });
  await user.click(screen.getByRole("button", { name: "Next" }));
  await waitFor(() =>
    expect(queries().at(-1)![1].params.query).toMatchObject({
      ...expected,
      cursor: "next",
    }),
  );
  await user.click(screen.getByRole("button", { name: /Agent and Skills/ }));
  expect(
    (screen.getByRole("textbox", { name: "Agent ID" }) as HTMLInputElement)
      .value,
  ).toBe("ap_target");
  fireEvent.change(screen.getByRole("textbox", { name: "Accessed Skill" }), {
    target: { value: "other" },
  });
  await pause();
  await waitFor(() =>
    expect(queries().at(-1)![1].params.query).toMatchObject({
      ...expected,
      skill_accessed: "other",
      cursor: undefined,
    }),
  );
  await user.keyboard("{Escape}");
  await user.click(screen.getByRole("button", { name: "Clear" }));
  await pause();
  await waitFor(() =>
    expect(queries().at(-1)![1].params.query).toMatchObject({
      agent_id: undefined,
      skill_available: undefined,
      skill_accessed: undefined,
      attribute: undefined,
      cursor: undefined,
    }),
  );
});

it.each([false, true])(
  "queries a custom metadata key absent from the current page (empty=%s)",
  async (empty) => {
    const user = typingUser();
    const root = {
      ...trace(),
      attributes: { ...trace().attributes, scenario: "review" },
    };
    http.GET.mockImplementation(async (path, options) => {
      if (isBackend(path)) return response(descriptor);
      if (isSpans(path)) return response({ items: [], next_cursor: null });
      const query = options.params.query;
      if (path === "/api/v1/traces/search")
        return response({
          items: [{ root, cost_usd: null, duration_seconds: "1" }],
          total: 1,
          collected_at: "2026-09-11T00:00:00Z",
          next_cursor: null,
        });
      return response({
        items: query.cursor ? [root] : query.attribute || empty ? [] : [root],
        next_cursor: query.attribute && !query.cursor ? "matching-next" : null,
      });
    });
    mount(<TracesPage />);
    if (empty) await screen.findByText("No traces in this range");
    else await screen.findByRole("link", { name: "root" });
    const queries = () =>
      http.GET.mock.calls.filter(
        ([path]) =>
          path === "/api/v1/traces" || path === "/api/v1/traces/search",
      );
    await user.click(screen.getByRole("button", { name: "Metadata" }));
    const key = screen.getByRole("combobox", { name: "Metadata key 1" });
    await user.type(key, "run.label.order_id");
    await user.tab();
    expect(key).toHaveProperty("value", "run.label.order_id");
    await user.type(
      screen.getByRole("textbox", { name: "Metadata value 1" }),
      "order:123",
    );
    await pause();
    await waitFor(() =>
      expect(queries().at(-1)![1].params.query).toMatchObject({
        attribute: ["run.label.order_id:order:123"],
        cursor: undefined,
      }),
    );
    expect(key).toHaveProperty("value", "run.label.order_id");
    await user.keyboard("{Escape}");
    await user.click(screen.getByRole("button", { name: "Next" }));
    await waitFor(() =>
      expect(queries().at(-1)![1].params.query).toMatchObject({
        attribute: ["run.label.order_id:order:123"],
        cursor: "matching-next",
      }),
    );
    await user.click(screen.getByRole("button", { name: /^Sort by Duration/ }));
    await waitFor(() => {
      expect(queries().at(-1)![0]).toBe("/api/v1/traces/search");
      expect(queries().at(-1)![1].params.query).toMatchObject({
        attribute: ["run.label.order_id:order:123"],
        cursor: undefined,
      });
    });
    await user.click(screen.getByRole("button", { name: /Metadata/ }));
    expect(
      screen.getByRole("combobox", { name: "Metadata key 1" }),
    ).toHaveProperty("value", "run.label.order_id");
    await user.clear(screen.getByRole("combobox", { name: "Metadata key 1" }));
    await pause();
    await waitFor(() =>
      expect(queries().at(-1)![1].params.query.attribute).toBeUndefined(),
    );
  },
);

it("retains a rejected metadata draft so the reader can correct it", async () => {
  const user = typingUser();
  http.GET.mockImplementation(async (path, options) => {
    if (isBackend(path)) return response(descriptor);
    if (
      options.params.query?.attribute?.some((selector: string) =>
        selector.startsWith("a13n."),
      )
    )
      throw new ApiError(
        400,
        "invalid",
        "Reserved attribute",
        { field: "attribute" },
        null,
      );
    return response({ items: [], next_cursor: null });
  });
  mount(<TracesPage />);
  await screen.findByText("No traces in this range");
  await user.click(screen.getByRole("button", { name: "Metadata" }));
  await user.type(
    screen.getByRole("combobox", { name: "Metadata key 1" }),
    "a13n.skills.accessed",
  );
  await user.tab();
  await user.type(
    screen.getByRole("textbox", { name: "Metadata value 1" }),
    "review",
  );
  await pause();
  await screen.findByText("Reserved attribute");
  expect(
    screen.getByRole("combobox", { name: "Metadata key 1" }),
  ).toHaveProperty("value", "a13n.skills.accessed");
  expect(
    screen.getByRole("textbox", { name: "Metadata value 1" }),
  ).toHaveProperty("value", "review");
  await user.clear(screen.getByRole("combobox", { name: "Metadata key 1" }));
  await user.type(
    screen.getByRole("combobox", { name: "Metadata key 1" }),
    "workflow",
  );
  await user.tab();
  await pause();
  await waitFor(() =>
    expect(screen.queryByText("Reserved attribute")).toBeNull(),
  );
  expect(
    screen.getByRole("combobox", { name: "Metadata key 1" }),
  ).toHaveProperty("value", "workflow");
});

it.each([
  ["run.label.order_id:order", "Attribute names cannot contain a colon (:)."],
  [" workflow ", "Use each attribute name only once."],
])("pauses ranked queries until key %s is corrected", async (draft, error) => {
  const user = typingUser();
  const root = trace();
  http.GET.mockImplementation(async (path, options) => {
    if (isBackend(path)) return response(descriptor);
    if (isSpans(path)) return response({ items: [], next_cursor: null });
    if (path === "/api/v1/traces/search") {
      return response({
        items: [{ root, cost_usd: null, duration_seconds: "1" }],
        total: 2,
        collected_at: "2026-09-11T00:00:00Z",
        next_cursor: options.params.query.cursor ? null : "page-two",
      });
    }
    return response({ items: [root], next_cursor: null });
  });
  const queries = () =>
    http.GET.mock.calls.filter(
      ([path]) => path === "/api/v1/traces" || path === "/api/v1/traces/search",
    );
  mount(<TracesPage />, "/?metadata=workflow%3Dreview");
  await user.click(
    await screen.findByRole("button", { name: /^Sort by Duration/ }),
  );
  await user.click(await screen.findByRole("button", { name: "Next" }));
  await waitFor(() =>
    expect(queries().at(-1)![1].params.query.cursor).toBe("page-two"),
  );
  const before = queries().length;

  await user.click(screen.getByRole("button", { name: /Metadata/ }));
  await user.click(screen.getByRole("button", { name: "Add filter" }));
  const key = screen.getByRole("combobox", { name: "Metadata key 2" });
  await user.type(key, draft);
  await user.tab();
  const value = screen.getByRole("textbox", { name: "Metadata value 2" });
  await user.type(value, "123");
  expect(key.getAttribute("aria-invalid")).toBe("true");
  const description = key.getAttribute("aria-describedby");
  expect(document.getElementById(description ?? "")).toBe(
    screen.getByText(error),
  );
  await pause();
  await user.keyboard("{Escape}");
  expect(
    screen.getByText("Correct the metadata key to resume searching."),
  ).toBeTruthy();
  expect(screen.queryByRole("button", { name: /^Sort by/ })).toBeNull();
  expect(screen.queryByRole("button", { name: "Next" })).toBeNull();
  await user.click(screen.getByRole("button", { name: "Refresh" }));
  expect(queries()).toHaveLength(before);

  await user.click(screen.getByRole("button", { name: /Metadata/ }));
  const reopened = screen.getByRole("combobox", { name: "Metadata key 2" });
  expect(reopened).toHaveProperty("value", draft);
  const retainedValue = screen.getByRole("textbox", {
    name: "Metadata value 2",
  });
  expect(retainedValue).toHaveProperty("value", "123");
  await user.clear(retainedValue);
  await user.type(retainedValue, "order:123");
  await user.clear(reopened);
  await user.type(reopened, "run.label.order_id");
  await user.tab();
  expect(queries()).toHaveLength(before);
  await pause();
  await waitFor(() => {
    expect(queries()).toHaveLength(before + 1);
    expect(queries().at(-1)![0]).toBe("/api/v1/traces/search");
    expect(queries().at(-1)![1].params.query).toMatchObject({
      attribute: ["workflow:review", "run.label.order_id:order:123"],
      order_by: "duration",
      cursor: undefined,
    });
  });
  expect(reopened.getAttribute("aria-invalid")).toBeNull();
});

it("pauses an initially linked metadata filter with an ambiguous key", async () => {
  const user = userEvent.setup();
  http.GET.mockImplementation(async (path) =>
    isBackend(path)
      ? response(descriptor)
      : response({ items: [], next_cursor: null }),
  );
  mount(<TracesPage />, "/?metadata=run.label.order_id%3Aorder%3D123");
  await screen.findByText("Correct the metadata key to resume searching.");
  await user.click(screen.getByRole("button", { name: "Metadata" }));
  expect(
    screen.getByRole("combobox", { name: "Metadata key 1" }),
  ).toHaveProperty("value", "run.label.order_id:order");
  expect(http.GET.mock.calls.map(([path]) => path)).toEqual([
    "/api/v1/trace-backend",
  ]);
});

it("reviews the full trace selection before starting analysis", async () => {
  const user = userEvent.setup();
  http.can.mockReturnValue(true);
  http.GET.mockImplementation(async (path) => {
    if (isBackend(path)) return response(descriptor);
    if (path === "/api/v1/agents")
      return response({
        items: [{ id: "ap_test", name: "Support" }],
        next_cursor: null,
      });
    const root = trace();
    return response({
      items: isSpans(path)
        ? []
        : path === "/api/v1/traces/search"
          ? [{ root, cost_usd: null, duration_seconds: "10" }]
          : [root],
      next_cursor: null,
    });
  });
  http.POST.mockResolvedValue(response({ id: "fan_test" }));
  const from = "2026-09-10T10:00:11.123Z",
    to = "2026-09-11T10:00:22.456Z";
  mount(
    <TracesPage />,
    `/?from=${from}&to=${to}&agent_id=ap_test&skill_available=plan&skill_accessed=review&metadata=note%3Dfirst%0Asecond`,
  );
  const analyze = await screen.findByRole("button", { name: "Analyze traces" });
  await waitFor(() => expect(analyze).toHaveProperty("disabled", false));
  const search = screen.getByRole("searchbox", { name: "Search by ID" });
  await user.type(search, "run_test");
  expect(analyze).toHaveProperty("disabled", true);
  await user.clear(search);
  await waitFor(() => expect(analyze).toHaveProperty("disabled", false));
  await user.click(
    screen.getByRole("button", { name: "Filter by duration or cost" }),
  );
  await user.type(
    screen.getByRole("spinbutton", { name: "Duration Minimum" }),
    "1",
  );
  await user.click(screen.getByRole("button", { name: "Apply" }));
  expect(analyze).toHaveProperty("disabled", true);
  const guard = "Clear ID, duration and cost filters to analyze traces.";
  expect(screen.getByText(guard)).toBeTruthy();
  await user.click(
    screen.getByRole("button", { name: /^Remove filter Duration:/ }),
  );
  expect(screen.queryByText(guard)).toBeNull();
  await waitFor(() => expect(analyze).toHaveProperty("disabled", false));
  await user.click(analyze);
  const dialog = within(await screen.findByRole("dialog"));
  expect(await dialog.findByText("Support")).toBeTruthy();
  expect(
    dialog.getByRole("textbox", { name: "Trace attributes" }),
  ).toHaveProperty("value", "note:first\nsecond");
  expect(dialog.getByDisplayValue("review")).toBeTruthy();
  expect(http.POST).not.toHaveBeenCalled();
  await user.click(dialog.getByRole("button", { name: "Start analysis" }));
  await waitFor(() => expect(http.POST).toHaveBeenCalledTimes(1));
  expect(http.POST.mock.calls[0][1].body).toMatchObject({
    started_after: from,
    started_before: to,
    agent_id: "ap_test",
    attribute: ["note:first\nsecond"],
    skill_available: "plan",
    skill_accessed: "review",
  });
});

it("recovers from an unanalyzable trace Agent without changing the trace window", async () => {
  const user = userEvent.setup();
  http.can.mockReturnValue(true);
  http.GET.mockImplementation(async (path) => {
    if (isBackend(path)) return response(descriptor);
    if (path === "/api/v1/agents")
      return response({
        items: [
          { id: "ap_finding", name: "Finding Agent", preset_kind: "finding" },
        ],
        next_cursor: null,
      });
    return response({ items: [trace()], next_cursor: null });
  });
  http.POST.mockResolvedValue(response({ id: "fan_test" }));
  const from = "2026-09-10T10:00:11.123Z",
    to = "2026-09-11T10:00:22.456Z";
  mount(<TracesPage />, `/?from=${from}&to=${to}&agent_id=ap_finding`);
  const analyze = await screen.findByRole("button", { name: "Analyze traces" });
  await waitFor(() => expect(analyze).toHaveProperty("disabled", false));
  await user.click(analyze);
  const dialog = within(await screen.findByRole("dialog"));
  const alert = await dialog.findByRole("alert");
  expect(alert.textContent).toBe(
    "Choose an analyzable Agent, or switch scope.",
  );
  expect(
    dialog
      .getByRole("combobox", { name: "Agent" })
      .getAttribute("aria-describedby"),
  ).toBe(alert.id);
  const start = dialog.getByRole("button", { name: "Start analysis" });
  expect(start).toHaveProperty("disabled", true);
  expect(http.POST).not.toHaveBeenCalled();

  await user.click(dialog.getByRole("button", { name: "Workspace" }));
  expect(dialog.queryByRole("alert")).toBeNull();
  expect(start).toHaveProperty("disabled", false);
  await user.click(start);
  await waitFor(() => expect(http.POST).toHaveBeenCalledTimes(1));
  const body = http.POST.mock.calls[0][1].body;
  expect(body).toMatchObject({ started_after: from, started_before: to });
  expect(body).not.toHaveProperty("agent_id");
});
