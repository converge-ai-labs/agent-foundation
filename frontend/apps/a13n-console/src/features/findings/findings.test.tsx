import {
  act,
  cleanup,
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react";
import userEvent from "@testing-library/user-event";
import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, beforeEach, expect, it, vi } from "vitest";
import { TooltipProvider } from "a13n-ui";
import { ApiError } from "../../service-client";
import { FindingDetail } from "./detail";
import { FindingsPage } from "./page";

const http = vi.hoisted(() => ({
  GET: vi.fn(),
  POST: vi.fn(),
  PATCH: vi.fn(),
  PUT: vi.fn(),
}));
const composer = vi.hoisted(() => ({ start: vi.fn() }));
const backend = vi.hoisted(() => ({ type: null as null | "logfire" }));
const access = vi.hoisted(() => ({ permissions: ["read", "run", "write"] }));
vi.mock("../../auth/context", () => ({
  useClient: () => ({ workspace: () => http }),
}));
vi.mock("../../layout/workspace", () => ({
  useWorkspace: () => ({
    workspace: { id: "ws_test" },
    basePath: "/workspace/ws_test",
    can: (verb: string) => access.permissions.includes(verb),
  }),
}));
vi.mock("../agents/composer", () => ({
  useAgentComposer: () => ({ ...composer, available: true, pending: false }),
}));
vi.mock("../traces/backend", () => ({
  useTraceBackend: () => ({ data: { type: backend.type }, isSuccess: true }),
}));
vi.mock("react-i18next", () => ({
  useTranslation: () => ({
    t: (key: string, values?: Record<string, unknown>) =>
      key.replace(/{{(\w+)}}/g, (_, name) => String(values?.[name] ?? name)),
    i18n: { resolvedLanguage: "en" },
  }),
}));
const finding = {
  id: "fnd_test",
  version: 1,
  workspace_id: "ws_test",
  agent_id: "ap_target",
  agent_revision_id: "apr_cited",
  title: "Tool unavailable",
  severity: "critical",
  assessment: "unreviewed",
  assessment_note: "",
  closed: false,
  category: "tool_execution",
  explanation: "The tool could not complete the task.",
  suggestion: "Check tool configuration.",
  evidence: [{ run_id: "run_target", trace_id: "a".repeat(32), span_ids: [] }],
  limitations: "Partial capture",
  source_key: "finding-1",
  analysis_id: null,
  source_run_id: null,
  created_by_id: "usr_test",
  created_at: "2026-10-09T10:00:00Z",
  updated_at: "2026-10-09T10:00:00Z",
};
beforeEach(() => {
  backend.type = null;
  access.permissions = ["read", "run", "write"];
  http.GET.mockImplementation(async (path: string) => ({
    response: new Response(null, { headers: { ETag: '"ws_test:0"' } }),
    data:
      path === "/api/v1/finding-automation"
        ? {
            id: "ws_test",
            version: 0,
            enabled: false,
            auto_reopen: true,
            presets: ["execution", "recovery", "answer"],
          }
        : path === "/api/v1/finding-automation/status"
          ? { next_due_at: null, last_analysis: null }
          : path === "/api/v1/finding-analyses/{analysis_id}"
            ? null
            : path === "/api/v1/findings/{finding_id}"
              ? finding
              : path === "/api/v1/agents/{agent_id}/revisions/{revision_id}"
                ? { id: "apr_cited", number: 3 }
                : path === "/api/v1/runs/{run_id}"
                  ? { session_id: "sess_target", thread_id: "thread_target" }
                  : {
                      items:
                        path === "/api/v1/agents"
                          ? [
                              {
                                id: "ap_target",
                                name: "Research",
                                preset_kind: null,
                              },
                            ]
                          : path === "/api/v1/models"
                            ? [
                                {
                                  key: "test",
                                  name: "Fixture model",
                                  enabled: true,
                                },
                              ]
                            : [],
                      next_cursor: null,
                    },
  }));
});
afterEach(() => {
  cleanup();
  vi.resetAllMocks();
});
function mount(
  path = "/workspace/ws_test/findings",
  cache = new QueryClient({
    defaultOptions: {
      queries: { retry: false },
      mutations: { retry: false },
    },
  }),
) {
  render(
    <QueryClientProvider client={cache}>
      <TooltipProvider>
        <MemoryRouter initialEntries={[path]}>
          <Routes>
            <Route
              path="/workspace/ws_test/findings"
              element={<FindingsPage />}
            />
            <Route
              path="/workspace/ws_test/findings/:findingId"
              element={<FindingDetail />}
            />
          </Routes>
        </MemoryRouter>
      </TooltipProvider>
    </QueryClientProvider>,
  );
  return userEvent.setup();
}
it("uses the category label and sends its stable value to the list filter", async () => {
  http.GET.mockImplementation(async (path: string) => ({
    data: {
      items: path === "/api/v1/findings" ? [finding] : [],
      next_cursor: null,
    },
  }));
  const user = mount();
  await screen.findByText("Tool unavailable");
  expect(screen.getByText("Tool execution")).toBeTruthy();
  await user.click(screen.getByRole("combobox", { name: "Category" }));
  await user.click(
    await screen.findByRole("option", { name: "Answer quality" }),
  );
  await waitFor(() =>
    expect(http.GET).toHaveBeenCalledWith(
      "/api/v1/findings",
      expect.objectContaining({
        params: {
          query: expect.objectContaining({ category: "answer_quality" }),
        },
      }),
    ),
  );
});
it("does not infer health from empty findings and blocks analysis when trace query is disabled", async () => {
  const user = mount();
  await screen.findByText("No findings in this view");
  expect(
    screen.getByText(/Try another filter or analyze traces to look for issues/),
  ).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Analyze traces" }));
  expect(
    await screen.findByText(/Connect a trace provider to start analysis/),
  ).toBeTruthy();
  expect(
    (
      screen.getByRole("button", {
        name: "Start analysis",
      }) as HTMLButtonElement
    ).disabled,
  ).toBe(true);
  expect(http.POST).not.toHaveBeenCalled();
});
it("submits selected rules and a bounded scope through the managed preset and ordinary-run command", async () => {
  backend.type = "logfire";
  http.POST.mockResolvedValue({ data: { id: "fan_test" } });
  const user = mount();
  await screen.findByText("No findings in this view");
  await user.click(screen.getByRole("button", { name: "Analyze traces" }));
  expect(
    screen.queryByRole("combobox", { name: "Agent to analyze" }),
  ).toBeNull();
  await user.click(screen.getByRole("checkbox", { name: /Answer quality/ }));
  expect(
    screen.queryByRole("textbox", { name: "Trace attributes" }),
  ).toBeNull();
  const disclosure = screen.getByRole("button", {
    name: "Trace attributes (optional)",
  });
  await user.click(disclosure);
  const selectors = screen.getByRole("textbox", { name: "Trace attributes" });
  expect(selectors.getAttribute("placeholder")).toBe("order.id:123");
  fireEvent.change(selectors, { target: { value: "order.id:123" } });
  await user.click(disclosure);
  await user.click(screen.getByRole("button", { name: "Skills (optional)" }));
  fireEvent.change(screen.getByRole("textbox", { name: "Available Skill" }), {
    target: { value: "plugin:审查" },
  });
  fireEvent.change(screen.getByRole("textbox", { name: "Accessed Skill" }), {
    target: { value: "review" },
  });
  fireEvent.change(
    screen.getByRole("textbox", { name: "Requirements for this analysis" }),
    { target: { value: "Check unsupported success claims." } },
  );
  expect(
    screen.queryByRole("combobox", { name: "Finding Agent model" }),
  ).toBeNull();
  expect(http.GET.mock.calls.some(([path]) => path === "/api/v1/models")).toBe(
    false,
  );
  await user.click(screen.getByRole("button", { name: "Start analysis" }));
  await waitFor(() =>
    expect(http.POST).toHaveBeenCalledWith(
      "/api/v1/finding-analyses",
      expect.objectContaining({
        body: expect.objectContaining({
          presets: ["execution", "recovery"],
          instructions: "Check unsupported success claims.",
          attribute: ["order.id:123"],
          skill_available: "plugin:审查",
          skill_accessed: "review",
        }),
        params: { header: { "Idempotency-Key": expect.any(String) } },
      }),
    ),
  );
  expect(http.POST.mock.calls[0][0]).toBe("/api/v1/finding-analyses");
  expect(
    http.POST.mock.calls.some(([path]) => path === "/api/v1/finding-agent"),
  ).toBe(false);
  expect(
    http.POST.mock.calls.find(
      ([path]) => path === "/api/v1/finding-analyses",
    )?.[1].body,
  ).not.toHaveProperty("agent_id");
  await waitFor(() =>
    expect(
      screen
        .getByRole("tab", { name: "Analysis history" })
        .getAttribute("aria-selected"),
    ).toBe("true"),
  );
});
it("analyzes a trace-page selection without choosing an agent", async () => {
  backend.type = "logfire";
  http.POST.mockResolvedValue({ data: { id: "fan_test" } });
  const user = mount("/workspace/ws_test/findings?trace=" + "a".repeat(32));
  await screen.findByRole("dialog", { name: "Analyze traces" });
  expect(
    screen.queryByRole("combobox", { name: "Agent to analyze" }),
  ).toBeNull();
  await user.click(screen.getByRole("button", { name: "Start analysis" }));
  await waitFor(() =>
    expect(http.POST).toHaveBeenCalledWith(
      "/api/v1/finding-analyses",
      expect.objectContaining({
        body: expect.objectContaining({
          trace_id: "a".repeat(32),
          started_after: undefined,
          started_before: undefined,
        }),
      }),
    ),
  );
  expect(
    http.POST.mock.calls.find(
      ([path]) => path === "/api/v1/finding-analyses",
    )?.[1].body,
  ).not.toHaveProperty("agent_id");
});

it("reviews impact independently and sends the exact revision and evidence to Composer", async () => {
  http.PATCH.mockImplementation(async (_path, options) => ({
    data: { ...finding, ...options.body, version: 2 },
  }));
  const user = mount("/workspace/ws_test/findings/fnd_test");
  // Severity leads the header and repeats in the summary rail.
  expect(await screen.findAllByText(/Critical.*Unconfirmed/)).toHaveLength(2);
  await user.click(screen.getByRole("button", { name: "Add assessment" }));
  await user.click(screen.getByRole("combobox", { name: "Assessment" }));
  await user.click(await screen.findByRole("option", { name: "Confirmed" }));
  await user.click(screen.getByRole("button", { name: "Save assessment" }));
  await waitFor(() =>
    expect(http.PATCH).toHaveBeenCalledWith(
      "/api/v1/findings/{finding_id}",
      expect.objectContaining({
        body: { assessment: "confirmed", assessment_note: "" },
        params: {
          path: { finding_id: "fnd_test" },
          header: { "If-Match": '"fnd_test:1"' },
        },
      }),
    ),
  );
  await user.click(
    screen.getByRole("button", { name: "Review with Composer" }),
  );
  expect(composer.start).toHaveBeenCalledWith(
    expect.objectContaining({
      agent: { id: "ap_target", name: "Research" },
      revision: { id: "apr_cited", number: 3 },
      context: expect.stringContaining(
        "Review finding fnd_test: read it (GET /api/v1/findings/{finding_id})",
      ),
    }),
  );
  expect(http.POST).not.toHaveBeenCalled();
});

it("keeps an unreadable cited run as a quiet note and retries only transient failures", async () => {
  const original = http.GET.getMockImplementation()!;
  let offline = true;
  http.GET.mockImplementation(async (path: string, ...args: unknown[]) => {
    if (path === "/api/v1/findings/{finding_id}")
      return {
        data: {
          ...finding,
          evidence: [
            ...finding.evidence,
            { run_id: "run_gone", trace_id: "b".repeat(32), span_ids: [] },
          ],
        },
      };
    if (path === "/api/v1/runs/{run_id}") {
      const { run_id } = (args[0] as { params: { path: { run_id: string } } })
        .params.path;
      if (run_id === "run_gone")
        throw new ApiError(404, "run_not_found", "Run not found", {}, null);
      if (offline) throw new Error("offline");
    }
    return original(path, ...args);
  });
  const user = mount("/workspace/ws_test/findings/fnd_test");
  await waitFor(() =>
    expect(screen.getAllByText("Run unavailable")).toHaveLength(2),
  );
  expect(screen.queryByRole("alert")).toBeNull();
  const retry = screen.getByRole("button", { name: "Retry" });
  offline = false;
  await user.click(retry);
  expect(
    (await screen.findByRole("link", { name: "Open run" })).getAttribute(
      "href",
    ),
  ).toBe(
    "/workspace/ws_test/sessions/sess_target/threads/thread_target/runs/run_target",
  );
  expect(screen.getAllByText("Run unavailable")).toHaveLength(1);
  expect(screen.queryByRole("button", { name: "Retry" })).toBeNull();
});

it("switches collections without stacking tables and preserves analysis evidence in row details", async () => {
  const original = http.GET.getMockImplementation()!;
  const inspected = {
    ...analysis,
    id: "fan_test",
    trigger: "scheduled",
    previous_analysis_id: "fan_previous",
    scope: {
      attribute: ["order.id:123", "deployment:production"],
      skill_available: "plugin:审查",
      skill_accessed: "review",
    },
    instructions: "Check unsupported success claims.",
    read_trace_ids: ["a".repeat(32), "c".repeat(32)],
    finding_count: 3,
    cited_trace_count: 1,
    recurrence_count: 2,
  };
  http.GET.mockImplementation(async (path: string, ...args: unknown[]) =>
    path === "/api/v1/finding-analyses"
      ? { data: { items: [inspected], next_cursor: null } }
      : path === "/api/v1/finding-analyses/{analysis_id}"
        ? {
            data:
              (args[0] as { params: { path: { analysis_id: string } } }).params
                .path.analysis_id === "fan_previous"
                ? { ...analysis, id: "fan_previous", run_id: "run_previous" }
                : inspected,
          }
        : original(path, ...args),
  );
  const user = mount();
  await screen.findByText("No findings in this view");
  expect(screen.queryByRole("table", { name: "Analysis history" })).toBeNull();
  await user.click(screen.getByRole("tab", { name: "Analysis history" }));
  const table = await screen.findByRole("table", { name: "Analysis history" });
  expect(
    within(table).getByRole("columnheader", { name: "Results" }),
  ).toBeTruthy();
  expect(within(table).getByText("3 findings · 2 recurrences")).toBeTruthy();
  expect(screen.queryByText("No findings in this view")).toBeNull();
  expect(screen.queryByText(/Coverage not reported/)).toBeNull();
  expect(screen.queryByRole("link", { name: "Open analysis run" })).toBeNull();
  expect(screen.getByRole("button", { name: "Analyze traces" })).toBeTruthy();
  await user.click(screen.getByRole("button", { name: "Workspace traces" }));
  const details = await screen.findByRole("complementary", {
    name: "Analysis details",
  });
  const fact = (label: string) =>
    within(details).getByText(label, { selector: "dt" }).nextElementSibling
      ?.textContent;
  expect(fact("Scope")).toBe("Workspace traces");
  expect(fact("Attributes")).toContain("order.id:123");
  expect(fact("Attributes")).toContain("deployment:production");
  expect(fact("Available Skill")).toBe("plugin:审查");
  expect(fact("Accessed Skill")).toBe("review");
  expect(fact("Trigger")).toBe("Scheduled");
  expect(fact("Recurrences")).toBe("2");
  expect(fact("trace.read")).toBe("2");
  expect(fact("Cited")).toBe("1");
  expect(fact("New findings")).toBe("3");
  expect(
    within(details).getByText("Check unsupported success claims."),
  ).toBeTruthy();
  expect(screen.queryByText(/Coverage not reported/)).toBeNull();
  expect(
    screen
      .getByRole("link", { name: "Open analysis run" })
      .getAttribute("href"),
  ).toBe(
    "/workspace/ws_test/sessions/sess_analysis/threads/thread_analysis/runs/run_analysis",
  );
  expect(
    screen.getByText(/Open the analysis run for the full report/),
  ).toBeTruthy();
  expect(
    screen.getByRole("link", { name: "a".repeat(32) }).getAttribute("href"),
  ).toBe("/workspace/ws_test/traces/" + "a".repeat(32));
  // A read trace links to the trace browser and reports its read status.
  const row = (trace: string) =>
    screen.getByRole("link", { name: trace }).closest("li")!.textContent;
  expect(row("a".repeat(32))).toMatch(/trace\.read/);
  expect(row("c".repeat(32))).toMatch(/trace\.read/);
  await user.click(
    within(details).getByRole("link", { name: "Previous analysis" }),
  );
  await waitFor(() =>
    expect(
      screen
        .getByRole("link", { name: "Open analysis run" })
        .getAttribute("href"),
    ).toContain("/runs/run_previous"),
  );
  await user.keyboard("{Escape}");
  await waitFor(() =>
    expect(
      screen.queryByRole("complementary", { name: "Analysis details" }),
    ).toBeNull(),
  );
  await user.click(screen.getByRole("tab", { name: "Findings" }));
  await screen.findByText("No findings in this view");
  await waitFor(() =>
    expect(
      screen.queryByRole("table", { name: "Analysis history" }),
    ).toBeNull(),
  );
});

it("reads saved feedback, edits outcome and rationale atomically, cancels edits, and preserves review on close", async () => {
  let current = {
    ...finding,
    assessment: "false_positive",
    assessment_note: "The tool recovered.",
  };
  const original = http.GET.getMockImplementation()!;
  http.GET.mockImplementation(async (path: string, ...args: unknown[]) =>
    path === "/api/v1/findings/{finding_id}"
      ? { data: current }
      : original(path, ...args),
  );
  http.PATCH.mockImplementation(async (_path, options) => {
    current = { ...current, ...options.body, version: current.version + 1 };
    return { data: current };
  });
  const user = mount("/workspace/ws_test/findings/fnd_test");
  await screen.findByText("The tool recovered.");
  await waitFor(() =>
    expect(screen.queryByRole("textbox", { name: "Review note" })).toBeNull(),
  );
  expect(
    (
      screen.getByRole("button", {
        name: "Review with Composer",
      }) as HTMLButtonElement
    ).disabled,
  ).toBe(true);
  await user.click(screen.getByRole("button", { name: "Edit assessment" }));
  let note = screen.getByRole("textbox", { name: "Review note" });
  await user.click(screen.getByRole("combobox", { name: "Assessment" }));
  await user.click(await screen.findByRole("option", { name: "Confirmed" }));
  expect((note as HTMLTextAreaElement).value).toBe("");
  await user.click(screen.getByRole("button", { name: "Cancel" }));
  await waitFor(() =>
    expect(screen.queryByRole("textbox", { name: "Review note" })).toBeNull(),
  );
  expect(screen.getByText("The tool recovered.")).toBeTruthy();
  expect(http.PATCH).not.toHaveBeenCalled();
  await user.click(screen.getByRole("button", { name: "Edit assessment" }));
  note = screen.getByRole("textbox", { name: "Review note" });
  fireEvent.change(note, {
    target: { value: "The retry succeeded, so this diagnosis is incorrect." },
  });
  await user.click(screen.getByRole("button", { name: "Save assessment" }));
  await waitFor(() =>
    expect(http.PATCH).toHaveBeenCalledWith(
      "/api/v1/findings/{finding_id}",
      expect.objectContaining({
        body: {
          assessment: "false_positive",
          assessment_note:
            "The retry succeeded, so this diagnosis is incorrect.",
        },
        params: {
          path: { finding_id: "fnd_test" },
          header: { "If-Match": '"fnd_test:1"' },
        },
      }),
    ),
  );
  await screen.findByText(
    "The retry succeeded, so this diagnosis is incorrect.",
  );
  await waitFor(() =>
    expect(screen.queryByRole("textbox", { name: "Review note" })).toBeNull(),
  );
  await user.click(screen.getByRole("button", { name: "Close finding" }));
  await screen.findByRole("button", { name: "Reopen finding" });
  expect(
    screen.getByText("The retry succeeded, so this diagnosis is incorrect."),
  ).toBeTruthy();
  expect(screen.getByText(finding.explanation)).toBeTruthy();
});

it("keeps the draft version across background refresh and conflict retries until explicitly reopened", async () => {
  const cache = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  let current = { ...finding };
  const original = http.GET.getMockImplementation()!;
  http.GET.mockImplementation(async (path: string, ...args: unknown[]) =>
    path === "/api/v1/findings/{finding_id}"
      ? { data: current }
      : original(path, ...args),
  );
  http.PATCH.mockImplementation(async (_path, options) => {
    if (options.params.header["If-Match"] !== `"fnd_test:${current.version}"`)
      throw new Error("The finding was changed by another reviewer");
    current = { ...current, ...options.body, version: current.version + 1 };
    return { data: current };
  });
  const user = mount("/workspace/ws_test/findings/fnd_test", cache);
  await user.click(
    await screen.findByRole("button", { name: "Add assessment" }),
  );
  const note = screen.getByRole("textbox", { name: "Review note" });
  fireEvent.change(note, {
    target: { value: "My draft based on version one." },
  });
  current = {
    ...finding,
    version: 2,
    assessment: "confirmed",
    assessment_note: "Another reviewer confirmed the evidence.",
  };
  await act(async () => {
    await cache.refetchQueries({
      queryKey: ["finding", "ws_test", "fnd_test"],
    });
  });
  expect((note as HTMLTextAreaElement).value).toBe(
    "My draft based on version one.",
  );
  await user.click(screen.getByRole("button", { name: "Save assessment" }));
  await waitFor(() =>
    expect(http.PATCH.mock.calls[0][1].params.header).toEqual({
      "If-Match": '"fnd_test:1"',
    }),
  );
  await screen.findByRole("alert");
  expect((note as HTMLTextAreaElement).value).toBe(
    "My draft based on version one.",
  );
  await user.click(screen.getByRole("button", { name: "Save assessment" }));
  await waitFor(() => expect(http.PATCH).toHaveBeenCalledTimes(2));
  expect(http.PATCH.mock.calls[1][1].params.header).toEqual({
    "If-Match": '"fnd_test:1"',
  });
  expect(current.version).toBe(2);
  expect(current.assessment).toBe("confirmed");
  await user.click(screen.getByRole("button", { name: "Cancel" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  await user.click(screen.getByRole("button", { name: "Edit assessment" }));
  const reopened = screen.getByRole("textbox", { name: "Review note" });
  expect((reopened as HTMLTextAreaElement).value).toBe(current.assessment_note);
  expect(screen.queryByRole("alert")).toBeNull();
  fireEvent.change(reopened, {
    target: { value: `${current.assessment_note} Reviewed again.` },
  });
  await user.click(screen.getByRole("button", { name: "Save assessment" }));
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  expect(http.PATCH.mock.calls[2][1].params.header).toEqual({
    "If-Match": '"fnd_test:2"',
  });
  expect(current.assessment).toBe("confirmed");
  expect(current.version).toBe(3);
});

it("does not make an untouched assessment draft dirty when the finding refreshes", async () => {
  const cache = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const user = mount("/workspace/ws_test/findings/fnd_test", cache);
  await user.click(
    await screen.findByRole("button", { name: "Add assessment" }),
  );
  await act(async () => {
    cache.setQueryData(["finding", "ws_test", "fnd_test"], {
      ...finding,
      version: 2,
      assessment: "confirmed",
      assessment_note: "Another reviewer confirmed the evidence.",
    });
  });
  expect(
    (
      screen.getByRole("button", {
        name: "Save assessment",
      }) as HTMLButtonElement
    ).disabled,
  ).toBe(true);
  expect(http.PATCH).not.toHaveBeenCalled();
});

it("keeps a failed assessment draft in the dialog and restores trigger focus on keyboard dismissal", async () => {
  http.PATCH.mockRejectedValueOnce(new Error("Review could not be saved"));
  const user = mount("/workspace/ws_test/findings/fnd_test");
  const trigger = await screen.findByRole("button", { name: "Add assessment" });
  await user.click(trigger);
  await screen.findByRole("dialog", { name: "Add assessment" });
  const note = screen.getByRole("textbox", { name: "Review note" });
  fireEvent.change(note, {
    target: { value: "The trace needs a second look." },
  });
  await user.click(screen.getByRole("button", { name: "Save assessment" }));
  await waitFor(() => expect(http.PATCH).toHaveBeenCalledTimes(1));
  await screen.findByRole("alert");
  expect((note as HTMLTextAreaElement).value).toBe(
    "The trace needs a second look.",
  );
  expect(screen.getByRole("dialog", { name: "Add assessment" })).toBeTruthy();
  await user.keyboard("{Escape}");
  await waitFor(() => expect(screen.queryByRole("dialog")).toBeNull());
  await waitFor(() => expect(document.activeElement).toBe(trigger));
  await user.click(trigger);
  expect(
    (
      screen.getByRole("textbox", {
        name: "Review note",
      }) as HTMLTextAreaElement
    ).value,
  ).toBe("");
  expect(screen.queryByRole("alert")).toBeNull();
});

it("recovers an uncertain original request after edits and gives an edited command a new key", async () => {
  backend.type = "logfire";
  http.POST.mockRejectedValue(new TypeError("Connection lost"));
  const user = mount("/workspace/ws_test/findings?analyze=1");
  await screen.findByRole("dialog", { name: "Analyze traces" });
  await user.click(screen.getByRole("button", { name: "Start analysis" }));
  await screen.findByRole("button", { name: "Retry previous request" });
  const original = http.POST.mock.calls[0][1];
  await user.click(screen.getByRole("button", { name: "Skills (optional)" }));
  fireEvent.change(screen.getByRole("textbox", { name: "Accessed Skill" }), {
    target: { value: "new-review" },
  });
  fireEvent.change(
    screen.getByRole("textbox", { name: "Requirements for this analysis" }),
    { target: { value: "New requirements" } },
  );
  await user.click(
    screen.getByRole("button", { name: "Retry previous request" }),
  );
  await waitFor(() => expect(http.POST).toHaveBeenCalledTimes(2));
  expect(http.POST.mock.calls[1][1]).toEqual(original);
  await screen.findByRole("button", { name: "Start new analysis" });
  await user.click(screen.getByRole("button", { name: "Start new analysis" }));
  await waitFor(() => expect(http.POST).toHaveBeenCalledTimes(3));
  const edited = http.POST.mock.calls[2][1];
  expect(edited.body.instructions).toBe("New requirements");
  expect(edited.body.skill_accessed).toBe("new-review");
  expect(original.body.skill_accessed).toBeUndefined();
  expect(edited.params.header["Idempotency-Key"]).not.toBe(
    original.params.header["Idempotency-Key"],
  );
});

it.each([["read"], ["read", "run"], ["read", "write"]])(
  "does not open a URL analysis form with permissions %j",
  async (...permissions) => {
    access.permissions = permissions as string[];
    mount("/workspace/ws_test/findings?analyze=1&trace=" + "a".repeat(32));
    await screen.findByText("No findings in this view");
    expect(screen.queryByRole("dialog", { name: "Analyze traces" })).toBeNull();
    expect(screen.queryByRole("button", { name: "Analyze traces" })).toBeNull();
    expect(http.POST).not.toHaveBeenCalled();
  },
);

it("observes analysis progress on the initial Findings tab and refreshes partial output", async () => {
  const original = http.GET.getMockImplementation()!;
  let count = 0;
  http.GET.mockImplementation(async (path: string, ...args: unknown[]) =>
    path === "/api/v1/finding-analyses"
      ? {
          data: {
            items: [
              {
                id: "fan_active",
                agent_id: null,
                session_id: "sess_analysis",
                thread_id: "thread_analysis",
                run_id: "run_analysis",
                run_status: count ? "failed" : "running",
                scope: {},
                trigger: "manual",
                presets: ["execution"],
                read_trace_ids: [],
                finding_count: count,
                cited_trace_count: count,
                recurrence_count: 0,
                created_at: "2026-10-09T10:00:00Z",
              },
            ],
            next_cursor: null,
          },
        }
      : original(path, ...args),
  );
  const cache = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  mount("/workspace/ws_test/findings", cache);
  await screen.findByText("No findings in this view");
  // The live strip names the active analysis and opens its progress beside history.
  await screen.findByText("Analysis in progress");
  expect(screen.getByRole("button", { name: /View progress/ })).toBeTruthy();
  await waitFor(() =>
    expect(
      http.GET.mock.calls.some(([path]) => path === "/api/v1/finding-analyses"),
    ).toBe(true),
  );
  const before = http.GET.mock.calls.filter(
    ([path]) => path === "/api/v1/findings",
  ).length;
  count = 1;
  await act(async () => {
    await cache.refetchQueries({ queryKey: ["finding-analyses", "ws_test"] });
  });
  await waitFor(() =>
    expect(
      http.GET.mock.calls.filter(([path]) => path === "/api/v1/findings")
        .length,
    ).toBeGreaterThan(before),
  );
  expect(
    screen.getByRole("tab", { name: "Findings" }).getAttribute("aria-selected"),
  ).toBe("true");
  await waitFor(() =>
    expect(screen.queryByText("Analysis in progress")).toBeNull(),
  );
  cache.clear();
});

const analysis = {
  id: "fan_latest",
  agent_id: null,
  session_id: "sess_analysis",
  thread_id: "thread_analysis",
  run_id: "run_analysis",
  run_status: "completed",
  scope: {},
  trigger: "manual",
  presets: ["execution"],
  read_trace_ids: [],
  finding_count: 0,
  cited_trace_count: 0,
  recurrence_count: 0,
  created_at: "2026-10-09T10:00:00Z",
};

it("resolves an analysis deep link beyond the first history page", async () => {
  const original = http.GET.getMockImplementation()!;
  http.GET.mockImplementation(async (path, options) =>
    path === "/api/v1/finding-analyses/{analysis_id}"
      ? { data: { ...analysis, id: "fan_older", run_id: "run_older" } }
      : original(path, options),
  );
  mount("/workspace/ws_test/findings?tab=history&analysis=fan_older");
  const link = await screen.findByRole("link", { name: "Open analysis run" });
  expect(link.getAttribute("href")).toContain("/runs/run_older");
  expect(http.GET).toHaveBeenCalledWith(
    "/api/v1/finding-analyses/{analysis_id}",
    expect.objectContaining({
      params: { path: { analysis_id: "fan_older" } },
    }),
  );
});

it("opens a new analysis while the history table remains on its second page", async () => {
  backend.type = "logfire";
  const original = http.GET.getMockImplementation()!;
  let created = false;
  http.GET.mockImplementation(async (path, options) =>
    path === "/api/v1/finding-analyses"
      ? {
          data: {
            items: [
              options.params.query.cursor
                ? { ...analysis, id: "fan_older" }
                : created
                  ? { ...analysis, id: "fan_new", run_id: "run_new" }
                  : analysis,
            ],
            next_cursor: options.params.query.cursor ? null : "older",
          },
        }
      : path === "/api/v1/finding-analyses/{analysis_id}"
        ? { data: { ...analysis, id: "fan_new", run_id: "run_new" } }
        : original(path, options),
  );
  http.POST.mockImplementation(async () => {
    created = true;
    return { data: { ...analysis, id: "fan_new", run_id: "run_new" } };
  });
  const user = mount("/workspace/ws_test/findings?tab=history");
  await user.click(await screen.findByRole("button", { name: "Next" }));
  await screen.findByRole("button", { name: "Previous" });
  await user.click(screen.getByRole("button", { name: "Analyze traces" }));
  await user.click(
    await screen.findByRole("button", { name: "Start analysis" }),
  );
  const link = await screen.findByRole("link", { name: "Open analysis run" });
  expect(link.getAttribute("href")).toContain("/runs/run_new");
  expect(screen.getByRole("button", { name: "Previous" })).toBeTruthy();
});

it("shows a missing deep-linked analysis explicitly and lets the inspector close", async () => {
  const user = mount(
    "/workspace/ws_test/findings?tab=history&analysis=fan_missing",
  );
  await screen.findByText("Analysis not found");
  await user.click(screen.getByRole("button", { name: "Close" }));
  await waitFor(() => expect(screen.queryByRole("complementary")).toBeNull());
});

it("configures automatic analysis with a policy ETag and reports a quiet Run now", async () => {
  const config = {
    id: "ws_test",
    version: 1,
    enabled: true,
    cadence_seconds: 86400,
    auto_reopen: false,
    presets: ["execution", "recovery", "answer"],
  };
  http.PUT.mockResolvedValue({
    data: config,
    response: new Response(null, { headers: { ETag: '"ws_test:1"' } }),
  });
  http.POST.mockResolvedValue({
    data: { outcome: "no_new_runs", analysis: null },
  });
  const user = mount();
  const bar = await screen.findByRole("region", { name: "Automatic analysis" });
  const configure = await within(bar).findByRole("button", {
    name: "Configure",
  });
  expect(within(bar).queryByRole("button", { name: "Run now" })).toBeNull();
  await user.click(configure);
  const modal = await screen.findByRole("dialog", {
    name: "Configure automatic analysis",
  });
  expect(
    within(modal).getByText("Agent scope", { selector: "label" }),
  ).toBeTruthy();
  expect(
    within(modal).getByRole("combobox", { name: "Agent scope" }),
  ).toBeTruthy();
  await user.click(
    within(modal).getByRole("switch", { name: "Enable automatic analysis" }),
  );
  await user.click(
    within(modal).getByRole("switch", { name: "Reopen confirmed findings" }),
  );
  await user.click(within(modal).getByRole("button", { name: "Save" }));
  await waitFor(() =>
    expect(http.PUT).toHaveBeenCalledWith(
      "/api/v1/finding-automation",
      expect.objectContaining({
        body: expect.objectContaining({ enabled: true, auto_reopen: false }),
        params: { header: { "If-Match": '"ws_test:0"' } },
      }),
    ),
  );
  await waitFor(() =>
    expect(
      screen.queryByRole("dialog", { name: "Configure automatic analysis" }),
    ).toBeNull(),
  );
  await user.click(within(bar).getByRole("button", { name: "Run now" }));
  await within(bar).findByText("No new runs to analyze");
  expect(http.POST).toHaveBeenCalledWith(
    "/api/v1/finding-automation/run",
    expect.objectContaining({
      params: { header: { "Idempotency-Key": expect.any(String) } },
    }),
  );
});

it("shows coverage without repeating a stale admission beside a completed analysis", async () => {
  const original = http.GET.getMockImplementation()!;
  http.GET.mockImplementation(async (path, options) => {
    if (path === "/api/v1/finding-automation") {
      return {
        response: new Response(null, { headers: { ETag: '"ws_test:1"' } }),
        data: {
          id: "ws_test",
          version: 1,
          enabled: true,
          cadence_seconds: 86400,
        },
      };
    }
    if (path === "/api/v1/finding-automation/status") {
      return {
        data: {
          watermark: "2026-10-09T11:00:00Z",
          last_analysis: analysis,
          last_dispatch_outcome: "admitted",
        },
      };
    }
    return original(path, options);
  });
  mount();
  const bar = await screen.findByRole("region", { name: "Automatic analysis" });
  await within(bar).findByRole("link", {
    name: "Latest analysis run: Completed",
  });
  expect(within(bar).getByText(/Last covered/)).toBeTruthy();
  expect(within(bar).queryByText("Analysis started")).toBeNull();
});

it("refreshes findings when automatic analysis settles, then stops polling while off", async () => {
  const original = http.GET.getMockImplementation()!;
  let runStatus = "running";
  let statusReads = 0;
  http.GET.mockImplementation(async (path, options) => {
    if (path !== "/api/v1/finding-automation/status")
      return original(path, options);
    statusReads++;
    return { data: { last_analysis: { ...analysis, run_status: runStatus } } };
  });
  const cache = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  const invalidate = vi.spyOn(cache, "invalidateQueries");
  vi.useFakeTimers({ toFake: ["setInterval", "clearInterval"] });
  try {
    mount(undefined, cache);
    await screen.findByRole("link", { name: "Active analysis run: Running" });
    expect(invalidate).not.toHaveBeenCalled();
    expect(statusReads).toBe(1);

    runStatus = "completed";
    await act(async () => vi.advanceTimersByTimeAsync(3000));
    await screen.findByRole("link", { name: "Latest analysis run: Completed" });
    expect(invalidate.mock.calls).toEqual([
      [{ queryKey: ["finding-analyses", "ws_test"] }],
      [{ queryKey: ["findings", "ws_test"] }],
    ]);
    expect(statusReads).toBe(2);

    await act(async () => vi.advanceTimersByTimeAsync(30000));
    expect(statusReads).toBe(2);
  } finally {
    cleanup();
    cache.clear();
    vi.useRealTimers();
  }
});

it("omits the recurrences section when the query returns no evidence", async () => {
  const original = http.GET.getMockImplementation()!;
  const getRecurrences = vi.fn(() => ({
    data: { items: [], next_cursor: null },
  }));
  http.GET.mockImplementation(async (path, options) =>
    path === "/api/v1/findings/{finding_id}/recurrences"
      ? getRecurrences()
      : original(path, options),
  );
  mount("/workspace/ws_test/findings/fnd_test");
  await waitFor(() => expect(getRecurrences).toHaveBeenCalled());
  expect(screen.queryByRole("heading", { name: "Recurrences" })).toBeNull();
});

it("keeps recurrence evidence and original review separate on a finding", async () => {
  const original = http.GET.getMockImplementation()!;
  const trace = "c".repeat(32);
  http.GET.mockImplementation(async (path, options) =>
    path === "/api/v1/findings/{finding_id}/recurrences"
      ? {
          data: {
            items: [
              {
                id: "frc_test",
                source_analysis_id: "fan_recur",
                reopened: true,
                note: "Failure recurred",
                evidence: { run_id: "run_new", trace_id: trace },
                created_at: "2026-10-09T11:00:00Z",
              },
            ],
            next_cursor: null,
          },
        }
      : original(path, options),
  );
  mount("/workspace/ws_test/findings/fnd_test");
  await screen.findByText("Automatically reopened");
  expect(
    screen.getByText("The tool could not complete the task."),
  ).toBeTruthy();
  expect(screen.getByText("Failure recurred")).toBeTruthy();
  expect(
    screen.getByRole("link", { name: "Source analysis" }).getAttribute("href"),
  ).toContain("analysis=fan_recur");
  expect(
    screen
      .getAllByRole("link", { name: "Trace 1" })
      .map((link) => link.getAttribute("href")),
  ).toContain(`/workspace/ws_test/traces/${trace}`);
});

it.each(["skill_available", "skill_accessed"])(
  "submits one optional Skill condition: %s",
  async (field) => {
    backend.type = "logfire";
    http.POST.mockResolvedValue({ data: { id: "fan_test" } });
    const user = mount("/workspace/ws_test/findings?analyze=1");
    await screen.findByRole("dialog", { name: "Analyze traces" });
    await user.click(screen.getByRole("button", { name: "Skills (optional)" }));
    fireEvent.change(
      screen.getByRole("textbox", {
        name:
          field === "skill_available" ? "Available Skill" : "Accessed Skill",
      }),
      { target: { value: "plugin:review" } },
    );
    await user.click(screen.getByRole("button", { name: "Start analysis" }));
    await waitFor(() => expect(http.POST).toHaveBeenCalledTimes(1));
    expect(http.POST.mock.calls[0][1].body[field]).toBe("plugin:review");
    expect(
      http.POST.mock.calls[0][1].body[
        field === "skill_available" ? "skill_accessed" : "skill_available"
      ],
    ).toBeUndefined();
  },
);

it("keeps single-trace analysis free of Skill conditions", async () => {
  backend.type = "logfire";
  http.POST.mockResolvedValue({ data: { id: "fan_test" } });
  const user = mount("/workspace/ws_test/findings?trace=" + "a".repeat(32));
  await screen.findByRole("dialog", { name: "Analyze traces" });
  expect(
    screen.queryByRole("button", { name: "Skills (optional)" }),
  ).toBeNull();
  await user.click(screen.getByRole("button", { name: "Start analysis" }));
  await waitFor(() => expect(http.POST).toHaveBeenCalledTimes(1));
  const body = http.POST.mock.calls[0][1].body;
  expect(body.trace_id).toBe("a".repeat(32));
  expect(body.skill_available).toBeUndefined();
  expect(body.skill_accessed).toBeUndefined();
});
